"""The five meta tools.

Implemented as a plain class so the behaviour can be unit-tested without
FastMCP or a live vCenter; server.py is a thin registration layer on top.
"""
from __future__ import annotations

import copy
import json
import os
import logging
import ipaddress
import re
import time
from typing import Tuple, Iterable, Any, Dict, List, Optional

from .config import Config
from .approval import ApprovalBroker, APPROVED, DENIED, TIMEOUT
from .build import source_hash
from .examples import usage_example
from .overview import (overview_table, COUNTED, IDENTIFIER_FILTERS, as_records, gb_figure,
                       free_pct_threshold, looks_like_identifier,
                       summarize_datastores, summarize_vms,
                       under_pressure, wants_datastore_pressure,
                       wants_overview)
from .profile import PROFILE_EXTRAS, has_profile, shape as shape_profile
from .vm_detail import (asks_disk_type, asks_vm_detail, english_name, follows_page,
                        render as render_vm_detail)
from .kb import (NOT_FOUND, fresh, NOTE_NEAR, NOTE_DOC_END, EXTERNAL as KB_EXTERNAL,
                 KnowledgeBase, asks_best_practice_520, asks_document_inventory, asks_for_more, host_connection_hint,
                 tale_part_hint,
                 sweep_beats_kb, wants_kb, _OUR_LABEL, _summary_target,
                 _ERROR_PHRASE, asks_eos_without_product, asks_vsphere_eos, eos_version)
from .roadmap import unsupported_topic, as_result as roadmap_result
from . import tabledeco
from .kb import evc_hint, fold_blank_runs, VSPHERE_EOS_ALL, _END_OF_SUPPORT as _KB_END_OF_SUPPORT

# The gateway's question for a where-is-the-log sentence asked of logs_query ("hostd 로그 위치"): a request that STARTS
# with this mark is answered by kb.log_places alone (`query` at its head, _log_place_rows).
# - The sentence names a component of the operations note's tables: the rows ARE the answer the user gets, recorded as
#   the documents path records the same answer (_log_place_answer), with `log_component: true` for the gateway.
# - Anything else: `log_component: false` and nothing remembered, so Logs can answer as if this server was never asked.
# One step, on purpose. Two earlier shapes failed review of PR #807: asking the sentence itself and dropping what was
# not the rows left the dropped page in this server's follow-up memory (R807-2), and a yes-or-no check followed by the
# sentence did the same wherever a rung in front of the documents took the sentence ("vmkernel 로그 어디 있어?" -> the
# VMkernel adapter table, R807b-1). So the marked sentence does not pass those rungs: "vmkernel 로그 어디 있어?" asked of
# logs_query gets the log-place rows although the same words asked of vcenter_query give the VMkernel table -- a
# where-is-the-log question asked of the logs tool is about logs.
# Only at the start (R807b-2): a sentence that merely contains the text is a user's sentence. Here and not in kb.py:
# that file is one file in two products, and NSX's bundle has no operations note. The gateway's copy is
# brcm_mcp.logsdocs.LOG_PLACE_MARK.
LOG_PLACE_MARK = "[log-place]"
LOG_PLACE_NO = "Not a component of the log-place tables; nothing was answered or remembered."

# "(p.2658)" in a sentence: the page of a manual (the same shape as kb._PAGE_REF).
_PAGE_NUMBER = re.compile(r"\bp\.\s*\d{1,5}\b")
# "디스크 통합이 필요한 VM 있어?", "consolidation needed VM", "스냅샷 통합 필요한
# VM" -- the VMs whose snapshot chain needs consolidating (issue #24, F4).
_ASKS_CONSOLIDATION = re.compile(r"consolidat|통합\s*(?:이\s*)?(?:필요|상태|안\s*된|실패|해야)|(?:디스크|스냅샷)\s*통합", re.I)
# QA on #27: "vCenter 와 NSX 통합 상태", "SSO 통합 필요해?", "Aria 통합 상태" are
# product integration, not disk consolidation.
_NOT_DISK_CONSOLIDATION = re.compile(
    r"nsx|sso|aria|vcf|operations|identity|ldap|active\s*directory|\bad\b|도메인|domain|"
    r"플랫폼|platform|환경|시스템|system|인증|federation|연동|plugin|플러그인", re.I)
# How / why / what an error means is the documents' (QA on #27: "An error
# occurred while consolidating disks: …", "스냅샷 통합이 Failed to lock the file
# 오류로 실패해 해결 방법", "디스크 통합 방법", "Consolidation Needed 알람 해결 방법"
# all listed VMs; F4 Q2 is exactly that sentence).
_ASKS_HOW_OR_WHY = re.compile(
    # English words whole: "show" carries "how", "prefix" "fix", "because"
    # "cause" (QA4 on #27: "show me vCenter alarms" went to ops).
    r"방법|해결|절차|어떻게|원인|왜|조치|대응|\bhow\b|\bwhy\b|\bfix|\bresolve|\btroubleshoot|\bcause|"
    r"오류|에러|\berror|실패|\bfail|could\s*not|\bunable|문서|\bkb\b", re.I)
# vCenter's own triggered alarms -- not Operations' alerts, which keep their
# severity / health / trend words.
_ASKS_VC_ALARMS = re.compile(r"알람|alarm", re.I)
_NOT_VC_ALARMS = re.compile(r"알림|alert|심각도|severity|위험|risk|health|efficiency|추이|trend|이력|history|"
                            r"정의|definition|설정|조치\s*방법|recommendation|ops|operations|vcf|logs|로그|"
                            r"nsx|hardware|하드웨어|xcc|fqx|이벤트\s*코드", re.I)
# "나머지 보여줘" right after a KB miss: the miss was this server's own last
# answer, so it ends here instead of handing over to another tool (QA on #72, N5).
KB_MISS_NO_MORE = "이어서 보여줄 내용이 없습니다. 직전 답은 문서를 찾지 못했다는 답이었습니다."
# What "나머지 보여줘" says right after the redeploy ask-back (#830 K-42): no page was opened, so there is no rest.
REDEPLOY_ASK_NO_MORE = "이어서 보여줄 문서가 없습니다 — 직전 답은 무엇을 재배포하는지 되물은 것입니다. 대상을 넣어 다시 물어 주세요(예: NSX Edge 노드 재배포 방법)."
BP_LIST_NO_MORE = "이어서 보여줄 내용이 없습니다. 직전 답은 모범 사례 목록이었습니다 -- 목록에서 골라 쪽 번호로 물어 주세요."
# The end-of-support notices list opens no document either (#655 K-06): "더 자세히" after it is the KB's number to ask.
# A release written as the model's `name` ("vSphere 7", "ESXi 7.0U3"): the release, not an object (R679r2-1).
_RELEASE_NAME = re.compile(r"\s*(?:vmware\s+)?(?:(?:vsphere|esxi|vcenter|vsan)\s*|esx\s+)[6-9](?:\.\d+)*(?:\s*u\d+[a-z]?)?\s*", re.I)
# After the asked releases' rows the other releases are a question; after every row there is nothing left (#702 R702-4).
EOS_LIST_NO_MORE = "이어서 보여줄 내용이 없습니다. 직전 답은 vSphere 지원 종료 일정 표 전부였습니다 -- 공지 내용은 표의 '공지 KB' 번호로 'KB 번호 요약해줘' 라고 물어 주세요."
EOS_ROWS_NO_MORE = ("이어서 보여줄 내용이 없습니다. 다른 버전의 일정은 '%s', 공지 내용은 표의 '공지 KB' 번호로 'KB 번호 요약해줘' 라고 "
                    "물어 주세요." % VSPHERE_EOS_ALL)


def eos_no_more(answer: Dict[str, Any]) -> str:
    """What "나머지 보여줘" says after an end-of-support answer, by the rows it showed."""
    return EOS_ROWS_NO_MORE if (answer.get("used") or {}).get("rows") == "asked" else EOS_LIST_NO_MORE

# A list of port groups by themselves, in any spacing ("포트 그룹", "portgroup",
# "port group list"): the distributed port group sweep.

_BARE_PORTGROUP_LIST = re.compile(r"포트\s*그룹|port\s*groups?|portgroups?", re.I)
# Port groups seen from something else stay where they were: a VM's
# networks (vm_network), a host's vmk adapters, a change history (logs),
# a how-to (documents), the NSX side.
_NOT_PORTGROUP_LIST = re.compile(
    r"(?<![a-z])vms?(?![a-z])|가상\s*머신|머신|붙어|연결된\s*vm|vmk|vmkernel|호스트|(?<![a-z])hosts?(?![a-z])|esx"
    r"|변경|이력|기록|history|방법|절차|how\s*to|nsx|세그먼트|segment|mtu|vlan\s*\d"
    # Something other than the list, or the standard switch's port groups: the
    # distributed sweep answered "표준 포트 그룹 목록" and "포트 그룹 보안 정책"
    # with a plain distributed list (QA on #72, N7).
    r"|표준|standard|(?<![a-z])vss(?![a-z])|vswitch|보안|security|정책|polic|설정|config|티밍|teaming"
    r"|셰이핑|shaping|페일오버|failover", re.I)
# The distributed sweep has no standard port groups: said in the headline
# when the sentence did not ask for distributed ones (QA on #72, N7).
_DISTRIBUTED_WORD = re.compile(r"분산|distributed|(?<![a-z])dv|vds", re.I)
PORTGROUP_SCOPE_NOTE = " 분산 포트그룹만입니다 — 표준 스위치 포트그룹은 \"네트워크 목록 보여줘\" 로 봅니다."


# Issue #46: vCenter's own licences (LicenseManager). Another product's
# licence (NSX, Operations, Avi, HCX, VKS) is its server's; how / why is the
# documents'; a licence alert or alarm is Operations'. English "license" only
# as a word: "license-server01", "nvidia-license-01" are VM names.
_ASKS_VC_LICENSE = re.compile(r"라이[선센]스|(?<![A-Za-z0-9_-])licen[sc]es?(?![A-Za-z0-9_-])", re.I)
# vGPU / NVIDIA licences (DLS, CLS) are NVIDIA's licence server's, not in
# LicenseManager: "vGPU 라이선스 확인" lost its vm_vgpu answer to an empty-looking
# vCenter table (QA on #51 H2).
_NOT_VC_LICENSE = re.compile(r"nsx|operations|(?<![a-z])ops(?![a-z])|aria|(?<![a-z])avi(?![a-z])|hcx|tanzu|vks|"
                             r"vgpu|nvidia|엔비디아|(?<![a-z])[dc]ls(?![a-z])|"
                             r"알림|알람|경보|경고|alert|alarm|warning", re.I)
# NSX's licence is nsx_query's: "NSX 라이선스 언제 만료돼?" stopped here with
# "not covered" and nothing to go on to (QA on #51 M2).
_NSX_LICENSE = re.compile(r"nsx", re.I)
_LICENSE_ALERT_WORDS = re.compile(r"알림|알람|경보|경고|alert|alarm|warning", re.I)

# A licence that does not work is a document question ("9.1 로 올린 뒤 vCenter 가
# 라이선스 서버에 연결이 안 돼" -> Transfer Licenses After You Upgrade).
_LICENSE_TROUBLE = re.compile(r"안\s*(?:돼|되|된|됨)|않|못\s*(?:해|하|함)|문제|증상|"
                              r"(?:추가|등록)(?!\s*(?:현황|여부|상태|된|되어|정보|내역|목록))|할당하|적용하|"
                              r"license\s*server|라이[선센]스\s*서버|not\s*work|missing|invalid|안\s*보", re.I)
# ... but "라이선스 할당 안 된 호스트 있어?" asks which hosts run without a real
# licence -- the evaluation ones (QA on #51 M5: it went to a plain host list).
_LICENSE_UNASSIGNED = re.compile(r"할당\s*(?:이\s*)?안\s*(?:된|됨|되어\s*있|돼\s*있)|할당\s*(?:하지|되지|돼\s*있지)\s*않|미할당|unassigned|"
                                 r"not\s*assigned|라이[선센]스\s*(?:가\s*)?없는", re.I)
_LICENSE_EVALUATION = re.compile(r"평가판|평가\s*모드|evaluation|(?<![a-z])eval(?![a-z])", re.I)
# "상태 어떻게 돼?" asks what it is, not how to do something (QA on #51 M5; the
# Operations server reads it the same way).
_LICENSE_STATUS_HOW = re.compile(r"어떻게\s*(?:돼|되어|되나|된|되는지|되고|되니)")
_LICENSE_EXPIRY = re.compile(r"만료|expir|언제\s*(?:끝|까지)|남은\s*(?:기간|날)")
# A condition, a result, a model or a how-to is the documents' (QA on #51 H1):
# "라이선스 만료되면 어떻게 돼?" (KB 318968), "라이선스 갱신하려면?" (KB 282428),
# "vCenter 라이선스 바꾸는 법", "VCF 9 라이선스 모델 설명해줘". "어떻게 돼" alone
# after a status word stays a status question ("라이선스 상태 어떻게 돼?").
_LICENSE_DOC_QUESTION = re.compile(
    r"(?:면|으면)\s*(?:어떻게|뭐가|무슨|어찌|어떤)|려면|(?<=[는은])\s*법(?![가-힣])|설명|모델|체계|정책|"
    r"차이|갱신(?!\s*(?:일|날짜|일자|예정))|renew(?!al\s+date)|(?<![a-z])model|explain|what\s+happens", re.I)
# "esx08 에 라이선스 할당해줘", "라이선스 키 변경해줘 / 삭제해줘 / 할당 해제해줘":
# this server only reads, so the answer says so before the table (QA on #51 M1;
# without it "esx08 에 할당된 라이선스 1건" read as done).
_ASKS_LICENSE_CHANGE = re.compile(
    r"(?:할당|해제|변경|교체|삭제|제거|추가|등록|적용|입력|연장)\s*(?:을\s*|좀\s*)?"
    r"(?:해\s*(?:줘|주세요|줄래|봐|주라)|하자|해\s*[.?!]*$|실행)"
    r"|(?:바꿔|지워|넣어)\s*(?:줘|주세요|줄래|봐)"
    r"|(?:assign|unassign|remove|delete|change|replace|add|apply)\s+(?:a\s+|the\s+|this\s+)?(?:licen[sc]e|key)", re.I)
_READ_ONLY_LICENSE = ("이 서버는 읽기 전용이라 라이선스를 할당·변경·삭제하지 않습니다 — vSphere Client 의 "
                      "관리 ▸ 라이선스(Administration ▸ Licensing)에서 하세요. 현재 상태: ")
# "라이선스 초과 사용 호스트 있어?": the list carries use/total, the host table
# does not (QA on #51 L3).
_LICENSE_OVERUSE = re.compile(r"초과|over\s*-?\s*(?:use|used|usage|allocat)|exceed|넘(?:은|는|었|어)", re.I)
# "평가판으로 도는 호스트 있어?", "esx11 평가판이야?" name no licence word (QA on #51 M4).
_LICENSE_EVAL_SUBJECT = re.compile(r"호스트|host|(?<![a-z])esx|vcenter|vsphere|vsan", re.I)
# A product word given as the name is no object: name="vCenter" / "ESXi"
# answered "할당된 라이선스가 없습니다" (QA on #51 H1).
_LICENSE_PRODUCT_NAMES = {"vcenter", "vc", "esxi", "esx", "vsphere", "vsan", "host", "hosts", "호스트",
                          "vmware", "vcf", "license", "licenses", "라이선스", "라이센스"}


# What keeps an end-of-support sentence off the early branch (R679r3-1·2·3): a licence or subscription (its support term
# is the licence's), this environment said as state ("현재·설치된·운영 중인·쓰는"), and a feature or device's support.
_EOS_EARLY_NOT = re.compile(r"라이선스|라이센스|licen[cs]e|(?<![a-z])sns(?![a-z])|subscription|구독|서브스크립션"
                            r"|현재|설치된|설치\s*된|운영\s*중|사용\s*중|쓰는|쓰고\s*있|대상\s*목록"
                            r"|(?<![a-z])(?:nfs|vvols?|nvme|vgpu|gpu)(?![a-z])|컨트롤러|controller|기능|feature|드라이버|driver"
                            r"|언제\s*(?:부터|추가)", re.I)


def asks_vc_licenses(text: str) -> bool:
    """"vCenter 라이선스 알려줘", "현재 라이선스 내역", "ESXi 호스트 라이선스 만료일",
    "어떤 라이선스 쓰고 있어?" -- the licences vCenter holds and assigns. A
    change request ("라이선스 할당해줘") is answered too, read-only notice first."""
    t = text or ""
    if _NOT_VC_LICENSE.search(t) or _LICENSE_DOC_QUESTION.search(t):
        return False
    if not _ASKS_VC_LICENSE.search(t):
        # "평가판으로 도는 호스트 있어?" (M4): an evaluation word about vCenter's objects.
        if not (_LICENSE_EVALUATION.search(t) and _LICENSE_EVAL_SUBJECT.search(t)):
            return False
    status = _LICENSE_STATUS_HOW.sub(" ", t)
    if _ASKS_HOW_OR_WHY.search(status):
        return False
    if _ASKS_LICENSE_CHANGE.search(t):
        return True
    return not _LICENSE_TROUBLE.search(t) or bool(_LICENSE_UNASSIGNED.search(t))


def asks_nsx_license(text: str) -> bool:
    """"NSX 라이선스 언제 만료돼?" -- a licence question for nsx_query."""
    t = text or ""
    status = _LICENSE_STATUS_HOW.sub(" ", t)
    return (bool(_ASKS_VC_LICENSE.search(t)) and bool(_NSX_LICENSE.search(t))
            and not _LICENSE_ALERT_WORDS.search(t) and not _ASKS_HOW_OR_WHY.search(status)
            and not _LICENSE_TROUBLE.search(t))


def mask_license_key(key: str) -> str:
    """The tail of a licence key hidden, the rest kept so an operator can
    tell keys apart -- the rule the Operations server uses (#44): after the
    last '-' all '*'; a key without '-' loses its last eight characters."""
    k = (key or "").strip()
    if not k:
        return "-"
    cut = k.rfind("-")
    if cut >= 0:
        return k[:cut + 1] + "*" * (len(k) - cut - 1)
    return k[:-8] + "********" if len(k) > 8 else "*" * len(k)


# Which values are keys: the Operations server's rule (product_mcp.api_client
# license_field_mask, 2026-10-21 user decision) -- a dashed 5x5 run, 32 hex or
# a 16+ run is a key; a value with a space is not ("Evaluation Mode", "VMware
# Cloud Foundation 9 Enterprise" came back half starred, QA on #51 M1); a
# dashed 16+ run without spaces may be either and is masked.
_LICENSE_KEY_TOKEN = re.compile(
    r"(?<![0-9A-Za-z*])(?:[0-9A-Za-z*]{5}(?:-[0-9A-Za-z*]{5}){4,}|[0-9a-fA-F]{32}|[0-9A-Za-z*]{16,})(?![0-9A-Za-z*])")
_LICENSE_FIELD_AMBIGUOUS = re.compile(r"^(?=[^-]*-)[0-9A-Za-z*-]{16,}$")


def license_field_mask(value: Any) -> Optional[str]:
    """A licence field as it may be shown: key-shaped parts tail-masked, None
    when nothing in it is key-shaped (show it as it is)."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    if _LICENSE_KEY_TOKEN.search(v):
        return _LICENSE_KEY_TOKEN.sub(lambda m: mask_license_key(m.group(0)), v)
    if _LICENSE_FIELD_AMBIGUOUS.match(v):
        return mask_license_key(v)
    return None


def shown_license_value(value: Any) -> str:
    """A key or name column: masked where key-shaped, otherwise as given."""
    text = str(value or "").strip()
    if not text:
        return "-"
    return license_field_mask(text) or text


NO_DATE = "만료일 정보 없음(vCenter 가 주지 않음)"
NO_DATE_HINT = "만료일이 없는 라이선스는 VCF Operations 라이선스에서 확인."


def shown_license_key(value: Any) -> str:
    """The key column: always masked, key-shaped or not ("ABCDE-12345",
    "abcd1234" went out whole, QA on #51 L1)."""
    text = str(value or "").strip()
    if not text:
        return "-"
    if re.search(r"\s", text) and license_field_mask(text) is None:
        # A label with a space ("Evaluation Mode") is no key (QA M1 on the PR).
        return text
    return license_field_mask(text) or mask_license_key(text)


def _license_expiry(day: str, today, evaluation: bool = False) -> Tuple[str, Optional[int]]:
    """("2026-12-15 (55일 남음)", 55) -- days counted on the user's calendar."""
    from datetime import date
    if not day:
        # An evaluation always runs out; no date means vCenter did not say when
        # (QA on #51 M3). Otherwise a perpetual (or subscription-managed) key.
        # Not "no expiry": VCF 9 licences are subscriptions vCenter may simply
        # not date (QA on #51 M3).
        return ("만료일 모름(평가판)", None) if evaluation else (NO_DATE, None)
    try:
        left = (date.fromisoformat(day) - today).days
    except ValueError:
        return day, None
    if left < 0:
        return f"{day} (만료됨, {-left}일 지남)", left
    return f"{day} ({left}일 남음)", left


def _license_page(out: Dict[str, Any], data: Any, cut: bool, total: int) -> Dict[str, Any]:
    """A licence table that did not fit says how many of the rows it shows
    (61 licences, 11 rows and only `truncated`, QA on #51 M2)."""
    page = dict(out, data=data)
    if cut:
        page["truncated"] = True
        text = data.get("table") if isinstance(data, dict) else data
        if isinstance(data, list):
            shown = len(data)
        elif isinstance(text, str):
            shown = max(0, sum(1 for ln in text.splitlines() if ln.startswith("|")) - 2)
        else:
            shown = 0
        if 0 < shown < total:
            page["headline"] = str(out.get("headline") or "").rstrip() + f" 표에는 그중 {shown}개."
    return page


def _license_target_kind(item: Dict[str, Any]) -> str:
    product = str(item.get("product") or "").lower()
    eid = str(item.get("entity_id") or "")
    if "esx" in product or eid.startswith("host-"):
        return "ESXi"
    if "virtualcenter" in product or "vcenter" in product:
        return "vCenter"
    if "vsan" in product or eid.startswith("domain-c"):
        return "vSAN 클러스터"
    return str(item.get("product") or "-")


# "디스크 통합 해줘" asks for the action; this server only reads, so the
# answer says so before the list (QA2 on #27).
_ASKS_TO_CONSOLIDATE = re.compile(
    r"통합\s*(?:을\s*|좀\s*)?(?:해\s*줘|해\s*주세요|해\s*줄래|하자|실행|진행|돌려|시작)|"
    r"\bconsolidate\s+(?:it|them|now|the)\b|\brun\s+(?:a\s+)?consolidation|\bdo\s+(?:the\s+)?consolidation|"
    r"consolidat\w*\s*(?:을\s*|좀\s*)?(?:해\s*줘|해\s*주세요|해\s*줄래|하자|실행|진행|돌려|시작)",
    re.I)
_READ_ONLY_CONSOLIDATION = ("이 서버는 읽기 전용이라 통합을 실행하지 않습니다 — "
                            "vSphere Client 의 VM ▸ 스냅샷 ▸ 통합에서 실행하세요. ")


def asks_consolidation(text: str) -> bool:
    """"디스크 통합이 필요한 VM 있어?", "<VM> 통합 필요해?" -- the live
    runtime.consolidationNeeded list. Not a how / why / error question (the
    documents answer those) and not a product integration ("NSX 통합")."""
    t = text or ""
    # "통합 실행해줘", "통합 진행해줘", "<VM> consolidate 해줘" ask for the action:
    # they get the list with the read-only notice (QA3 on #27: no_match) --
    # but only with something to consolidate in the sentence: "VM 목록이랑
    # 호스트 목록 한 표로 통합해줘", "두 결과 통합해줘" merge tables (QA4).
    action = bool(_ASKS_TO_CONSOLIDATE.search(t)) and not _MERGE_TABLES.search(t) and bool(
        _CONSOLIDATION_OBJECT.search(t) or name_in_sentence(t)
        or re.fullmatch(r"\s*통합\s*(?:을\s*|좀\s*)?(?:실행|진행)\s*(?:해\s*)?(?:줘|주세요)?[.?!]?\s*", t))
    return (bool(_ASKS_CONSOLIDATION.search(t) or action)
            and not _ASKS_HOW_OR_WHY.search(t)
            and not _NOT_DISK_CONSOLIDATION.search(t) and not _ERROR_PHRASE.search(t))


_CONSOLIDATION_OBJECT = re.compile(r"디스크|스냅샷|snapshot|consolidat|vmdk|(?<![a-z])vms?(?![a-z])|가상\s*머신", re.I)
_MERGE_TABLES = re.compile(r"목록|리스트|\blist|표|테이블|table|결과|result|합쳐|정리|보고서|report", re.I)


# Filters the alarm list cannot read from triggeredAlarmState stay with the
# product that can (QA on #27: "지난 24시간 알람", "VMware Tools 알람" came back
# as the whole list). A host name is Operations' ("esx11 알람" is an Ops alert
# in the checklist); a bare "열린 알람" stays where it was (NSX 59).
_NOT_VC_ALARM_FILTERS = re.compile(
    r"지난|최근|오늘|어제|이번\s*주|시간|분\s*전|일\s*간|\d+\s*(?:h|d|hours?|days?)\b|last|today|"
    r"tools|툴즈|\besx\d|열린\s*알람|open\s*alarm|"
    # Topic scopes the alarm list has no field for (QA2 on #27: "vSAN 알람",
    # "HA 알람", "인증서 알람" came back as the whole list; on main they were
    # Operations'). Object kinds (호스트/VM/데이터스토어/클러스터) are filtered
    # by entity_type instead, see _ALARM_SCOPES.
    r"vsan|(?<![a-z])ha(?![a-z])|인증서|certificate|(?<![a-z])cert(?![a-z])|라이선스|license|"
    r"네트워크|network|스토리지|storage|cpu|메모리|memory|(?<![a-z])drs(?![a-z])|전원|power|"
    r"백업|backup|ntp|업링크|uplink|(?<![a-z])nic(?![a-z])|분산\s*스위치|vds|dvs", re.I)

# Object kinds triggeredAlarmState does carry (entity_type), in the words
# people use: "호스트 알람" -> HostSystem only, headline "호스트 알람 N개".
_ALARM_SCOPES = (
    (re.compile(r"호스트|(?<![a-z])hosts?(?![a-z])|esxi(?!\d)", re.I), "HostSystem", "호스트 "),
    (re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|virtual\s*machine", re.I), "VirtualMachine", "VM "),
    (re.compile(r"데이터\s*스토어|datastore", re.I), "Datastore", "데이터스토어 "),
    (re.compile(r"클러스터|cluster", re.I), "ClusterComputeResource", "클러스터 "),
)


# Colours triggeredAlarmState carries. Whole words: "triggered", "configured",
# "required" carry "red" (QA3 on #27: "vCenter triggered alarms" became
# "트리거된 red 알람 1개" and the yellow Consolidation Needed alarm was gone).
# "심각" is red in every form but 심각도 (severity, Operations').
_ALARM_RED = re.compile(r"(?<![a-z])(?:critical|red)(?![a-z])|빨간|빨강|심각(?!도)|위험한", re.I)
_ALARM_YELLOW = re.compile(r"(?<![a-z])(?:warning|yellow)(?![a-z])|노란|노랑|경고", re.I)

# The words a vCenter alarm-list question is made of. Anything else left in
# the sentence is a scope the list cannot apply -- "GPU 알람", "용량 알람",
# "온도 알람", "스냅샷 알람", "VM 성능 알람" came back as the whole list (QA3 on
# #27; on main they were Operations') -- and the question goes back.
_ALARM_SENTENCE_WORDS = re.compile(
    r"(?<![a-z])(?:alarms?|vcenter|vc|triggered|active|current|all|any|list|show|me|the|of|on|in|for|"
    r"are|is|there|what|which|unack(?:nowledged)?|not|acknowledged|critical|red|warning|yellow|"
    r"hosts?|esxi|vms?|virtual|machines?|datastores?|clusters?)(?![a-z])|"
    r"알람|경보|트리거\s*(?:된|되어\s*있는|돼\s*있는)?|발생(?:한|된|중인)?|걸린|떠\s*있는|뜬|켜진|"
    r"목록|리스트|전체|모든|전부|현재|지금|요즘|"
    r"보여\s*(?:줘|주세요|줄래)|알려\s*(?:줘|주세요|줄래)|확인(?:해\s*(?:줘|주세요))?|"
    r"있어요?|있나요?|있니|있는지|있는|있음|뭐(?:야|가)?|어떤|무슨|몇\s*개|개수|좀|다|요약|summary|"
    r"떴어요?|떴나요?|떴니|떠\s*있(?:어요?|나요?|는|니)?|"
    r"거|것|게|건|중|상태|내역|항목|내용|"
    r"미확인|확인\s*안\s*된|빨간|빨강|심각한|심각|위험한|노란|노랑|경고|색|"
    r"호스트|가상\s*머신|데이터\s*스토어|클러스터", re.I)
_KO_PARTICLES = re.compile(r"(?:의|에|에서|이|가|은|는|을|를|도|만|들|와|과|랑|하고|로|으로)$")


def _alarm_scope_left(text: str) -> bool:
    """Whether the alarm question names something the list cannot filter by:
    any word left after the alarm words, colours, object kinds and the one
    object name are taken out."""
    t = (text or "").lower()
    name = name_in_sentence(text or "")
    if name:
        t = t.replace(name.lower(), " ")
    t = _ALARM_SENTENCE_WORDS.sub(" ", t)
    for word in re.findall(r"[0-9a-z가-힣][0-9a-z가-힣._-]*", t):
        word = _KO_PARTICLES.sub("", word)
        if word and not word.isdigit():
            return True
    return False


# "오류 난 VM 있어?" (#253): what vCenter itself marks as wrong with a VM is a triggered alarm on it, so the
# fault wording before a VM noun is read as "VM 알람". connection_state / power_state / Tools status are
# the other columns one could mean; they are not errors vCenter raised, so they are not folded in here.
_FAULT_BEFORE_VM = re.compile(r"(?:오류|에러|문제|이상|장애)\s*(?:가|이)?\s*(?:난|있는|생긴|발생한|걸린)\s*"
                              r"(?=(?:vms?(?![a-z])|가상\s*머신))", re.I)


def asks_vcenter_alarms(text: str) -> bool:
    """"vCenter 알람 보여줘", "트리거된 알람 목록", "sc-fill01 알람", "오류 난 VM 있어?" -- the alarms
    vCenter itself raised. Anything with Operations' words (알림, 심각도,
    추이 …), another product's, a filter this list cannot apply (time, Tools,
    a host, any topic), or a how / why question stays where it was."""
    t = _FAULT_BEFORE_VM.sub("알람 ", text or "")
    asked = bool(_ASKS_VC_ALARMS.search(t)) or bool(
        # 경보 is the Korean vSphere Client's word for Alarm; alone it is
        # still Operations' ("경보를 심각도별로 집계해줘").
        re.search(r"경보", t) and re.search(r"트리거|vcenter", t, re.I))
    return (asked and not _NOT_VC_ALARMS.search(t)
            and not _NOT_VC_ALARM_FILTERS.search(t) and not _ASKS_HOW_OR_WHY.search(t)
            and not _alarm_scope_left(t))


# A name or sentence that is NSX's: its picture is nsx_query's.
_NSX_NAME = re.compile(r"nsx|tier|\bt[01]\b|\bt[01]-|세그먼트|segment|\bseg-|게이트웨이|gateway|\bgw\b|-gw|edge|엣지|overlay|오버레이|vlan|uplink|업링크")
from .topology import (CIRCLED_INDEX as _CIRCLED_INDEX,
                       asks_vsphere_topology, chart_result as topology_chart_result)
from .handoff import Handoff
from . import vmtopology
from . import vmotion_tasks
from .vmtopology import asks_vm_topology
from .followup import asks_for_solution, solution_query, note_short_top, note_coming_date
from .vsan import VSAN_NO_PAGING, VsanPrecheck, asks_for_precheck as asks_for_vsan_precheck
from .vks_certs import (NO_PAGING as VKS_NO_PAGING, PRESENCE_MARK as VKS_PRESENCE_MARK, VksCertificates,
                        asks_vks_certificates)
from . import host_info, physical, pnic_health

LAST_QUESTION_TTL = 1800.0  # seconds a "해결 방법 KB 확인" follow-up may refer back
from . import suggest
from . import vcsa
from .kb import name_is_the_sentence, VSPHERE_LIFECYCLE
from .turn_memory import (COLLECTION_LEAVES, TurnMemory,
                          asks_about_everything, mentions_a_name,
                          asks_for_rest, is_pointer, name_in_sentence, points_back,
                          names_any_collection, names_the_collection, names_to_compare,
                          refines_a_list,
                          resolve_pointer)
from .vim_client import asks_evc
from .vim_client import (vmk_mtu_mismatch, vmk_service_fell_back, vmk_odd_ones, vmk_split_portgroups, vmk_peers,
                         vmk_address, vmk_subnet, vmk_subnet_splits, vmk_subnet_peers,
                         vmk_labeler, vmk_fault_rows, vmk_mark_faults, VMK_ASKS_SUBNET,
                         FLEET_QUERIES, VimClient, VimUnavailable,
                         match_fleet_queries, AVAILABLE as VIM_AVAILABLE,
                         login_headline, vsan_fd_counts, vsan_policy_verdicts, vsan_cmmds_by_cluster, NO_CLUSTER,
                         PATH_NO_NIC_NOTE, storage_path_chips, storage_path_headline, storage_path_names_in, storage_path_room,
                         storage_paths_by_name_alone, storage_paths_named, PATH_UNREAD,
                         cmmds_host_in_request, cmmds_cluster_in_request, cmmds_named_rows,
                         uptime_wants_reboot, uptime_wants_recent, low_tools_sentence,
                         tools_version_counts, host_build_mix, is_vcenter_row, switch_name_in_request, portgroup_name_in_request, name_needle,
                         ASKS_WHOLE_STACK, tools_host_in_request, tools_host_filter, cluster_name_in_request,
                         policies_in_request, ASKS_POLICY_VMS)
from .invoker import (infer_filters, Policy, PolicyError, ValidationError, build_request,
                      normalize_path)
from .schema_utils import (MAX_DEPTH_CEILING, body_schema_of,
                           compact_parameter, describe_parameter,
                           example_from_schema, summarize_schema)
from .spec_index import ApiIndex, singular
from .vc_client import (unmatched_fields, snap_select, compact_rows, drop_empty_columns,
                        enrich_rows, project, readable_rows, redact,
                        resolve_sort_key, sort_rows, summarize_certificates,
                        truncate_json, failure_text, scrub_text, scrub_values)

log = logging.getLogger("vcenter_mcp.tools")


# 프로필을 만들 때 원본을 읽어들이는 예산. 응답 캡과는 다른 값이다. 원본을
# 캡에 맞춰 자르면 정리하기도 전에 알맹이가 사라진다.
PROFILE_READ_BUDGET = 40_000


# Keys that help a model with room to think and cost one without. On a 4K
# window the answer is written from whatever is left after the prompt and
# the tool result, so every advisory sentence in the result is a sentence
# the model cannot write back. Data stays; guidance goes.
# VM sub-resource words a sentence can carry with no VM name at all.
_VM_SUBRESOURCE = re.compile(r"디스크|스냅샷|snapshot|\bnics?\b|네트워크 어댑터|vmware tools|\btools\b|게스트|guest|cd-?rom|cdrom|전원 상태|power state", re.I)

_ADVISORY_KEYS = ("refine_hint", "available_filters", "display_hint", "read",
                  "used_detail", "sort_not_applied", "matched_by", "counts",
                  "stores")


_SUPERLATIVE_DESC = ("가장 큰", "가장 많", "가장 높", "가장 무거", "제일 큰",
                     "제일 많", "제일 높", "최대", "상위", "largest", "biggest",
                     "most", "highest", "heaviest", "top ")
_SUPERLATIVE_ASC = ("가장 작", "가장 적", "가장 낮", "가장 가벼", "가장 부족",
                    "제일 작", "제일 적", "제일 낮", "제일 부족", "최소", "하위",
                    "smallest", "least", "lowest", "fewest", "bottom ")
# A count stands on its own: the digits of a name ("esx09 VM 목록" read as
# 9 VMs, QA #14 M2) are not one.
_COUNT_IN_SENTENCE = re.compile(
    r"(?:상위|하위|top|bottom)\s*(\d{1,3})|(?<![A-Za-z0-9_-])(\d{1,3})\s*(?:개|대|건|곳|vms?\b|hosts?\b)",
    re.IGNORECASE)


# "왜 공간이 부족해?", "공간을 제일 많이 차지하고 있는 게 누군데?", "뭐가 공간을
# 먹고 있어?": who is using a datastore's space (admin, 2026-10-26). A remedy
# ("해결 방법") is the documents', a cause in the logs ("원인 로그") is Logs'.
_SPACE_USER = re.compile(r"(?:공간|용량|스토리지)\S{0,8}?(?:차지|먹|쓰고있|사용하고있|쓰는|사용하는|많이쓰)")
_SPACE_WHO = re.compile(r"(?:누가|누구|뭐가|무엇이)\S{0,6}(?:공간|용량)|(?:공간|용량)\S{0,8}(?:누가|누구|뭐가)")
_SPACE_WHY = re.compile(r"왜\S{0,12}(?:부족|가득|꽉|찼|모자라)")
# "esx10-datastore-bay9 데이터스토어 사용률이 높은 이유가 뭐야?" (demo rehearsal, 2026-10-30): the same
# question as "왜 공간이 부족해" -- answered by Operations' 24h usage trend ("58%, 안정적") instead.
_SPACE_HIGH_WHY = re.compile(r"(?:사용률|사용량|공간|용량)\S{0,10}(?:높은|많은|큰|높아|많아|찬|차는|높지|많지)\S{0,8}(?:이유|원인|왜)"
                             r"|왜\S{0,12}(?:높|많이|많아|큰|차있|찼)")
# "esx09-datastore-bay8 데이터스토어 용량이 부족한 이유는?" (159, 11-10, #416): the same question said without "왜" -- the noun
# first, then the reason. It went to the logs ("esx09 호스트 로그 패턴") and the model guessed a cause; the answer is the VMs that use the
# space. Only with a datastore NAME in the sentence: a bare "데이터스토어 용량 부족 원인" is the cause question Operations keeps
# (test_fix1026, gateway test_gateway), and an alert's cause ("공간 부족 알림 원인") is the alert's.
_DS_NAME = re.compile(r"(?<![a-z0-9])[a-z0-9]+(?:-[a-z0-9]+)*-(?:ds|datastore)\d*(?:-[a-z0-9]+)*(?![a-z0-9])", re.I)
_SPACE_SHORT_WHY = re.compile(r"(?:공간|용량|스토리지)\S{0,6}(?:부족|모자란|모자라|가득찬|가득차|꽉찬|꽉차|다찬)\S{0,8}(?:이유|원인|왜)"
                              r"|(?:가득찬|가득차|꽉찬|꽉차|다찬)\S{0,3}(?:이유|원인)")
_SPACE_NOT = re.compile(r"해결|방법|조치|어떻게|로그|log|이벤트|event|알람|경보|오류|에러|error|kb|문서|가이드|절차|권장"
                        r"|유지보수|maintenance|증설|늘리", re.I)
# "sc-nfs01-ds에 연결된 VM들의 디스크 사용량과 스냅샷 현황" (159, 11-02 12:57): the VMs on one datastore and
# what each uses is this answer too; the roadmap gate sent it to Operations, whose metric path answered
# "Virtual Machine used" for every VM in the fleet (107 rows, the one VM on the datastore missing).
_SPACE_VM_USAGE = re.compile(r"(?:연결된|있는|올라간|올라와있는|속한|위의|상의)(?:vm|가상머신)\S{0,4}(?:디스크|스토리지)?\S{0,4}(?:사용량|사용공간|점유|용량)"
                             r"|(?:vm|가상머신)\S{0,4}(?:디스크|스토리지)?\S{0,4}(?:사용량|사용공간|점유)\S{0,8}(?:스냅샷|현황)")
_VM_WORD = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신", re.I)
# A datastore kind said instead of a name: vSAN/NFS/VMFS (summary.type values "vsan", "NFS"/"NFS41", "VMFS").
_DS_KIND_WORD = re.compile(r"(?<![a-z0-9-])(vsan|nfs|vmfs)(?![a-z0-9-])\s*(?:데이터\s*스토어|datastore)", re.I)
_DS_KIND_OF = {"vsan": "vsan", "nfs": "nfs", "vmfs": "vmfs"}
# A list of VMs on a named thing: "<ds> 에 있는/올라간/작동중인 VM 목록·리스트·몇 대".
_VM_LIST_WORD = re.compile(r"목록|리스트|(?<![a-z])list(?![a-z])|보여|알려|몇\s*대|있는|상주|올라간|올라와|돌아가|작동|실행|running", re.I)


def _chip_reads_back(vm: str) -> bool:
    """Whether "<vm> VM 상세 사양 보여줘" reaches that VM's page when pressed.

    A chip is a sentence the user sends back as it is, usually with `name` empty, so the VM must be the
    name the sentence lifter reads and one the detail route keeps. "[260905] esx09a-esx-06a" is read as
    "esx09a-esx-06a" (the bracket tag is no name token), which is host-shaped and was answered "no host by
    that name"; a dotted name is dropped by the detail route the same way (159, 11-11, admin: every chip
    must answer). Such a VM gets no VM chips rather than chips that fail.
    """
    return bool(vm) and name_in_sentence(f"{vm} VM 상세 사양 보여줘") == vm and "." not in vm \
        and not re.match(r"esxi?\d", vm.lower())


def asks_datastore_space_users(request: str) -> bool:
    """Is this "who is using the space" or "why is it full" about storage?

    Args:
        request: The user's sentence.

    Returns:
        True for the space-user and why-full wordings, False for a remedy,
        a log or alarm question, or anything else.
    """
    text = request or ""
    glued = re.sub(r"\s+", "", text.lower())
    if _SPACE_NOT.search(text):
        return False
    # "용량 제일 많이 쓰는 호스트가 어디야" asks about hosts: asking back
    # "which datastore?" would be the wrong question (QA 10-26 F5).
    if re.search(r"호스트|클러스터|host|cluster", text, re.I):
        return False
    if _SPACE_USER.search(glued) or _SPACE_WHO.search(glued):
        return True
    if _SPACE_HIGH_WHY.search(glued) and re.search(r"데이터스토어|datastore|-ds-|-ds\b|ds-|datastore", text, re.I):
        return True
    if _SPACE_SHORT_WHY.search(glued) and _DS_NAME.search(text) and not re.search(r"알림|alert", text, re.I):
        return True
    # "-ds에": Hangul is \w, so \b never falls between "ds" and a particle -- a lookahead instead.
    if _SPACE_VM_USAGE.search(glued) and re.search(r"데이터스토어|datastore|-ds-|-ds(?![a-z0-9])|ds-", text, re.I):
        return True
    return bool(_SPACE_WHY.search(glued)) and bool(
        re.search(r"공간|용량|가득|꽉|찼|스토리지|디스크|데이터스토어|datastore", glued))


_ASKS_FREE_RATIO = re.compile(r"여유\s*(?:공간\s*)?(?:비율|율|퍼센트|%)|free\s*(?:pct|%|percent|ratio)", re.I)
_DATASTORE_LEAD = ("name", "type", "used_pct", "used_GB", "capacity_GB", "free_GB")


def datastore_used_columns(rows: Any, keep_free_pct: bool = False) -> Any:
    """Datastore rows told as used space: used_pct and used_GB beside capacity.

    The admin's column set (2026-10-26): name, type, used_pct, used_GB,
    capacity_GB, free_GB, in that order. A person reading a datastore list
    asks how full it is; free_pct made them subtract. used_pct is
    100 - free_pct from the same bytes; used_GB comes from the bytes too,
    rounded like the other GB columns.

    Args:
        rows: The REST datastore rows after enrich_rows/readable_rows.
        keep_free_pct: Keep free_pct in used_pct's place when the question
            filtered on it, asked for the free ratio, or the caller selected
            it -- the figure the person asked about, not its complement.

    Returns:
        New rows with the lead columns first and the rest after; rows
        without capacity and free space pass through unchanged.
    """
    if not isinstance(rows, list):
        return rows
    out = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("free_pct"), (int, float)):
            out.append(row)
            continue
        extra = dict(row)
        if not keep_free_pct:
            extra["used_pct"] = round(100 - row["free_pct"], 1)
        cap, free = row.get("capacity"), row.get("free_space")
        if isinstance(cap, (int, float)) and isinstance(free, (int, float)) \
                and not isinstance(cap, bool) and not isinstance(free, bool):
            extra["used_GB"] = gb_figure(max(cap - free, 0) / (1024 ** 3))
        if not keep_free_pct:
            extra.pop("free_pct", None)
        lead = [("free_pct" if c == "used_pct" and keep_free_pct else c)
                for c in _DATASTORE_LEAD]
        lead = [c for c in lead if c in extra]
        out.append({**{c: extra[c] for c in lead},
                    **{c: v for c, v in extra.items() if c not in lead}})
    return out


def infer_sort_top(request: str, sort: str, top: int) -> Tuple[str, int]:
    """Read "가장 큰 VM 5개" as sort=<what they said> desc, top=5.

    The model is supposed to pass `sort` and `top` for a top-N question, and
    a model running in a 4K window often does not. Without them the server
    hands back the first twenty rows in inventory order and the answer calls
    them the five largest. The words are in the sentence; read them.

    Args:
        request: The user's sentence.
        sort: The sort the model passed, kept as-is when non-empty.
        top: The row count the model passed, kept as-is when non-zero.

    Returns:
        (sort, top). The inferred sort key is the sentence's quantity words
        joined with underscores; resolve_sort_key matches it to a real
        column by word overlap, and refuses when no column matches, so a
        wrong guess costs a note rather than a wrong table.
    """
    lowered = (request or "").lower()
    glued = re.sub(r"\s+", "", lowered)
    desc = any(w in lowered for w in _SUPERLATIVE_DESC)
    asc = any(w in lowered for w in _SUPERLATIVE_ASC)
    if sort:
        # The model's column, the sentence's direction. "여유가 가장 부족한
        # 데이터스토어 3개" came in as sort="freeSpace desc" and the answer
        # was the three with the MOST room.
        parts = sort.split()
        said_asc = asc and not desc
        said_desc = desc and not asc
        if said_asc and (len(parts) < 2 or parts[1].lower().startswith("desc")):
            sort = f"{parts[0]} asc"
        elif said_desc and len(parts) > 1 and parts[1].lower().startswith("asc"):
            sort = f"{parts[0]} desc"
    if sort and top:
        return sort, top
    # "여유 적은 순으로": an ordering, not a top-N. The whole list, sorted.
    order_asc = any(w in glued for w in _ORDER_ASC)
    order_desc = any(w in glued for w in _ORDER_DESC)
    if not (desc or asc or order_asc or order_desc):
        # "VM 목록 10개": no ordering asked, but a count is -- that is the
        # page size. Without it the answer was however many rows fit.
        if not top:
            for found in _COUNT_IN_SENTENCE.finditer(request or ""):
                # "CPU 4개 이상" is a threshold, not a page size.
                tail = (request or "")[found.end():found.end() + 4]
                if re.match(r"\s*(이상|이하|초과|미만|넘)", tail):
                    continue
                if _PCT_MARK.search(lowered):
                    continue
                top = int(next(g for g in found.groups() if g))
                break
        return sort, top
    # Where the superlative sits: the quantity is just before it and the
    # count just after. "CPU 8개 이상인 VM 중 메모리가 가장 큰 3개" is sorted
    # by memory and cut to three -- not by CPU and cut to eight.
    at = -1
    for word in _SUPERLATIVE_DESC + _SUPERLATIVE_ASC:
        pos = lowered.find(word)
        if pos >= 0 and (at < 0 or pos < at):
            at = pos
    if not top:
        counts = [m for m in _COUNT_IN_SENTENCE.finditer(request or "")
                  if not re.match(r"\s*(이상|이하|초과|미만|넘)",
                                  (request or "")[m.end():m.end() + 4])]
        after = [m for m in counts if at >= 0 and m.start() >= at]
        found = after[0] if after else (counts[-1] if counts and at < 0 else None)
        if found:
            top = int(next(g for g in found.groups() if g))
        elif counts and at >= 0:
            top = int(next(g for g in counts[-1].groups() if g))
        elif not (order_asc or order_desc):
            top = 5
    if not sort:
        from .spec_index import expand_korean, tokenize
        source = request or ""
        if at >= 0:
            # The words right before the superlative name the quantity.
            window = source[max(0, at - 16):at]
            near = [w for w in tokenize(window) + expand_korean(window)
                    if not w.isdigit() and w not in ("vm", "vms", "중", "중에")]
            if near:
                source = window
        words = [w for w in tokenize(source) + expand_korean(source)
                 if not w.isdigit()
                 and w not in ("vm", "vms", "virtual", "machine", "list", "get",
                               "top", "host", "hosts")]
        # Quantity words first: "실사용 용량" -> used usage capacity size.
        key = "_".join(dict.fromkeys(words)) or "size"
        # "여유 20% 미만 ... 여유 적은 순": the percentage is the column.
        if (_PCT_MARK.search(lowered)
                or any(w in glued for w in _PCT_WORDS)) and any(
                w in glued for w in ("여유", "free", "남은", "remaining")):
            key = "free_pct"
        ascending = (asc and not desc) or (order_asc and not order_desc)
        sort = f"{key} {'asc' if ascending else 'desc'}"
    return sort, top


# "가장 공간을 많이 차지하는", "용량을 제일 많이 쓰는": the most-space question
# on a datastore's VM list. Used only where that list replaced a host miss.
_ASKS_MOST_SPACE = re.compile(
    r"(?:가장|제일)\s*(?:공간|용량|디스크|스토리지)\S*\s*(?:을|를)?\s*(?:많이|크게)|"
    r"(?:공간|용량|디스크|스토리지)\S*\s*(?:을|를)?\s*(?:가장|제일)\s*(?:많이|크게|큰)|"
    r"(?:공간|용량)\S*\s*(?:을|를)?\s*많이\s*차지")


_ORDER_ASC = ("적은순", "작은순", "낮은순", "적은것부터", "작은것부터",
              "낮은것부터", "오름차순", "ascending", "leastfirst", "lowestfirst",
              "smallestfirst")
_ORDER_DESC = ("많은순", "큰순", "높은순", "많은것부터", "큰것부터", "높은것부터",
               "내림차순", "descending", "mostfirst", "highestfirst",
               "largestfirst")
_PCT_WORDS = ("비율", "퍼센트", "percent", "pct", "ratio", "%", "％")
_PCT_MARK = re.compile(r"\d\s*(?:%|％|퍼센트|percent|pct)", re.IGNORECASE)
_THRESHOLD = re.compile(
    r"(?P<pre>미만|이하|이상|초과|below|under|less\s+than|at\s+most|at\s+least|"
    r"over|above|more\s+than|greater\s+than)?\s*"
    r"(?P<num>\d{1,3}(?:\.\d+)?)\s*(?:%|％|퍼센트|percent|pct)\s*"
    r"(?P<post>미만|이하|이상|초과|넘|below|under|less|or\s+less|or\s+more|"
    r"at\s+most|at\s+least|over|above|more|greater)?",
    re.IGNORECASE)
_OP_WORDS = {
    "<": ("미만", "below", "under", "less", "less than"),
    "<=": ("이하", "or less", "at most"),
    ">=": ("이상", "or more", "at least"),
    ">": ("초과", "넘", "over", "above", "more", "greater", "more than",
          "greater than"),
}


_NUMERIC_THRESHOLD = re.compile(
    r"(?P<what>cpu|vcpu|코어|core|메모리|memory|ram|디스크|disk)\D{0,6}"
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>개|코어|core|vcpu|기가|gb|gib|g|tb|mb)?\s*"
    r"(?P<op>이상|이하|초과|미만|넘는|넘게|이상인|over|above|under|below|"
    r"at\s+least|at\s+most|more\s+than|less\s+than)",
    re.IGNORECASE)
_NUMERIC_COLUMNS = {"cpu": ("cpu_count",), "vcpu": ("cpu_count",),
                    "코어": ("cpu_count",), "core": ("cpu_count",),
                    "메모리": ("memory_GiB", "memory_size_MiB"),
                    "memory": ("memory_GiB", "memory_size_MiB"),
                    "ram": ("memory_GiB", "memory_size_MiB"),
                    "디스크": ("used_GB", "provisioned_GB", "disk_total_GB"),
                    "disk": ("used_GB", "provisioned_GB", "disk_total_GB")}


def infer_numeric_threshold(request: str, columns: Iterable[str]
                            ) -> Optional[Tuple[str, str, float]]:
    """"CPU 4개 이상", "메모리 16GB 이상": a bound on a numeric column.

    Args:
        request: The user's sentence.
        columns: The table's columns; the first candidate present wins.

    Returns:
        (column, operator, value) or None. MiB columns get the value in
        MiB when the sentence said GB.
    """
    found = _NUMERIC_THRESHOLD.search(request or "")
    if not found:
        return None
    what = found.group("what").lower()
    word = " ".join(found.group("op").lower().split())
    op = next((o for o, words in _OP_WORDS.items()
               if word in words or word.rstrip("인") in words), "")
    if word in ("넘는", "넘게"):
        op = ">"
    if not op:
        return None
    present = {c.lower(): c for c in columns}
    column = next((present[c.lower()] for c in _NUMERIC_COLUMNS.get(what, ())
                   if c.lower() in present), None)
    if column is None:
        return None
    value = float(found.group("num"))
    unit = (found.group("unit") or "").lower()
    if column.lower().endswith("_mib") and unit in ("gb", "gib", "g", "기가", ""):
        value *= 1024
    if column.lower().endswith(("_gb", "_gib")) and unit == "tb":
        value *= 1024
    return column, op, value


def infer_threshold(request: str) -> Optional[Tuple[str, str, float]]:
    """Read "여유 20% 미만" as (free_pct, "<", 20.0).

    A REST list has no filter for a ratio; the model was expected to keep
    the rows under the line itself and, in a 4K window, it kept all of
    them. The sentence says which rows to keep.

    Args:
        request: The user's sentence.

    Returns:
        (column, operator, value) -- column is free_pct or used_pct by the
        word next to the percentage (여유/free -> free_pct, 사용/used ->
        used_pct), operator one of < <= >= > -- or None when there is no
        percentage with a comparison word next to it.
    """
    lowered = (request or "").lower()
    found = _THRESHOLD.search(lowered)
    if not found:
        return None
    word = " ".join((found.group("post") or found.group("pre") or "").split())
    op = next((o for o, words in _OP_WORDS.items() if word in words), "")
    if not op:
        return None
    glued = re.sub(r"\s+", "", lowered)
    column = "free_pct"
    if any(w in glued for w in ("사용률", "사용량", "사용중", "used", "usage",
                                "utilization", "이용률")) \
            and not any(w in glued for w in ("여유", "free", "남은")):
        column = "used_pct"
    return column, op, float(found.group("num"))


def apply_threshold(rows: Any, spec: Tuple[str, str, float]
                    ) -> Tuple[Any, str]:
    """Keep the rows on the right side of the line.

    Args:
        rows: The records after enrich_rows, so free_pct is present when
            the collection has a capacity/free pair.
        spec: (column, operator, value) from infer_threshold. used_pct is
            derived from free_pct when the rows lack it.

    Returns:
        (rows, note). The rows unchanged and an empty note when no row
        carries the column -- silently filtering nothing would turn
        "none under 20%" into "here are all of them".
    """
    column, op, value = spec
    if not isinstance(rows, list):
        return rows, ""
    compare = {"<": lambda x: x < value, "<=": lambda x: x <= value,
               ">=": lambda x: x >= value, ">": lambda x: x > value}[op]
    kept: List[Any] = []
    seen = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        number = row.get(column)
        if number is None and column == "used_pct" and \
                isinstance(row.get("free_pct"), (int, float)):
            number = round(100 - row["free_pct"], 1)
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            continue
        seen += 1
        if compare(number):
            kept.append(row)
    if not seen:
        return rows, ""
    note = f"{column} {op} {value:g}: {len(kept)} of {len(rows)}"
    return kept, note


def columns_asked_for(request: str, columns: Iterable[str]) -> List[str]:
    """The columns whose names share a word with the question.

    "Tools 가 안 도는 VM" is about tools_status and running; when the table
    has to shed columns, those are the ones that must survive. Matched on
    the tokens of the question plus their Korean expansions.

    Args:
        request: The user's sentence.
        columns: The table's column names.

    Returns:
        The matching column names, lowercased.
    """
    from .spec_index import expand_korean, tokenize
    direct = set(tokenize(request))
    expanded = set(expand_korean(request)) - direct
    if not direct and not expanded:
        return []
    # Words the person actually typed outrank words a dictionary added:
    # "Tools" in the sentence beats the "power" that "켜져" expands to, so
    # when only one column can stay it is tools_status, not power_state.
    def overlaps(parts: set, words: set) -> bool:
        """Shared word, or one the prefix of another: "create" from 생성
        has to reach the column called created."""
        for part in parts:
            for word in words:
                if part == word or (len(part) >= 4 and len(word) >= 4
                                    and (part.startswith(word)
                                         or word.startswith(part))):
                    return True
        return False

    names = [c.lower() for c in columns]
    readable = any(c.endswith(("_gb", "_gib", "_pct", "_tb")) for c in names)
    first, second = [], []
    for column in columns:
        lowered = column.lower()
        # "여유" reaches free_space (bytes) as well as free_GB and free_pct.
        # A question word never asks for the bytes when the GB twin is
        # there; only an explicit select can.
        if readable and (lowered.endswith(("_mib", "_bytes", "bytes"))
                         or lowered in ("capacity", "free_space", "used_space")):
            continue
        parts = set(tokenize(column))
        if overlaps(parts, direct):
            first.append(lowered)
        elif overlaps(parts, expanded):
            second.append(lowered)
    # 원래는 타이핑한 말이 있으면 그것만 썼다. 한국어에서는 그게 뒤집힌다 --
    # 토크나이저가 한글을 버리므로 "이름", "메모리" 처럼 **직접 쓴** 열
    # 이름도 확장어 쪽에 들어간다. 그래서 "이름이랑 CPU 개수, 메모리 크기를
    # 표로" 에서 cpu_count 만 남고 이름과 메모리가 빠졌다.
    #
    # 다만 처음 걱정은 유효하다. "켜져 있는데 Tools 가 안 도는" 의 "켜져" 는
    # 거르는 말이지 보고 싶은 열이 아니고, 행은 이미 그 조건으로 걸러져 있어
    # 모든 줄에 같은 값이 찍힌다. 그 한 가지만 덜어낸다.
    filtered_on_power = bool(re.search(r"켜|꺼|전원|power|running|poweredon",
                                       (request or "").lower()))
    extra = [c for c in second
             if not (filtered_on_power and c == "power_state" and first)]
    return first + extra


def slim_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Strip a tool result down to what the answer is written from.

    Args:
        result: A finished tool result.

    Returns:
        The same dict, with advisory keys removed, `used` reduced to the
        operation id, and the in-data truncation note cut to its first
        sentence (the rest names tools a lean server does not expose).
    """
    if not isinstance(result, dict):
        return result
    # The first line is read off `used` (op id, path, query key) before
    # `used` is cut down to the op id below -- "host_version" is where a
    # vsphere-sdk answer says it lists hosts.
    headline = korean_headline(result)
    if headline and not result.get("headline"):
        result["headline"] = headline
    for key in _ADVISORY_KEYS:
        result.pop(key, None)
    used = result.get("used")
    if isinstance(used, dict):
        keep = {k: used[k] for k in ("op_id", "source") if k in used}
        if keep:
            result["used"] = keep
        else:
            result.pop("used", None)
    data = result.get("data")
    if isinstance(data, dict) and isinstance(data.get("_note"), str):
        data["_note"] = data["_note"].split(". ", 1)[0].rstrip(".") + "."
    return result


# 159 (2026-11-04, #236): the model dropped the `next` list 0 of 3 times -- with the rule in the system message and
# again with it as a prefix prompt -- while it copied the finished sentence a `note` gave it ("나머지 95개는 …") every
# time. Turning a JSON array into "이어서 물어볼 만한 것:" lines is the step it does not do, so the server does that
# step: the same lines, finished, at the end of `note`. `next` stays (the gateway reads it as data).
NEXT_HEAD = "이어서 물어볼 만한 것:"
_NEXT_NOTE = ("End the answer with a blank line, then these lines exactly as written "
              "(no other offers, nothing reworded):\n")
# The cut note ("Cut: 15 of 110. After the table, after a blank line, write: 나머지 95대는 '나머지 보여줘' 로. Then every `next` line.") and the lines
# of `next` as ONE instruction.
_CUT_SENTENCE = re.compile(r"Cut: \d+ of \d+\. After the table, after a blank line, write: (?P<line>나머지 [^\n]*?'나머지 보여줘' 로\.)"
                           r" Then every `next` line\.")
_CUT_NOTE = ("After the table, after a blank line, write these lines exactly as written "
             "(no other offers, nothing reworded):\n")


def next_into_note(result: Dict[str, Any], cap: int, enabled: bool = True) -> Dict[str, Any]:
    """Spell `next` out as finished lines at the end of `note`, only when the whole answer still fits `cap`.

    A sentence that pushes the answer over the cap would make the final fit drop `next` itself, the very
    offer it points at (#19 QA, see note_doc_continues) -- so no room, no sentence: the answer stays as it was.
    Not added to an error (its `suggested_reply` is the whole answer), to an answer with no `next`, or twice.

    Args:
        result: A finished (slimmed) answer; changed in place.
        cap: The answer's character limit as wire_len measures it.
        enabled: VC_NEXT_IN_NOTE.

    Returns:
        The same dict.
    """
    if not enabled or not cap or not isinstance(result, dict) or result.get("error"):
        return result
    nxt = result.get("next")
    if not isinstance(nxt, list) or not nxt or not all(isinstance(x, str) and x.strip() for x in nxt):
        return result
    note = result.get("note")
    if note is not None and not isinstance(note, str):
        return result
    if NEXT_HEAD in (note or ""):
        return result
    items = "\n".join(f"- {x.strip()}" for x in nxt)
    rest = (note or "").strip()
    cut = _CUT_SENTENCE.search(rest)
    if cut:
        # One instruction, not two: "write the cut sentence" and "end with these lines" were two sentences of one note and the model kept the
        # first only (159 11-04 21시, #236: the cut sentence 3/3 present, the 이어서 list 0/3).
        rest = (rest[:cut.start()] + rest[cut.end():]).strip()
        block = (_CUT_NOTE + cut.group("line") + "\n\n" + NEXT_HEAD + "\n" + items)
    else:
        block = _NEXT_NOTE + NEXT_HEAD + "\n" + items
    # The lines come FIRST in `note`, the rest of it after a blank line.
    trial = dict(result, note=block + (("\n\n" + rest) if rest else ""))
    if wire_len({k: v for k, v in trial.items() if not str(k).startswith("_")}) <= cap:
        result["note"] = trial["note"]
    return result


def _pair(text: Any) -> Tuple[int, int]:
    """Parse "15 of 51" into (15, 51); (0, 0) when it is not that shape."""
    found = re.match(r"\s*(\d+)\s+of\s+(\d+)", str(text or ""))
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


_GROUP_LABELS = {"vms_per_resource_pool": "리소스 풀", "vms_per_host": "호스트",
                 "vms_per_network": "포트그룹", "vms_per_datastore": "데이터스토어",
                 "by_power_state": "전원 상태", "by_status": "Tools 상태",
                 "by_version_status": "Tools 버전 상태", "by_version": "ESXi 버전", "by_kind": "종류",
                 "fault_domains_per_cluster": "클러스터(폴트 도메인 수)"}


def summary_table(summary: Any, matched: int = 0, total: int = 0) -> Tuple[str, str]:
    """A fleet summary as a Korean headline and a finished markdown table.

    Args:
        summary: {"vms": N, "vms_per_<group>": {name: count}} or a similar
            mapping with one name->count dict inside it.

    Returns:
        (headline, table); ("", "") when there is no name->count dict.
    """
    if not isinstance(summary, dict):
        return "", ""
    key = next((k for k, v in summary.items()
                if isinstance(v, dict) and v
                and all(isinstance(x, int) for x in v.values())), None)
    if key is None:
        return "", ""
    per: Dict[str, int] = summary[key]
    label = _GROUP_LABELS.get(key, key.replace("vms_per_", "").replace("_", " "))
    ordered = sorted(per.items(), key=lambda kv: (-kv[1], str(kv[0])))
    counted = (summary.get("vms") or summary.get("total") or summary.get("hosts")
               or sum(per.values()))
    unit = "대"
    if total and matched and matched != total:
        # A refined sweep ("Tools 미설치"): the breakdown is of the matches.
        headline = f"전체 {total}{unit} 중 {matched}{unit}가 해당합니다."
    elif len(per) == 1:
        only = next(iter(per))
        headline = f"{label} {only}: {counted}{unit}."
    else:
        headline = f"전체 {counted}{unit}가 {label} {len(per)}개에 나뉘어 있습니다."
    table = "\n".join([f"| {label} | VM 수 |", "|---|---|"]
                      + [f"| {name} | {n} |" for name, n in ordered])
    return headline, table


_KO_POWER_WORDS = {"POWERED_ON": "켜짐", "POWERED_OFF": "꺼짐", "SUSPENDED": "일시중지"}


# The end of a product's support, said so that "종료" is not a power state (#764 K-13, #536 2-4; review R805-1). Matched on
# the sentence with its spaces taken out: "지원 종료된", "지원이 종료된", "지원 기간 종료된", "제품 지원이 종료된", "서포트가
# 종료된", "support has ended". Only this phrase is set aside -- "지원이 종료된 버전의 꺼진 VM" and "지원 종료된 버전인데 종료된
# VM" still carry a power word after it.
# Read on the sentence as written, not on its spaces-removed form: glued, "미지원 종료된 VM" and "고객지원 종료된 VM" held
# "지원종료" and lost the power filter main applied to them (63 powered-off VMs became the unfiltered list -- review
# R805b-1). The word must start where a word starts.
_SUPPORT_END = re.compile(r"(?<![가-힣a-z0-9])(?:지원|서포트|수명|support)\s*(?:기간|期間|period)?\s*(?:이|가|은|는|도)?\s*"
                          r"(?:종료|끝난|끝났|만료|has\s*ended|have\s*ended|ended|is\s*over)")
# What an inventory table says under such a sentence: the rows are every host or VM (or the ones a power word kept), not
# the ones past their support -- nothing here reads a release's support date against a row. Without the line the list
# read as the answer ("호스트 4대를 표시합니다" to "지원 종료된 ESXi 호스트 있어?"). The pointer is added only when this
# server has the end-of-support schedule loaded and answers that sentence.
SUPPORT_END_UNFILTERED = "지원 종료 여부로는 거르지 않았습니다"
# #830 K-13 (#764, after #805): "지원 종료된 ESXi 호스트 있어?" got every host with "지원 종료 여부로는 거르지 않았습니다". This one
# sentence, whole (an allow-list: a set-aside, a version, a name or any other word is main's line), is answered with the host
# build table and one line that holds every host's release against the loaded end-of-support schedule (VSPHERE_LIFECYCLE,
# end of general support; 9.0's cell carries an ESXi date of its own). The line counts every host the sweep read, not the
# rows the cap left in the table (review R843-2: a cut table said "없습니다" over ten 7.0 hosts), and a host whose version
# was not read is "확인 못 함", never left out (R843-1).
# 문장 전체가 이 꼴일 때만: 호스트 빌드 표 + 모든 호스트의 일반 지원 종료일 대조 한 줄(표가 잘려도 전체 기준).
_EOS_HOSTS = re.compile(r"\s*(?:지원\s*(?:이|기간이)?\s*(?:종료된|끝난|만료된)|EoGS\s*지난)\s*(?:ESXi\s*)?호스트\s*(?:들)?\s*"
                        r"(?:있어|있나요|있니|있어요|있는지\s*알려줘|목록|목록\s*보여줘|보여줘|알려줘)?\s*\??\s*", re.I)
EOS_HOSTS_TABLE = "ESXi 호스트 버전 보여줘"
# Room the line takes beside the table: the inner table is fitted to the cap less this (review R843-3: the line was added
# after the table had filled the cap -- 1123 of 1000). eos_hosts_line keeps itself under it (names cut first).
EOS_LINE_ROOM = 460
_EOS_NAMES = 4
_EOS_UNSET = object()


def asks_eos_hosts(request: str) -> bool:
    return bool(_EOS_HOSTS.fullmatch(request or ""))


def _esxi_eogs(cell: Any) -> str:
    """The ESXi end of general support day of a schedule cell: the day itself, or the ESXi day of a cell that gives one
    per product ("vCenter 2027-09-17 / ESXi 2027-11-12"); "" when the cell has none."""
    text = str(cell or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    m = re.search(r"ESXi\s*(\d{4}-\d{2}-\d{2})", text)
    return m.group(1) if m else ""


def eos_hosts_line(hosts: List[Any], unseen: int = 0, today: Optional[Any] = None, pointer: bool = True,
                   names: bool = True, terse: bool = False) -> str:
    """The end-of-support line over every host's version: `hosts` are (name, version) pairs or bare versions, "" for a
    version not read. `unseen` hosts were not read at all (a table cut with nothing else to go on): no "없습니다" then."""
    import datetime as _dt
    today = today or _dt.date.today()
    schedule = {release: _esxi_eogs(eogs) for release, _ga, eogs, _eotg, _kb in VSPHERE_LIFECYCLE}
    past, current, unknown, absent = {}, {}, {}, {}
    for item in hosts:
        host, version = (item if isinstance(item, tuple) else ("", item))
        m = re.match(r"\s*(\d+)\.(\d+)", str(version or ""))
        if not m:
            unknown.setdefault("버전 읽지 못함", []).append(host)
            continue
        release = f"{m.group(1)}.{m.group(2)}"
        if release not in schedule:
            absent.setdefault(release, []).append(host)
        elif not schedule[release]:
            unknown.setdefault(release, []).append(host)
        elif _dt.date.fromisoformat(schedule[release]) < today:
            past.setdefault(release, []).append(host)
        else:
            current.setdefault(release, []).append(host)
    seen = len(hosts)
    # The day goes last, in a sentence of its own: the first sentence is what a reader (and the kb-line baseline, which
    # keeps a line's head) takes, and a date there changed it every day.
    basis = (f"ESXi 호스트 {seen}대 기준" if not unseen
             else f"읽은 ESXi 호스트 {seen}대 기준 — 나머지 {unseen}대는 확인하지 못함")
    n_past = sum(len(v) for v in past.values())
    if n_past:
        lead = f"일반 지원(EoGS)이 끝난 ESXi 호스트 {n_past}대({basis})"
    elif unknown or absent or unseen:
        lead = f"일반 지원이 끝난 것으로 확인된 ESXi 호스트는 없습니다 — 다만 지원 종료일을 확인하지 못한 호스트가 있습니다({basis})"
    else:
        lead = f"일반 지원(EoGS)이 끝난 ESXi 호스트는 없습니다({basis})"

    def who(hs):
        hs = [h for h in hs if h]
        if not names or not hs:
            return ""
        return ": " + ", ".join(hs[:_EOS_NAMES]) + (f" 외 {len(hs) - _EOS_NAMES}대" if len(hs) > _EOS_NAMES else "")
    parts = [lead + "."]
    if past:
        parts.append("끝남: " + ", ".join(f"ESXi {r} ×{len(v)}({schedule[r]} 종료{who(v)})" for r, v in sorted(past.items())) + ".")
    if unknown:
        parts.append("확인 못 함: " + ", ".join((f"{r} ×{len(v)}" if r == "버전 읽지 못함" else f"ESXi {r} ×{len(v)}(일정 표에 날짜 없음)")
                                             + who(v) for r, v in sorted(unknown.items())) + ".")
    if unseen:
        parts.append(f"확인 못 함: 읽지 못한 호스트 {unseen}대.")
    if absent:
        parts.append("일정 표에 없음: " + ", ".join(f"ESXi {r} ×{len(v)}{who(v)}" for r, v in sorted(absent.items())) + ".")
    if current and terse:
        # The last rung (review R843r2-3, cap 600 with seven releases): the supported ones as a count.
        parts.append(f"지원 중 {sum(len(v) for v in current.values())}대.")
    elif current:
        parts.append("지원 중: " + ", ".join(f"ESXi {r} ×{len(v)}({schedule[r]} 까지)" for r, v in sorted(current.items())) + ".")
    # The day the releases were held against (the server's date), not the day the schedule was checked (R843r2-6).
    parts.append(f"대조일 {today.isoformat()}(오늘).")
    line = " ".join(parts)
    if pointer:
        line += " (일정 출처: vSphere 지원 종료 일정 — '" + SUPPORT_END_ASK + "' 로 전체를 볼 수 있습니다.)"
    if names and len(line) > EOS_LINE_ROOM - 40:
        return eos_hosts_line(hosts, unseen, today, pointer, names=False, terse=terse)
    return line
SUPPORT_END_ASK = "vSphere 지원 종료일"


def asks_support_end(request: str) -> bool:
    """Does the sentence speak of the end of a product's support ("지원이 종료된 호스트", "end of support")?"""
    text = request or ""
    return bool(_SUPPORT_END.search(text.lower()) or _KB_END_OF_SUPPORT.search(text))


# Whose support or lifetime the sentence speaks of (#764 K-63, review R805b-2): the word right before the phrase. The line
# "지원 종료 여부로는 거르지 않았습니다" was also put under "인증서 수명 만료된 호스트", "SSD 수명 만료 호스트", "root 암호 수명 만료
# 호스트 목록", "DRS 지원이 종료된 클러스터", "TPM 지원이 끝난 호스트 목록" and "IPv6 지원이 끝난 호스트" -- a certificate's
# or a password's lifetime and a feature's support are not a release's end of support, and the line pointed those at the
# vSphere schedule. No word before it ("지원이 종료된 호스트"), a product, a release or a version ("ESXi 7.0 지원 종료",
# "버전 지원이 끝난", "하드웨어 지원 종료") and any other Korean word ("이미", "현재", "중") leave the line; a Korean word
# for a thing that has its own lifetime, and an ASCII word that is not a product (a feature's name: DRS, TPM, vMotion,
# IPv6, SSD), change it. Only the line is decided here -- power_filter reads _SUPPORT_END itself, as before.
# Review R810-2·3: the first version DROPPED the line for those, so a product this list did not know ("ESXi7", "7.0U3",
# "HPE Gen9", "R640") lost the fact that the table is not filtered, and under a certificate's or a feature's condition the
# unfiltered table read as the filtered one. The line always stays where main had it; this only picks its wording -- the
# end-of-support one when the sentence is about a product, a release or a model, else one that repeats the sentence's own
# condition ("'인증서 수명 만료' 조건으로는 거르지 않았습니다"). A name glued to its version ("ESXi7.0", "vSphere-7") and
# an ASCII word with a digit (a version or a model: "7.0U3", "Gen9", "R640", "SR650") are a product's -- but for the
# protocols written with their version (IPv6, SMBv1, TLS1.0, NFS3).
CONDITION_UNFILTERED = "조건으로는 거르지 않았습니다"
_VERSIONED_PROTOCOL = re.compile(r"^(?:ipv?\d|smb|tls|ssl|nfs|ntlm|snmp|sha|md\d|aes|rsa|http|ssh|des|wpa|ospf|bgp|lacp|usb|pci|ddr|raid)", re.I)
_NOT_A_RELEASE_KO = ("인증서", "암호", "비밀번호", "패스워드", "기능", "프로토콜", "배터리", "디스크", "키", "토큰", "계정",
                     "라이선스", "라이센스", "세션", "티켓")
_RELEASE_ASCII = re.compile(
    r"^(?:esxi?|vsphere|vcenter|vcsa|vcf|vvf|vsan|nsx(?:-t)?|vmware|broadcom|tools|sddc|hardware|hw|firmware|bios|os|"
    r"product|release|version|vendor|software|general|technical|extended|hosts?|vms?|clusters?|servers?|"
    r"whose|the|of|where|that|which|with|have|has|is|are|their|its|and|or|in|on|for|to|any|"
    r"(?:esxi?|vsphere|vcenter|vcsa|vcf|vvf|vsan|nsx(?:-t)?|vmware)[-_.]?v?\d[0-9a-z.]*|"
    r"v?\d+(?:\.\d+)*(?:\.x)?|u\d+[a-z]?|update\s*\d+)$")
_ASCII_WORD = re.compile(r"^([0-9a-z][0-9a-z_.+/-]*?)[가-힣]*$")


def asks_product_support_end(request: str) -> bool:
    """asks_support_end, and the support is a product's or a release's -- not a certificate's, a password's or a feature's."""
    text = (request or "").lower()
    match = _SUPPORT_END.search(text) or _KB_END_OF_SUPPORT.search(text)
    if match is None:
        return False
    before = re.sub(r"[\s\"'“”‘’()\[\],:·]+$", "", text[:match.start()])
    owner = before.rsplit(None, 1)[-1] if before else ""
    if not owner:
        return True
    ascii_word = _ASCII_WORD.match(owner)
    if ascii_word:
        word = ascii_word.group(1)
        return bool(_RELEASE_ASCII.match(word) or (re.search(r"\d", word) and not _VERSIONED_PROTOCOL.match(word)))
    owner = re.sub(r"(?:의|이|가|은|는|도)$", "", owner) if len(owner) > 2 else owner
    return not owner.endswith(_NOT_A_RELEASE_KO)


def support_end_condition(request: str) -> str:
    """The sentence's own words for the condition the table was not filtered by: the word before the support/lifetime phrase
    and the phrase ("인증서 수명 만료", "DRS 지원이 종료"), as written. "" when the sentence has no such phrase."""
    text = request or ""
    match = _SUPPORT_END.search(text.lower()) or _KB_END_OF_SUPPORT.search(text)
    if match is None:
        return ""
    before = re.sub(r"[\s\"'“”‘’()\[\],:·]+$", "", text[:match.start()])
    owner = before.rsplit(None, 1)[-1] if before else ""

    def tidy(words: str) -> str:
        # No blank, bracket or quote at the ends of what the line puts between its own quotes (R810b-5, R810c).
        return re.sub(r"[\s|`'\"“”‘’()\[\]]+", " ", words).strip()
    phrase = tidy(text[match.start():match.end()])
    said = tidy(f"{owner} {phrase}")
    # Never a cut fragment that lost the condition's own word: the phrase alone when the word before it is too long.
    return said if len(said) <= 40 else phrase if len(phrase) <= 40 else ""


def power_filter(rows: Any, request: str) -> Any:
    """Keep the rows whose power_state matches the sentence's power word.

    Args:
        rows: Fleet rows; only those carrying a `power_state` are judged.
        request: The user's sentence. 꺼진/꺼져/전원 꺼/poweredoff -> off,
            켜진/켜져/실행 중/poweredon -> on. Neither -> rows unchanged.

    Returns:
        The filtered rows, or the rows untouched when no power word is in
        the sentence or no row carries a power_state.
    """
    if not isinstance(rows, list) or not rows:
        return rows
    # "지원 종료된 ESXi 호스트 있어?" (#764 K-13, #536 2-4): the end of a product's support is not a power state. Read as
    # "powered off", the host list answered "전체 4대 중 0대가 해당합니다" -- no host is past its support, said of a
    # question nothing here had checked.
    glued = re.sub(r"\s+", "", _SUPPORT_END.sub(" ", (request or "").lower()))
    if any(w in glued for w in ("꺼진", "꺼져", "꺼있", "전원꺼", "poweredoff",
                                "powered-off", "offvm", "종료된")):
        wanted = "poweredoff"
    elif any(w in glued for w in ("켜진", "켜져", "켜있", "전원켜", "poweredon",
                                  "powered-on", "실행중인", "가동중인", "작동중인", "동작중인")):
        wanted = "poweredon"
    else:
        return rows
    if not any(isinstance(r, dict) and "power_state" in r for r in rows):
        return rows
    return [r for r in rows if isinstance(r, dict)
            and str(r.get("power_state", "")).lower().replace("_", "") == wanted]


def profile_headline(profile: Any) -> str:
    """One Korean line summarising a VM profile: the facts most asked for.

    Args:
        profile: The shaped profile dict (name, power_state, cpu_count,
            memory_GiB, disk_total_GB, vmware_tools, ...).

    Returns:
        "bvx-testvm01: POWERED_ON, CPU 4, 메모리 8 GiB, 디스크 17 GB, Tools
        RUNNING." or "" when the profile has no name.
    """
    if not isinstance(profile, dict) or not profile.get("name"):
        return ""
    bits = []
    if profile.get("power_state"):
        bits.append(str(profile["power_state"]))
    if profile.get("cpu_count") is not None:
        bits.append(f"CPU {profile['cpu_count']}")
    if profile.get("memory_GiB") is not None:
        bits.append(f"메모리 {profile['memory_GiB']:g} GiB")
    if profile.get("disk_total_GB") is not None:
        bits.append(f"디스크 {profile['disk_total_GB']:g} GB")
    tools = profile.get("vmware_tools")
    if isinstance(tools, dict) and tools.get("run_state"):
        bits.append(f"Tools {tools['run_state']}")
    stores = sorted({d.get("datastore") for d in (profile.get("disks") or [])
                     if isinstance(d, dict) and d.get("datastore")})
    if stores:
        bits.append("데이터스토어 " + ", ".join(stores))
    return f"{profile['name']}: " + ", ".join(bits) + "."


def wants_hosts_per_cluster(request: str) -> bool:
    """"클러스터 목록이랑 각 클러스터에 호스트가 몇 대인지", "클러스터별 호스트 수"."""
    glued = re.sub(r"\s+", "", (request or "").lower())
    return (any(w in glued for w in ("클러스터", "cluster"))
            and any(w in glued for w in ("호스트", "host", "esxi"))
            and bool(re.search(r"몇대|대수|개수|수는|수를|수가|수와|호스트수|count|"
                               r"별로|별호스트|구성", glued)))


def wants_hw_version_with_host(request: str) -> bool:
    """"하드웨어 버전이 낮은 VM들이 어느 호스트에 있어?": hardware version
    words and a host word in one sentence about VMs."""
    glued = re.sub(r"\s+", "", (request or "").lower())
    return (any(w in glued for w in ("하드웨어버전", "하드웨어", "hardwareversion",
                                     "vmx", "가상하드웨어"))
            and any(w in glued for w in ("호스트", "host", "esxi")))


# Under this cap a constant power column costs another column; above it
# the state is worth showing ("esx10 에서 꺼진 VM 목록" came back without
# the state it was filtered by, 157 2026-10-20).
_POWER_COLUMN_CAP = 2000


def without_constant_power(rows: Any, request: str, cap: int = 0) -> Any:
    """Drop the power_state column once the rows are filtered to one state
    -- on a small cap only.

    "꺼진 VM 중 메모리 16GB 이상": every row says POWERED_OFF, and on a
    1,000-char cap that column cost the memory column. Kept when the
    sentence asks for the power state itself, and kept on the 16K profile
    (cap 2,800), where the column fits and the state confirms the filter.

    Args:
        rows: The filtered rows.
        request: The user's sentence.
        cap: The response cap; 0 means unknown, which drops as before.

    Returns:
        The rows without `power_state`, or unchanged when it was asked for
        or the cap has room for it.
    """
    glued = re.sub(r"\s+", "", (request or "").lower())
    if any(w in glued for w in ("전원상태", "전원까지", "power_state", "powerstate",
                                "상태까지", "상태도")):
        return rows
    if cap and cap >= _POWER_COLUMN_CAP:
        return rows
    if not isinstance(rows, list):
        return rows
    return [{k: v for k, v in r.items() if k != "power_state"}
            if isinstance(r, dict) else r for r in rows]


def wants_snapshot_and_tools(request: str) -> bool:
    """"스냅샷도 있고 Tools도 없는 VM": both conditions in one sentence."""
    glued = re.sub(r"\s+", "", (request or "").lower())
    return (any(w in glued for w in ("스냅샷", "스냅샵", "snapshot"))
            and any(w in glued for w in ("tools", "툴즈", "툴")))


def wants_hosts_with_counts(request: str) -> bool:
    """"호스트별로 VM이 몇 대 올라가 있고 그 호스트 버전은 뭐야?": hosts, a
    VM count per host, and the host version -- all three in one sentence.

    Args:
        request: The user's sentence.

    Returns:
        True when a host word, a VM-count phrase and a version/build word
        are all present.
    """
    glued = re.sub(r"\s+", "", (request or "").lower())
    hosts = any(w in glued for w in ("호스트", "host", "esxi"))
    count = bool(re.search(r"vm.{0,6}(몇대|대수|개수|수)|(몇대|대수|개수)의?vm|vmcount",
                           glued))
    version = any(w in glued for w in ("버전", "version", "빌드", "build"))
    return hosts and count and version


# 세는 말. 바로 앞이 다른 열 이름이면(cpu 개수, 코어 수) VM 대수를 묻는
# 것이 아니다.
_COUNTS_VMS = re.compile(
    r"(?<!cpu)(?<!vcpu)(?<!코어)(?<!메모리)(?<!디스크)(?<!nic)(?<!포트)"
    r"(?<!스냅샷)(?<!소켓)"
    # "cpu개수를" 에서 "개수" 가 막히면 곧바로 "수를" 이 걸린다. 세는 말
    # 안쪽에서 다시 세는 말을 찾지 않도록 막는다.
    r"(?<!개)(?<!대)"
    r"(대수|개수|몇대|몇개|count|수는|수를|수가|수와|숫자)")


_SERVER_WORDS = ("api 개수", "api개수", "오퍼레이션", "operation", "빌드", "build",
                 "서버 정보", "server info", "mcp 서버", "읽기 전용", "read-only",
                 "read only", "연결 상태와", "연결상태와", "스펙", "spec")


def _asks_about_the_server(request: str) -> bool:
    """Is this about the MCP server itself (build, spec, connection), not
    the inventory? "연결 상태" alone is a host question; with "API" it is
    the server's."""
    lowered = " ".join((request or "").lower().split())
    if any(w in lowered for w in _SERVER_WORDS):
        # "vCenter 빌드 번호" is vCenter's build (host_builds, sweep D), not this
        # server's hash -- unless the sentence says "MCP".
        return not any(w in lowered for w in ("vm", "가상머신", "호스트", "host",
                                             "데이터스토어", "datastore",
                                             "클러스터", "cluster", "네트워크",
                                             "vcenter", "v센터", "esxi")) and not re.search(r"esxi?\d", lowered) \
            or "mcp" in lowered
    return False


# "서브넷 마스크", "IP 대역", "prefix" -- the vmk table answers with subnets
# first (#25 follow-up).
_ASKS_SUBNET = VMK_ASKS_SUBNET


def vsan_fd_headline(rows: List[Dict[str, Any]], request: str = "") -> str:
    """"ks-mgmt-cl01: FD 3개(호스트 6대) — 가능 RAID-1 FTT=1(3) · 불가 … · FD 1개 상실 시
    RAID-1 FTT=1 재보호 불가." per cluster, by the counts alone (sweep A). The
    policies named in the sentence are the only ones judged (both sides of a
    "vs", QA F4); no fault domains means each host is one and the line says
    so; the RAID-5 rule names its architecture, "OSA 기준" when it was not read."""
    counts = vsan_fd_counts(rows)
    if not counts:
        return "vSAN 을 쓰는 클러스터가 없습니다 (폴트 도메인 없음)."
    asked = policies_in_request(request)
    lines = []
    arch_notes = []
    for cluster, (fds, hosts, configured, esa) in counts.items():
        unit = f"FD {fds}개(호스트 {hosts}대)" if configured else f"폴트 도메인 미구성(호스트 {hosts}대가 각자 FD)"
        verdicts = vsan_policy_verdicts(fds, esa, hosts)
        if asked:
            verdicts = [v for v in verdicts if v["policy"] in asked]
        else:
            # FTT=3 (seven domains) is rare enough to leave to the note; four
            # policies already fill a 1000-character answer.
            verdicts = [v for v in verdicts if v["needs"] <= 6]
        if any(v["policy"].startswith("RAID-5") for v in verdicts):
            arch_notes.append("ESA(RAID-5 2+1·4+1)" if esa is True else "OSA(RAID-5 3+1)" if esa is False
                              else "OSA 기준(ESA 면 RAID-5 는 3)")
        ok = [f"{v['policy']}({v['needs']})" for v in verdicts if v["usable"]]
        no = [f"{v['policy']}({v['needs']})" for v in verdicts if not v["usable"]]
        lost = [f"{v['policy']} {v['after_one_lost']}" for v in verdicts if v["usable"]]
        parts = []
        if ok:
            parts.append("가능 " + "·".join(ok))
        if no:
            parts.append("불가 " + "·".join(no))
        if lost:
            parts.append("FD 1개 상실 시 " + ", ".join(lost))
        lines.append(f"{cluster}: {unit} — " + " · ".join(parts) + ".")
    arch = f"; {' / '.join(dict.fromkeys(arch_notes))}" if arch_notes else ""
    return " ".join(lines) + f" (괄호=필요 FD 수{arch})"


UPTIME_ORDER_CHIPS = ("최근 켜진 VM 순으로 보여줘", "오래 켜진 VM 순으로 보여줘")
UPTIME_SORTED_NOTE = " — 표는 요청한 정렬 순서"


def uptime_first(rows: Any) -> Tuple[Any, Any]:
    """The VMs the uptime first line names: the first powered-on VM with a power-on time, and the first whose guest
    uptime was read -- in the rows' order."""
    if not isinstance(rows, list):
        return (None, None)
    on = [r for r in rows if isinstance(r, dict) and r.get("power_state") == "poweredOn" and r.get("powered_on")]
    read = [r for r in on if r.get("guest_uptime")]
    return (on[0].get("name") if on else None, read[0].get("name") if read else None)


def _uptime_table_label(on: List[Dict[str, Any]]) -> str:
    """What the table's first powered-on VM is among the powered-on VMs, read from the times themselves (#764 K-51):
    "YYYY-MM-DD HH:MM <zone>" in one zone sorts as text."""
    first = str(on[0].get("powered_on"))
    times = [str(r.get("powered_on")) for r in on]
    if len(set(times)) > 1 and first == max(times):
        return "가장 최근 켜진 VM "
    if len(set(times)) > 1 and first == min(times):
        return "가장 오래 켜진 VM "
    return "표의 첫 켜진 VM "


def vm_uptime_headline(rows: List[Dict[str, Any]], name: str = "", request: str = "",
                       universe: Optional[List[Dict[str, Any]]] = None, by_table: bool = False,
                       say_order: bool = True) -> str:
    """The first line of the VM uptime table (2026-11-19).

    One VM: when it was powered on and for how long, and the guest OS's uptime when the guest started
    again inside a VM that stayed on (a guest reboot or a reset -- the cause is not known here). Many: how
    many are on, off and suspended (the whole fleet's counts, not the filtered rows), the first VM of the
    table in the order it was sorted by -- one reading of the sentence for both (vim_client.uptime_order;
    they disagreed in review R1-H2) -- and the VMs whose guest restarted. Only the most recent power-on is
    in vCenter's runtime; earlier ones are events, which this answer does not read."""
    if name and len(rows) == 1:
        r = rows[0]
        who = r.get("name")
        if r.get("power_state") == "suspended":
            return f"{who}: 지금 일시 중지(suspended) 상태입니다 — 켜진 시간을 세지 않습니다."
        if r.get("power_state") != "poweredOn":
            return (f"{who}: 지금 {r.get('on_for') or '꺼짐'} — 꺼진 VM 은 마지막으로 켜진 시각이 runtime 에 남지 않습니다"
                    "(전원 이력은 vCenter 이벤트에 있음).")
        if r.get("on_for") == "읽지 못함" or not r.get("powered_on"):
            return f"{who}: 켜져 있지만 vCenter 가 마지막 전원 켜진 시각(bootTime)을 주지 않았습니다 — 시각은 확인 못 함."
        line = f"{who}: {r.get('powered_on')} 에 전원이 켜져 {r.get('on_for')}째 켜져 있습니다"
        if r.get("guest_restarted"):
            line += (f" — 게스트 OS 는 그 뒤 다시 시작돼 {r.get('guest_uptime')}째 가동 중"
                     "(VM 전원은 그대로 — 게스트 재부팅 또는 리셋)")
        elif r.get("guest_uptime"):
            line += f"(게스트 OS 가동 {r.get('guest_uptime')})"
        return line + "."
    every = universe if universe else rows
    lit = sum(1 for r in every if r.get("power_state") == "poweredOn")
    off = sum(1 for r in every if r.get("power_state") == "poweredOff")
    paused = sum(1 for r in every if r.get("power_state") == "suspended")
    unread = sum(1 for r in every if r.get("on_for") == "읽지 못함")
    parts = [f"켜진 VM {lit}대 · 꺼진 VM {off}대" + (f" · 일시 중지 {paused}대" if paused else "")]
    on = [r for r in rows if r.get("power_state") == "poweredOn" and r.get("powered_on")]
    if on:
        first = on[0]
        read = [r for r in on if r.get("guest_uptime")]
        if by_table:
            # The model's sort put the rows in another order than the sentence's: name the table's first VM for
            # what it is, and say the order is the requested sort's (#764 K-51).
            parts.append(_uptime_table_label(on)
                         + f"{first.get('name')}({first.get('powered_on')}, {first.get('on_for')}째"
                         + (f"{UPTIME_SORTED_NOTE})" if say_order else ")"))
        elif uptime_wants_reboot(request) and read:
            # The first VM whose guest uptime was read: one without it is ordered by its power-on time and
            # read "게스트 OS 가동이 가장 짧은 VM b(게스트 OS 가동 확인 못 함 …)" (review R2 low).
            short = read[0]
            parts.append(f"게스트 OS 가동이 가장 짧은 VM {short.get('name')}(게스트 OS 가동 {short.get('guest_uptime')}"
                         f", VM 전원은 {short.get('powered_on')} 부터)")
        else:
            parts.append(("가장 최근 켜진 VM " if uptime_wants_recent(request) else "가장 오래 켜진 VM ")
                         + f"{first.get('name')}({first.get('powered_on')}, {first.get('on_for')}째)")
    restarted = [str(r.get("name")) for r in every if r.get("guest_restarted")]
    if restarted:
        parts.append(f"VM 전원은 그대로인데 게스트 OS 가 다시 시작된 VM {len(restarted)}대("
                     + ", ".join(restarted[:3]) + (f" 외 {len(restarted) - 3}대" if len(restarted) > 3 else "") + ")")
    if unread:
        parts.append(f"켜진 시각을 읽지 못한 VM {unread}대")
    line = " · ".join(parts) + ". (마지막 전원 켜진 시각 = vCenter runtime.bootTime, 게스트 OS 가동 = VMware Tools)"
    if _UPTIME_PERIOD.search(request or ""):
        # "어제 재부팅된 VM" is not filtered to yesterday -- say so, rather than let the order read as one (A on #741).
        line += " 기간으로 거르지 않고 순서로만 보여 줍니다 — 그 전 전원·재부팅 이력은 vCenter 이벤트에 있습니다."
    return line


_UPTIME_PERIOD = re.compile(r"어제|그제|오늘|지난\s*\S+|이번\s*주|일주일|\d+\s*(?:일|주|시간|개월|달)\s*(?:간|동안|이내|안|전|넘)|"
                            r"yesterday|today|last\s+(?:week|day|month)|past\s+\d+", re.I)
def vsan_cmmds_headline(rows: List[Dict[str, Any]], request: str = "") -> str:
    """Per vSAN cluster: who is master and backup, how many agents, from the hosts' own answers (2026-11-19).

    Says what the rows say and nothing more: a host vCenter could not ask is counted as unconfirmed
    with its reason, a state that is no role is named as that state, two masters are named as a
    suspected partition, no master as "not confirmed", and the master's view once -- its count when it
    is short or holds outsiders, or the lost hosts it still lists. Agents are counted, not named, and
    long name lists end in "외 N대": spelling out 128 agents took the answer past its cap (R1-3).
    Hosts outside any cluster (a witness) get their own line and no "no master" verdict (R1-6)."""
    by = vsan_cmmds_by_cluster(rows)
    lines = []
    # A host the sentence names: its role first, whatever the counts hide (review R2-N2).
    for r in cmmds_named_rows(rows, request)[:3]:
        lines.append(f"{_short(r.get('host'))}: {r.get('cmmds_role')} — {r.get('cluster')}.")
    for cluster, roles in by.items():
        mine = [r for r in rows if r.get("cluster") == cluster]
        parts = []
        if roles["master"]:
            parts.append("마스터 " + ", ".join(roles["master"]))
        if roles["backup"]:
            parts.append("백업 " + _names(roles["backup"]))
        if roles["agent"]:
            parts.append(f"에이전트 {len(roles['agent'])}대")
        if roles["other"]:
            parts.append(f"그 밖의 상태 {len(roles['other'])}대(" + _names(roles["other"]) + ")")
        unknown = [r for r in mine if str(r.get("cmmds_role") or "").startswith("확인 못 함")]
        if unknown:
            whys = [f"{_short(r.get('host'))} — {str(r.get('cmmds_role'))[len('확인 못 함 ('):].rstrip(')')}" for r in unknown]
            parts.append(f"확인 못 함 {len(unknown)}대(" + "; ".join(whys[:3])
                         + (f" 외 {len(whys) - 3}대" if len(whys) > 3 else "") + ")")
        line = f"{cluster}: " + " · ".join(parts)
        if cluster == NO_CLUSTER:
            lines.append(line + f" ({_names([_short(r.get('host')) for r in mine])})"
                         " — 어느 클러스터에도 속하지 않은 vSAN 호스트(witness 일 수 있음).")
            continue
        if len(roles["master"]) > 1:
            line += f" — 마스터가 {len(roles['master'])}개: 호스트끼리 나뉜(파티션) 것으로 보임"
        elif not roles["master"]:
            line += " — 마스터를 확인하지 못함"
        seen = next((str(r.get("members_seen") or "") for r in mine if r.get("cmmds_role") == "마스터"), "")
        if len(roles["master"]) == 1 and seen:
            # Both can hold at once: a stretched cluster's witness and a host vCenter lost (review R2-L3).
            in_vsan = [_short(r.get("host")) for r in unknown if r.get("members_seen") == "마스터에 보임"]
            said = []
            if "안 보임" in seen or "밖" in seen:
                said.append(seen)
            if in_vsan:
                said.append(("" if said else seen.split(" ")[0] + " ")
                            + f"— vCenter 와 끊긴 {_names(in_vsan)} 도 vSAN 멤버로는 보임")
            if said:
                line += " · 마스터가 보는 멤버 " + " ".join(said)
        lines.append(line + ".")
    return " ".join(lines) + " (각 호스트의 vSAN 상태 조회 = esxcli vsan cluster get 과 같은 값)"


def _names(names: List[str], keep: int = 3) -> str:
    return ", ".join(names[:keep]) + (f" 외 {len(names) - keep}대" if len(names) > keep else "")


def _short(name: Any) -> str:
    return str(name or "").split(".")[0]


# Column order the sweep tables keep under a cut (2026-11-02): the asked-about
# columns first, the ones a reader can live without last.
_SWEEP_FIRST_COLUMNS = {
    "host_builds": ["name", "version", "build", "cluster", "connection_state", "product"],
    # Physical NICs (2026-11-21): the host and what is wrong stay to the last (at 1000 the generic fit kept host and
    # vmnic and gave up the status -- a list of NIC names); the counts the status cell already says and the driver go
    # first. The first line names the NICs that are marked.
    "host_pnics": ["host", "status", "vmnic", "link", "vswitch", "rx_errors", "tx_errors", "rx_drops", "tx_drops",
                   "driver"],
    "vsan_fault_domains": ["cluster", "fault_domain", "hosts", "host_names"],
    "vm_uptime": ["name", "powered_on", "on_for", "guest_uptime", "power_state", "host", "guest_restarted"],
    "vsan_cmmds": ["cluster", "host", "cmmds_role", "members_seen", "connection_state", "vsan_health"],
    "login_failures": ["time", "user", "kind", "ip", "host", "message", "event_type"],
    "vm_tools": ["name", "version_status", "version", "power_state", "host", "guest_OS", "tools_status", "running"],
    # Storage paths (2026-11-21): under 1500 the fit dropped `host` and `device` and kept the counts -- rows nobody
    # could place. Which device on which host and what is wrong with it stay; the counts the status already says go first.
    "host_storage_paths": ["host", "status", "datastore", "device", "dead", "paths", "active", "standby"],
}


# The Tools first line counts versions only when the question is about them
# ("Tools 버전 현황", "오래된", "업그레이드"); a plain "tools" list keeps the
# generic count line (the routing baseline reads it).
_TOOLS_VERSION_ASK = re.compile(r"tools\s*(?:버전|version)|vmtools|현황|오래된|구버전|outdated|업그레이드|upgrade"
                                r"|미설치|notinstalled|분포|최신", re.I)


def tools_headline(rows: List[Dict[str, Any]], universe: List[Dict[str, Any]], request: str = "") -> str:
    """"VM 188대 — 업그레이드 필요 59, 미설치 27, 최신 102, 게스트 관리(open-vm-tools) 0."
    over every VM, with "중 N대 해당" when the table is a subset (sweep C)."""
    if not (_TOOLS_VERSION_ASK.search(request or "") or low_tools_sentence(request)):
        return ""
    # One host asked for: its VMs are the whole, not the inventory's 188.
    universe = tools_host_filter(universe, request)
    c = tools_version_counts(universe)
    host = tools_host_in_request(request)
    hosts = {str(r.get("host") or "") for r in universe if r.get("host")}
    who = f"{next(iter(hosts)) if len(hosts) == 1 else host} 의 VM" if host else "VM"
    sub = f" 중 {len(rows)}대 해당" if len(rows) != len(universe) else ""
    return (f"{who} {len(universe)}대{sub} — 업그레이드 필요 {c['need_upgrade']}, 미설치 {c['not_installed']}, "
            f"최신 {c['current']}, 게스트 관리(open-vm-tools) {c['unmanaged']}.")


# The version-mix line: the whole-stack words, or ESXi versions by host.
_ASKS_BUILD_MIX = re.compile(ASKS_WHOLE_STACK.pattern + r"|esxi\s*(?:버전|version)|호스트별", re.I)


def host_build_headline(rows: List[Dict[str, Any]], name: str = "", request: str = "") -> str:
    """"ESXi 버전 1종 — 9.0.0 build 24755229 ×4 · vCenter: … build …" (sweep D); ❗ when
    the hosts are on more than one build. Only for the build/upgrade/vCenter
    wording: "호스트 버전" keeps the generic line of the baseline."""
    if name and len(rows) == 1 and not is_vcenter_row(rows[0]):
        r = rows[0]
        return f"{r.get('name')}: {r.get('product') or '?'} (버전 {r.get('version') or '?'}, 빌드 {r.get('build') or '?'})."
    if not _ASKS_BUILD_MIX.search(request or ""):
        return ""
    mix = host_build_mix(rows)
    vc = next((r for r in rows if is_vcenter_row(r)), None)
    parts = []
    if mix:
        mark = "❗ " if len(mix) > 1 else ""
        parts.append(f"{mark}ESXi 버전 {len(mix)}종 — " + ", ".join(f"{label} ×{n}" for label, n in mix))
    if vc:
        parts.append(f"vCenter: {vc.get('product') or '?'} build {vc.get('build') or '?'}")
    line = " · ".join(parts) + "."
    if len(mix) > 1:
        line += " 호스트 빌드가 섞여 있습니다."
    return line + " 최신 버전·VMSA 대조는 적재된 KB/릴리스 노트가 있을 때만 합니다."


# 문장이 "이것으로 걸러 달라" 고 말하는 낱말과, 그 값이 담길 열 이름의 조각. 열이 있으면 질문은
# 답이 된 것이고, 없으면 거르지 못한 것이다(name_search_headline).
# What a sentence asks to filter by, and the column fragment that would carry it.
_VM_FILTER_SUBJECTS = (
    (r"리소스\s*풀|resource\s*pool", "resource_pool", "리소스풀"),
    (r"메모리|memory|\bram\b", "memory", "메모리"),
    (r"\bv?cpu\b|프로세서", "cpu", "CPU"),
    (r"디스크|disk|스토리지|storage", "disk", "디스크"),
    (r"게스트|guest|windows|linux|ubuntu|centos|rhel", "guest", "게스트 OS"),
    (r"데이터스토어|datastore", "datastore", "데이터스토어"),
)


def name_search_unanswered(rows: List[Dict[str, Any]], request: str = "") -> List[str]:
    """The subjects the sentence asked to filter by that no column of `rows` carries; [] for a real name search.

    The verdict as data (#240 cause 1), so the once-key and the later-page tail are decided from it rather than
    from the shape of the headline's Korean. `rows` must be the rows as the answer shows
    them -- after `_merge_fleet`'s join, `enrich_rows` and the thresholds -- or a column that does answer the
    sentence ("리소스풀에 포함된 VM 보여줘" -> resource_pool) is missed (159 h, 2026-11-03).
    """
    if name_needle(request):
        return []
    # Judge by the table's columns: say so only when the sentence asked to filter by something
    # no column carries, never when a column already answers it.
    columns = {str(k).lower() for r in rows[:1] for k in r}
    return [label for pattern, column, label in _VM_FILTER_SUBJECTS
            if re.search(pattern, request or "", re.IGNORECASE)
            and not any(column in c for c in columns)]


def name_search_headline(rows: List[Dict[str, Any]], request: str = "") -> str:
    """이름 부분 검색인데 찾을 말을 못 뽑았으면 그렇게 말한다.

    `vm_name_search` 의 required 를 넓히면서("서버"·"이름") 새 어순이 통과하기 시작했는데,
    `_name_refine` 의 어순 패턴이 그만큼 넓지 않아 "test 들어간 이름 보여줘" 가 거르지 않은
    VM 188대 중 20대를 평범한 머리말로 답했다(QA 2026-11-03, F2). 어순은 아래에서 넓혔고,
    그래도 못 뽑는 문장이 남으면 표를 주되 거르지 못했다고 말한다.
    Say when a name search could not read what to search for, instead of answering with every VM.
    """
    if name_needle(request):
        return ""
    # 문장이 이름을 말하지 않았으면 이름 검색이 아니다. "리소스풀에 포함된 VM 보여줘" 는 질문에
    # 맞게 답하는데도 "다시 물어봐 주세요" 가 붙었다 -- 맞게 답하고 다시 물으라는 것은 규칙 2
    # ("한 질문 한 호출")에 역행한다(QA 2026-11-03, N4).
    # Without a name word the sentence is not a name search: the hint was landing on answers
    # that had already answered the question.
    # 문장이 거를 값을 말했는데 표에 그 열이 없으면, 거르지 않은 목록을 거른 것처럼 내놓는 꼴이
    # 된다. "메모리 64GB 포함 VM 목록" 과 "Windows 포함 VM 보여줘" 가 이름/전원 두 열짜리 전체
    # 목록으로 나갔다 -- 읽는 사람은 그 15대가 64GB 라고 읽는다(159 f, 2026-11-03). 반면
    # "리소스풀에 포함된 VM 보여줘" 는 resource_pool 열이 답을 담고 있으므로 말할 것이 없다.
    # 문장 모양이 아니라 표의 열로 판정한다 -- 같은 종류의 오판을 세 번 되풀이한 뒤의 규칙이다.
    # The verdict itself is name_search_unanswered (#240): the sentence below is made from it.
    unanswered = name_search_unanswered(rows, request)
    if unanswered:
        return (f"{' · '.join(unanswered)} 로는 거르지 못했습니다 — 아래는 거르지 않은 VM "
                f"{len(rows)}대입니다. 이름으로 찾으려면 "
                f'"이름에 <찾을 말> 들어간 VM 보여줘" 로 물어봐 주세요.')
    if not re.search(r"이름|name", request or "", re.IGNORECASE):
        return ""
    return (f"문장에서 찾을 이름을 뽑지 못해 거르지 않은 VM {len(rows)}대를 보여 드립니다. "
            f'"이름에 <찾을 말> 들어간 VM 보여줘" 처럼 다시 물어봐 주세요.')


def unfiltered_once_key(request: str) -> str:
    """The `said_before` key for the "거르지 못했습니다" verdict: one per SENTENCE, not per subject.

    "Windows 포함 VM 보여줘" and "Linux 포함 VM 보여줘" share the subject (게스트 OS) but not the answer's
    claim -- both tables are the same unfiltered 188 VMs, and the second one said nothing, so the reader took
    it as filtered (159, #241 a). The key was built by parsing the rendered Korean back; it is built from the
    question now. Asking the very same sentence again stays quiet; a different value is a different claim.
    """
    return "unfiltered:" + re.sub(r"\s+", " ", (request or "").strip().lower())


def portgroup_headline(rows: List[Dict[str, Any]], request: str = "", key: str = "") -> str:
    """문장이 부른 포트그룹이 표에 없으면 그렇게 말한다.

    "mgmt-pg 분산 포트그룹 보여줘" 가 랩에 없는 이름인데도 VM 109대의 네트워크 표로 나갔다
    (159, 2026-11-03). 그 표에는 물어본 이름이 한 줄도 없다 -- 분산 스위치 쪽과 같은 결함이다.
    Say when the port group the sentence names is in none of the rows.
    """
    if key == "vm_network":
        names = sorted({n for r in rows for n in (r.get("networks") or [])})
        others = [str(r.get("name") or "") for r in rows]        # 이 표의 VM 이름 / the VMs in it
    else:
        names = sorted({str(r.get("name") or "").strip() for r in rows if str(r.get("name") or "").strip()})
        # 이 표가 아는 스위치 이름도 포트그룹 후보가 아니다 -- vm_network 쪽에서 VM 이름을
        # 제외하는 것과 같은 이유다(159 f, 2026-11-03).
        # The switches this table names are not port groups either.
        others = [str(r.get("switch") or "") for r in rows]
    missing = portgroup_name_in_request(request, names, others)
    if not missing:
        # 수량은 일반 머리말이 "전체 4개 중 3개가 해당합니다" 로 이미 말한다 -- 거기에는 걸러진
        # 개수가 들어 있고, 여기서 len(names) 로 다시 쓰면 그 사실을 잃는다. 랩에서 본
        # "29 of 33 matched, showing 15." 는 같은 숫자를 모델이 영어 필드에서 읽은 것이고
        # (같은 질문이 e30f1cf 에서는 한국어로 나왔다), 코드가 바뀐 결과가 아니다.
        # The generic line already states matched-of-total; re-stating it here would drop that.
        return ""
    have = ", ".join(names[:6]) + (" 외" if len(names) > 6 else "")
    if key == "vm_network":
        # 이 표는 "VM 이 붙어 있는 네트워크" 다. VM 이 하나도 없는 포트그룹(vMotion·vSAN·관리
        # VMkernel PG)은 애초에 들어 있지 않으므로 "없습니다" 라고 단정하면 있는 것을 없다고 하는
        # 것이 된다 -- 정상 구성에서 흔하다(QA 2026-11-03, F3). 판정 근거를 밝히고 목록을 가리킨다.
        # This table is "networks VMs are attached to": a port group with no VM is absent by design,
        # so a flat "it does not exist" would call a normal configuration missing.
        return (f"'{missing}' 은(는) VM 이 붙어 있는 네트워크 {len(names)}개 중에는 없습니다"
                f"(VM 이 없는 포트그룹은 이 표에 나오지 않습니다). 붙어 있는 것: {have}. "
                f'포트그룹 전체는 "분산 포트그룹 목록 보여줘" 로 봅니다.')
    return (f"'{missing}' 이라는 이름의 포트그룹이 없습니다. "
            f"이 vCenter 의 포트그룹 {len(names)}개: {have}. 아래 표는 그 전체입니다.")


def dvs_headline(rows: List[Dict[str, Any]], request: str = "") -> str:
    """이름을 말했는데 그 이름의 스위치가 없으면 그렇게 말한다.

    REST 에 스위치 엔드포인트가 없어 이름이 붙어도 전수 조회로 답하는데(#221), 그 이름이 없을 때
    "분산 스위치 4개를 표시합니다" 만 나가면 운영자는 그중 하나가 자기가 물은 것이라고 읽는다. 랩에
    vDS 가 4개이고 물어본 이름은 그중 없었다(159, 2026-11-03).
    Say when the named switch is not among the rows: the plain count reads as "one of these is yours".
    """
    missing = switch_name_in_request(request, rows)
    if not missing:
        return ""
    # 전수 조회를 전부 읽은 뒤이므로 "없다" 는 확인된 사실이다. 있는 이름을 함께 적어 두면
    # 운영자가 한 번 더 묻지 않는다 -- 159 에서는 그 이름이 없다는 말이 없어 표의 넷 중 하나를
    # 자기 것으로 읽게 되어 있었다(2026-11-03).
    # Having read the whole sweep, "not there" is verified; the names that are save another turn.
    names = [str(r.get("name") or "").strip() for r in rows if str(r.get("name") or "").strip()]
    have = ", ".join(names[:6]) + (" 외" if len(names) > 6 else "")
    return (f"'{missing}' 이라는 이름의 분산 스위치가 없습니다. "
            f"이 vCenter 의 분산 스위치 {len(names)}개: {have}. 아래 표는 그 전체입니다.")


def cluster_hosts_headline(rows: List[Dict[str, Any]], request: str = "") -> str:
    """"<클러스터> 클러스터의 ESXi 호스트 4대." -- 그리고 그 이름으로 좁혀지지 않았으면 그렇게 말한다.

    `_host_build_refine` 은 그 이름의 호스트가 하나도 없으면 빈 표를 "없음" 으로 말하지 않으려고 전체를
    준다(규칙 1). 그런데 머리말이 그것을 말하지 않으면 "전체 5대 중 4대가 해당합니다" 가 되어, 묻지도 않은
    클러스터의 호스트를 물어본 클러스터의 것으로 단정한다 -- 빈 표보다 나쁘다. 클러스터 이름 오타나
    리네임에서 조용히 틀린다(QA V1 on #220, 2026-11-03).
    The refine gives the whole table rather than an empty one; unsaid, that reads as "those 4 are yours".
    """
    hosts = [r for r in rows if not is_vcenter_row(r)]
    if not hosts:
        return ""
    present = sorted({str(r.get("cluster") or "").strip() for r in hosts if str(r.get("cluster") or "").strip()})
    named = cluster_name_in_request(request)
    mix = host_build_mix(hosts)
    tail = ""
    if len(mix) > 1:
        tail = (" ❗ ESXi 버전 " + str(len(mix)) + "종 — " + ", ".join(f"{label} ×{n}" for label, n in mix)
                + ". 호스트 빌드가 섞여 있습니다. 최신 버전·VMSA 대조는 적재된 KB/릴리스 노트가 있을 때만 합니다.")
    if named and not any(str(r.get("cluster") or "").strip().lower() == named.lower() for r in hosts):
        return (f"'{named}' 이름의 클러스터에 속한 호스트가 없어, 이 vCenter 의 ESXi 호스트 {len(hosts)}대를 "
                f"모두 보여 드립니다(표의 클러스터: {', '.join(present) or '미상'}). 이름을 확인해 주세요."
                + tail)
    if len(hosts) == 1:
        # 한 대로 좁혀진 표에 "호스트 1대 — 클러스터 1개" 는 물어본 이름도, 물어본 버전도 말하지
        # 않는다("esx11 ESXi 버전과 클러스터 확인해줘", QA 2026-11-03, F14).
        # Narrowed to one: name it and say the version that was asked for.
        one = hosts[0]
        return (f"{one.get('name')}: {one.get('product') or '?'} "
                f"(버전 {one.get('version') or '?'}, 빌드 {one.get('build') or '?'}, "
                f"클러스터 {one.get('cluster') or '미상'}).")
    if named:
        mine = [r for r in hosts if str(r.get("cluster") or "").strip().lower() == named.lower()]
        return f"{named} 클러스터의 ESXi 호스트 {len(mine)}대." + tail
    return f"ESXi 호스트 {len(hosts)}대 — 클러스터 {len(present)}개({', '.join(present) or '미상'})." + tail


def evc_line(rows: List[Dict[str, Any]]) -> str:
    """The answer to "is EVC on?" as the first sentence: per cluster off, the mode key, or not read.

    The table had no EVC column, so the model wrote "EVC 여부를 확인할 수 있는 정보가 제공되지 않습니다" under
    it (#591, 159 2026-11-13) -- next time it may as well write "on". The server says it first."""
    def one(r):
        evc = r.get("evc")
        if evc == "off":
            return f"{r['name']} 꺼짐(off)"
        return f"{r['name']} 켜짐({evc})" if evc else f"{r['name']} 읽지 못함(not read)"
    shown = [one(r) for r in rows[:6]]
    more = f" 외 {len(rows) - 6}개(표 참조)" if len(rows) > 6 else ""
    return f"EVC 모드(EVC mode): {', '.join(shown)}{more}."


def physical_headline(key: str, rows: List[Dict[str, Any]], name: str = "",
                      request: str = "", peers: Optional[List[Dict[str, Any]]] = None,
                      universe: Optional[List[Dict[str, Any]]] = None) -> str:
    """The Korean first line for the physical-layer sweeps.

    The generic line ("호스트 8개를 표시합니다") counts uplink rows as hosts
    and says nothing a reader wants first: which server model, which
    switches. These two sweeps get their own sentence (2026-10-16).

    Args:
        key: the fleet query key.
        rows: the shaped rows after refine and name selection.
        name: the one host asked for, when the question named one.
        universe: the rows before the refine, for lines that count the
            whole fleet while the table shows the matches (Tools, sweep C).

    Returns:
        The headline, or "" for any other query.
    """
    if not isinstance(rows, list) or not rows or key not in ("host_hardware", "host_uplinks", "host_vmk", "host_certs",
                                                             "host_storage_paths",
                                                             "clusters", "vsan_fault_domains", "vsan_cmmds", "vm_uptime", "vm_tools",
                                                             "host_builds",
                                                             "cluster_hosts", "dvs_list",
                                                             "vm_network", "dvportgroup_list",
                                                             "vm_name_search"):
        return ""
    if key == "host_storage_paths":
        return storage_path_headline(rows, name, request)
    if key == "vsan_fault_domains":
        return vsan_fd_headline(rows, request)
    if key == "vm_uptime":
        return vm_uptime_headline(rows, name, request, universe)
    if key == "vsan_cmmds":
        return vsan_cmmds_headline(rows, request)
    if key == "vm_tools":
        return tools_headline(rows, universe if universe is not None else rows, request)
    if key == "dvs_list":
        return dvs_headline(rows, request)
    if key == "vm_name_search":
        return name_search_headline(rows, request)
    if key in ("vm_network", "dvportgroup_list"):
        return portgroup_headline(rows, request, key)
    if key == "cluster_hosts":
        # 제 머리말이 없으면 일반 머리말로 떨어지고, `_subject_label` 이 "host" 보다 "cluster" 를 먼저
        # 맞춰 호스트 표 위에 "클러스터 5대를 표시합니다" 가 붙는다 -- 수량도 주체도 틀리다. 게다가
        # 좁혀지지 않았다는 사실을 말할 자리가 없어 "전체 5대 중 4대가 해당합니다" 로 단정했다
        # (QA V1·V2 on #220, 2026-11-03). `host_build_headline` 은 빌드 낱말이 있을 때만 말하므로
        # "클러스터에 포함된 호스트 상세" 에는 빈 문자열을 준다.
        # Its own line: the generic one called hosts clusters and had nowhere to say the table was not
        # narrowed, and host_build_headline only speaks for build/upgrade wording.
        return cluster_hosts_headline(rows, request)
    if key == "host_builds":
        return host_build_headline(rows, name, request)
    if key == "clusters":
        hosts = sum(r["hosts"] for r in rows if isinstance(r.get("hosts"), int))
        vms = sum(r["vms"] for r in rows if isinstance(r.get("vms"), int))
        bad = [r["name"] for r in rows if str(r.get("status") or "") in ("red", "yellow")]
        if name and len(rows) == 1:
            r = rows[0]
            def v(col):                     # "" (not read) is "?"; 0 hosts is 0 (A's L1 on #142)
                return "?" if r.get(col) in ("", None) else r.get(col)
            return ((evc_line(rows) + " " if asks_evc(request or "") else "")
                    + f"{r['name']}: 호스트 {v('hosts')}대, VM {v('vms')}대, CPU {v('cpu_GHz')} GHz, "
                    f"메모리 {v('memory_GB')} GB, DRS {v('drs')}, HA {v('ha')}, 상태 {v('status')}.")
        unread = [r["name"] for r in rows if r.get("vms") in ("", None)]
        line = f"클러스터 {len(rows)}개 — 호스트 {hosts}대, VM {vms}대."
        if asks_evc(request or ""):
            line = evc_line(rows) + " " + line
        if unread:                       # the sum silently left them out otherwise (QA B-2)
            line += f" VM 수를 읽지 못한 클러스터 {len(unread)}개({', '.join(unread)})."
        return line + (f" 상태 주의: {', '.join(bad)}." if bad else "")
    if key == "host_certs":
        # A's review of #130 (M1): under lean the 16K model sees the table alone, so the first line
        # carries what is read first -- the soonest expiry and its mark; one host asked, its own date.
        dated = [r for r in rows if r.get("days_left") != ""]
        flagged = [str(r.get("host", "")).split(".")[0] for r in rows if str(r.get("status") or "").startswith("❗")]
        if name and len(rows) == 1:
            r = rows[0]
            if r.get("days_left") == "":
                return f"{r.get('host')} 인증서: {r.get('status') or '알 수 없음'}."
            return (f"{r.get('host')} 인증서 만료 {r.get('expires')} ({r.get('days_left')}일, {r.get('status')})"
                    f" · 발급자 {r.get('issuer') or '미상'}.")
        issuers = sorted({r.get("issuer") for r in rows if r.get("issuer")})
        lead = (f"가장 빠른 만료 {dated[0].get('host')} {dated[0].get('expires')} ({dated[0].get('days_left')}일, {dated[0].get('status')})"
                if dated else "만료일을 읽은 호스트 없음")
        more = f" · ❗ {len(flagged)}대 ({', '.join(flagged)})" if len(flagged) > 1 else ""
        return f"호스트 {len(rows)}대 인증서 — {lead}{more} · 발급자 {' / '.join(issuers) if issuers else '미상'}."
    if key == "host_vmk":
        hosts = {r.get("host") for r in rows}
        short = lambda r: str(r.get("host", "")).split(".")[0]       # noqa: E731
        asks_subnet = bool(_ASKS_SUBNET.search(request or ""))
        who = f"{name}" if name and len(hosts) == 1 else f"호스트 {len(hosts)}대"
        if asks_subnet and len(rows) == 1:
            # "esx11 vmk1 서브넷 마스크 알려줘": the answer is the one line.
            r = rows[0]
            net = vmk_subnet(r)
            addr, prefix = vmk_address(r)
            if r.get("mask"):
                mask = f"마스크 {r.get('mask')}" + (f" (/{prefix})" if prefix is not None else "")
            elif prefix is not None:
                mask = f"prefix /{prefix}"               # IPv6 has no dotted mask
            else:
                mask = "마스크 없음"
            # F5's /30 on .24 makes the vmk's own address the network
            # address of its subnet: worth one word (QA on #36).
            edge = ""
            try:
                iface = ipaddress.ip_interface(f"{addr}/{prefix}") if addr and prefix is not None else None
                if iface and iface.version == 4 and iface.network.prefixlen <= 30:
                    if iface.ip == iface.network.network_address:
                        edge = " — IP 가 이 서브넷의 네트워크 주소입니다"
                    elif iface.ip == iface.network.broadcast_address:
                        edge = " — IP 가 이 서브넷의 브로드캐스트 주소입니다"
            except ValueError:
                pass
            line = (f"{short(r)} {r.get('vmk')}: IP {addr or '없음'}, {mask}"
                    + (f", 서브넷 {net}" if net else "") + edge + f", MTU {r.get('mtu')}.")
        elif asks_subnet:
            by_net: Dict[str, int] = {}
            for r in rows:
                net = vmk_subnet(r) or "마스크 없음"
                by_net[net] = by_net.get(net, 0) + 1
            line = f"{who} VMkernel 어댑터 {len(rows)}개 — " + ", ".join(
                f"{n} ×{c}" for n, c in sorted(by_net.items(), key=lambda kv: (-kv[1], kv[0]))) + "."
        else:
            by_mtu: Dict[str, int] = {}
            for r in rows:
                by_mtu[str(r.get("mtu") or "?")] = by_mtu.get(str(r.get("mtu") or "?"), 0) + 1
            mtu_text = ", ".join(f"MTU {m} ×{n}" for m, n in sorted(by_mtu.items(), key=lambda kv: -kv[1]))
            line = f"{who} VMkernel 어댑터 {len(rows)}개 — {mtu_text}."
        mtu_parts: List[str] = []
        net_parts: List[str] = []
        # The showcase question (F5): which host's vmk is out of line -- larger
        # than its vDS carries, or unlike the other hosts on the same port group.
        over = [r for r in rows if vmk_mtu_mismatch(r)]
        if over:
            mtu_parts.append(" vDS MTU 보다 큰 어댑터: " + ", ".join(
                f"{short(r)} {r.get('vmk')} {r.get('mtu')} (vDS {r.get('vds_mtu')})" for r in over) + ".")
        # Across hosts only: one host's own vmks are not "other hosts" (157:
        # "esx11 VMkernel 어댑터 MTU" compared esx11's vmk50 with its own TEPs).
        odd = vmk_odd_ones(rows) if len(hosts) > 1 else []
        if odd:
            mtu_parts.append(" 같은 포트그룹의 다른 호스트와 다른 MTU: " + ", ".join(
                f"{short(r)} {r.get('vmk')} {r.get('mtu')} ({r.get('_group')}, 나머지 {r.get('_common')})"
                for r in odd) + ".")
        # An even split has no "rest": both sides by name (showcase F5 is
        # esx08·esx11 at 9000 against esx09·esx10 at 1500, QA on #25).
        split = vmk_split_portgroups(rows) if len(hosts) > 1 else []
        if split:
            mtu_parts.append(" 같은 포트그룹 안에서 MTU 가 갈림: " + "; ".join(
                f"{pg}: " + ", ".join(f"MTU {mtu} = {'·'.join(hs)}" for mtu, hs in sides)
                for pg, sides in split) + ".")
        # Subnets the same way (#25 follow-up, F5: a /30 inside the others' /24).
        nets = vmk_subnet_splits(rows) if len(hosts) > 1 else []
        if nets:
            net_parts.append(" 같은 포트그룹 안에서 서브넷이 갈림: " + "; ".join(
                f"{pg}: " + ", ".join(f"{net} = {'·'.join(hs)}" for net, hs in sides)
                for pg, sides in nets) + ".")
        # One host asked for: its rows only, but say what the other hosts on
        # the same port groups run, or the comparison is lost.
        if name and len(hosts) == 1 and peers:
            host = str(next(iter(hosts)))
            label = vmk_labeler(peers)
            mine = {label(r): r.get("mtu") for r in rows if label(r)}
            # Only the port groups of the rows shown ("esx11 vmk1 …" is vmk1's).
            seen = [(pg, sides) for pg, sides in vmk_peers(peers, host) if pg in mine]
            # Only the hosts that differ (QA2 on #25: "다른 호스트 9000 (esx08·esx10)"
            # beside "이 호스트 9000" read as a difference).
            differ = [(pg, [(mtu, hs) for mtu, hs in sides if mtu != mine.get(pg)]) for pg, sides in seen]
            differ = [(pg, sides) for pg, sides in differ if sides]
            if differ:
                mtu_parts.append((" 같은 포트그룹의 다른 호스트와 MTU 다름: " if asks_subnet
                                  else " 같은 포트그룹의 다른 호스트와 다름: ") + "; ".join(
                    f"{pg} 이 호스트 {mine.get(pg)}, 다른 호스트 "
                    + ", ".join(f"{mtu} ({'·'.join(hs)})" for mtu, hs in sides)
                    for pg, sides in differ) + ".")
            elif seen:
                mtu_parts.append(" 같은 포트그룹의 다른 호스트와 MTU 가 같습니다.")
            mine_nets = [t for t in vmk_subnet_peers(peers, host) if t[0] in mine]
            net_differ = [t for t in mine_nets if t[2]]
            if net_differ:
                net_parts.append(" 같은 포트그룹의 다른 호스트와 서브넷 다름: " + "; ".join(
                    f"{pg} 이 호스트 {own}, 다른 호스트 " + ", ".join(f"{n} ({'·'.join(hs)})" for n, hs in sides)
                    for pg, own, sides in net_differ) + ".")
            elif mine_nets and asks_subnet:
                # NSX TEPs are left out of the comparison (per-cluster pools);
                # say so, or "같습니다" reads as covering them (QA2 on #36).
                tep = any(str(r.get("netstack") or "") in ("vxlan", "hyperbus") for r in rows)
                net_parts.append(" 같은 포트그룹의 다른 호스트와 서브넷이 같습니다"
                                 + (" (NSX TEP 은 비교하지 않음)." if tep else "."))
        return line + "".join(net_parts + mtu_parts if asks_subnet else mtu_parts + net_parts)
    if key == "host_hardware":
        models: Dict[str, int] = {}
        for r in rows:
            label = f"{r.get('vendor', '')} {r.get('model', '')}".strip() or "모델 미상"
            models[label] = models.get(label, 0) + 1
        model_text = " · ".join(f"{m} {n}대" if len(models) > 1 else m
                                for m, n in models.items())
        gpu_hosts = [r for r in rows if r.get("gpus")]
        drivers = sorted({r.get("nvidia_driver") for r in gpu_hosts if r.get("nvidia_driver")})
        if name and len(rows) == 1:
            r = rows[0]
            gpu = f", GPU {r['gpus']}" if r.get("gpus") else ", GPU 없음"
            if r.get("nvidia_driver"):
                gpu += f", NVIDIA 드라이버 {r['nvidia_driver']}"
            return f"{r.get('host')}: {model_text}{gpu}."
        gpu = (f" GPU 장착 {len(gpu_hosts)}대 ("
               + ", ".join(str(r.get("host", "")).split(".")[0] for r in gpu_hosts) + ")."
               if gpu_hosts else " GPU 장착 호스트는 없습니다.")
        # The driver line only when GPUs were the question; a serial-number
        # question does not need it in its first line.
        if drivers and re.search(r"gpu|그래픽|드라이버|driver|vib", (request or "").lower()):
            gpu += f" NVIDIA 드라이버 {' / '.join(drivers)}."
        return f"호스트 {len(rows)}대: {model_text}.{gpu}"
    hosts = {r.get("host") for r in rows}
    switches = sorted({r.get("switch") for r in rows if r.get("switch")})
    models = sorted({r.get("switch_model") for r in rows if r.get("switch_model")})
    blind = sum(1 for r in rows if not r.get("switch"))
    sw = (f"상단 스위치 {', '.join(switches)}" if switches else "LLDP/CDP 이웃 정보 없음")
    if models:
        sw += f" ({' / '.join(models)})"
    tail = f" 이웃 정보 없는 포트 {blind}개." if blind else ""
    who = f"{name}" if name and len(hosts) == 1 else f"호스트 {len(hosts)}대"
    return f"{who} 업링크 {len(rows)}개 — {sw}.{tail}"


def same_object_name(actual: str, wanted: str) -> bool:
    """Does the inventory name `actual` answer to `wanted`?

    Exact match, case-insensitively -- or, when `wanted` has no dot, a match
    on the first DNS label: hosts are registered as "esx09.rainbow.lab" and
    people type "esx09" (2026-10-16: "'esx09' 라는 이름의 호스트를 찾을 수
    없습니다"). The short form never matches a name that is itself undotted
    and different, so "bvx-dev" cannot pick "bvx-dev2".

    Args:
        actual: the name as the inventory holds it.
        wanted: what the user typed, lower-cased by the caller or not.

    Returns:
        True when `actual` is the object the user means.
    """
    a = (actual or "").strip().lower()
    w = (wanted or "").strip().lower().rstrip(".")
    if not a or not w:
        return False
    if a == w:
        return True
    return "." not in w and "." in a and a.split(".", 1)[0] == w


_COLLECTION_NOUNS = ("vm", "가상머신", "가상 머신", "호스트", "host", "esxi",
                     "데이터스토어", "datastore", "클러스터", "cluster",
                     "네트워크", "network", "포트그룹")


def _names_a_collection(request: str) -> bool:
    """Does the sentence name a collection as a whole ("VM 목록", "호스트")?"""
    lowered = (request or "").lower()
    # "네트워크 어댑터" is a VM's NIC, not the network collection (2026-10-19).
    lowered = re.sub(r"네트워크\s*(어댑터|카드|인터페이스)|network\s*(adapters?|interfaces?|cards?)", " ", lowered)
    # A collection word inside a name is not the collection: "no-such-vm01 정보
    # 전부 알려줘" read "vm" out of the name, skipped lifting it, and listed the
    # Supervisor cluster sizes on 159 (BACKLOG #97, 2026-10-19).
    return any(re.search(rf"(?<![a-z0-9_-]){re.escape(w)}(?![a-z0-9_-])", lowered)
               for w in _COLLECTION_NOUNS)


def _only_generic_words_matched(hits) -> bool:
    """Did the search rank on nothing but generic words?

    Generic tokens (list, show, get, size, info) are in every operation, so
    they give the whole catalogue the same score. A top score shared by
    three or more operations means the sentence named nothing -- unless
    the top hit stands alone above the tie (a per-object endpoint such as
    a VM's disks), which the caller reports as "needs a name".

    Args:
        hits: (Operation, score) pairs, best first, as search() returns.

    Returns:
        True when the best score is shared by at least three operations,
        or when the single best hit needs an identifier and everything
        callable below it is such a tie.
    """
    if len(hits) < 3:
        return False
    scores = [round(score, 6) for _, score in hits]
    top = scores[0]
    if scores.count(top) >= 3:
        return True
    if hits[0][0].path_params() and scores[1:].count(scores[1]) >= 3:
        return True
    return False


def _asks_a_power_filter(request: str) -> bool:
    """문장이 전원 상태로 거르는가? ("꺼져 있는 것만")

    Args:
        request: 사용자의 문장.

    Returns:
        켜짐/꺼짐을 조건으로 말하면 True.
    """
    glued = re.sub(r"\s+", "", (request or "").lower())
    return any(w in glued for w in ("켜진", "켜져", "켜있", "꺼진", "꺼져",
                                    "꺼있", "poweredon", "poweredoff",
                                    "전원이켜", "전원이꺼"))


def wants_power_count(request: str) -> bool:
    """"켜진 VM과 꺼진 VM 대수", "VM 전원 상태별 개수": a count by power
    state, not a list.

    Args:
        request: The user's sentence.

    Returns:
        True when it names VMs, a count, and power (켜/꺼/전원/power) and
        no other subject such as Tools or a datastore.
    """
    glued = re.sub(r"\s+", "", (request or "").lower())
    if not any(w in glued for w in ("vm", "가상머신", "머신")):
        return False
    # "CPU 개수" 의 개수는 VM 대수를 묻는 말이 아니다. 열 이름에 붙은
    # 세는 말까지 세면 목록 질문이 집계로 샌다 -- "켜져 있는 VM만 골라서
    # 이름이랑 CPU 개수, 메모리 크기를 표로 정리해줘" 가 전원 상태별 집계표로
    # 돌아왔다.
    if not _COUNTS_VMS.search(glued):
        return False
    if not any(w in glued for w in ("켜", "꺼", "전원", "power")):
        return False
    return not any(w in glued for w in ("tools", "툴", "데이터스토어", "호스트",
                                        "스냅샷", "클러스터", "네트워크"))


_SUBJECTS = (("데이터스토어", "datastore", "스토리지"), ("스냅샷", "snapshot"),
             ("vm", "가상머신"),
             ("호스트", "host", "esxi"), ("클러스터", "cluster"),
             ("네트워크", "network", "포트그룹"), ("tools", "툴즈"),
             ("인증서", "certificate"), ("리소스풀", "리소스 풀", "pool"))


def split_compound(request: str) -> List[str]:
    """Split "A와, B" into its two questions when they are about different
    things.

    Args:
        request: The user's sentence.

    Returns:
        [first, second] when the sentence has a comma or "그리고" and the
        two sides name different subjects (datastore / snapshot / host /
        ...); [] otherwise -- "CPU, 메모리, 디스크" of one VM is one question.
    """
    text = request or ""
    match = re.search(r"\s*(?:,|，|\s그리고\s)\s*(?:그리고\s*)?", text)
    if not match:
        return []
    first = text[:match.start()].strip()
    second = re.sub(r"까지$", "", text[match.end():].strip()).strip()
    if len(first) < 4 or len(second) < 4:
        return []

    def subjects(part: str) -> set:
        lowered = part.lower()
        return {group[0] for group in _SUBJECTS if any(w in lowered for w in group)}

    a, b = subjects(first), subjects(second)
    if not a or not b or a == b or (a & b):
        return []
    # "…데이터스토어 3개와," -- the joining particle belongs to no question.
    first = re.sub(r"(와|과|하고|이랑|랑)$", "", first).strip()
    return [first, second]


def korean_headline(result: Dict[str, Any]) -> str:
    """The first line of the answer, written here so the model pastes it.

    A small model composing that line by itself produced "51대가符合條件하지만"
    -- Korean with Chinese characters in the middle. The numbers are all in
    the result; the sentence might as well be too.

    Args:
        result: A finished list result carrying `matched` and/or `showing`.

    Returns:
        A Korean sentence with the totals, or "" when there is no list.
    """
    shown_n, of_n = _pair(result.get("showing"))
    matched_n, total_n = _pair(result.get("matched"))
    rows = row_count(result.get("data"))
    # VMs and hosts are counted in 대; datastores, networks, clusters in 개.
    # "데이터스토어 20대" is what the model wrote when left to itself.
    used = result.get("used") if isinstance(result.get("used"), dict) else {}
    where = " ".join(str(used.get(k, "")) for k in ("op_id", "path", "source", "query"))
    # The unit is judged on the op id and source only: a vsphere-sdk query
    # key such as "vm_snapshots" or "vms_per_resource_pool" still lists VMs
    # (대), and reading it as 개 was wrong.
    where_unit = " ".join(str(used.get(k, "")) for k in ("op_id", "source"))
    data = result.get("data")
    columns = " ".join(str(c) for c in suggest.columns_of(data)).lower()
    unit = "개" if any(w in where_unit for w in ("datastore", "network", "cluster", "storage_polic",
                                             "datacenter", "folder",
                                             "resource_pool", "snapshot",
                                             "dvs", "dvportgroup", "ntp", "dns", "local_accounts")) \
        or (isinstance(data, list) and data and not any(isinstance(row, dict) for row in data)) \
        or any(c in columns for c in ("free_pct", "capacity", "free_gb",
                                      "vlan", "mtu", "portgroups", "switch")) \
        else "대"
    page = re.match(r"\s*(\d+)-(\d+)\s+of\s+(\d+)", str(result.get("page") or ""))
    if page:
        first, last, whole = page.groups()
        span = f"{first}~{last}번째" if first != last else f"{first}번째"
        if matched_n and total_n and matched_n != total_n:
            # A filtered list: "전체 188대 중 해당 5대의 2~3번째".
            return f"전체 {total_n}{unit} 중 해당 {matched_n}{unit}의 {span}를 표시합니다."
        return f"전체 {whole}{unit} 중 {span}를 표시합니다."
    if matched_n is not None and total_n:
        line = f"전체 {total_n}{unit} 중 {matched_n}{unit}가 해당합니다."
        if rows and rows < matched_n:
            line += f" 그중 {rows}{unit}를 표시합니다."
        return line
    if shown_n and of_n:
        return (f"전체 {of_n}{unit} 중 {min(rows or shown_n, shown_n)}{unit}를 "
                "표시합니다.")
    label = _subject_label(where)
    if rows and isinstance(data, list) and not any(isinstance(row, dict) for row in data):
        # A list of values, not of objects (NTP servers, DNS servers, account names): what they are and how many,
        # in 개 -- "1대를 표시합니다." over ["time.kriss.re.kr"] counted a server address as a machine (#597).
        if not label:
            low = where.lower()
            label = next((name for key, name in _ID_LIST_LABELS if re.search(rf"(?<![a-z]){key}(?![a-z])", low)), "")
        return f"{label} {rows}개입니다." if label else f"값 {rows}개입니다."
    if rows:
        # No counts to quote, but a table is there: say what and how many.
        # Left without a first line the model wrote "1 of 1" above a
        # one-cluster table (2026-10-16).
        return f"{label} {rows}{unit}를 표시합니다." if label else f"{rows}{unit}를 표시합니다."
    if _is_list_payload(data) and not result.get("error") and result.get("ok") is not False \
            and not result.get("redirect"):
        # An empty list says so on the first line (#597, 159 11-13): the VM list of a vCenter with no VM, its
        # distributed switches, the VMs with snapshots came back as `data: []` with no first line at all, and the
        # gateway had nowhere to put the target's name either. Not on a refusal or an error that carries `data: []`
        # ("no-such-host 구성도", route-t10).
        # A hand-over that carries `data: []` (redirect, "나머지 보여줘" with nothing left) keeps its empty first line:
        # those answers leave it out on purpose (#610 QA 610-2).
        # A query that picks some objects by a condition ("스냅샷 있는 VM", "vGPU 붙은 VM", "30일 넘은 스냅샷") found
        # none of THEM: "VM 0대입니다." read as a vCenter with no VM, and its chip "VM 목록 보여줘" then showed 188
        # (#610 QA 610-1). It lists VMs or hosts whatever word in its key the label table met first ("vm_resource_pool"
        # read as 리소스 풀, 610-4).
        # Every SDK query keyed vm_* / host_* has one row per VM / host, whatever else its key names: on a vCenter
        # with no VM "VM별 데이터스토어" (vm_datastore) answered "데이터스토어 0개입니다." beside six datastores, and
        # "VM별 네트워크" (vm_network) "네트워크 0개입니다." beside five networks (#610 re-QA 610R-1).
        query = str(used.get("query") or "")
        if query.startswith(("vm_", "host_")):
            label = "호스트" if query.startswith("host_") else "VM"
        unit0 = "대" if label in ("VM", "호스트") else "개"
        if query in _CONDITION_QUERIES:
            return f"해당하는 {label} 0{unit0}입니다."
        # The unit follows the subject here: an SDK query key ("dvs_list") is not among the op ids the unit reads.
        return f"{label} 0{unit0}입니다." if label else "해당하는 항목이 0개입니다."
    return ""


def _is_list_payload(payload: Any) -> bool:
    """Is `data` a list of records (in any of row_count's shapes), even an empty one?"""
    if isinstance(payload, list):
        return True
    return isinstance(payload, dict) and (payload.get("_format") in ("columns+rows", "markdown")
                                          or isinstance(payload.get("items"), list))


# "현재 스토리지 정책은?", "storage policies": the VM storage policies (SPBM), a list of their own. Not "FTT 1 정책 VM 목록"
# (which VM carries which policy is the PBM API's: ASKS_POLICY_VMS) and not "RAID-5 정책 쓸 수 있어?" (vsan_policy_verdicts).
_STORAGE_POLICY_LIST = re.compile(r"(?:스토리지|저장소)\s*정책|storage\s*polic|\bspbm\b", re.I)


# "vSAN 스토리지 정책 바꾸는 방법" is a manual's question, not a request for the list.
_STORAGE_POLICY_HOWTO = re.compile(r"방법|어떻게|바꾸|변경|설정|만들|생성|삭제|적용|\bhow\b|\bchange\b|\bcreate\b|\bconfigure\b", re.I)


_POLICY_COMPLIANCE = re.compile(r"준수|위반|compliance|compliant|noncompliant", re.I)
_VM_WORD = re.compile(r"(?<![a-z])vms?(?![a-z])", re.I)


def asks_storage_policy_list(request: str) -> bool:
    """Whether the sentence asks for the list of storage policies.

    Args:
        request: The user's sentence.

    Returns:
        True for "현재 스토리지 정책은?" / "스토리지 정책 목록"; False when it asks which VM carries a policy, whether a
        vSAN policy can be used, or how to change one (a manual's question).
    """
    text = request or ""
    return bool(_STORAGE_POLICY_LIST.search(text)) and not ASKS_POLICY_VMS.search(text) \
        and not policies_in_request(text) and not _STORAGE_POLICY_HOWTO.search(text)


# (#597, 159 11-13) Value lists: "NTP 설정" answered ["time.kriss.re.kr"] under "1대를 표시합니다." -- no subject, and
# 대 for a server address; the appliance's local accounts read the same way ("1대를 표시합니다.", root, #603).
# The search domains are no servers (#610 QA 610-3): "dns_domains" before the bare "dns".
_VALUE_LABELS = (("ntp", "NTP 서버"), ("dns_domains", "DNS 검색 도메인"), ("dns_servers", "DNS 서버"), ("dns", "DNS 서버"),
                 ("local_accounts", "로컬 계정"))
# For a list of ids only (610-5: content libraries and tags answered "값 N개"): never for a table, where "library" or
# "tag" in an op id may name what the rows belong to, not what they are.
_ID_LIST_LABELS = (("library", "콘텐츠 라이브러리"), ("tag", "태그"))
# SDK queries that list the VMs or hosts matching a condition, not all of them (#610 QA 610-1): an empty one is
# "해당하는 VM 0대", never "VM 0대".
_CONDITION_QUERIES = frozenset({"vm_snapshots", "vm_vgpu", "vm_cleanup_review", "vm_name_search", "vm_created",
                                "vm_resource_pool", "host_certs"})
_SUBJECT_LABELS = _VALUE_LABELS + (("storage_policies", "스토리지 정책"), ("dvportgroup", "분산 포트그룹"), ("dvs", "분산 스위치"),
                   ("snapshot", "스냅샷"), ("datastore", "데이터스토어"),
                   ("resource_pool", "리소스 풀"), ("datacenter", "데이터센터"),
                   ("network", "네트워크"), ("cluster", "클러스터"), ("folder", "폴더"),
                   ("host", "호스트"), ("vm", "VM"))


def _subject_label(where: str) -> str:
    """The Korean noun for what a list result lists, read off its op id /
    path / query key ("get_api_vcenter_cluster" -> 클러스터)."""
    lowered = (where or "").lower()
    for key, label in _SUBJECT_LABELS:
        if re.search(rf"(?<![a-z]){key}(?![a-z])", lowered):
            return label
    return ""


def wire_len(value: Any) -> int:
    """How many characters this result becomes on the wire.

    The MCP layer serialises a tool result with pydantic_core.to_json(...,
    indent=2), so what the platform receives is pretty-printed. We measured
    with a compact json.dumps and therefore under-counted by roughly half on
    row-heavy payloads: a response we budgeted at 1,500 arrived as 3,600.
    That is why answers kept crossing the platform's limit while the server
    believed they fit. Measure it the way it is sent.

    Args:
        value: the result object about to be handed to the MCP layer.

    Returns:
        Its length once serialised as indented JSON -- the form the
        platform actually receives and measures.
    """
    return len(json.dumps(value, ensure_ascii=False, default=str, indent=2))


class ArgumentError(ValueError):
    """A tool argument could not be interpreted."""


def parse_json_arg(name: str, raw: Any) -> Any:
    """Accept a JSON string, a real object, or nothing.

    Tool-calling stacks differ: some hand nested objects straight through,
    others can only express flat string parameters. Taking both means the same
    tool works on either without a second code path.

    Args:
        name: the argument's name, used only in the error message.
        raw: the value as received -- a JSON string, a real dict or list,
            or None.

    Returns:
        The parsed object, or None when there was nothing to parse (None,
        an empty string, "{}" or "null").

    Raises:
        ArgumentError: the string is not valid JSON, or the value is
            neither a string nor a JSON container.
    """
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text in ("{}", "null"):
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArgumentError(
                f"{name} must be a JSON object, e.g. "
                '{"vm": "vm-101"} -- got %r (%s)' % (raw[:120], exc)
            ) from exc
    raise ArgumentError(f"{name} must be a JSON object or string, got {type(raw).__name__}")


def looks_truncated(raw: Any) -> bool:
    """JSON 이 중간에서 끊겼는지.

    Playground 로그에서 모델의 도구 호출이 `{"names":` 에서 그대로 끝난 것을
    봤다. 모델이 틀린 값을 보낸 것이 아니라 출력이 잘린 것이다. 그 둘을
    같은 문장으로 돌려보내면 모델은 필터를 고치려 들고, 고칠 것이 없으니
    같은 호출을 반복하다 턴이 죽는다.

    Args:
        raw: the argument value exactly as received.

    Returns:
        True when `raw` is a string that opens a JSON object or array and
        has unbalanced braces, brackets or quotes.
    """
    if not isinstance(raw, str):
        return False
    text = raw.strip()
    if not text.startswith(("{", "[")):
        return False
    return (text.count("{") > text.count("}")
            or text.count("[") > text.count("]")
            or text.count('"') % 2 == 1)


def bad_argument(exc: Exception, *raws: Any) -> Dict[str, Any]:
    """인자를 못 읽었을 때, 다음에 무엇을 하면 되는지까지 돌려준다.

    Args:
        exc: the ArgumentError whose text becomes "detail".
        *raws: the raw argument values, checked for a cut-off JSON string.

    Returns:
        {"error": "invalid_arguments", "detail": ..., "next_step": ...},
        where "next_step" tells the model to retry with `request` alone
        when the value looks cut off, and otherwise how to shape `query`.
    """
    out: Dict[str, Any] = {"error": "invalid_arguments", "detail": str(exc)}
    if any(looks_truncated(r) for r in raws):
        out["detail"] = (str(exc) + " -- the value stops in the middle, so this "
                         "tool call was cut off before it was finished.")
        out["next_step"] = ("Do not repeat this call. Ask again with the "
                            "question in `request` alone and no `query` at "
                            "all -- this server chooses the filter itself.")
    else:
        out["next_step"] = ('`query` is one JSON object of filters, for example '
                            '{"names": ["bvx-testvm01"]}. When in doubt leave it '
                            "out and put the whole question in `request`.")
    return out


def row_count(payload: Any) -> int:
    """How many records this payload holds, in whichever shape it arrived.

    Args:
        payload: A tool result's `data` value.

    Returns:
        The number of records; 0 when the payload is not a list of records.
    """
    if isinstance(payload, dict) and payload.get("_format") == "columns+rows":
        return len(payload.get("rows") or [])
    if isinstance(payload, dict) and payload.get("_format") == "markdown":
        return max(0, str(payload.get("table", "")).count("\n") - 1)
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return len(payload["items"])
    if isinstance(payload, list):
        return len(payload)
    return 0


def display_hint(rows: int, total: int = 0) -> str:
    """Tell the model how to present a table it may not be able to finish.

    실환경에서 두 번 어긋났다. 처음에는 "20개를 보여드리고 있습니다" 라고 쓰고
    표에 5줄만 그렸고, 고친 뒤에는 첫 문장이 20, 각주가 5 로 한 답변 안에서
    숫자가 부딪혔다. 원인은 같다 -- 첫 문장은 표를 그리기 전에 쓰기 때문에,
    거기 적은 "보여주는 수" 는 지켜질 수 없는 약속이다. 총계만 앞에 쓰고,
    실제로 그린 수는 표 뒤에 쓰게 한다.

    Args:
        rows: How many records the result carries.
        total: How many exist in the environment, when the result knows it.

    Returns:
        A sentence for the model, or "" when the table is short enough not to
        need one.
    """
    if rows < 8:
        return ""
    # 짧게 쓴다. 이 문장이 길면 정작 실어야 할 행을 밀어낸다.
    #
    # 숫자는 둘만 쓰게 한다. 이 결과가 몇 행을 실어 왔는지는 사용자가 볼 수
    # 없는 내부 숫자다. "20대가 조회되었고 아래는 처음 5대" 는 사용자에게
    # 확인할 길이 없는 20을 들이미는 셈이고, 모순으로 읽힌다.
    head = f"{total} exist in total" if total else "This result is a partial list"
    return (f"{head}. If the user asked for a number of rows, draw exactly that "
            f"many -- drop COLUMNS to make room, never rows. Use exactly two "
            f"numbers: the total and the rows you drew. Never mention how many "
            f"rows this result carried; the reader cannot see them.")


# 검색에 맡기면 안 되는 질문. 낱말 순위로는 매번 다른 곳을 고르는데, 답이
# 어디 있는지는 우리가 이미 안다. 실환경에서 "인증서 만료 상태" 가 흔한 낱말
# 'status' 때문에 /deployment/size/status 로 가서 500 을 받았고, 모델이
# describe → invoke 로 헤매다 턴이 죽었다.
#
# 형식: (낱말 묶음들, 경로). 묶음마다 하나씩은 문장에 있어야 한다.
PINNED_ROUTES = (
    ((("인증서", "certificate", "certificates"),
      ("만료", "expir", "유효", "상태", "확인", "정보", "발급", "issuer",
       "status", "check", "info", "detail", "valid")),
     "/api/vcenter/certificate-management/vcenter/tls"),
)


def pinned_route(request: str) -> str:
    """The path this question always belongs to, or "".

    Args:
        request: The user's sentence.

    Returns:
        A full path from PINNED_ROUTES when every word group matches.
    """
    text = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    for groups, path in PINNED_ROUTES:
        if all(any(word in text for word in group) for group in groups):
            return path
    return ""



_CONTINUE_PROMPTS = ("나머지 보여줘", "show the rest")


def _one_tail(out):
    """꼬리를 하나로 만든다.

    이어보기가 제안 목록의 첫 항목으로 들어갔으면 `more` 는 내보내지 않는다.
    둘 다 보내면 모델이 "이어서 보려면 '나머지 보여줘'" 줄과 "이어서 물어볼
    만한 것:" 목록을 따로 찍는다. 4K 창에서는 그 둘을 다 찍다가 턴이 죽었다
    -- 서버는 767자로 정상 응답했는데 화면에는 "An error has occurred" 만
    떴고, 제안을 끄자(663자) 같은 질문이 살았다.

    `more` 는 서버 안에서 쪽 넘김 판단에 쓰이므로 여기(나가는 경계)에서만
    떼어 낸다.

    Args:
        out: 내보낼 답. 제자리에서 고친다.

    Returns:
        같은 `out`.
    """
    picked = out.get("next") or []
    if picked and picked[0] in _CONTINUE_PROMPTS:
        out.pop("more", None)
    return out


_NOTE_DOC_CONTINUES = (" Document continues: the \"나머지 보여줘\" in `next` is the only "
                       "continuation offer; never a \"나머지 N개\" line.")


_NOTE_DOC_ENDS = " Last page: \"문서의 끝입니다.\" on its own line after 요약, before `next`."

_CONTINUE_ASKS = ("나머지 보여줘", "show the rest")


_NOTE_SOURCE_URL = " `source_url`: append it to the headline line as ' · <url>'."


def fold_source_url(result) -> None:
    """The KB link goes into the headline itself, last thing before the answer
    ships: told to append `source_url`, Gemma left the first answer's headline
    bare (157, 2026-10-22, KB 326186) while it copies the headline as given.
    Kept a key of its own until here, so `next` and the suggestions still read
    the plain "KB n · section" headline."""
    if not isinstance(result, dict):
        return
    url = result.get("source_url")
    headline = result.get("headline")
    if not url or not isinstance(headline, str) or not headline or url in headline:
        return
    result["headline"] = f"{headline} · {url}"
    result.pop("source_url", None)
    note = result.get("note")
    if isinstance(note, str):
        result["note"] = note.replace(_NOTE_SOURCE_URL, "")


def fold_related(result, request: str, cap: int) -> None:
    """Related pages become offers in `next` ("KB 390983 요약해줘") and the
    `related` key goes: with a "관련:" rule in the instructions Gemma kept
    writing the `next` list under "관련:" on pages that had no related page
    (157, 2026-10-22, four times). No key, no rule, no "관련:" (dev-A's call).
    A manual page keeps its whole line ("VCF 9.1 문서 p.7084 · Monitor ...");
    dropped from the end if the cap has no room."""
    if not isinstance(result, dict) or "related" not in result:
        return
    related = result.pop("related") or []
    if not isinstance(related, list) or not related:
        return
    korean = suggest.wants_korean(request or "")
    offers = list(result.get("next") or [])
    base = len(offers)
    for item in related:
        line = str(item or "").strip()
        ref = line.split(" · ", 1)[0].strip()
        if not ref:
            continue
        page = re.search(r" p\.(\d+)$", ref)
        title = line.split(" · ", 1)[1].strip() if page and " · " in line else ""
        if page and title:
            # A page number with 요약해줘 summarizes the document the page is in ("VCF 9.1 문서 p.9058 · … 요약해줘" opened the
            # outline p.9051, "VMware Tools 12.5.3" opened 12.5.1: 3 of 53 chips opened their page, #482 admin QA). The title
            # with its number opens that page -- the form the sibling offers use.
            offer = f"{title} (p.{page.group(1)}) 보여줘" if korean else f"show {title} (p.{page.group(1)})"
            if offer not in offers:
                offers.append(offer)
            continue
        what = ref if ref.upper().startswith("KB ") else line
        offer = f"{what} 요약해줘" if korean else f"summarize {what}"
        if offer not in offers and not any(o.startswith(ref + " ") and ("요약" in o or "summar" in o)
                                           for o in offers):
            offers.append(offer)
    while len(offers) > base and cap and wire_len(
            {k: v for k, v in dict(result, next=offers).items() if not str(k).startswith("_")}) > cap:
        offers.pop()
    if offers:
        result["next"] = offers


def note_doc_continues(result: Dict[str, Any], cap: int) -> None:
    """Without `more` the model fell back to the live-answer rule and
    printed "나머지 0개는 '나머지 보여줘' 로" under a release note
    (2026-10-16). Say in the note what the offer in `next` means. Only
    with room for it: on a 1,000-char cap the sentence would push `next`
    itself off the wire."""
    if cap < 2000 or not isinstance(result, dict) or result.get("source") != "kb":
        return
    nxt = result.get("next") or []
    note = result.get("note")
    if nxt and nxt[0] in _CONTINUE_PROMPTS and isinstance(note, str) \
            and "only continuation offer" not in note:
        # Only inside the cap: added after the KB fit, the sentence pushed a
        # 2,000-char answer to 2,007 and the final fit then dropped `next`
        # -- the very offer the sentence points at (QA on #19). `related`
        # (a pointer) goes first to make room; failing that, no sentence.
        # Measured as it is sent (wire_len, indent=2): the compact count
        # let the sentence through at 2,052 on a 2,000 cap (QA2 on #19:
        # SSO 2110, vpxd 2085, KB 374141 2097).
        def size(r):
            return wire_len({k: v for k, v in r.items() if not k.startswith("_")})
        # The offer as `next` spells it: an English question gets "show the
        # rest" there, and the note said "나머지 보여줘" (QA3 on #27).
        trial = dict(result, note=note.rstrip() + _NOTE_DOC_CONTINUES.replace("나머지 보여줘", nxt[0], 1))
        if size(trial) > cap and trial.get("related"):
            trial.pop("related")
        if size(trial) > cap and len(nxt) > 1:
            trial["next"] = nxt[:1]                  # the continuation offer itself stays
        if size(trial) <= cap:
            result.clear()
            result.update(trial)
    elif (result.get("more") == "no" and result.get("data") and isinstance(note, str)
          and "(이어서)" in str(result.get("headline") or "") and "문서의 끝입니다" not in note):
        # The last "나머지" page: Gemma left out the end line with the
        # passages titled and `next` there (157, 2026-10-22, KB 326186).
        trial = dict(result, note=note.rstrip() + _NOTE_DOC_ENDS)
        if wire_len({k: v for k, v in trial.items() if not k.startswith("_")}) <= cap:
            result["note"] = trial["note"]


def _named_as_datastore(request: str, named: str) -> bool:
    """"esx09-datastore-bay8 데이터스토어의 작동중인 VM": the name starts with
    "esx" but the sentence calls it a datastore. Read as a host, the VMs went
    to the placement sweep and the answer was "no such host" (157, 2026-10-26)."""
    return bool(named) and re.search(re.escape(named) + r"\s*(?:의\s*|에\s*)?(?:데이터\s*스토어|datastore)",
                                     request or "", re.IGNORECASE) is not None


# Fleet queries whose rows carry no object name: a `name` the model passes is
# a filter word for the refine, never a row to look up (sweep A, F, 2026-11-02).
_NAME_IS_A_FILTER_WORD = ("vsan_fault_domains", "login_failures",
                          # A CMMDS name is a cluster or a host; the refine keeps that whole cluster (2026-11-19).
                          "vsan_cmmds")
# 이 종류는 vCenter REST 에 이름으로 찾을 엔드포인트가 없다 -- 전수 조회(SDK)가 유일한 길이다.
# 그래서 이름이 붙었다고 전수 조회를 버리면 REST 가 그 이름을 VM·호스트·데이터스토어·네트워크로
# 찾다 실패하고 "'ks-mgmt-cl01-vds01' 이라는 이름의 객체가 없습니다" 가 나간다 -- 실제로 있는
# 분산 스위치인데(159, 2026-11-03, #221). dvs_list 의 note 가 "REST API has no switch endpoint"
# 라고 이미 적어 두고 있었다.
# These kinds have no REST endpoint to look up by name: the sweep is the only route, so a name
# must not drop it (#221).
_NO_REST_ENDPOINT = ("dvs_list", "dvportgroup_list")


def _named_as_cluster(request: str, named: str) -> bool:
    """"mgmt-cluster 클러스터 정보", "ks-mgmt-cl01 현황": the sentence calls the name a cluster, or the name
    is shaped like one (…-cl01, …cluster). Read as a VM it skipped the clusters sweep (A's review of #142)."""
    if not named:
        return False
    text = request or ""
    return bool(re.search(re.escape(named) + r"\s*(?:의\s*|은\s*|는\s*)?(?:클러스터|cluster)", text, re.IGNORECASE)
                or re.search(r"cluster|(?:^|[-_])cl\d*(?:[-_]|$)", named, re.IGNORECASE))


# A stock offer that is the bare list of the fleet query that just answered draws the same table again: "VDS 상태 의미"
# is the distributed switch list and offered "분산 스위치 목록 보여줘" under it (#655 K-18). Only a bare list sentence,
# and only when it matches the very query the answer names in `used.query` -- an answer narrowed by a name or a
# filter word still gets its "whole list" offer, because that offer is a different table there.
_BARE_LIST_OFFER = re.compile(r"^[^\d]{1,20}\s목록\s보여줘$|^list [a-z -]{2,30}$", re.I)


def _redraws(result: Dict[str, Any]):
    """skip(line) for suggest.fill_to_two: true for the bare list of the query this whole, unnarrowed answer came from."""
    used = result.get("used") if isinstance(result.get("used"), dict) else {}
    key = str(used.get("query") or "")
    # A fleet answer narrowed by name carries only `resolved_name` (or `host`): "rainbow-cluster 클러스터 현황" lost the
    # whole-list chip it kept on main (review R720-1).
    narrowed = any(result.get(k) for k in ("matched", "filter", "showing", "more", "resolved_name", "host"))
    if not key or narrowed:
        return None

    def skip(line: str) -> bool:
        if not _BARE_LIST_OFFER.match(line or ""):
            return False
        found = match_fleet_queries(line)
        return bool(found) and found[0].key == key
    return skip


# "Show hosts." is the host list (#655 K-34). The model calls the tool in English now and then, and "show" is the
# documents' weak word: `vcenter_query("Show hosts.")` opened KB 341594 (a NIC error article) and the agent told the
# user it "couldn't find any hosts" (159, 11-15, agent 83). Only this whole-sentence shape is taken -- a verb, an
# optional "me / all / the", one inventory kind and nothing else -- and it is asked as the "list <kind>" the routing
# baseline already holds, so no other sentence with "show" in it changes its route ("show hosts with errors",
# "show host certificate renewal steps", "show the rest" stay where they were).
# R720-2: "Show ESXi hosts." was the same KB 341594 the 159 agent turned into "couldn't find any hosts" -- an ESXi/ESX
# word before hosts, and the singular, are the same list ("list ESXi hosts" already answers it).
_SHOW_KIND = re.compile(r"^\s*(?:please\s+)?(?:show|display)(?:\s+me)?(?:\s+all)?(?:\s+the)?\s+(?:esxi?\s+)?"
                        r"(hosts?|vms?|virtual\s+machines?|clusters?|datastores?|networks?)\s*[.!]?\s*$", re.I)
_SHOW_KIND_AS = {"hosts": "hosts", "host": "hosts", "vms": "VMs", "vm": "VMs", "virtualmachines": "VMs",
                 "virtualmachine": "VMs", "clusters": "clusters", "cluster": "clusters", "datastores": "datastores",
                 "datastore": "datastores", "networks": "networks", "network": "networks"}


def plain_english_list(request: str) -> str:
    """"Show hosts." -> "list hosts"; any other sentence comes back as it was given."""
    found = _SHOW_KIND.match(request or "")
    if not found:
        return request
    kind = _SHOW_KIND_AS[re.sub(r"\s+", "", found.group(1).lower())]
    # The offers under an answer follow the sentence's language, and "list VMs" reads as a Korean user's sentence
    # (suggest.wants_korean: one English word): "show me all the VMs" had English offers on main and keeps them.
    if kind == "VMs" and not suggest.wants_korean(request):
        kind = "virtual machines"
    return "list " + kind


class ToolService:
    """The behaviour behind the five meta tools, free of FastMCP.

    Holds the loaded OpenAPI index, the HTTP client, the write policy, the
    optional operator-approval broker, the per-conversation turn memory and
    the optional vSphere SDK client. Every public method returns a plain
    dict already shrunk to fit the platform's response cap.
    """
    def _offer_next(self, request: str, result: Dict[str, Any],
                    cap: int) -> Dict[str, Any]:
        """다 맞춘 답에 "이어서 물어볼 것" 을 남는 자리만큼 붙인다.

        **행과 열보다 뒤다.** 자리가 모자라면 제안을 버리지, 행을 버리지
        않는다. 그래서 축소 루프 안이 아니라 끝난 뒤에 붙인다 -- 안에서
        재면 제안 한 줄 때문에 열이 하나 빠진다(실제로 그렇게 깨졌다).

        지어내지도 않는다. 답에 실제로 실린 열·필드에서만 만든다.
        자세한 규칙은 suggest.py 참조.

        Args:
            request: 사용자의 문장. 한국어면 제안도 한국어로 낸다.
            result: 이미 상한에 맞춰진 답. 제자리에서 고친다.
            cap: 이 답의 글자 상한.

        Returns:
            같은 `result`.
        """
        if not request or not result.get("ok"):
            return result
        data = result.get("data")
        korean = suggest.wants_korean(request)
        # 문서 답의 `more` 는 "yes"/"no" 이고, 목록 답의 `more` 는 "9 more
        # rows; ..." 같은 문장이다. 어느 쪽이든 "더 있다" 는 뜻일 때만 참.
        marker = result.get("more")
        has_more = bool(marker) and marker != "no"
        columns = suggest.columns_of(data)
        picked = []
        # 한 대상을 물은 답(프로필)은 하위 항목으로, 목록은 열로 만든다.
        if (isinstance(data, dict) and "_format" not in data
                and "rows" not in data and not has_more):
            # 필드 묶음 하나 = 프로필. 한 행짜리 표는 목록이다.
            label = data.get("name")
            picked = suggest.for_profile(
                fields=columns, korean=korean,
                name=label if isinstance(label, str) else "")
        subject = suggest.subject_of(used=result.get("used"),
                                     columns=columns, request=request)
        if not picked:
            picked = suggest.for_rows(
                columns=columns, has_more=has_more, korean=korean,
                subject=subject)
        picked = suggest.drop_asked(picked, request)
        if len(picked) < 2:
            picked = suggest.fill_to_two(picked, subject=subject, korean=korean,
                                         request=request, skip=_redraws(result))
        room = cap - wire_len(result)
        while picked:
            if wire_len({"next": picked}) - 2 <= room:
                result["next"] = picked
                break
            picked = picked[:-1]        # 안 들어가면 뒤에서부터 버린다
        return _one_tail(result)

    def _fit(self, payload: Any, assemble, budget: Optional[int] = None,
             prefer_rows: bool = False,
             preferred: Iterable[str] = (),
             as_table: bool = False) -> Dict[str, Any]:
        """Shrink the data until the WHOLE result fits the cap.

        Budgeting the payload alone was not enough: the request line, column
        headers and truncation note pushed the assembled result back over the
        platform's limit. Shrinking in a loop keeps the response structured --
        the generic fallback in truncate_json would replace it with a text
        preview and lose the 'data' key entirely.

        Args:
            payload: the data to shrink; only this part is truncated.
            assemble: callable(data, was_truncated) building the full result.
            budget: character cap for this result, instead of the config's.
            prefer_rows: shed columns before rows -- see truncate_json.

        Returns:
            The assembled result dict once it fits, or the last one built
            after eight shrinking rounds.
        """
        cap = budget or self.config.max_response_chars
        if prefer_rows and getattr(self.config, "lean_tools", False):
            # The Korean headline is added after the fit, by slim_result:
            # "전체 188대 중 39대가 해당합니다. 그중 13대를 표시합니다." is
            # sixty characters the fit never saw.
            cap -= 64
        budget = cap
        if prefer_rows:
            # Start from what is actually left for the data once the envelope
            # (request line, used, showing, truncated flag) has taken its
            # share. Starting from the full cap makes the first round choose
            # a table that fits alone and not with its envelope, and the
            # second round then over-corrects by whole columns.
            try:
                # `data: null` -- the data's own size is measured by
                # truncate_json; counting an empty table skeleton here as
                # well took sixty characters off every answer twice. The
                # un-truncated envelope is the larger one (display hint).
                envelope = max(wire_len(assemble(None, True)),
                               wire_len(assemble(None, False)))
            except Exception:                       # noqa: BLE001
                envelope = 0
            # Nested one level deeper, every line of the data costs two
            # more characters of indentation than truncate_json measured.
            # Twenty lines is forty characters -- a row.
            budget = max(300, cap - envelope - 24)
        for _ in range(8):
            data, was_truncated = truncate_json(payload, budget,
                                                prefer_rows=prefer_rows,
                                                preferred=preferred,
                                                as_table=as_table)
            result = assemble(data, was_truncated)
            size = wire_len(result)
            # A few characters of slack: the headline the lean wrapper adds
            # afterwards is estimated, not measured, and 1,029 on a 1,000
            # cap is what the estimate missed by.
            if size <= cap - (16 if prefer_rows else 0):
                return result
            if budget <= 300:
                break
            # Shrink by the overshoot, not by a fixed ratio. Cutting to 60%
            # each round threw away half a table to make room for a
            # 200-character envelope; with the row-preserving truncation
            # measuring on the wire, the overshoot is a good estimate.
            if prefer_rows:
                # The row-preserving path measures on the wire, so the
                # overshoot is exact: take that off and no more. Cutting to
                # 85% here threw away three rows to make room for twenty
                # characters -- "전체 122대 중 1대를 표시합니다".
                budget = max(300, budget - (size - cap) - 8)
            else:
                budget = max(300, min(int(budget * 0.85),
                                      budget - (size - cap) - 40))
        return result

    def _fit_items(self, items: List[Any], build) -> Dict[str, Any]:
        """Shrink a structured result by dropping items, never by flattening it.

        truncate_json's generic fallback replaces an oversized dict with a text
        preview. For a search result that means the model receives prose where
        it expected a list of op_ids, and the three-step flow dies at step one
        while the logs still say 'ok'.

        Args:
            items: the list to shrink, most important first.
            build: callable(kept, dropped) building the full result.

        Returns:
            The assembled result dict, with the tail of `items` dropped until
            the whole result fits the cap.
        """
        cap = self.config.max_response_chars
        kept = list(items)
        while True:
            result = build(kept, len(items) - len(kept))
            if wire_len(result) <= cap or not kept:
                return result
            # drop ~20% of what is left, at least one
            kept = kept[:max(0, len(kept) - max(1, len(kept) // 5))]

    def __init__(self, config: Config, index: ApiIndex, client) -> None:
        """Wire up policy, approvals, turn memory and the optional SDK client.

        Args:
            config: runtime settings -- base URL, response caps, read-only and
                approval switches, turn-memory mode, and whether the vSphere
                SDK path is enabled.
            index: the loaded OpenAPI index that every lookup searches.
            client: the HTTP client that sends prepared requests to vCenter.
        """
        self.config = config
        self.index = index
        self.client = client
        self.policy = Policy(
            read_only=config.read_only,
            require_confirm=config.require_confirm,
            deny_patterns=config.denied_path_patterns,
            allow_patterns=config.allowed_path_patterns,
        )
        self.approvals = ApprovalBroker(
            directory=config.approval_dir,
            timeout=config.approval_timeout,
        ) if config.require_approval else None
        # "이 VM" 을 직전 객체로 풀어주는 짧은 기억. 대화 키가 없으면 아무것도
        # 담지 않으므로 무상태 배포에서도 동작만 비활성이지 실패하지 않는다.
        self.turns = TurnMemory(mode=config.turn_memory,
                                ttl=config.turn_memory_ttl,
                                header=config.turn_memory_header)
        # Broadcom KB articles held inside this server. With no directory it
        # stays empty, available() is False, and the gate below is skipped.
        # VC_KB_MODE=external leaves the directory unread as well: the
        # documents are the platform's knowledge base, and a documentation
        # question is handed over to it (KB_EXTERNAL) instead of indexed here.
        # Which server answered last, shared with nsx-mcp on the same VM.
        self.handoff = Handoff(getattr(config, "handoff_dir", ""), "vcenter", "vcenter_query")
        # The last question this server answered, for "해결 방법 KB 확인"
        # follow-ups (global on purpose: PAIS opens a session per turn).
        self._last_question: Tuple[str, float] = ("", 0.0)
        if self.handoff.enabled:
            log.info("handoff: shared directory %s (%s)", self.handoff.directory,
                     "writable" if os.access(self.handoff.directory, os.W_OK) else
                     "NOT writable -- check ReadWritePaths in the unit and the 1777 mode")
        else:
            log.info("handoff: off (no MCP_HANDOFF_DIR and no /var/lib/mcp-shared)")
        self.kb_external = getattr(config, "kb_mode", "builtin") == "external"
        if self.kb_external and config.kb_source:
            log.info("knowledge base: mode external -- %s left unread, "
                     "documentation questions are redirected to the platform "
                     "knowledge base", config.kb_source)
        self.kb = KnowledgeBase(source="" if self.kb_external else config.kb_source,
                                min_score=config.kb_min_score,
                                excerpt_chars=config.kb_excerpt_chars,
                                translate=getattr(config, "kb_translate", "kb")).load()

        # 전수 속성 질의 경로. 꺼져 있으면 None 이고 query() 는 REST 만 쓴다.
        self.vim = VimClient(config) if config.enable_vim else None
        if config.enable_vim and not VIM_AVAILABLE:
            log.warning("VC_ENABLE_VIM is on but pyVmomi is not importable; "
                        "fleet property queries will report the reason")

        # vSAN maintenance-mode pre-check (vsan/, moved from the separate
        # vsan-mcp module 2026-10-15). Its own pyVmomi session to /vsanHealth,
        # opened on the first pre-check question only, so VC_ENABLE_VIM does
        # not gate it.
        self.vsan = VsanPrecheck.from_config(config)
        # Supervisor and VKS cluster certificate expiry (vks_certs.py,
        # 2026-11-12): vCenter's REST client plus a read-only Supervisor login.
        self.vks_certs = VksCertificates.from_config(config, client)
        # Which conversation got the certificate table as its last answer, for its "나머지 보여줘" (one piece).
        self._vks_answered: Optional[str] = None
        # vCenter's own services, health marks and certificates (vcsa.py, 2026-11-21): fixed GETs on the REST client.
        self.vcsa = vcsa.Vcsa.from_config(config, client)
        # Which conversation got a pre-check as its last answer here, so its
        # "나머지 보여줘" is not an older list's.
        self._vsan_answered: Optional[str] = None
        # (conversation key, datastore name, came from a list, when kept): what
        # the last answer was about, for a nameless "왜 공간이 부족해?" after it.
        self._space_subject: Optional[Tuple[Optional[str], str, bool, float]] = None
        # The answer dict that _decorate_tables last finished at full strength
        # (the object itself, so a freed dict's address cannot stand in for it).
        # An answer reaches _decorate_tables twice -- in _account() and at the
        # end of query() -- and the second pass of a fully decorated table is
        # an idempotent copy; the reference lets that pass be skipped.
        self._decorated_full: Optional[Dict[str, Any]] = None
        # One retry of a sentence without the model's `name` (a host or cluster named on a VM sweep).
        self._retrying_unnamed = False
        self._retry_named = ""        # the name the retry set aside, so a pointer in the sentence is not asked back (#236)
        # The numbered objects of the last vSphere chart, for "3번 구성도":
        # (kind, name) per node, and when it was drawn.
        self._chart_legend: List[Tuple[str, str]] = []
        self._chart_at = 0.0
        # "9번 펼쳐줘" on a "VM ×N" box: (host, the VMs the chart already
        # drew by name) -- the list leaves those out, so N is N.
        self._unfold: Optional[Tuple[str, Tuple[str, ...]]] = None
        # The previous answer was the chart itself: "나머지 보여줘" right after
        # it means the folded boxes, not an older list's next page.
        self._chart_is_last = False
        self._chart_was_last = False
        # (conversation key, VM) of the VM detail page answered last turn and
        # this turn, and of the latest turn that named an object. A follow-up
        # with no name continues the page only when the previous turn WAS the
        # page, and "이 VM" means the object named last -- not a VM remembered
        # from before another named turn (QA on #42). Keyed, so another
        # conversation's turn never matches (rule 6).
        self._page_last: Optional[Tuple[Optional[str], str]] = None
        self._page_prev: Optional[Tuple[Optional[str], str]] = None
        self._named_last: Optional[Tuple[Optional[str], str]] = None
        self._named_prev: Optional[Tuple[Optional[str], str]] = None
        self._list_last: Optional[Tuple[Optional[str], bool]] = None
        self._list_prev: Optional[Tuple[Optional[str], bool]] = None
        self._vm_missing = ""

    # ------------------------------------------------------- 구성도 그림
    _NUMBERED = re.compile(r"(?<![0-9])(\d{1,2})\s*번(?:째)?(?![0-9])|([①-⑳])")
    _BARE_POINT = re.compile(r"^\s*(?:(?:\d{1,2}\s*번(?:째)?|[①-⑳])\s*(?:은|는|이|가|의|을|를)?\s*"
                             r"(?:정보|상세|내용|뭐야|뭐지|알려줘|보여줘|설명해줘|은뭐야|는뭐야)?\s*\??\s*)$")

    # "3번 펼쳐줘", "7번 정보", "4번 구성도": a sentence that only makes sense
    # with a chart on screen.
    _POINTS_AT_CHART = re.compile(r"(?<![0-9A-Za-z-])\d{1,2}\s*번(?:째)?\s*(?:은|는|이|가|을|를|의)?\s*(?:펼쳐|펼치|구성도|토폴로지|정보|상세)")

    def _chart_folds(self) -> List[Tuple[int, str]]:
        """The folded "VM ×N" boxes of the live chart as (number, host)."""
        if not self._chart_legend or time.time() - self._chart_at > float(self.config.turn_memory_ttl):
            return []
        return [(i, name) for i, (k, name) in enumerate(self._chart_legend, start=1) if k == "fold"]

    def _chart_pick(self, request: str) -> Optional[Tuple[str, str]]:
        """"3번 구성도" after a chart: the sentence with ③ replaced by its
        name, and that name. A bare "7번" / "7번 정보" becomes the object's
        own question: a cluster's or host's chart, a VM's profile.

        Returns:
            (request, name) or None when no chart is remembered (the turn
            memory TTL), nothing is pointed at, or the number is not on it.
        """
        if not self._chart_legend or time.time() - self._chart_at > float(self.config.turn_memory_ttl):
            return None
        m = self._NUMBERED.search(request or "")
        if not m:
            folds = [i for i, (k, _) in enumerate(self._chart_legend, start=1) if k == "fold"]
            if len(folds) == 1 and re.search(r"접힌|접은|숨[겨은]|펼쳐|나머지\s*vm|vm\s*×", (request or "").lower()):
                index = folds[0]
            else:
                return None
        else:
            index = int(m.group(1)) if m.group(1) else (_CIRCLED_INDEX.get(m.group(2)) or 0)
        if not 0 < index <= len(self._chart_legend):
            return None
        kind, name = self._chart_legend[index - 1]
        if not name or kind == "root":           # the vCenter itself
            return None
        unfold = bool(re.search(r"펼[쳐치]|접힌|숨[겨은]", request or ""))
        if kind == "fold" or (unfold and kind == "host"):
            # "9번 펼쳐줘" / "9번 보여줘" on a "VM ×N" box: that host's VM
            # list without the VMs the chart drew by name -- they sit just
            # above the box in reading order -- so "VM ×21" unfolds to 21,
            # not the host's 26 (157, 2026-10-20). "나머지" pages on.
            # "3번 펼쳐줘" on a host: every VM of it.
            drawn: List[str] = []
            if kind == "fold":
                i = index - 2
                while i >= 0 and self._chart_legend[i][0] == "vm":
                    drawn.append(self._chart_legend[i][1])
                    i -= 1
            self._unfold = (name, tuple(drawn))
            rewritten = f"{name} 에 올라간 VM 목록 보여줘"
            log.info("topology: %r -> %r (node %d = folded VMs of %s, %d drawn)", request, rewritten, index, name, len(drawn))
            return rewritten, ""
        if self._BARE_POINT.match(request) or unfold:
            # "7번 펼쳐줘" on a VM or a cluster has nothing folded: the
            # object's own question rather than "<name> 펼쳐줘" (no_match).
            rewritten = f"{name} 구성도" if kind in ("cluster", "host") else f"{name} 정보 전부 알려줘"
        else:
            rewritten = (request[:m.start()] + name + request[m.end():]).strip()
        log.info("topology: %r -> %r (node %d = %s %s)", request, rewritten, index, kind, name)
        return rewritten, name

    async def _vsphere_topology(self, request: str, name: str) -> Optional[Dict[str, Any]]:
        """vCenter -> clusters -> hosts -> VMs as a chart, or None when the
        SDK path is off, the sweep failed, or the chart is off/over the cap."""
        mode = getattr(self.config, "topology_chart", "mermaid")
        if mode in (False, "off") or not mode or self.vim is None or not VIM_AVAILABLE:
            return None
        try:
            table = await self.vim.collect_map(self.vim_type("HostSystem"),
                                               ["name", "parent", "config.graphicsInfo",
                                                "config.sharedPassthruGpuTypes"])
            raw_vms = await self.vim.collect(self.vim_type("VirtualMachine"),
                                             ["name", "runtime.host", "runtime.powerState"])
        except Exception as exc:                       # noqa: BLE001
            log.info("topology: sweep failed (%s)", exc)
            return None
        # Every cluster, the empty ones too: counted from hosts alone the
        # chart said "클러스터 1" where the overview says 2 (QA #14 M4).
        clusters: List[str] = []
        try:
            for c in await self.vim.collect(self.vim_type("ClusterComputeResource"), ["name"]) or []:
                cname = str(c.get("name") or "")
                if cname and cname not in clusters:
                    clusters.append(cname)
        except Exception as exc:                       # noqa: BLE001
            log.info("topology: cluster sweep failed (%s)", exc)
        hosts: List[Dict[str, Any]] = []
        by_moid: Dict[str, str] = {}
        for moid, entry in (table or {}).items():
            gpu = ""
            for g in list(entry.get("config.graphicsInfo") or []):
                gpu = str(getattr(g, "deviceName", "") or "").replace("NVIDIA ", "")
                if gpu:
                    break
            if not gpu and entry.get("config.sharedPassthruGpuTypes"):
                gpu = "vGPU"
            hosts.append({"name": str(entry.get("name") or ""), "cluster": str(entry.get("_cluster") or ""),
                          "gpu": gpu})
            by_moid[str(moid)] = str(entry.get("name") or "")
        vms: List[Dict[str, Any]] = []
        for r in raw_vms or []:
            ref = r.get("runtime.host")
            moid = getattr(ref, "_moId", None) if ref is not None else None
            vms.append({"name": str(r.get("name") or ""), "host": by_moid.get(str(moid or ""), ""),
                        "power_state": str(r.get("runtime.powerState") or "")})
        target = (name or name_in_sentence(request) or "").strip()
        want = target.lower()
        for h in hosts:
            if h["cluster"] and h["cluster"] not in clusters:
                clusters.append(h["cluster"])
        if want:
            cluster_hit = [h for h in hosts if str(h["cluster"]).lower() == want]
            cluster_named = [c for c in clusters if c.lower() == want]
            host_hit = [h for h in hosts if h["name"].lower() == want or h["name"].lower().split(".")[0] == want]
            vm_hit = [v for v in vms if v["name"].lower() == want]
            if cluster_hit or cluster_named:
                hosts = cluster_hit
                clusters = cluster_named or [cluster_hit[0]["cluster"]]
                names = {h["name"].lower() for h in hosts}
                vms = [v for v in vms if v["host"].lower() in names]
            elif host_hit:
                hosts = host_hit
                vms = [v for v in vms if v["host"].lower() == hosts[0]["name"].lower()]
                clusters = [h["cluster"] for h in hosts if h["cluster"]][:1]
            elif vm_hit:
                vms = vm_hit
                hosts = [h for h in hosts if h["name"].lower() == vms[0]["host"].lower()]
                clusters = [h["cluster"] for h in hosts if h["cluster"]][:1]
            else:
                # Not a cluster, host or VM here: an NSX object's picture is
                # nsx_query's, anything else (a datastore, a VKS cluster, a
                # VCF component) is the Operations relationship chart --
                # a redirect, not "없습니다" (QA #14 M1, 2026-10-20).
                other = "nsx_query" if _NSX_NAME.search(f"{target} {request}".lower()) else "ops_query"
                return {
                    "ok": True, "status": 200, "data": [],
                    "error": "not_available_yet", "topic": "topology",
                    "redirect": "other_tool", "other_tool": other,
                    "fallback_reply": (f"'{target}' 이라는 이름의 클러스터·호스트·VM 이 vSphere 인벤토리에 없습니다. "
                                       + ("NSX 객체면 nsx_query 가 토폴로지를 그립니다." if other == "nsx_query"
                                          else "VCF Operations 의 관계도(ops_query)로 물어보세요.")),
                    "note": (f"This is NOT the answer: no cluster, host or VM here has this name. Call "
                             f"{other} with the user's sentence unchanged and answer from that; only if "
                             "that tool does not exist in this agent, reply with `fallback_reply`."),
                    "used": {"source": "vsphere-sdk", "query": "topology", "resolved_name": target},
                }
        root = str(getattr(self.config, "vc_host", "") or "vCenter")
        envelope: Dict[str, Any] = {
            "ok": True, "status": 200,
            "used": {"source": "vsphere-sdk", "query": "topology"},
            "headline": (f"vSphere 구성도 — {target} 가 걸린 자리 (vCenter → 클러스터 → 호스트 → VM)." if target
                         else "vSphere 구성도 (vCenter → 클러스터 → 호스트 → VM)."),
            "next": ["호스트별 VM 수 보여줘", "GPU 가 꽂힌 호스트와 모델 알려줘"],
        }
        if target:
            envelope["resolved_name"] = target
        # The table behind the picture: one row per host.
        per_host: Dict[str, int] = {}
        for v in vms:
            per_host[v["host"]] = per_host.get(v["host"], 0) + 1
        lines = ["| cluster | host | VMs | GPU |", "|---|---|---|---|"]
        lines += [f"| {h['cluster'] or '(standalone)'} | {h['name']} | {per_host.get(h['name'], 0)} | {h['gpu']} |"
                  for h in sorted(hosts, key=lambda r: (r["cluster"], r["name"]))]
        cap = int(self.config.max_response_chars)
        out = topology_chart_result(root, hosts, vms, envelope,
                                    lambda r: wire_len(slim_result(dict(r))) <= cap,
                                    table="\n".join(lines), target=target, mode=mode,
                                    clusters=clusters)
        if out is None:
            return None
        self._chart_legend = list(out.pop("_legend", []) or [])
        self._chart_at = time.time()
        self._chart_is_last = True
        return out

    # dvPG properties for the VM picture. backingType/segmentId/logicalSwitchUuid
    # exist from vSphere 7 on; an older vCenter answers InvalidProperty for the
    # whole sweep, so the basic list is the retry and NSX is then "unknown".
    _DVPG_NSX_PROPS = ["name", "config.distributedVirtualSwitch", "config.defaultPortConfig",
                       "config.backingType", "config.segmentId", "config.logicalSwitchUuid"]
    _DVPG_BASIC_PROPS = ["name", "config.distributedVirtualSwitch", "config.defaultPortConfig"]

    _VM_PROPS = ["name", "runtime.host", "runtime.powerState", "datastore", "network", "config.hardware.device"]

    async def _vm_name_count(self, request: str, name: str) -> Optional[int]:
        """How many VMs carry this name -- the names-only sweep, nothing else. None when that could not be read (the
        SDK path is off or the sweep raised): "no VM of this name" is then not known, and must not be said."""
        if self.vim is None or not VIM_AVAILABLE:
            return None
        target = (name or name_in_sentence(request) or vmtopology.name_in(request) or "").strip().lower()
        if not target:
            return 0
        try:
            rows = await self.vim.collect(self.vim_type("VirtualMachine"), ["name"])
        except Exception as exc:                       # noqa: BLE001
            log.info("vm topology: VM name sweep failed (%s)", exc)
            return None
        return sum(1 for r in rows or [] if str(r.get("name") or "").lower() == target)

    async def _vm_topology(self, request: str, name: str, probe: bool = False) -> Optional[Dict[str, Any]]:
        """One VM's picture (vmtopology.py), or None to let the other routes answer.

        None when the chart is off, the SDK path is off, no name was given,
        or the name is not a VM and the sentence did not say it is one.
        `probe` (the gateway's "is this a VM?" call): None for any name that
        is not exactly one VM, without the host/cluster look-ups.
        """
        mode = getattr(self.config, "topology_chart", "mermaid")
        if mode in (False, "off") or not mode or self.vim is None or not VIM_AVAILABLE:
            return None
        target = (name or name_in_sentence(request) or vmtopology.name_in(request) or "").strip()
        if not target:
            return None
        # Names only: the gateway asks this for named relationship sentences,
        # and a sweep of every VM's properties was the cost of each (QA on #43).
        try:
            rows = await self.vim.collect(self.vim_type("VirtualMachine"), ["name"])
        except Exception as exc:                       # noqa: BLE001
            log.info("vm topology: VM name sweep failed (%s)", exc)
            return None
        want = target.lower()
        hits = [r for r in rows or [] if str(r.get("name") or "").lower() == want]
        used = {"source": "vsphere-sdk", "query": "vm_topology"}
        if not hits and probe:
            return None
        if not hits:
            if not vmtopology.names_a_vm(request):
                return None
            # "esx08 VM 구성도" names a host and asks for its VMs: the vSphere chart's.
            try:
                known = await self.vim.collect_map(self.vim_type("HostSystem"), ["name", "parent"]) or {}
            except Exception:                          # noqa: BLE001
                known = {}
            try:
                clusters = {str(c.get("name") or "").lower()
                            for c in await self.vim.collect(self.vim_type("ClusterComputeResource"), ["name"]) or []}
            except Exception:                          # noqa: BLE001
                clusters = set()
            for h in known.values():
                if want in (str(h.get("name") or "").lower(), str(h.get("name") or "").lower().split(".")[0],
                            str(h.get("_cluster") or "").lower()):
                    return None
            if want in clusters:
                return None
            # "vCenter-Management-Network VM 구성도" names a network and asks for
            # its VMs: the network-filtered VM list, as on main (A's review).
            try:
                networks = {str(n.get("name") or "").lower()
                            for n in (await self.vim.collect_map(self.vim_type("Network"), ["name"]) or {}).values()}
            except Exception:                          # noqa: BLE001
                networks = set()
            if want in networks:
                return None
            # "ks-x VM 토폴로지" with no such VM: say so, and point at the
            # relationship chart in case it is another kind of object.
            return {
                "ok": True, "status": 200, "data": [], "used": used, "resolved_name": target,
                "error": "not_available_yet", "topic": "vm_topology",
                "redirect": "other_tool", "other_tool": "ops_query",
                "fallback_reply": f"'{target}' 이라는 이름의 VM 이 vSphere 인벤토리에 없습니다.",
                "note": ("This is NOT the answer: no VM here has this name. If ops_query exists in this "
                         "agent, call it with the user's sentence unchanged (Operations' relationship "
                         "chart) and answer from that; only if it does not, reply with `fallback_reply`."),
            }
        if len(hits) > 1:
            # Two VMs with one name (other folders): picking one would draw
            # the wrong VM's network with confidence. Nothing here can pick
            # one by host, so no such way is offered either (QA on #43).
            return {"ok": True, "status": 200, "data": [], "used": used, "resolved_name": target,
                    "headline": (f"'{target}' 이라는 이름의 VM 이 {len(hits)}대 있어 어느 것을 그릴지 정할 수 "
                                 "없습니다. 이름이 겹치는 VM 은 이 그림으로 답하지 않습니다."),
                    "note": "Reply with `headline` only."}
        moid = str(hits[0].get("_moid") or "")
        vm_row = dict(hits[0])
        if hasattr(self.vim, "collect_one"):
            try:
                vm_row.update(await self.vim.collect_one(self.vim_type("VirtualMachine"), moid, self._VM_PROPS))
            except Exception as exc:                   # noqa: BLE001
                log.info("vm topology: VM read failed (%s)", exc)
        if "runtime.host" not in vm_row:
            # No single-object read: the sweep with every property, this VM's row.
            try:
                for r in await self.vim.collect(self.vim_type("VirtualMachine"), self._VM_PROPS[:-1]) or []:
                    if str(r.get("_moid") or "") == moid:
                        vm_row.update(r)
            except Exception as exc:                   # noqa: BLE001
                log.info("vm topology: VM sweep failed (%s)", exc)
                return None
        devices = vm_row.get("config.hardware.device")

        async def table(kind: str, props: List[str]) -> Dict[str, Dict[str, Any]]:
            try:
                return await self.vim.collect_map(self.vim_type(kind), props) or {}
            except Exception as exc:                   # noqa: BLE001
                log.info("vm topology: %s map failed (%s)", kind, exc)
                return {}

        hosts = await table("HostSystem", ["name", "parent"])
        stores = await table("Datastore", ["name"])
        nets = await table("Network", ["name"])
        host_moid = str(getattr(vm_row.get("runtime.host"), "_moId", "") or "")
        backings = [getattr(d, "backing", None) for d in devices or [] if getattr(d, "macAddress", None) is not None]
        network_moids = [str(getattr(r, "_moId", "") or "") for r in vm_row.get("network") or []]

        dvpgs: Dict[str, Dict[str, Any]] = {}
        if any(getattr(b, "port", None) is not None for b in backings) or \
                any(m.startswith("dvportgroup") for m in network_moids):
            from .vim_client import _vlan_text
            nsx_known = True
            try:
                pg_rows = await self.vim.collect(self.vim_type("DistributedVirtualPortgroup"), self._DVPG_NSX_PROPS)
            except Exception as exc:                   # noqa: BLE001
                log.info("vm topology: dvPG NSX properties unreadable (%s); NSX backing unknown", exc)
                nsx_known = False
                try:
                    pg_rows = await self.vim.collect(self.vim_type("DistributedVirtualPortgroup"),
                                                     self._DVPG_BASIC_PROPS)
                except Exception as exc2:              # noqa: BLE001
                    log.info("vm topology: dvPG sweep failed (%s)", exc2)
                    pg_rows = []
            switches = await table("DistributedVirtualSwitch", ["name"])
            for r in pg_rows or []:
                info = vmtopology.portgroup_info(r, switches, _vlan_text, nsx_known)
                # The backing's portgroupKey is the dvPG key, which vCenter
                # makes the same string as the moid ("dvportgroup-123").
                dvpgs[str(r.get("_moid") or "")] = info
                if r.get("key"):
                    dvpgs[str(r["key"])] = info
        host_pgs: Dict[str, Dict[str, Any]] = {}
        if host_moid and hasattr(self.vim, "collect_one") and any(
                getattr(b, "deviceName", None) for b in backings):
            try:
                one = await self.vim.collect_one(self.vim_type("HostSystem"), host_moid, ["config.network.portgroup"])
                for pg in one.get("config.network.portgroup") or []:
                    spec = getattr(pg, "spec", None)
                    if spec is not None and getattr(spec, "name", None):
                        host_pgs[str(spec.name)] = {"vswitch": str(getattr(spec, "vswitchName", "") or ""),
                                                    "vlan": getattr(spec, "vlanId", "")}
            except Exception as exc:                   # noqa: BLE001
                log.info("vm topology: host port groups unreadable (%s)", exc)
        opaque: Dict[str, Dict[str, Any]] = {}
        if any(getattr(b, "opaqueNetworkId", None) for b in backings):
            try:
                for r in await self.vim.collect(self.vim_type("OpaqueNetwork"),
                                                ["name", "summary.opaqueNetworkId"]) or []:
                    opaque[str(r.get("summary.opaqueNetworkId") or "")] = {"name": str(r.get("name") or "")}
            except Exception as exc:                   # noqa: BLE001
                log.info("vm topology: opaque network sweep failed (%s)", exc)
        host = hosts.get(host_moid, {})
        vm = {
            "name": str(vm_row.get("name") or target),
            "power": vm_row.get("runtime.powerState"),
            "host": str(host.get("name") or ""),
            "cluster": str(host.get("_cluster") or ""),
            "datastores": [str(stores.get(str(getattr(r, "_moId", "") or ""), {}).get("name")
                               or getattr(r, "_moId", "")) for r in vm_row.get("datastore") or []],
            "nics": vmtopology.nics_of(devices, vm_row.get("network") or [], dvpgs, host_pgs, opaque, nets),
        }
        short_host = vm["host"].split(".")[0] if vm["host"] else ""
        envelope: Dict[str, Any] = {
            "ok": True, "status": 200, "used": used, "resolved_name": vm["name"],
            "headline": f"{vm['name']} 토폴로지 (포트그룹·NSX 세그먼트·데이터스토어)",
            "next": [f"{vm['name']} 정보 전부 알려줘"] + ([f"{short_host} 구성도"] if short_host else []),
        }
        cap = int(self.config.max_response_chars)
        out = vmtopology.chart_result(vm, envelope,
                                      lambda r, reserve: wire_len(slim_result(dict(r))) + reserve <= cap,
                                      mode="text" if mode == "text" else "mermaid")
        if out is None:
            return None
        # Numbers on an older chart do not point into this one.
        self._chart_legend = []
        return out

    async def _consolidation_needed(self, request: str, name: str) -> Optional[Dict[str, Any]]:
        """The VMs with runtime.consolidationNeeded, or None when the SDK path
        is off or the sweep failed (the question then takes its old road)."""
        if self.vim is None or not VIM_AVAILABLE:
            return None
        try:
            raw = await self.vim.collect(self.vim_type("VirtualMachine"),
                                         ["name", "runtime.consolidationNeeded", "runtime.host",
                                          "runtime.powerState", "snapshot", "datastore"])
            hosts = await self.vim.collect_map(self.vim_type("HostSystem"), ["name"])
            stores = await self.vim.collect_map(self.vim_type("Datastore"), ["name"])
        except Exception as exc:                       # noqa: BLE001
            log.info("consolidation: sweep failed (%s)", exc)
            return None

        def moid(ref: Any) -> str:
            return str(getattr(ref, "_moId", "") or "") if ref is not None else ""

        def count_snapshots(info: Any) -> int:
            total = 0
            stack = list(getattr(info, "rootSnapshotList", None) or []) if info is not None else []
            while stack:
                node = stack.pop()
                total += 1
                stack += list(getattr(node, "childSnapshotList", None) or [])
            return total

        rows: List[Dict[str, Any]] = []
        for r in raw or []:
            rows.append({
                "vm": str(r.get("name") or ""),
                "consolidation_needed": bool(r.get("runtime.consolidationNeeded")),
                "host": (hosts or {}).get(moid(r.get("runtime.host")), {}).get("name", ""),
                "datastore": ", ".join((stores or {}).get(moid(d), {}).get("name", "") or moid(d)
                                       for d in (r.get("datastore") or [])),
                "snapshots": count_snapshots(r.get("snapshot")),
                "power_state": str(r.get("runtime.powerState") or ""),
            })
        total = len(rows)
        ro = _READ_ONLY_CONSOLIDATION if _ASKS_TO_CONSOLIDATE.search(request or "") else ""
        target = (name or name_in_sentence(request) or "").strip()
        if target:
            named = [r for r in rows if same_object_name(r["vm"], target)]
            if not named:
                return {"error": "not_found", "detail": f"no VM named {target!r}",
                        "headline": f"'{target}' 이라는 이름의 VM 이 없습니다. 이름을 확인해 주세요.",
                        "used": {"source": "vsphere-sdk", "query": "vm_consolidation"}}
            r = named[0]
            state = "디스크 통합이 필요합니다" if r["consolidation_needed"] else "디스크 통합이 필요하지 않습니다"
            # The cell reads like the snapshot table's ("예"/"아니오"), not "false".
            shown = dict(r, consolidation_needed="예" if r["consolidation_needed"] else "아니오")
            return {"ok": True, "status": 200, "resolved_name": r["vm"],
                    "headline": f"{ro}{r['vm']}: {state} (스냅샷 {r['snapshots']}개, {r['power_state']}, {r['host']}).",
                    "data": [shown], "used": {"source": "vsphere-sdk", "query": "vm_consolidation"},
                    "note": "runtime.consolidationNeeded read from vCenter. Reply with `headline`, then the row.",
                    "next": [f"{r['vm']} 스냅샷 보여줘", "디스크 통합이 필요한 VM 있어?"]}
        needed = [r for r in rows if r["consolidation_needed"]]
        needed.sort(key=lambda r: (r["host"], r["vm"]))
        if not needed:
            return {"ok": True, "status": 200, "data": [],
                    "headline": f"{ro}디스크 통합이 필요한 VM 은 없습니다 (VM {total}대의 runtime.consolidationNeeded 를 읽음).",
                    "note": "Every VM was read; none needs consolidation. Reply with `headline` only.",
                    "used": {"source": "vsphere-sdk", "query": "vm_consolidation"},
                    "next": ["스냅샷 있는 VM 이름이랑 며칠 됐는지 한 표로", "vCenter 알람 보여줘"]}
        shown = [dict(r, consolidation_needed="예") for r in needed]
        out = {"ok": True, "status": 200, "data": shown,
               "headline": f"{ro}디스크 통합이 필요한 VM {len(needed)}대 (VM {total}대 중): "
                           + ", ".join(r["vm"] for r in needed[:5]) + ("…" if len(needed) > 5 else "") + ".",
               "note": ("runtime.consolidationNeeded is true for these VMs: a snapshot delete or "
                        "consolidate did not finish. Reply with `headline`, then the table."),
               "used": {"source": "vsphere-sdk", "query": "vm_consolidation"},
               "next": [f"{needed[0]['vm']} 스냅샷 보여줘", "vCenter 알람 보여줘",
                        "스냅샷 삭제가 The parent virtual disk has been modified since the child was created 오류로 실패해 해결 방법"]}
        # vm and host stay under the cap (30 VMs dropped them first, QA on #27).
        return self._fit(shown, lambda data, cut: dict(out, data=data, **({"truncated": True} if cut else {})),
                         prefer_rows=True, as_table=True, preferred=("vm", "consolidation_needed", "host"))

    async def _vcenter_alarms(self, request: str, name: str) -> Optional[Dict[str, Any]]:
        """vCenter's triggered alarms as a table, or None when the SDK path is
        off or the read failed (the roadmap gate then sends the question on)."""
        if self.vim is None or not VIM_AVAILABLE or not hasattr(self.vim, "collect_triggered_alarms"):
            return None
        try:
            rows = await self.vim.collect_triggered_alarms()
        except Exception as exc:                       # noqa: BLE001
            log.info("alarms: read failed (%s)", exc)
            return None
        rows = [dict(r) for r in rows or []]
        # Newest first within each colour: the alarm that just fired is the
        # one asked about (QA on #27: oldest first read backwards).
        rows.sort(key=lambda r: str(r.get("time", "")), reverse=True)
        rank = {"red": 0, "yellow": 1}
        rows.sort(key=lambda r: rank.get(str(r.get("status", "")).lower(), 2))
        # The filters triggeredAlarmState can answer: colour and acknowledged.
        # ("Critical/red/미확인 알람" came back as the whole list, QA on #27.)
        low = (request or "").lower()
        filtered = ""
        if _ALARM_RED.search(low):
            rows, filtered = [r for r in rows if str(r.get("status", "")).lower() == "red"], "red "
        elif _ALARM_YELLOW.search(low):
            rows, filtered = [r for r in rows if str(r.get("status", "")).lower() == "yellow"], "yellow "
        if re.search(r"미확인|확인\s*안\s*된|unack|not\s*acknowledged", low):
            rows, filtered = [r for r in rows if not r.get("acknowledged")], filtered + "미확인 "
        # Object kind ("호스트 알람", "VM 알람"): entity_type is on every row.
        # Only when exactly one kind is asked; "호스트와 VM 알람" keeps both.
        kinds = [(t, word) for rx, t, word in _ALARM_SCOPES if rx.search(request or "")]
        if len(kinds) == 1:
            kind, word = kinds[0]
            rows = [r for r in rows if str(r.get("entity_type", "")).split(".")[-1] == kind]
            filtered += word
        target = (name or name_in_sentence(request) or "").strip()
        resolved = ""
        if target:
            named = [r for r in rows if same_object_name(str(r.get("entity") or ""), target)]
            resolved = named[0]["entity"] if named else target
            rows = named
            if not named and not await self._inventory_has(target):
                # Not in vCenter: an NSX gateway, a switch, a VKS cluster --
                # Operations' alerts know it (QA3 on #27: "T0-gw01 알람",
                # "arista-leaf01 알람 있어?" ended as not_found, which the
                # gateway does not hand on). Back to the old road.
                return None
        red = sum(1 for r in rows if str(r.get("status", "")).lower() == "red")
        yellow = sum(1 for r in rows if str(r.get("status", "")).lower() == "yellow")
        unack = sum(1 for r in rows if not r.get("acknowledged"))
        who = f"{resolved} 의 " if resolved else "vCenter 에 "
        if not rows:
            return {"ok": True, "status": 200, "data": [],
                    "headline": f"{who}트리거된 {filtered}알람이 없습니다 (vCenter 의 triggeredAlarmState 를 읽음).",
                    "note": "No triggered alarm in vCenter itself. Reply with `headline` only; Operations' alerts are ops_query's.",
                    "used": {"source": "vsphere-sdk", "query": "vcenter_alarms"},
                    **({"resolved_name": resolved} if resolved else {}),
                    "next": ["디스크 통합이 필요한 VM 있어?", "ESXi 호스트 목록이랑 연결 상태 보여줘"]}
        for r in rows:
            r["acknowledged"] = "예" if r.get("acknowledged") else "아니오"     # as the consolidation table
            r.pop("description", None)
        out = {"ok": True, "status": 200, "data": rows,
               "headline": f"{who}트리거된 {filtered}알람 {len(rows)}개 — red {red}, yellow {yellow}, 미확인 {unack}.",
               "note": ("vCenter's own triggered alarms (alarm definition, the object it fired on, red/yellow, "
                        "time, acknowledged). Reply with `headline`, then the table. Operations' alerts are ops_query's."),
               "used": {"source": "vsphere-sdk", "query": "vcenter_alarms"},
               **({"resolved_name": resolved} if resolved else {}),
               "next": [f"{rows[0]['entity']} 스냅샷 보여줘" if "consolidation" in str(rows[0].get("alarm", "")).lower()
                        else f"{rows[0]['entity']} 정보 전부 알려줘", "디스크 통합이 필요한 VM 있어?"]}
        # Under the cap the columns that say WHICH alarm on WHAT stay; with 18+
        # alarms `alarm`, with 31 `entity` went first (QA on #27).
        # Cut tables say how many of the N are in the table, in the headline
        # the model repeats (QA2 on #27: "40개" over a 21-row table).
        def assemble(data, cut):
            built = dict(out, data=data, **({"truncated": True} if cut else {}))
            if cut:
                m = re.match(r"(\d+) of \d+ rows", str((data or {}).get("_note", "")) if isinstance(data, dict) else "")
                shown = m.group(1) if m else str(max(0, str((data or {}).get("table", "")).count("\n") - 1)
                                                  if isinstance(data, dict) else len(data or []))
                built["headline"] = f"{out['headline']} 표에는 그중 {shown}개 (red 먼저, 최근 순)."
            return built
        return self._fit(rows, assemble, prefer_rows=True, as_table=True,
                         preferred=("alarm", "entity", "status", "time", "acknowledged"))

    async def _vc_licenses(self, request: str, name: str) -> Optional[Dict[str, Any]]:
        """vCenter's licences (issue #46): one row per licence -- name,
        product, edition, masked key, expiry, use, what it is assigned to --
        or, for a host question or a named object, one row per assignment.
        None when the SDK path is off; a failed read says so."""
        if self.vim is None or not VIM_AVAILABLE or not hasattr(self.vim, "collect_licenses"):
            return None
        from datetime import datetime as _datetime
        from .vim_client import _local_tz
        used = {"source": "vsphere-sdk", "query": "vcenter_licenses"}
        try:
            got = await self.vim.collect_licenses()
        except Exception as exc:                       # noqa: BLE001
            log.info("licenses: read failed (%s)", exc)
            return {"ok": True, "status": 200, "data": [], "error": "license_read_failed",
                    "suggested_reply": (f"vCenter 라이선스 조회에 실패했습니다({type(exc).__name__}). "
                                        "지금은 라이선스 목록을 답할 수 없습니다."),
                    "note": "Reply with `suggested_reply` only; do not answer from memory.", "used": used}
        today = _datetime.now(_local_tz()).date()
        licenses = [dict(x) for x in (got or {}).get("licenses") or []]
        assigned = [dict(x) for x in (got or {}).get("assigned") or []]
        failed = bool((got or {}).get("errors"))
        by_key = {lic.get("key"): lic for lic in licenses}
        low = (request or "").lower()
        expiry_asked = bool(_LICENSE_EXPIRY.search(low))
        # A change request is answered with what is there, read-only first (M1).
        ro = _READ_ONLY_LICENSE if _ASKS_LICENSE_CHANGE.search(request or "") else ""
        # Over-use is the list's use/total, not the host table (L3).
        overuse = bool(_LICENSE_OVERUSE.search(low))
        # A product word given as the name is no object (QA on #51 H1).
        given = (name or "").strip()
        product_name = given.lower() in _LICENSE_PRODUCT_NAMES
        hosts = (not overuse and (bool(re.search(r"호스트|host|esx", low))
                                  or given.lower() in ("esxi", "esx", "host", "hosts", "호스트")))
        vsan = "vsan" in low or given.lower() == "vsan"
        evaluation_only = bool(_LICENSE_UNASSIGNED.search(low) or _LICENSE_EVALUATION.search(low))
        # Every object the sentence names that is in the assignment list
        # ("esx08,esx09 라이선스" listed everything, QA on #51 L3), then the
        # one name the model or the sentence gave.
        def named(entity: str) -> bool:
            full = entity.lower()
            short = full.split(".")[0]
            return any(re.search(r"(?<![a-z0-9_-])" + re.escape(n) + r"(?![a-z0-9_-]|\.[a-z])", low)
                       for n in {full, short} if n)
        targets = sorted({str(a.get("entity") or "") for a in assigned
                          if a.get("entity") and named(str(a.get("entity")))}, key=str.lower)
        target = "" if product_name else (given or name_in_sentence(request) or "").strip()
        if target.lower() in _LICENSE_PRODUCT_NAMES:
            target = ""
        if target and not any(same_object_name(t, target) for t in targets):
            matched = [str(a.get("entity") or "") for a in assigned
                       if same_object_name(str(a.get("entity") or ""), target)]
            targets = sorted(set(targets) | set(matched), key=str.lower)
        others = "NSX·VCF Operations 라이선스는 이 목록에 없음."

        def counts(soon: int, expired: int) -> str:
            # Asked about expiry and none is near: say so instead of nothing (L2).
            parts = []
            if soon or expiry_asked:
                parts.append(f"30일 안 만료 {soon}")
            if expired or expiry_asked:
                parts.append(f"만료됨 {expired}")
            return ", ".join(parts)

        if target and not targets and not failed:
            # A name the assignment list does not hold: not "no licence" (H1).
            kinds: Dict[str, int] = {}
            for item in assigned:
                kinds[_license_target_kind(item)] = kinds.get(_license_target_kind(item), 0) + 1
            held = " · ".join(f"{k} {n}" for k, n in kinds.items())
            return {"ok": True, "status": 200, "data": [], "used": dict(used, resolved_name=target),
                    "headline": (f"'{target}' 이라는 이름의 객체가 vCenter 라이선스 할당 목록에 없습니다"
                                 + (f" (할당 {len(assigned)}건: {held})." if assigned else ".")),
                    "note": "Reply with `headline` only; do not guess a licence for that name. " + others,
                    "next": ["ESXi 호스트별 라이선스 보여줘", "vCenter 라이선스 알려줘"]}
        if hosts or targets or vsan or evaluation_only:
            rows, soon, expired = [], 0, 0
            for item in assigned:
                kind = _license_target_kind(item)
                entity = str(item.get("entity") or "")
                if targets and entity not in targets:
                    continue
                if not targets:
                    if vsan and not kind.startswith("vSAN"):
                        continue
                    if hosts and not vsan and kind != "ESXi":
                        continue
                lic = by_key.get(item.get("key"), {})
                evaluation = bool(lic.get("evaluation"))
                if evaluation_only and not evaluation:
                    continue
                if evaluation and kind != "vCenter":
                    # vCenter's evaluation block is vCenter's own period; a
                    # host's evaluation runs from its own install (M3).
                    expires, left = "만료일 모름(평가판, 호스트마다 다름)", None
                else:
                    expires, left = _license_expiry(str(lic.get("expires") or ""), today, evaluation)
                soon += 1 if left is not None and 0 <= left <= 30 else 0
                expired += 1 if left is not None and left < 0 else 0
                rows.append({"_left": left, "target": entity or "-", "kind": kind,
                             # The licence list's own name: an assignment may call the same
                             # evaluation key "Evaluation Mode" where the list says "Product
                             # Evaluation" (157) -- one name for one key across both tables.
                             "license": shown_license_value(lic.get("name") or item.get("name")),
                             "edition": lic.get("edition") or "-",
                             "key": shown_license_key(item.get("key")), "expires": expires})
            rows.sort(key=lambda r: str(r["target"]).lower())   # esx08, esx09, ... (157 came in any order)
            if expiry_asked:
                # Asked about expiry: the nearest first, undated last (M2).
                rows.sort(key=lambda r: (r["_left"] is None, r["_left"] if r["_left"] is not None else 0))
            undated = any(r["expires"] == NO_DATE for r in rows)
            for r in rows:
                r.pop("_left")
            if len({r["kind"] for r in rows}) == 1:
                for r in rows:
                    r.pop("kind")                       # "ESXi" on every row says nothing
            if targets:
                one = target if target and same_object_name(targets[0], target) else targets[0]
                what = (f"{one} 에" if len(targets) == 1
                        else f"{targets[0]} 외 {len(targets) - 1}개 객체에")
            elif vsan:
                what = "vSAN 클러스터에"
            elif hosts or evaluation_only:
                what = "ESXi 호스트에" if hosts else "객체에"
            else:
                what = "객체에"
            if failed:
                return {"ok": True, "status": 200, "data": [], "error": "license_assignments_failed",
                        "suggested_reply": (f"vCenter 의 라이선스 할당 조회에 실패해 {what} 할당된 라이선스를 "
                                            "알 수 없습니다. \"vCenter 라이선스 알려줘\" 로 라이선스 목록은 볼 수 있습니다."),
                        "note": "Reply with `suggested_reply` only.", "used": used}
            if not rows:
                none = (f"{what} 평가판(정식 라이선스 미할당)으로 도는 것이 없습니다" if evaluation_only
                        else f"{what} 할당된 라이선스가 vCenter 에 없습니다")
                return {"ok": True, "status": 200, "data": [], "used": used,
                        "headline": ro + none + " (LicenseAssignmentManager 를 읽음).",
                        "note": "Reply with `headline` only. " + others,
                        "next": ["vCenter 라이선스 알려줘"]}
            tail = counts(soon, expired)
            label = (f"{what} 평가판(정식 라이선스 미할당)으로 도는 것 {len(rows)}건" if evaluation_only
                     else f"{what} 할당된 라이선스 {len(rows)}건")
            out = {"ok": True, "status": 200, "data": rows, "used": used,
                   "headline": (ro + label + (f" — {tail}" if tail else "") + ". 키는 끝 묶음만 가림."
                                + (" " + NO_DATE_HINT if undated else "")),
                   "note": ("Licences vCenter assigned to each object. Reply with `headline`, then the table; "
                            "never print or guess the hidden part of a key. " + others),
                   "next": ["vCenter 라이선스 알려줘", "ESXi 호스트 목록이랑 연결 상태 보여줘"]}
            return self._fit(rows, lambda data, cut: _license_page(out, data, cut, len(rows)),
                             prefer_rows=True, as_table=True,
                             preferred=("target", "license", "expires", "key"))
        if not licenses:
            return {"ok": True, "status": 200, "data": [], "used": used,
                    "headline": ro + "vCenter 가 보고한 라이선스가 없습니다 (LicenseManager 를 읽음, 0개).",
                    "note": "Reply with `headline` only; do not answer from memory. " + others}
        per_key: Dict[str, List[Dict[str, Any]]] = {}
        for item in assigned:
            per_key.setdefault(item.get("key"), []).append(item)
        rows, evaluation, eval_in_use, soon, expired, over = [], 0, 0, 0, 0, 0
        for lic in licenses:
            is_eval = bool(lic.get("evaluation"))
            expires, left = _license_expiry(str(lic.get("expires") or ""), today, is_eval)
            if is_eval and lic.get("expires"):
                expires += " · vCenter 평가 기간"
            mine = per_key.get(lic.get("key"), [])
            evaluation += 1 if is_eval else 0
            eval_in_use += 1 if is_eval and mine else 0
            soon += 1 if left is not None and 0 <= left <= 30 else 0
            expired += 1 if left is not None and left < 0 else 0
            kinds: Dict[str, List[str]] = {}
            for item in sorted(mine, key=lambda a: str(a.get("entity") or "").lower()):   # "esx08 외 3", not esx10
                kinds.setdefault(_license_target_kind(item), []).append(str(item.get("entity") or ""))
            to = " · ".join(f"{k} {names[0]}" if len(names) == 1 else f"{k} {len(names)}개 ({names[0]} 외 {len(names) - 1})"
                            for k, names in kinds.items())
            total, use = lic.get("total"), lic.get("used")
            over += 1 if isinstance(total, (int, float)) and total > 0 and isinstance(use, (int, float)) and use > total else 0
            usage = (f"{use if use is not None else '-'}/{total if total else '무제한'} {lic.get('unit') or ''}".strip()
                     if use is not None or total else "-")
            rows.append({"_left": left, "license": shown_license_value(lic.get("name")),
                         "product": " ".join(x for x in (lic.get("product"), lic.get("version")) if x) or "-",
                         "edition": lic.get("edition") or "-", "key": shown_license_key(lic.get("key")),
                         "expires": expires, "used": usage,
                         "assigned_to": to or ("조회 실패" if failed else "-")})
        if expiry_asked:
            # Asked about expiry: the nearest first, undated last (M2).
            rows.sort(key=lambda r: (r["_left"] is None, r["_left"] if r["_left"] is not None else 0))
        undated = any(r["expires"] == NO_DATE for r in rows)
        for r in rows:
            r.pop("_left")
        # An evaluation licence has no product, version or count: columns that
        # say "-" on every row say nothing (157, 2026-10-21).
        for col in ("product", "edition", "used"):
            if all(r[col] == "-" for r in rows):
                for r in rows:
                    r.pop(col)
        # An evaluation entry nothing uses is counted apart (QA on #51 M4).
        parts = ([f"평가판 {evaluation}" + (f"(할당 {eval_in_use})" if eval_in_use < evaluation and not failed else "")]
                 if evaluation else [])
        tail = counts(soon, expired)
        parts += [tail] if tail else []
        if overuse:
            parts.append(f"총량을 넘게 쓰는 라이선스 {over}")
        headline = (ro + f"vCenter 가 가진 라이선스 {len(rows)}개" + (" — " + ", ".join(parts) if parts else "")
                    + ". 키는 끝 묶음만 가림. " + others + (" " + NO_DATE_HINT if undated else "")
                    + (" 할당 대상 조회 실패(assignments read failed)." if failed else ""))
        out = {"ok": True, "status": 200, "data": rows, "used": used, "headline": headline,
               "note": ("vCenter's own licences (LicenseManager): name, product, edition, key with its tail hidden "
                        "(never print or guess the hidden part), expiry, use, what it is assigned to. "
                        "Reply with `headline`, then the table."),
               "next": ["ESXi 호스트별 라이선스 보여줘", "vCenter 알람 보여줘"]}
        return self._fit(rows, lambda data, cut: _license_page(out, data, cut, len(rows)),
                         prefer_rows=True, as_table=True,
                         preferred=("license", "edition", "expires", "assigned_to", "key"))

    async def _inventory_has(self, target: str) -> bool:
        """Is there a VM, host, cluster or datastore of this name? True when
        it cannot be told (the SDK read fails): no false not_found."""
        try:
            for kind in ("VirtualMachine", "HostSystem", "ClusterComputeResource", "Datastore"):
                names = await self.vim.collect_map(self.vim_type(kind), ["name"])
                if any(same_object_name(str(v.get("name") or ""), target) for v in (names or {}).values()):
                    return True
            return False
        except Exception:                               # noqa: BLE001
            return True

    def _kb_status(self) -> Dict[str, Any]:
        """Knowledge-base block of server_info, with the mode in it."""
        status = dict(self.kb.status())
        status["mode"] = "external" if self.kb_external else "builtin"
        if self.kb_external:
            status["documents_answered_by"] = "platform knowledge base"
            if self.config.kb_source:
                status["source_unread"] = self.config.kb_source
        return status

    # ------------------------------------------------------------------ 1/5
    def list_categories(self, prefix: str = "", depth: int = 2) -> Dict[str, Any]:
        """List the API categories, largest first. Meta tool 1 of 5.

        Args:
            prefix: keep only categories under this dotted prefix, e.g.
                'vcenter'.
            depth: how many dotted segments a category name keeps; clamped to
                1..4, so a larger value means finer-grained categories.

        Returns:
            {"total_operations", "categories", "hint"}, plus
            "omitted_smaller_categories" counting the categories dropped to
            fit the response cap.
        """
        depth = max(1, min(int(depth), 4))
        categories = self.index.categories(prefix=prefix, depth=depth)
        def build(kept: List[Any], dropped: int) -> Dict[str, Any]:
            """Assemble the category listing from the categories that still fit.

            Args:
                kept: the categories still included.
                dropped: how many were dropped to fit the cap.

            Returns:
                The result dict handed back to the caller.
            """
            out: Dict[str, Any] = {
                "total_operations": len(self.index.operations),
                "categories": kept,
                "hint": ("Pass a category to vcenter_search_api to narrow a "
                         "search, e.g. category='vcenter.vm'."),
            }
            if dropped:
                out["omitted_smaller_categories"] = dropped
            return out

        return self._fit_items(categories[:60], build)

    # ------------------------------------------------------------------ 2/5
    def search_api(
        self,
        query: str,
        limit: int = 8,
        method: Optional[str] = None,
        category: Optional[str] = None,
        include_mutating: bool = True,
    ) -> Dict[str, Any]:
        """Rank operations against a text query. Meta tool 2 of 5.

        Args:
            query: free text matched against op ids, paths and summaries.
            limit: how many hits to return; clamped to 1..max_search_results.
            method: keep only this HTTP method; "" means unset.
            category: keep only this category; "" means unset.
            include_mutating: when False, drop everything but the safe reads.

        Returns:
            {"query", "match_count", "results", "next_step"}, plus
            "omitted_lower_ranked" counting the hits dropped to fit the cap.
        """
        limit = max(1, min(int(limit), self.config.max_search_results))
        # "" is how a scalar-only tool-calling stack says "not set"
        hits = self.index.search(
            query=query, limit=limit, method=method or None,
            category=category or None, include_mutating=include_mutating,
        )
        results = [op.brief() for op, _ in hits]

        def build(kept: List[Any], dropped: int) -> Dict[str, Any]:
            """Assemble the search result from the hits that still fit.

            Args:
                kept: the operation briefs still included.
                dropped: how many lower-ranked hits were dropped.

            Returns:
                The result dict handed back to the caller.
            """
            out: Dict[str, Any] = {
                "query": query,
                "match_count": len(kept),
                "results": kept,
                "next_step": ("Call vcenter_describe_api with an op_id to see "
                              "its parameters before invoking it."),
            }
            if dropped:
                out["omitted_lower_ranked"] = dropped
            return out

        return self._fit_items(results, build)

    # ------------------------------------------------------------------ 3/5
    def describe_api(
        self,
        op_id: str,
        max_depth: Optional[int] = None,
        include_example: bool = True,
    ) -> Dict[str, Any]:
        """Describe one operation's parameters and schemas. Meta tool 3 of 5.

        Args:
            op_id: the operation to describe.
            max_depth: how deep to expand $ref schemas; 0 or None means the
                configured default, and the value is clamped to
                MAX_DEPTH_CEILING so a model-supplied number cannot explode a
                branching $ref graph.
            include_example: also build "example_call", and "example_usage"
                when usage examples are enabled in the config.

        Returns:
            {"op_id", "method", "path", "category", "spec", "summary",
            "description", "deprecated", "mutating", "path_parameters",
            "query_parameters", "request_body", "responses"}, plus "safety"
            for a mutating operation and the example keys -- all passed
            through _shrink_description to fit the cap. For an unknown op_id:
            {"error": "unknown operation '<op_id>'", "did_you_mean": [...]}.
        """
        op = self.index.get(op_id)
        if op is None:
            suggestions = [o.brief() for o, _ in self.index.search(op_id, limit=5)]
            return {
                "error": f"unknown operation '{op_id}'",
                "did_you_mean": suggestions,
            }
        document = self.index.specs.get(op.spec_name, {})
        # Unclamped, a model-supplied max_depth turns a branching $ref graph
        # into a multi-hundred-MB expansion. Ceiling it. 0 means "use default".
        depth = max(1, min(int(max_depth or self.config.max_schema_depth),
                           MAX_DEPTH_CEILING))

        body_schema = body_schema_of(op.request_body, document)
        body_summary = summarize_schema(body_schema, document, depth) if body_schema else None

        responses: Dict[str, Any] = {}
        for status, response in list(op.responses.items())[:6]:
            if not isinstance(response, dict):
                continue
            schema = body_schema_of(response, document)
            responses[str(status)] = {
                "description": str(response.get("description", ""))[:200],
                "schema": summarize_schema(schema, document, min(depth, 3)) if schema else None,
            }

        out: Dict[str, Any] = {
            "op_id": op.op_id,
            "method": op.method.upper(),
            "path": op.full_path,
            "category": op.category,
            "spec": op.spec_name,
            "summary": op.summary,
            "description": op.description[:1500],
            "deprecated": op.deprecated,
            "mutating": op.is_mutating,
            "path_parameters": [describe_parameter(p, document) for p in op.path_params()],
            "query_parameters": [describe_parameter(p, document) for p in op.query_params()],
            "request_body": body_summary,
            "responses": responses,
        }
        if op.is_mutating:
            out["safety"] = (
                "read-only server: this call will be refused"
                if self.config.read_only else
                "mutating: pass confirm=true to vcenter_invoke_api after telling "
                "the user exactly what will change"
            )
        if include_example and self.config.usage_examples:
            # The skeleton below says how to shape the call. This says when to
            # make it, in the words a person would use -- which is the half a
            # small model keeps getting wrong.
            out["example_usage"] = usage_example(op, document,
                                                 read_only=self.config.read_only)
        if include_example:
            out["example_call"] = {
                "op_id": op.op_id,
                "path_params": {p["name"]: f"<{p['name']}>" for p in op.path_params()},
                "query": {p["name"]: "<value>" for p in op.query_params()
                          if p.get("required")},
                "body": example_from_schema(body_summary) if body_summary else None,
            }
        if not op.is_mutating:
            # 읽기인데 여기까지 왔다는 것은 세 단계 경로를 타고 있다는 뜻이다.
            # 그 세 번째 호출에서 턴이 죽는 것을 실환경에서 반복해서 봤다.
            # 지금 멈추고 한 번에 답하는 길을 알려준다.
            out["read_hint"] = (
                "This is a read. Do NOT follow up with vcenter_invoke_api -- "
                "call vcenter_query(request=\"<the user's question>\") instead "
                "and it answers in this one call. Three calls in a turn is "
                "where this platform cuts the answer off.")
        return self._shrink_description(out, op, document, depth)

    def _shrink_description(self, out: Dict[str, Any], op, document: Dict[str, Any],
                            depth: int) -> Dict[str, Any]:
        """Fit a description into the cap while keeping it a description.

        This is the step that tells the model which parameters exist. Letting
        the generic truncation replace it with a text preview would leave the
        model to guess the payload -- exactly what the three-step flow exists
        to prevent. So degrade by detail, in the order that costs the model
        least: schema depth, then the response schemas, then the examples,
        then prose, then parameter detail, and only last the parameters
        themselves.

        Args:
            out: the description describe_api built, modified in place.
            op: the operation it describes, re-read for shallower schemas.
            document: the spec document the operation came from.
            depth: the schema depth `out` was built at.

        Returns:
            `out` once it fits, or -- when nothing else works -- a minimal
            dict of "op_id", "method", "path", the bare parameter names and a
            "note", plus "mutating" when it applies. Degraded keys are listed
            under "omitted".
        """
        cap = self.config.max_response_chars

        def size(candidate: Dict[str, Any]) -> int:
            """Wire size of one candidate description.

            Args:
                candidate: the description dict as it currently stands.

            Returns:
                Its length once serialised the way the platform receives it.
            """
            return wire_len(candidate)

        def done() -> bool:
            """Whether the description now fits the response cap."""
            return size(out) <= cap

        if done():
            return out

        body_schema = body_schema_of(op.request_body, document)
        for shallower in range(depth - 1, 0, -1):
            if body_schema:
                out["request_body"] = summarize_schema(body_schema, document,
                                                       shallower)
            out["path_parameters"] = [describe_parameter(p, document, 1)
                                      for p in op.path_params()]
            out["query_parameters"] = [describe_parameter(p, document, 1)
                                       for p in op.query_params()]
            out["schema_depth"] = shallower
            if done():
                return out

        # 버리는 순서가 곧 중요도 순서다. 응답 스키마는 나중에 다시 물어보면
        # 되지만, 요청 본문 예시를 잃으면 모델이 페이로드를 지어낸다. 그래서
        # 응답부터 버리고 example_call 을 가장 끝까지 들고 간다.
        for key in ("responses", "example_usage", "example_call"):
            if key in out:
                del out[key]
                out.setdefault("omitted", []).append(key)
                if done():
                    return out

        # One line per parameter. An operation like GET /vcenter/vm has a dozen
        # filters: the nested form does not fit, a list of bare names is not
        # actionable, and this middle form -- name, type, and enum values -- is
        # exactly what the model needs to build the call.
        out["path_parameters"] = [compact_parameter(p, document)
                                  for p in op.path_params()]
        out["query_parameters"] = [compact_parameter(p, document)
                                   for p in op.query_params()]
        out["parameter_format"] = "name (in, type[, required]) one of: values"
        if done():
            return out

        for key in ("description", "request_body", "summary"):
            if key in out:
                del out[key]
                out.setdefault("omitted", []).append(key)
                if done():
                    return out

        for keep in (12, 8, 5, 3, 2, 1):
            if len(out.get("query_parameters", [])) > keep:
                out["more_query_parameters"] = (
                    len(out["query_parameters"]) - keep)
                out["query_parameters"] = out["query_parameters"][:keep]
                if done():
                    return out

        # Parameters are the one thing worth keeping if nothing else fits.
        def name_of(param: Any) -> str:
            """The bare name of one parameter entry.

            Args:
                param: a parameter dict, or an already-compacted string.

            Returns:
                The parameter's name, the string itself, or '?' when the dict
                carries no name.
            """
            return param if isinstance(param, str) else param.get("name", "?")

        essential = {
            "op_id": out["op_id"],
            "method": out["method"],
            "path": out["path"],
            "path_parameters": [name_of(p) for p in out.get("path_parameters", [])],
            "query_parameters": [name_of(p) for p in out.get("query_parameters", [])],
            "note": ("Schema too large for one response. Parameter names only; "
                     "raise VC_MAX_RESPONSE_CHARS for their types."),
        }
        if out.get("mutating"):
            essential["mutating"] = True
        return essential

    # ------------------------------------------------------------------ 4/5

    async def _await_approval(self, prepared) -> Optional[Dict[str, Any]]:
        """None means go ahead; a dict is the refusal to return to the model.

        Args:
            prepared: the request awaiting a decision; GET, HEAD and OPTIONS
                are never gated.

        Returns:
            None to go ahead, otherwise a refusal dict whose "error" is
            "denied_by_operator", "approval_timeout" or "approval_unavailable",
            carrying "detail", "request" and, where there was one,
            "request_id".
        """
        if self.approvals is None:
            return None
        if prepared.method.upper() in ("GET", "HEAD", "OPTIONS"):
            return None

        decision = await self.approvals.wait_for(
            summary=f"{prepared.method.upper()} {prepared.url}",
            detail=prepared.describe(),
        )
        if decision.outcome == APPROVED:
            return None
        if decision.outcome == DENIED:
            return {"error": "denied_by_operator",
                    "detail": "An operator declined this change on the server.",
                    "request": prepared.describe(),
                    "request_id": decision.request_id}
        if decision.outcome == TIMEOUT:
            return {"error": "approval_timeout",
                    "detail": (f"No operator decision within "
                               f"{self.approvals.timeout:.0f}s, so nothing was "
                               f"changed. Ask the user to have an operator "
                               f"approve request {decision.request_id} on the "
                               f"MCP host, then try again."),
                    "request": prepared.describe(),
                    "request_id": decision.request_id}
        return {"error": "approval_unavailable",
                "detail": ("Writes require operator approval and the approval "
                           "channel is not working, so the call was refused: "
                           + decision.detail),
                "request": prepared.describe()}

    async def _same_list_again(self, request: str,
                               limit: int) -> Optional[Dict[str, Any]]:
        """직전에 훑은 컬렉션을 이번 조건으로 다시 답한다.

        "여유 공간이 80% 미만인 게 있어?" 에는 무엇을 볼지가 없다. 사람에게는
        앞 턴에서 이미 말한 것이지만 문장 안에는 없어서 아무 오퍼레이션에도
        안 걸렸다. 조건을 말하는 문장일 때만 되살린다 -- 아무 문장이나 앞
        컬렉션으로 보내면 엉뚱한 답이 나온다.

        Args:
            request: 사용자의 문장.
            limit: 이번 턴의 행 상한.

        Returns:
            같은 컬렉션의 답, 또는 되살릴 근거가 없으면 None.
        """
        if not (infer_threshold(request) or _asks_a_power_filter(request)):
            return None
        op_id = self.turns.recall_last_list()
        if not op_id or op_id not in self.index.operations:
            # Nothing to recall (a fresh session, or the service restarted
            # and its memory with it). The condition itself can still name
            # the collection: a free-space or capacity percentage is a
            # datastore question in vCenter, nothing else carries free_pct.
            # Cold, "여유 공간이 20% 미만인 게 있어?" ended in no_match
            # (2026-10-02); the same words after a list had worked.
            op_id = self._collection_for_condition(request)
            if not op_id:
                return None
            log.info("cold condition %r: trying %s", request, op_id)
        else:
            log.info("re-running %s for the follow-up %r", op_id, request)
        out = await self.invoke_api(op_id, limit=limit, request=request)
        if isinstance(out, dict) and "used" not in out:
            # invoke_api does not name the operation; query() normally
            # does. Without it the headline counted datastores in 대
            # ("전체 9대 중 0대", 2026-10-02) and the suggestions had no
            # subject to go on.
            op = self.index.operations.get(op_id)
            out["used"] = {"op_id": op_id, "method": "GET",
                           "path": op.full_path if op is not None else "",
                           "matched_by": "previous list"}
        return out

    def _collection_for_condition(self, request: str) -> str:
        """The collection a subject-less condition can only be about.

        Args:
            request: The user's sentence, carrying a threshold or a power
                word but no collection name.

        Returns:
            The op_id of the collection list to run, or "" when the words
            fit more than one collection (then the caller asks).
        """
        glued = re.sub(r"\s+", "", (request or "").lower())
        path = ""
        if infer_threshold(request) and any(
                w in glued for w in ("여유", "free", "남은", "용량", "capacity",
                                     "공간", "space", "디스크", "disk",
                                     "스토리지", "storage")):
            path = "/api/vcenter/datastore"
        elif _asks_a_power_filter(request) and not any(
                w in glued for w in ("호스트", "host", "esxi")):
            path = "/api/vcenter/vm"
        if not path:
            return ""
        op = next((o for o in self.index.operations.values()
                   if o.method == "get" and o.full_path == path
                   and not o.path_params()), None)
        return op.op_id if op is not None else ""

    async def invoke_api(
        self,
        op_id: str,
        path_params: Any = None,
        query: Any = None,
        body: Any = None,
        confirm: bool = False,
        strict: bool = True,
        select: str = "",
        budget: Optional[int] = None,
        sort: str = "",
        top: int = 0,
        limit: int = 0,
        request: str = "",
        page_offset: int = 0,
    ) -> Dict[str, Any]:
        """Run one operation by op_id and shape its response. Meta tool 4 of 5.

        Derives, orders and only then cuts the rows, so "the five largest" is
        chosen from every row rather than from the ones that happened to fit.

        Args:
            op_id: the operation to call.
            path_params: values for the '{...}' path segments; an object or a
                JSON string.
            query: query-string filters; an object or a JSON string.
            body: request body; an object or a JSON string.
            confirm: the caller's explicit go-ahead, which policy demands
                before a mutating call runs.
            strict: reject parameters the operation does not declare.
            select: comma-separated fields to keep; it fails open, so a select
                matching nothing leaves every field in place.
            budget: character cap for this response, instead of the config's.
            sort: column to order the rows by before anything is cut; when the
                rows carry no such column nothing is ordered and `top` is
                dropped rather than cutting an arbitrary slice.
            top: keep only the first N rows after sorting.
            request: the user's sentence when known; it decides which columns
                survive when the table has to shrink.
            limit: cap the rows when `top` was not given.

        Returns:
            {"request", "status", "ok", "data"}, plus "showing" (how many of
            how many), "sort_not_applied", "note" (select matched nothing),
            "truncated" and "hint" where they apply. Errors:
            {"error": "invalid_arguments" | "blocked_by_policy" |
            "request_failed", "detail": ...}, an approval refusal from
            _await_approval, or {"error": "unknown operation '<op_id>'",
            "did_you_mean": [...]}.
        """
        try:
            path_params = parse_json_arg("path_params", path_params)
            query = parse_json_arg("query", query)
            body = parse_json_arg("body", body)
        except ArgumentError as exc:
            return bad_argument(exc, path_params, query, body)
        op = self.index.get(op_id)
        if op is None:
            suggestions = [o.brief() for o, _ in self.index.search(op_id, limit=5)]
            return {"error": f"unknown operation '{op_id}'",
                    "did_you_mean": suggestions}
        try:
            self.policy.check(op, confirmed=bool(confirm))
            prepared = build_request(
                op, self.config.base_url,
                path_params=path_params, query=query, body=body, strict=strict,
                document=self.index.specs.get(op.spec_name),
            )
        except PolicyError as exc:
            return {"error": "blocked_by_policy", "detail": str(exc)}
        except ValidationError as exc:
            return {"error": "invalid_arguments", "detail": str(exc),
                    "hint": f"Run vcenter_describe_api(op_id='{op.op_id}')."}

        refusal = await self._await_approval(prepared)
        if refusal is not None:
            return refusal

        log.info("invoke %s", prepared.describe())
        try:
            status, payload, headers = await self.client.send(prepared)
        except Exception as exc:  # noqa: BLE001 - reported back to the model
            # Scrubbed and clipped (#764 K-57): the exception's text went out as it was, account and all.
            return {"error": "request_failed",
                    "detail": failure_text(exc, self.config.vc_user, self.config.vc_password),
                    "request": prepared.describe()}

        payload = redact(payload)
        if status >= 400:
            # An error body is free text under any key, and redact() masks by key only (#764 K-57, review R805-3).
            payload = scrub_values(payload, self.config.vc_user, self.config.vc_password)
        # 인증서 본문은 수천 자다. 그대로 두면 응답이 잘려 아무 의미 없는
        # base64 조각만 남고, 정작 물어본 발급자와 만료일이 사라진다.
        payload = summarize_certificates(payload)
        # Derive, order, then cut. Doing this before the response is trimmed is
        # the whole point: "the five largest" must be chosen from all the rows,
        # not from the ones that happened to fit.
        payload = enrich_rows(payload)
        if self.config.readable_units:
            payload = readable_rows(payload)
        # "여유 20% 미만": keep the rows under the line here. Left to the
        # model, the answer was every datastore, called "the ones under 20%".
        matched = ""
        filter_note = ""
        filtered_on: List[str] = []
        if request and isinstance(payload, list):
            before = len(payload)
            notes: List[str] = []
            # "꺼져 있는 VM": the power word is a filter here too.
            kept = power_filter(payload, request)
            if len(kept) != len(payload):
                notes.append(f"power: {len(kept)} of {len(payload)}")
                payload = without_constant_power(kept, request, int(self.config.max_response_chars))
            columns_now = list(payload[0]) if payload and isinstance(payload[0], dict) else []
            for spec in (infer_threshold(request),
                         infer_numeric_threshold(request, columns_now)):
                if spec and payload:
                    payload, note = apply_threshold(payload, spec)
                    if note:
                        notes.append(note)
                        # 거른 열은 화면에 남아야 한다. free_pct 로 걸러
                        # 놓고 그 열을 상한 때문에 떨어뜨리면, 조건이 맞게
                        # 걸렸는지 사용자가 확인할 방법이 없다 -- 화면에는
                        # 이름과 free_GB 만 남았다.
                        filtered_on.append(spec[0])
            if notes:
                filter_note = "; ".join(notes)
                matched = f"{len(payload)} of {before}"
        # 정렬을 못 했는데 상위 몇 개만 잘라 보내면, 아무 스무 줄이 "가장 큰
        # 스무 개" 가 된다. 실환경에서 모델이 sort=used_space_GB 로 부른 것을
        # REST 목록이 조용히 무시하고 top 20 을 그대로 잘라 보냈다.
        sort_note = ""
        datastore_list = (bool(request) and op.full_path == "/api/vcenter/datastore"
                          and isinstance(payload, list))
        fullest = ""
        if datastore_list:
            ranked = sort_rows([r for r in payload if isinstance(r, dict)
                                and isinstance(r.get("free_pct"), (int, float))], "free_pct asc")
            fullest = str(ranked[0].get("name") or "") if ranked else ""
        if datastore_list and not sort:
            # The fullest first (admin, 2026-10-26): inventory order put the
            # datastore that needs attention wherever vCenter listed it.
            # free_pct ascending is used_pct descending; ties keep vCenter's
            # order, and "나머지 보여줘" re-runs this with the same empty sort.
            payload = sort_rows(payload, "free_pct asc")
        if datastore_list and sort and not re.search(r"여유|free|capacity|용량", sort, re.I) and (
                re.search(r"사용률|사용율|used|usage|utili", sort, re.I)
                or (re.search(r"사용률|사용율", request or "")
                    and not re.search(r"여유|free|전체\s*용량", request or "", re.I))):
            # "데이터스토어 사용률 높은 순으로": used_pct is only computed when
            # the columns are shaped below, so the sort key found no such
            # field -- the sentence's quantity word was read as "datastore"
            # and the rows came back by name. It is free_pct the other way
            # round; the direction is the sort's, else the sentence's.
            parts = sort.split()
            glued_req = re.sub(r"\s+", "", (request or "").lower())
            ascending = ((len(parts) > 1 and parts[1].lower().startswith("asc"))
                         if re.search(r"사용률|사용율|used|usage|utili", sort, re.I)
                         else any(w in glued_req for w in _ORDER_ASC + _SUPERLATIVE_ASC))
            payload = sort_rows(payload, "free_pct desc" if ascending else "free_pct asc")
            sort = ""
        if sort:
            usable, columns = resolve_sort_key(payload, sort)
            if not usable and request:
                # The model's own name for the column matched nothing; the
                # sentence may still say what it meant ("여유 적은 순으로").
                guessed, _ = infer_sort_top(request, "", top)
                if guessed:
                    usable, columns = resolve_sort_key(payload, guessed)
            if usable:
                payload = sort_rows(payload, usable)
            else:
                sort_note = (f"Could not order by {sort!r}: this collection has "
                             f"no such field. Fields: {', '.join(columns[:8])}. "
                             "The rows below are in inventory order, so do not "
                             "call them the top or bottom of anything.")
                top = 0
        showing = ""
        total_rows = len(payload) if isinstance(payload, list) else 0
        if page_offset and isinstance(payload, list):
            # "나머지 보여줘": the same list, from the row the last page
            # stopped at. Same sort, so the pages agree with each other.
            payload = payload[page_offset:]
        if top and isinstance(payload, list):
            # Keep the total. Without it "VM 목록 10개" comes back as ten rows
            # and nothing else, and the model calls those ten "전체" -- the
            # customer hears there are ten VMs in a vCenter that has 127.
            # "10개" is the page size: "나머지 보여줘" after a full ten is the
            # next ten, not nothing -- the person wanted more, not fewer.
            page_size = max(1, int(top))
            if len(payload) > page_size:
                showing = f"{page_size} of {total_rows}"
            payload = payload[:page_size]
        elif limit and isinstance(payload, list) and len(payload) > limit:
            # `limit` 은 도구 설명에 "가져올 최대 행 수" 라고 적어 두고도 검색 후보
            # 개수에만 쓰이고 있었다. 모델은 매번 limit=20 을 보냈고 응답은 그와
            # 무관하게 커졌다. 자르되, 몇 개 중 몇 개인지는 말해 준다.
            showing = f"{limit} of {total_rows}"
            payload = payload[:limit]
        elif page_offset and isinstance(payload, list):
            showing = f"{len(payload)} of {total_rows}"
        if datastore_list:
            # free_pct stays where the person asked for it: a condition on
            # it, the model's select, or "여유 비율" in the sentence.
            keep_free = ("free_pct" in filtered_on or "free" in (select or "").lower()
                         or bool(_ASKS_FREE_RATIO.search(request or "")))
            payload = datastore_used_columns(payload, keep_free_pct=keep_free)
        missing: List[str] = []
        available: List[str] = []
        asked_columns: List[str] = []
        if select:
            # capacityGB -> capacity_GB, hostName -> hostname: the model's
            # spelling, snapped onto the columns that exist.
            snapped = snap_select(payload, select)
            if snapped:
                select = snapped
                asked_columns = [c.strip() for c in select.split(",") if c.strip()]
            missing = unmatched_fields(payload, select)
            if missing:
                # Say what the fields are actually called. Without this the
                # model only learns that its guess produced nothing, and its
                # next move is another round trip it may not be able to afford.
                sample = payload[0] if isinstance(payload, list) and payload \
                    else payload
                if isinstance(sample, dict):
                    available = list(sample)[:12]
            payload = project(payload, select)
        else:
            # 콕 집어 고른 열이 아니라면, 이 환경에서 한 번도 채워지지 않는
            # 열은 빼고 준다.
            payload = drop_empty_columns(payload)
        if self.config.compact_lists:
            payload = compact_rows(payload)

        def assemble(data: Any, was_truncated: bool) -> Dict[str, Any]:
            """Build the tool result around the possibly shrunk data.

            Args:
                data: the payload after truncation.
                was_truncated: whether truncate_json had to cut it.

            Returns:
                The result dict, carrying the row count, the sort and select
                notes, and an error hint for a 4xx/5xx status.
            """
            out: Dict[str, Any] = {
                "status": status,
                "ok": 200 <= status < 300,
                "data": data,
            }
            if not request:
                # query() drops this line; measuring it there cost a row.
                out = {"request": prepared.describe(), **out}
            if showing:
                out["showing"] = showing
            if page_offset and row_count(data):
                # "11-20 of 122": the headline says which rows these are.
                out["page"] = (f"{page_offset + 1}-"
                               f"{page_offset + row_count(data)} of {total_rows}")
            if matched:
                out["matched"] = matched
                out["filter"] = filter_note
            # The paging offer is part of the answer, so it is measured with
            # it -- added afterwards it pushed a fitted answer over the cap.
            # Offer the rest when this page came up short of what was
            # asked ("10개" answered with six), or when there is no N and
            # the collection goes on. A full top-N says nothing here: the
            # headline already carries the total, and asking works anyway.
            wanted = min(total_rows, page_offset + int(top)) if top else total_rows
            if request and wanted and wanted > page_offset + row_count(data):
                out["more"] = (f"{wanted - page_offset - row_count(data)} "
                               "more rows; ask \"나머지 보여줘\" for the next page.")
            if sort_note:
                out["sort_not_applied"] = sort_note
            # 잘린 응답에는 이미 데이터 안에 "몇 개 중 몇 개" 가 붙는다. 거기에
            # 문장을 하나 더 얹으면 정작 실어야 할 행을 밀어낸다.
            if not was_truncated:
                # showing 은 "20 of 127" 모양이다. 총계를 알면 모델에게 그
                # 숫자를 앞 문장에 쓰라고 정확히 말해 줄 수 있다.
                total = 0
                if showing and " of " in showing:
                    tail = showing.rsplit(" of ", 1)[-1].strip()
                    total = int(tail) if tail.isdigit() else 0
                hint = display_hint(row_count(data), total)
                if hint:
                    out["display_hint"] = hint
            if missing:
                # Say it in a way that closes the loop. Reporting the miss as
                # a bare fact ("select_ignored") reads as a failure, and the
                # model spends another turn retrying a call whose data it is
                # already holding.
                out["note"] = (
                    "select matched no fields, so every field is included "
                    "instead -- answer from this data, do not call again. "
                    "Field names are: " + ", ".join(available)
                    if available else
                    "select matched no fields; every field is included instead."
                )
            if was_truncated:
                out["truncated"] = True
            if status >= 400:
                out["hint"] = _error_hint(status)
            return out

        # Rows first: a list question wants the objects, and the column the
        # question is about, before the other columns the API happened to
        # return. The columns the person named survive whole; the rest go
        # least-relevant first; rows go last.
        columns = (payload.get("columns", []) if isinstance(payload, dict)
                   else list(payload[0]) if payload and isinstance(payload[0], dict)
                   else [])
        # `request` marks a query() answer the model will paste; an inner
        # read (name resolution, a profile) has no sentence and keeps its
        # records as records.
        wanted = asked_columns or columns_asked_for(request, columns)
        # 거른 열을 맨 앞에 둔다. 그 열이 빠지면 답이 조건을 지켰는지
        # 보이지 않는다.
        wanted = [c for c in filtered_on if c not in wanted] + list(wanted)
        if datastore_list and "used_pct" in columns and "used_pct" not in wanted:
            # used_pct stands in for free_pct when a 4K table has to shed
            # columns: protected wherever the sentence would have protected
            # free_pct ("여유 공간"), and when it named no figure at all
            # ("데이터스토어 목록"), since the list is ordered by it.
            as_before = columns_asked_for(request, columns + ["free_pct"])
            if "free_pct" in as_before and "free_pct" not in columns:
                at = [c for c in as_before if c in wanted or c == "free_pct"].index("free_pct")
                wanted = list(wanted)[:at] + ["used_pct"] + list(wanted)[at:]
            elif all(c.lower() in ("datastore", "name") for c in wanted):
                wanted = list(wanted) + ["used_pct"]
        result = self._fit(payload, assemble, budget, prefer_rows=True,
                           preferred=wanted, as_table=bool(request))
        self._offer_next(request, result,
                         budget or self.config.max_response_chars)
        # A list that did not fit whole is remembered with the row it
        # stopped at, so the next turn's "나머지 보여줘" continues it instead
        # of searching for an API called "나머지". Only a query() list is
        # paged: a bare invoke_api call is the model's own business.
        if request and total_rows and result.get("ok"):
            delivered = page_offset + row_count(result.get("data"))
            # Remembered whenever the collection has rows beyond what was
            # shown -- a full top-N included, since "나머지" after "10개"
            # means the next ten.
            if total_rows > delivered:
                self.turns.remember_rest_page({
                    "op_id": op_id, "query": query, "select": select,
                    "sort": sort, "top": int(top or 0), "limit": limit,
                    "request": request, "shown": delivered})
            else:
                self.turns.remember_rest_page(None)
        # 잘렸든 아니든, 방금 무엇을 훑었는지는 기억한다. 다음 턴에 주어
        # 없이 조건만 말해도 같은 컬렉션에 다시 물을 수 있어야 한다.
        if request and result.get("ok") and total_rows:
            self.turns.remember_last_list(op_id)
        if datastore_list and result.get("ok") and fullest:
            self._keep_space_subject(fullest, from_list=True)
        return result

    # ------------------------------------------------------------------ 5/5
    async def server_info(self) -> Dict[str, Any]:
        """Report build hash, spec index, limits and policy. Meta tool 5 of 5.

        Returns:
            {"build" (the source hash the deploy is verified by), "spec_index",
            "vsphere_sdk", "limits", "policy", "turn_memory", "vcenter"}. Over
            the cap it sheds the appliance detail and then the per-spec
            breakdown.
        """
        info: Dict[str, Any] = {
            # 서버가 실제로 적재한 소스의 지문. 배포가 됐는지 여기서 확인한다.
            "build": source_hash(),
            "spec_index": self.index.stats(),
            "vsphere_sdk": ("enabled" if self.vim is not None and VIM_AVAILABLE
                            else "enabled but pyVmomi missing"
                            if self.vim is not None else "disabled"),
            "limits": {
                # 게이트에서 응답이 크다고 걸릴 때 제일 먼저 볼 값이다.
                # 플랫폼이 잘라내는 지점은 3KB 부근이므로 2800 이 맞다.
                "max_response_chars": self.config.max_response_chars,
                "compact_lists": self.config.compact_lists,
            },
            "policy": {
                "read_only": self.config.read_only,
                "require_confirm": self.config.require_confirm,
                "allow_paths": self.config.allowed_path_patterns or ["*"],
                "deny_paths": self.config.denied_path_patterns or [],
            },
            "turn_memory": self.turns.status(),
            "knowledge_base": self._kb_status(),
            # So "why is the chart still mermaid" is answered by the server
            # itself (VC_TOPOLOGY_CHART, 2026-10-20).
            "topology_chart": getattr(self.config, "topology_chart", "mermaid"),
        }
        info["vcenter"] = await self.client.health()
        cap = self.config.max_response_chars

        def size(candidate: Dict[str, Any]) -> int:
            """Wire size of the assembled info dict.

            Args:
                candidate: the info dict as it currently stands.

            Returns:
                Its length once serialised the way the platform receives it.
            """
            return wire_len(candidate)

        if size(info) > cap and isinstance(info.get("vcenter"), dict):
            appliance = info["vcenter"].get("appliance")
            if isinstance(appliance, dict):
                info["vcenter"]["appliance"] = {
                    k: appliance[k] for k in ("summary", "version", "build")
                    if k in appliance
                }
        if size(info) > cap:
            info["spec_index"].pop("specs", None)
        return info

    def _reads_storage_policies(self) -> bool:
        """Whether the loaded spec has the storage-policy list (GET /api/vcenter/storage/policies)."""
        return any(o.method.lower() == "get" and o.full_path.rstrip("/").endswith("/storage/policies")
                   for o in self.index.operations.values())

    # ------------------------------------------------- one-round-trip lookup
    def _collection_for_subresource(self, request: str):
        """A collection whose sub-resources the request names.

        "bvx-testvm01의 VMware Tools 상태" carries no word for the collection
        itself, so the plain search picked whatever happened to score on
        "status" -- deployment size, ESX depot contents, local accounts. The
        sub-resource word is the only clue in the sentence, and the spec knows
        which collection it hangs off. Use that instead of guessing.

        Args:
            request: the user's sentence, in Korean or English.

        Returns:
            The collection operation -- a GET with no path parameters -- whose
            sub-resources the sentence names, or None when nothing scores.
        """
        terms = self._search_terms(request)
        if not terms:
            return None

        by_path = {}
        for op in self.index.operations.values():
            if (op.method == "get" and "{" not in op.full_path
                    and not op.path_params()):
                by_path.setdefault(op.full_path, op)

        best_collection, best_op, best_score = None, None, 0
        for op in self.index.operations.values():
            if op.method != "get":
                continue
            m = re.match(r"^(?P<base>.+?)/\{[^}]+\}/(?P<rest>.+)$", op.full_path)
            if not m:
                continue
            tail = [seg for seg in m.group("rest").split("/")
                    if seg and not seg.startswith("{")]
            if not tail:
                continue
            words = [w for seg in tail
                     for w in seg.replace("-", " ").replace("_", " ").split()]
            score = sum(1 for w in words if w.lower() in terms)
            if not score:
                continue
            collection = by_path.get(m.group("base"))
            if collection is None:
                continue

            # 컬렉션 자신의 이름이 문장에 있으면 훨씬 강한 신호다.
            # /storage/policies/{policy}/vm 도 'vm' 으로 1점을 받는다. 그 vm 은
            # "이 정책을 쓰는 VM들" 이라는 뜻이지 우리가 찾는 대상이 아니다.
            # /vcenter/vm 은 이름 자체가 vm 이므로 여기서 갈린다.
            if singular(collection.leaf) in terms or collection.leaf in terms:
                score += 2

            better = (score > best_score
                      or (score == best_score and best_op is not None
                          and len(op.full_path) < len(best_op.full_path)))
            if better:
                best_collection, best_op, best_score = collection, op, score
        return best_collection

    def _detail_operation(self, collection):
        """The '/{id}' sibling of a collection endpoint, if the spec has one.

        Args:
            collection: the collection endpoint to find the sibling of.

        Returns:
            The shortest GET at '<collection>/{id}', or None when the spec
            has no such endpoint.
        """
        prefix = collection.full_path.rstrip("/") + "/{"
        best = None
        for op in self.index.operations.values():
            if op.method != "get" or not op.full_path.startswith(prefix):
                continue
            remainder = op.full_path[len(collection.full_path):]
            # exactly one more segment, and that segment is the identifier
            if remainder.count("/") == 1 and remainder.endswith("}"):
                if best is None or len(op.full_path) < len(best.full_path):
                    best = op
        return best

    # Areas of one object a person asks about. Each entry is the words that
    # name that area; a sentence touching two or more entries is a profile
    # question, whatever else it says.
    _FACETS = (
        ("cpu", "시피유", "프로세서", "vcpu"),
        ("memory", "메모리", "ram"),
        ("disk", "disks", "디스크", "storage", "datastore", "데이터스토어", "용량"),
        ("network", "networks", "네트워크", "nic", "어댑터", "portgroup", "포트그룹"),
        ("tools", "툴즈", "툴"),
        ("power", "전원"),
        ("guest", "게스트", "os", "운영체제", "hostname", "ip"),
        ("boot", "부팅", "부트", "hardware", "하드웨어", "버전"),
    )

    @classmethod
    def _facet_count(cls, request: str) -> int:
        """How many areas of one object a sentence asks about.

        Args:
            request: The user's sentence, in any language.

        Returns:
            The number of distinct _FACETS entries the sentence names.
        """
        lowered = (request or "").lower()
        packed = re.sub(r"[^a-z0-9가-힣]+", "", lowered)
        count = 0
        for words in cls._FACETS:
            if any((w in packed) if not w.isascii() else
                   re.search(r"\b" + re.escape(w) + r"\b", lowered)
                   for w in words):
                count += 1
        return count

    def _subresource_operation(self, collection, request: str):
        """A '/{id}/...' endpoint the request actually asked for.

        "bvx-testvm01의 VMware Tools 상태" resolves the name to an id and then
        wants /vm/{vm}/tools, not /vm/{vm}. _detail_operation only ever returns
        the bare object, so every question about a sub-resource of a named
        object came back as the object summary.

        Asking about several aspects at once is different. "power state,
        memory, CPU count, VMware Tools status" matches four sub-resources;
        answering with any one of them is worse than the object detail, which
        already carries most of what was asked. So: one area, take it. Several,
        fall back to the detail endpoint.

        Args:
            collection: the collection the named object belongs to.
            request: the sentence, read for the sub-resource words.

        Returns:
            The matching '/{id}/...' operation, or None when the sentence
            names no area, or names more than one and the object detail is
            the better answer.
        """
        if not request or collection is None:
            return None
        # Two or more areas named in one sentence is a profile question, and
        # that holds whether or not this spec carries a GET for each area.
        # Judged on the sentence, not on which paths happened to match: a spec
        # without /power let "전원 상태랑 게스트 OS, IP" match /guest/identity
        # alone, and the answer had no power state in it.
        if self._facet_count(request) > 1:
            return None
        terms = self._search_terms(request)
        if not terms:
            return None
        prefix = collection.full_path.rstrip("/") + "/{"
        best, best_score = None, 0
        areas = set()
        # Which of the user's words matched anything. Two different words
        # hitting two different sub-resources is a profile question; one word
        # hitting two paths ("power" in /power and /power/start) is not.
        matched_terms = set()
        exact: List[Any] = []
        for op in self.index.operations.values():
            if op.method != "get" or not op.full_path.startswith(prefix):
                continue
            segments = [s for s in op.full_path[len(collection.full_path):]
                        .strip("/").split("/") if s]
            # the identifier plus at least one more segment, and no second
            # identifier we would have no way to fill in
            if len(segments) < 2 or sum(s.startswith("{") for s in segments) != 1:
                continue
            words = [w for s in segments if not s.startswith("{")
                     for w in s.replace("-", " ").replace("_", " ").split()]
            if not words:
                continue
            score = sum(1 for w in words if w.lower() in terms)
            if not score:
                continue
            areas.add(words[0].lower())
            matched_terms.update(w.lower() for w in words if w.lower() in terms)
            # 꼬리가 한 마디이고 그 한 마디가 문장이 부른 말 그대로인 경우.
            # "전원 상태만 알려줘" 의 /vm/{vm}/power 가 여기 해당한다. 같은
            # 단어가 더 깊은 경로에도 나타나면 영역이 둘로 갈려 상세로 물러나
            # 버리는데, 사용자가 부른 것은 이 한 마디짜리 쪽이다.
            if len(words) == 1 and words[0].lower() in terms:
                exact.append(op)
            if (score > best_score
                    or (score == best_score and best is not None
                        and len(op.full_path) < len(best.full_path))):
                best, best_score = op, score
        # Several distinct words matched several places: "CPU, 메모리, 디스크,
        # Tools 상태를 한 번에" is a profile question, and answering it with
        # /tools alone -- which the exact rule below used to do, because
        # "tools" is a one-word tail -- sent the model back for a second call
        # that the platform then killed.
        if len(matched_terms) > 1 and len(areas) > 1:
            return None
        if len(exact) == 1:
            return exact[0]
        if len(areas) > 1:
            return None
        return best

    # Words a person uses for a sub-resource, and what the path calls it.
    _SUBRESOURCE_TERMS = {
        "툴즈": "tools", "툴": "tools", "vmware tools": "tools",
        "게스트os": "identity", "게스트 os": "identity", "운영체제": "identity",
        "아이피": "identity", "ip주소": "identity", "ip address": "identity",
        "hostname": "identity", "호스트네임": "identity", "호스트명": "identity",
        "네트워킹": "networking",
        "디스크": "disk", "하드디스크": "disk",
        "네트워크어댑터": "ethernet", "랜카드": "ethernet", "nic": "ethernet",
        "어댑터": "ethernet",
        "메모리": "memory", "시피유": "cpu",
        "부팅": "boot", "부트": "boot",
        "전원": "power", "시디롬": "cdrom", "시디": "cdrom",
        "cd": "cdrom", "dvd": "cdrom", "cddvd": "cdrom", "cd/dvd": "cdrom",
        "광학": "cdrom",
        "게스트": "guest", "하드웨어": "hardware",
        "identity": "identity", "신원": "identity",
        # 영어로 물어오는 후속 질문. 경로 단어와 철자가 다른 것만 적는다.
        "adapter": "ethernet", "network adapter": "ethernet",
        "guest os": "identity", "operating system": "identity",
    }

    @classmethod
    def _search_terms(cls, request: str) -> set:
        """Words from the request, plus the path words they stand for.

        Args:
            request: the sentence to read.

        Returns:
            A set of lowercase tokens: the sentence's own words, the path
            words _SUBRESOURCE_TERMS maps them to, and the singular form of
            every ASCII token.
        """
        lowered = request.lower()
        terms = {t for t in re.split(r"[^a-z0-9가-힣]+", lowered) if t}
        glued = re.sub(r"[^a-z0-9가-힣]+", "", lowered)
        for spoken, path_word in cls._SUBRESOURCE_TERMS.items():
            key = re.sub(r"[^a-z0-9가-힣]+", "", spoken)
            if not key:
                continue
            # 짧은 라틴 약어는 통째 단어로만 인정한다. "ip" 를 부분 문자열로
            # 찾으면 equipment, description 같은 데서 걸린다.
            if len(key) <= 3 and key.isascii():
                hit = key in terms
            else:
                hit = key in glued
            if hit:
                terms.add(path_word)
        # "게스트 OS", "IP" 처럼 따로 떨어져 나온 단어도 identity 로 본다.
        if terms & {"os", "ip"} and ("guest" in terms or "게스트" in terms):
            terms.add("identity")
        # 경로는 단수형이고 사람은 복수형으로 말한다. "show the disks" 가
        # /hardware/disk 에 닿으려면 여기서 붙여줘야 한다.
        terms |= {singular(t) for t in list(terms) if t.isascii()}
        return terms

    @staticmethod
    def _identifier_of(record: Dict[str, Any], collection) -> Optional[str]:
        """Pull the managed object id out of one summary record.

        vCenter names that field after the resource: a VM summary carries
        'vm', a host summary 'host'. Falling back to anything that looks like a
        moid keeps this working for the endpoints that break the convention.

        Args:
            record: one summary row from a collection listing.
            collection: the collection it came from; its leaf names the field
                the identifier is usually under.

        Returns:
            The managed object id, or None when no field looks like one.
        """
        leaf = collection.leaf.replace("-", "_")
        for key in (leaf, leaf.rstrip("s"), "id", "value"):
            value = record.get(key)
            if isinstance(value, str) and value:
                return value
        for key, value in record.items():
            if key == "name" or not isinstance(value, str):
                continue
            if re.match(r"^[a-z]+-[0-9a-z]+$", value):
                return value
        return None

    def _log_place_rows(self, sentence: str, name: str = "", query: Any = None) -> Optional[Dict[str, Any]]:
        """kb.log_places for the gateway's marked sentence (LOG_PLACE_MARK): the component answer, or None -- no knowledge
        base, no note loaded, a product named alone, `name` or `query` given (the sentence is then about that object),
        a failure of the lookup itself. Reads only."""
        try:
            kb = self.kb
            if not sentence or name or query or kb is None or not kb.available():
                return None
            return kb.log_places(sentence)
        except Exception:  # noqa: BLE001 - "not a component" keeps Logs' answer, which is what the user had before
            log.exception("log place lookup of %r failed", sentence)
            return None

    def _log_place_answer(self, sentence: str, placed: Dict[str, Any]) -> Dict[str, Any]:
        """The rows of the marked sentence as this turn's answer: what `query` does for the same answer reached through
        the documents path, by the same code (_begin_question, _document_answered, _finish_query), without the rungs
        in front of that path. "나머지 보여줘", "관련 문서 보여줘" and "해결 방법" after it are then what they are after
        the unmarked "hostd 로그 위치" (tests/test_kb_log_places_764.py holds the two side by side)."""
        # What every question that reaches the documents path has left behind by then.
        self._vks_answered = self._vsan_answered = None
        self._begin_question(sentence, "")
        self._vm_missing = ""
        result = self._finish_query(self._document_answered(placed), sentence, followup=False, page_chip=False)
        result["log_component"] = True
        return result

    def _begin_question(self, request: str, name: str) -> None:
        """A question that is not a follow-up starts: what the answer before it drew, opened, named and listed becomes
        "the one before"."""
        self._chart_was_last, self._chart_is_last = self._chart_is_last, False
        self._page_prev, self._page_last = self._page_last, None
        self._named_prev = self._named_last
        named_now = (name if name and not is_pointer(name)
                     else "" if name else name_in_sentence(request or ""))
        if named_now:
            self._named_last = (self.turns.session_key(), named_now)
        self._list_prev, self._list_last = self._list_last, None

    async def query(
        self,
        request: str,
        name: str = "",
        query: Any = None,
        select: str = "",
        limit: int = 20,
        sort: str = "",
        top: int = 0,
    ) -> Dict[str, Any]:
        """The read entry point, with the cross-server hand-off around it.

        "나머지 보여줘" belongs to whichever server answered last. When the
        other server did (MCP_HANDOFF_DIR says so), hand the sentence over
        instead of continuing a stale list of this one; every real answer
        notes itself so the next "나머지" finds its way back.
        """
        # "KB 344682 전문 보여줘" with name="344682": the model lifts the article number into `name`, and
        # the named-object path looked it up as a cluster ("no object named '344682' in /api/vcenter/cluster",
        # 159 10-31 02:08) -- the model then re-asked without the 전문 word and the first page came. A KB
        # number in the sentence is never an object name.
        asked_list = False
        if isinstance(request, str):
            request = fold_blank_runs(request)   # #627: no long blank run reaches the sentence patterns
            if not name and not query:
                asked, request = request, plain_english_list(request)
                asked_list = request != asked
        if name and self.kb is not None and re.sub(r"\D", "", name) \
                and re.sub(r"\D", "", name) == self.kb.article_number_in(request or ""):
            # Only the number itself ("344682", "KB 344682"): "db-01" next to KB 2150152 keeps its name.
            log.info("name %r is the KB number of the sentence; dropped", name)
            name = ""
        if name_is_the_sentence(name, request):
            # The question itself copied into `name` is no name (#632): the sentence decides the route.
            log.info("name %r is the whole sentence; dropped", name)
            name = ""
        if isinstance(request, str) and not name and not query and asks_eos_hosts(request):
            # The table is fitted to the cap less the line's room, and the sweep hands over every host it read (the
            # table keeps a page of them) -- reviews R843-2·3. On a copy of this service: swapping the shared config
            # and back around an await left it lowered when two of these overlapped (review R843r2-1 -- 2800 became
            # 2340, then 1880, for every later answer). What the copy rebinds (turn memory, paging) is carried back.
            import copy as _copy
            import dataclasses as _dc
            whole = int(self.config.max_response_chars)
            sub = _copy.copy(self)
            # A quarter of the cap, at most EOS_LINE_ROOM: the line's longer forms give way in _with_eos_hosts_line.
            sub.config = _dc.replace(self.config, max_response_chars=max(300, whole - max(200, min(EOS_LINE_ROOM, whole // 4))))
            sub._eos_hosts = []
            before = dict(vars(sub))
            try:
                out = await sub.query(request=EOS_HOSTS_TABLE, limit=limit, select=select, sort=sort, top=top)
            finally:
                for key, value in vars(sub).items():
                    if key not in ("config", "_eos_hosts") and before.get(key, _EOS_UNSET) is not value:
                        setattr(self, key, value)
            hosts = sub._eos_hosts
            return self._with_eos_hosts_line(out, hosts)
        if isinstance(request, str) and VKS_PRESENCE_MARK in request:
            # The gateway's "does this vCenter have a Supervisor?" after Operations found no VKS object: the count
            # alone, its failure included, and no turn memory, paging or hand-off note -- the gateway may discard it,
            # and "나머지 보여줘" after it must still continue the list before it (QA of #577, F4).
            return await self.vks_certs.supervisors()
        if isinstance(request, str) and request.startswith(LOG_PLACE_MARK):
            # The gateway's where-is-the-log sentence (LOG_PLACE_MARK says why it is one step): the rows as this turn's
            # answer, or "not a component" with no turn memory, last-article memory, paging or hand-off note.
            sentence = request[len(LOG_PLACE_MARK):].strip()
            placed = self._log_place_rows(sentence, name, query)
            if placed is None:
                # Its own head line: left without one, the lean reply was headed "해당하는 항목이 0개입니다".
                return {"ok": True, "status": 200, "data": [], "log_component": False, "headline": LOG_PLACE_NO,
                        "used": {"source": "knowledge-base"}}
            return self._log_place_answer(sentence, placed)
        if isinstance(request, str) and (vmtopology.PROBE_MARK in request or vmtopology.DRAW_MARK in request):
            # The gateway's "is this a VM?" (PROBE_MARK: names only, inside its
            # short time limit) and then "draw it" (DRAW_MARK) before it moves a
            # relationship question elsewhere. Answered only with that or
            # "not_a_vm", never by another route, and without touching the
            # chart numbers or turn memory -- a discarded answer that drew the
            # vSphere chart made "3번 구성도" point at another host (QA on #43).
            # vCenter's own exclusions hold here too: "sc-fill01 GPU 관계",
            # "ks-translate 의 T1 NAT 규칙" are not the picture (A's review #3).
            clean = request.replace(vmtopology.PROBE_MARK, " ").replace(vmtopology.DRAW_MARK, " ").strip()
            not_a_vm = {"ok": True, "status": 200, "data": [], "error": "not_a_vm",
                        "used": {"source": "vsphere-sdk"},
                        "note": "Not one VM by this name; the gateway continues with the question's own route."}
            if not asks_vm_topology(clean):
                return not_a_vm
            if vmtopology.PROBE_MARK in request:
                count = await self._vm_name_count(clean, name)
                if count is None:
                    # Not "not_a_vm": that says the name is no VM's, and this vCenter could not be asked. The gateway
                    # counts any other answer as "not confirmed" (#790 / R791-1: a one-letter-off infrastructure name
                    # is read as the infrastructure only when every form of it is known to be no VM's).
                    return {"ok": False, "status": 200, "data": [], "error": "vm_check_failed",
                            "used": {"source": "vsphere-sdk"},
                            "note": "This vCenter's VM names could not be read; whether the name is a VM is not known."}
                return {"ok": True, "status": 200, "data": [], "vm_check": "vm", "used": {"source": "vsphere-sdk"}} \
                    if count == 1 else not_a_vm
            drawn = await self._vm_topology(clean, name, probe=True)
            if drawn is None or not drawn.get("vm_topology"):
                return not_a_vm
            self.handoff.note_answer()
            return self._account(drawn)
        # "sc-nfs01-ds 에 있는 VM 목록" with name=sc-nfs01-ds (the model fills
        # the name in): the datastore name sent the sentence to the datastore
        # list -- a table that is not the answer (159, 2026-10-26). A VM list
        # asked of a name that is exactly a datastore is that datastore's
        # VMs; any other name goes on as before.
        if (name and not query and _VM_WORD.search(request or "")
                and _VM_LIST_WORD.search(request or "")
                and not asks_datastore_space_users(request or "")):
            via = await self._datastore_vms_answer(name, request or "", select, sort, top, limit,
                                                   "named datastore %r with a VM-list sentence")
            if via is not None:
                self.handoff.note_answer()
                return via
        # A manual page called by its number is that page (see _open_page_chip). Decided here, opened at the front of
        # _query_body: returned from here, the answer skipped the tail below (#482 sixth admin QA, F-1) -- the handoff
        # note (so "나머지 보여줘" went to the server that answered before), the last question, the "Document
        # continues" note and the end of a vSAN pre-check.
        page_chip = self._names_a_page_chip(request or "", name, query)
        # The datastore the previous answer was about, for a nameless "왜
        # 공간이 부족해?" -- valid for this one question only.
        space_subject = self._take_space_subject()
        if not query and not page_chip and asks_datastore_space_users(request or ""):
            users = await self._datastore_space_users(request or "", name, space_subject, top)
            if users is not None:
                # A "나머지 보여줘" after this (or after a document asked next)
                # must not continue the list from before it: the 19-datastore
                # list came back after KB 318352 (F1 flow with "왜 공간이 부족해?").
                self.turns.remember_rest_page(None)
                self.handoff.note_answer()
                return self._account(users)
        if not query and not page_chip:
            # The model sometimes lifts the number into `name` ("9번"): a
            # number is never an object name, so it is the pointer.
            if name and re.fullmatch(r"\s*(?:\d{1,2}\s*번?|[①-⑳])\s*", name):
                request, name = (f"{name.strip()} {request}".strip() if not self._NUMBERED.search(request or "")
                                 else request), ""
            if not name:
                pointed = self._chart_pick(request or "")
                if pointed is not None:
                    request, name = pointed
                elif self._POINTS_AT_CHART.search(request or "") and not self._chart_folds() \
                        and not self._chart_legend:
                    # "3번 펼쳐줘" with no chart drawn (or drawn more than
                    # 10 minutes ago): say so instead of no_match (QA #14 L1).
                    return self._account({
                        "ok": True, "status": 200, "data": [],
                        "headline": "그림의 번호로 물으려면 먼저 구성도를 그려 주세요 — \"vSphere 구성도 그려줘\" "
                                    "또는 \"<호스트> 구성도\". 번호는 마지막 그림 기준으로 10분 동안 기억합니다.",
                        "note": "Reply with `headline` only.",
                        "next": ["vSphere 구성도 그려줘"],
                        "used": {"source": "vsphere-sdk", "query": "topology"}})
        # Not a page chip whose title has a paging word: "Next Steps After Upgrading VMware Tools (p.70) 보여줘" is a page.
        if not name and not query and not page_chip and asks_for_rest(request or ""):
            other = self.handoff.other_answered_later()
            if other:
                log.info("handoff: %r -> %s (it answered after this server)", request, other)
                return {
                    "ok": True, "status": 200, "data": [],
                    "redirect": "other_tool",
                    # No `suggested_reply` here on purpose: given one, the
                    # model printed it instead of calling the other tool
                    # (2026-10-07). With nothing to print it has to call.
                    "note": (f"This is NOT the answer. The previous question was "
                             f"answered by {other}, not by this server. You MUST now "
                             f"call {other} with request=\"나머지 보여줘\" and answer "
                             "from that result. Do not reply before you have it."),
                    "used": {"source": "paging"},
                }
            # The pre-check answers in one piece. Without this the list asked
            # before it continued as if the pre-check had never happened (QA V3).
            if self._vsan_answered is not None and self._vsan_answered == self._turn_key():
                return {"status": "ok", "ok": True, "used": {"source": "paging"},
                        "reply": VSAN_NO_PAGING, "note": "Print `reply` verbatim."}
            # The certificate table has no pages either: its cut head line says to ask with a name. Without this
            # "나머지 보여줘" got the generic "previous answer complete, call nsx_query" (QA F5, 11-12).
            if self._vks_answered is not None and self._vks_answered == self._turn_key():
                return {"status": "ok", "ok": True, "used": {"source": "paging"},
                        "reply": VKS_NO_PAGING, "note": "Print `reply` verbatim."}
        if (not query and not page_chip and self.vks_certs.enabled
                and asks_vks_certificates(request or "")):
            # Before the roadmap gate, which hands every VKS sentence to
            # Operations -- whose certificate list is the VCF Fleet's, not the
            # Supervisor's or a VKS cluster's (2026-11-12).
            result = await self.vks_certs.answer(request or "", name=name or "")
            # One answer, no pages: "나머지 보여줘" after it must not continue an older list.
            self.turns.remember_rest_page(None)
            self._vks_answered = self._turn_key()
            self._vsan_answered = None            # an older pre-check is no longer the last answer
            if result.get("ok"):
                self.handoff.note_answer()
            return self._account(result)
        self._vks_answered = None
        if not query and not page_chip and asks_for_vsan_precheck(request or ""):
            # Answered here and only here: the REST path has no pre-check, and a
            # host table in its place would read as an answer it is not. A
            # failed check comes back as the failure, never as "0 GB".
            result = await self.vsan.precheck(request or "", name=name)
            if result.get("ok"):
                self.handoff.note_answer()
            self._vsan_answered = self._turn_key()
            return result
        self._vsan_answered = None
        # "KB 문서 몇 개야?" is about the documents, not the previous answer's
        # remedy (it fell into no_previous_question, QA #14 M3).
        followup = bool(not name and not query and not page_chip and asks_for_solution(request or "")
                        and not asks_document_inventory(request or ""))
        # "왜 실패했어?" right after the failed-task table: the cause as the record has it (Q777r4-2).
        why, noted = getattr(self, "_why_reply", ("", 0.0))
        if (not followup and why and not name and not query and not page_chip and vmotion_tasks.asks_why(request or "")
                and noted == self._last_question[1] and time.time() - noted <= LAST_QUESTION_TTL):
            followup = True
        if followup:
            other = self.handoff.other_answered_later()
            if other:
                log.info("handoff: %r -> %s (it answered the question this refers to)", request, other)
                return {
                    "ok": True, "status": 200, "data": [],
                    "redirect": "other_tool",
                    "note": (f"This is NOT the answer. The question this sentence refers "
                             f"to was answered by {other}, not by this server. You MUST "
                             f"now call {other} with request=\"{request}\" unchanged and "
                             "answer from that result. Do not reply before you have it."),
                    "used": {"source": "follow-up"},
                }
            result = self._solution_for_last(request or "")
        else:
            self._begin_question(request, name)
            result = await self._query_body(request, name=name, query=query, select=select,
                                            limit=limit, sort=sort, top=top, page_chip=page_chip,
                                            asked_list=asked_list)
            # A list answer ("VM 목록"): the next nameless "디스크 type" is about
            # the listed VMs, not the VM remembered from before it (QA3).
            if isinstance(result, dict) and (result.get("showing") or result.get("matched") or (
                    isinstance(result.get("data"), list) and len(result["data"]) > 1)):
                self._list_last = (self.turns.session_key(), True)
        return self._finish_query(result, request, followup, page_chip)

    def _finish_query(self, result: Any, request: str, followup: bool, page_chip: bool) -> Any:
        """The end of every `query` answer: the hand-off note, the last question a remedy follows up, the head line and
        the layout passes. One place, so an answer that does not come through `_query_body` (_log_place_answer) is
        finished as the others are."""
        result = self._kb_miss_handoff(result, request or "")
        # An answer may name what its remedy is about (the failed-task table: the error it shows); this call's only.
        about, self._solution_about = getattr(self, "_solution_about", ""), ""
        fixed, self._solution_fixed = getattr(self, "_solution_fixed", ""), ""
        why_now, self._solution_why = getattr(self, "_solution_why", ""), ""
        if isinstance(result, dict) and result.get("ok") and not result.get("redirect") \
                and not result.get("error"):
            self.handoff.note_answer()
            # "KB 문서 몇 개야?" is about the documents, not a question a
            # later "해결 방법 알려줘" can continue from (QA 2 on #14).
            if not followup and (page_chip or not asks_for_rest(request or "")) \
                    and not asks_document_inventory(request or ""):
                self._last_question = (about or request or "", time.time())
                # What "해결 방법 알려줘" answers after this, when the answer said no document is to be searched.
                self._solution_reply = (fixed, self._last_question[1]) if fixed else ("", 0.0)
                self._why_reply = (why_now, self._last_question[1]) if why_now else ("", 0.0)
        elif isinstance(result, dict) and result.get("error") and not followup:
            # A failed answer is the last one: "해결 방법" after "esx99 상태
            # 보여줘" (not_found) opened the remedy of the question before it
            # (QA on #72, N3).
            self._last_question = ("", 0.0)
        gap, self._host_info_gap = getattr(self, "_host_info_gap", ""), ""
        if isinstance(result, dict):
            if not result.get("headline"):
                line = korean_headline(result)
                if line:
                    result["headline"] = line
            # Only on the REST host list: "esx08 사양" answered by the hardware
            # sweep has model and cores, and the line would be false (QA M4).
            if gap and result.get("ok") and (result.get("used") or {}).get("path") == "/api/vcenter/host":
                # The REST host list answered a host-info question: say which
                # columns are missing, or blanks read as zeros.
                result["headline"] = f"{result.get('headline') or ''} {gap}".strip()
            self._say_support_end_unfiltered(result, request or "")
            note_short_top(result, request or "", row_count(result.get("data")))
            self._at_least_two(result, request or "")
            # After the suggestions: placed before, its sentence left no
            # room and the suggestion pass dropped `next` -- the offer the
            # sentence names (QA on #19).
            note_doc_continues(result, int(getattr(self.config, "max_response_chars", 0) or 0))
            fold_related(result, request or "", int(getattr(self.config, "max_response_chars", 0) or 0))
            fold_source_url(result)
            # Last, on the finished table: labels with units, units in cells,
            # usage marks (admin, 10-26). Off by default; see tabledeco.py.
            self._decorate_tables(result)
            # Last of all, and only where it costs nothing (#823 QA F1): placed before the suggestion passes, the
            # line pushed the answer over the cap at 600/800 and took '나머지 보여줘' and other chips at 800-1500 --
            # the same kind as #816 Q816b-1·2. The table and its chips are settled first; the line goes on only if
            # the finished answer still fits.
            # #826 review R826-1: the lean server finishes the answer once more (starter chips, then the finished
            # "이어서 물어볼 만한 것:" lines in `note`, each only if it fits), and the line took that room at 800-2000 -- the
            # chips the model copies were gone though `next` was kept. So both answers are finished the lean way and
            # the line stays only when that finish is the same apart from the line.
            cap = int(getattr(self.config, "max_response_chars", 0) or 0)
            noted = copy.deepcopy(result)
            note_coming_date(noted, request or "")
            if noted != result and self._line_is_free(result, noted, request or "", cap):
                result.clear()
                result.update(noted)
        return result

    def _line_is_free(self, plain: Dict[str, Any], noted: Dict[str, Any], request: str, cap: int) -> bool:
        """Whether the "미래 시점은 읽지 못함" line costs the answer nothing once it is finished as the lean server does
        (server.py: slim_result, suggest.starter, next_into_note): it fits, and the chips and the finished chip lines
        are those of the same answer without the line."""
        if not cap:
            return True
        if not getattr(self.config, "lean_tools", False):
            # The full server returns the answer unslimmed (server.py): measured slimmed, the line pushed 61 answers
            # over the cap that fit without it (#826 review round 2, P3-2). There, the unslimmed answer must fit.
            return wire_len({k: v for k, v in noted.items() if not str(k).startswith("_")}) <= cap

        def finished(answer):
            out = slim_result(copy.deepcopy(answer))
            if isinstance(out, dict):
                suggest.starter(out, request, cap, wire_len, getattr(self.config, "starter_chips", True))
                next_into_note(out, cap, getattr(self.config, "next_in_note", True))
            return out

        a, b = finished(plain), finished(noted)
        if not isinstance(b, dict) or wire_len({k: v for k, v in b.items() if not str(k).startswith("_")}) > cap:
            return False
        if not isinstance(a, dict):
            return True
        heads = (NEXT_HEAD in str(a.get("note") or ""), NEXT_HEAD in str(b.get("note") or ""))
        return a.get("next") == b.get("next") and heads[0] == heads[1]

    def _document_answered(self, answered: Dict[str, Any]) -> Dict[str, Any]:
        """A document answer (kb.answer's, or kb.log_places' for the gateway's marked sentence) as this turn's: what
        "나머지" and "더 자세히" read on from, and the accounted reply."""
        # A follow-up asking for more detail reads on from here.
        # (lean rows carry no kb_id; the answer names the article)
        rows = answered.get("data") or []
        page = answered.pop("_continue", None)
        article = answered.pop("_article", "") or (
            rows[0].get("kb_id", "") if isinstance(rows, list) and rows else "")
        matched = (answered.get("used") or {}).get("matched_by")
        if matched == "vsphere-eos":
            self.turns.remember_unpaged(eos_no_more(answered))
            self.turns.forget_kb()
        elif matched in ("eos-which-product", "eos-other-product"):
            # No document opened (#764 K-36·K-37): "더 자세히" after it read on from the article before it, as the
            # table's did (R679-6).
            self.turns.forget_kb()
        elif matched == "no-subject":
            # #830 K-42: "재배포 방법" with no object is answered with a question, not a page; "나머지 보여줘" after it read on
            # from the document before it (an Edge redeploy page, p.3859) as if the question had opened it.
            self.turns.forget_kb_page(REDEPLOY_ASK_NO_MORE)
        elif matched == "best-practice-list":
            # The list of best-practices pages opens no document: "나머지 보여줘" after it read on from the
            # document before it, or from a VM list (#614 QA 614-5). It ends the page like a miss does.
            self.turns.remember_unpaged(BP_LIST_NO_MORE)
            self.turns.forget_kb()
        else:
            self.turns.remember_kb(article, page)
        return self._account(_one_tail(answered))

    def _with_eos_hosts_line(self, out: Dict[str, Any], hosts: Optional[List[Any]] = None) -> Dict[str, Any]:
        """The host build table under "지원 종료된 ESXi 호스트 있어?" with its end-of-support line first (#830 K-13); any
        other answer (an error, no table, no version column) as it came. `hosts` are every host the sweep read; without
        them (another path answered) the table's own rows, and a cut table's other hosts are said as not read."""
        data = out.get("data") if isinstance(out, dict) else None
        table = data.get("table") if isinstance(data, dict) else ""
        if not (isinstance(out, dict) and out.get("ok") and isinstance(table, str) and table):
            return out
        lines = [ln for ln in table.split("\n") if ln.startswith("|")]
        head = [c.strip().lower() for c in lines[0].strip("|").split("|")] if lines else []
        at = next((i for i, c in enumerate(head) if c in ("version", "버전")), None)
        if at is None:
            return out
        unseen = 0
        if not hosts:
            cells = [r.strip("|").split("|") for r in lines[2:]]
            named = next((i for i, c in enumerate(head) if c in ("name", "이름")), None)
            hosts = [((c[named].strip() if named is not None and named < len(c) else ""),
                      (c[at].strip() if at < len(c) else "")) for c in cells]
            shown = re.match(r"\s*(\d+)\s+of\s+(\d+)", str(data.get("_note") or ""))
            if shown:
                unseen = max(0, int(shown.group(2)) - int(shown.group(1)))
        if not hosts:
            return out
        try:
            pointer = bool(self.kb.available() and self.kb.vsphere_eos_catalog(SUPPORT_END_ASK) is not None)
        except Exception:                       # noqa: BLE001 - the pointer is a courtesy (review R843-7)
            pointer = False
        cap = int(self.config.max_response_chars)
        own = str(out.get("headline") or "")
        out = dict(out)
        # The line stays whole as long as it can; the build table's own first line goes first, then the pointer, then
        # the host names (the counts stay).
        for line, keep in ((eos_hosts_line(hosts, unseen, pointer=pointer), True),
                           (eos_hosts_line(hosts, unseen, pointer=pointer), False),
                           (eos_hosts_line(hosts, unseen, pointer=False), False),
                           (eos_hosts_line(hosts, unseen, pointer=False, names=False), False)):
            out["headline"] = (line + " " + own).strip() if keep else line
            if wire_len(out) <= cap:
                return out
        # A cap too small for the line beside any table (600, 800): the line counts every host, so the table goes and its
        # question becomes the first chip (review R843-3 -- 920 of 800 with the table cut to one row).
        out["data"] = []
        for key in ("more", "showing", "truncated"):     # no table, so no "1 of 40" either (review R843r2-2)
            out.pop(key, None)
        out["note"] = "Every host is counted in `headline`; there is no table. Reply with `headline` only."
        out["next"] = [EOS_HOSTS_TABLE] + [c for c in (out.get("next") or []) if c != EOS_HOSTS_TABLE][:2]
        for line in (eos_hosts_line(hosts, unseen, pointer=pointer), eos_hosts_line(hosts, unseen, pointer=False),
                     eos_hosts_line(hosts, unseen, pointer=False, names=False),
                     eos_hosts_line(hosts, unseen, pointer=False, names=False, terse=True)):
            out["headline"] = line
            if wire_len(out) <= cap:
                break
        return out

    def _say_support_end_unfiltered(self, result: Dict[str, Any], request: str) -> None:
        """Under a sentence about the end of support, an inventory table says it is not filtered by it (review R805-1).

        Only on a table of this environment's rows that answered (REST list or SDK sweep): a document answer, the
        end-of-support schedule, an error and a redirect say what they are themselves. Appended to the headline, the
        line the lean reply carries."""
        if not asks_support_end(request) or not result.get("ok") or result.get("error") or result.get("redirect"):
            return
        used = result.get("used") or {}
        if result.get("source") == "kb" or used.get("source") not in (None, "vsphere-sdk"):
            return
        if not (used.get("op_id") or used.get("source") == "vsphere-sdk"):
            return
        data = result.get("data")
        if not (_is_list_payload(data) or (isinstance(data, dict) and data.get("table"))):
            return
        head = str(result.get("headline") or "").strip()
        if SUPPORT_END_UNFILTERED in head or CONDITION_UNFILTERED in head:
            return
        if not asks_product_support_end(request):
            # Not a release's support (K-63): the line stays -- the rows are not the ones that condition picks (review
            # R810-3) -- in the sentence's own words, and without the pointer to the vSphere schedule.
            said = support_end_condition(request)
            quoted = f"'{said}'" if said else "문장의"            # nothing to quote whole: said without the quote
            result["headline"] = (f"{head} {quoted} {CONDITION_UNFILTERED} — 어느 행이 그 조건에 "
                                  "해당하는지는 이 표로 알 수 없습니다.").strip()
            return
        line = SUPPORT_END_UNFILTERED
        try:
            listed = self.kb.available() and self.kb.vsphere_eos_catalog(SUPPORT_END_ASK) is not None
        except Exception:                       # noqa: BLE001 - the pointer is a courtesy; the line stands without it
            listed = False
        line += (f" — 버전별 지원 종료일은 '{SUPPORT_END_ASK}' 로 물어보세요." if listed
                 else " — 어느 행이 지원 종료 버전인지는 이 표로 알 수 없습니다.")
        result["headline"] = f"{head} {line}".strip()

    def _decorate_tables(self, result: Dict[str, Any]) -> None:
        """tabledeco on the finished answer, backing off (cell units, then labels) when the
        decorated table would push a fitted answer over the cap: the cap was checked before
        this ran, and "3426 GB" is three characters more per cell than "3426"."""
        labels = bool(getattr(self.config, "table_labels", False))
        units = bool(getattr(self.config, "table_units", False))
        marks = bool(getattr(self.config, "table_marks", False))
        if not (labels or units or marks):
            return
        if result is self._decorated_full:
            # Second pass on a table already decorated at the first level: the
            # first trial would be an identical copy (decoration is idempotent
            # and the passes only touch headline/note/next in between), and an
            # identical copy always passes the size test. Same answer, no
            # deepcopies. A backed-off table (labels only, or none) is not
            # remembered: its first trial differs from the result, so it goes
            # through the size test again as before.
            return
        cap = int(getattr(self.config, "max_response_chars", 0) or 0)
        self._decorated_full = None
        for try_units, try_labels in ((units, labels), (False, labels), (False, False)):
            trial = copy.deepcopy(result)
            tabledeco.decorate_result(trial, labels=try_labels, units=try_units, marks=marks)
            # Measured on copies: slim_result trims in place, and a trial that became the result had lost
            # `used.path`, so the REST host list's "읽지 못함" line never followed (issue #97).
            if (not cap or wire_len(slim_result(copy.deepcopy(trial))) <= cap
                    or wire_len(slim_result(copy.deepcopy(result))) > cap):
                result.clear()
                result.update(trial)
                if (try_units, try_labels) == (units, labels):
                    self._decorated_full = result
                return

    def _turn_key(self) -> Optional[str]:
        # None without a per-conversation key: then nothing is kept (rule 6,
        # a shared slot would end another user's paging).
        try:
            return self.turns.session_key()
        except Exception:                   # noqa: BLE001 - no request context (tests, probes)
            return None

    def _solution_for_last(self, request: str) -> Dict[str, Any]:
        """"구체적인 해결 방법 KB 문서를 확인" -- the remedy for the question
        answered last.

        The model sees that sentence in a fresh session and, with no subject
        to call a tool about, asked the user what they meant (2026-10-16).
        This server remembers its last question, so the sentence becomes a
        document search for that question's remedy. Nothing to refer to ->
        a Korean sentence asking for the problem, not a guess.
        """
        last, at = self._last_question
        why, why_at = getattr(self, "_why_reply", ("", 0.0))
        if why and last and why_at == at and time.time() - at <= LAST_QUESTION_TTL and vmotion_tasks.asks_why(request):
            return {"ok": True, "status": 200, "data": [], "headline": why,
                    # The remedy, then that VM's log lines -- not the generic "VM 목록 보여줘" (QA round 6).
                    "note": "Reply with `headline` only.", "next": ["해결 방법 알려줘"] + list(getattr(self, "_why_next", [])),
                    "used": {"source": "follow-up", "follow_up_of": last}}
        fixed, noted = getattr(self, "_solution_reply", ("", 0.0))
        if fixed and last and noted == at and time.time() - at <= LAST_QUESTION_TTL:
            # The answer before this one said what its remedy is, or that there is none to look up: a search by its
            # words would open an article that only looks like the remedy.
            return {"ok": True, "status": 200, "data": [], "headline": fixed,
                    "note": "Reply with `headline` only.",
                    "used": {"source": "follow-up", "follow_up_of": last}}
        if not last or time.time() - at > LAST_QUESTION_TTL or not self.kb.available():
            return {
                "ok": True, "status": 200, "data": [],
                "error": "no_previous_question",
                "suggested_reply": ("어떤 문제의 해결 방법인지 한 문장으로 알려 주세요. 예: "
                                    "\"VMware Tools 가 실행되지 않는 VM 해결 방법 KB 문서 확인\""),
                "note": "Reply with `suggested_reply` only.",
                "used": {"source": "follow-up"},
            }
        if asks_vsphere_eos(last):
            # "해결 방법은?" after the notices list searched "<that sentence> 해결 방법" and opened KB 377738 (Mass ESXi
            # Host "Not Responding") with a "KB 88698 요약해줘" chip -- the article K-06 removed (#679 R679r2-5). The
            # list is no problem with a remedy: said, and the list again.
            listed = self.kb.vsphere_eos_catalog(last)
            if listed is not None:
                short = last if len(last) <= 40 else last[:38] + "…"
                said = f"직전 답('{short}')은 vSphere 지원 종료 일정 표였습니다 -- 해결 절차가 있는 문서가 아닙니다. "
                listed["headline"] = said + str(listed.get("headline") or "")
                # The reply is what is printed; the headline alone would leave the "no remedy" sentence unsaid.
                if listed.get("reply"):
                    listed["reply"] = said + str(listed["reply"])
                listed.setdefault("used", {})["follow_up_of"] = last
                return self._eos_list(listed)
        wanted = solution_query(last)
        log.info("follow-up: %r -> documents for %r", request, wanted)
        answered = self.kb.answer(wanted, limit=max(1, self.config.kb_passages),
                                  max_chars=self._kb_budget(),
                                  lean=bool(getattr(self.config, "lean_tools", False)))
        short = last if len(last) <= 40 else last[:38] + "…"
        if answered is None:
            # A miss ends the page before it (QA #66 E5a) and is this server's own last
            # answer: "나머지 보여줘" says so rather than the other-tool hand-over (QA on #72, N5).
            self.turns.remember_unpaged(KB_MISS_NO_MORE)
            missed = fresh(NOT_FOUND)
            missed["headline"] = f"'{short}' 의 해결 방법을 다룬 문서를 찾지 못했습니다."
            near = self.kb.nearest(wanted)
            if near:
                missed["next"] = near
                missed["note"] = NOTE_NEAR
            missed["used"] = {"source": "follow-up"}
            return missed
        rows = answered.get("data") or []
        page = answered.pop("_continue", None)
        article = answered.pop("_article", "") or (rows[0].get("kb_id", "") if isinstance(rows, list) and rows else "")
        # The article just shown is not "more": "관련 kb 찾아줘" after a KB answer would open it again (#434).
        shown = self.turns.recall_kb()
        again = ""
        if article and shown and article == shown:
            ref = self.kb.another_ref(wanted, shown, last)
            other = self.kb.answer(ref, limit=max(1, self.config.kb_passages), max_chars=self._kb_budget(),
                                   lean=bool(getattr(self.config, "lean_tools", False))) if ref else None
            if other is None:
                # Nothing related enough to open: say so (admin QA of #437), and offer the nearest ones to ask for.
                short_shown = self.kb._ref(shown, "")[0]
                missed = fresh(NOT_FOUND)
                missed["headline"] = f"'{short}' 관련 문서를 더 찾지 못했습니다 (앞서 본 {short_shown} 외)."
                near = self.kb.related_lines(shown)
                if near:
                    missed["next"] = near
                    missed["note"] = NOTE_NEAR
                missed["used"] = {"source": "follow-up", "follow_up_of": last}
                return self._account(missed)
            if other is not None:
                again = self.kb._ref(shown, "")[0]
                answered = other
                rows = answered.get("data") or []
                page = answered.pop("_continue", None)
                article = answered.pop("_article", "") or (rows[0].get("kb_id", "") if isinstance(rows, list) and rows else "")
        self.turns.remember_kb(article, page)
        answered["headline"] = f"'{short}' 관련 문서 — {answered.get('headline', '')}".rstrip(" —")
        if again:
            answered["headline"] += f" (앞서 본 {again} 외)"
        answered.setdefault("used", {})["follow_up_of"] = last
        return self._account(_one_tail(answered))

    def _eos_list(self, listed: Dict[str, Any]) -> Dict[str, Any]:
        """The end-of-support notices list as this turn's answer: it opens no document, so neither "나머지" nor "더
        자세히" after it reads on from the article before it (R679-6)."""
        listed.pop("_article", None)
        listed.pop("_continue", None)
        self.turns.remember_unpaged(eos_no_more(listed))
        self.turns.forget_kb()
        return self._account(_one_tail(listed))

    def _kb_miss_handoff(self, result: Dict[str, Any], request: str) -> Dict[str, Any]:
        """A KB asked for by number that this server does not hold goes to
        the other server once.

        "KB 456648" (an NSX article) went to vcenter_query -- WHICH TOOL sends
        KB numbers here -- and the user saw "문서에서 해당 내용을 찾지
        못했습니다" although nsx_query holds it (2026-10-12). The hand-off
        directory keeps a note of the miss so the other server, when it
        lacks the article too, answers "not found" instead of bouncing it
        back. Single-server setups (no hand-off directory) are unchanged.
        """
        if not isinstance(result, dict) or not self.handoff.enabled:
            return result
        used = result.get("used") or {}
        if not (result.get("source") == "kb" and not result.get("data")
                and used.get("matched_by") == "nothing"):
            return result
        number = self.kb.article_number_in(request) if self.kb is not None else ""
        if not number or self.kb.article_id_in(request):
            return result
        if self.handoff.other_missed(number):
            log.info("handoff: KB %s missing on both servers; answering not found", number)
            return result
        self.handoff.note_kb_miss(number)
        other = "nsx_query"
        log.info("handoff: KB %s not held here -> %s", number, other)
        return {
            "ok": True, "status": 200, "data": [],
            "redirect": "other_tool",
            # No `suggested_reply`: the model must call the other tool, and
            # that tool's own "not found" is the fallback reply.
            "note": (f"This is NOT the answer. This server does not hold KB {number}. "
                     f"You MUST now call {other} with the same sentence and answer "
                     "from that result. Do not reply before you have it."),
            "used": {"source": "knowledge-base", "matched_by": "nothing"},
        }

    def _at_least_two(self, result: Dict[str, Any], request: str) -> None:
        """Two things to ask next under every answer, never the one just
        asked. Profile answers and by-number document opens built no
        list at all, and a document's outline offered itself (2026-10-07).
        Only questions that answer: the subject's stock list for live
        answers, the summary of this page and of a related page for
        documents. Dropped again when the answer has no room left."""
        if not result.get("ok") or result.get("error") or result.get("redirect"):
            return
        offered = result.get("next") or []
        picked = suggest.drop_asked(offered, request)
        # "나머지 보여줘" asked again is still the way on while the document
        # goes on: page 2 of KB 326186 said more=yes and offered no way to
        # page 3 (157, 2026-10-22).
        if result.get("more") == "yes":
            for item in offered:
                if item in _CONTINUE_ASKS and item not in picked:
                    picked.insert(0, item)
        if len(picked) < 2:
            korean = suggest.wants_korean(request)
            if result.get("source") == "kb" and self.kb.available():
                headline = str(result.get("headline") or "")
                ref = headline.split(" · ", 1)[0] if " · " in headline else ""
                title = headline.split(" · ", 1)[1].split(" · ")[0] if " · " in headline else ""
                lines = []
                # The rest of a cut page comes first, as the document
                # builder orders it; a page summary of something already
                # under "관련:" is no new offer (the two lists came out
                # identical, 2026-10-07).
                if result.get("more") == "yes":
                    lines.append("나머지 보여줘" if korean else "show the rest")
                if ref and " · 개요 · " not in headline:
                    # The citation that finds the page: a manual without page numbers cites only "vSphere 9.0 문서", and
                    # "vSphere 9.0 문서 요약해줘" opened KB 401497's outline (#482 admin QA) -- as the title-carrying target
                    # `_summary_target` makes, the way the sibling offers already do.
                    target = _summary_target(_OUR_LABEL.sub("", headline)) or ref
                    lines.append(f"{target} 요약해줘" if korean else f"summarize {target}")
                # A page is told apart by its citation when the manual numbers its pages, by the citation and the title when it
                # does not ("vSphere 9.0 문서" is the same for every page of that manual: "MTU 변경 방법" dropped every neighbour
                # and its answer had no chips, #482 admin QA, F5).
                def page_key(line, here_title=""):
                    head, _, rest = str(line).partition(" · ")
                    return head if re.search(r" p\.\d+$", head) or not (rest or here_title) \
                        else f"{head} · {(rest or here_title).split(' · ')[0].rstrip('…').strip()[:30].lower()}"
                here_key = page_key(ref, title)
                listed = {page_key(r) for r in (result.get("related") or [])}
                for section, _score in (self.kb.search(title, limit=8) if title else []):
                    other = self.kb.neighbour(ref, section)
                    if other and page_key(other) != here_key and page_key(other) not in listed:
                        line = self.kb.neighbour_offer(other, section, korean)
                        if line not in lines:
                            lines.append(line)
                    if len(lines) >= 3:
                        break
                for line in lines:
                    if len(picked) >= 2:
                        break
                    if line not in picked and (line in _CONTINUE_ASKS
                                                or not suggest._same_question(line, request)):
                        picked.append(line)
            else:
                data = result.get("data")
                columns = suggest.columns_of(data)
                subject = suggest.subject_of(used=result.get("used"), columns=columns,
                                             request=request)
                picked = suggest.fill_to_two(picked, subject=subject, korean=korean,
                                             request=request, skip=_redraws(result))
        cap = int(getattr(self.config, "max_response_chars", 0) or 0)
        if result.pop("_whole", False):
            # A whole article (VC_KB_FULL_CHARS) is larger than the cap on purpose; measured against the
            # cap every offer went, "나머지 보여줘" first (QA F2 on #157) -- measure against its own size.
            cap = max(cap, int(getattr(self.kb, "full_chars", 0) or 0))
        # Measure what goes out: the private keys are stripped before the
        # answer ships (a table carried 1,200 characters of them).
        without = slim_result(copy.deepcopy({k: v for k, v in result.items() if k != "next"}))
        while picked and cap and wire_len(without) + wire_len({"next": picked}) > cap:
            picked = picked[:-1]
        if picked:
            result["next"] = picked
            _one_tail(result)
        else:
            result.pop("next", None)

    def _names_a_page_chip(self, request: str, name: str, query: Any) -> bool:
        """Does this sentence call a manual page by its number -- a chip ("Assign a Primary License to a vCenter Instance
        (p.2658) 보여줘") or a pasted line ("VCF 9.1 문서 p.7084 · Monitor Datastore Capacity 보여줘")?

        That page is the answer whatever live word its title carries: "License" in the title sent the chip to vCenter's
        licence table (#482 admin QA, F1). The page is looked up in the document being read first, so the same number in
        another manual is not opened (F2).

        A sentence that asks for more of it ("p.68 나머지", "show the rest of p.68") is not a new page: it goes on to the
        paging path. Opened here, it began the page again (#482 sixth admin QA, F-2). Only the words outside the page's
        title count, or a title such as "Next Steps (p.12)" would read as "next".
        """
        if name or query or self.kb is None or not self.kb.available() or not _PAGE_NUMBER.search(request or ""):
            return False
        ref = self.kb.page_ref_in(request, self.turns.recall_kb())
        if not ref:
            return False
        heading = self.kb.sections[ref["pos"]].heading if 0 <= ref.get("pos", -1) < len(self.kb.sections) else ""
        title = re.sub(r"\s*\(p\.\s*\d+\)\s*$", "", heading).strip()
        outside = _PAGE_NUMBER.sub(" ", request)
        if title:
            outside = re.sub(re.escape(title), " ", outside, flags=re.IGNORECASE)
        return not asks_for_rest(outside)

    def _open_page_chip(self, request: str) -> Optional[Dict[str, Any]]:
        """The page `_names_a_page_chip` found, as a document answer; None when the document search does not open it."""
        reading = self.turns.recall_kb()
        opened = self.kb.answer(
            request, limit=max(1, self.config.kb_passages), max_chars=self._kb_budget(),
            lean=bool(getattr(self.config, "lean_tools", False)), near=reading)
        if opened is None:
            return None
        if getattr(self.config, "kb_first", "full") == "digest":
            digested = self.kb.digest(request, opened)
            if digested is not None:
                opened = digested
        page = opened.pop("_continue", None)
        self.turns.remember_kb(opened.pop("_article", ""), page)
        return self._account(_one_tail(opened))

    async def _query_body(
        self,
        request: str,
        name: str = "",
        query: Any = None,
        select: str = "",
        limit: int = 20,
        sort: str = "",
        top: int = 0,
        page_chip: bool = False,
        asked_list: bool = False,
    ) -> Dict[str, Any]:
        """Search, pick the best read-only operation, and run it -- in one call.

        The three-step flow costs three round trips, and an agent runtime with
        a step limit (or a small context) never reaches the third. This
        collapses the read path into one call. Writes deliberately stay on the
        explicit flow: choosing a mutating operation on the model's behalf is
        exactly the decision a human should see first.

        Steps, in the order they run:

        1. Parse `query`, which the platform can only send as a string.
        2. Match the sentence against the whole-inventory SDK queries, and
           keep a second one to join when it shares the first's subject.
        3. When the sentence only refines the previous list ("sort by used
           space, top 20"), recall the fleet query the last turn ran.
        4. Refuse a topic this server cannot reach at all, unless the fleet
           query covers that topic.
        5. Resolve "this VM" from the turn memory, or ask for a name.
        6. With no name and no pointer, carry the previous object's name
           forward when the sentence names a sub-resource of its collection.
        7. Answer an inventory-overview question from _inventory_overview.
        8. Answer a datastore-pressure question from _datastore_pressure.
        9. Run the fleet query, unless a name means REST answers it better.
        10. Search the index for read-only candidates.
        11. Pick the first callable GET -- no unfilled path parameters, no
            unsupplied required filters -- preferring the collection the
            sentence names and, when a name was given, one that filters by
            name; keep the rest as runners-up.
        12. Let a sub-resource hint from the spec override that pick.
        13. Infer filters from the sentence when none were passed.
        14. Reroute an unsupported but unambiguous filter to the SDK path.
        15. Swap human names inside the filters for identifiers.
        16. With a name: resolve it to an id, read that object's detail,
            retry the runners-up if it did not verify, and remember the
            object for the next turn's "this VM".
        17. Otherwise call invoke_api, then shed this tool's own optional
            keys until the combined response is back under the cap.

        Args:
            request: the question, in Korean or English.
            name: the object to look up; "" means none was given.
            query: filters for the chosen operation; object or JSON string.
            select: comma-separated fields to keep.
            limit: cap the rows returned.
            sort: column to order by before anything is cut.
            top: keep only the first N rows after sorting.

        Returns:
            The chosen call's result -- "used", "status", "ok", "data" -- plus
            "resolved_name", "resolved_filter_names", "available_filters",
            "refine_hint", "assumed" and "session_note" where they apply.
            Errors: {"error": "no_match" | "needs_identifiers" |
            "no_previous_object" | "invalid_arguments", ...}, the roadmap
            answer for an unreachable topic, or whatever invoke_api, the
            name resolution or the SDK path returned.
        """
        # query 를 여기서 한 번 푼다. 플랫폼이 중첩 객체를 표현하지 못해 모델은
        # '{"datastores": ["ds-04"]}' 처럼 문자열로 보낸다. 지금까지는 그것을
        # 문자열인 채로 들고 다니다 맨 마지막 invoke_api 에서야 풀었다. 그래서
        # 필터를 보고 판단하는 코드가 전부 건너뛰어졌다. 이름을 식별자로 바꾸는
        # 것도, 없는 필터를 SDK 로 돌리는 것도 실환경에서 한 번도 동작하지
        # 않았다. 코드가 있는데 닿지 않았다.
        try:
            query = parse_json_arg("query", query)
        except ArgumentError as exc:
            return bad_argument(exc, query)

        # First: a page chip's title carries live words ("License", "Datastore") the gates below read (#482 F1).
        if page_chip:
            opened = self._open_page_chip(request)
            if opened is not None:
                return opened

        # A vSphere release's end of support is the notice, before any route of this environment (#679 R679r2-1):
        # "ESXi 7 지원 언제까지야?" reached the host list and "vSphere 7 지원 종료일 보여줘" / "… 서포트 종료일" the
        # API search (no_match), and the documents were never asked. asks_vsphere_eos leaves out the sentences about
        # this environment (an object with a look-up, a host name or address, "이 환경", a count). A name the model
        # lifted out of the sentence is taken only when it is the release itself ("vSphere 7").
        # Ahead of the live routes only in its narrow shape: a release number, and no licence, this-environment or feature
        # word -- ahead of the licence route it answered "vSphere 8 라이선스 지원 만료" with the notice list (#679 R679r3-1).
        # Every other end-of-support sentence still reaches the notice through the documents, after the routes.
        eos_text = f"{name} {request}" if name else request
        if not query and (not name or _RELEASE_NAME.fullmatch(name)) and self.kb.available() \
                and eos_version(eos_text) and not _EOS_EARLY_NOT.search(eos_text) and not asks_vc_licenses(eos_text) \
                and asks_vsphere_eos(eos_text):
            listed = self.kb.vsphere_eos_catalog(eos_text)
            if listed is not None:
                return self._eos_list(listed)

        # "물리 토폴로지", "esx08 물리 연결": vmnic -> switch port. Before the
        # inventory chart, which drew vCenter -> cluster -> host -> VM for it,
        # and the roadmap gate, which refused it (159, 2026-10-21).
        if not query and physical.asks_physical_topology(request):
            drawn = await self._physical_topology(request, name)
            # None: the name is no host, cluster or switch -- the routes below
            # answer it (a VM's chart, the REST name lookup).
            if drawn is not None:
                return self._account(drawn)
        # 실패한 vMotion·마이그레이션 작업(vmotion_tasks.py, 2026-11-21). "실패한 vMotion 있어?" 는 있었는지를 묻는데
        # 해결 방법 문서(KB 376473)가 답했고, "vMotion 실패 내역 보여줘" 는 "무엇의 목록인지" 였다. 기록을 묻는 문장만
        # 받는다 -- 증상을 말한 문장("vMotion 이 실패했어")·방법·원인·로그는 아래의 문서·로드맵 판정으로 그대로 간다.
        if not query and vmotion_tasks.asks(request or "", name or ""):
            self.turns.remember_rest_page(None)            # one answer, no pages
            return self._account(await self._failed_migrations(request or "", name or ""))
        # "ESX 호스트 정보", "esx08 상세 정보": usage, VMs, model, cores, HT --
        # the REST host list has only name and state. None = SDK not usable,
        # and the REST list answers below with the gap said (query()).
        target = host_info.target_name(request, name, name_in_sentence(request))
        # A host named any way (ks-host-07): the inventory says whether the name is one, the name's shape only for the
        # esx-like names above (#748 review R748b-1). With the SDK off or failing, and for a name that is not a host,
        # nothing changes: that name was never this route's.
        by_inventory = (not query and not host_info.asks_host_info(request, target)
                        and host_info.may_name_a_host(request, target))
        if not query and (by_inventory or host_info.asks_host_info(request, target)):
            answered = await self._host_info(request, target, by_inventory=by_inventory)
            if answered is not None:
                return self._account(answered)
            # Only when the SDK read was unusable: a name the host list does not
            # have goes on unchanged to the routes below (A's re-review of #50, 2).
            if target and getattr(self, "_host_info_gap", "") \
                    and not (self.vim is not None and match_fleet_queries(f"{request} host")):
                # SDK host read unusable: "esx08 정보" found no REST op
                # (no_match); the REST name route answers the one host's
                # record in this wording (QA2 on #50). A sentence another
                # sweep still answers ("esx08 사양" -> hardware) keeps it.
                request = f"{target} 정보 알려줘"

        # "가장 큰 5개" with no sort and no top from the model: read them off
        # the sentence, or the answer is twenty rows in inventory order.
        sort, top = infer_sort_top(request, sort, top)

        # "ks-translate 토폴로지", "sc-fill01 은 어느 포트그룹·T1·T0 를 통해?":
        # one VM's own picture with its NICs and port groups (159, 2026-10-21).
        # Before the vSphere chart, which drew a named VM as one box under its
        # host, and before the roadmap gate, which reads T0/T1 as NSX's. A
        # name that is not a VM falls through to them unchanged.
        if not query and asks_vm_topology(request):
            drawn = await self._vm_topology(request, name)
            if drawn is not None:
                return self._account(drawn)

        # "vSphere 구성도 그려줘": vCenter's own picture, before the roadmap
        # gate reads "토폴로지" as Operations for Networks (2026-10-20).
        if not query and asks_vsphere_topology(request):
            drawn = await self._vsphere_topology(request, name)
            if drawn is not None:
                return self._account(drawn)
        # Issue #24 (showcase F4): the VMs whose disks need consolidating, and
        # vCenter's own triggered alarms -- both before the roadmap gate, which
        # reads "알람" as Operations' and "통합" as nothing.
        if not query and asks_consolidation(request):
            found = await self._consolidation_needed(request, name)
            if found is not None:
                # No next page; "나머지 보여줘" after it must not continue the
                # document two questions back (QA3 on #27).
                self.turns.remember_unpaged(
                    "통합 필요 VM 표는 이어 보기가 없습니다. VM 이름으로 물어 주세요 "
                    "(예: \"<VM> 통합 필요해?\")." if found.get("truncated") else "")
                return self._account(found)
        if not query and asks_vcenter_alarms(request):
            found = await self._vcenter_alarms(request, name)
            if found is not None:
                self.turns.remember_unpaged(
                    "알람 표는 이어 보기가 없습니다. 색(red/yellow), 객체 종류(호스트·VM·클러스터·"
                    "데이터스토어), 미확인 여부나 이름으로 좁혀 물어 주세요 (예: \"vCenter red 알람 보여줘\")."
                    if found.get("truncated") else "")
                return self._account(found)

        # NSX's licence is nsx_query's (QA on #51 M2).
        if not query and asks_nsx_license(request):
            return {"ok": True, "status": 200, "data": [],
                    "error": "not_available_yet", "topic": "license",
                    "redirect": "other_tool", "other_tool": "nsx_query",
                    "fallback_reply": "NSX 라이선스는 NSX 서버(nsx_query)가 답합니다.",
                    "note": ("This is NOT the answer: NSX licences are nsx_query's. Call nsx_query with the "
                             "user's sentence unchanged and answer from that; only if that tool does not "
                             "exist in this agent, reply with `fallback_reply`."),
                    "used": {"source": "vsphere-sdk", "query": "vcenter_licenses"}}
        # Issue #46: vCenter's licences -- REST has no list, nothing answered.
        if not query and asks_vc_licenses(request):
            found = await self._vc_licenses(request, name)
            if found is not None:
                self.turns.remember_unpaged(
                    "라이선스 표는 이어 보기가 없습니다. 호스트 이름으로 물어 주세요 (예: \"esx08 라이선스\")."
                    if found.get("truncated") else "")
                return self._account(found)

        # "ks-translate의 상세 사양을 알려줘": one VM's whole page from the SDK,
        # first time (159, 2026-10-21: three follow-ups to get Tools version,
        # disk type and VMX version). Before the KB gate, which reads 사양/스펙
        # as a hardware datasheet question; a name that is no VM falls through
        # to it unchanged.
        # The nameless follow-ups ("이 VM 사양", "VMX 버전은?" right after the
        # page) are decided here too, before the KB gate: with the KB loaded
        # "이 VM 사양" was answered with "vSphere customization specifications"
        # (QA on #42).
        self._vm_missing = ""
        if not query and self.vim is not None:
            lifted = "" if name else (name_in_sentence(request) or english_name(request))
            target = name if name and not is_pointer(name) else lifted
            note = ""
            # "4번" on a chart is rewritten to "<vm> 정보 전부 알려줘" by the chart
            # code, which answers it with the REST profile; that route is the
            # topology work's (qa/vm-topology), so it is left as it is.
            from_chart = bool(target) and request == f"{target} 정보 전부 알려줘" and any(
                kind == "vm" and drawn == target for kind, drawn in (self._chart_legend or []))
            if target and (from_chart or "." in target or re.match(r"esxi?\d", target.lower())
                           or not asks_vm_detail(request, target)):
                target = ""
            elif not target and (not name or is_pointer(name)) and not lifted:
                target, note = self._detail_follow_up(name, request)
            if target:
                page = await self._vm_detail(target, note)
                if page is None and note and ((name and is_pointer(name)) or points_back(request)):
                    # "이 VM 사양" after a turn that named a datastore: that name
                    # is no VM, so the remembered VM is meant (A's review of #42).
                    last = self.turns.recall()
                    if last is not None and last.collection == "/api/vcenter/vm" and last.name != target:
                        page = await self._vm_detail(
                            last.name, f"직전에 다룬 VM {last.name} 에 대한 질문으로 보고 답했습니다. "
                                       "다른 대상이면 이름을 알려주세요.")
                if page is not None:
                    return self._account(page)
                if (target and not name and not note and self._vm_missing == target
                        and self._no_document_names(target)):
                    # "no-such-vm01 상세 사양" / "no-such-vm01 VM 상세 사양 보여줘" (#321): the SDK just
                    # said no VM has this name, and the sentence asked for that VM's page. With `name`
                    # empty the KB gate below answered a customization-specification manual for the
                    # first, and the second (a collection word beside the name makes the name a filter
                    # word) answered the whole VM list without saying the name is none. The model that
                    # lifts the name into `name` got "no such VM" for both; lift it here the same way.
                    log.info("named VM %r not found; kept as the sentence's name (#321)", target)
                    name = target

        # REST 가 구조적으로 답할 수 없는 전수 속성 질의는 vSphere SDK 로 넘긴다.
        # 여기서 갈라야 아래 후보 선택이 없는 API 를 찾느라 헛돌지 않는다.
        #
        # name 이 있으면 대개 전수 질의가 아니다. "bvx-testvm01의 Tools 상태" 는 VM 한 대의
        # 이야기이고, REST 의 /vm/{vm}/tools 가 정확히 그것을 준다. 예외는 REST 에
        # 대응 엔드포인트가 아예 없는 것들이다. 스냅샷과 배치가 그렇고, 그때는
        # 이름이 있어도 이 경로로 와서 그 한 줄만 골라낸다.
        # A named object is a VM unless the sentence says otherwise, so the
        # "vm" word group of a fleet query counts as present: "bvx-dev이 어느
        # 호스트에서 돌고 있어?" names no VM word and went to the profile,
        # which carries no host (2026-10-02). Host names (dots, esx…) and
        # sentences that name another collection are left alone.
        matched_on = request
        host_filter = ""
        skip_vms: Tuple[str, ...] = ()
        named = name or name_in_sentence(request)
        if (named and "." not in named and not named.lower().startswith("esx")
                and not re.search(r"호스트\s*(?:목록|들)|데이터스토어\s*(?:목록|들)",
                                  request or "")
                # "mgmt-cluster 클러스터 정보" with name=mgmt-cluster: the "vm" hint excluded the clusters
                # sweep and the REST flags answered (A's review of #142, M1).
                and not _named_as_cluster(request, named)):
            matched_on = f"{request} vm"
        elif named and re.match(r"esxi?\d", named.lower()) and not _named_as_datastore(request, named):
            # "esx08.rainbow.lab 하드웨어 정보": the host is named, so the
            # host sweeps may match even without the word "호스트" (2026-10-16).
            matched_on = f"{request} host"
        bare_portgroups = False
        if _BARE_PORTGROUP_LIST.search(request or "") and not _NOT_PORTGROUP_LIST.search(request or ""):
            bare_portgroups = not _DISTRIBUTED_WORD.search(request or "")
            # "포트 그룹 목록 보여줘", "port group list": the distributed port
            # group sweep. Spaced or English spellings scored only generic
            # words and fell to no_match (QA #66 E5f, 2026-10-24).
            matched_on = f"{matched_on} 분산포트그룹"
        matches = match_fleet_queries(matched_on) if self.vim is not None else []
        if matches and matches[0].key == "host_storage_paths" and storage_paths_by_name_alone(request or ""):
            # Taken on a name alone ("rainbow-sr02-ds-02 경로 상태"): only when the name is a datastore or a host of
            # this vCenter. A VM's name with "경로 문제" is the VM's disk or snapshot question and goes where it went.
            known: List[str] = []
            try:
                for kind in ("Datastore", "HostSystem"):
                    table = await self.vim.collect_map(self.vim_type(kind), ["name"])
                    known += [str(v.get("name") or "") for v in table.values()]
            except Exception as exc:                       # noqa: BLE001 - not confirmed is not taken
                # Said in the log: the operator who named a real datastore sees a no_match with no reason (Q774r4-5).
                log.info("storage paths: the datastore and host names were not read (%s); %r is not taken by its "
                         "name alone", type(exc).__name__, request)
                known = []
            if not storage_path_names_in(f"{request or ''} {name or ''}", known):
                matches = matches[1:]
        fleet = matches[0] if matches else None
        # 한 문장이 두 조회를 부르면 둘을 이름으로 이어붙여 한 번에 답한다.
        # 주제가 같은 것끼리만. 이름이 붙은 한 대짜리 질문은 대상이 아니다.
        second = next((f for f in matches[1:]
                       if fleet is not None and not f.by_name
                       and not fleet.by_name
                       and f.subject_leaf == fleet.subject_leaf), None)

        # "나머지 보여줘": the previous page of a fleet list, continued from
        # the row it stopped at. A cut list is the normal case on a small
        # model window, and this is the only way to reach the rest without
        # the user re-typing the question in narrower forms.
        page_offset = 0
        # "나머지 보여줘" after a REST list (datastores, networks, hosts...):
        # run the same call again from the row the last page stopped at.
        # Without this the sentence went looking for an API about "나머지",
        # and the turn ended in an error the person could not read.
        if not name and not query and asks_for_rest(request):
            # "나머지 보여줘" after a document answer that was cut: the next
            # page of the same document, not a list.
            doc_page = self.turns.recall_kb_page() if self.kb.available() else {}
            if doc_page:
                lean = bool(getattr(self.config, "lean_tools", False))
                continued = self.kb.continue_from(
                    doc_page, max_chars=self._kb_budget(), lean=lean)
                if continued is not None:
                    self.turns.remember_kb(doc_page.get("kb_id", ""),
                                           continued.pop("_continue", None))
                    return self._account(continued)
            # Right after a chart, "나머지 보여줘" (Gemma's rewrite of "9번
            # 펼쳐줘", 157 2026-10-20) means the folded boxes -- before any
            # older list's next page, which mixed esx10's page two into a
            # fresh vSphere 구성도. One box unfolds, several are named.
            folds = self._chart_folds() if self._chart_was_last else []
            if len(folds) == 1:
                pointed = self._chart_pick(f"{folds[0][0]}번 펼쳐줘")
                if pointed is not None:
                    return await self._query_body(pointed[0], query=query, select=select,
                                                  limit=limit, sort=sort, top=top)
            if folds:
                numbers = "·".join(str(i) for i, _ in folds)
                return self._account({
                    "ok": True, "status": 200, "data": [],
                    "headline": (f"그림에는 이어 볼 목록이 없습니다. 접힌 칸은 {numbers}번 — "
                                 f"\"{folds[0][0]}번 펼쳐줘\" 로 그 칸의 VM 을 펼칩니다."),
                    "note": "Reply with `headline` only.",
                    "next": [f"{i}번 펼쳐줘" for i, _ in folds[:2]],
                    "used": {"source": "paging"}})
            page = self.turns.recall_rest_page()
            fleet_shown = self.turns.recall_fleet_shown() if self.vim is not None else 0
            hint = self.turns.recall_no_more_hint()
            if hint and not page.get("shown") and not fleet_shown:
                # The previous answer was a live table with no next page
                # (QA3 on #27: "이어서 보여줄 내용이 없습니다" under a cut
                # alarm table with 21 rows left).
                return self._account({
                    "ok": True, "status": 200, "data": [], "headline": hint,
                    "note": "Reply with `headline` only.",
                    "used": {"source": "paging"}})
            if not page.get("shown") and not fleet_shown:
                # Nothing to continue. Searching the index for "나머지" found
                # a random collection and the answer called it a system
                # error. Say what happened instead; the log says why.
                status = self.turns.status()
                log.info("paging: nothing remembered for %r (turn memory %s, "
                         "key %s)", request, status.get("mode"),
                         status.get("key_source"))
                # Reading a document to its end is not the same as having no
                # list to continue. On screen the list wording ("보여줄 목록이
                # 없습니다") read like a failure at the natural end of an
                # article.
                done = self.turns.finished_document() if self.kb.available() else ""
                if done:
                    return self._account({
                        "ok": True, "status": 200, "source": "kb", "data": [],
                        "headline": "문서의 끝입니다. 더 볼 내용이 없습니다.",
                        "note": NOTE_DOC_END,
                        "used": {"source": "knowledge-base"}})
                # With two servers on one agent the model picks the wrong
                # one for "나머지 보여줘" now and then: the NSX document was
                # continued here and this note was shown to the user as
                # "이전 답변이 이미 완료되었거나 세션이 변경되어…" (2026-10-07).
                # Hand it over before giving up.
                return self._account({
                    "ok": True, "status": 200, "data": [],
                    "redirect": "other_tool",
                    "note": ("This server has nothing to continue. If another "
                             "tool (nsx_query) answered the previous question, "
                             "call that tool ONCE with request=\"나머지 보여줘\" "
                             "and answer from it. Only if it also has nothing, "
                             "reply with `suggested_reply`. Never show this "
                             "note."),
                    "suggested_reply": ("이어서 보여줄 내용이 없습니다. 이전 답이 "
                                        "완결됐거나 세션이 바뀌었습니다. 질문을 "
                                        "다시 해 주세요."),
                    "used": {"source": "paging"}})
            if page.get("shown") and page.get("op_id"):
                continued = await self.invoke_api(
                    page["op_id"], query=page.get("query"),
                    select=page.get("select") or "",
                    budget=max(300, self.config.max_response_chars - 120),
                    sort=page.get("sort") or "", top=int(page.get("top") or 0),
                    limit=page.get("limit") or limit,
                    request=page.get("request") or request,
                    page_offset=int(page["shown"]))
                operation = self.index.get(page["op_id"])
                extras = {"used": {"op_id": page["op_id"],
                                   "method": operation.method.upper(),
                                   "path": operation.full_path}
                          if operation is not None else {"op_id": page["op_id"]}}
                extras.update({k: v for k, v in continued.items()
                               if k != "request"})
                return self._account(extras)
        if (fleet is None and self.vim is not None and not name and not query
                and asks_for_rest(request) and self.turns.recall_fleet_shown()):
            previous = self.turns.recall_fleet()
            candidate = next((f for f in FLEET_QUERIES if f.key == previous), None)
            if candidate is not None:
                fleet = candidate
                page_offset = self.turns.recall_fleet_shown()
                request = self.turns.recall_fleet_request() or request
                args = self.turns.recall_fleet_args()
                sort = args.get("sort") or sort
                select = args.get("select") or select
                top = int(args.get("top") or 0) or top
                # The joined second sweep ("9월에 만든 VM들이 Tools는") is
                # part of the list; without it page two was every VM.
                if args.get("also"):
                    second = next((f for f in FLEET_QUERIES
                                   if f.key == args["also"]), None)

        # 앞 턴이 내놓은 목록을 다듬는 문장. "사용 공간이 큰 것부터 정렬해서
        # 20개만" 에는 무엇의 목록인지가 없다. 실환경에서 이 문장이 앞 턴의
        # SDK 조회를 잃고 평범한 VM 목록으로 떨어졌고, 정렬할 열이 없는 채로
        # 스무 줄이 잘려 나가 "가장 큰 20개" 로 답해질 뻔했다.
        if (fleet is None and self.vim is not None and not name and not query
                and refines_a_list(request, sort, top)):
            previous = self.turns.recall_fleet()
            if previous:
                candidate = next((f for f in FLEET_QUERIES if f.key == previous),
                                 None)
                # 다른 컬렉션을 부르고 있으면 주제가 바뀐 것이다. 그때 이어붙이면
                # 엉뚱한 표를 답인 척 내밀게 된다.
                if candidate is not None and not any(
                        leaf != candidate.subject_leaf
                        and names_the_collection(request, leaf)
                        for leaf in COLLECTION_LEAVES):
                    fleet = candidate

        # Questions the documents answer. why / how / procedure / recommended
        # / a KB number ask about documentation, not about the state of this
        # environment. This runs before the roadmap gate: "why is this VM
        # slow?" also reads as a metrics question, but an article we hold is
        # the better answer. When nothing matches, the request falls through
        # and the roadmap gate takes it.
        #
        # A sentence naming an article number is a documentation question even
        # when no word in the wants_kb table matches (bare "440630"): if that
        # article is loaded, it is the answer.
        #
        # "더 자세한 해결 절차 알려줘" asks for the rest of the previous answer.
        # The sentence carries no subject, so search cannot find it; read on
        # from the article answered in the previous turn.
        if (not name and self.kb.available() and asks_for_more(request)
                and not self.kb.article_id_in(request)):
            previous = self.turns.recall_kb()
            if previous:
                more = self.kb.article(
                    previous, request,
                    max_chars=self._kb_budget(),
                    lean=bool(getattr(self.config, "lean_tools", False)))
                if more is not None:
                    return self._account(more)

        # A line copied out of the document just answered ("Performing a
        # rescan of the storage on an ESXi host") is about that document,
        # not this environment. It carries no question word, so without
        # this it went to the inventory and four hosts came back as the
        # answer. The article it names has to be the one that answers: a
        # neighbouring storage article is not it.
        # A section name typed off the outline just shown ("Replacing
        # certificates script"): it names a part of the document being read,
        # not this environment. Without this it reached the inventory and
        # eight VMs came back as the answer.
        # "KB 84200" typed off the Tools release notes names an article, not
        # a line of the open page -- even though the open page mentions
        # it. An article that is not loaded is a miss (handed to the other
        # server below), never "read on from here" (2026-10-13).
        names_other_article = bool(self.kb.article_number_in(request)) and \
            not self.kb.article_id_in(request)
        # A sentence that names a page by its number is not "a section of the open document": its title words picked the open
        # document's own section -- the neighbouring release notes, the page being read -- instead of the page (#482 admin QA, F2).
        names_a_page = bool(_PAGE_NUMBER.search(request or "")) and bool(self.kb.page_ref_in(request, self.turns.recall_kb()))
        # `asked_list`: the sentence was the bare English "show <kind>" (plain_english_list). It asks for the inventory,
        # not for a cell of the page being read -- with a document open, "list VMs" is a fragment whose two words sit
        # in most pages, and "Show VMs." came back as "Shut Down VCF Management Services" (#655 K-34; the same reading
        # of a typed "list VMs" is K-14's and is left as it is).
        if (not name and self.kb.available() and not names_other_article and not names_a_page
                and not asked_list):
            previous = self.turns.recall_kb()
            at = self.kb.section_named(previous, request)
            if at is None:
                # Not a section name, but a fragment of the open document.
                at = self.kb.within_document(previous, request)
            if at is not None:
                opened = self.kb.continue_from(
                    {"kb_id": previous, "pos": at, "offset": 0},
                    max_chars=self._kb_budget(),
                    lean=bool(getattr(self.config, "lean_tools", False)),
                    opening=True, request=request)
                if opened is not None:
                    self.turns.remember_kb(previous, opened.pop("_continue", None))
                    opened.pop("_article", None)
                    return self._account(_one_tail(opened))

        quoted = (not name and self.kb.available() and not names_other_article
                  and self.kb.quotes_previous(request, self.turns.recall_kb()))
        doc_question = False
        # An NSX-only product (NAPP, Intelligence, Federation) is the NSX
        # server's document whatever this KB would find: hand it over
        # before the KB answers from a manual page that merely shares words.
        nsx_only = unsupported_topic(request)
        if nsx_only is not None and nsx_only.product.startswith("NSX") and not name:
            return self._account(roadmap_result(nsx_only))
        # "가지고 있는 KB 문서 리스트": about the documents, not one of them. "지원 종료 KB 목록" names no product: asked back
        # which, as the documents path asks "지원 종료 공지 있어?" (#764 K-36) -- the inventory was no list of notices.
        if not name and self.kb.available() and asks_document_inventory(request) and asks_eos_without_product(request):
            asked = self.kb.eos_which_product(request)
            if asked is not None:
                asked.pop("_article", None)
                self.turns.forget_kb()
                return self._account(_one_tail(asked))
        if not name and self.kb.available() and asks_document_inventory(request):
            return self._account(self.kb.inventory_result(
                ["vCenter 인증서 교체 방법", "KB 318352 보여줘", "VCF 9.1 에서 알려진 이슈가 뭐가 있어?"]))
        # A sweep of this environment beats the documents, unless the sentence asks how. With the KB
        # loaded on 159 the customer originals went to a manual instead of their table -- "게스트 VM
        # 내 VMware Tools 취약점 대응을 위한 최신 버전 업그레이드 필요성" read as a document on 업그레이드
        # and came back as "Upgrading VMware Tools", and the VMSA and Ubuntu ones as "문서에서 찾지
        # 못했습니다" (#185, 2026-11-02). The unit tests run with no KB, where the empty answer falls
        # through to this same sweep, so only a loaded KB shows it. An article asked for by number or
        # page, a quote of the previous article, and a titled document still win -- those name a
        # document outright.
        live_sweep = (fleet is not None
                      and (sweep_beats_kb(request) or (fleet.owns_sentence is not None and fleet.owns_sentence(request)))
                      and not quoted and not self.kb.names_a_document(request))
        if live_sweep:
            log.info("fleet sweep %r beats the documents for %r", fleet.key, request)
        if not name and self.kb.available() and not live_sweep and (
                quoted or wants_kb(request) or self.kb.names_a_document(request)):
            doc_question = True
            # An article asked for by number that is not loaded is a miss,
            # never "the nearest other article": "KB 456648" must not come
            # back as some KB that shares a word with it (2026-10-12).
            named = self.kb.article_number_in(request)
            missing_number = bool(named) and not self.kb.article_id_in(request)
            # Carry few passages. If the model's own output is cut while it
            # renders what it got, the user sees an error instead of an
            # answer -- the server replied fine with 1,723 characters and the
            # screen still showed a failure.
            # A host's connection problem searched as written picks the KMS connectivity article or
            # "Diagnosing the vSphere Client" (159, 2026-11-02): say which connection it is. A quote of
            # the open article is searched as the user wrote it.
            # The part a "gone" sentence names is searched by its own words too (#526 admin re-QA, R526-1: see tale_part_hint).
            # Which way an EVC sentence turns it, too (#530 F10: see evc_hint).
            hint = "" if quoted else (host_connection_hint(request, name) or tale_part_hint(request) or evc_hint(request))
            searched = f"{request} ({hint})" if hint else request
            if hint:
                log.info("kb search: added %r", hint)
            answered = None if missing_number else self.kb.answer(
                searched,
                limit=max(1, self.config.kb_passages),
                max_chars=self._kb_budget(),
                lean=bool(getattr(self.config, "lean_tools", False)),
                must_carry=request if quoted else "",
                near=self.turns.recall_kb())
            if answered is not None and not named \
                    and getattr(self.config, "kb_first", "full") == "digest":
                # The digest first page (admin, 10-26): not for an article asked
                # for by number, which is a request for its content.
                digested = self.kb.digest(request, answered)
                if digested is not None:
                    answered = digested
            if answered is not None:
                return self._document_answered(answered)
        # External mode: the same sentences are documentation questions, but
        # the documents are not here. Hand over below, after the roadmap gate
        # has had its say, unless a fleet query answers the sentence itself.
        external_doc = (not name and self.kb_external and not query
                        and wants_kb(request))

        # 이 서버가 아예 닿을 수 없는 주제는 검색하기 전에 걸러낸다. 성능 지표나
        # 알람을 찾겠다고 인덱스를 뒤지면 엉뚱한 오퍼레이션을 골라 호출하고, 빈손으로
        # 돌아온 모델은 남은 스텝을 다른 도구에 쓴다. 사용자에게는 "오류" 로만 보인다.
        #
        # 다만 이 게이트는 SDK 경로가 그 주제를 실제로 답할 수 있을 때만 물러난다.
        # "실제 디스크 사용량" 에는 사용량이라는 말이 들어 있어 성능 질문으로
        # 잡히지만, 돌려주는 값은 VM 이 지금 차지한 용량이라는 정적인 사실이다.
        # 반대로 "CPU 사용률이 높은 VM 과 그 호스트" 는 호스트 배치 질의에도
        # 걸리지만 물어본 것은 사용률이다. 곁가지를 답하고 물어본 것을 지나가면
        # 답한 것처럼 보인다. 그래서 질의마다 어느 주제를 덮는지 적어 둔다.
        blocked = unsupported_topic(request)
        # "데이터스토어 사용률 80% 이상" is the datastore list with a used_pct
        # line, which this server computes from capacity and free space; the
        # word "사용률" alone sent it to Operations, whose metric path has no
        # such value (159, 2026-10-26, "80.0GB 이상" came back).
        # The same for "데이터스토어 사용률 보여줘/높은 순으로" (now, not a trend
        # or a period, which stay Operations'). "사용량" too: the gateway sends
        # "전체 데이터스토어 사용량 확인해줘" here for the list's 사용 column, and
        # the word alone bounced it back to Operations (159, 2026-10-30).
        ds_threshold = bool(re.search(r"데이터\s*스토어|datastores?", request or "", re.I)
                            and (infer_threshold(request or "")
                                 or (re.search(r"사용률|사용율|사용량", request or "")
                                     and not re.search(r"추이|트렌드|trend|예측|forecast|지난|최근|어제|오늘|이번"
                                                       r"|\d+\s*(?:분|시간|일|주|개월|달)|상위|하위|top|bottom|평균|최대|최소"
                                                       r"|그려|그래프|차트|chart|graph"
                                                       # Operations' or another list's (QA B-4): "사용량 알림", "vSAN 사용량",
                                                       # "사용량 증가/비교/분석", "rainbow-cluster 데이터스토어 사용량".
                                                       r"|알림|알람|vsan|증가|감소|변화|비교|분석|방법|클러스터",
                                                       request or "", re.I))))
        # A best practice the documents did not answer is still a document question (#520): handed to Operations by the
        # topic (alerts, credentials) it came back -- Operations says a best practice is a document (#514). Say not found.
        best_practice_miss = doc_question and asks_best_practice_520(request or "")
        # An encryption document question ("VM 암호화 설정 방법") is not the encryption-state reply, whose last line points
        # to the documents: with the KB loaded and no page found it is "not found", with the platform's KB it goes there
        # (#603).
        # Nor a storage-policy question: "암호화 스토리지 정책 보여줘", "스토리지 정책 중 암호화 정책 있어?" are the policy
        # list this server reads (VM Encryption Policy is a storage policy) -- they answered "not read" (admin QA 607-1).
        if blocked is not None and blocked.key == "encryption" and (
                doc_question or wants_kb(request or "")
                or re.search(r"스토리지\s*정책|저장소\s*정책|storage\s*polic|encryption\s+polic", request or "", re.I)):
            blocked = None
        if blocked is not None and not ds_threshold and not best_practice_miss and (fleet is None
                                                         or blocked.key not in fleet.covers_topics):
            # "비밀번호 순환은 어떻게 해?" 는 절차 질문이고 매뉴얼에 그 페이지가
            # 있다. 그런 주제(docs_first)는 외부 KB 모드에서 거절 대신 KB 로
            # 넘긴다. 내장 모드에서는 KB 가 위에서 먼저 답했으므로 여기 온
            # 문장은 문서가 없는 것이고, 그때는 담당 제품을 말해 준다.
            if not (external_doc and blocked.docs_first):
                return roadmap_result(blocked)
        # A how/why question that no document answers is still not an
        # inventory question. Left to fall through, "VMware Tools 를 왜
        # 올려야 해?" came back as a Tools status list of six VMs.
        if external_doc:
            log.info("kb: external mode; %r handed to the platform knowledge "
                     "base", request)
            return self._account(fresh(KB_EXTERNAL))
        if doc_question and not query:
            log.info("kb: no document for %r; not falling through", request)
            # The miss is the last answer: "나머지 보여줘" after it continued the document from before
            # it (QA #66 E5a, "KB 999999 보여줘" after KB 318939).
            self.turns.remember_unpaged(KB_MISS_NO_MORE)
            missed = fresh(NOT_FOUND)
            # 못 찾았다고만 하고 끝내면 대화가 끊긴다. 가까운 문서를 번호와
            # 함께 내주면 사용자가 다음 수를 둘 수 있다.
            near = self.kb.nearest(request)
            if near:
                missed["next"] = near
                missed["note"] = NOTE_NEAR
            return self._account(missed)

        # "이 VM", "그 장비", "this one" 처럼 이름 없이 가리키는 말. 원래는
        # Agent 가 대화 기록에서 풀어야 하고 Instructions 에도 그렇게 적어뒀지만,
        # Playground 에서 두 턴을 이어 물었을 때 모델이 이름을 되묻는 것이
        # 확인됐다. 서버가 대화 단위로 기억해 둔 직전 객체로 받쳐준다.
        name, pointer_note, pointed = resolve_pointer(self.turns, name, request)
        if pointed and not name and fleet is not None and not fleet.by_name:
            # 가리키는 말이 있어도, 그 문장이 전수 조회로 답해지는 것이라면
            # 직전 객체는 애초에 필요 없다. "...VM 5개와 그 VM들이 쓰는
            # 데이터스토어" 가 그렇다. 여기서 되물으면 답할 수 있는 질문을
            # 못 답한다고 하는 셈이 된다.
            pointed = False
        if pointed and not name and self._retry_named:
            # The model named the host/cluster ("그 호스트의 VM 목록", name=esx08), the VM sweep found no VM of that
            # name, and the sentence is asked again without it. The pointer in the sentence ("그 호스트") was
            # already answered by that name: say it in the sentence instead of asking which object is meant
            # (159, 2026-11-04 #236: "어떤 대상을 말씀하시는지 이름을 알려주세요" beside a correct name=esx08).
            request = f"{request} {self._retry_named}"
            pointed = False
        if pointed and not name:
            return {
                "error": "no_previous_object",
                "detail": ("the request points at an earlier object "
                           "(\"this VM\", \"그 장비\") but no object has been "
                           "resolved in this conversation yet, or the platform "
                           "sends no per-conversation header for the server to "
                           "key on."),
                "suggested_reply": "어떤 대상을 말씀하시는지 이름을 알려주세요.",
                "next_step": ("Look back through the conversation for the last "
                              "object that was named and pass it in `name`."),
            }

        # 지시어조차 없이 이어 묻는 경우. "bvx-testvm01 전원 상태" 다음의
        # "디스크 목록 보여줘" 는 사람 눈에는 같은 VM 이야기지만 문장 안에는
        # 아무 단서가 없다. 문장이 가리키는 하위 항목이 직전에 다룬 객체와
        # 같은 컬렉션에 달려 있을 때만 그 이름을 이어 쓴다. 그래서 "VM 목록
        # 보여줘" 나 "데이터스토어 용량" 은 걸리지 않는다.
        if not name and not pointed:
            last = self.turns.recall()
            # name_in_sentence too: "bvx-mcp 디스크 목록 보여줘" has no digit, so
            # mentions_a_name missed it and the turn asked for the name it was
            # given (BACKLOG #97, 159 4f23ef1).
            if (not mentions_a_name(request)
                    and not name_in_sentence(request)
                    and not asks_about_everything(request)
                    and not names_any_collection(request)
                    # "서버 전원이 안 켜져" after a VM question is a manual
                    # question, not that VM's power state (2026-10-19).
                    and not wants_kb(request)
                    # "하드웨어 버전 목록 보여줘" after a VM is the fleet list
                    # it names, not that VM's disks (QA2 on #42). "디스크 목록"
                    # has no fleet query and still means the VM's disks.
                    and not (fleet is not None and not fleet.by_name
                             and re.search(r"목록|전체|모든|\blist\b|\ball\b", request or "", re.I))):
                hinted = self._collection_for_subresource(request)
                if hinted is not None and last is not None and hinted.full_path == last.collection:
                    name = last.name
                    pointer_note = (f"직전에 다룬 {last.name} 에 대한 질문으로 "
                                    "보고 답했습니다. 다른 대상이면 이름을 "
                                    "알려주세요.")
                elif (hinted is not None and last is None and fleet is None
                      and _VM_SUBRESOURCE.search(request or "")):
                    # "디스크 목록 보여줘" with nothing remembered (the VM
                    # named a turn earlier did not exist): the plain search
                    # answered with the appliance's local accounts, "1대를
                    # 표시합니다" (BACKLOG #97, 2026-10-19). Ask instead.
                    return self._account({
                        "status": 404, "ok": False, "error": "needs_identifiers",
                        "detail": ("the sentence names a VM sub-resource but no "
                                   "VM, and none was resolved earlier in this "
                                   "conversation."),
                        "suggested_reply": ("이 항목은 대상 하나 단위로 조회합니다. 이름을 함께 "
                                            "말해 주세요 (예: \"bvx-dev 디스크 목록 보여줘\")."),
                        "next_step": "Pass the VM in `name`, or say 'VM 목록' for all of them.",
                    })

        if not name and wants_overview(request):
            return self._account(await self._inventory_overview())

        # "연결 상태와 사용 가능한 API 개수를 알려줘" (데모 V1): 서버 자신에
        # 대한 질문. 모델이 vcenter_server_info 를 고르지 않고 이 도구로
        # 보내면 검색은 아무 목록이나 냈다(클러스터 목록, 2026-10-02).
        if not name and not query and _asks_about_the_server(request):
            return self._account(await self.server_info())

        # "현재 스토리지 정책은?" on a vCenter whose spec has no /storage/policies: the datastore table was the answer
        # (#443). Say that the list is not read, and where it is.
        # "VM Storage Policies 보여줘" (the Client's menu name) went to the VM list on the word VM; "스토리지 정책 준수 여부" listed the
        # names and never said that the compliance is not read (admin QA of #446). Both are the policy list, the second with that line.
        if (not name and not query and asks_storage_policy_list(request) and self._reads_storage_policies()
                and (_POLICY_COMPLIANCE.search(request) or _VM_WORD.search(request))):
            listed = await self._query_body(request="스토리지 정책 목록", limit=limit)
            if _POLICY_COMPLIANCE.search(request) and isinstance(listed, dict):
                head = str(listed.get("headline") or korean_headline(listed) or "").rstrip()
                if head:
                    listed["headline"] = head + " 정책별 준수(compliance) 여부는 PBM API 가 들고 있어 이 서버는 읽지 않습니다."
            return listed
        if not name and not query and asks_storage_policy_list(request) and not self._reads_storage_policies():
            return self._account({
                "ok": True, "status": 200, "data": [],
                "headline": ("스토리지 정책(VM Storage Policy) 목록은 이 서버가 읽지 않습니다 -- vSphere Client 의 "
                             "Policies and Profiles > VM Storage Policies 에서 확인하세요."),
                "note": "Reply with `headline` only. Do not show the datastore table.",
                "used": {"source": "storage-policies"}})

        # 문장 안의 이름. 모델이 `name` 에 올리지 않은 "bvx-dev 정보 전부

        # "여유가 가장 부족한 데이터스토어 3개와, 스냅샷 가진 VM 목록": two
        # questions in one sentence, about different things. Answered as
        # one, the datastore-pressure path took it and the model never got
        # to the snapshots. Each half is answered on its own, at half the
        # cap, and the two tables go back together.
        halves = split_compound(request)
        if not name and not query and halves:
            return self._account(await self._answer_both(halves, limit))

        # "클러스터 목록이랑 각 클러스터에 호스트가 몇 대인지": hosts counted
        # by their parent cluster. The host list alone was the answer before.
        if (not name and not query and self.vim is not None
                and wants_hosts_per_cluster(request)):
            counted = await self._hosts_per_cluster()
            if counted is not None:
                return self._account(counted)

        # "하드웨어 버전이 낮은 VM들이 어느 호스트에 있어?": the hardware
        # sweep, joined to the placement sweep on the VM name.
        if (not name and not query and self.vim is not None
                and wants_hw_version_with_host(request)):
            joined = await self._hw_version_with_host(request)
            if joined is not None:
                return self._account(joined)

        # "스냅샷도 있고 Tools도 없는 VM": two sweeps, one intersection.
        # The Tools sweep alone answered with every VM.
        if (not name and not query and self.vim is not None
                and wants_snapshot_and_tools(request)):
            both = await self._snapshot_and_tools(request)
            if both is not None:
                return self._account(both)

        # "호스트별로 VM이 몇 대 올라가 있고 그 호스트 버전은 뭐야?": two
        # sweeps joined on the host name -- version from the hosts, count
        # from the VMs. Asked as one, the version list answered alone and
        # "VM 대수도 넣어서" brought the same list back.
        if (not name and not query and self.vim is not None
                and wants_hosts_with_counts(request)):
            joined = await self._hosts_with_vm_counts(request)
            if joined is not None:
                return self._account(joined)

        # "켜진 VM과 꺼진 VM 대수": the VM list counted by power state, as
        # a table. Sent on, it became a VM list cut to a page.
        if not name and not query and wants_power_count(request):
            return self._account(await self._power_count())

        # "bvx-testvm01과 ks-llmtest3win을 나란히 비교해줘": two names, one
        # VM-list read, one table with a column per VM. Sent to the API
        # search it matched nothing and the turn died on the error.
        # The model sometimes lifts one of the two into `name`; the sentence
        # still compares two, so `name` being one of them does not unmake it.
        pair = names_to_compare(request)
        if pair and (not name or name.strip() in pair):
            return self._account(await self._compare_vms(request, pair))

        # "여유 20% 미만 데이터스토어에 할당된 VM 목록" 은 두 컬렉션을 이어야
        # 답이 나온다. 모델은 그 조합을 못 찾고 describe 와 search 를 여섯 번
        # 돌다가 턴을 태워 먹었다. 새 세션에서도 같았다. 서버가 이어서 준다.
        if not name and wants_datastore_pressure(request):
            return self._account(await self._datastore_pressure(request))

        # 더 좁은 질문이 먼저다. "여유 20% 미만 데이터스토어에 할당된 VM" 은
        # 데이터스토어와 VM 을 둘 다 부르므로 전수 조회에도 걸리는데, 그쪽으로
        # 가면 VM 별 데이터스토어 목록이 나오고 정작 물어본 여유 공간은 빠진다.
        if fleet is not None and fleet.key == "vm_datastore" and name and _named_as_datastore(request, name):
            # The model also lifts the datastore into `name` ("esx09-datastore-bay8 데이터스토어의
            # 작동중인 VM", name=esx09-datastore-bay8): that is not a VM to look up by name, and
            # the REST path below answered with the datastore's own row (157, 2026-10-26). The
            # sweep narrows to the datastore the sentence names.
            log.info("fleet vm_datastore: %r is the datastore the sentence names, not a VM", name)
            name = ""
        if fleet is not None and name and fleet.key in _NAME_IS_A_FILTER_WORD:
            # "ks-mgmt-cl01 폴트 도메인" with name=ks-mgmt-cl01, "bxadm@sample.local 로그인 실패" with
            # name=that account: the rows are domains and events, not objects of that name. The
            # name is a word of the sentence for the refine, not a row to pick (sweep A, F).
            if name.strip().lower() not in (request or "").lower():
                request = f"{request} {name.strip()}"
            log.info("fleet %s: name %r folded into the sentence", fleet.key, name)
            name = ""
        if fleet is not None and name and fleet.key in _NO_REST_ENDPOINT:
            # REST 에 이 종류의 엔드포인트가 없다. 이름은 이 전수 조회 안에서 거르는 말이다.
            # No REST endpoint for this kind: the name is a word to narrow the sweep by, not a row
            # to look up elsewhere.
            if name.strip().lower() not in (request or "").lower():
                request = f"{request} {name.strip()}"
            log.info("fleet %s: no REST endpoint for this kind; name %r kept in the sentence",
                     fleet.key, name)
            name = ""
        # 호스트를 묻는데 이름이 클러스터면 그 이름은 거르는 말이다. "ks-mgmt-cl01 클러스터에 포함된
        # ESXi 호스트 상세 정보" 가 name=ks-mgmt-cl01 과 함께 와서 전수 조회가 버려지고, REST 가 그
        # 클러스터를 찾아 클러스터 요약(랩에서는 그 안의 VM 목록)으로 답했다 -- 물어본 호스트가 아니다
        # (159, 2026-11-03, #220).
        # A cluster name beside a host sweep is a filter word, not a row: the question is about hosts.
        if (fleet is not None and name and fleet.kind_name == "HostSystem"
                and _named_as_cluster(request, name)):
            if name.strip().lower() not in (request or "").lower():
                request = f"{request} {name.strip()}"
            log.info("fleet %s: %r is the cluster the sentence names, not a host", fleet.key, name)
            name = ""
        if fleet is not None and name and not fleet.by_name and fleet.key != "vm_created":
            # 이름이 붙었고 REST 에 대응 엔드포인트가 있으면 그쪽이 맞다.
            # vm_created stays: REST has no creation date, and "bvx-testvm00 생성일" with the name
            # filled in was no_match (200-question run, 2026-10-29).
            fleet = None
        if (fleet is not None and not fleet.by_name and not name and not pointed
                and not query and fleet.kind_name == "VirtualMachine"):
            # The same when the sentence itself names the VM: "bvx-testvm01
            # 네트워크 어댑터 보여줘" swept every VM's networks and showed
            # fifteen other machines (2026-10-19).
            lifted = name_in_sentence(request)
            if lifted and "." not in lifted and not lifted.lower().startswith("esx") \
                    and not _names_a_collection(request) and fleet.key != "vm_created":
                # vm_created stays with its name: REST has no creation date (200-question run, 10-29).
                log.info("named VM, fleet sweep %r dropped for the REST route", fleet.key)
                fleet = None
        if (fleet is not None and fleet.by_name and not name and not pointed
                and not query):
            # "bvx-dev 스냅샷 있어?", "bvx-dev 이 어느 호스트에서 돌고 있어?":
            # 모델이 `name` 을 안 올리면 전수 목록 15줄이 나갔다(2026-10-02).
            # 문장 속 이름을 건진다. 점이 있거나 esx 로 시작하면 호스트
            # 이름이라 VM 전수 조회를 좁히는 데 쓰지 않는다 ("esx09.rainbow.lab
            # 에 올라간 VM 몇 대야?" 는 호스트별 집계 그대로).
            lifted = name_in_sentence(request)
            # 호스트 전수 조회 옆에서 건진 이름이 문장이 부른 클러스터면 그것은 거르는 말이다.
            # 위에서 같은 이유로 `name` 을 지웠는데 여기서 다시 올리면 "그런 이름의 호스트가 없다" 로
            # 끝난다 -- by_name 전에는 조회가 버려져 드러나지 않았다(QA V3 on #220, 2026-11-03).
            # A cluster name lifted beside a host sweep is a filter word; re-lifting it ends in not_found.
            # 이름에 "esx" 가 들어 있거나 점이 있는 FQDN 이면 클러스터 모양이어도 호스트다.
            # `esx-cl01`·`cl01-esx05`·`esx09-cl01` 은 `[-_]cl\d*` 때문에 클러스터 모양으로 읽히는데,
            # 그것까지 거르는 말로 두면 그 이름의 호스트를 물었을 때 not_found 대신 전수 표가 나간다
            # (QA 가 구/신 동일을 확인한 자리라 그대로 두어야 한다).
            # A name carrying "esx", or a dotted FQDN, is a host even when it looks like a cluster.
            host_shaped = bool(lifted) and ("esx" in lifted.lower() or "." in lifted)
            if (lifted and not host_shaped and fleet.kind_name == "HostSystem"
                    and _named_as_cluster(request, lifted)):
                log.info("fleet %s: lifted %r is the cluster, not a host; left as a filter word",
                         fleet.key, lifted)
            elif lifted and "." not in lifted and not lifted.lower().startswith("esx"):
                log.info("name lifted for the fleet query: %r", lifted)
                name = lifted
            elif lifted and fleet.kind_name == "HostSystem":
                # A host sweep narrowed to the one host the sentence names:
                # "esx08.rainbow.lab 하드웨어 정보", "esx09 업링크" (2026-10-16).
                log.info("host name lifted for the fleet query: %r", lifted)
                name = lifted
            elif lifted and fleet.kind_name == "VirtualMachine":
                # "esx10 에 올라간 VM 목록 보여줘": a host name on a VM sweep
                # narrows the rows to that host, by the host column -- it
                # listed every VM of every host (157, 2026-10-20).
                log.info("host filter lifted for the fleet query: %r", lifted)
                host_filter = lifted
        if fleet is not None:
            unfold, self._unfold = self._unfold, None
            if unfold and host_filter and same_object_name(unfold[0], host_filter):
                skip_vms = unfold[1]
            elif page_offset and host_filter:
                skip_vms = tuple(self.turns.recall_fleet_args().get("skip") or ())
            out = await self._fleet_query(fleet, request, select, sort, top,
                                          name=name, limit=limit,
                                          also=None if name else second,
                                          page_offset=page_offset,
                                          host=host_filter, skip=skip_vms)
            if (host_filter and isinstance(out, dict) and out.get("error") == "not_found"
                    and str(out.get("detail") or "").startswith("no host named")):
                # "esx09-datastore-bay8 에서 작동중인 VM" (159, 2026-10-26): the
                # name starts with esx, so it was read as a host, and no host
                # has it. Only after that miss, a datastore of exactly that
                # name answers with its VMs; anything else keeps the miss.
                via = await self._datastore_vms_answer(host_filter, request, select, sort, top, limit,
                                                       "host-shaped name %r is a datastore")
                if via is not None:
                    return via
            if (name and isinstance(out, dict) and out.get("error") == "not_found"
                    and str(out.get("detail") or "").startswith("no VM named")
                    and fleet.kind_name != "HostSystem"):
                # The same sentence with the model's name argument filled in
                # ("esx09-datastore-bay8 에서 작동중인 VM 리스트", name=that; 159
                # 2026-10-26 18:00): the sweep filtered VMs by the datastore's
                # name and found none. The datastore of exactly that name
                # answers with its VMs; any other name keeps the miss.
                via = await self._datastore_vms_answer(name, request, select, sort, top, limit,
                                                       "VM-list name %r is a datastore")
                if via is not None:
                    return via
                # "esx10 에 올라간 VM 전부 보여줘" with name="esx10", "ks-mgmt-cl01 클러스터에 호스트 몇 대야?"
                # with name="ks-mgmt-cl01" (200-question run, 2026-10-29): the model named the host or the
                # cluster, the VM sweep looked for a VM of that name. Without the argument the sentence
                # routes itself (the host filter, the cluster count); the same question, once more, here.
                if (name.lower().startswith("esx") or "." in name
                        or re.search(r"(?:^|-)cl(?:uster)?\d*$", name.lower())) and not self._retrying_unnamed:
                    log.info("name %r is no VM: the sentence again without it", name)
                    self._retrying_unnamed = True
                    self._retry_named = name
                    try:
                        return await self.query(request=request, name="", query=query, select=select,
                                                limit=limit, sort=sort, top=top)
                    finally:
                        self._retrying_unnamed = False
                        self._retry_named = ""
            if (bare_portgroups and fleet.key == "dvportgroup_list" and isinstance(out, dict)
                    and out.get("ok") and not out.get("error")):
                # The count line is normally filled in by query(); written
                # here, it would be lost behind the note.
                head = str(out.get("headline") or korean_headline(out) or "").rstrip()
                out["headline"] = (head + PORTGROUP_SCOPE_NOTE).strip()
            return out

        # "이 vCenter 규모를 한눈에" 는 호스트 수, 클러스터 수, VM 수,
        # 데이터스토어 여유가 각각 다른 컬렉션에 있어서 모델이 네 번에 나눠
        # 부른다. 실제로 그렇게 부르다가 턴이 죽었다. 한 번 안에서 처리한다.
        # A named lookup needs a collection that filters by name, and those
        # rank below the per-object endpoints when the request says "details".
        # Look deeper rather than giving up on the eight best-scoring.
        # 문장 안의 이름. 모델이 `name` 에 올리지 않은 "bvx-dev 정보 전부
        # 알려줘" 가 검색으로 가면 "정보 알려줘" 만 남아 아무 목록이나 나온다.
        # 전수 조회·집계 경로("esx09.rainbow.lab 에 올라간 VM 몇 대야?")는
        # 호스트 이름을 스스로 다루므로 그 뒤, 검색 직전에만 건진다.
        if not name and not pointed and not query \
                and not _names_a_collection(request):
            # 컬렉션 이름("VM 목록", "호스트")이 같이 있으면 그 이름은 조건이지
            # 대상이 아니다 ("rainbow-sr01-ds-01 에 있는 VM 목록").
            lifted = name_in_sentence(request)
            if lifted:
                log.info("name lifted from the sentence: %r", lifted)
                name = lifted
        elif not name and not pointed and not query \
                and re.search(r"(?<![a-z])vms?(?![a-z])|가상\s*머신", request.lower()):
            # 그 조건이 포트그룹이나 데이터스토어 이름일 때: "VDS-ESX09-PG 를
            # 사용하는 VM 목록" 은 검색으로 가면 VM 전체 목록이 나가고 모델은
            # "그런 포트그룹이 없다" 고 답했다(2026-10-06). 이름이 네트워크나
            # 데이터스토어에 있으면 그것을 쓰는 VM 으로 답한다.
            lifted = name_in_sentence(request)
            if lifted and "." not in lifted and not lifted.lower().startswith("esx"):
                via = await self._vms_on_named_thing(
                    lifted, request, select, sort, top, limit,
                    kinds=(("Network", "vm_network"),))
                if via is not None:
                    log.info("name %r is a port group: VMs on it", lifted)
                    return self._account(via)
                # The REST VM list cannot filter by datastore name, so
                # "sc-nfs01-ds 에 있는 VM 목록" listed every VM under a
                # headline that read as that datastore's (159, 2026-10-26);
                # only "<name> 데이터스토어에서 ..." reached the datastore sweep.
                # A datastore of exactly that name answers with its VMs.
                via = await self._datastore_vms_answer(lifted, request, select, sort, top, limit,
                                                       "name %r is a datastore")
                if via is not None:
                    return via
        # vCenter 자신의 서비스·헬스(vcsa.py, 2026-11-21). "vCenter 서비스 상태 보여줘" 는 길이 없어 API 검색으로 갔고,
        # 검색은 "서비스"·"상태" 주변 낱말로 매번 다른 연산을 골랐다. 읽을 곳을 아는 질문이므로 아래 고정 경로와 같은
        # 자리에서 답한다. 이름이 vCenter 의 서비스가 아니면(None) 전과 같이 내려간다.
        if not query and vcsa.asks_services(request or ""):
            own = await self.vcsa.services(request or "", name=name or "")
            if own is not None:
                self.turns.remember_rest_page(None)        # one answer, no pages
                if own.get("ok"):
                    self.handoff.note_answer()
                return self._account(own)
        # 답이 어디 있는지 아는 질문은 검색을 건너뛴다.
        pinned = pinned_route(request) if not name else ""
        # name="vCenter" beside "vCenter 인증서 만료일" is vCenter itself, as the service answer takes it (Q776-6).
        cert_named_own = bool(name) and self.vcsa.is_own(name)
        cert_pinned = pinned or (pinned_route(request) if cert_named_own else "")
        if not query and (not name or cert_named_own) and ("certificate-management" in cert_pinned
                                                         or vcsa.asks_other_certificates(request or "")):
            # The certificate question read the Machine SSL certificate alone and said the STS one was "a different
            # object": the three sets the REST API has, in one table. When none of them is read (None) the pinned
            # read below answers as before.
            own = await self.vcsa.certificates(request or "")
            if own is not None:
                self.turns.remember_rest_page(None)
                if own.get("ok"):
                    self.handoff.note_answer()
                return self._account(own)
        if pinned:
            op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == pinned
                       and not o.path_params()), None)
            if op is not None:
                out = await self.invoke_api(op.op_id, query=query, select=select,
                                            sort=sort, top=top, limit=limit)
                out.pop("request", None)
                out["used"] = {"op_id": op.op_id, "method": "GET",
                               "path": op.full_path, "matched_by": "pinned route"}
                if "certificate-management" in pinned:
                    out["note"] = ("Machine SSL certificate of the vCenter "
                                   "appliance. The STS signing certificate is a "
                                   "different object -- ask for \"signing "
                                   "certificate\" if that is what is wanted.")
                return self._account(out)

        hits = self.index.search(request, limit=24 if name else 8,
                                 include_mutating=False)
        if hits and not name and _only_generic_words_matched(hits):
            # "종별로 용량 합계 보여줘": the sentence names no object, so
            # "보여줘/목록/용량" score every list operation the same and the
            # alphabetical first (the cluster list) came back -- and the
            # model wrote a fleet-wide summary over it with made-up numbers
            # (2026-10-02). A tie across the catalogue is not a match.
            again = await self._same_list_again(request, limit)
            if again is not None:
                return self._account(again)
            top = hits[0][0]
            needs = [p["name"] for p in top.path_params()]
            if needs and hits[0][1] > hits[1][1] + 1e-9:
                # One real hit, but per-object (a VM's disks): name the object.
                reply = ("이 항목은 대상 하나 단위로 조회합니다. 이름을 함께 "
                         "말해 주세요 (예: \"bvx-dev 디스크 목록 보여줘\").")
                detail = (f"{top.op_id} needs {needs}; the sentence names "
                          "no object.")
            else:
                reply = ("무엇의 목록인지 알려 주세요. VM, 호스트, 클러스터, "
                         "데이터스토어, 네트워크 중 하나를 말해 주시면 "
                         "조회합니다.")
                detail = (f"nothing specific matched {request!r}: only "
                          "generic words (list/show/size) scored, equally "
                          "for every collection.")
            log.info("search: generic tie for %r -- no_match", request)
            return self._account({"error": "no_match", "detail": detail,
                                  "suggested_reply": reply})
        if not hits and not name:
            # 주어 없이 조건만 말한 후속 질문. 직전에 훑은 컬렉션에 그
            # 조건을 걸어 다시 답한다. 예전에는 no_match 로 끝났고, 모델이
            # 앞 턴의 표를 보고 스스로 판단해 버렸다 -- 20%, 40%, 80% 어느
            # 상한에도 "0개" 였다. 비율 열이 표에 없었으니 판단할 근거도
            # 없었다.
            again = await self._same_list_again(request, limit)
            if again is not None:
                return self._account(again)
        if not hits and name and getattr(self, "_vm_missing", "") == name:
            # "no-such-vm01 상세 사양": the SDK found no VM by that name and
            # no API matched the rest. Saying "not covered" read as if VM
            # specs were not a thing this server answers. A datastore or port
            # group by that name is said to be one instead (QA on #42).
            kind = await self._other_kind_named(name)
            if kind:
                return self._account({
                    "status": 200, "ok": True, "data": [],
                    "headline": (f"'{name}' 은(는) VM 이 아니라 {kind[0]}입니다. "
                                 f"\"{kind[1]}\" 처럼 물어보세요."),
                    # `headline` alone goes out as JSON (the gateway's plain layer turns only `reply` /
                    # `suggested_reply` into text), so no follow-up chips reached the screen (#793 QA).
                    "suggested_reply": (f"'{name}' 은(는) VM 이 아니라 {kind[0]}입니다. "
                                        f"\"{kind[1]}\" 처럼 물어보세요."),
                    "next": [kind[1]],
                    "used": {"source": "vsphere-sdk", "query": "vm_detail", "resolved_name": name},
                })
            return self._account({
                "status": 404, "ok": False, "error": "not_found",
                "detail": f"no VM named {name!r} (vSphere SDK, exact name)",
                # Only VMs were looked up: a datastore by that name may exist.
                "headline": (f"'{name}' 이라는 이름의 VM 이 없습니다. 이름을 확인해 주세요. "
                             "호스트나 데이터스토어라면 종류를 함께 말해 주세요."),
                "suggested_reply": (f"'{name}' 이라는 이름의 VM 이 없습니다. 이름을 확인해 주세요. "
                                    "호스트나 데이터스토어라면 종류를 함께 말해 주세요."),
                "note": "Reply with `suggested_reply` only.",
                "used": {"source": "vsphere-sdk", "query": "vm_detail", "resolved_name": name},
            })
        if not hits:
            if getattr(self.config, "lean_tools", False):
                # No search tool to fall back to in the lean set; naming
                # one the model cannot call sent it looking for it.
                return {"error": "no_match",
                        "detail": f"nothing matched {request!r}. Ask about "
                                  "VMs, hosts, clusters, datastores or "
                                  "networks, or name one object. Say that "
                                  "this question is not covered."}
            return {"error": "no_match",
                    "detail": f"nothing matched {request!r}. Try English terms, "
                              "or use vcenter_search_api to browse."}

        # 문장이 컬렉션 이름을 직접 부르면 그쪽 컬렉션이 답이다. 순위만으로는
        # 이것이 뒤집힌다. "켜져 있는 VM만 골라서 이름이랑 CPU 개수를 표로
        # 정리해줘" 가 /api/appliance/shutdown 을 골랐다. 켜짐과 전원이라는 말이
        # 그쪽에 걸린 것인데, 문장에는 VM 이라고 적혀 있다.
        wanted_leaf = next((leaf for leaf in COLLECTION_LEAVES
                            if names_the_collection(request, leaf)), None)

        chosen = None
        first_callable = None
        fallback = None
        skipped = []
        supplied = set(query or {})
        # A name is a request to find one object, and only a collection that
        # filters by name can start that. Ranking does not know this: ask for
        # "virtual machine details" and every candidate is a per-object
        # endpoint needing vm-25051, which is the id we were going to look up.
        name_filters = {"names", "filter.names"}
        for op, _ in hits:
            if op.method != "get":
                continue
            missing = [p["name"] for p in op.path_params()]
            if missing:
                skipped.append({"op_id": op.op_id, "needs": missing})
                continue
            # An operation whose required query parameters we cannot supply is
            # not a candidate, however well it scored. "list hosts" was picking
            # /api/esx/settings/inventory/reports/summary/hosts, which demands a
            # `spec`, over /api/vcenter/host -- and returning invalid_arguments
            # for the most ordinary question in the product.
            needed = [p["name"] for p in op.query_params()
                      if p.get("required") and p["name"] not in supplied]
            if needed:
                skipped.append({"op_id": op.op_id, "needs": needed})
                continue
            if name and not (name_filters & {p["name"]
                                             for p in op.query_params()}):
                # Callable, but cannot be filtered by name -- keep it only as
                # a last resort.
                fallback = fallback or op
                continue
            if wanted_leaf and singular(op.leaf) != wanted_leaf:
                # 부를 수는 있지만 문장이 부른 컬렉션이 아니다. 더 나은 것이
                # 없을 때만 쓴다.
                first_callable = first_callable or op
                continue
            chosen = op
            break

        if chosen is None:
            chosen = first_callable or fallback

        # A named object plus a sub-resource word: the spec knows which
        # collection that sub-resource belongs to, and it beats whatever the
        # text search landed on.
        runners_up: List[Any] = []
        if name:
            hinted = self._collection_for_subresource(request)
            if hinted is not None and (chosen is None
                                       or hinted.full_path != chosen.full_path):
                if chosen is not None:
                    runners_up.append(chosen)
                chosen = hinted
            runners_up.extend(self._other_name_candidates(hits, chosen, name))

        if chosen is None:
            return {
                "error": "needs_identifiers",
                "detail": ("every candidate needs an identifier or a required "
                           "parameter that was not supplied."),
                "candidates": skipped[:5],
                "next_step": ("Run a list operation first to get the ID, then "
                              "call vcenter_invoke_api with path_params."),
            }

        # The caller may have described the filter instead of passing it.
        if not query:
            inferred = infer_filters(chosen, request,
                                     self.index.specs.get(chosen.spec_name))
            if inferred:
                query = inferred

        # 이 스펙이 지원하지 않는 필터를 걸었는데, 그 필터가 무엇을 원하는지는
        # 분명한 경우. vCenter 9.1 의 VM 목록에는 datastores 필터가 없지만
        # `query={"datastores": ["rainbow-sr04-ds-04"]}` 를 보낸 모델의 의도는
        # 의심할 여지가 없다. invalid_arguments 로 돌려보내면 모델은 검색과
        # describe 로 헤매다 턴을 태운다. 실환경에서 그렇게 죽었다.
        rerouted = await self._reroute_unsupported_filter(chosen, query, select,
                                                          sort, top, limit)
        if rerouted is not None:
            return self._account(rerouted)

        # 이름으로 부른 것을 식별자로 바꿔 준다. 이게 없으면 필터가 조용히
        # 아무 일도 하지 않고, 모델은 같은 질문을 반복한다.
        query, filter_notes = await self._resolve_filter_names(chosen, query)
        if isinstance(filter_notes, dict) and filter_notes.get("error"):
            return filter_notes
        query = await self._host_names_filter(chosen, query, request)

        filters = [p["name"] for p in chosen.query_params()][:12]
        extras: Dict[str, Any] = {
            "used": {"op_id": chosen.op_id, "method": chosen.method.upper(),
                     "path": chosen.full_path},
        }
        if isinstance(filter_notes, dict) and filter_notes:
            extras["resolved_filter_names"] = filter_notes
        if filters and not query:
            extras["available_filters"] = filters
            # 안내 문구는 대화당 한 번이면 된다. 플랫폼이 세션 전체를 매 턴
            # 다시 실어 보내므로, 같은 문장이 턴마다 붙으면 대화가 그만큼 빨리
            # 불어나고 결국 턴이 통째로 죽는다. 실환경에서 확인된 실패다.
            if not self.turns.said_before("refine_hint"):
                extras["refine_hint"] = (
                    "To narrow this, call vcenter_query again with "
                    'query=\'{"<filter>": ["<value>"]}\' using one of '
                    "available_filters.")

        # Reserve room for this wrapper's own keys, or the combined result
        # would blow the very cap the inner call just respected.
        if getattr(self.config, "lean_tools", False):
            # The lean tool strips the advisory keys and trims `used` to its
            # op_id before anything ships (slim_result). Reserving room for
            # them here took 150-250 characters off every 1,000-char answer
            # for keys the model never saw.
            shipped = {k: v for k, v in extras.items() if k not in _ADVISORY_KEYS}
            if isinstance(shipped.get("used"), dict):
                shipped["used"] = {"op_id": shipped["used"].get("op_id", "")}
            # +48: the Korean headline slim_result adds at the end.
            reserved = wire_len(shipped) + 64
        else:
            reserved = wire_len(extras) + 40
        inner_budget = max(300, self.config.max_response_chars - reserved)

        # A name is not an id. Resolving it takes a filtered list read and then
        # the detail read -- two more round trips the agent runtime may not
        # have. Doing both here keeps the whole thing to one tool call.
        if name:
            retryable = {"not_found", "unverified_name"}
            resolved = await self._resolve_by_name(
                chosen, name, select, inner_budget, request,
                strict_name=bool(runners_up))
            # 문장이 여러 컬렉션을 언급하면 이름이 어느 쪽 것인지 문장만으로는
            # 알 수 없다. "bvx-testvm01은 어느 데이터스토어를 쓰고 네트워크는
            # 어디에 붙어 있어?" 에서 검색은 데이터스토어를 골랐고, 거기에
            # bvx-testvm01 이라는 이름은 없다. 그 결과가 not_found 로 나가면
            # 사용자에게는 없는 VM 이라고 읽힌다. 이름으로 거르는 목록 조회는
            # 값싸므로, 다음 후보에서 한두 번 더 찾아본다.
            # resolved is None 은 "이 컬렉션은 이름으로 거를 수 없다" 는 뜻이다.
            # 그대로 두면 이름을 무시하고 그 컬렉션 전체를 나열해 버린다.
            # "bvx-testvm01 정보 전부 알려줘" 가 namespace 목록을 답으로 냈다.
            if (runners_up
                    and (resolved is None
                         or resolved.get("error") in retryable)):
                # "없다" 라고 말하려면 이름 열이 있는 컬렉션이 한 번은 그렇게 말했어야 한다.
                # 하나라도 확정하면(not_found) 부재는 확인된 것이고, 전부 이름 열이 없었으면
                # 확인하지 못한 것이다(QA 2026-11-03, F5).
                # Absence is verified only if some name-bearing collection said so.
                def _seen(result):
                    return (result or {}).get("error")
                unverified = _seen(resolved) == "unverified_name"
                definite = _seen(resolved) == "not_found"
                for candidate in runners_up:
                    # 마지막 후보만 느슨하게 두었더니, 이름을 못 찾은 끝에 **마지막으로 두드린**
                    # 컬렉션의 거르지 않은 목록이 답이 되어 나갔다: "mgmt-pg 분산 포트그룹 보여줘" 에
                    # 데이터스토어 6개(159, 2026-11-03, #227). 어느 컬렉션이 마지막이냐에 따라 답이
                    # 달라지는 것이고, 그 표에는 물어본 이름이 아예 없다 -- 규칙 1 이 말하는 조용히
                    # 틀린 표다. 확인되지 않으면 받지 않는다.
                    # The last candidate alone was lenient, so an unmatched name ended as the last
                    # collection's unfiltered list -- a table that does not contain what was asked.
                    retry = await self._resolve_by_name(
                        candidate, name, select, inner_budget, request,
                        strict_name=True)
                    unverified = unverified or _seen(retry) == "unverified_name"
                    definite = definite or _seen(retry) == "not_found"
                    if retry is not None and not retry.get("error"):
                        chosen = candidate
                        extras["used"] = {"op_id": candidate.op_id,
                                          "method": candidate.method.upper(),
                                          "path": candidate.full_path}
                        resolved = retry
                        break
            if ((resolved is None or resolved.get("error") in retryable)
                    and re.search(r"(?<![a-z])vms?(?![a-z])|가상\s*머신",
                                  (request or "").lower())):
                # Not a VM, host or datastore by that name. A port group
                # or datastore name with "VM" in the sentence is the VMs on
                # it: "VDS-ESX09-PG 에 붙은 VM" (2026-10-06).
                via = await self._vms_on_named_thing(name, request, select,
                                                     sort, top, limit)
                if via is not None:
                    return self._account(via)
            if (runners_up and resolved is not None
                    and resolved.get("error") in retryable and unverified and not definite):
                # 이름 열이 없는 컬렉션은 그 줄이 정말 그 객체인지 확인할 방법이 없다. 그것을
                # "없습니다" 로 말하면 모르는 것을 아는 척하는 것이다 -- 그 이름의 객체가 실제로
                # 있어도 같은 문장이 나간다(QA 2026-11-03, F5. #227 의 strict 전환이 둘을 뭉갰다).
                # A collection with no name column cannot confirm the row: saying "it does not
                # exist" would claim knowledge we do not have.
                return self._account({
                    "status": 404, "ok": False, "error": "unverified_name",
                    "detail": f"no collection could confirm a row named {name!r}",
                    "headline": f"'{name}' 인지 확인할 수 있는 컬렉션이 없습니다 — 이름 열이 없어 "
                                f"그 줄이 그 객체인지 확인하지 못했습니다(없다는 뜻이 아닙니다).",
                    "suggested_reply": f"'{name}' 인지 확인할 수 있는 컬렉션이 없습니다 — 이름 열이 없어 "
                                       f"그 줄이 그 객체인지 확인하지 못했습니다(없다는 뜻이 아닙니다).",
                    "note": "Reply with `suggested_reply` only.",
                    "used": {"op_id": chosen.op_id, "resolved_name": name},
                })
            if resolved is None or (runners_up and resolved.get("error") in retryable):
                # No candidate could look this name up. Listing the chosen
                # collection anyway drops the name on the floor: "bvx-testvm01
                # 정보 전부 알려줘" with no such VM answered with the
                # Supervisor cluster size table on 159 (BACKLOG #97,
                # 2026-10-19). Say so instead.
                return self._account({
                    "status": 404, "ok": False, "error": "not_found",
                    "detail": f"no VM, host, datastore or network named {name!r}",
                    "headline": f"'{name}' 이라는 이름의 객체가 없습니다. 이름을 확인해 주세요.",
                    "suggested_reply": f"'{name}' 이라는 이름의 객체가 없습니다. 이름을 확인해 주세요.",
                    "note": "Reply with `suggested_reply` only.",
                    "used": {"op_id": chosen.op_id, "resolved_name": name},
                })
            if resolved is not None:
                # The collection's filter list and "narrow this further" hint
                # belong to a list result. Left on a single object they read as
                # "this answer is incomplete, call again" -- and the model does,
                # spending the turn it needed to answer.
                for listy in ("available_filters", "refine_hint"):
                    extras.pop(listy, None)
                extras.update(resolved)
                extras["resolved_name"] = name
                # 다음 턴의 "이 VM" 이 가리킬 대상. 실제로 찾아낸 것만 담는다.
                # 실패한 조회를 기억하면 다음 턴이 없는 이름을 다시 찾는다.
                if resolved.get("ok") and not resolved.get("error"):
                    detail_used = resolved.get("used_detail") or {}
                    ident = next((str(v) for k, v in detail_used.items()
                                  if k not in ("op_id", "path")), "")
                    self.turns.remember(name, chosen.full_path, ident)
                if pointer_note:
                    extras["assumed"] = pointer_note
                return extras

        result = await self.invoke_api(chosen.op_id, query=query, select=select,
                                       budget=inner_budget, sort=sort, top=top,
                                       limit=limit, request=request)
        extras.update({k: v for k, v in result.items() if k != "request"})

        # Last guard: the truncation note inside `data` has a fixed cost that
        # dominates at a small cap, so shed this tool's own optional keys
        # before letting the response exceed the platform limit.
        cap = self.config.max_response_chars
        for optional in ("refine_hint", "available_filters"):
            if wire_len(extras) <= cap:
                break
            extras.pop(optional, None)
        return self._account(extras)

    # 스펙에 없는 필터인데 의도는 분명한 것. 키가 곧 답이 있는 곳을 가리킨다.
    _FILTER_TO_FLEET = {"datastores": "vm_datastore"}

    async def _reroute_unsupported_filter(self, op, query: Any, select: str,
                                          sort: str, top: int, limit: int):
        """지원하지 않는 필터를 SDK 경로로 돌린다. 해당 없으면 None.

        모델이 이미 무엇을 원하는지 말했다. 그것을 오류로 돌려보내는 것은
        아는 답을 모른 척하는 것과 같다.

        Args:
            op: the chosen operation, whose declared filters decide whether
                the filter really is unsupported.
            query: the filters as given; only a non-empty dict is considered.
            select: passed through to the SDK query.
            sort: passed through to the SDK query.
            top: passed through to the SDK query.
            limit: passed through to the SDK query.

        Returns:
            None when no unsupported-but-clear filter is present; otherwise
            the SDK result, or {"error": "unsupported_filter", "detail": ...,
            "next_step": ...} when the SDK path is not available.
        """
        if not isinstance(query, dict) or not query:
            return None
        available = {p["name"] for p in op.query_params()}
        for key, fleet_key in self._FILTER_TO_FLEET.items():
            if key not in query or key in available:
                continue
            values = query[key]
            names = [v for v in (values if isinstance(values, list) else [values])
                     if isinstance(v, str) and v]
            fleet = next((f for f in FLEET_QUERIES if f.key == fleet_key), None)
            if fleet is None:
                continue
            if self.vim is None or not VIM_AVAILABLE:
                return {
                    "error": "unsupported_filter",
                    "detail": (f"this vCenter's {op.full_path} has no {key} "
                               "filter, and the vSphere SDK path that could "
                               "answer it is not enabled."),
                    "next_step": ("Set VC_ENABLE_VIM=true on the server, or ask "
                                  "for the datastore list on its own."),
                }
            # 이름을 문장에 실어 보낸다. 그 조회의 refine 이 이름으로 거른다.
            spoken = " ".join(names)
            return await self._fleet_query(
                fleet, f"데이터스토어 {spoken} 를 쓰는 VM", select, sort, top,
                limit=limit)
        return None

    async def _resolve_filter_names(self, op, query: Any):
        """식별자를 받는 필터에 사람이 부르는 이름이 들어오면 바꿔 준다.

        `datastores=rainbow-sr04-ds-04` 는 vCenter 가 알아듣지 못한다. 조용히
        빈손으로 돌아오거나 필터가 무시되고, 모델은 답이 안 나오니 같은 질문을
        다시 던진다. 실환경에서 세 번 반복하다 턴이 죽었다. 이름을 한 번 찾아
        식별자로 바꾸면 그 왕복이 전부 사라진다.

        Args:
            op: the chosen operation; only filters it declares are touched.
            query: the filters as given.

        Returns:
            A (filters, notes) pair. `notes` is None when nothing needed
            swapping, and a {name: identifier} map when something did. On a
            name that does not exist the pair is (None, {"error":
            "not_found", "detail": ..., "next_step": ...}).
        """
        if not isinstance(query, dict) or not query:
            return query, None
        available = {p["name"] for p in op.query_params()}
        out = dict(query)
        resolved: Dict[str, str] = {}
        for key, path in IDENTIFIER_FILTERS.items():
            if key not in available or key not in out:
                continue
            values = out[key]
            wanted = values if isinstance(values, list) else [values]
            names = [v for v in wanted
                     if isinstance(v, str) and v and not looks_like_identifier(v)]
            if not names:
                continue
            collection = next((o for o in self.index.operations.values()
                               if o.method == "get" and o.full_path == path
                               and not o.path_params()), None)
            if collection is None:
                continue
            swapped = list(wanted)
            for name in names:
                identifier = await self._identifier_for(collection, name)
                if identifier is None:
                    return None, {
                        "error": "not_found",
                        "detail": (f"no {singular(collection.leaf)} named "
                                   f"{name!r}, so the {key} filter could not be "
                                   "applied."),
                        "next_step": (f"List {path} to see the available names, "
                                      "then ask again with one of them."),
                    }
                swapped[swapped.index(name)] = identifier
                resolved[name] = identifier
            out[key] = swapped
        if not resolved:
            return query, None
        return out, resolved

    async def _identifier_for(self, collection, name: str) -> Optional[str]:
        """컬렉션을 이름으로 걸러 식별자 하나를 얻는다.

        Args:
            collection: a GET listing that filters by name.
            name: the name to look up, matched case-insensitively and exactly.

        Returns:
            The managed object id, or None when the collection cannot filter
            by name, the read failed, or no row matches the name exactly.
        """
        filters = {p["name"] for p in collection.query_params()}
        key = next((k for k in ("names", "filter.names") if k in filters), None)
        if key is None:
            return None
        listing = await self.invoke_api(collection.op_id, query={key: [name]},
                                        budget=PROFILE_READ_BUDGET)
        if not listing.get("ok"):
            return None
        records = as_records(listing.get("data")) or []
        if not records:
            full = await self._host_fqdn(collection, name)
            if full:
                name = full
                listing = await self.invoke_api(collection.op_id,
                                                query={key: [name]},
                                                budget=PROFILE_READ_BUDGET)
                records = as_records(listing.get("data")) or [] \
                    if listing.get("ok") else []
        wanted = name.strip().lower()
        exact = [r for r in records
                 if str(r.get("name", "")).strip().lower() == wanted]
        if not exact:
            return None
        return self._identifier_of(exact[0], collection)

    async def _host_names_filter(self, op, query: Any, request: str) -> Any:
        """Narrow the host list to the host the sentence or filter names.

        "esx09 호스트 상태 알려줘" lists all four hosts, and `names=esx09`
        from the model lists none: hosts are registered by FQDN. Both get
        the FQDN here (2026-10-16).

        Args:
            op: the chosen operation; only the host collection is touched.
            query: the filters as given (may be empty).
            request: the sentence.

        Returns:
            The filters, with "names" set or expanded to the FQDN.
        """
        if not str(getattr(op, "full_path", "")).rstrip("/").endswith("/host") \
                or "names" not in {p["name"] for p in op.query_params()}:
            return query
        out = dict(query) if isinstance(query, dict) else {}
        given = out.get("names")
        names = given if isinstance(given, list) else ([given] if given else [])
        if not names:
            token = name_in_sentence(request)
            if token and re.match(r"esxi?\d", token.lower()):
                names = [token]
        if not names:
            return query
        swapped = []
        for n in names:
            full = await self._host_fqdn(op, str(n)) if "." not in str(n) else ""
            if full:
                log.info("host filter %r widened to %r", n, full)
            swapped.append(full or n)
        if swapped == list(names) and out.get("names") == given and given:
            return query
        out["names"] = swapped
        return out

    async def _host_fqdn(self, collection, name: str) -> str:
        """The full name of the host people call by its first label.

        Hosts are registered by FQDN ("esx09.rainbow.lab") and asked for by
        short name ("esx09"). The name filter needs the FQDN, so when a short
        name comes back empty the host list is read once and the one host
        whose first label matches is taken.

        Args:
            collection: the collection that was filtered; only the host
                collection is looked at.
            name: the short name as typed.

        Returns:
            The FQDN when exactly one host answers to the short name, else "".
        """
        short = (name or "").strip().lower().rstrip(".")
        if not short or "." in short:
            return ""
        if not str(getattr(collection, "full_path", "")).rstrip("/").endswith("/host"):
            return ""
        listing = await self.invoke_api(collection.op_id, query={},
                                        budget=PROFILE_READ_BUDGET)
        if not listing.get("ok"):
            return ""
        hits = [str(r.get("name", "")) for r in (as_records(listing.get("data")) or [])
                if same_object_name(str(r.get("name", "")), short)]
        return hits[0] if len(hits) == 1 else ""

    async def _vms_by_datastore(self) -> Optional[Dict[str, List[str]]]:
        """데이터스토어 이름마다 그 위의 VM 이름들. SDK 가 없으면 None.

        REST 로는 물을 수 없는 관계다. VM 의 datastore 속성은 참조 목록이라
        Datastore 도 함께 읽어 moid 로 이어붙인다. 왕복은 두 번이고 그것으로
        전체 매핑이 끝난다.

        Returns:
            {datastore name: [VM names]}, or None when the SDK path is off or
            either sweep failed.
        """
        if self.vim is None or not VIM_AVAILABLE:
            return None
        try:
            rows = await self.vim.collect(
                self.vim_type("VirtualMachine"),
                ["name", "datastore", "runtime.powerState"])
            stores = await self.vim.collect_map(self.vim_type("Datastore"),
                                                ["name"])
        except Exception:                       # noqa: BLE001
            return None
        out: Dict[str, List[str]] = {}
        for row in rows:
            name = row.get("name")
            if not name:
                continue
            refs = row.get("datastore") or []
            for ref in refs if isinstance(refs, (list, tuple)) else [refs]:
                moid = getattr(ref, "_moId", None)
                store = (stores.get(moid or "") or {}).get("name")
                if store:
                    out.setdefault(store, []).append(name)
        return out

    @staticmethod
    def vim_type(name: str):
        """Look up a pyVmomi managed object type by name.

        Imported inside the function so this module still loads when pyVmomi
        is not installed.

        Args:
            name: the type's attribute name, e.g. 'VirtualMachine'.

        Returns:
            The pyVmomi type object.

        Raises:
            AttributeError: pyVmomi is not importable, or has no such type.
        """
        from . import vim_client
        return getattr(vim_client.vim, name)

    async def _datastore_pressure(self, request: str) -> Dict[str, Any]:
        """여유가 부족한 데이터스토어와 그 위에 올라간 VM 을 한 표로.

        임계값은 문장에 적힌 것을 쓰고, 없으면 vSphere 기본 경고선인 20% 를
        쓴다. 데이터스토어가 여럿이면 부족한 순으로 몇 개만 본다. 전부 훑으면
        응답이 커지고, 정작 급한 것은 앞의 몇 개다.

        Args:
            request: the sentence, read for a "below N% free" threshold.

        Returns:
            {"status", "ok", "data": {"threshold_pct", "datastores"}, "used",
            "note"}, where each datastore carries "vms" and "vm_count", plus
            "showing" when more are below the threshold than are listed and
            "truncated" when the table had to be cut. When nothing is below
            the threshold the datastore list is empty and the note says so.
            Errors: {"error": "no_match", ...} when this server exposes
            neither collection, or the failed listing itself.
        """
        stores_op = next((o for o in self.index.operations.values()
                          if o.method == "get"
                          and o.full_path == "/api/vcenter/datastore"
                          and not o.path_params()), None)
        vms_op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == "/api/vcenter/vm"
                       and not o.path_params()), None)
        if stores_op is None or vms_op is None:
            return {"error": "no_match",
                    "detail": ("this server does not expose both the datastore "
                               "and the virtual machine list.")}

        listing = await self.invoke_api(stores_op.op_id,
                                        budget=PROFILE_READ_BUDGET)
        if not listing.get("ok"):
            return listing
        threshold = free_pct_threshold(request)
        short = under_pressure(as_records(listing.get("data")) or [], threshold)
        if not short:
            return {"status": 200, "ok": True,
                    "data": {"threshold_pct": threshold, "datastores": []},
                    "note": (f"No datastore is below {threshold:g}% free, so "
                             "there are no VMs to list. Say that plainly."),
                    "used": {"source": "datastore-pressure"}}

        # 여유가 없는 순으로 앞의 셋. 급한 것부터 보여주고, 더 있으면 말해 준다.
        looked_at = short[:3]
        filters = {p["name"] for p in vms_op.query_params()}
        key = "datastores" if "datastores" in filters else None
        # vCenter 9.1 의 VM 목록에는 datastores 필터가 없다. 실환경에서
        # invalid_arguments 로 확인했다. 그때는 SDK 로 VM 의 데이터스토어를
        # 직접 읽는다. 한 번의 왕복으로 전체가 온다.
        placement = None if key else await self._vms_by_datastore()
        rows: List[Dict[str, Any]] = []
        for store in looked_at:
            entry = {k: v for k, v in store.items() if k != "_id"}
            identifier = store.get("_id")
            names: Optional[List[str]] = None
            if key and identifier:
                found = await self.invoke_api(
                    vms_op.op_id, query={key: [identifier]},
                    budget=PROFILE_READ_BUDGET)
                if found.get("ok"):
                    vms = as_records(found.get("data")) or []
                    names = [v.get("name") for v in vms if v.get("name")]
            elif placement is not None:
                names = placement.get(store.get("name") or "", [])
            if names is not None:
                entry["vms"] = names[:20]
                entry["vm_count"] = len(names)
            rows.append(entry)

        out: Dict[str, Any] = {
            "status": 200, "ok": True,
            "data": {"threshold_pct": threshold, "datastores": rows},
            "used": {"source": "datastore-pressure",
                     "read": ["/api/vcenter/datastore", "/api/vcenter/vm"]},
        }
        if len(short) > len(looked_at):
            out["showing"] = f"{len(looked_at)} of {len(short)} below threshold"
        if key is None and placement is None:
            out["note"] = ("This vCenter's REST VM list has no datastores "
                           "filter and the vSphere SDK path is not enabled, so "
                           "only the datastores are listed. Enable "
                           "VC_ENABLE_VIM to get the VMs on each.")
        else:
            out["note"] = ("Datastores below the threshold, least free first, "
                           "with the VMs on each. One tool call covers both.")

        # The answer, written here. Two datastores with twenty VM names
        # each do not fit a 1,000-char cap as nested JSON; the generic
        # shrink turned them into a text preview the model could not use,
        # and the turn died. A table with the VM cell shortened until it
        # fits is the same facts in a shape it pastes.
        total_stores = len(as_records(listing.get("data")) or [])
        vm_total = sum(int(r.get("vm_count") or 0) for r in rows)
        headline = (f"여유 {threshold:g}% 미만 데이터스토어 {len(short)}개"
                    f"(전체 {total_stores}개 중)")
        if len(short) > len(looked_at):
            headline += f", 그중 {len(looked_at)}개를 표시합니다"
        headline += (f". 올라간 VM {vm_total}대." if any("vm_count" in r for r in rows)
                     else ".")
        out["headline"] = headline
        # The records behind the table; the lean tool drops this key.
        out["stores"] = {"threshold_pct": threshold, "datastores": rows}
        cap = self.config.max_response_chars
        for keep in (20, 8, 5, 3, 1, 0):
            lines = ["| 데이터스토어 | 여유 | VM 수 | VM |", "|---|---|---|---|"]
            for r in rows:
                names = r.get("vms") or []
                shown = ", ".join(names[:keep])
                if len(names) > keep:
                    shown += (f" 외 {len(names) - keep}대" if keep else
                              f"{len(names)}대")
                free = (f"{r.get('free_pct', '')}% ({r.get('free_GB', '')}/"
                        f"{r.get('capacity_GB', '')} GB)")
                lines.append(f"| {r.get('name', '')} | {free} | "
                             f"{r.get('vm_count', '')} | {shown} |")
            out["data"] = {"_format": "markdown", "table": "\n".join(lines),
                           "_note": "paste `table` as-is."}
            if wire_len(slim_result(dict(out))) <= cap:
                break
        return out

    async def _hosts_per_cluster(self) -> Optional[Dict[str, Any]]:
        """Clusters with the number of hosts in each, from one host sweep.

        Returns:
            A result with `data.table` (cluster, hosts) and a headline, or
            None when the SDK path is off or the sweep failed.
        """
        if self.vim is None or not VIM_AVAILABLE:
            return None
        try:
            table = await self.vim.collect_map(self.vim_type("HostSystem"),
                                               ["name", "parent"])
        except Exception as exc:                       # noqa: BLE001
            log.info("hosts-per-cluster: sweep failed (%s)", exc)
            return None
        per: Dict[str, List[str]] = {}
        for entry in (table or {}).values():
            cluster = str(entry.get("_cluster") or "(standalone)")
            per.setdefault(cluster, []).append(str(entry.get("name") or ""))
        ordered = sorted(per.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        lines = ["| cluster | hosts | host names |", "|---|---|---|"]
        lines += [f"| {c} | {len(h)} | {', '.join(sorted(h))} |" for c, h in ordered]
        total = sum(len(h) for h in per.values())
        out: Dict[str, Any] = {
            "status": 200, "ok": True,
            "data": {"_format": "markdown", "table": "\n".join(lines),
                     "_note": "paste `table` as-is."},
            "headline": f"클러스터 {len(per)}개, 호스트 {total}대.",
            "used": {"source": "vsphere-sdk", "query": "hosts_per_cluster"},
        }
        cap = self.config.max_response_chars
        if wire_len(out) > cap:
            # Names are the first to go; the counts are the answer.
            lines = ["| cluster | hosts |", "|---|---|"]
            lines += [f"| {c} | {len(h)} |" for c, h in ordered]
            out["data"]["table"] = "\n".join(lines)
        return out

    def _no_document_names(self, name: str) -> bool:
        """True when no loaded document says this name, so "no such VM" is the answer, not a manual.

        A VM name that is nobody's is in no document; a model or product name ("7050SX2-72Q 상세
        사양") is in the manual that describes it and keeps going to the KB. When the documents are
        another server's (external mode) this one cannot tell, and the sentence is left as it was.
        """
        if self.kb_external:
            return False
        return not (self.kb.available() and self.kb._corpus_says(name.lower()))

    async def _vm_detail(self, name: str, assumed: str = "") -> Optional[Dict[str, Any]]:
        """The detail page of one named VM from the vSphere SDK (vm_detail.py).

        None hands the sentence back to the REST route: no SDK, a failed
        read, or no VM by that name -- the REST route already says "no such
        object" in the words the earlier tests and the 159 runbook expect,
        and a name that is a host or a switch model ("7050SX2-72Q 전원
        사양") still reaches its own answer.

        Args:
            name: The VM name from `name` or the sentence.
            assumed: The note telling the user which remembered VM was used.

        Returns:
            {"status", "ok", "data": {"_format": "markdown", "table"},
            "headline", "resolved_name", "used", "note"}, plus "folded" when
            rows or columns were cut to fit, or None.
        """
        reader = getattr(self.vim, "collect_vm_detail", None) if self.vim is not None else None
        if reader is None or not VIM_AVAILABLE:
            return None
        try:
            detail = await reader(name)
        except Exception as exc:                       # noqa: BLE001
            log.info("vm detail: SDK read for %r failed (%s); REST route", name, exc)
            return None
        if not detail or not detail.get("found"):
            # Remembered for this call only: if nothing else answers the
            # sentence either, "no such VM" beats "not covered".
            self._vm_missing = name
            return None
        many = int(detail.get("found") or 1)

        def wrap(head: str, table: str, folded: List[str]) -> Dict[str, Any]:
            out: Dict[str, Any] = {
                "status": 200, "ok": True,
                "data": {"_format": "markdown", "table": table},
                "headline": head + ".",
                "resolved_name": detail.get("name") or name,
                "used": {"source": "vsphere-sdk", "query": "vm_detail"},
                # The 159 conversation's "Thin" was in no tool output: say
                # that this page is the whole of what is known.
                "note": ("Reply: `headline`, then `table` as-is. Add no field that is "
                         "not in it; '—' = not reported."),
            }
            if many > 1:
                # Two located, the rest counted: ten of them pushed the disk
                # table out of a 1,000 cap (A's review of #42).
                same = list(detail.get("same_name") or [])
                listed = "; ".join(same[:2]) + (f" 외 {len(same) - 2}대" if len(same) > 2 else "")
                out["headline"] = (f"{head}. 같은 이름의 VM 이 {many}대입니다"
                                   + (f" ({listed})" if listed else "")
                                   + f" — 그중 {detail.get('_moid')} 을 보여 줍니다.")
            if folded:
                # Said to the user, so a folded row never reads as "none".
                out["folded"] = "크기 제한으로 생략: " + ", ".join(folded)
            if assumed:
                out["assumed"] = assumed
            # What was folded is one question away; offer that question.
            who = out["resolved_name"]
            offers = []
            if any(f == "디스크 표" or (f.startswith("디스크") and "개만 표시" in f) for f in folded):
                offers.append(f"{who} 디스크 목록 보여줘")
            if any(f == "NIC 표" or (f.startswith("NIC") and "개만 표시" in f) for f in folded):
                offers.append(f"{who} 네트워크 어댑터 보여줘")
            if detail.get("gpus"):
                offers.append(f"{who} 의 vGPU 프로파일은?")
            if offers:
                out["next"] = offers[:2]
            return out

        # Room for the two follow-up suggestions _at_least_two adds after us;
        # without it they are dropped first and the turn has nowhere to go.
        cap = max(600, self.config.max_response_chars - 110)
        out = render_vm_detail(detail, cap, lambda r: wire_len(slim_result(copy.deepcopy(r))), wrap)
        self.turns.remember(out["resolved_name"], "/api/vcenter/vm", str(detail.get("_moid") or ""))
        self._page_last = (self.turns.session_key(), out["resolved_name"])
        return out

    async def _other_kind_named(self, name: str) -> Optional[Tuple[str, str]]:
        """(kind in Korean, a question that answers it) when a non-VM object
        has this exact name; None when none does or the SDK cannot say."""
        wanted = name.strip().lower()
        for kind, label, ask in (("Datastore", "데이터스토어", f"데이터스토어 {name} 용량 보여줘"),
                                 ("Network", "네트워크(포트그룹)", f"{name} 를 사용하는 VM 목록"),
                                 ("ClusterComputeResource", "클러스터", f"{name} 구성도"),
                                 ("HostSystem", "호스트", f"{name} 하드웨어 정보"),
                                 ("ResourcePool", "리소스 풀", f"리소스 풀 {name} 의 VM 목록")):
            try:
                table = await self.vim.collect_map(self.vim_type(kind), ["name"])
            except Exception:                           # noqa: BLE001
                continue
            if any(str(v.get("name", "")).strip().lower() == wanted for v in (table or {}).values()):
                return label, ask
        return None

    def _detail_follow_up(self, name: str, request: str) -> Tuple[str, str]:
        """The VM a nameless detail follow-up is about, and the note saying so.

        "이 VM 사양" / "그 VM 스펙": the object the latest named turn named
        (else the remembered VM). "더 자세한 … 포함해서", "VMX 버전은?": the
        VM of the page answered last turn, and only then -- after another
        named answer in between ("ks-llmtest4win 의 vGPU 프로파일은?") the
        older page is not what "더 자세한 사양" means (QA on #42).

        Returns:
            (vm, note), or ("", "") when the sentence is not such a follow-up.
        """
        key = self.turns.session_key()
        if key is None:
            return "", ""
        note = "직전에 다룬 {} 에 대한 질문으로 보고 답했습니다. 다른 대상이면 이름을 알려주세요."
        if (name and is_pointer(name)) or points_back(request):
            if not asks_vm_detail(request):
                return "", ""
            named = self._named_prev
            who = named[1] if named and named[0] == key else ""
            if not who or "." in who or re.match(r"esxi?\d", who.lower()):
                last = self.turns.recall()
                who = last.name if last is not None and last.collection == "/api/vcenter/vm" else ""
            return (who, note.format(who)) if who else ("", "")
        if name:
            return "", ""
        # Only a narrow VM attribute continues the page; bare 사양/스펙 after
        # it ("NSX Edge 사양", "H100 사양") is a document question (QA2).
        page = self._page_prev
        if page and page[0] == key and follows_page(request):
            return page[1], note.format(page[1])
        # The disk type of the remembered VM, whatever came between: the REST
        # disk list has no provisioning column (QA2 on #42).
        listed = bool(self._list_prev and self._list_prev[0] == key)
        if asks_disk_type(request) and not listed:
            last = self.turns.recall()
            if last is not None and last.collection == "/api/vcenter/vm":
                return last.name, note.format(last.name)
        return "", ""

    async def _hw_version_with_host(self, request: str) -> Optional[Dict[str, Any]]:
        """VMs on the lowest hardware version, with the host each runs on.

        Args:
            request: The user's sentence, handed to the hardware refine
                (it keeps the lowest version present, or the one named).

        Returns:
            A result with `data.table` (name, hardware_version, host) and a
            headline, or None when the SDK path is off or a sweep failed.
        """
        if self.vim is None or not VIM_AVAILABLE:
            return None
        hw_q = next((f for f in FLEET_QUERIES if f.key == "vm_hardware_version"), None)
        place_q = next((f for f in FLEET_QUERIES if f.key == "vm_placement"), None)
        if hw_q is None or place_q is None:
            return None
        try:
            hw = hw_q.shape(await self.vim.collect(hw_q.kind(), hw_q.properties))
            raw = await self.vim.collect(place_q.kind(), place_q.properties)
            table = await self.vim.collect_map(place_q.join_kind(),
                                               place_q.join_properties)
            placed = place_q.shape(raw, table)
        except Exception as exc:                       # noqa: BLE001
            log.info("hw-version+host: sweep failed (%s)", exc)
            return None
        total = len(hw)
        if hw_q.refine:
            hw = hw_q.refine(hw, request)
        hw = power_filter(hw, request)
        host_of = {str(r.get("name")): str(r.get("host") or "") for r in placed}
        rows = sorted(hw, key=lambda r: (str(r.get("hardware_version", "")),
                                         str(r.get("name", "")).lower()))
        lines = ["| name | hardware_version | host |", "|---|---|---|"]
        lines += [f"| {r.get('name')} | {r.get('hardware_version')} | "
                  f"{host_of.get(str(r.get('name')), '')} |" for r in rows]
        versions = sorted({str(r.get("hardware_version")) for r in rows})
        headline = (f"전체 {total}대 중 {len(rows)}대가 해당합니다"
                    + (f" (하드웨어 버전 {', '.join(versions)})." if versions else "."))
        out: Dict[str, Any] = {
            "status": 200, "ok": True,
            "data": {"_format": "markdown", "table": "\n".join(lines),
                     "_note": "paste `table` as-is."},
            "headline": headline,
            "matched": f"{len(rows)} of {total}",
            "used": {"source": "vsphere-sdk", "query": "vm_hardware_version+vm_placement"},
        }
        cap = self.config.max_response_chars
        shown = len(rows)
        while wire_len(out) > cap and len(lines) > 3:
            lines.pop()
            shown -= 1
            out["data"]["table"] = "\n".join(lines)
            out["data"]["_note"] = f"{shown} of {len(rows)} rows; paste `table` as-is."
        return out

    async def _snapshot_and_tools(self, request: str) -> Optional[Dict[str, Any]]:
        """VMs that have a snapshot AND match the Tools condition.

        Args:
            request: The user's sentence; its Tools words pick the Tools
                filter (없는/미설치 -> not installed, 안 도는 -> not running).

        Returns:
            A result with a `data.table` of name, tools_status and snapshot
            count, plus a headline; None when the SDK path is off or a
            sweep failed.
        """
        if self.vim is None or not VIM_AVAILABLE:
            return None
        snaps_q = next((f for f in FLEET_QUERIES if f.key == "vm_snapshots"), None)
        tools_q = next((f for f in FLEET_QUERIES if f.key == "vm_tools"), None)
        if snaps_q is None or tools_q is None:
            return None
        try:
            snaps = snaps_q.shape(await self.vim.collect(snaps_q.kind(),
                                                          snaps_q.properties))
            tools = tools_q.shape(await self.vim.collect(tools_q.kind(),
                                                          tools_q.properties))
        except Exception as exc:                       # noqa: BLE001
            log.info("snapshot+tools: sweep failed (%s); falling through", exc)
            return None
        per_vm: Dict[str, int] = {}
        for r in snaps:
            key = str(r.get("vm") or "")
            if key:
                per_vm[key] = per_vm.get(key, 0) + 1
        refined = tools_q.refine(tools, request) if tools_q.refine else tools
        if len(refined) == len(tools) and not re.search(
                r"tools.{0,4}(없|미설치|안|not)", request.lower()):
            refined = tools
        matched = [r for r in refined if str(r.get("name") or "") in per_vm]
        matched.sort(key=lambda r: str(r.get("name", "")).lower())
        headline = (f"스냅샷이 있고 Tools 조건에 맞는 VM {len(matched)}대 "
                    f"(전체 {len(tools)}대 중, 스냅샷 보유 {len(per_vm)}대).")
        note = "paste `table` as-is."
        shown_rows = matched
        if not matched and per_vm:
            # Nothing matched both conditions. A header-only table was all
            # the user saw (2026-10-12); show the snapshot holders with
            # their Tools status instead, so the "why 0" is on screen.
            holders = [r for r in tools if str(r.get("name") or "") in per_vm]
            holders.sort(key=lambda r: str(r.get("name", "")).lower())
            shown_rows = holders[:10]
            headline += " 스냅샷 보유 VM 의 Tools 상태는 아래 표."
            note = ("No VM matched both conditions. The table lists the VMs "
                    "that HAVE a snapshot with their Tools status, so the "
                    "reader sees why none matched. Paste `table` as-is.")
        lines = ["| name | tools_status | snapshots |", "|---|---|---|"]
        lines += [f"| {r.get('name')} | {r.get('tools_status')} | "
                  f"{per_vm.get(str(r.get('name')), 0)} |" for r in shown_rows]
        out: Dict[str, Any] = {
            "status": 200, "ok": True,
            "data": ({"_format": "markdown", "table": "\n".join(lines), "_note": note}
                     if shown_rows else []),
            "headline": headline,
            "matched": f"{len(matched)} of {len(tools)}",
            "used": {"source": "vsphere-sdk", "query": "vm_snapshots+vm_tools"},
        }
        cap = self.config.max_response_chars
        shown = len(shown_rows)
        while wire_len(out) > cap and len(lines) > 3 and isinstance(out["data"], dict):
            lines.pop()
            shown -= 1
            out["data"]["table"] = "\n".join(lines)
            out["data"]["_note"] = f"{shown} of {len(shown_rows)} rows; paste `table` as-is."
        return out

    async def _hosts_with_vm_counts(self, request: str) -> Optional[Dict[str, Any]]:
        """Every host with its ESXi version and how many VMs it runs.

        Args:
            request: The user's sentence (for the log only).

        Returns:
            A result with a `data.table` of host, version, build,
            connection state and VM count, and a headline; None when the
            SDK path is off or a sweep failed (the caller falls through).
        """
        if self.vim is None or not VIM_AVAILABLE:
            return None
        hosts_q = next((f for f in FLEET_QUERIES if f.key == "host_builds"), None)
        place_q = next((f for f in FLEET_QUERIES if f.key == "vm_placement"), None)
        if hosts_q is None or place_q is None:
            return None
        try:
            hosts = hosts_q.shape(await self.vim.collect(hosts_q.kind(),
                                                          hosts_q.properties))
            raw = await self.vim.collect(place_q.kind(), place_q.properties)
            table = await self.vim.collect_map(place_q.join_kind(),
                                               place_q.join_properties)
            placed = place_q.shape(raw, table)
        except Exception as exc:                       # noqa: BLE001
            log.info("hosts-with-counts: sweep failed (%s); falling through", exc)
            return None
        per_host: Dict[str, int] = {}
        for r in placed:
            key = str(r.get("host") or "")
            if key:
                per_host[key] = per_host.get(key, 0) + 1
        rows = []
        for h in sorted(hosts, key=lambda r: str(r.get("name", "")).lower()):
            rows.append({"name": h.get("name"), "version": h.get("version", ""),
                         "build": h.get("build", ""),
                         "state": h.get("connection_state", ""),
                         "vm_count": per_host.get(str(h.get("name") or ""), 0)})
        total_vms = sum(per_host.values())
        headline = (f"호스트 {len(rows)}대, VM {total_vms}대."
                    if rows else "호스트가 없습니다.")
        lines = ["| host | version | build | vm_count |", "|---|---|---|---|"]
        lines += [f"| {r['name']} | {r['version']} | {r['build']} | {r['vm_count']} |"
                  for r in rows]
        out: Dict[str, Any] = {
            "status": 200, "ok": True,
            "data": {"_format": "markdown", "table": "\n".join(lines),
                     "_note": "paste `table` as-is; it has the versions and the counts."},
            "headline": headline,
            "used": {"source": "vsphere-sdk", "query": "host_builds+vm_placement"},
        }
        cap = self.config.max_response_chars
        while wire_len(out) > cap and len(lines) > 3:
            lines.pop()
            out["data"]["table"] = "\n".join(lines)
            out["data"]["_note"] = (f"{len(lines) - 2} of {len(rows)} hosts; "
                                    "paste `table` as-is.")
        return out

    async def _power_count(self) -> Dict[str, Any]:
        """VM count by power state, from one VM-list read.

        Returns:
            A result with a Korean headline ("VM 122대: 켜짐 80, 꺼짐 42.")
            and a `data.table` of power states and counts.
        """
        vms_op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == "/api/vcenter/vm"
                       and not o.path_params()), None)
        if vms_op is None:
            return {"error": "no_match",
                    "detail": "this server does not expose the VM list."}
        listing = await self.invoke_api(vms_op.op_id, budget=PROFILE_READ_BUDGET)
        if not listing.get("ok"):
            return listing
        counts = summarize_vms(as_records(listing.get("data")) or [])
        states = counts.get("by_power_state") or {}
        ordered = sorted(states.items(), key=lambda kv: (-kv[1], kv[0]))
        detail = ", ".join(f"{_KO_POWER_WORDS.get(k, k)} {v}" for k, v in ordered)
        table = "\n".join(["| 전원 상태 | VM 수 |", "|---|---|"]
                          + [f"| {k} | {v} |" for k, v in ordered])
        return {"status": 200, "ok": True,
                "data": {"_format": "markdown", "table": table,
                         "_note": "paste `table` as-is."},
                "headline": f"VM {counts.get('total', 0)}대: {detail}.",
                "used": {"source": "vm-power-count", "op_id": vms_op.op_id}}

    async def _answer_both(self, halves: List[str], limit: int) -> Dict[str, Any]:
        """Answer two unrelated questions from one sentence, one result.

        Args:
            halves: The two clauses, in sentence order.
            limit: The row limit the caller had.

        Returns:
            One result whose `data.table` holds both tables under bold
            captions, with a `headline` naming both. Each half is answered
            with a copy of this service capped at half the response cap, so
            the two together still fit.
        """
        import copy
        import dataclasses
        cap = self.config.max_response_chars
        # Each half is answered at most of the cap: only its table travels,
        # not its envelope, and a half-cap answer lost rows to overhead
        # ("전체 10개 중 1개"). The joined tables are trimmed below if the
        # two together still do not fit.
        sub = copy.copy(self)
        sub.config = dataclasses.replace(self.config,
                                        max_response_chars=max(400, int(cap * 0.8)))
        blocks: List[Tuple[str, str, List[str]]] = []
        for half in halves:
            answer = slim_result(await sub.query(request=half, limit=min(limit, 8)))
            head = answer.get("headline") or ""
            data = answer.get("data")
            if isinstance(data, dict) and data.get("_format") == "markdown":
                body = str(data["table"])
            elif answer.get("table"):
                body = str(answer["table"])
            elif answer.get("error"):
                body = f"(답하지 못함: {answer.get('detail') or answer['error']})"
            else:
                body = "(표 없음)"
            blocks.append((half, head, body.split("\n")))

        def build() -> Dict[str, Any]:
            lines = []
            for half, head, table_lines in blocks:
                lines.append(f"**{half}**" + (f"  \n{head}" if head else "")
                             + "\n" + "\n".join(table_lines))
            return {
                "status": 200, "ok": True,
                "data": {"_format": "markdown", "table": "\n\n".join(lines),
                         "_note": "two answers; paste `table` as-is."},
                "headline": "두 질문을 각각 답합니다.",
                "used": {"source": "compound", "parts": halves},
            }

        result = build()
        # Over the cap: take a row off the longer table until it fits (a
        # table keeps its header and at least one row).
        while wire_len(result) > cap:
            longest = max(range(len(blocks)), key=lambda i: len(blocks[i][2]))
            if len(blocks[longest][2]) <= 3:
                break
            blocks[longest][2].pop()
            result = build()
        return result

    async def _compare_vms(self, request: str, names: List[str]) -> Dict[str, Any]:
        """Two or more VMs side by side, from one filtered list read.

        Args:
            request: The user's sentence (kept for the log).
            names: The VM names found in it, in sentence order.

        Returns:
            A result whose `data` is a markdown table with one column per
            VM and one row per fact the list carries (power_state,
            cpu_count, memory), plus a `headline`. Names the list did not
            know are said in `note`. {"error": "no_match"} when there is
            no VM list to read.
        """
        vms_op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == "/api/vcenter/vm"
                       and not o.path_params()), None)
        if vms_op is None:
            return {"error": "no_match",
                    "detail": "this server does not expose the VM list."}
        listing = await self.invoke_api(vms_op.op_id, query={"names": names},
                                        budget=PROFILE_READ_BUDGET)
        if not listing.get("ok"):
            return listing
        records = as_records(listing.get("data")) or []
        by_name = {str(r.get("name")): r for r in records if isinstance(r, dict)}
        found = [n for n in names if n in by_name]
        missing = [n for n in names if n not in by_name]
        if not found:
            return {"status": 200, "ok": True, "data": [],
                    "headline": f"{', '.join(names)}: 이 이름의 VM이 없습니다.",
                    "note": "None of the names matched a VM. Say so.",
                    "used": {"source": "vm-compare", "op_id": vms_op.op_id}}
        # The same shape as every VM list answer -- one row per VM, the
        # usual columns -- because that shape is the one the 4K model has
        # pasted a hundred times. A transposed table with the VM names as
        # column headers was answered with an error every time.
        columns = [c for c in ("name", "power_state", "cpu_count", "memory_GiB",
                               "memory_size_MiB")
                   if any(c in by_name[n] for n in found)]
        if "memory_GiB" in columns and "memory_size_MiB" in columns:
            columns.remove("memory_size_MiB")
        lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
        for n in found:
            lines.append("| " + " | ".join(
                "" if by_name[n].get(c) is None else str(by_name[n].get(c))
                for c in columns) + " |")
        table = "\n".join(lines)
        # The verdict is written here too. Asked to compare, a 4K model
        # reasons its way out of the window; given the sentence, it pastes.
        verdict = ""
        if len(found) == 2:
            a, b = found
            def size(n: str) -> Tuple[float, float]:
                r = by_name[n]
                return (float(r.get("cpu_count") or 0),
                        float(r.get("memory_GiB") or
                              (r.get("memory_size_MiB") or 0) / 1024))
            (ca, ma), (cb, mb) = size(a), size(b)
            if (ca, ma) != (cb, mb):
                bigger = a if (ca, ma) >= (cb, mb) else b
                verdict = (f" {bigger} 쪽이 더 크게 잡혀 있습니다 "
                           f"(CPU {int(max(ca, cb))} 대 {int(min(ca, cb))}, "
                           f"메모리 {max(ma, mb):g} 대 {min(ma, mb):g} GiB).")
            else:
                verdict = " 두 VM의 CPU와 메모리가 같습니다."
        out: Dict[str, Any] = {
            "status": 200, "ok": True,
            "data": {"_format": "markdown", "table": table,
                     "_note": f"all {len(found)} rows; paste `table` as-is."},
            "headline": f"{' 과 '.join(found)} 비교입니다.{verdict}",
            "used": {"source": "vm-compare", "op_id": vms_op.op_id},
        }
        if missing:
            out["note"] = (f"No VM named {', '.join(missing)}; the table has "
                           "the ones that exist. Say the missing name plainly. "
                           "Do not call the tool again.")
        return out

    async def _inventory_overview(self) -> Dict[str, Any]:
        """규모를 묻는 질문 하나를 여러 컬렉션을 읽어 한 표로 답한다.

        세는 방식은 정직하게 둔다. 목록을 읽어 길이를 세는 것이지 vCenter 가
        주는 집계가 아니다. 어떤 목록이 잘렸다면 센 값도 그만큼이므로 그
        사실을 함께 적는다.

        Returns:
            {"used", "status", "ok", "data", "note"}, where "data" carries
            the VM summary and a count for each of datacenters, clusters,
            hosts, datastores and networks. "note" names the lists that came
            back truncated, whose counts are then a floor rather than a
            total. Errors: {"error": "no_match", ...} when no collection
            could be read.
        """
        counts: Dict[str, Any] = {}
        partial: List[str] = []
        read: List[str] = []

        async def rows_of(path: str) -> Optional[List[Any]]:
            """Read one collection whole and return its rows.

            Reads at PROFILE_READ_BUDGET rather than the response cap, because a
            count taken from a cut list is wrong. Records the path in `read`, and
            in `partial` when the read still came back truncated.

            Args:
                path: the collection's full path, e.g. '/api/vcenter/vm'.

            Returns:
                The rows, [] when the collection holds none, or None when there
                is no parameter-free GET for that path or the read failed.
            """
            op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == path
                       and not o.path_params()
                       and not any(p.get("required") for p in o.query_params())),
                      None)
            if op is None:
                return None
            # 개수를 세려면 전부 받아야 한다. 여기서 자르면 센 값이 틀린다.
            result = await self.invoke_api(op.op_id, budget=PROFILE_READ_BUDGET)
            if not result.get("ok"):
                return None
            read.append(path)
            if result.get("truncated"):
                partial.append(path)
            records = as_records(result.get("data"))
            return records if records is not None else []

        vms = await rows_of("/api/vcenter/vm")
        if vms is not None:
            counts["vms"] = summarize_vms(vms)

        for label, path in COUNTED:
            rows = await rows_of(path)
            if rows is None:
                continue
            if label == "datastores":
                counts[label] = summarize_datastores(rows)
            else:
                counts[label] = len(rows)

        if not counts:
            return {"error": "no_match",
                    "detail": ("none of the inventory collections could be "
                               "read on this server.")}

        # The answer is written here: a headline and a finished table the
        # model pastes. Handed the nested counts alone, it pasted the VM
        # list from the previous turn under a made-up first line.
        headline, table = overview_table(counts)
        out: Dict[str, Any] = {
            "used": {"source": "inventory-overview", "read": read},
            "status": 200, "ok": True,
            "data": {"_format": "markdown", "table": table,
                     "_note": "paste `table` as-is; it is the whole answer."},
            "headline": headline,
            # The numbers behind the table, for a model with room to use
            # them; the lean tool drops this key (the table has them all).
            "counts": counts,
        }
        if partial:
            out["note"] = ("These lists came back truncated, so their counts "
                           "are a floor, not a total: " + ", ".join(partial)
                           + ". Say so rather than quoting them as exact.")
        else:
            out["note"] = ("Counted by reading each collection, not from a "
                           "vCenter aggregate. One tool call covers all of it.")
        return out

    async def _host_info(self, request: str, name: str, by_inventory: bool = False) -> Optional[Dict[str, Any]]:
        """The host table (host_info.py), or None -- with the gap remembered
        for query() -- when the SDK path is off or the read failed, so the
        REST host list still answers. Also None, without a gap, for a name
        that is not host-shaped and not in the list (an address, a VM).

        by_inventory: the name has no host's shape and the sentence is asking about a host
        (host_info.may_name_a_host). Then the table answers only when the inventory has that
        host; the SDK off or failing leaves the sentence to the routes below, with no gap said
        -- the name was never this route's."""
        if self.vim is None or not VIM_AVAILABLE:
            if not by_inventory:
                self._host_info_gap = host_info.SDK_GAP
            return None
        try:
            raw = await self.vim.collect_host_info()
        except Exception as exc:                       # noqa: BLE001
            log.info("host info: SDK read failed (%s); REST host list instead", exc)
            if not by_inventory:
                self._host_info_gap = host_info.SDK_GAP
            return None
        rows = host_info.shape(raw)
        envelope: Dict[str, Any] = {"ok": True, "status": 200,
                                    "used": {"source": "vsphere-sdk", "query": "host_info"}}
        if name:
            picked, full = host_info.pick(rows, name)
            if not picked and not host_info.host_shaped(name):
                # "192.168.120.13 호스트 정보" (a vmk IP), "10.0.0.5 정보": not a
                # host's name, so not "no such host" -- the next route answers.
                return None
            if not picked:
                return {"error": "not_found", "detail": f"no host named {name!r}",
                        "headline": f"'{name}' 이라는 이름의 호스트가 없습니다. 이름을 확인해 주세요.",
                        "next_step": "List the hosts to see the available names.",
                        "used": envelope["used"]}
            rows, name = picked, full
            envelope["resolved_name"] = full
            # Serial, BIOS, driver and sensors are the hardware table's: offered
            # first, not said in the headline (admin, 2026-10-21).
            envelope["next"] = [f"{host_info._short(full)} 하드웨어 정보 보여줘", f"{host_info._short(full)} 물리 연결"]
        else:
            busy = [r for r in rows if r["cpu_pct"] is not None]
            top = host_info._short(max(busy, key=lambda r: r["cpu_pct"])["host"] if busy
                                   else rows[0]["host"]) if rows else "esx01"
            envelope["next"] = [f"{top} 상세 정보", "물리 토폴로지 보여줘"]
        cap = int(self.config.max_response_chars)
        return host_info.answer(rows, name, envelope, lambda r: wire_len(slim_result(dict(r))) <= cap)

    async def _physical_topology(self, request: str, name: str) -> Optional[Dict[str, Any]]:
        """vmnic -> switch port with the reason a neighbour is missing (physical.py)."""
        used = {"source": "vsphere-sdk", "query": "physical_topology"}
        if self.vim is None or not VIM_AVAILABLE:
            # SDK-only data: no REST fallback exists, so say so instead of
            # drawing a picture from nothing.
            return {"error": "vim_unavailable", "used": used,
                    "headline": "물리 토폴로지(LLDP/CDP)는 vSphere SDK 경로로만 읽을 수 있는데, 이 서버에서 꺼져 있습니다.",
                    "note": "Reply with `headline` only. Do not draw or name any switch."}
        try:
            raw = await self.vim.collect_physical()
        except Exception as exc:                       # noqa: BLE001
            return {"error": "vim_request_failed", "detail": failure_text(exc, self.config.vc_user, self.config.vc_password), "used": used,
                    "headline": "물리 NIC·LLDP 정보를 읽지 못했습니다(vSphere SDK 조회 실패).",
                    "note": "Reply with `headline` only. Do not draw or name any switch."}
        target = name or name_in_sentence(request)
        envelope: Dict[str, Any] = {"ok": True, "status": 200, "used": used}
        hosts = sorted({str(r.get("host") or "") for r in raw or []})
        first = physical._short(hosts[0]) if hosts else "esx01"
        envelope["next"] = (["물리 토폴로지 보여줘", f"{physical._short(target)} 정보"] if target
                            else [f"{first} 물리 연결", f"{first} 정보"])
        cap = int(self.config.max_response_chars)
        mode = getattr(self.config, "topology_chart", "mermaid")
        return physical.answer(raw, target, envelope, lambda r: wire_len(slim_result(dict(r))) <= cap,
                               mode="off" if mode in (False, None, "", "off") else mode)

    async def _failed_migrations(self, request: str, name: str) -> Dict[str, Any]:
        """The migration tasks that ended in error in the window the sentence names (vmotion_tasks.py)."""
        from .vim_client import event_window
        used = {"source": "vsphere-sdk", "query": "failed_tasks(migration)"}
        if self.vim is None or not VIM_AVAILABLE or not hasattr(self.vim, "collect_failed_tasks"):
            return {"error": "vim_unavailable", "used": used,
                    "headline": "작업 이력은 vSphere SDK 경로로만 읽을 수 있는데, 이 서버에서 꺼져 있습니다.",
                    "note": "Reply with `headline` only. Do not say there were no failed migrations."}
        hours, _asked, window_note = event_window(request)
        hours, window_note = vmotion_tasks.window_for(request, hours, window_note)
        try:
            raw = await self.vim.collect_failed_tasks(hours)
        except Exception as exc:                       # noqa: BLE001
            return {"error": "vim_request_failed", "detail": failure_text(exc, self.config.vc_user, self.config.vc_password), "used": used,
                    "headline": "작업 이력을 읽지 못했습니다(vSphere SDK 조회 실패).",
                    "note": "Reply with `headline` only. Do not say there were no failed migrations."}
        # A name narrows the answer only when it is a VM (the record has no host or cluster): the inventory's VM
        # names say which, read only when a name came. Not read is "not confirmed", never "no such failure".
        asked = "" if name else (name_in_sentence(request) or "")
        known = None
        if vmotion_tasks.needs_inventory(raw, request, name, asked):
            # Only when a name is not a failed task's VM already, and never past a few seconds: the answer does not
            # wait on a large inventory to say what it already read.
            import asyncio
            try:
                table = await asyncio.wait_for(self.vim.collect_map(self.vim_type("VirtualMachine"), ["name"]), 8.0)
                known = [str(v.get("name") or "") for v in table.values()]
            except Exception:                              # noqa: BLE001
                known = None
        else:
            known = []
        out = vmotion_tasks.answer(raw, request, name, (hours, window_note), int(self.config.max_response_chars),
                                   known_vms=known, asked=asked)
        # What a "해결 방법 알려줘" after this answer is about: the error in the table, not the question's words.
        self._solution_about = str(out.pop("solution_about", "") or "")
        self._solution_fixed = str(out.pop("solution_fixed", "") or "")
        self._solution_why = str(out.pop("solution_why", "") or "")
        self._why_next = [str(n) for n in out.pop("solution_why_next", None) or []]
        return out

    def _kb_budget(self) -> int:
        """The cap for a document answer.

        A document answer is one passage of prose; it has no rows to shed
        and reads badly cut. VC_KB_RESPONSE_CHARS lets it run past the
        inventory cap when the model window allows.
        """
        return int(getattr(self.config, "kb_response_chars", 0)
                   or self.config.max_response_chars)

    def _account(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """대화에 쌓인 양을 재고, 넘어서면 한 번만 알려준다.

        플랫폼은 매 턴 세션 전체를 다시 실어 보낸다. 한 턴이 캡 안에 들어와도
        열 턴이 쌓이면 무거워지고, 어느 지점을 넘으면 턴이 통째로 죽는다.
        데모 도중에 죽는 것보다 미리 말해 주는 편이 낫다.

        Args:
            result: the result about to be returned; modified in place.

        Returns:
            The same dict, with "session_note" added -- once per conversation
            -- when the session has passed the configured character or turn
            limit.
        """
        # The answers that leave query() before its last block ("왜 공간이 부족해?",
        # a named datastore's VMs) come through here: decorate_table is idempotent
        # ("3426 GB" is no longer a bare number), so an answer that meets both is
        # decorated once (159, 2026-10-26 21:44).
        if isinstance(result, dict):
            self._decorate_tables(result)
        limit = self.config.session_warn_chars
        turn_limit = self.config.session_warn_turns
        if not limit and not turn_limit:
            return result
        if getattr(self.config, "lean_tools", False):
            # The 4K deployment: PAIS renews the session every turn, so with
            # global memory the counter never resets, and after a few
            # questions every answer carried "대화가 길어졌습니다" -- 300
            # characters that pushed fitted answers over the cap. The demo
            # rule (one question per session) is in the instructions.
            return result
        total = self.turns.account(wire_len(result))
        turns = self.turns.turns_so_far()
        heavy = bool(limit) and total > limit
        long_run = bool(turn_limit) and turns >= turn_limit
        if ((heavy or long_run)
                and not self.turns.said_before("session_full")):
            # 0 은 "턴 수로는 경고하지 않음" 이지 "한 세션에 하나" 가 아니다.
            if turn_limit == 1:
                # 한 세션에 질문 하나로 운영할 때. 사용자가 빨간 오류를 만나기
                # 전에, 답이 나온 자리에서 미리 안내하는 것이 목적이다. 그
                # 오류 배너는 플랫폼 것이라 우리가 바꿀 수 없다.
                result["session_note"] = (
                    "Finish answering, then add exactly this line: 이어서 "
                    "물으실 내용이 있으면 위의 NEW SESSION 을 눌러 새 대화에서 "
                    "시작해 주세요. 같은 대화에서 이어 물으면 응답이 실패할 수 "
                    "있습니다.")
            else:
                result["session_note"] = (
                    f"This conversation is {turns} turns and {total} characters "
                    "of tool output deep. The platform resends the whole session "
                    "every turn, and past roughly this point turns start failing "
                    "outright. Finish answering, then add one line: 대화가 "
                    "길어졌습니다. 다음 주제는 새 세션에서 여쭤보시면 더 "
                    "안정적입니다.")
        return result

    async def _merge_fleet(self, also, rows: List[Dict[str, Any]],
                           request: str):
        """두 번째 전수 조회를 VM 이름으로 이어붙인다. 못 하면 None.

        Args:
            also: the second fleet query to run and join.
            rows: the first query's rows, already shaped.
            request: the sentence, passed to the second query's refine step.

        Returns:
            The merged rows -- the second query's fields fill gaps in `rows`
            -- or None when the second sweep failed. When the second list is
            itself filtered, only names present in both survive.
        """
        try:
            raw = await self.vim.collect(also.kind(), also.properties)
            joined = (await self.vim.collect_map(also.join_kind(),
                                                 also.join_properties)
                      if also.join_kind_name else None)
        except Exception:                              # noqa: BLE001
            # 두 번째 조회는 덤이다. 실패했다고 첫 번째 답까지 버리지 않는다.
            return None
        extra = also.shape(raw, joined) if joined is not None else also.shape(raw)
        total = len(extra)
        if also.refine:
            extra = also.refine(extra, request)
        table = {r.get("name"): r for r in extra if r.get("name")}
        # 두 번째 조회가 이미 걸러진 목록이면(스냅샷처럼 "있는 것만" 담기거나,
        # 문장이 조건을 걸었으면) 양쪽을 다 만족하는 것만 남긴다.
        both_must_hold = len(extra) < total or also.absent_means_none
        out = []
        for row in rows:
            other = table.get(row.get("name"))
            if other is None:
                if both_must_hold:
                    continue
                out.append(row)
                continue
            merged = dict(row)
            for key, value in other.items():
                if key not in merged or merged.get(key) in ("", None, []):
                    merged[key] = value
            out.append(merged)
        return out

    async def _vms_on_named_thing(self, name: str, request: str, select: str,
                                  sort: str, top: int, limit: int,
                                  kinds=(("Network", "vm_network"),
                                         ("Datastore", "vm_datastore"))):
        """The VMs on a port group or datastore the sentence names.

        Tried only after the name was found in no collection. The lookup is
        one SDK name sweep each; the fleet's own refine keeps the rows for
        the named thing because the name is in the sentence.

        Args:
            name: The name lifted from the sentence.
            request: The user's sentence.
            select, sort, top, limit: Passed through to the fleet query.
            kinds: (vim type, fleet key) pairs to try, in order.

        Returns:
            The fleet result, or None when nothing by that name exists or
            the SDK path is off.
        """
        if not name or self.vim is None or not VIM_AVAILABLE:
            return None
        wanted = name.strip().lower()
        for kind, key in kinds:
            try:
                # The pyVmomi type, not its name: the fake accepts either, the
                # real SDK raised on the string and the except below turned
                # every datastore name into "no host named" (159, 2026-10-26
                # 18:45, after the offline tests were green).
                table = await self.vim.collect_map(self.vim_type(kind), ["name"])
            except Exception:                          # noqa: BLE001
                return None
            names = {str(v.get("name") or "").lower() for v in table.values()}
            if wanted not in names:
                continue
            fleet = next((q for q in FLEET_QUERIES if q.key == key), None)
            if fleet is None:
                return None
            out = await self._fleet_query(fleet, request, select, sort, top,
                                          limit=limit)
            if out.get("error"):
                return None
            out["resolved_name"] = name
            return out
        return None

    def _keep_space_subject(self, name: str, from_list: bool = False) -> None:
        """Remember the datastore this answer was about, for a later question."""
        key = self._turn_key()
        self._space_subject = (key, name, from_list, time.time()) if key is not None and name else None

    def _take_space_subject(self) -> Optional[Tuple[str, bool]]:
        """The datastore the last datastore answer was about.

        Kept for turn_memory_ttl (the chart's 10 minutes) rather than one
        question: on 159 the operator went list -> KB "no more space" ->
        "왜 공간이 부족해?", and a one-question memory made the third turn ask
        which datastore. The TTL, not the read, bounds it; each datastore
        answer replaces it.
        """
        held = self._space_subject
        if held is None or held[0] != self._turn_key() \
                or time.time() - held[3] > float(self.config.turn_memory_ttl):
            self._space_subject = None
            return None
        return held[1], held[2]

    async def _datastore_space_users(self, request: str, name: str,
                                     subject: Optional[Tuple[str, bool]],
                                     top: int) -> Optional[Dict[str, Any]]:
        """The VMs using the most space on one datastore, largest first.

        "왜 공간이 부족해?" after the datastore list, "sc-nfs01-ds 에서 가장
        공간을 많이 차지하는 VM은?": the datastore is the one named, else the one
        the previous answer was about (the fullest, after a list), else the
        person is asked which. Space per VM is what it uses ON THAT
        datastore (VirtualMachine.storage.perDatastoreUsage); when this
        vCenter does not return that, the VM's whole committed space is used
        and the headline says so.

        Args:
            request: The user's sentence.
            name: The name the model passed, if any.
            subject: (datastore name, came from a list) from the previous
                answer, or None.
            top: Rows the person asked for; 0 for the default.

        Returns:
            The answer, a one-line question when no datastore can be told,
            or None to leave the sentence to the other routes (no SDK, or a
            VM-wide wording with no datastore in sight).
        """
        if self.vim is None or not VIM_AVAILABLE:
            return None
        used_tag = {"source": "vsphere-sdk", "query": "datastore_space_users"}
        try:
            stores = await self.vim.collect_map(self.vim_type("Datastore"), ["name", "summary.type"])
        except Exception:                              # noqa: BLE001
            return None
        by_name = {str(v.get("name") or "").lower(): (moid, str(v.get("name") or ""))
                   for moid, v in stores.items() if v.get("name")}
        target, assumed = "", ""
        for candidate in (name, name_in_sentence(request)):
            if candidate and candidate.strip().lower() in by_name:
                target = by_name[candidate.strip().lower()][1]
                break
        kind_word = _DS_KIND_WORD.search(request or "")
        # The kind word comes before the remembered datastore: with global turn memory, "vsan 데이터스토어"
        # right after an sc-nfs01-ds answer was answered with sc-nfs01-ds (159 11-02 14:23).
        if not target and kind_word and not (name or name_in_sentence(request)):
            # "vsan 데이터스토어에 연결된 VM들의 디스크 사용량" (159 11-02 13:50): the kind names the
            # datastore when there is exactly one of that kind; several are listed to choose from.
            want = _DS_KIND_OF[kind_word.group(1).lower()]
            same = [str(v.get("name") or "") for v in stores.values()
                    if v.get("name") and str(v.get("summary.type") or "").lower().startswith(want)]
            if len(same) == 1:
                target = same[0]
                assumed = f"{kind_word.group(1)} 데이터스토어가 {target} 하나라 그 기준입니다."
            elif same:
                return {"ok": True, "status": 200, "data": [], "used": used_tag,
                        "headline": f"{kind_word.group(1)} 데이터스토어가 {len(same)}개입니다: {', '.join(sorted(same))}. "
                                    "어느 것인지 이름으로 물어봐 주세요.",
                        "note": "Reply with `headline` only.",
                        "next": [f"{sorted(same)[0]} 사용률이 높은 이유", "데이터스토어 목록 보여줘"]}
        if not target and subject and subject[0].lower() in by_name:
            target = by_name[subject[0].lower()][1]
            if subject[1]:
                assumed = f"직전 목록에서 사용률이 가장 높은 {target} 기준입니다."
        if not target:
            if name or name_in_sentence(request):
                # A name that is no datastore keeps today's answer: "no host
                # named", the VM's own, whatever its route says.
                return None
            glued = re.sub(r"\s+", "", (request or "").lower())
            if _VM_WORD.search(request or "") and not re.search(r"데이터스토어|datastore", glued):
                # "공간 제일 많이 쓰는 VM top 5" with no datastore in sight is
                # a fleet-wide VM question; its own route answers it.
                return None
            return {"ok": True, "status": 200, "data": [], "used": used_tag,
                    "headline": "어느 데이터스토어인지 알려 주세요. 예: \"<데이터스토어 이름> 에서 공간을 "
                                "가장 많이 차지하는 VM\" 또는 먼저 \"데이터스토어 목록 보여줘\".",
                    "note": "Reply with `headline` only.",
                    "next": ["데이터스토어 목록 보여줘"]}
        moid = by_name[target.lower()][0]

        # The datastore's own figures, from the REST list (bytes).
        op = next((o for o in self.index.operations.values()
                   if o.method == "get" and o.full_path == "/api/vcenter/datastore"
                   and not o.path_params()), None)
        record: Dict[str, Any] = {}
        if op is not None:
            listed = await self.invoke_api(op.op_id, query={"names": [target]}, strict=False,
                                           budget=PROFILE_READ_BUDGET)
            for r in (as_records(listed.get("data")) or []):
                if isinstance(r, dict) and same_object_name(str(r.get("name") or ""), target):
                    record = r
                    break

        per_ds = True
        props = ["name", "runtime.powerState", "datastore", "storage.perDatastoreUsage",
                 "summary.storage.committed", "summary.storage.uncommitted"]
        try:
            raw = await self.vim.collect(self.vim_type("VirtualMachine"), props)
        except Exception as exc:                       # noqa: BLE001
            if getattr(exc, "name", "") != "storage.perDatastoreUsage":
                return None
            raw = await self.vim.collect(self.vim_type("VirtualMachine"),
                                         [p for p in props if p != "storage.perDatastoreUsage"])
        gib = float(1024 ** 3)
        rows: List[Dict[str, Any]] = []
        for vm in raw or []:
            refs = vm.get("datastore") or []
            refs = refs if isinstance(refs, (list, tuple)) else [refs]
            on_it = any(getattr(r, "_moId", None) == moid for r in refs)
            usage = vm.get("storage.perDatastoreUsage")
            entry = None
            if isinstance(usage, (list, tuple)):
                entry = next((u for u in usage
                              if getattr(getattr(u, "datastore", None), "_moId", None) == moid), None)
            if entry is not None:
                used = float(getattr(entry, "committed", 0) or 0)
                spare = float(getattr(entry, "uncommitted", 0) or 0)
            elif on_it and not isinstance(usage, (list, tuple)):
                per_ds = False
                used = float(vm.get("summary.storage.committed") or 0)
                spare = float(vm.get("summary.storage.uncommitted") or 0)
            else:
                continue
            rows.append({"vm": vm.get("name"), "used_GB": gb_figure(used / gib),
                         "provisioned_GB": gb_figure((used + spare) / gib),
                         "power_state": str(vm.get("runtime.powerState") or ""), "_used": used})
        rows.sort(key=lambda r: (-r["_used"], str(r["vm"]).lower()))
        vm_total = sum(r["_used"] for r in rows)

        cap, free = record.get("capacity"), record.get("free_space")
        lines = []
        if isinstance(cap, (int, float)) and isinstance(free, (int, float)) and cap:
            ds_used = max(cap - free, 0)
            lines.append(f"{target}: 전체 {gb_figure(cap / gib)} GB 중 {gb_figure(ds_used / gib)} GB 사용"
                         f"({round(ds_used / cap * 100, 1)}%), 남은 {gb_figure(free / gib)} GB.")
        else:
            ds_used = 0
            lines.append(f"{target}:")
        other = "VM 에 속하지 않는 파일(ISO, 로그, 고아 VMDK 등)이나 파일 시스템 오버헤드"
        if assumed:
            lines.insert(0, assumed)
        if not rows:
            lines.append("이 데이터스토어에 디스크를 둔 VM 이 없습니다.")
            if ds_used:
                lines.append(f"사용 중인 공간은 {other}입니다.")
            out = {"ok": True, "status": 200, "data": [], "used": used_tag,
                   "resolved_name": target, "headline": " ".join(lines),
                   "note": "Reply with `headline` only."}
            self._keep_space_subject(target)
            return out
        want = int(top) if top else 10
        table_rows = [{k: v for k, v in r.items() if k != "_used"} for r in rows[:want]]
        basis = ("이 데이터스토어에서 쓰는 공간 기준" if per_ds
                 else "VM 전체 디스크 기준(이 vCenter 는 데이터스토어별 사용량을 주지 않음)")
        cols = ["vm", "used_GB", "provisioned_GB", "power_state"]

        def build(n: int) -> Dict[str, Any]:
            share = (round(sum(r["_used"] for r in rows[:n]) / ds_used * 100, 1) if ds_used else None)
            if share is not None and share > 100:
                # VM figures and the datastore's own disagree (vCenter
                # refreshes them at different times): over 100% is not said.
                share = None
            said = lines + [f"VM {len(rows)}대 중 상위 {n}대({basis})"
                            + (f"가 사용 공간의 {share}% 를 차지합니다." if share is not None else "입니다.")]
            if per_ds and ds_used and ds_used > vm_total:
                said.append(f"VM 합계 {gb_figure(vm_total / gib)} GB 외 "
                            f"{gb_figure((ds_used - vm_total) / gib)} GB 는 {other}입니다.")
            body = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            body += ["| " + " | ".join(str(r.get(c, "")) for c in cols) + " |" for r in table_rows[:n]]
            top_vm = str(table_rows[0]["vm"]) if table_rows else ""
            if not _chip_reads_back(top_vm):
                top_vm = ""
            return {"ok": True, "status": 200, "used": used_tag, "resolved_name": target,
                    "headline": " ".join(said),
                    "data": {"_format": "markdown", "columns": cols, "table": "\n".join(body)},
                    "note": ("Paste `table` under the headline. Files that belong to no VM "
                             "are not listed one by one; the headline gives their total."),
                    # Where a demo goes next (rehearsal 2026-10-30): the biggest VM, then the datastore.
                    # "VM" is said: "261018-esx09-vcf911-esx-02a 상세 사양" was read as a host (the name holds
                    # esx09) and answered "no host by that name" (159, 11-11, admin).
                    "next": ([f"{top_vm} VM 상세 사양 보여줘", f"{top_vm} VM 토폴로지 보여줘"] if top_vm else [])
                            + [f"{target} 에 있는 VM 목록 보여줘", f"{target} 사용률 추이 보여줘"]}

        cap_chars = int(self.config.max_response_chars)
        n = len(table_rows)
        result = build(n)
        while n > 1 and wire_len(slim_result(dict(result))) > cap_chars:
            n -= 1
            result = build(n)
        self._keep_space_subject(target)
        return result

    # The vm_datastore sweep's columns, for checking a sort against them
    # before the sweep runs.
    _VM_DATASTORE_COLUMNS = {"name": "", "datastores": [], "power_state": "", "provisioned_GB": 0.0}

    async def _datastore_vms_answer(self, name: str, request: str, select: str, sort: str,
                                    top: int, limit: int, why: str) -> Optional[Dict[str, Any]]:
        """_vms_on_datastore_named as the four exits that return it use it: the
        accounted answer when a datastore has exactly that name, else None.

        Args:
            why: The log line for the exit taken, with one %r for the name --
                the four exits differ only in that line and in when they fire.
        """
        via = await self._vms_on_datastore_named(name, request, select, sort, top, limit)
        if via is None:
            return None
        log.info(why + ": VMs on it", name)
        return self._account(via)

    async def _vms_on_datastore_named(self, name: str, request: str, select: str,
                                            sort: str, top: int, limit: int):
        """The VMs on the datastore the sentence names, by its exact name.

        Called where the answer would otherwise be a "no host named" miss (an
        esx-shaped datastore name) or the whole REST VM list (any other
        datastore name), so every answer it gives replaces one of those.

        Args:
            name: The name lifted from the sentence.
            request: The user's sentence.
            select, sort, top, limit: As query() got them.

        Returns:
            The datastore's VM list (or an empty answer saying it has none),
            or None when no datastore has exactly that name.
        """
        # The datastore column says the same name on every row; the space
        # column is what a 4K answer needs to keep (at 1000 chars the table
        # kept the datastore and dropped provisioned_GB).
        if not select:
            select = "name,power_state,provisioned_GB"
        # "가장 공간을 많이 차지하는 VM": infer_sort_top reads no superlative
        # there (words sit between 가장 and 많이), and "용량을 가장 많이 쓰는"
        # gives a key no column of this sweep matches -- inventory order
        # went out uncut. provisioned_GB is the only space column it has.
        by_space = False
        if _ASKS_MOST_SPACE.search(request or ""):
            usable, _ = (resolve_sort_key([dict(self._VM_DATASTORE_COLUMNS)], sort)
                         if sort else (None, []))
            if not usable:
                sort = "provisioned_GB desc"
            by_space = (usable or sort).split()[0] == "provisioned_GB"
        via = await self._vms_on_named_thing(name, request, select, sort, top, limit,
                                             kinds=(("Datastore", "vm_datastore"),))
        if via is None:
            return None
        # The sweep's refine keeps every VM when no row names the datastore,
        # so an empty datastore would come back as the whole fleet.
        placement = await self._vms_by_datastore()
        if placement is None:
            return None
        if not any(same_object_name(store, name) for store in placement):
            return {"status": 200, "ok": True, "data": [], "resolved_name": name,
                    "headline": f"데이터스토어 {name} 에 올라간 VM 이 없습니다.",
                    "note": "Reply with `headline` only.",
                    "used": {"source": "vsphere-sdk", "query": "vm_datastore"}}
        if via.get("ok"):
            self._keep_space_subject(name)
        if by_space and via.get("ok"):
            head = str(via.get("headline") or korean_headline(via) or "").rstrip()
            via["headline"] = (head + " 할당 용량(provisioned_GB: VM 디스크 전체 기준, "
                               "이 데이터스토어 몫만이 아님) 큰 순입니다.").strip()
        return via

    async def _collect_tolerant(self, fleet, request: str = ""):
        """Sweep the fleet's properties, dropping one this vCenter lacks.

        A property path that exists on a newer (or subclass) type comes back
        as vmodl.query.InvalidProperty naming the path. One retry without it
        beats a dead question: the row just loses that column.

        Args:
            fleet: The query whose kind and properties to sweep.
            request: The sentence, handed to a method that reads it (the
                event window of the login sweep).

        Returns:
            The raw rows.
        """
        if getattr(fleet, "method", ""):
            if getattr(fleet, "method_takes_request", False):
                return await getattr(self.vim, fleet.method)(request=request)
            return await getattr(self.vim, fleet.method)()
        properties = list(fleet.properties)
        for _ in range(2):
            try:
                return await self.vim.collect(fleet.kind(), properties)
            except Exception as exc:                   # noqa: BLE001
                bad = getattr(exc, "name", "") if type(exc).__name__ == "InvalidProperty" else ""
                if bad and bad in properties and len(properties) > 1:
                    log.warning("fleet %s: vCenter has no property %r; retrying without it",
                                fleet.key, bad)
                    properties.remove(bad)
                    continue
                raise
        return await self.vim.collect(fleet.kind(), properties)

    # #830 K-29 (#624): "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘" answered every host's VMkernel table -- the cluster
    # word was kept as a filter word (the host sweep's own rule) and nothing filtered by it. The table narrows only for a
    # sentence that is wholly an allowed shape (review R839, round 2): one word that IS the name of exactly one cluster the
    # hosts sit in, and every other word a VMkernel word, a service, a column word or an asking word. A list of set-aside
    # words read the ones it lacked backwards ("ks-mgmt-cl01 외의 호스트" gave that cluster only, R839-1), and a name read
    # anywhere took common words for a cluster named "Cluster"/"vsan"/"Management" (R839-2): a name with no digit, dash,
    # dot or underscore counts only right beside the word 클러스터/cluster. Anything else keeps main's whole table.
    # 허용 꼴만 좁힌다: 클러스터 이름 하나 + VMkernel·서비스·열·묻는 낱말뿐. 흔한 낱말 꼴의 이름은 "클러스터" 바로 옆일 때만.
    _CLUSTER_WORD_TAIL = re.compile(r"(?:의|에서|에|은|는|이|가|을|를|만|에는|에서는|의\s*)$")
    _CLUSTER_WORD = re.compile(r"클러스터(?:의|에서|에|은|는|만|에서는|에는)?|cluster", re.I)
    _VMK_SCOPE_WORD = re.compile(
        r"(?:vmk\d*|vmkernel|vmknic|어댑터|adapters?|nics?|vMotion|vsan|management|관리|provisioning|replication|ft|nsx|tep|"
        r"mtu|ip|ipv4|ipv6|주소|서브넷|subnet|마스크|mask|prefix|게이트웨이|gateway|설정|구성|값|목록|list|표|"
        r"호스트|hosts?|별|호스트별|서비스|services?|포트그룹|portgroups?|"
        r"보여줘|보여주세요|보여|줘|좀|알려줘|알려주세요|알려줄래|확인해줘|확인|조회해줘|조회|뭐야|어때|맞아|맞는지|있어|있나요|포트그룹별|"
        r"show|me|the|of|in|for|on|what|is|are|and|이랑|랑|과|와|그리고|및|의|에서|에|은|는|만|에서는|에는|"
        r"(?:vmk\d*|vmkernel|어댑터|mtu|ip|호스트|서비스|설정|값|목록|주소|서브넷)(?:의|은|는|이|가|을|를|만|들|별)?)",
        re.I)

    async def _vmk_cluster_scope(self, fleet: Any, request: str) -> Optional[Tuple[str, set]]:
        if self.vim is None:
            return None
        words = [w.strip("'\"`()[]?.!,") for w in re.split(r"[\s,]+", request or "")]
        words = [w for w in words if w]
        if not words:
            return None
        try:
            hosts = await self.vim.collect_map(fleet.kind(), ["name", "parent"])
        except Exception as exc:                       # noqa: BLE001
            log.info("host_vmk: cluster map failed (%s)", exc)
            return None
        by_cluster: Dict[str, set] = {}
        labels: Dict[str, str] = {}
        for h in (hosts or {}).values():
            cluster = str((h or {}).get("_cluster") or "")
            if cluster:
                by_cluster.setdefault(cluster.lower(), set()).add(str(h.get("name") or ""))
                labels.setdefault(cluster.lower(), cluster)
        said, rest = set(), []
        for i, word in enumerate(words):
            hit = ""
            for w in (word, self._CLUSTER_WORD_TAIL.sub("", word)):
                if w and w.lower() in by_cluster:
                    hit = w.lower()
                    break
            if hit:
                # Beside means the cluster word right after the name ("Management 클러스터", "vsan cluster") or the English
                # word right before it ("cluster vsan"): "vSAN 클러스터 management vmk" said vSAN's cluster, not Management's
                # (review R839r2-2). A cluster's name the shape does not take keeps main's table -- left among the other
                # words it passed as "management"/"cluster" and narrowed "Management 와 wld-cl01 vmk MTU" to one (R839r2-1).
                beside = (i + 1 < len(words) and self._CLUSTER_WORD.fullmatch(words[i + 1])) or \
                    (i > 0 and words[i - 1].lower() == "cluster")
                if not (re.search(r"[\d\-._]", hit) or beside):
                    return None
                said.add(hit)
                continue
            rest.append(word)
        if len(said) != 1:
            return None
        if not all(self._CLUSTER_WORD.fullmatch(w) or self._VMK_SCOPE_WORD.fullmatch(w) for w in rest):
            return None
        key = next(iter(said))
        return labels[key], by_cluster[key]

    async def _datastore_without_paths(self, name: str, rows: List[Dict[str, Any]]) -> str:
        """What to say of a name the storage path table has no row for when it is a datastore of this vCenter, "" when
        it is not one (or the datastores could not be read).

        The table lists SCSI devices and the VMFS datastores on them. A vSAN, NFS or vVols datastore is not there, and
        "이름을 확인해 주세요" told the operator the name was wrong -- of the first datastore anyone names on a VCF
        (Q774r4-3)."""
        try:
            stores = await self.vim.collect_map(self.vim_type("Datastore"), ["name", "summary.type"])
        except Exception as exc:                               # noqa: BLE001 - not confirmed: the plain not_found
            log.info("storage paths: the datastores were not read (%s)", type(exc).__name__)
            return ""
        hit = next((v for v in stores.values() if same_object_name(str(v.get("name") or ""), name.strip().lower())), None)
        if hit is None:
            return ""
        kind = str(hit.get("summary.type") or "").strip()
        said = {"vsan": "vSAN", "vsand": "vSAN", "vvol": "vVols", "nfs": "NFS", "nfs41": "NFS 4.1",
                "vmfs": "VMFS"}.get(kind.lower(), kind)
        if kind and kind.lower() != "vmfs":
            return (f"'{hit.get('name')}' 은 이 vCenter 의 {said} 데이터스토어입니다 — 스토리지 경로 표는 SCSI 장치와 그 위의 "
                    "VMFS 데이터스토어만 담아 이 데이터스토어의 줄이 없습니다(이름이 틀린 것이 아님).")
        unread = sorted({str(r.get("host") or "").split(".")[0] for r in rows
                         if str(r.get("status") or "").startswith(PATH_UNREAD)})
        why = (f"읽지 못한 호스트 {len(unread)}대({', '.join(unread)})의 장치일 수 있습니다" if unread
               else "이 데이터스토어를 받치는 장치를 어느 호스트에서도 찾지 못했습니다")
        return (f"'{hit.get('name')}' 은 이 vCenter 의 {said + ' ' if said else ''}데이터스토어이지만 스토리지 경로 표에 줄이 "
                f"없습니다 — {why}(이름이 틀린 것이 아님).")

    async def _fleet_query(self, fleet, request: str, select: str,
                           sort: str, top: int, name: str = "",
                           limit: int = 0, also=None,
                           page_offset: int = 0, host: str = "",
                           skip: Tuple[str, ...] = ()) -> Dict[str, Any]:
        """전수 속성 질의 하나를 vSphere SDK 로 처리한다.

        Args:
            fleet: the query to run -- which type to sweep, which properties
                to read, how to shape and refine them.
            request: the sentence, used to refine the rows and to decide
                whether a summary was asked for.
            select: comma-separated columns to keep.
            sort: column to order by before anything is cut.
            top: keep only the first N rows.
            name: keep only the row for this object.
            limit: cap the rows when `top` was not given.
            also: a second fleet query to join on VM name.

        Returns:
            {"status", "ok", "data", "used"}, plus "note", "summary",
            "matched" (how many of how many), "showing", "joined",
            "sort_not_applied", "resolved_name", "refine_hint", "truncated"
            and "session_note" where they apply. Errors:
            {"error": "vim_unavailable" | "vim_request_failed" | "not_found",
            ...}.
        """
        if not VIM_AVAILABLE:
            # 가장 흔한 실패다. 아래 generic except 로 흘려보내면
            # "vim_request_failed" 라는, 원인을 감추는 메시지가 나간다.
            return {"error": "vim_unavailable",
                    "detail": ("pyVmomi is not installed on this server: "
                               "/opt/vcenter-mcp/venv/bin/pip install pyvmomi, "
                               "then restart the service. To turn this path off "
                               "instead, set VC_ENABLE_VIM=false."),
                    "note": ("This question needs the vSphere SDK path. Tell the "
                             "user it is not available on this server rather "
                             "than trying another tool.")}
        try:
            raw = await self._collect_tolerant(fleet, request)
            joined = (await self.vim.collect_map(fleet.join_kind(),
                                                 fleet.join_properties)
                      if fleet.join_kind_name else None)
        except VimUnavailable as exc:
            return {"error": "vim_unavailable", "detail": scrub_text(exc, self.config.vc_user, self.config.vc_password),
                    "note": ("This question needs the vSphere SDK path. Tell the "
                             "user it is not enabled on this server rather than "
                             "trying another tool.")}
        except Exception as exc:                       # noqa: BLE001
            return {"error": "vim_request_failed",
                    "detail": failure_text(exc, self.config.vc_user, self.config.vc_password)}

        rows = fleet.shape(raw, joined) if joined is not None else fleet.shape(raw)
        peers_all: Optional[List[Dict[str, Any]]] = None
        total = len(rows)
        if host and not name:
            # The VMs on one host: rows that carry a host column are kept
            # by it; when the sweep has no host column the filter is
            # dropped and the whole list goes out, as before.
            wanted_host = host.strip().lower()
            if rows and any("host" in r for r in rows):
                on_host = [r for r in rows if same_object_name(str(r.get("host") or ""), wanted_host)]
                if not on_host:
                    known = sorted({str(r.get("host") or "") for r in rows if r.get("host")})
                    if not any(same_object_name(h, wanted_host) for h in known):
                        return {"error": "not_found",
                                "detail": f"no host named {host!r}",
                                "headline": f"'{host}' 이라는 이름의 호스트가 없습니다. 이름을 확인해 주세요.",
                                "next_step": "List the hosts to see the available names."}
                rows = on_host
                fulls = {str(r.get("host") or "") for r in rows}
                name_for_headline = next(iter(fulls)) if len(fulls) == 1 else host
                if skip:
                    # The folded box of a chart: the VMs drawn by name
                    # above it are left out, so the list is the N of "VM ×N".
                    rows = [r for r in rows
                            if not any(same_object_name(str(r.get("name") or ""), d) for d in skip)]
                total = len(rows)
                log.info("fleet %s narrowed to host %r: %d rows%s", fleet.key, name_for_headline, len(rows),
                         f" ({len(skip)} drawn on the chart left out)" if skip else "")
            else:
                host = ""
        if (name and fleet.key == "host_storage_paths" and storage_paths_named(rows, name)
                and not any(same_object_name(str(r.get("host") or ""), name.strip().lower()) for r in rows)):
            # The name is a datastore's or a device's, not a host's: its rows on every host (Q774-5).
            rows, name = storage_paths_named(rows, name), ""
            total = len(rows)
        if name:
            # 이름이 주어졌으면 그 한 대의 이야기다. REST 에 대응하는 엔드포인트가
            # 없어서 여기까지 온 질문이므로, 전수 결과에서 그 줄만 남긴다.
            wanted = name.strip().lower()
            picked = [r for r in rows
                      if same_object_name(r.get("name") or r.get("vm")
                                          or r.get("host") or "", wanted)]
            if not picked:
                # 스냅샷처럼 "있는 것만" 담기는 조회에서는, 그 VM 이 없다는 것이
                # 곧 스냅샷이 없다는 뜻이다. 이것을 not_found 로 돌려주면 모델은
                # 이름이 틀렸다고 답한다. 실제로는 답이 "없음" 이다.
                # ...provided the VM exists at all. The sweep read every VM
                # before shaping, so the raw rows say: "bvx-testvm01 스냅샷
                # 있어?" on a lab without that VM answered "스냅샷이 없습니다"
                # (BACKLOG #97, 2026-10-19).
                named_rows = [r for r in (raw or []) if isinstance(r, dict) and r.get("name")]
                exists = (not named_rows        # a sweep that does not list names: trust it
                          or any(same_object_name(str(r.get("name")), wanted) for r in named_rows))
                if fleet.absent_means_none and exists:
                    what = {"vm_snapshots": "스냅샷"}.get(fleet.key, "해당 항목")
                    return {"status": 200, "ok": True, "data": [],
                            "resolved_name": name,
                            "headline": f"{name}에는 {what}이 없습니다.",
                            "note": fleet.absent_note or
                                    f"{name} has none of these.",
                            "used": {"source": "vsphere-sdk",
                                     "query": fleet.key}}
                what = "host" if fleet.kind_name == "HostSystem" else "VM"
                if fleet.key == "host_storage_paths":
                    backed = await self._datastore_without_paths(name, rows)
                    if backed:
                        return {"status": 200, "ok": True, "data": [], "resolved_name": name, "headline": backed,
                                "note": "Reply with `headline` only: the datastore exists, and the storage path "
                                        "table has no row for it. Do not say the name is wrong.",
                                "next": ["데이터스토어 목록 보여줘", "스토리지 경로 상태 보여줘"],
                                "used": {"source": "vsphere-sdk", "query": fleet.key}}
                    # The table narrows by host, datastore or device: say all three were looked for.
                    return {"error": "not_found", "detail": f"no host, datastore or device named {name!r}",
                            "headline": f"'{name}' 이라는 이름의 호스트·데이터스토어·장치가 스토리지 경로 표에 없습니다. "
                                        "이름을 확인해 주세요.",
                            "next_step": "Ask \"스토리지 경로 상태 보여줘\" to see the names."}
                return {"error": "not_found",
                        "detail": f"no {what} named {name!r}",
                        "next_step": f"List the {what}s to see the available names."}
            peers_all = rows                         # the other hosts, for the vmk comparison
            rows = picked
            if fleet.kind_name == "HostSystem":
                fulls = {str(r.get("host") or r.get("name") or "") for r in picked}
                if len(fulls) == 1 and next(iter(fulls)).lower() != wanted:
                    name = next(iter(fulls))        # "esx09" -> FQDN
        vmk_cluster, vmk_members = "", set()
        if fleet.key == "host_vmk" and not name and isinstance(rows, list) and rows:
            scoped = await self._vmk_cluster_scope(fleet, request)
            if scoped is not None:
                vmk_cluster, vmk_members = scoped
        universe = rows                          # before the refine: the Tools counts are of every VM
        if fleet.refine:
            before_refine = rows
            # The cluster's own name is not a service word for the refine: "nsx-edge-cl01 vmk MTU" kept its TEP adapters
            # only and "ks-vsan-cl01 vmk MTU" its vSAN ones, under "<cluster> 클러스터의 호스트 N대" (review R839r2-3).
            rows = fleet.refine(rows, re.sub(re.escape(vmk_cluster), " ", request, flags=re.I) if vmk_cluster else request)
            if fleet.key == "login_failures" and not rows:
                # Zero events is an answer, not an empty table: say the window
                # and, for one account, that others' events were there (sweep F).
                return {"ok": True, "status": 200, "data": [],
                        "headline": login_headline(raw, before_refine, rows, request),
                        "note": "Reply with `headline` only. " + fleet.note,
                        "used": {"source": "vsphere-sdk", "query": fleet.key}}
            if fleet.key == "vsan_fault_domains" and ASKS_POLICY_VMS.search(request or ""):
                # "FTT 1 정책 VM 목록": which VM carries which policy is the PBM
                # API's; the fault-domain table would answer a different question (QA F13).
                return {"ok": True, "status": 200, "data": [],
                        "headline": ("VM 별 스토리지 정책은 PBM(스토리지 정책) API 가 들고 있어 이 서버는 읽지 않습니다. "
                                     "클러스터의 폴트 도메인 수로 정책 가능 여부만 봅니다: \"vSAN 폴트 도메인 구성 보여줘\"."),
                        "note": "Reply with `headline` only. Do not list VMs.",
                        "used": {"source": "vsphere-sdk", "query": fleet.key}}
            if fleet.key == "vsan_cmmds" and not before_refine:
                # No host with vSAN on (or none this vCenter returned): no CMMDS to read -- not "0 of 0".
                return {"ok": True, "status": 200, "data": [],
                        "headline": "이 vCenter 에는 vSAN 을 쓰는 호스트가 없어 CMMDS 역할(마스터·백업·에이전트)이 없습니다.",
                        "note": "Reply with `headline` only.",
                        "used": {"source": "vsphere-sdk", "query": fleet.key}}
            if fleet.key == "vsan_cmmds" and not rows and before_refine and not cmmds_cluster_in_request(request) \
                    and cmmds_host_in_request(request):
                known = sorted({str(r.get("cluster") or "") for r in before_refine if r.get("cluster")})
                return {"ok": True, "status": 200, "data": [],
                        "headline": f"'{cmmds_host_in_request(request)}' 라는 vSAN 호스트가 없습니다. "
                                    f"vSAN 클러스터: {', '.join(known) if known else '없음'}.",
                        "note": "Reply with `headline` only.",
                        "used": {"source": "vsphere-sdk", "query": fleet.key}}
            if fleet.key in ("vsan_fault_domains", "vsan_cmmds") and not rows and before_refine:
                # "ks-mgmt-cl01 폴트 도메인" on a vCenter without that cluster: say
                # which there are, instead of every cluster's table as the answer.
                known = sorted({str(r.get("cluster") or "") for r in before_refine if r.get("cluster")})
                return {"ok": True, "status": 200, "data": [],
                        "headline": f"'{cmmds_cluster_in_request(request) if fleet.key == 'vsan_cmmds' else cluster_name_in_request(request)}'"
                                    f" 이라는 클러스터가 없습니다. vSAN 클러스터: {', '.join(known) if known else '없음'}.",
                        "note": "Reply with `headline` only.",
                        "used": {"source": "vsphere-sdk", "query": fleet.key}}
            if fleet.key == "host_builds":
                # The vCenter row is not a host: leaving it out for "호스트 버전" is
                # not a narrowing ("전체 5대 중 4대"), so the total does not count it.
                total -= (sum(1 for r in before_refine if is_vcenter_row(r))
                          - sum(1 for r in rows if is_vcenter_row(r)))
            dev = re.search(r"(?<![a-z0-9])vmk(\d+)(?!\d)", (request or "").lower())
            if fleet.key == "host_vmk" and not rows and dev and isinstance(before_refine, list):
                # "esx11 vmk5 서브넷": say so, with the adapters there are
                # (QA on #36: every adapter came back in silence).
                have = sorted({str(r.get("vmk", "")) for r in before_refine if r.get("vmk")},
                              key=lambda v: int(re.sub(r"\D", "", v) or 0))
                where = f"{name} 에" if name else "어느 호스트에도"
                return {"ok": True, "status": 200, "data": [],
                        "headline": f"{where} vmk{dev.group(1)} 가 없습니다."
                                    + (f" 있는 VMkernel 어댑터: {', '.join(have)}." if have else ""),
                        "note": "Reply with `headline` only.",
                        "used": {"source": "vsphere-sdk", "query": fleet.key},
                        **({"resolved_name": name} if name else {})}
        if vmk_cluster and isinstance(rows, list):
            # After the refine (review R839-3): narrowing first left the vmk-number and service filters an empty hand
            # they had never met -- "어느 호스트에도 vmk10 가 없습니다" of a vCenter that has it, and a TEP question answered
            # with every adapter by the service fallback. A service the whole fleet does not have is main's table.
            if vmk_service_fell_back(rows, re.sub(re.escape(vmk_cluster), " ", request, flags=re.I)):
                vmk_cluster = ""
            else:
                rows = [r for r in rows if str(r.get("host") or "") in vmk_members]
        # "꺼진 VM 중 실사용 용량이 가장 큰 5개": the power word is a filter
        # on any sweep whose rows carry power_state, not only the Tools one
        # -- the five largest came back all powered on.
        before_power = len(rows)
        rows = power_filter(rows, request)
        if len(rows) != before_power:
            rows = without_constant_power(rows, request, int(self.config.max_response_chars))
        matched = len(rows)
        # The follow-ups of the device the storage path table marks, read from the whole matched set.
        path_next = storage_path_chips(rows) if fleet.key == "host_storage_paths" and isinstance(rows, list) else []
        # The physical-layer first line reads the full matched set, before
        # paging and compaction change the rows' shape.
        physical_line = physical_headline(fleet.key, rows, name, request,
                                          peers=peers_all, universe=universe)
        if vmk_cluster and physical_line:
            physical_line = f"{vmk_cluster} 클러스터의 {physical_line}"
        elif vmk_cluster:
            physical_line = f"{vmk_cluster} 클러스터의 호스트에는 이 질문에 맞는 VMkernel 어댑터가 없습니다."
        if fleet.key == "host_builds" and isinstance(getattr(self, "_eos_hosts", None), list) and isinstance(rows, list):
            # "지원 종료된 ESXi 호스트 있어?" (#830 K-13): every host of the matched set, before paging cuts the table.
            self._eos_hosts[:] = [(str(r.get("name") or ""), str(r.get("version") or ""))
                                  for r in rows if isinstance(r, dict) and not is_vcenter_row(r)]
        if fleet.key == "host_storage_paths" and isinstance(rows, list) and rows:
            # As long as this cap leaves room for: thirty hosts' line alone passed a cap of 1000.
            physical_line = storage_path_headline(
                rows, name, request, room=storage_path_room(int(self.config.max_response_chars)))
        # 이름 검색 안내는 한 번만, 그리고 이어보기 페이지에서는 쪽 위치를 덮지 않는다.
        # 2쪽부터 "6~10번째" 자리를 가리고 매 턴 같은 문장이 반복됐다(QA 2026-11-03, N5).
        # CLAUDE.md: 반복 안내는 said_before() 로 한 번만.
        # The name-search hint is said once and never covers the page position.
        # The name-search first line is not decided here: the answer's columns are not all there yet --
        # `_merge_fleet` joins the second query's columns (resource_pool and the like) below, enrich_rows adds
        # free_pct, the thresholds filter -- and "could not filter by X" must read the columns the answer shows
        # (159 h, 2026-11-03). Decided below, after those (`name_search_unanswered`, #240).
        if fleet.key == "login_failures":
            physical_line = login_headline(raw, universe, rows, request)
        pnic_next: List[str] = []
        uptime_next: List[str] = []
        uptime_lines: List[str] = []
        uptime_main = ""
        if fleet.key == "host_pnics" and isinstance(rows, list) and rows:
            # Its own first line, with the minutes the counts cover -- those are on the collector's rows. As long as
            # this cap leaves room for, and the follow-ups of the NIC it marks.
            physical_line = pnic_health.headline(
                rows, name, request, pnic_health.window_of(raw),
                room=pnic_health.room_for_headline(int(self.config.max_response_chars)))
            pnic_next = pnic_health.chips(rows, request)
        if fleet.key == "host_vmk" and isinstance(rows, list) and not name:
            # The rows the first line names go first when the table will be
            # cut: at 2400 the 14-row table lost esx11's row while the first
            # line pointed at it (QA on #36). Same rows, same cap, same
            # order on every page, so "나머지" continues it.
            faults = vmk_fault_rows(rows)
            cut_likely = (bool(limit) and len(rows) > int(limit)) or \
                wire_len(rows) + 400 > int(self.config.max_response_chars)
            if faults and cut_likely:
                rows = ([r for r in rows if (r.get("host"), r.get("vmk")) in faults]
                        + [r for r in rows if (r.get("host"), r.get("vmk")) not in faults])
        # The vmk fault marks (❗) go on after the sort, the page and the cut below -- read the raw
        # values here, while every adapter is still in the list (QA round 2 F1: marked before the sort,
        # "❗9000" read as 0 and "MTU 가 가장 큰 것" answered esx08 1500).
        vmk_among = (peers_all if name else list(rows)) if fleet.key == "host_vmk" and isinstance(rows, list) else None

        # 두 번째 조회를 이름으로 이어붙인다. 모델이 나머지 반쪽을 얻으러 한 번
        # 더 부르지 않아도 되게 하는 것이 목적이다.
        joined_with = ""
        if also is not None and not name:
            merged = await self._merge_fleet(also, rows, request)
            if merged is not None:
                rows, joined_with = merged, also.key
                matched = len(rows)

        # "리소스 풀별로 VM이 어떻게 나뉘어 있어" is a breakdown, not a list
        # of 188 VMs. Only queries that HAVE a summary are affected; a
        # per-VM query ("VM별 디스크") has none and stays a list.
        wants_summary = bool(re.search(
            r"요약|summary|몇\s*(개|대|건)|개수|count|통계|별로|분포|나뉘|나누|"
            r"(?:vm|대|개)\s*수|breakdown|distribution|grouped?\s+by|per\s",
            request, re.IGNORECASE))
        # The login and fault-domain first lines are the summary already; the
        # generic "전체 N대가 …에 나뉘어" counted events as 대 (sweep F).
        summary = (fleet.summary(rows) if (wants_summary and fleet.summary
                                           and fleet.key not in ("login_failures", "vsan_fault_domains", "vsan_cmmds"))
                   else None)

        rows = enrich_rows(rows)
        # "여유 20% 미만" -- the line is in the sentence; keep only the rows
        # under it, and let `matched` carry how many that was.
        filter_note = ""
        columns_now = list(rows[0]) if rows and isinstance(rows[0], dict) else []
        for spec in (infer_threshold(request),
                     infer_numeric_threshold(request, columns_now)):
            if spec and isinstance(rows, list) and rows:
                rows, note = apply_threshold(rows, spec)
                if note:
                    filter_note = "; ".join(x for x in (filter_note, note) if x)
                    matched = len(rows)
        unfiltered_tail = ""
        if fleet.key == "vm_name_search":
            # The columns exist only here: `_merge_fleet` joined the second query's (resource_pool comes from
            # that join; enrich_rows adds free_pct only), and the thresholds filtered by them. Decided earlier, "리소스풀에 포함된 VM 보여줘"
            # went out with the resource_pool column AND "거르지 못했습니다" (159 h, 2026-11-03). A threshold
            # that fired did filter the list.
            # The verdict as data, at the same point as the headline (#240): the tail and the once-key below
            # read it, not the headline's Korean.
            unanswered = [] if filter_note else name_search_unanswered(rows, request)
            physical_line = "" if filter_note else name_search_headline(rows, request)
            if physical_line:
                if page_offset:
                    # 쪽을 넘긴 답은 그 자리에 쪽 위치가 온다(N5). 다만 거르지 못한 목록이면 그 사실을 짧은 꼬리로
                    # 남긴다 -- 2쪽은 앞 턴 문장 없이 혼자 읽힌다(Use session Off, #241 b).
                    # A later page keeps the page position, and says in a short tail that the list is unfiltered.
                    if unanswered:
                        unfiltered_tail = f" ({' · '.join(unanswered)} 로 거르지 않은 목록입니다.)"
                    physical_line = ""
                else:
                    # 안내("… 처럼 다시 물어봐 주세요")는 대화에 한 번이면 되지만, 무엇을 걸러
                    # 주지 못했는지는 그 질문의 사실이므로 문장별로 센다(159 g, #241 a).
                    once = unfiltered_once_key(request) if unanswered else "name_search_hint"
                    if self.turns.said_before(once):
                        physical_line = ""
        # 정렬을 못 했는데 상위 몇 개만 잘라 보내면, 아무 다섯 줄이 "가장 큰
        # 다섯" 이 된다. 못 했으면 못 했다고 말하고 자르지 않는다.
        sort_note = ""
        if sort:
            usable, columns = resolve_sort_key(rows, sort)
            if not usable:
                guessed, _ = infer_sort_top(request, "", top)
                if guessed:
                    usable, columns = resolve_sort_key(rows, guessed)
            if usable:
                before_sort = rows
                rows = sort_rows(rows, usable)
                if fleet.key == "vm_uptime" and isinstance(rows, list) and not (name and len(rows) == 1):
                    # The first line was read from the sentence's order (uptime_order); the model's sort may
                    # put another VM first. Say what the table shows, not what the sentence asked (#764 K-51):
                    # the line stays as it was when the first VM is the same.
                    on = [r for r in rows if isinstance(r, dict) and r.get("power_state") == "poweredOn" and r.get("powered_on")]
                    label = _uptime_table_label(on) if on else ""
                    if (not page_offset and label in ("가장 최근 켜진 VM ", "가장 오래 켜진 VM ")
                            and uptime_first(rows) != uptime_first(before_sort)):
                        # Rebuilt only on the first page and only when the table's first VM is the newest or the
                        # oldest powered on -- a fact of the whole list. "표의 첫 켜진 VM" named page 1's VM over pages
                        # 3 and 4, and a VM no row of page 1 showed when powered-off rows led it (review R845r2-P1-1,
                        # P2-1); there main's line, true of the list, stays.
                        uptime_main = physical_line
                        physical_line = vm_uptime_headline(rows, name, request, universe, by_table=True)
                        uptime_lines = [physical_line,
                                        vm_uptime_headline(rows, name, request, universe, by_table=True, say_order=False)]
                    if not page_offset:
                        # The direction chips on the first page; later pages keep the generic ones (R845r2-P3). No chip that
                        # is the question itself, "가장" aside ("가장 오래 켜진 VM 순으로 보여줘").
                        asked = re.sub(r"[\s?.!~]+|요$|가장", "", request or "")
                        uptime_next = [q for q in UPTIME_ORDER_CHIPS if asked != re.sub(r"\s+", "", q)]
            else:
                sort_note = (f"Could not order by {sort!r}: these rows have no "
                             f"such column. Columns: {', '.join(columns[:8])}. "
                             "The rows below are in inventory order, so do not "
                             "call them the top or bottom of anything.")
                top = 0

        # Pages have to agree with each other. Inventory order is whatever the
        # property collector felt like, so without an explicit sort the rows
        # go by name -- then "나머지" really is the rows after the ones shown.
        if not sort and isinstance(rows, list):
            if fleet.order is not None:
                rows = fleet.order(rows)
            elif fleet.key == "vm_created":
                # Creation dates read newest first ("최신 VM 5개"); still a
                # fixed order, so paging agrees with itself.
                rows = sorted(rows, key=lambda r: (r.get("age_days") is None,
                                                   r.get("age_days") or 0,
                                                   str(r.get("name", "")).lower()))
            else:
                rows = sorted(rows, key=lambda r: str(r.get("name", "")).lower())
        if page_offset and isinstance(rows, list):
            rows = rows[page_offset:]

        # 요약을 물었으면 집계가 답이다. 전체 목록을 함께 실어 보내면 플랫폼 한계를
        # 넘고, 정작 물어본 숫자는 잘려 나간다. 예시 몇 줄만 남긴다.
        sampled = False
        showing = ""
        # 요약을 물었으면 집계가 답이다. select 가 붙었다는 이유로 전체 목록을
        # 함께 실어 보내고 있었다. "각 호스트별 VM 수를 요약해서" 에 모델이
        # select 를 붙여 보내자 집계와 20행이 같이 나가 응답이 두 배가 됐다.
        # 열을 골랐다는 것은 어떤 열을 보고 싶다는 뜻이지 전부 달라는 뜻이 아니다.
        if summary is not None and not top:
            rows = rows[:5]
            sampled = True
        elif top:
            # "5개" is the page size; the total stays in `showing` so the
            # headline can say "전체 122대 중 5대".
            if len(rows) > int(top):
                showing = f"{max(1, int(top))} of {len(rows) + page_offset}"
            rows = rows[:max(1, int(top))]
        elif limit and len(rows) > limit:
            # 전수 조회는 인벤토리 전체를 돌려준다. REST 쪽은 limit 을 지키는데
            # 여기만 무시하고 있었다. 수백 대짜리 환경에서 이 한 줄이 없으면
            # 응답이 플랫폼 한계를 그냥 넘어간다.
            showing = f"{limit} of {len(rows) + page_offset}"
            rows = rows[:limit]

        if vmk_among is not None and isinstance(rows, list) and rows:
            # The out-of-line cell carries ❗ in the table (admin, 10-29: the MTU that is alone at 1500,
            # the /30 among /24s); after the first line, the fault-first order, the sort and the cut.
            rows = vmk_mark_faults(rows, vmk_among)

        asked_columns: List[str] = []
        if fleet.key == "host_vmk":
            # The model sent select="mtu" for "VMkernel 어댑터 MTU 보여줘" and
            # the table came out host · vmk · mtu (157, 2026-10-20); the MTU
            # means nothing without the port group, the services on the vmk
            # and the vDS MTU beside it. A few rows per host: every column stays.
            select = ""
        if select:
            # guestOS, hostName, ipAddress -> guest_os, hostname, ip. The
            # invented spellings are what a 4K model sends; the intent is
            # clear, and these columns are the ones that must survive a fit.
            select = snap_select(rows, select) or ""
            asked_columns = [c.strip() for c in select.split(",") if c.strip()]
            # The row's identity always rides along: `select="model,serial"`
            # gave four serials with no host name next to them (2026-10-16).
            first = rows[0] if rows and isinstance(rows[0], dict) else {}
            key_col = next((c for c in ("name", "host", "vm") if c in first), "")
            if key_col and asked_columns and key_col not in asked_columns:
                asked_columns.insert(0, key_col)
                select = ",".join(asked_columns)
        if select:
            rows = project(rows, select)
        else:
            rows = drop_empty_columns(rows)
        if self.config.compact_lists:
            rows = compact_rows(rows)

        # 다음 턴의 "정렬해서 20개만" 이 이 조회를 이어받는다. The row count
        # for paging is filled in below, once the size fit has had its say.
        self.turns.remember_fleet(fleet.key)
        self.turns.remember_fleet_request(
            request, {"sort": sort, "select": select, "top": int(top or 0),
                      "also": getattr(also, "key", "") if also is not None else "",
                      "skip": list(skip)})

        table_hint = display_hint(len(rows) if isinstance(rows, list) else 0)
        extras: Dict[str, Any] = {
            "used": {"source": "vsphere-sdk",
                     "query": f"{fleet.key}+{joined_with}" if joined_with
                              else fleet.key}}
        if joined_with:
            extras["joined"] = (
                f"Two sweeps joined on VM name: {fleet.key} and {joined_with}. "
                "A VM whose name differs between them is not merged.")
        if table_hint:
            extras["display_hint"] = table_hint
        if sort_note:
            extras["sort_not_applied"] = sort_note
        # 이 조회가 무엇인지 설명하는 문장은 대화당 한 번이면 된다. 매 턴 다시
        # 실어 보내면 세션만 무거워지고, 무거워진 세션이 답을 잘라먹는다.
        # The lean tool has no room for it at all: 150 characters of "what
        # this query is" cost the datastores column of a five-row answer.
        if (not getattr(self.config, "lean_tools", False)
                and not self.turns.said_before(f"note:{fleet.key}")):
            extras["note"] = fleet.note
        if name:
            extras["resolved_name"] = name
        elif host:
            extras["resolved_name"] = name_for_headline
            extras["host"] = name_for_headline
        if summary is not None:
            extras["summary"] = summary
        if sampled:
            extras["note"] = (
                "Totals are in 'summary'. 'data' holds a few example rows only. "
                "Answer from the summary; ask the user before listing everything.")
            headline, table = summary_table(summary, matched, total)
            if table:
                # The breakdown IS the answer. Written as a table here, the
                # model pastes it; as a nested dict it listed the sample
                # rows and called them the breakdown.
                extras["headline"] = headline
                extras["table"] = table
                if getattr(self.config, "lean_tools", False):
                    extras.pop("summary", None)
                    extras["note"] = "paste `table` as-is; it is the whole answer."
                    rows = []
        if matched != total and not (name and physical_line):
            # "8 of 34" over a named host's uplinks reads as a shortfall and
            # the model led with it instead of the headline (2026-10-16).
            extras["matched"] = f"{matched} of {total}"
        if "headline" not in extras and physical_line:
            extras["headline"] = physical_line
            # 157: Gemma rewrote the vmk headline as "마스크는 255.255.255.0
            # (/24) 입니다" -- with the F5 /30 that drops the sentence that
            # names the fault. Only when there is one (#25 follow-up).
            if fleet.key == "host_vmk" and re.search(r"다름:|갈림:|다른 MTU:|vDS MTU 보다 큰", physical_line):
                extras["note"] = ("Start with `headline` word for word -- it names the adapter that differs "
                                  "from the other hosts (the fault to fix). Then the table.")
        if filter_note:
            extras["filter"] = filter_note
        if showing:
            extras["showing"] = showing
            if not self.turns.said_before("fleet_refine_hint"):
                extras["refine_hint"] = (
                    "Say how many you want, or narrow the question, rather "
                    "than asking for the rest.")

        def assemble(data, was_truncated):
            """Build the fleet result around the possibly shrunk rows.

            Args:
                data: the rows after truncation.
                was_truncated: whether the rows had to be cut.

            Returns:
                The extras dict plus {"status", "ok", "data"}, and "truncated"
                with a hint when rows were cut.
            """
            out = dict(extras)
            out.update({"status": 200, "ok": True, "data": data})
            if was_truncated:
                out["truncated"] = True
            shown = page_offset + row_count(data)
            if page_offset and row_count(data):
                out["page"] = f"{page_offset + 1}-{shown} of {matched}"
            # Same rule as the REST path: offer the rest when this page came
            # up short of what was asked, or when there is no N and the
            # list goes on. Measured here, with the answer, not added after.
            wanted = min(matched, page_offset + int(top)) if top else matched
            if not sampled and wanted > shown:
                out["more"] = (f"{wanted - shown} more rows; ask "
                               "\"나머지 보여줘\" for the next page.")
            return out

        # A fleet list is rows first: "which VMs" wants every VM that
        # matched, and the column the question is about, before anything
        # else the sweep happened to collect.
        columns = rows.get("columns", []) if isinstance(rows, dict) else (
            list(rows[0]) if rows and isinstance(rows[0], dict) else [])
        cap = int(self.config.max_response_chars)
        preferred = asked_columns or columns_asked_for(request, columns)
        if fleet.key == "host_vmk":
            # Every column (see the select reset above), in the order they
            # should survive a cut: the mask column made the cap shed ip and
            # mtu first and keep switch (#25 follow-up).
            first = (["host", "vmk", "ip", "mask", "portgroup", "mtu"]
                     if _ASKS_SUBNET.search(request or "")
                     else ["host", "vmk", "portgroup", "mtu", "ip", "vds_mtu", "services"])
            preferred = [c for c in first if c in columns] + [c for c in columns if c not in first]
        elif not asked_columns and (fleet.key in _SWEEP_FIRST_COLUMNS
                                    if fleet.key != "vm_tools" else (_TOOLS_VERSION_ASK.search(request or "")
                                                                         or low_tools_sentence(request))):
            # The sweep tables (2026-11-02): under the 1000-character cap the fit
            # kept connection_state and dropped version and build -- the two
            # columns the question is about. The order a cut must respect.
            first = _SWEEP_FIRST_COLUMNS[fleet.key]
            preferred = [c for c in first if c in columns] + [c for c in columns if c not in first]

        # Adapters and uplinks are counted, not hosts: "나머지 15대" read as
        # fifteen hosts (QA on #25). Events and fault domains are 건/개.
        # 클러스터·분산 스위치·분산 포트그룹도 대가 아니라 개다 -- 159 에서 포트그룹 33개 중
        # 15개를 보이고 "나머지 14대는" 이라고 나갔다(2026-11-03).
        # Clusters, distributed switches and port groups are 개, not 대 (159: "나머지 14대").
        unit = ("개" if fleet.key in ("host_vmk", "host_uplinks", "vsan_fault_domains",
                                      "clusters", "dvs_list", "dvportgroup_list", "host_storage_paths")
                else "건" if fleet.key == "login_failures" else "대")
        if fleet.key == "host_pnics":
            unit = "개"                          # vmnics are counted, like uplinks

        def finish(budget: Optional[int]) -> Tuple[Dict[str, Any], int]:
            result = self._fit(rows, assemble, budget=budget, prefer_rows=True,
                               preferred=preferred, as_table=True)
            if fleet.key == "host_pnics" and not pnic_health.keeps_the_nic(suggest.columns_of(result.get("data"))):
                # Room for host and status alone: the status cell says which vmnic.
                result = self._fit(pnic_health.with_nic_in_status(rows), assemble, budget=budget, prefer_rows=True,
                                   preferred=preferred, as_table=True)
            # SDK 전수 조회 답에도 이어 물을 것을 붙인다. REST 경로만 붙이고
            # 있어서 Tools 상태·스냅샷 목록에는 제안이 없었다.
            self._offer_next(request, result, cap)
            if pnic_next:
                suggest.own_next(result, pnic_next, cap, wire_len)
            if uptime_next:
                # In place of the generic follow-ups, not in front of them: two more lines cost the table a row (R845-P1).
                suggest.own_next(result, uptime_next, cap, wire_len)
            if unfiltered_tail:
                result["headline"] = (str(result.get("headline") or korean_headline(result) or "").rstrip()
                                      + unfiltered_tail)
            if host and not name and not sampled:
                # The list is one host's: say so first, or "전체 47대" reads as
                # the whole inventory (2026-10-20).
                line = str(result.get("headline") or korean_headline(result) or "")
                what = f"접힌 VM {total}대 (구성도에 그린 {len(skip)}대 제외)" if skip else f"VM {total}대"
                result["headline"] = (f"{name_for_headline} 의 {what} — " + line.replace("전체 ", "", 1)
                                      if line else f"{name_for_headline} 의 {what}.")
            if path_next:
                suggest.own_next(result, path_next, cap, wire_len)
            delivered = page_offset + row_count(result.get("data"))
            # The counts the reader sees must agree with the table: `showing`
            # was set from `limit` before the fit dropped rows ("showing 15 of
            # 24" over 14 rows, 157), and the table note counted only the rows
            # it was handed ("17 of 20" against "17 of 32", QA on #25).
            if result.get("showing") and not top:
                result["showing"] = f"{delivered} of {matched}"
            data = result.get("data")
            if isinstance(data, dict) and isinstance(data.get("_note"), str) and not sampled:
                here = row_count(data)
                data["_note"] = re.sub(r"^(?:showing )?(?:all \d+|\d+ of \d+) rows",
                                       f"{here} of {matched - page_offset} rows" if here < matched - page_offset
                                       else f"all {here} rows", data["_note"])
                # Same for `_total_items`: it counted the `limit` rows handed
                # to the fit, "20" with 24 adapters (QA2 on #25).
                if "_total_items" in data:
                    data["_total_items"] = matched - page_offset
            if fleet.key == "vm_tools" and physical_line and not sampled and matched > delivered:
                # The counted first line (sweep C) keeps the generic line's "그중 N대":
                # the reader must see the table is a page, not the 59.
                result["headline"] = f"{physical_line} 그중 {delivered}대를 표시합니다."
            if not sampled and not top and matched > delivered:
                # Say the cut in the result, not only in `showing`: under
                # "17대 중 15대를 표시합니다" the model wrote neither the
                # "나머지 2대는" line nor the "나머지 보여줘" entry of `next`
                # (157, 2026-10-20). Not for a top-N: those rows were asked
                # for. (`more` is not set: `next` carries "나머지 보여줘".)
                result["note"] = ((result.get("note") + " ") if result.get("note") else "") + (
                    f"Cut: {delivered} of {matched}. After the table, after a blank line, write: "
                    f"나머지 {matched - delivered}{unit}는 '나머지 보여줘' 로. Then every `next` line.")
            if page_offset and not sampled and not top:
                # 159 11-09: on page 2 of 33 the model wrote "30 of 33" over a 15-row table -- `showing` counts everything shown so far,
                # while the headline ("33대 중 16~30번째를 표시합니다") and `page` already say which rows this page holds.
                result.pop("showing", None)
            return result, delivered

        def fitted() -> Tuple[Dict[str, Any], int]:
            done, shown_now = finish(None)
            if wire_len(done) > cap and done.get("note"):
                # The cut note pushed it over: fit again with room for it.
                done, shown_now = finish(cap - len(done["note"]) - 24)
            return done, shown_now

        result, delivered = fitted()
        if fleet.key == "vm_uptime" and (uptime_next or uptime_lines) and extras.get("headline") == physical_line:
            # The table's first line, the order note and the order chips never cost the table anything (review R845-P1): the
            # cut note that follows a longer line took rows and columns ("가장 오래 켜진 VM 은 뭐야?" at 1500, page 2: 5x6
            # -> 8x2), and at a cap of 1000 the note alone went over. The measure is main's answer -- its line, no chips; a
            # line is kept only while the answer is as whole, then a shorter one, then main's own line.
            chips_kept, uptime_next = uptime_next, []

            def as_whole(done: Dict[str, Any], shown_now: int, than: Tuple[Dict[str, Any], int]) -> bool:
                # The same rows, not more: a page that shows more starts the next page elsewhere, and the fit then gave
                # fewer there (review corpus: 22 of 3024 three-page sequences ended behind main).
                return (shown_now == than[1] and bool(done.get("truncated")) == bool(than[0].get("truncated"))
                        and suggest.columns_of(done.get("data")) == suggest.columns_of(than[0].get("data"))
                        # Room for what is added after the fit (the page marks: up to ~30 characters at 1000).
                        and (not cap or wire_len(done) <= max(cap - 32, wire_len(than[0]))))
            if uptime_lines:
                extras["headline"] = uptime_main
                measure = fitted()
                # The fit is not monotonic in the line's length (a shorter line lost a row at 1500): main's own line is
                # the last resort -- true of the fleet, only not of the table's first row.
                for line in uptime_lines:
                    extras["headline"] = line
                    plain = fitted()
                    if as_whole(*plain, measure):
                        break
                else:
                    extras["headline"] = uptime_main
                    plain = measure
            else:
                measure = plain = fitted()
            result, delivered = plain
            if chips_kept:
                uptime_next = chips_kept
                with_chips = fitted()
                if as_whole(*with_chips, plain) and as_whole(*with_chips, measure):
                    result, delivered = with_chips
                else:
                    uptime_next = []
        if fleet.key == "host_storage_paths" and str(extras.get("headline") or "").endswith(PATH_NO_NIC_NOTE):
            # The line that says the vmnic table is not here is given up whenever it costs the table anything: rows, the cut
            # note or a follow-up. "스토리지 경로랑 vmnic 상태 보여줘" at a cap of 1000 went from 12 rows in one piece to 3 rows
            # and "나머지 보여줘" (#816 QA Q816-1).
            with_note = (result, delivered)
            extras["headline"] = str(extras["headline"])[:-len(PATH_NO_NIC_NOTE)]
            plain, plain_delivered = fitted()
            # Rows, the cut note and follow-ups are not all it can cost: the columns the table keeps, and the answer's own size.
            # A sampled answer is down to one row, so 67 characters of line alone can push it over the cap, and the cut that
            # follows takes the follow-ups with it (#816 QA 2, Q816b-1·2: columns 5->3, wire 991->1058 at the same cap).
            same = (plain_delivered == with_note[1] and bool(plain.get("truncated")) == bool(with_note[0].get("truncated"))
                    and len(plain.get("next") or []) <= len(with_note[0].get("next") or [])
                    and suggest.columns_of(plain.get("data")) == suggest.columns_of(with_note[0].get("data"))
                    and (not cap or wire_len(with_note[0]) <= cap))
            if same:
                extras["headline"] = str(extras["headline"]) + PATH_NO_NIC_NOTE
                result, delivered = with_note
            else:
                result, delivered = plain, plain_delivered
        # What the next "나머지" continues from: everything shown so far.
        if not sampled and matched > delivered:
            self.turns.remember_fleet(fleet.key, shown=delivered)
        return self._account(result)

    def _other_name_candidates(self, hits, chosen, name: str = "") -> List[Any]:
        """이름으로 찾아볼 만한 다른 컬렉션들. 순위 순서.

        마지막에 VM·호스트·데이터스토어 컬렉션을 덧붙인다. vCenter 에서
        이름으로 부르는 객체는 대부분 이 셋이고, 문장에 컬렉션 이름이 없으면
        검색은 동점인 첫 컬렉션(클러스터)을 고르기 때문이다. 확인 비용은
        이름으로 거른 목록 조회 한 번이라 틀렸을 때도 싸다. 추측으로 답하지
        않고 실제로 찾아본다. (2026-10-02: "esx09.rainbow.lab 상태 알려줘" 가
        클러스터에서 not_found 로 끝났다 -- 호스트는 후보에 없었다.)

        Args:
            hits: the ranked search hits, best first.
            chosen: the operation already picked, left out of the list.
            name: the name being looked up; a dotted name (an FQDN) tries
                the host collection first.

        Returns:
            Up to two further collections that filter by name, with
            /api/vcenter/vm, /host and /datastore appended as last resorts.
        """
        name_filters = {"names", "filter.names"}
        seen = {chosen.full_path} if chosen is not None else set()
        out: List[Any] = []
        for op, _ in hits:
            if op.method != "get" or op.full_path in seen:
                continue
            if op.path_params():
                continue
            if not (name_filters & {p["name"] for p in op.query_params()}):
                continue
            seen.add(op.full_path)
            out.append(op)
            if len(out) == 2:
                break
        # 마지막 보루는 순위와 무관하게 항상 붙인다. 위에서 두 개를 다 쓰고
        # 잘라 버리면, 정작 답이 있는 곳을 못 보고 끝난다.
        last_resorts = ["/api/vcenter/vm", "/api/vcenter/host",
                        "/api/vcenter/datastore"]
        if "." in (name or ""):
            last_resorts.insert(0, last_resorts.pop(1))     # FQDN: host first
        for path in last_resorts:
            if path in seen:
                continue
            op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == path
                       and not o.path_params()), None)
            if op is not None:
                out.append(op)
        return out

    async def _object_profile(self, collection, detail_op, param: str,
                              identifier: str, budget: int) -> Dict[str, Any]:
        """상세 하나와 곁가지 몇 개를 읽어 한 장으로 합친다.

        곁가지는 실패해도 프로필을 막지 않는다. 꺼진 VM 의 게스트 정보처럼
        "지금은 알 수 없는 것" 은 이유를 한 줄로 적어 붙인다. 오류로 돌려주면
        모델이 다른 도구를 계속 두드린다.

        Args:
            collection: the collection the object belongs to.
            detail_op: the '/{id}' operation carrying the object detail.
            param: the name of that operation's path parameter.
            identifier: the managed object id to read.
            budget: character cap for the finished profile.

        Returns:
            {"status", "ok", "data", "read", "used_detail"}, plus "note" for
            anything a side read could not answer. Over the cap, "disks" and
            "networks" are folded to one row and a "<field>_total" count. A
            failed detail read is returned as it came, with "used_detail"
            attached.
        """
        # 원본은 넉넉하게 받는다. 여기서 예산을 걸면 프로필을 만들기도 전에
        # 디스크와 랜카드가 잘려 나가고, 정리해 봐야 남은 것이 없다. 캡을
        # 지켜야 하는 것은 정리된 결과이지 중간 원본이 아니다.
        detail = await self.invoke_api(detail_op.op_id,
                                       path_params={param: identifier},
                                       budget=PROFILE_READ_BUDGET)
        detail.pop("request", None)
        if not detail.get("ok"):
            detail["used_detail"] = {"op_id": detail_op.op_id,
                                     "path": detail_op.full_path,
                                     param: identifier}
            return detail

        profile = shape_profile(collection.full_path, detail.get("data"))
        read: List[str] = [detail_op.full_path]
        notes: List[str] = []

        for _label, tail, merge in PROFILE_EXTRAS.get(collection.full_path, ()):
            path = f"{collection.full_path}/{{{param}}}/{tail}"
            op = next((o for o in self.index.operations.values()
                       if o.method == "get" and o.full_path == path), None)
            if op is None:
                continue
            extra = await self.invoke_api(op.op_id,
                                          path_params={param: identifier},
                                          budget=PROFILE_READ_BUDGET)
            if extra.get("ok"):
                merge(profile, extra.get("data"))
                read.append(path)
            elif "/guest/" in path:
                notes.append("게스트가 보고하는 호스트명과 IP 는 VMware Tools 가 "
                             "실행 중일 때만 조회됨. 지금은 알 수 없음")

        out: Dict[str, Any] = {"status": detail.get("status"), "ok": True,
                               "data": profile, "read": read}
        headline = profile_headline(profile)
        if headline:
            out["headline"] = headline
        if notes:
            out["note"] = " / ".join(notes)
        out["used_detail"] = {"op_id": detail_op.op_id,
                              "path": detail_op.full_path, param: identifier}

        # 프로필은 원본보다 작지만 캡보다 크면 소용이 없다. 목록형 필드부터
        # 접는다. 개수는 남기므로 "디스크가 몇 개인지" 는 여전히 답이 된다.
        cap = min(self.config.max_response_chars, max(600, budget))
        for field in ("disks", "networks"):
            if wire_len(out) <= cap:
                break
            rows = profile.get(field)
            if isinstance(rows, list) and len(rows) > 1:
                profile[field] = rows[:1]
                profile[f"{field}_total"] = len(rows)
        return out

    async def _resolve_by_name(self, collection, name: str, select: str,
                               budget: int, request: str = "",
                               strict_name: bool = False) -> Optional[Dict[str, Any]]:
        """Filter the collection by name, then read that object's detail.

        Only a row whose name matches exactly is accepted, so an endpoint that
        ignores the name filter cannot hand back a different object as if it
        were the one asked for.

        Args:
            collection: the collection to filter; it must accept "names" or
                "filter.names".
            name: the object's name, matched case-insensitively and exactly.
            select: comma-separated fields for the detail read.
            budget: character cap for the detail response.
            request: the sentence, used to pick a sub-resource endpoint over
                the plain detail one.
            strict_name: refuse an unverifiable row instead of accepting it,
                for when other candidates are still worth trying.

        Returns:
            The detail result with "used_detail", the assembled profile where
            one applies, or the summary row with a "note" when the resource
            has no detail endpoint. None means this collection cannot filter
            by name at all. Errors: {"error": "not_found" | "unverified_name",
            ...}, or the failed listing itself.
        """
        filters = {p["name"] for p in collection.query_params()}
        filter_key = next((k for k in ("names", "filter.names") if k in filters),
                          None)
        if filter_key is None:
            return None

        listing = await self.invoke_api(collection.op_id,
                                        query={filter_key: [name]},
                                        budget=max(400, budget // 2))
        if not listing.get("ok"):
            return listing
        wanted = name.strip().lower()
        if not any(str(r.get("name", "")).strip().lower() == wanted
                   for r in (as_records(listing.get("data")) or [])):
            # "esx09" for a host registered as "esx09.rainbow.lab": the REST
            # name filter wants the full name. Look the short one up once.
            full = await self._host_fqdn(collection, name)
            if full:
                log.info("short host name %r resolved to %r", name, full)
                name = full
                listing = await self.invoke_api(collection.op_id,
                                                query={filter_key: [name]},
                                                budget=max(400, budget // 2))
                if not listing.get("ok"):
                    return listing

        data = listing.get("data")
        records: List[Dict[str, Any]] = []
        if isinstance(data, list):
            records = [r for r in data if isinstance(r, dict)]
        elif isinstance(data, dict):
            if data.get("_format") == "columns+rows":
                columns = data.get("columns") or []
                records = [dict(zip(columns, row)) for row in data.get("rows", [])]
            elif isinstance(data.get("items"), list):
                records = [r for r in data["items"] if isinstance(r, dict)]
            else:
                records = [data]

        if not records:
            return {"error": "not_found",
                    "detail": f"no object named {name!r} in {collection.full_path}",
                    "next_step": "List the collection to see the available names."}
        # 필터를 무시하는 엔드포인트가 있다. names=bvx-testvm01 로 걸렀는데
        # 그 컬렉션의 항목들을 그대로 돌려주는 식이다. 그때 첫 줄을 집으면
        # 오류 없이 엉뚱한 객체의 데이터가 답으로 나간다. 서버 안내문에 "지난
        # 답변의 id 를 재사용하면 오류 없이 다른 객체의 데이터가 온다" 고 적어
        # 둔 바로 그 사고를, 정작 이쪽에서 내고 있었다.
        #
        # 물어본 이름과 같은 줄만 받는다. 이름 열이 아예 없는 컬렉션은 검증할
        # 방법이 없으므로 예전대로 첫 줄을 쓴다.
        wanted = name.strip().lower()
        exact = [r for r in records
                 if str(r.get("name", "")).strip().lower() == wanted]
        unverified = False
        if exact:
            records = exact[:1]
        elif any("name" in r for r in records):
            return {"error": "not_found",
                    "detail": (f"{collection.full_path} answered, but none of "
                               f"the rows is named {name!r}. The collection "
                               "either ignored the name filter or does not "
                               "hold this object."),
                    "next_step": "List the collection to see the available names."}
        elif strict_name:
            # 이름 열이 없어서 이 줄이 정말 그 객체인지 확인할 방법이 없다.
            # 다른 후보가 남아 있으면 확인 가능한 쪽을 먼저 본다. 오류 없이
            # 엉뚱한 객체를 답으로 내보내는 것이 가장 나쁜 결과다.
            return {"error": "unverified_name",
                    "detail": (f"{collection.full_path} returned rows with no "
                               f"name field, so there is no way to confirm the "
                               f"row is {name!r}."),
                    "next_step": "Try a collection whose rows carry a name."}
        else:
            records = records[:1]
            unverified = True

        identifier = self._identifier_of(records[0], collection)
        detail_op = (self._subresource_operation(collection, request)
                     or self._detail_operation(collection))
        if identifier is None or detail_op is None:
            summary_note = "summary only; no detail endpoint for this resource"
            if unverified:
                summary_note += (f"; the rows carry no name, so this could not "
                                 f"be confirmed to be {name!r}")
            return {"status": listing.get("status"), "ok": True,
                    "data": records[0], "note": summary_note}

        param = re.findall(r"\{([^}]+)\}", detail_op.full_path)[-1]
        # 하위 리소스를 콕 집어 물은 것이 아니라 객체 자체를 물었다면, 원본을
        # 그대로 흘려보내는 대신 프로필로 정리하고 곁가지 몇 개를 함께 읽는다.
        # 원본은 어댑터 슬롯과 빈 배열이 절반이라, 잘리면 CPU 와 메모리가 먼저
        # 사라지고 "vCenter 가 할당량을 주지 않는다" 는 답이 나온다.
        # A `select` normally means "just these fields". Not when the sentence
        # asks for several areas at once: then the select is the model's guess
        # at column names (in the field it invented disk_size_MiB), and the
        # profile page is what the person asked for. Drop the select rather
        # than let it switch the profile off.
        if select and self._facet_count(request) > 1:
            select = ""
        wants_profile = (self.config.object_profile and not select
                         and detail_op.full_path == collection.full_path + "/{"
                         + param + "}"
                         and has_profile(collection.full_path))
        if wants_profile:
            return await self._object_profile(collection, detail_op, param,
                                              identifier, budget)

        # GET /vm/{vm}/hardware/disk and /hardware/ethernet list only the
        # device ids ([{"disk": "2000"}]): "bvx-mcp 디스크 목록 보여줘" came
        # back as a one-cell table reading 2000 (2026-10-19). The VM detail
        # carries every disk with label, size and datastore -- answer from
        # that, as the profile does.
        tail = detail_op.full_path[len(collection.full_path):]
        id_only = {"/{" + param + "}/hardware/disk": ("disks", "디스크"),
                   "/{" + param + "}/hardware/ethernet": ("networks", "네트워크 어댑터")}
        if tail in id_only and has_profile(collection.full_path):
            field, word = id_only[tail]
            # Disks from the SDK when it is there: with the provisioning the
            # REST detail does not carry. "<vm> 디스크 목록 보여줘" is what a
            # folded VM page offers, and a disk list without the column is how
            # "Thin" got made up on 159 (QA2 on #42).
            reader = getattr(self.vim, "collect_vm_detail", None) if self.vim is not None else None
            if field == "disks" and reader is not None and VIM_AVAILABLE:
                try:
                    sdk = await reader(name)
                except Exception as exc:               # noqa: BLE001
                    log.info("disk list: SDK read for %r failed (%s); REST", name, exc)
                    sdk = None
                # The REST lookup chose `identifier`; when the SDK picked another
                # VM of the same name, its disks are not this VM's (A's review).
                if sdk and sdk.get("_moid") and sdk.get("_moid") != identifier:
                    log.info("disk list: SDK read %s, REST chose %s; REST", sdk.get("_moid"), identifier)
                    sdk = None
                if sdk and sdk.get("found") and sdk.get("disks"):
                    rows = [{"label": x.get("label"), "capacity_GB": x.get("size_GiB"),
                             "provisioning": x.get("provisioning"), "datastore": x.get("datastore"),
                             "mode": x.get("mode")} for x in sdk["disks"]]
                    out = {"status": 200, "ok": True, "data": rows,
                           "used": {"source": "vsphere-sdk", "query": "vm_detail"},
                           "used_detail": {"op_id": "vsphere-sdk", "path": "vm_detail", param: identifier}}
                    if any(x.get("vsan") for x in sdk["disks"]):
                        out["note"] = ("vSAN: provisioning is the disk flag; the space actually "
                                       "reserved follows the storage policy (OSR).")
                    return self._fit_rows(out, rows, name, word)
            whole = self._detail_operation(collection)
            if whole is not None:
                full = await self.invoke_api(whole.op_id, path_params={param: identifier},
                                             budget=PROFILE_READ_BUDGET)
                full.pop("request", None)
                rows = (shape_profile(collection.full_path, full.get("data")) or {}).get(field) or []
                if full.get("ok") and rows:
                    return self._fit_rows({"status": 200, "ok": True, "data": rows,
                                           "used_detail": {"op_id": whole.op_id, "path": whole.full_path,
                                                           param: identifier}}, rows, name, word)

        detail = await self.invoke_api(detail_op.op_id,
                                       path_params={param: identifier},
                                       select=select, budget=budget)
        detail.pop("request", None)
        detail["used_detail"] = {"op_id": detail_op.op_id,
                                 "path": detail_op.full_path,
                                 param: identifier}
        # /guest/ 아래는 VMware Tools 가 돌고 있어야만 답이 온다. 여기서 빈손으로
        # 돌려주면 모델은 같은 인자로 다시 부른다. 실제로 "Tools 미설치 VM 의
        # 게스트 OS" 를 물었을 때 이 호출이 두 번 반복되고 플랫폼이 오류를 냈다.
        #
        # 그런데 답이 없는 것이 아니다. vCenter 에 설정된 게스트 OS 종류는 VM
        # 상세에 그대로 있다. 그것을 읽어 돌려주면 사용자가 물은 것에 대한 답이
        # 되고, 모델이 되풀이할 이유도 사라진다.
        if not detail.get("ok") and "/guest/" in detail_op.full_path:
            fallback = await self._configured_guest_os(collection, param,
                                                       identifier, budget)
            if fallback is not None:
                return fallback
            detail["note"] = (
                "Guest information (OS, hostname, IP) is reported by VMware Tools "
                "inside the guest, so it is only available while the VM is powered "
                "on and Tools is running. Tell the user that; do not retry. The "
                "configured guest OS type is on the VM detail instead.")
        return detail

    def _fit_rows(self, out: Dict[str, Any], rows: List[Dict[str, Any]], name: str,
                  word: str) -> Dict[str, Any]:
        """Cut a one-VM device list to the cap and say how many are shown.

        A 60-disk VM's list went out at 10,420 characters on a 1,000 cap
        (QA3 on #42); the folded VM page offers this list, so it must fit.
        Room is kept for the keys the caller adds (used, resolved_name, next).
        """
        cap = max(400, int(self.config.max_response_chars) - 150)
        total = len(rows)
        shown = list(rows)
        out["headline"] = f"{name} {word} {total}개입니다."
        while len(shown) > 1 and wire_len(slim_result(copy.deepcopy(out))) > cap:
            shown.pop()
            out["data"] = shown
            out["headline"] = f"{name} {word} {total}개 중 {len(shown)}개를 표시합니다."
        return out

    async def _configured_guest_os(self, collection, param: str,
                                   identifier: str,
                                   budget: int) -> Optional[Dict[str, Any]]:
        """게스트가 대답하지 못할 때 vCenter 에 설정된 값으로 답한다.

        게스트가 보고하는 것(실제로 돌고 있는 OS, 호스트명, IP)과 vCenter 에
        설정된 것(이 VM 을 무슨 OS 로 만들었는지)은 다른 사실이다. 후자는 Tools
        와 무관하게 항상 읽을 수 있다. 둘을 섞지 않도록 무엇을 돌려주는지
        분명히 적는다.

        Args:
            collection: the collection the object belongs to.
            param: the detail operation's path parameter name.
            identifier: the managed object id to read.
            budget: accepted for symmetry with the caller; the detail is read
                at PROFILE_READ_BUDGET regardless.

        Returns:
            {"status", "ok", "data" ("name", "power_state", "guest_OS"),
            "source": "configured", "note", "used_detail"}, or None when the
            detail read failed or carries no guest_OS.
        """
        detail_op = self._detail_operation(collection)
        if detail_op is None:
            return None
        base = await self.invoke_api(detail_op.op_id,
                                     path_params={param: identifier},
                                     budget=PROFILE_READ_BUDGET)
        base.pop("request", None)
        data = base.get("data")
        if not base.get("ok") or not isinstance(data, dict):
            return None
        answer = {k: data.get(k) for k in ("name", "power_state", "guest_OS")
                  if data.get(k) is not None}
        if "guest_OS" not in answer:
            return None
        return {
            "status": base.get("status"), "ok": True, "data": answer,
            "source": "configured",
            "note": ("VMware Tools 가 실행 중이 아니어서 게스트가 보고하는 "
                     "호스트명과 IP 는 조회할 수 없음. 대신 vCenter 에 설정된 "
                     "게스트 OS 종류를 돌려줌. 실제로 설치된 OS 가 아니라 이 VM "
                     "을 만들 때 지정한 값임. 같은 호출을 다시 하지 말 것."),
            "used_detail": {"op_id": detail_op.op_id,
                            "path": detail_op.full_path, param: identifier},
        }

    # ---------------------------------------------------------- escape hatch
    async def raw_request(
        self,
        method: str,
        path: str,
        query: Any = None,
        body: Any = None,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        """Call an endpoint that is missing from the loaded spec.

        Args:
            method: the HTTP verb; anything outside the standard seven is
                refused.
            path: the endpoint path, normalised before the policy check so a
                '.' or '..' segment cannot slip past a deny glob.
            query: query-string parameters; object or JSON string.
            body: request body; object or JSON string.
            confirm: the caller's explicit go-ahead, which policy demands
                before a mutating call runs.

        Returns:
            {"request", "status", "ok", "data"}, plus "truncated" when the
            payload was cut. Errors: {"error": "invalid_arguments" |
            "blocked_by_policy" | "request_failed", "detail": ...}, or an
            approval refusal from _await_approval.
        """
        try:
            query = parse_json_arg("query", query)
            body = parse_json_arg("body", body)
        except ArgumentError as exc:
            return bad_argument(exc, query, body)
        from .spec_index import Operation
        # httpx collapses '.'/'..' on the wire, so a path like
        # '/api/./vcenter/vm/vm-1/power/stop' would slip past a deny-glob and
        # still hit the real endpoint. Normalize before checking, and send the
        # normalized form.
        path = normalize_path(path)
        if method.lower() not in {"get", "put", "post", "delete", "patch",
                                  "head", "options"}:
            return {"error": "invalid_arguments",
                    "detail": f"unsupported HTTP method {method!r}"}
        pseudo = Operation(op_id="raw", method=method.lower(), path=path,
                           spec_name="raw")
        try:
            self.policy.check(pseudo, confirmed=bool(confirm))
            prepared = build_request(pseudo, self.config.base_url,
                                     query=query, body=body, strict=False)
        except PolicyError as exc:
            return {"error": "blocked_by_policy", "detail": str(exc)}
        except ValidationError as exc:
            return {"error": "invalid_arguments", "detail": str(exc)}

        refusal = await self._await_approval(prepared)
        if refusal is not None:
            return refusal

        try:
            status, payload, _ = await self.client.send(prepared)
        except Exception as exc:  # noqa: BLE001
            return {"error": "request_failed",
                    "detail": failure_text(exc, self.config.vc_user, self.config.vc_password)}     # #764 K-57
        payload = redact(payload)
        if status >= 400:
            payload = scrub_values(payload, self.config.vc_user, self.config.vc_password)       # #764 K-57: as the query path does
        if self.config.compact_lists:
            payload = compact_rows(payload)

        def assemble(data: Any, was_truncated: bool) -> Dict[str, Any]:
            """Build the raw result around the possibly shrunk data.

            Args:
                data: the payload after truncation.
                was_truncated: whether truncate_json had to cut it.

            Returns:
                {"request", "status", "ok", "data"}, plus "truncated" when the
                payload was cut.
            """
            return {"request": prepared.describe(), "status": status,
                    "ok": 200 <= status < 300, "data": data,
                    **({"truncated": True} if was_truncated else {})}

        return self._fit(payload, assemble)


def _error_hint(status: int) -> str:
    """One line of advice for the HTTP status vCenter returned.

    Args:
        status: the HTTP status code of the failed call.

    Returns:
        A sentence naming the likely cause, or a generic line for a status
        that has no specific hint.
    """
    return {
        400: "vCenter rejected the payload; re-check the request_body schema.",
        401: "Session rejected. The service account credentials may be wrong.",
        403: "The service account lacks the required vCenter privilege.",
        404: "Object not found - verify the managed object ID (e.g. vm-1234).",
        405: "Wrong HTTP verb for this path; search again for the right op_id.",
        409: "Conflicting state (object busy, or already in the target state).",
        500: "vCenter internal error; check vpxd logs on the appliance.",
    }.get(status, f"vCenter returned HTTP {status}.")
