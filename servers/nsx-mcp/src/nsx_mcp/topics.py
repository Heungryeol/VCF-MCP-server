"""Subjects this server does not answer, filtered out before the search.

Placed **ahead** of the search on purpose. Hunting the index for something
that is not there picks a wrong operation, calls it, and comes back
empty-handed -- and the model then spends its remaining calls on other tools.
The user sees only "error". Saying "not here, ask that product" is a better
answer than a wrong one.

Each product server rewrites this table. NSX owns the network, so what it
turns away is inventory (vCenter), metrics and alerts (VCF Operations),
container networking objects (VKS), and the advanced load balancer (Avi) --
whose paths NSX still partly carries, which is exactly why it needs saying.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Topic:
    """One subject this server deliberately does not answer.

    Matched by keyword against the user's sentence; on a hit the caller is
    told which product owns the subject instead of being given a wrong
    answer. The `TOPICS` list below is the table each new product server
    rewrites -- its two entries are examples, not real policy.
    """

    key: str
    words: List[str]          # 문장에 이 말이 있으면 이 주제로 본다
    owner: str                # 실제로 답할 수 있는 제품
    when: str = ""            # 언제 되는지 (모르면 빈 문자열)
    tool: str = ""            # 같은 에이전트의 그 도구로 redirect (빈 값이면 안내문)
    # Matched against the same stripped text as `words`, for a keyword that
    # needs a boundary a substring cannot carry: "xcc" lives inside "nsxcc",
    # which is what "NSX CC 인증" glues to (QA 2026-11-03).
    patterns: List[str] = field(default_factory=list)
    # 소유자를 가리키는 대신 그대로 내보낼 안내문. 어느 제품도 답을 "가지고" 있지 않고 사람이
    # 절차로 확인해야 하는 주제에 쓴다(보안기능확인서, 2026-11-03 관리자).
    # A reply to pass through instead of naming an owner, for a subject no product holds.
    reply: str = ""


# The table this server actually enforces. The first hit wins, so the narrow
# entries come before the broad ones: "CPU 사용률" is a metrics question for
# Operations, not an inventory question for vCenter. Each entry names the product that
# can answer, so the user is redirected instead of guessed at.
TOPICS: List[Topic] = [
    Topic(key="vsphere-topology",
          # vCenter -> clusters -> hosts -> VMs is vcenter_query's chart; the
          # drawing words alone drew the NSX T0/T1 picture for "vSphere
          # 구성도 그려줘" (QA on #14, 2026-10-20). Symmetric with vCenter
          # sending "NSX 토폴로지" here. `_VSPHERE_CHART` below also catches
          # "esx08 구성도".
          words=["vsphere구성도", "vsphere토폴로지", "vspheretopology", "vcenter구성도",
                 "vcenter토폴로지", "vcentertopology", "클러스터구성도", "클러스터토폴로지",
                 "호스트구성도", "호스트토폴로지", "인벤토리구성도", "인벤토리토폴로지",
                 "vm구성도", "vm토폴로지"],
          owner="vCenter (vcenter-mcp)", tool="vcenter_query"),
    Topic(key="security-certification",
          # "NSX-T 3.2 버전의 CC 인증서 및 보안기능확인서 발급 현황" came back as KB 369034, the
          # article about TLS certificate chain ORDER in a load balancer (159, 2026-11-02). Two
          # different senses of 인증서: a product's Common Criteria / 보안기능확인서 certification is
          # a compliance fact Broadcom publishes, not anything the API or the manuals hold, and a
          # near-miss article read as the answer is worse than saying so. Plain 인증서 questions
          # (expiry, chain order, replacement) are NSX's own and must not match here, so every word
          # below names the certification scheme itself.
          # Narrow on purpose: the customer also writes "CSAP 인증 모의침투 취약점 대응을 위해 특정
          # 경로 리다이렉션 … 가능 여부", where the scheme is only the reason for an LB feature
          # question -- a bare "csap인증" claimed that one, so the words name the certification as
          # the subject (발급/취득 현황) instead.
          # "cc인증" without 서 ("CC 인증 취득 했나요?", "CC 인증 현황"): the narrower
          # "cc인증서" let those fall through to physical-host (xcc inside nsxcc) and then to
          # the overview route, so a certification question came back as an NSX inventory
          # table (QA 2026-11-03). It stays clear of the CSAP-as-a-reason sentence above,
          # which glues to "csap인증", not "cc인증".
          # "cc인증" is a pattern with a boundary, not a word: as a substring it is also the tail
          # of "ecc인증서" -- an elliptic-curve certificate, which is NSX's own subject ("ECC 인증서
          # 적용 방법" answered "not available" since #192; review of #208). Only "e" is excluded:
          # "NSX CC 인증" strips to "nsxcc인증", where the letter before is x.
          words=["commoncriteria", "공통평가기준", "보안기능확인서",
                 "csap취득", "csap인증서", "국정원검증", "검증필암호", "암호모듈검증", "kcmvp"],
          # "CSAP 인증 받았는지", "CSAP 인증 현황": 맨 "csap인증" 은 위 주석의 LB 기능 질문("CSAP 인증
          # 모의침투 … 특정 경로 리다이렉션 가능 여부")을 빼앗으므로 쓸 수 없다. 뒤에 발급·취득을 묻는
          # 말이 붙은 꼴만 받는다 -- 그 문장은 "csap인증모의침투" 로 붙어 걸리지 않는다(QA N2, 2026-11-03).
          # A bare "csap인증" would steal the LB-feature sentence where the scheme is only the reason;
          # only the forms that ask whether it was obtained match.
          patterns=[r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*인증", r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*certification",
                    r"csap\s*인증\s*(?:받|현황|여부|취득|유효|만료|상태)"],
          # 2026-11-03 관리자: 보안기능확인서·CC 인증은 매년 KISA 에 직접 받아 처리하는 일이고 우리 영역이
          # 아니다. 전에는 "Broadcom 보안 인증 자료가 가지고 있다" 고 소유자를 가리켰는데, 어느 제품도
          # 들고 있는 것이 아니므로 그 문장은 틀렸다. 주제를 지우지는 않는다 -- 지우면 이 질문이 다시
          # 엉뚱한 인증서 문서(KB 369034)나 Lenovo XCC 로 가기 때문이다(#192·#193·#208).
          # 이제 하는 일은 하나: 확인 방법만 알려 주고 끝낸다.
          # The scheme is obtained from KISA each year and is not this team's to answer. The topic stays
          # only so the question does not fall back to a near-miss certificate article; the answer is
          # now the way to check, and names no owner.
          owner="Broadcom 보안 인증 자료(제품 API·매뉴얼에 없는 정보)",
          reply=("제품의 보안 인증(CC 인증·보안기능확인서·CSAP)은 이 서버가 답하지 않습니다 — 장비 API 나 "
                 "제품 매뉴얼에 있는 값이 아니라, 매년 인증기관을 통해 직접 발급·갱신하는 서류입니다.\n\n"
                 "확인 방법:\n"
                 "1. 국내 보안기능확인서·CC 인증: KISA(한국인터넷진흥원) 인증 절차로 직접 확인·신청합니다. "
                 "발급 이력과 유효기간은 그 인증서 원본이 기준입니다.\n"
                 "2. 국제 Common Criteria 인증 범위·버전: Broadcom 담당 영업 또는 기술 담당자에게 "
                 "해당 제품·버전의 인증 현황 자료를 요청하세요.\n"
                 # "로그" 를 뺐다 -- 이 서버가 "오류 로그" 에 내는 것은 NSX 알람이고 출처가 다르다.
                 # 안내문이 로그도 답한다고 말하면 그 다음 질문이 틀린 제품으로 간다(QA 2026-11-03, F11).
                 # Dropped "로그": what this server answers is NSX alarms, which are not logs.
                 "3. 이 서버는 이 환경의 구성·상태·알람만 답합니다(예: \"NSX 현황\", "
                 "\"NSX 라이선스\", \"NSX 매니저 노드 비밀번호 정책\"). 로그는 Operations for Logs 가 답합니다.")),
    Topic(key="performance",
          words=["사용률", "utilization", "iops", "지연", "latency", "추이",
                 "trend", "용량 계획", "capacity planning", "비용", "cost"],
          owner="VCF Operations"),
    Topic(key="vm-inventory",
          # NSX knows a VM only as a firewall group member or a segment port.
          # It cannot say how much memory it has or whether it is powered on,
          # and an answer that pretends otherwise is worse than a redirect.
          words=["가상머신 목록", "vm 목록", "vm list", "파워", "power state",
                 "전원", "메모리", "memory size", "데이터스토어",
                 "datastore", "스냅샷", "snapshot", "esxi 호스트 목록",
                 "cpu 개수", "cpu count", "vcpu",
                 # vSphere networking is vCenter's, not NSX's.
                 "분산 스위치", "분산스위치", "분산 포트", "포트그룹", "포트 그룹",
                 "port group", "portgroup", "vds", "dvs", "클러스터 목록",
                 "호스트 목록", "vmware tools", "인증서 만료",
                 # "<vm> 는 어느 호스트에서 돌고 있어?" -- offered under a
                 # DFW answer when NSX does not know the VM; vCenter's.
                 "어느 호스트", "which host", "running on"],
          owner="vCenter (vcenter-mcp)"),
    Topic(key="physical-host",
          # The server under ESXi and the cable out of it: vendor, model,
          # serial, BIOS, GPU card, the top-of-rack switch a vmnic is plugged
          # into (LLDP/CDP). vCenter reads these from the host; NSX knows
          # segments and uplink profiles, not cables (2026-10-16).
          words=["lldp", "cdp", "상단 스위치", "상단스위치", "top-of-rack", "tor 스위치",
                 "시리얼", "serial", "bios", "바이오스", "서버 모델", "물리 서버",
                 "제조사", "vendor", "하드웨어 정보", "하드웨어 사양", "gpu 가 꽂힌",
                 "gpu가 꽂힌", "꽂혀 있", "장착된 gpu", "vmnic",
                 # Lenovo event codes and the server manual (2026-10-16).
                 "fqx", "이벤트 코드", "이벤트코드", "lenovo", "레노버", "sr650", "uefi"],
          # "xcc" as a pattern, not a word: "NSX CC 인증" strips to "nsxcc인증" and claimed
          # this topic, answering a Broadcom certification question with "vCenter has it"
          # (QA 2026-11-03).
          patterns=[r"(?<!ns)xcc"],
          owner="vCenter (vcenter-mcp)"),
    Topic(key="alerts",
          # NSX has its own alarms, so this entry is deliberately narrow: it
          # catches monitoring-style questions, not "NSX 알람 보여줘".
          words=["경보 이력", "alert history", "알림 설정", "notification rule",
                 "대시보드", "dashboard"],
          owner="VCF Operations"),
    Topic(key="kubernetes",
          words=["쿠버네티스", "kubernetes", "k8s", "파드", "pod",
                 "네임스페이스", "namespace", "슈퍼바이저", "supervisor",
                 "안토니아", "antrea", "tkr", "tanzu"],
          # VKS answers come from the VCF Operations server (ops_query):
          # a redirect, like the Operations topics (2026-10-19).
          owner="VCF Operations (VKS)"),
    Topic(key="advanced-lb",
          # NSX carries load-balancer paths, and they answer -- but on VCF 9.1
          # the supported load balancer is Avi. Answering from the legacy NSX
          # LB endpoints would send a customer down a deprecated path.
          words=["avi", "alb", "advanced load balancer", "가상 서비스",
                 "virtual service", "wa f", "waf"],
          owner="Avi (NSX Advanced Load Balancer)",
          when="다음 릴리스"),
]


# "esx08 구성도", "ks-mgmt-cl01 토폴로지" style: a vSphere object name with a
# drawing word and no NSX word -- vcenter_query's chart.
_VSPHERE_CHART = re.compile(r"(?:\besx\d+|\bvsphere\b|\bvcenter\b|클러스터|\bcluster\b|호스트|\bhost\b|인벤토리)"
                            r"[^\n]{0,40}(?:구성도|토폴로지|topology)")
_NSX_WORDS = re.compile(r"nsx|tier|\bt[01]\b|세그먼트|segment|게이트웨이|gateway|edge|엣지|오버레이|overlay|vlan|"
                        r"전송노드|전송\s*노드|transport|tep|dfw|방화벽|firewall|napp")


def unsupported_topic(request: str) -> Optional[Topic]:
    """Find the out-of-scope topic a request falls under, if any.

    Both sides are stripped of everything but letters and digits before
    matching, so a keyword still hits inside a longer Korean or English
    sentence regardless of spacing or punctuation.

    Args:
        request: The user's natural-language request, in any language.

    Returns:
        The first matching Topic from TOPICS, or None when the request is
        something this server may go on to answer.
    """
    text = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    if _VSPHERE_CHART.search((request or "").lower()) and not _NSX_WORDS.search(text):
        return TOPICS[0]                         # vsphere-topology
    nsx = bool(_NSX_WORDS.search(text))
    for topic in TOPICS:
        # "NSX Edge 클러스터 구성도" is an NSX question however it glues
        # "클러스터구성도": the vSphere chart topic never fires over an NSX
        # word (QA 2 on #14, 2026-10-20).
        if topic.key == "vsphere-topology" and nsx:
            continue
        if any(re.sub(r"[^a-z0-9가-힣]+", "", w.lower()) in text for w in topic.words):
            return topic
        # 패턴은 원문에서 본다. 글자만 남기면 "vSphere CC 인증" 의 cc 앞이 e 가 되어 "ecc인증서" 가드가
        # e 로 끝나는 제품 이름을 전부 함께 뺐고, 반대로 "xcc인증서"(Lenovo BMC)는 걸렸다
        # (QA 2026-11-03, F1·F6). Patterns read the original text, not the letters-only form.
        if any(re.search(pat, (request or "").lower()) for pat in topic.patterns):
            return topic
    return None


def topic_result(topic: Topic) -> Dict[str, object]:
    """게이트에 걸렸을 때 돌려주는 모양.

    모델이 이 문장을 그대로 사용자에게 옮길 수 있게 쓴다. 값을 지어내지 말라는
    지시를 함께 넣는다. 이것이 없으면 모델은 비슷한 다른 값으로 답을 만든다.

    Args:
        topic: The topic that matched, from `unsupported_topic`.

    Returns:
        A dict with "error" set to "not_available_yet", plus "topic",
        "owner", "when", a ready-made "suggested_reply" for the user and a
        "next_step" instruction telling the model not to invent a value.
    """
    if topic.tool:
        return {
            "error": "not_available_yet",
            "topic": topic.key,
            "owner": topic.owner,
            "redirect": "other_tool",
            "other_tool": topic.tool,
            "fallback_reply": (f"이 정보는 {topic.owner} 가 가지고 있어 이 서버로는 답할 수 "
                               f"없습니다. {topic.tool} 가 답합니다."),
            "note": (f"This is NOT the answer. The question belongs to {topic.owner}: "
                     f"call {topic.tool} with the user's sentence unchanged and answer from "
                     f"that result. Do not reply before you have it. Only if no {topic.tool} "
                     "tool exists in this agent, reply with `fallback_reply`."),
        }
    if topic.owner.startswith("VCF Operations"):
        # The ops server is on the same agent by default: a redirect, the
        # shape that makes the model call the other tool, instead of a
        # sentence it would print as the answer (2026-10-16).
        return {
            "error": "not_available_yet",
            "topic": topic.key,
            "owner": topic.owner,
            "redirect": "other_tool",
            "other_tool": "ops_query",
            "fallback_reply": (f"이 정보는 {topic.owner} 가 가지고 있어 이 서버로는 답할 수 "
                               "없습니다. VCF Operations 서버(ops_query)가 답합니다."),
            "note": (f"This is NOT the answer. The question belongs to {topic.owner}: "
                     "call ops_query with the user's sentence unchanged and answer from "
                     "that result. Do not reply before you have it. Only if no ops_query "
                     "tool exists in this agent, reply with `fallback_reply`. Never "
                     "guess a number."),
        }
    if topic.reply:
        # 소유 제품이 없는 주제: 어디로 넘기라고 하지 않고 확인 방법만 그대로 옮기게 한다.
        # A subject no product owns: pass the how-to-check sentence through, name no owner.
        return {
            "error": "not_available_yet",
            "topic": topic.key,
            "suggested_reply": topic.reply,
            "next_step": ("Print `suggested_reply` as it is. Do not name a product as the owner, do not "
                          "search the documents for it, and do not state or guess whether the product is "
                          "certified."),
        }
    return {
        "error": "not_available_yet",
        "topic": topic.key,
        "owner": topic.owner,
        "when": topic.when,
        "suggested_reply": (f"이 정보는 {topic.owner} 가 가지고 있어 이 서버로는 "
                            f"답할 수 없습니다."
                            + (f" {topic.when} 에 연결될 예정입니다." if topic.when else "")),
        "next_step": ("Tell the user which product owns this. Do not guess a "
                      "number and do not substitute a different metric."),
    }
