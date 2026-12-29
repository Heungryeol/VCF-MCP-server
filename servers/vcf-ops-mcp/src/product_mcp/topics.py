"""이 서버가 다루지 않는 주제를 먼저 걸러낸다.

검색보다 **앞에** 둔다. 없는 것을 찾겠다고 인덱스를 뒤지면 엉뚱한 오퍼레이션을
골라 호출하고, 빈손으로 돌아온 모델은 남은 호출을 다른 도구에 쓴다. 사용자
화면에는 "오류" 로만 보인다. 없는 것은 먼저 없다고 말하는 편이 낫다.

제품마다 이 표만 바꾼다. 이 서버는 VCF Operations 다 -- 모니터링·알림·용량·
비용이 이 서버의 본업이므로 그것들은 막지 않는다. 반대로 인프라 자체를 바꾸는
일(VM/네트워크/디스크 프로비저닝, 게스트 OS 조작)은 vCenter·VCF Automation
소관이라 여기서 막고 담당 제품을 돌려준다.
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
    # 경계가 필요한 낱말(맨 "cc인증" 은 "ecc인증서" 의 꼬리이기도 하다)은 글자만 남긴 문장에 대한 정규식으로.
    # Regexes over the stripped sentence, for a word a substring cannot bound.
    patterns: List[str] = field(default_factory=list)
    # 소유 제품이 없는 주제에서 소유자를 가리키는 대신 그대로 내보낼 안내문.
    # A sentence to pass through instead of naming an owner, for a subject no product holds.
    # 이 말이 함께 있으면 이 주제로 보지 않는다("Tier0 Gateway Failover 알림" 은 Operations 알림이다).
    # Words that cancel the topic: an alert named after an NSX object is still an Operations alert.
    unless: List[str] = field(default_factory=list)
    # ASCII 낱말은 이름 조각이 아닐 때만("tier1-web01", "nsx-edge-node-01" 은 VM 이름). QA 11-04.
    # ASCII words match only outside a name: "tier1-web01" is a VM, not a tier-1 gateway.
    bounded: bool = False
    # 숫자가 든 대상 이름(esx08, ks-mgmt-cl01, ks-vcs9-mgmt.rainbow.lab)이 있으면 이 주제로 보지 않는다 -- 이름을 댄 문장은
    # 이 환경을 묻는다("esx08 알림 best practice 대로 설정됐어?", 관리자 QA #522 F1).
    # A digit-bearing object name cancels the topic: a sentence that names an object asks about this environment.
    no_names: bool = False
    # unless 를 보기 전에 문장에서 지울 낱말 -- "대로" 를 unless 에 두되 "그대로·최대로" 는 그 뜻이 아니다(B 리뷰 #523).
    # Words removed from the sentence before the unless check: "대로" cancels, but "그대로"/"최대로" do not mean it.
    unless_ignore: List[str] = field(default_factory=list)
    # suggested_reply 의 둘째 문장. 비우면 "Operations 에 0건" -- 객체 자체는 있을 수 있는 주제에는 맞지 않는다.
    # Second sentence of suggested_reply; the default "0 in Operations" is wrong where Operations may hold the object.
    second: str = ""
    reply: str = ""


# VCF Operations 가 다루지 않는 주제. Operations 는 관측·분석 도구이므로
# "인프라를 바꾸는" 요청은 다른 제품으로 보낸다. 정확한 경계는 실제 질문으로
# 다듬는다(LESSONS 참고) -- 아래는 명백한 것만 담은 출발점이다.
# vks·tkg 는 넣지 않는다: Ops 의 VKS 경로(vks.docs_answer)가 받던 문장을 vCenter 문서로 돌리면 vCenter 가 Kubernetes 를 Ops 로 되돌린다(R981b P2-1).
# Not vks/tkg: their sentences belong to Ops' VKS path, and vCenter hands Kubernetes back to Ops (R981b P2-1).
_TS_PRODUCT = r"(?:vmotion|브이모션|vsan|vcenter|esxi?|nsx|psod|hcx|drs|ha|vcf|vsphere)"
_TS_ASK = (r"(?:알려\s*줘|알려\s*주세요|알려|방법|어떻게\s*해|어떻게|해\s*줘|해\s*주세요|하는\s*법|가이드|절차|체크리스트|순서|좀"
           r"|how\s+to|guide|steps?|please)")
TROUBLESHOOT_HOWTO = (rf"^\s*(?:{_TS_PRODUCT}\s*(?:의\s*)?)*(?:실패\s*(?:시\s*)?)?(?:트러블\s*슈팅|trouble\s*-?\s*shoot\w*)"
                      rf"(?:\s*(?:을|를|은|는|좀))?(?:\s*{_TS_ASK}(?:요)?)*\s*[?.!]*\s*$")



def troubleshoot_howto_only(request: str) -> bool:
    """문서 주제가 TROUBLESHOOT_HOWTO 패턴으로만 맞는가(낱말 목록의 "방법"·"가이드" 같은 말 없이). 이름 인자가 따로 오면 호출부가
    이 판정을 지운다(R981b P2-2: name="esx08" + "트러블슈팅 알려줘" 가 esx08 의 알림 대신 일반 문서 안내가 됐다).
    Whether the documentation topic matches only through TROUBLESHOOT_HOWTO, not its words; a caller with a separate
    name argument drops it (R981b P2-2)."""
    low = (request or "").lower()
    if not re.search(TROUBLESHOOT_HOWTO, low):
        return False
    text = re.sub(r"[^a-z0-9가-힣]+", "", low)
    doc = next(t for t in TOPICS if t.key == "documentation")
    return not any(_strip(w) in text for w in doc.words)


TOPICS: List[Topic] = [
    # 제품의 보안 인증(CC 인증·보안기능확인서·CSAP) -- 매년 KISA 에 직접 받아 처리하는 서류이고 어느 제품의
    # API 에도 없다. 이 서버는 이 질문을 가만히 두었더니 "vCenter CC 인증 받았어?" 가 엉뚱한 오퍼레이션을
    # 불러 request_failed 로, "ESXi 가 CSAP 인증 받았는지" 가 빈손 no_match 로 끝났다(#230, 2026-11-03).
    # NSX·vCenter 서버와 같은 말로 같은 답을 준다. 소유 제품은 말하지 않는다.
    # A product's security certification is in no product's API; same words and sentence as the NSX and
    # vCenter servers, naming no owner. Left alone, a certification question called a stray operation (#230).
    Topic(key="security-certification",
          words=["commoncriteria", "공통평가기준", "보안기능확인서",
                 "csap취득", "csap인증서", "국정원검증", "검증필암호", "암호모듈검증", "kcmvp"],
          # "ecc인증서"(타원곡선 인증서)의 꼬리는 걸리지 않게 앞 글자가 e 가 아닐 때만. 맨 "csap인증" 은
          # 쓰지 않는다 -- 인증이 이유일 뿐인 기능 질문을 빼앗는다.
          patterns=[r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*인증", r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*certification",
                    r"csap\s*인증\s*(?:받|현황|여부|취득|유효|만료|상태)"],
          owner="",
          reply=("제품의 보안 인증(CC 인증·보안기능확인서·CSAP)은 이 서버가 답하지 않습니다 — 장비 API 나 "
                 "제품 매뉴얼에 있는 값이 아니라, 매년 인증기관을 통해 직접 발급·갱신하는 서류입니다.\n\n"
                 "확인 방법:\n"
                 "1. 국내 보안기능확인서·CC 인증: KISA(한국인터넷진흥원) 인증 절차로 직접 확인·신청합니다. "
                 "발급 이력과 유효기간은 그 인증서 원본이 기준입니다.\n"
                 "2. 국제 Common Criteria 인증 범위·버전: Broadcom 담당 영업 또는 기술 담당자에게 "
                 "해당 제품·버전의 인증 현황 자료를 요청하세요.\n"
                 # 셋째 예시를 바꿨다. "esx08 지난 24시간 CPU 사용률 추이" 는 두 하네스에서 no_match 라
                 # 우리 테스트로 확인할 수 없었는데, 안내문은 "이 서버가 답한다" 고 단언하고 있었다
                 # (QA 2026-11-03, F8). 아래 테스트가 세 예시를 실제로 돌려 본다 -- Logs 쪽과 같은 방식.
                 # The third example could not be verified offline while the reply asserted it is answered.
                 "3. 이 서버는 이 환경의 지표·알림·용량만 답합니다(예: \"알림 보여줘\", "
                 "\"클러스터 알림 보여줘\", \"전체 리소스 사용량 추이 보여줘\").")),
    Topic(key="vm_provisioning",
          # 전원은 "켜/꺼 달라" 는 명령형만. "전원 꺼" 였을 때 "전원 꺼진 VM
          # 몇 대야"(조회)가 vCenter 소관으로 막혔다(2026-10-08 시험지 U5).
          words=["vm 생성", "가상머신 생성", "vm 만들", "provision vm",
                 "deploy vm", "vm 배포", "가상머신 배포", "vm 삭제",
                 "power on", "power off", "전원 켜줘", "전원 켜 줘", "전원 꺼줘",
                 "전원 꺼 줘", "전원 끄", "전원을 켜", "전원을 꺼", "vm 켜줘",
                 "vm 꺼줘", "vm 끄",
                 "스냅샷 생성", "스냅샷 삭제", "clone vm", "복제"],
          owner="vCenter / VCF Automation"),
    # "nsx" 한 낱말이 있었는데 "NSX Manager 마지막 백업 시각", "NSX 버전" 같은
    # 조회 질문까지 "NSX / VCF Automation 소관" 으로 막았다(2026-10-08 질문 16).
    # 만들기·바꾸기 낱말만 남긴다 -- NSX Manager 상태·백업은 Operations 에 있다.
    Topic(key="network_provisioning",
          words=["네트워크 생성", "포트그룹 생성", "세그먼트", "방화벽 규칙",
                 "로드밸런서 생성", "create network", "firewall rule"],
          owner="NSX / VCF Automation"),
    # NSX 전용 객체의 상태. "NSX edge 클러스터 현황 정보 보여줘" 가 VKS 의 "Edge Cluster" 속성에 걸려
    # no_match 로 나갔다(158 Ops 단독 에이전트, 2026-11-04). edge 클러스터·노드, tier-0/1, 전송 영역,
    # 분산 방화벽은 Operations 에 없는 NSX 소관이다. "nsx" 한 낱말이 아니라 객체 이름만 -- NSX Manager
    # 백업·버전·인증서는 Operations 가 답하고, "edge-ha-01" 은 VM 이름이다. 게이트웨이는 owner 가
    # "nsx" 로 시작하면 nsx_query 로 넘긴다(handover.owner_tool).
    # NSX-only objects (edge cluster/node, tier-0/1, transport zone, DFW) are NSX's; the gate names them so an
    # Ops-only agent says so instead of no_match, and the gateway hands an "nsx…" owner to nsx_query.
    # 알림은 뺀다 -- "Tier0 Gateway Failover", "Edge Tunnels Down" 은 NSX 어댑터가 Operations 에 올리는 알림
    # 정의 이름이고 이력·KB 는 Operations 에만 있다(QA 11-04 높음). 낱말은 이름 밖에서만("tier1-web01",
    # "nsx-edge-node-01", "dfw-test-vm" 은 VM 이름, QA 11-04 중간). Operations 도 NSX 어댑터로 엣지·전송 노드 객체를
    # 가질 수 있으니 "0건" 이라 하지 않고 "이 서버에 경로 없음" 이라고 적는다.
    # Alerts stay here (NSX-adapter alert names carry these words), ASCII words need a boundary (VM names), and the
    # reply says this server has no route rather than "0 in Operations".
    Topic(key="nsx_objects",
          words=["edge 클러스터", "엣지 클러스터", "에지 클러스터", "edge cluster", "edge 노드", "엣지 노드",
                 "에지 노드", "edge node",
                 # "tier 1" 홀로는 3-tier 데모 VM("tier1 web 서버 CPU top3")·스토리지 tier 를 잡았다(QA 2차 11-04).
                 # 게이트웨이·라우터가 뒤따를 때만. Only with gateway/router: "tier1" alone is a demo VM tier.
                 "tier 0 게이트웨이", "tier 0 gateway", "tier 0 라우터", "tier 0 router",
                 "tier 1 게이트웨이", "tier 1 gateway", "tier 1 라우터", "tier 1 router",
                 "t0 게이트웨이", "t0 gateway", "t0 라우터", "t0 router", "t1 게이트웨이", "t1 gateway", "t1 라우터",
                 "t1 router", "티어 0 게이트웨이", "티어 0 라우터", "티어 1 게이트웨이", "티어 1 라우터",   # QA 3차 11-04
                 "transport zone", "전송 영역", "분산 방화벽", "distributed firewall", "dfw"],
          unless=["알림", "알람", "alert", "alarm", "경고"],
          bounded=True,
          owner="NSX",
          second="NSX 객체 상태는 NSX 에서 봅니다(no route for NSX objects in this server)."),
    # 업그레이드 Precheck 실패 원인. Precheck 결과는 SDDC Manager 에, 자세한
    # 로그는 Operations for Logs 에 있고 Operations API 에는 둘 다 없다
    # (2026-10-08 확인). 아래 "문서" 주제보다 먼저 둔다 -- 거기 "업그레이드"
    # 낱말에 걸려 "vCenter MCP(문서 검색)" 로 잘못 안내됐다.
    Topic(key="upgrade_precheck",
          words=["precheck", "pre-check", "프리체크", "사전 점검", "사전점검",
                 "업그레이드 실패", "업그레이드가 실패", "upgrade failed"],
          owner="SDDC Manager(Precheck 결과)와 Operations for Logs(로그)",
          # 원인을 읽지 않았다고 같은 줄에: 모델이 다른 알람(만료된 비밀번호)을 "실패 원인일 가능성이 높다" 고 이었다(#1164 3번).
          # The cause was not read, said on the same line: the model went on with an unrelated alert as the likely cause (#1164).
          second="VCF Operations에 있는 이 정보: 0건(not in Operations). 실패 원인은 읽지 못했습니다(cause not read)."),
    # 문서·절차 질문. Operations 는 인벤토리와 지표를 보는 도구이지 문서를
    # 읽어 주는 도구가 아니다.
    # 2026-09-15: "요약해" 와 "왜 그래" 는 뺐다. "심각한 경고 요약해서 보여줘"
    # (원래 목표 질문)가 여기서 막혔고, "vm01 CPU 가 왜 그래?" 는 Operations 가
    # 답할 진단 질문이다. 문서 질문 5개는 두 낱말 없이도 전부 걸린다. 이걸 막지 않으면 "업그레이드가 실패해" 같은
    # 문서 질문에 리소스 목록 표를 그려서 내놓는다 -- 그럴듯해서 더 나쁘다.
    Topic(key="documentation",
          # "vMotion 실패 트러블슈팅 알려줘" 가 알림 낱말 "트러블" 에 맞아 진행 중 알림 전체(158 45건)로 나갔다(#943 10번). 트러블슈팅 방법을
          # 묻는 문장은 문서다 -- 받는 꼴은 허용 목록(TROUBLESHOOT_HOWTO, 리뷰 R981-1): 제품 낱말·"실패"·트러블슈팅·묻는 말뿐인 문장만.
          # 대상 종류·이름·기간·"필요한" 이 붙으면("트러블슈팅 필요한 호스트", "esx08 어제 트러블슈팅") main 의 알림 그대로다.
          # A troubleshooting how-to is a document (#943 item 10: it listed every alert). Only the allow-listed shape
          # (product words, "실패", the word, asking words); a kind, name, period or "필요한" keeps main's alert answer.
          patterns=[TROUBLESHOOT_HOWTO],
          words=["kb ", "kb:", "문서", "절차", "방법", "how to", "가이드",
                 "매뉴얼", "설명서", "목차", "업그레이드", "upgrade",
                 "설치 실패", "해결 방법", "조치 방법",
                 "원인이 뭐", "어떻게 교체", "어떻게 설정",
                 "troubleshoot", "resolution", "workaround"],
          owner="vCenter MCP (문서 검색)"),
    # 모범 사례는 문서가 답한다. Operations 문서 코퍼스(API_DOCS_DB)가 없는 서버에서는 이 낱말이 어디에도 없어
    # "VCF Operations 알림 정의 모범 사례" 가 이 환경의 알림 정의 목록 1,512개를 읽었다(#514, 159 11-11).
    # Best practices are documents. Without the docs corpus the phrase was nowhere, so "VCF Operations 알림 정의
    # 모범 사례" read this environment's 1,512 alert definitions (#514, 159).
    # 위 문서 주제처럼 vCenter 로 넘기지 않는다: vCenter 는 "모범 사례" 를 문서 말투로 모르고 "알림 정의 모범 사례
    # 보여줘" 를 Operations 질문이라며 ops_query 로 되돌려 제자리를 돌았다(QA, 한 질문 한 호출). 넘길 곳 없이
    # 확인할 곳만 말한다 — vCenter 가 받게 되면 owner 로 바꾼다.
    # Not handed to vCenter like the topic above: vCenter does not read "모범 사례" as a document question and sent
    # "알림 정의 모범 사례 보여줘" back to ops_query (a loop, QA). Say where to look; switch to an owner once it does.
    # 위반·준수·점수는 Operations Compliance 의 질문이라 이 주제가 아니다(QA). "권장 사항" 은 넣지 않는다 — Operations
    # UI 에서 Rightsizing·알림의 Recommendations 다("Rightsizing 권장 사항 보여줘" 는 목록 질문, QA).
    # Violations, compliance and scores are Operations Compliance questions (QA). "권장 사항" is left out: it is the UI
    # word for Rightsizing and alert Recommendations, which are data here.
    # bounded: VM·템플릿 이름 조각("bestpractice-test", "best-practice-web01")은 이 주제가 아니다(QA). 경계 패턴은
    # 복수형 꼬리를 막으므로 "best practices" 를 따로 둔다. 환경을 기준에 대보는 말(어긋난·벗어난·부적합·점검·대비·
    # 기준으로·violation)도 Compliance 쪽이다(셋째 QA).
    # bounded: a VM or template name fragment is not this topic (QA); the tail guard stops plurals, hence
    # "best practices". Checking this environment against a baseline is Compliance too (third QA).
    # 같은 질문의 다른 말투(권장 구성·작성 요령·설계 원칙·guideline)도 -- "알림 정의 권장 구성 알려줘" 가 알림 정의
    # 1,512개를 읽었다(관리자 QA #522 F2). "권장 사항"·"recommendation" 은 여전히 넣지 않는다(Rightsizing).
    # The same question in other words too: "알림 정의 권장 구성 알려줘" still read the 1,512 definitions (admin QA on
    # #522 F2). Still not "권장 사항"/"recommendation" (Rightsizing).
    # "권장 구성" 은 정의 뒤에서만 -- 맨 "권장 구성" 은 Rightsizing 의 권장 크기라 "oversized VM 권장 구성 보여줘" 가
    # rightsize 를 읽지 않고 "확인할 곳" 으로 빠졌다(B 리뷰 #523). Rightsizing 말을 unless 에 넣는 길은 "CPU 과다 할당
    # 모범 사례" 같은 문서 질문을 VM 별 Rightsizing 표로 보내고, 판정 쪽 낱말과 사본이 어긋나 버렸다(QA).
    # "권장 구성" only after a definition: bare, it is Rightsizing's recommended size (B review on #523). Cancelling on
    # Rightsizing words instead sent document questions ("CPU 과다 할당 모범 사례") to the per-VM table and copied a
    # word list that already drifted from the detector (QA).
    # 정의·알림 뒤 몇 글자 안의 "권장 구성" 은 패턴으로 -- 낱말 셋("정의 권장 구성" 등)으로는 "알림 정의에 대한 권장 구성",
    # "alert definitions 권장 구성" 이 다시 정의 목록을 읽었다(셋째 QA). 대상 없는 "vSAN 권장 구성" 은 받지 않는다(한계).
    # A pattern for "권장 구성" a few letters after a definition or alert word: three fixed phrases missed "에 대한" and
    # the plural (third QA). A bare "vSAN 권장 구성" is left out (accepted limit).
    Topic(key="best_practice",
          words=["모범 사례", "베스트 프랙티스", "best practice", "best practices", "작성 요령", "설계 원칙",
                 "guideline", "guidelines"],
          owner="",
          bounded=True,
          no_names=True,
          unless=["위반", "위배", "준수", "미충족", "미흡", "맞지 않", "맞지않", "따르지 않", "따르지않", "안 지킨",
                  # 맨 "점검·대비·기준으로" 는 넣지 않는다 — "DR 대비 …", "알림 정의 점검 모범 사례" 는 문서 질문이다(넷째 QA).
                  # Not bare 점검·대비·기준으로: "DR 대비 …" and "점검 모범 사례" are document questions (fourth QA).
                  "안지킨", "어긋", "벗어", "부적합", "점검해", "대비 현재", "현재 설정", "violation", "compliance", "compliant",
                  "컴플라이언스", "규정", "점수", "score",
                  # 이 환경이 모범 사례에 맞는지 묻는 어미 -- "HA 설정 best practice 맞아?", "NSX Manager 백업 모범 사례대로
                  # 되고 있어?" 가 HA 판단·백업 기록 대신 "확인할 곳" 으로 빠졌다(관리자 QA #522 F1).
                  # Endings that ask whether this environment follows the practice: HA and backup sentences lost their
                  # data to "where to check" (admin QA on #522 F1).
                  "대로", "맞아", "맞는지", "맞나", "괜찮", "되어 있", "되어있", "돼 있", "돼있", "됐어", "됐는지",
                  "되고 있", "되고있", "관점에서",
                  # 날짜로 대상을 고르는 꼴과 "가장 시급" 만 -- "30일 이내 만료 인증서 모범 사례 기준으로 있어?" 가 인증서
                  # 목록 대신 막다른 "확인할 곳" 이었다(관리자 QA #522 남은 것, B 리뷰 #523). "만료된·만료 예정·우선순위" 는
                  # 넣지 않는다 -- "만료된 인증서 교체 모범 사례" 는 문서 질문이다(QA). 나머지는 이 판정을 환경 경로 뒤로
                  # 옮기는 구조 변경(후속 이슈)이 맡는다.
                  # Only a date window and "가장 시급": the expiring-certificates sentence got a dead-end pointer. Not
                  # "만료된"/"우선순위": "만료된 인증서 교체 모범 사례" is a document question (QA). The rest is the follow-up
                  # that moves this check after the environment routes.
                  "이내만료", "가장시급"],
          # "그대로 알려줘" 류만 -- 맨 "그대로" 를 지우면 "HA 설정 모범 사례 그대로야?"(이 환경 질문)도 잃었다(셋째 QA).
          # Only the "그대로 알려줘" kind: removing every "그대로" also lost "…모범 사례 그대로야?" (third QA).
          unless_ignore=["그대로 알려", "그대로 보여", "그대로 정리", "그대로 설명", "그대로 요약", "최대로"],
          # 빈칸은 정의 뒤에서만 -- "알림 있는 VM 권장 구성" 은 알림 걸린 VM 을 묻는다(넷째 QA).
          # The gap only after a definition word: "알림 있는 VM 권장 구성" asks about VMs with alerts (fourth QA).
          # 알림 뒤에는 조사만("알림에 대한 권장 구성", 다섯째 QA) / after an alert word only a particle (fifth QA).
          patterns=[r"(?:정의|definitions?)[^?.!\n]{0,12}권장\s*구성|(?:알림|경보|alerts?|증상|symptoms?)\s*"
                    r"(?:의|에\s*대한|에\s*대해서?|에\s*관한|을\s*위한|를\s*위한)?\s*권장\s*구성"],
          # 코퍼스를 켠 서버에서는 코퍼스를 찾아 본 뒤에 이 답이 나간다 — "검색하지 않는다" 고 하면 거짓이다(QA).
          # On a server with the corpus this reply follows a search that found nothing; do not say "not searched".
          # 확인할 곳은 제품 장으로 일반화하고, 알림 정의는 문서 제목을 댄다 -- "vSAN 암호화 베스트 프랙티스" 가 Operations
          # 장을 가리켰고, 알림 정의 질문에는 찾을 제목이 없었다(관리자 QA #522 F3).
          # Where to check is the product's chapter, and alert definitions get the document title: the vSAN question
          # pointed at the Operations chapter, and the alert-definition answer had no title to look for (F3).
          reply=("모범 사례는 문서가 답할 질문인데, 이 Operations 서버에는 이 질문에 맞는 문서가 없습니다 -- 이 서버가 "
                 "읽는 것은 이 환경의 데이터(지표·알림·용량)입니다. 확인할 곳(Where to check): VCF 9.1 문서"
                 "(techdocs.broadcom.com)의 해당 제품 장 -- 알림·증상 정의는 VCF Operations 장의 'Alert Definition "
                 "Best Practices'. 이 환경의 값이 필요하면 대상과 지표를 말해 주세요(예: '심각한 알림 보여줘').")),
    Topic(key="guest_os",
          words=["게스트 os 명령", "guest command", "파일 업로드", "게스트 안에서",
                 "run script in guest", "게스트 프로세스"],
          owner="vCenter"),
]


# Operations' own vocabulary: the API and UI terms an operator asks the MEANING of, not objects of
# this environment. Asking what one is, what kinds there are, or how two differ is a documentation
# question -- the API has no row for it, so the generic path picked an unrelated operation and
# returned {} with a 200 ("IMMEDIATE 와 CRITICAL 차이 알려줘" -> adapterkinds, QA 2026-11-03).
_TERMS = ("statkey", "stat key", "resourcekind", "resource kind", "adapterkind", "adapter kind",
          "criticality", "심각도", "critical", "immediate", "warning", "information",
          "resourceid", "resource id", "badge", "배지", "symptom", "증상 정의", "alert definition",
          "알림 정의", "알람 정의", "policy", "정책 정의", "슈퍼 메트릭", "super metric")
# What makes it a question about the term rather than a filter by it. "심각도 높은 알림 보여줘" has a
# term and none of these, so it stays a list; "지난주 대비 차이" has one of these and no term, so it
# stays the two-period comparison. Both are needed.
# 목록/리스트 is in here too: "statKey 목록 알려줘" asks the API reference for the list of keys, not
# this environment for rows. Safe only because a term must be present as well -- "VM 목록" and
# "알림 목록" carry no term and keep their route.
_ASKS_MEANING = re.compile(r"차이|종류|의미|무슨\s*뜻|무엇인|뭐야|뭐지|무엇이|설명해|정의가"
                           r"|어떤\s*게\s*있|목록|리스트")

# 심각도 낱말이 알림 명사 바로 앞에 오면("critical 알림 …") 용어가 아니라 인스턴스 필터다 —
# "critical 알림 목록 보여줘" 류 다섯 문장이 목록/뭐야 때문에 문서 게이트로 빠졌다(#335).
# 어순이 가른다: "알림 심각도 종류" (알림 뒤의 심각도)는 여전히 용어 질문이고, 심각도 아닌
# 용어(statKey, 알림 정의 …)가 함께 있으면 이 예외를 적용하지 않는다.
# A severity word directly BEFORE the alert noun is a filter on alert instances, not a
# vocabulary question (#335). Word order tells them apart -- "알림 심각도 종류" (severity after
# the noun) stays a term question -- and the exemption never fires when a non-severity term
# (statKey, alert definition ...) is also present.
_SEVERITY_TERMS = ("criticality", "심각도", "critical", "immediate", "warning", "information")
_ALERT_INSTANCE = re.compile(
    r"(?:criticality|critical|immediate|warning|information|심각도)\s*(?:인|한|의)?\s*"
    r"(?:알림|알람|경보|alerts?)"                 # "critical 알림 목록"
    r"|(?:종류|심각도|단계|레벨)\s*별"             # "심각도 종류별 알림 몇 개야" -- counting instances
    r"|(?:critical|immediate|warning|information|심각도)[^.?!]{0,8}(?:뜬|떴|발생)",  # "warning 뜬"
    re.IGNORECASE)
# 뜻을 묻는 낱말이 있으면 알림 문맥이어도 용어 질문이다 -- "Immediate 알림이 무슨 뜻이야" 가 위 예외로
# 알림 목록이 됐다(PR #356 A 리뷰 P2). 맨 "뭐야" 는 넣지 않는다: "지금 critical 알림 뭐야"·
# "warning 뜬 이유가 뭐야"(#335 원문)는 인스턴스를 묻는다.
# A meaning word keeps the term reading even in alert context (PR #356 review P2). A bare "뭐야" is
# left out on purpose: two of #335's own sentences ask about instances with it.
_DEFINES = re.compile(r"의미|무슨\s*뜻|뜻이|정의|설명|차이|무엇인")


_API_TERMS = ("statkey", "stat key", "resourcekind", "resource kind", "adapterkind", "adapter kind",
              "resourceid", "resource id", "badge", "배지", "슈퍼 메트릭", "super metric")
_API_REFERENCE = Topic(
    key="api_reference", words=[], owner="",
    reply=("Operations API 의 용어(statKey·resourceKind·adapterKind 등)와 그 목록은 이 서버가 답하지 않습니다 -- "
           "확인할 곳(Where to check): VCF Operations UI 의 API 문서(Suite API: https://<Operations>/suite-api/docs/)와 "
           "메트릭 정의 페이지(Configure > Metrics). 실제 값이 필요하면 대상 이름과 지표를 말해 주세요(예: 'esx08 CPU 사용률 추이')."))


def asks_about_a_term(request: str) -> bool:
    """Is the subject one of Operations' own terms, and is the question what it MEANS?"""
    text = (request or "").lower()
    if not _ASKS_MEANING.search(request or ""):
        return False
    matched = [t for t in _TERMS if t in text]
    if not matched:
        return False
    # 심각도 낱말뿐이고 알림 인스턴스 문맥이며 뜻을 묻지 않으면 필터다 — 게이트가 가로채지 않는다 (#335).
    # Severity words only, in alert-instance context, and not asking a meaning: a filter (#335).
    if (all(t in _SEVERITY_TERMS for t in matched) and _ALERT_INSTANCE.search(request or "")
            and not _DEFINES.search(request or "")):
        return False
    return True


# 숫자가 든 대상 이름(tools.py 의 _HEALTH_NAME 과 같은 꼴) / A digit-bearing object name, shaped like tools._HEALTH_NAME.
_NAMED_OBJECT = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z][A-Za-z0-9_.\-]*\d[A-Za-z0-9_.\-]*[A-Za-z0-9]"
                           r"|(?<![A-Za-z0-9])[A-Za-z]+\d(?![A-Za-z0-9])")


# 표준·등급 낱말(RAID5·TLS1.2·AES256·Tier1)도 대상 이름이 아니다 -- 문서 질문을 놓친다(B 리뷰 #523).
def _names_object(request: str) -> bool:
    """A digit-bearing object name in the sentence; product and version words (vcf9, vsphere8, nsx4) are no object,
    shaped like the words tools._alert_name_tokens skips (not a shared list), plus standard and level words (RAID5, TLS1.2, AES256, Tier1) that
    are no object either, hyphenated too (SHA-256, AES-256) -- "vSAN ESA RAID5 모범 사례" lost its document answer.
    The hyphen only for those: esxi-01 and nsx-01 are hosts (B review on #523 and its QA)."""
    return any(not _NOT_A_NAME.fullmatch(m.group(0).lower()) for m in _NAMED_OBJECT.finditer(request or ""))


# A product's version has no leading zero and one or two digits (vcf9, vsphere8, nsx4, esxi8, vcf9.1): esxi01,
# nsx01 and vcf01 are hosts, and "esxi01 HA 모범 사례 알려줘" said "확인할 곳" where "esx01 …" read this
# environment (A review on #522, #658 O-01).
_NOT_A_NAME = re.compile(r"(?:top|bottom|x|pcie|gen|v|l)\d+(?:\.\d+)*[a-z]?"
                         r"|(?:vsphere|vcf|esxi|nsx|vsan)[1-9]\d?(?:\.\d+)*[a-z]?"
                         r"|t\d+|(?:raid|tls|ssl|aes|sha|ipv|tier|ddr)-?\d+(?:\.\d+)*[a-z]?")


# 이 MCP 서버에는 암호화 상태를 읽는 경로가 아직 없다 -- VCF Operations 제품에 값이 없다는 뜻이 아니다. 159 의
# Security Posture Management 는 `vsan-9.encryption-rest` 로 ks-mgmt-cl01 의 at_rest_encryption_enabled 를 읽지만
# internal API 뿐이고(docs/SECURITY-POSTURE-20261111.md, #501), vSAN·VM 객체의 암호화 속성 키는 ops-probe 로 조회한
# 기록이 없다(미검증). vCenter 로 넘기지 않는다 -- vcenter_query 도 이 상태를 읽는 경로가 없어 되돌아오면 핑퐁이
# 된다(#520 과 같은 까닭).
# TOPICS 에 넣지 않는다: 게이트는 모든 경로보다 먼저라, "vSAN 상태랑 암호화 여부"·"암호화 이슈 있어?" 가 vSAN·알림
# 답을 잃었고, 그것을 unless 낱말로 막으니 "암호화 상태 요약" 같은 순수 질문이 다시 흩어졌다(QA 두 번). 대신 예전에
# 비밀번호 표가 가로채던 바로 그 자리(tools 의 비밀번호 검사 뒤)에서만 본다 -- 그 앞의 vSAN·알림·백업·문서 경로는
# main 그대로다.
# This MCP server has no route for encryption state yet -- not the same as VCF Operations lacking the value: on 159
# Security Posture Management reads at_rest_encryption_enabled through `vsan-9.encryption-rest`, but only over the
# internal API (docs/SECURITY-POSTURE-20261111.md, #501), and no ops-probe record looked for an encryption property
# key on the vSAN or VM objects (unverified). No handover: vcenter_query has no route either and would bounce it
# back (#520).
# Not in TOPICS: the gate runs before every route, so "vSAN 상태랑 암호화 여부" and "암호화 이슈 있어?" lost their vSAN
# and alert answers, and cancelling those with unless words scattered plain questions like "암호화 상태 요약" again
# (two QA rounds). It is checked only where the password table used to intercept (after the password test in
# tools) -- the vSAN, alert, backup and document routes ahead of it stay as on main.
ENCRYPTION = Topic(
    key="encryption",
    words=["암호화"],
    owner="",
    reply=("이 MCP 서버(ops_query)에는 암호화 상태를 읽는 경로가 아직 없습니다 -- 읽지 못한 것이지 꺼져 있다는 뜻이 "
           "아닙니다(not read, not off). 확인할 곳(Where to check): VCF Operations 의 Protect > Security Posture "
           "Management(벤치마크가 켜져 있으면 암호화 규칙 결과). vSphere Client 에서는 vSAN 은 클러스터 > 구성 > "
           "vSAN > 서비스, VM 은 요약의 '암호화' 줄, 암호화 키는 vCenter > 구성 > 보안 > 키 공급자. 그 밖의 암호화"
           "(vMotion·호스트·백업·NSX)는 그 제품의 설정 화면. 설정 방법은 문서 질문으로 물어 주세요"
           "(예: 'vSAN 암호화 가이드 문서 알려줘')."))


def asks_encryption(request: str) -> bool:
    """한국어 "암호화" 가 있는가 -- 비밀번호 표가 가로채던 문장이 바로 이것이다("암호" 가 그 안에 있었다).
    영어 encryption·encrypted 는 보지 않는다: main 에서 비밀번호 표로 가지 않았고, 그 자리 뒤의 목록·지표 경로가
    답하던 문장("host CPU 사용률 encryption", VM 이름 "vm-encrypt")을 가렸다(셋째 QA M1·M2).
    The Korean word only -- exactly the sentences the password table took ("암호" sits inside it). The English words
    are left alone: they never reached the password table on main, and matching them hid sentences the list and
    metric routes after this spot answered, and VM names such as "vm-encrypt" (third QA, M1/M2)."""
    return any(w in (request or "") for w in ENCRYPTION.words)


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
    if asks_about_a_term(request):
        # Operations API 자체의 낱말(statKey·resourceKind·adapterKind·resourceId·배지·슈퍼 메트릭)은 vCenter 문서에도
        # 없다. "vCenter MCP (문서 검색)" 으로 넘기니 게이트웨이가 vCenter 로 보냈고, vCenter 는 그 문장을 라이브 검색해
        # 어플라이언스 로컬 계정 "root" 를 답했다(#344, 159 11-06). 넘길 곳 없이 어디서 보는지만 말한다.
        # Operations' own API words are in no vCenter document: handed over, vCenter searched the sentence live
        # and answered the appliance's local account "root" (#344, 159). Name no owner; say where to look.
        low = (request or "").lower()
        if any(t in low for t in _API_TERMS):
            return _API_REFERENCE
        return next(t for t in TOPICS if t.key == "documentation")
    low = (request or "").lower()
    text = re.sub(r"[^a-z0-9가-힣]+", "", low)
    for topic in TOPICS:
        plain = text
        for w in topic.unless_ignore:
            plain = plain.replace(_strip(w), "")
        if any(_strip(w) in plain for w in topic.unless):
            continue
        if topic.no_names and _names_object(request):
            continue
        if topic.bounded:
            if any(_bounded(w).search(low) for w in topic.words):
                return topic
        elif any(_strip(w) in text for w in topic.words):
            return topic
        # 패턴은 원문에서. 글자만 남기면 "vSphere CC 인증" 의 cc 앞이 e 가 되어 ECC 가드에 함께 걸렸다
        # (QA 2026-11-03, F1). Patterns read the original text, not the letters-only form.
        if any(re.search(p, (request or "").lower()) for p in topic.patterns):
            return topic
    return None


def certification_topic(request: str) -> Optional[Topic]:
    """The security-certification topic when the sentence asks about CC / 보안기능확인서 / CSAP, else None."""
    topic = next(t for t in TOPICS if t.key == "security-certification")
    text = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    if any(re.sub(r"[^a-z0-9가-힣]+", "", w.lower()) in text for w in topic.words):
        return topic
    return topic if any(re.search(p, (request or "").lower()) for p in topic.patterns) else None


def _strip(word: str) -> str:
    return re.sub(r"[^a-z0-9가-힣]+", "", word.lower())


def _bounded(word: str) -> "re.Pattern[str]":
    """낱말을 띄어쓰기·하이픈 무관하게, 그러나 ASCII 이름 조각 안에서는 찾지 않는 패턴.

    "edge cluster" -> edge[^a-z0-9가-힣]*cluster; ASCII 로 시작하면 앞에 영숫자가, 끝나면 뒤에 영숫자·하이픈이
    없어야 한다("tier1-web01", "frontier1", "acknowledge cluster", "nsx-edge-node-01" 은 걸리지 않고 "edge-cluster",
    "NSX엣지", "NSX-Edge 클러스터" 는 걸린다 -- 앞의 하이픈은 "NSX-Edge" 표기라 막지 않는다, QA 2차 11-04).
    Match across spacing and hyphens, but not inside an ASCII name fragment; a hyphen before is "NSX-Edge".
    """
    parts = re.findall(r"[a-z0-9]+|[가-힣]+", word.lower())
    body = r"[^a-z0-9가-힣]*".join(re.escape(p) for p in parts)
    head = r"(?<![a-z0-9])" if parts and parts[0][0].isascii() else ""
    tail = r"(?![a-z0-9-])" if parts and parts[-1][-1].isascii() else ""
    return re.compile(head + body + tail)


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
    if topic.reply:
        # 소유 제품이 없는 주제: 어디로 넘기라고 하지 않고 확인 방법만 그대로 옮기게 한다.
        # A subject no product owns: pass the how-to-check sentence through, name no owner.
        return {
            "error": "not_available_yet",
            "topic": topic.key,
            "suggested_reply": topic.reply,
            # 주제마다 짐작하지 말아야 할 것이 다르다: 암호화 답에 인증 주제의 "certified" 문장이 그대로 나갔다(리뷰 R598-1).
            # What must not be guessed differs by subject: the encryption answer carried the certification sentence.
            "next_step": ("Print `suggested_reply` as it is. Do not name a product as the owner, do not call "
                          "another tool, and do not state or guess "
                          + ("whether encryption is on or off: it was not read." if topic.key == "encryption"
                             else "whether the product is certified.")),
        }
    return {
        "error": "not_available_yet",
        "topic": topic.key,
        "owner": topic.owner,
        "when": topic.when,
        # 확인할 곳을 먼저, 부정문 없이 숫자로. "…가 가지고 있어 이 서버로는 답할 수 없습니다"
        # 를 gemma 가 "…가 가용해야 이 서비스가 제공할 수 있는 답변입니다" 로 바꾸고 지어낸
        # 문장까지 붙였다(2026-10-12 캡처 11번).
        "suggested_reply": (f"확인할 곳(Where to check): {topic.owner}. "
                            + (topic.second or "VCF Operations에 있는 이 정보: 0건(not in Operations).")
                            + (f" 연결 예정(planned): {topic.when}." if topic.when else "")),
        "next_step": ("Tell the user which product owns this. Do not guess a "
                      "number and do not substitute a different metric."),
    }
