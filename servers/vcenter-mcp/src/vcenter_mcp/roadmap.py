"""지금 제공하지 않는 주제를 알아보고, 어느 제품이 맡을지 알려준다.

vCenter REST API 에는 성능 카운터도 알람도 없다. 그런 질문이 들어오면 지금까지는
검색이 엉뚱한 오퍼레이션을 골라 호출했다가 빈손으로 돌아왔고, 모델은 남은 스텝을
다른 도구를 시도하는 데 썼다. 사용자는 "오류"만 봤다.

없는 것을 없다고 먼저 말하는 편이 낫다. 어느 제품이 그 질문을 맡게 되는지까지
알려주면, 답이 안 되는 상황이 로드맵 안내가 된다.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional


class Topic:
    """One subject this server refuses to answer, and the product that owns it.

    The TOPICS table below is exactly that: the list of things the server
    says up front it cannot answer, each paired with the VCF product that
    will answer it in a later version.
    """

    def __init__(self, key: str, product: str, covers: str,
                 triggers: List[str], reply_ko: str, docs_first: bool = False,
                 patterns: Optional[List[str]] = None, note: str = ""):
        """Define an out-of-scope subject and the reply that names its owner.

        Args:
            key: Stable identifier for the subject. A fleet query that can
                genuinely answer this subject lists the same key in its
                `covers_topics`, which is what lets it past the gate.
            product: Product that owns the subject; returned as `owned_by`.
            covers: Short description of the subject; returned as `topic`.
            triggers: Substrings that classify a request as this subject.
                Matching is done on normalised text, so any single one is
                enough to block the request.
            reply_ko: The Korean sentence the model is told to relay as it
                is, instead of calling another tool or guessing a value.
            patterns: Regexes matched against the normalised text, for triggers
                a plain substring cannot express. "cc인증" as a substring is
                also the tail of "ecc인증서" -- an elliptic-curve certificate,
                which IS this server's subject -- so it needs a boundary
                (NSX had the same collision, #219).
            docs_first: True when a documentation question on this subject
                ("비밀번호 순환은 어떻게 해?") is better handed to the
                knowledge base than refused: the gate then yields to the
                external-KB hand-over for sentences that read as
                documentation questions. False keeps the old behaviour,
                where a metrics question phrased as "why" is still refused.
        """
        self.docs_first = docs_first
        self.key = key
        self.product = product
        self.covers = covers
        self.triggers = triggers
        self.reply_ko = reply_ko
        self.patterns = [re.compile(x) for x in (patterns or [])]
        # The instruction beside a reply no product owns; "" keeps the certification one.
        self.note = note


# 할당량(개수·크기·용량)은 지금도 조회된다. 아래 단어는 전부 "사용률·추이·경보"
# 쪽이어야 한다. 'CPU' 나 '메모리' 만으로는 절대 걸리지 않게 한다.
# The sentences nsx_query answers with its tier0_uplinks and edge_drops (nsx_mcp/uplinks.py): every word is one of these.
_LIVE_ASK = (r"(?:지금|현재|nsx|show|check|the|상태|현황|정보|status|state|있어요?|있나요?|있는지|거"
             r"|(?:보여|알려|확인해|조회해|점검해)\s*(?:줘요?|주세요)|어때요?)")
_LIVE_T0 = r"(?:t0|tier[\s-]*0|티어[\s-]*0)(?:-[a-z0-9][a-z0-9._-]*)?(?![a-z0-9])"


def _only(subject: str, asked: str, beside: str) -> "re.Pattern[str]":
    word = rf"(?:{subject}|{asked}|{beside}|{_LIVE_ASK})(?:의|은|는|이|가|을|를|에서|에)?"
    return re.compile(rf"^(?=.*(?:{subject}))(?=.*(?:{asked}))\s*{word}(?:[\s?!.]*{word})*[\s?!.]*$")


NSX_UPLINKS = _only(_LIVE_T0, r"업\s*링크|uplinks?", r"게이트웨이|gateway|라우터|인터페이스|interfaces?|다운된|다운|down|목록|ip|정상이야|정상")
NSX_EDGE_DROPS = _only(r"엣지|에지|edge", r"드롭|드랍|drops?|손실|유실|loss",
                   r"노드별|노드|nodes?|패킷|packets?|카운터|counters?|통계|수|발생하고|발생해")

# "BGP 세션이 계속 flap 해" (#1170 Q-5): a session going up and down, and nothing else in the sentence. BGP is a gateway's, and the
# article about it (KB 322408) is in the NSX server's documents only; this server's nearest page was about changing an ASN.
NSX_BGP_FLAP = re.compile(
    r"^\s*(?:nsx\s*(?:의\s*)?)?bgp\s*(?:세션|피어|네이버|이웃|연결|sessions?|peers?|neighbou?rs?)?\s*(?:이|가|은|는)?\s*(?:계속|자꾸|자주|또|반복해서|keeps?)?\s*"
    r"(?:flap(?:s|ping)?|플랩|플래핑)\s*(?:해요?|돼요?|됨|함|중|이야|하네|되네|하고\s*있어|되고\s*있어|현상)?\s*(?:원인|왜\s*그래|이유)?\s*[?.!~？]*\s*$", re.I)
HCX_STATE = re.compile(
    r"^(?=.*(?:실패|오류|에러|fail|상태|현황|진행|있))\s*(?:(?:지금|현재|오늘|어제|그제|그저께|(?:지지난|지난|이번)\s*(?:주말?|달)|(?:지난|최근)(?:\s*(?:\d+\s*(?:분|시간|일|주일?|개월)|하루|일주일|한\s*달))?)"
    r"\s*(?:동안|간|에|의|부터)?\s*)?(?:vmware\s*)?hcx\s*(?:의\s*)?(?:마이그레이션|migrations?)\s*(?:작업|진행\s*(?:상황|상태|현황|중(?:인\s*(?:것|거|게|건|작업))?)|상태|현황|중에?)?\s*(?:이|가|은|는)?\s*"
    r"(?:(?:실패|오류|에러|fail(?:ed|ures?)?)\s*(?:한|된|난)?\s*(?:것|거|게|건|작업|상태|목록|현황|이력|내역)?\s*(?:이|가|은|는)?\s*)?"
    r"(?:있(?:었)?어요?|있(?:었)?나요?|있(?:었)?는지|있니|했어요?|됐어요?|났어요?|어때요?|(?:보여|알려|확인해|조회해)\s*(?:줘요?|주세요))?\s*[?.!~？]*\s*$", re.I)

TOPICS: List[Topic] = [
    # 제품의 보안 인증(CC 인증·보안기능확인서·CSAP)은 매년 KISA 에 직접 받아 처리하는 서류이고
    # 어느 제품의 API 에도 없다. 전에는 여기 걸리지 않아 일반 no_match 로 떨어졌고, 그 안내문이
    # "이 항목은 대상 하나 단위로 조회합니다. 이름을 함께 말해 주세요 (예: bvx-dev 디스크 목록
    # 보여줘)" 여서 인증 제도 질문에 VM 이름을 요구했다(QA 교차 확인, 2026-11-03, #230).
    # NSX 쪽(nsx_mcp/topics.py 의 security-certification)과 같은 답을 주되, 소유 제품은 말하지
    # 않는다 -- 어느 제품도 들고 있는 것이 아니다.
    # "cc인증" 은 "ecc인증서"(타원곡선 인증서, 이 서버의 주제다)의 꼬리이기도 하므로 경계를 둔
    # 패턴으로 넣는다. NSX 에서 같은 충돌로 회귀가 났다(#219).
    # The certification scheme is obtained from KISA each year and is in no product's API.
    Topic(
        key="security-certification",
        product="",
        covers="제품의 보안 인증(CC 인증·보안기능확인서·CSAP)",
        triggers=["보안기능확인서", "공통평가기준", "commoncriteria",
                  "csap취득", "csap인증서", "국정원검증", "검증필암호", "암호모듈검증", "kcmvp"],
        patterns=[r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*인증", r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*certification",
                  r"csap\s*인증\s*(?:받|현황|여부|취득|유효|만료|상태)"],
        reply_ko=("제품의 보안 인증(CC 인증·보안기능확인서·CSAP)은 이 서버가 답하지 않습니다 — 장비 API 나 "
                  "제품 매뉴얼에 있는 값이 아니라, 매년 인증기관을 통해 직접 발급·갱신하는 서류입니다.\n\n"
                  "확인 방법:\n"
                  "1. 국내 보안기능확인서·CC 인증: KISA(한국인터넷진흥원) 인증 절차로 직접 확인·신청합니다. "
                  "발급 이력과 유효기간은 그 인증서 원본이 기준입니다.\n"
                  "2. 국제 Common Criteria 인증 범위·버전: Broadcom 담당 영업 또는 기술 담당자에게 "
                  "해당 제품·버전의 인증 현황 자료를 요청하세요.\n"
                  # "로그" 를 뺐다 -- 이 서버는 로그를 읽지 않고 로그·이벤트 주제는 Logs 로 넘긴다.
                  # 안내문이 로그도 답한다고 말하면 그 다음 질문이 틀린 제품으로 간다(QA 2026-11-03, F11).
                  # Dropped "로그": this server hands log questions to Logs.
                  "3. 이 서버는 이 환경의 구성·상태만 답합니다(예: \"ESXi 호스트 목록\", "
                  "\"클러스터 현황\", \"데이터스토어 용량\"). 로그는 Operations for Logs 가 답합니다."),
    ),
    # 이름을 대고 부른 제품. 문서 질문은 이 게이트 앞에서 KB 가 먼저 답하므로
    # ("VCF Operations 업그레이드 순서") 여기 걸리지 않는다. 걸리는 것은
    # "Operations 에서 보는 VM 목록" 처럼 저쪽 서버의 화면을 물은 것이다.
    Topic(
        key="ops_product",
        product="VCF Operations",
        covers="VCF Operations 화면과 데이터",
        triggers=["operations", "오퍼레이션스", "vrops"],
        reply_ko=("VCF Operations 가 보여 주는 값은 이 서버가 아니라 VCF "
                  "Operations 서버가 답합니다."),
    ),
    Topic(
        key="performance",
        product="VCF Operations",
        covers="성능 지표, 사용률, 용량 분석",
        triggers=[
            "사용률", "사용량", "점유율", "utilization", "usage",
            "anomaly", "anomalies", "이상징후", "이상 징후",
            "성능", "performance", "iops", "latency", "지연", "레이턴시",
            "처리량", "throughput", "cpuready", "ready", "costop",
            "ballooning", "벌루닝", "스왑", "swap",
        ],
        reply_ko=("성능 지표와 이상 징후 판단은 vCenter API가 제공하지 않아 지금은 "
                  "조회할 수 없습니다. CPU 개수나 메모리 크기 같은 할당량, 전원 상태, "
                  "연결 상태는 조회됩니다. 사용률과 성능 추이, 이상 탐지는 "
                  "VCF Operations 서버(ops_query)가 답합니다."),
    ),
    # The CURRENT state of a vSAN cluster is Operations' (health, capacity,
    # resync, its picture); this server runs only the maintenance-mode
    # pre-check and lists vSAN datastores. "vSAN 구성도" was no_match
    # (QA 2 on #14, 2026-10-20).
    Topic(
        key="vsan",
        product="VCF Operations",
        covers="vSAN 클러스터 상태, 헬스, 용량, 리싱크, 구성도",
        triggers=["vsan구성도", "vsan토폴로지", "vsantopology", "vsan상태", "vsan헬스",
                  "vsanhealth", "vsan용량", "vsan성능", "리싱크", "resync", "vsan클러스터상태",
                  "vsan클러스터구성", "vsan스택",
                  # sweep 원문 4번 (A's M2 on #165): "사용률 70% 초과 … 리빌드 용량 부족 … 리스크 점검" 은 예약
                  # 용량(Slack)·재구축 여유 -- Operations 의 vsan_groups 표가 답이고, 여기선 데이터스토어 표로 갔다.
                  "리빌드용량", "리빌드여유", "리빌드공간", "rebuild용량", "rebuildcapacity", "재구축용량",
                  "재구축여유"],
        reply_ko=("vSAN 클러스터의 현재 상태(헬스·용량·리싱크·성능)와 구성도는 VCF Operations "
                  "서버(ops_query)가 답합니다. 이 서버는 vSAN 유지보수 모드 사전 점검"
                  "(\"esx08 유지보수 모드로 넣으면 데이터 이동량은?\")과 vSAN 데이터스토어 목록만 다룹니다."),
        docs_first=True,
    ),
    Topic(
        key="alerts",
        product="VCF Operations",
        covers="경보, 알람, 심각도",
        triggers=["알람", "알럿", "알림", "경보", "alert", "alarm", "심각도",
                  "severity", "warning", "경고 목록", "health 점수", "risk",
                  "efficiency"],
        # vCenter's own triggered alarms answer here ("vCenter 알람 보여줘",
        # tools.asks_vcenter_alarms, issue #24); the severity / risk / trend
        # questions are still Operations'.
        reply_ko=("심각도·위험도·추이가 붙은 알림 분석은 VCF Operations 서버(ops_query)가 답합니다. "
                  "vCenter 자체가 올린 알람은 \"vCenter 알람 보여줘\" 로 볼 수 있습니다."),
    ),
    Topic(
        key="trend",
        product="VCF Operations",
        covers="추이, 이력, 시계열",
        # Time words alone ("지난주", "최근 24시간", "실시간", "최신") are NOT
        # triggers: "최근 24시간 안에 생성된 VM" and "최신 스냅샷" are
        # current facts vCenter holds. Only a trend/history subject sends
        # the question to VCF Operations (2026-10-13).
        triggers=["추이", "추세", "시계열", "이력", "히스토리", "trend", "history",
                  "시간대별", "늘어난", "증가량", "대비"],
        reply_ko=("과거 시점의 값이나 추이는 vCenter API가 제공하지 않아 지금은 "
                  "조회할 수 없습니다. 현재 상태는 조회됩니다. "
                  "시계열 데이터는 VCF Operations 서버(ops_query)가 답합니다."),
    ),
    Topic(
        key="events",
        product="VCF Operations for Logs",
        covers="로그, 이벤트",
        triggers=["로그", "log", "syslog", "이벤트 조회", "event 조회",
                  "무슨 일이 있었", "언제 재시작"],
        reply_ko=("로그와 이벤트는 vCenter API가 제공하지 않아 지금은 조회할 수 "
                  "없습니다. VCF Operations for Logs 를 가진 ops 서버(ops_query)가 답합니다."),
    ),
    Topic(
        key="netflow",
        product="VCF Operations for Networks",
        covers="네트워크 흐름, 토폴로지",
        triggers=["트래픽", "플로우", "flow", "netflow", "토폴로지", "topology",
                  "통신 경로", "패킷"],
        reply_ko=("네트워크 흐름과 토폴로지는 vCenter API가 제공하지 않아 지금은 "
                  "조회할 수 없습니다. 포트그룹과 네트워크 목록은 조회됩니다. "
                  "흐름 분석은 VCF Operations for Networks 를 가진 ops 서버(ops_query)가 답합니다."),
    ),
    # 서비스 계정 비밀번호의 만료·순환은 VCF Operations(플릿 관리의 비밀번호
    # 관리)가 들고 있다. vCenter REST 에는 계정 만료일이 없고, 여기서 찾으면
    # "대상 하나 단위로 조회합니다" 같은 엉뚱한 안내가 나갔다(2026-10-08).
    # "암호 변경 절차" 같은 문서 질문은 KB 가 이 게이트보다 먼저 답한다.
    # "인증서 만료" 는 vCenter 몫이라 "만료" 하나로는 걸리지 않게 한다.
    Topic(
        key="credentials",
        product="VCF Operations",
        covers="서비스 계정 비밀번호 만료와 순환",
        triggers=["패스워드", "비밀번호", "password", "암호 만료", "암호 순환",
                  "계정 만료", "서비스 계정", "service account", "credential",
                  "자격 증명", "자격증명", "rotation", "rotate"],
        reply_ko=("서비스 계정의 비밀번호 만료와 순환은 vCenter API가 제공하지 않아 "
                  "이 서버는 조회할 수 없습니다. 계정 비밀번호 관리는 VCF Operations "
                  "(플릿 관리 > 비밀번호 관리)가 다루는 영역입니다."),
        docs_first=True,
    ),
    # GPU 와 vGPU 프로파일. vCenter REST 에는 vGPU 항목이 없어 호스트 목록을
    # 내밀고 "없다" 고 답했다(2026-10-08). 호스트별 GPU 사용률과 vGPU 메트릭은
    # VCF Operations 9 의 GPU 대시보드가 보여 준다.
    Topic(
        key="gpu",
        product="VCF Operations",
        covers="GPU, vGPU 프로파일과 사용률",
        triggers=["gpu", "vgpu", "그래픽 카드", "그래픽카드"],
        reply_ko=("GPU 장치와 vGPU 프로파일 현황은 vCenter API가 제공하지 않아 이 "
                  "서버는 조회할 수 없습니다. 호스트별 GPU 사용률과 vGPU 메트릭은 "
                  "VCF Operations가 다루는 영역이며, 프로파일 할당 현황은 vSphere "
                  "Client의 클러스터 > vGPU 프로파일 사용률 화면에서도 볼 수 "
                  "있습니다."),
        docs_first=True,
    ),
    # 환경 진단: "가장 시급한 개선 항목", "이번 주 이슈와 조치 현황". 구성 조회로는
    # 답이 안 되는 평가 질문이라 모델이 도구를 안 부르고 제멋대로(한 번은 영어로)
    # 거절했다(2026-10-08). 서버가 같은 한국어 문장으로 거절하게 한다.
    Topic(
        key="assessment",
        product="VCF Operations",
        covers="환경 진단, 개선 권고, 이슈와 조치 현황",
        # "이슈" 하나로는 안 된다: "VCF 9.1 에서 알려진 이슈" 는 문서 질문이다.
        triggers=["개선 항목", "개선점", "개선 사항", "시급한", "이슈와 조치",
                  "이슈 현황", "이슈 요약", "이슈를 요약", "조치 현황", "조치 내역",
                  "장애 추이", "장애 이력", "장애 현황", "인시던트", "incident",
                  "권고 사항", "권고사항", "건강 상태", "health score",
                  "헬스 스코어", "진단해"],
        reply_ko=("환경 진단과 개선 권고, 이슈·조치 현황은 vCenter API가 제공하지 "
                  "않아 이 서버는 답할 수 없습니다. 구성 상태(VM, 호스트, "
                  "데이터스토어)는 조회됩니다. 진단과 권고, 알림 이력은 VCF "
                  "Operations가 다루는 영역입니다."),
    ),
    Topic(
        # VKS lives in the VCF Operations server (ops_query answers it), so
        # this is a redirect like the Operations topics above. The words are
        # the Kubernetes ones only: "워크로드 도메인" and "컨테이너 라이브러리"
        # are vCenter/VCF subjects and went here by mistake (BACKLOG #75).
        key="kubernetes",
        product="VCF Operations (VKS)",
        covers="쿠버네티스 클러스터, 슈퍼바이저, 네임스페이스, 파드",
        triggers=["쿠버네티스", "kubernetes", "k8s", "vks", "supervisor",
                  "슈퍼바이저", "네임스페이스", "namespace", "파드", "pod",
                  "tkr", "tanzu", "컨테이너 이미지", "container image"],
        reply_ko=("쿠버네티스(VKS) 상태는 이 서버가 다루지 않습니다. "
                  "VCF Operations 서버(ops_query)가 답합니다."),
    ),
    Topic(
        # NSX-only products whose documents live in the NSX server's KB
        # alone: "NAPP 를 강제로 제거하는 방법" went to vcenter_query and
        # was answered from a VCF manual page about removing hosts (KB
        # 313953 is on nsx_query, 2026-10-19). Checked BEFORE this server's
        # own KB, unlike the topics above.
        key="nsx_only",
        product="NSX (nsx-mcp)",
        covers="NSX Application Platform(NAPP), NSX Intelligence, NSX Federation, NSX 토폴로지 그림",
        # "NSX 토폴로지 그려줘" is nsx_query's chart (T0 -> T1 -> segments,
        # BACKLOG #103, 2026-10-20); vCenter has no such picture.
        triggers=["napp", "nsx application platform", "nsx intelligence",
                  "nsx federation", "global manager", "글로벌 매니저",
                  "nsx 토폴로지", "nsx topology", "nsx 구성도", "nsx 네트워크 토폴로지",
                  "nsx 네트워크 구성도",
                  # The Edge cluster PICTURE is NSX's (its member edge nodes):
                  # "Edge 클러스터 구성도" drew the vSphere chart and "NSX Edge 클러스터
                  # 구성도" listed vSphere clusters (157, 2026-10-20). Only the
                  # drawing words: "NSX Edge 클러스터 배포 요구사항" stays a document.
                  "edge 클러스터 구성도", "엣지 클러스터 구성도", "에지 클러스터 구성도",
                  "edge 클러스터 토폴로지", "엣지 클러스터 토폴로지", "에지 클러스터 토폴로지",
                  "edge cluster topology", "edge cluster diagram"],
        reply_ko=("NSX Application Platform·Intelligence·Federation 문서, NSX 토폴로지 그림과 "
                  "Edge 클러스터 구성도는 NSX 서버(nsx_query)가 답합니다."),
    ),
    Topic(
        # "T0 업링크 상태 보여줘" (#1170 Q-2, asked of this tool on 159) was the hosts' vmnic table with their physical
        # switches: 업링크 is that table's word. A Tier-0's uplink and an Edge node's drops are NSX's. Anchored patterns
        # over known words only (NSX_UPLINKS, NSX_EDGE_DROPS), so "T0 가 쓰는 호스트 vmnic 상태" and "호스트 업링크 상태" stay here.
        key="nsx_uplinks",
        product="NSX (nsx-mcp)",
        covers="NSX Tier-0 업링크 인터페이스 상태",
        triggers=[],
        patterns=[NSX_UPLINKS],
        # The reply when no NSX server is connected: what was not read, and the uplinks this server does read.
        reply_ko=("Tier-0 게이트웨이의 업링크는 NSX 가 답하는데 NSX 서버(nsx_query)가 연결돼 있지 않아 읽지 못했습니다. "
                  "ESXi 호스트의 물리 업링크는 \"호스트 업링크 상태 보여줘\" 로 볼 수 있습니다."),
    ),
    Topic(
        key="nsx_edge_drops",
        product="NSX (nsx-mcp)",
        covers="NSX Edge 노드 패킷 드롭",
        triggers=[],
        patterns=[NSX_EDGE_DROPS],
        reply_ko=("Edge 노드의 패킷 드롭은 NSX 가 답하는데 NSX 서버(nsx_query)가 연결돼 있지 않아 읽지 못했습니다. "
                  "ESXi 호스트의 물리 NIC 은 \"호스트 NIC 패킷 드롭 있어?\" 로 볼 수 있습니다."),
    ),
    Topic(
        key="nsx_bgp_flap",
        product="NSX (nsx-mcp)",
        covers="NSX BGP 세션 flap",
        triggers=[],
        patterns=[NSX_BGP_FLAP],
        reply_ko=("BGP 세션은 NSX 가 다루는데 NSX 서버(nsx_query)가 연결돼 있지 않아 찾아보지 못했습니다. 볼 곳: NSX Manager 의 "
                  "Networking > Tier-0 Gateways > BGP."),
    ),
    Topic(
        # "HCX 마이그레이션 실패 있어?" (#1170 Q-7) asks whether one failed, and the documents answered with how to import migration
        # waves. HCX's migrations are in no vCenter task record (vmotion_tasks._OTHER_MIGRATION): said as not read, not as none.
        # The pattern is the whole sentence, so a how-to, a cause or a second subject still goes to the documents.
        key="hcx_state",
        product="HCX Manager",
        covers="HCX 마이그레이션의 실패·진행 상태",
        triggers=[],
        patterns=[HCX_STATE],
        reply_ko=("확인할 곳(Where to check): HCX Manager 의 마이그레이션 화면(HCX > Migration). HCX 마이그레이션의 실패·진행 상태는 이 서버가 "
                  "읽지 못합니다(not read) — 실패가 없다는 뜻이 아닙니다. 실패·취소된 것을 다루는 절차는 \"Managing Failed or Canceled Migrations 문서 보여줘\" 로 볼 수 있습니다."),
    ),
    # 암호화 상태(vSAN 저장 데이터·VM·키 공급자)는 이 서버가 읽는 경로가 아직 없다 -- 읽지 못한 것이지 꺼진 것이
    # 아니다. "vSAN 암호화 켜져 있어?" 가 API 검색으로 흘러 어플라이언스 로컬 계정 목록(root, "1대를 표시합니다.")을
    # 냈다(#603, 159 11-13). Ops 도 같은 문장을 비밀번호 표로 답했고(#517) #598 에서 같은 말로 고친다 -- 두 도구가 같은
    # 말을 하게 문구를 맞춘다. 소유 제품은 말하지 않는다: Ops 도 이 값을 읽지 못하고, 넘기면 되돌아온다(#520 의 핑퐁).
    # 문서 질문("VM 암호화 방법 알려줘")은 KB 가 먼저 답하고, 문서가 없어도 이 답이 아니라 "찾지 못함" 이다(tools).
    # 한국어 "암호화" 만: 영어 encrypt 는 VM 이름("vm-encrypt")에 걸린다(#598 셋째 QA 와 같은 까닭).
    # Encryption state is not read by this server yet (not read, not off); it fell into the API search and came back
    # as the appliance's local accounts (#603). Same wording as Operations' answer (#598); no owner is named.
    # Last in the table: a sentence with another topic too ("vSAN 상태랑 암호화 여부") keeps that topic's hand-over.
    Topic(
        key="encryption",
        product="",
        covers="암호화 상태(vSAN 저장 데이터·VM·키 공급자)",
        triggers=["암호화", "인크립션"],
        # 영어는 상태를 묻는 말이 같이 있을 때만: "vSAN encryption 켜져 있어?", "is vSAN encryption enabled?",
        # "list encrypted VMs" (관리자 QA 607-2 -- 한영 혼용은 운영자가 흔히 쓰는 꼴이다). 이름 속 "vm-encrypt" 와
        # 스토리지 정책 이름 "VM Encryption Policy" 는 상태 질문이 아니다(경계 글자, 그리고 tools 의 정책 문장 제외).
        # English only beside a word asking for state (admin QA 607-2: mixed Korean/English is how operators type).
        # "vm-encrypt" in a name and the storage policy "VM Encryption Policy" are not state questions.
        patterns=[r"(?<![a-z0-9_.\-])encryption(?![a-z0-9_.\-])(?=.*(?:켜져|꺼져|켜졌|꺼졌|상태|여부|활성|적용\s*(?:됐|돼|되)"
                  r"|enabled|disabled|turned\s+o[nf]|status|\bon\b|\boff\b))",
                  r"(?:\bis\b|\bare\b).*(?<![a-z0-9_.\-])(?:encryption|encrypted)(?![a-z0-9_.\-])",
                  r"(?<![a-z0-9_.\-])encrypted(?![a-z0-9_.\-])\s*(?:vms?|virtual\s+machines?|가상\s*머신|목록)"],
        reply_ko=("이 MCP 서버(vcenter_query)에는 암호화 상태를 읽는 경로가 아직 없습니다 -- 읽지 못한 것이지 꺼져 "
                  "있다는 뜻이 아닙니다(not read, not off). 확인할 곳(Where to check): vSphere Client 에서 vSAN 은 "
                  "클러스터 > 구성 > vSAN > 서비스, VM 은 요약의 '암호화' 줄, 암호화 키는 vCenter > 구성 > 보안 > 키 "
                  "공급자. VCF Operations 의 Protect > Security Posture Management(벤치마크가 켜져 있으면 암호화 규칙 "
                  "결과). 그 밖의 암호화(vMotion·호스트·백업·NSX)는 그 제품의 설정 화면. 설정 방법은 문서 질문으로 물어 "
                  "주세요(예: 'vSAN 암호화 가이드 문서 알려줘')."),
        note=("Print `suggested_reply` as it is. Do not call another tool, and do not state or guess whether "
              "encryption is on or off: it was not read."),
    ),
]
NSX_TOOL = "nsx_query"


def _normalise(text: str) -> str:
    """Reduce text to lowercase letters, digits and Hangul.

    Args:
        text: A request sentence, or one trigger word.

    Returns:
        The text lower-cased with spacing and punctuation removed, so that
        "이상 징후" and "이상징후" compare equal.
    """
    return re.sub(r"[^a-z0-9가-힣]+", "", text.lower())


_LOG_LOCATION = re.compile(r"로그\s*(파일|경로|위치)|로그\s*(는|를|가)?\s*어디|log\s*(file|path|location)|"
                           r"vmkernel\.log|hostd\.log|vpxd\.log", re.I)


def unsupported_topic(request: str) -> Optional[Topic]:
    """이 서버가 답할 수 없는 주제면 그 정의를 돌려준다.

    TOPICS is the table of subjects this server refuses to answer together
    with the product that owns each one, and this is the gate in front of it.

    Args:
        request: The user's sentence; empty text never matches.

    Returns:
        The first Topic whose normalised trigger occurs anywhere in the
        normalised request, or None when the request is in scope. A caller
        that has already matched a fleet query must still let the request
        through when the Topic's `key` appears in that query's
        `covers_topics`: that field is the per-query override saying the SDK
        path really does answer this subject, and it reopens the gate for it.
    """
    if not request:
        return None
    glued = _normalise(request)
    # Where a log FILE lives is documentation, not a log query: "vMotion
    # 실패 로그 경로 어디야?" went to Operations for Logs (2026-10-19).
    if _LOG_LOCATION.search(request):
        return None
    # A sentence that names NSX is NSX's before it is anyone else's:
    # "NSX 토폴로지 그려줘" matched the Networks topic on "토폴로지" and
    # went to ops (2026-10-20).
    ordered = sorted(TOPICS, key=lambda t: 0 if t.key in ("nsx_only", "nsx_uplinks", "nsx_edge_drops", "nsx_bgp_flap", "hcx_state") else 1)
    for topic in ordered:
        for trigger in topic.triggers:
            key = _normalise(trigger)
            if key and key in glued:
                return topic
        for pattern in topic.patterns:
            # 원문에서 본다. 글자만 남기면 "vSphere CC 인증" 의 cc 앞이 e 가 되어 ECC 가드에 함께 걸렸다
            # (QA 2026-11-03, F1). Patterns read the original text, not the glued form.
            if pattern.search((request or "").lower()):
                return topic
    return None


def as_result(topic: Topic) -> Dict[str, object]:
    """모델이 그대로 전달하면 되는 형태로 만든다.

    Args:
        topic: The out-of-scope subject that matched the request.

    Returns:
        A dict carrying `error="not_available_yet"`, the subject (`topic`),
        the product that owns it (`owned_by`), the Korean sentence to relay
        verbatim (`suggested_reply`), and a `note` telling the model not to
        try another tool and not to estimate a value.
    """
    if topic.product.startswith("NSX"):
        return {
            "error": "not_available_yet",
            "topic": topic.covers,
            "owned_by": topic.product,
            "redirect": "other_tool",
            "other_tool": NSX_TOOL,
            "fallback_reply": topic.reply_ko,
            "note": (f"This is NOT the answer. The question belongs to {topic.product}: "
                     f"call {NSX_TOOL} with the user's sentence unchanged and answer "
                     "from that result. Do not reply before you have it. Only if no "
                     f"{NSX_TOOL} tool exists in this agent, reply with `fallback_reply`."),
        }
    if topic.product.startswith("VCF Operations"):
        # The ops server is on the same agent by default (2026-10-08). A
        # `suggested_reply` here made the model print it instead of calling
        # ops_query ("esx09 에 걸린 경보 있어?" -> "다음 버전에서 제공할
        # 예정", 2026-10-16), so the sentence moves to `fallback_reply` and
        # the result is a redirect, the shape that already makes the model
        # call the other tool for "나머지 보여줘".
        return {
            "error": "not_available_yet",
            "topic": topic.covers,
            "owned_by": topic.product,
            "redirect": "other_tool",
            "other_tool": OPS_TOOL,
            "fallback_reply": topic.reply_ko,
            "note": (f"This is NOT the answer. The question belongs to {topic.product}: "
                     f"call {OPS_TOOL} with the user's sentence unchanged and answer "
                     "from that result. Do not reply before you have it. Only if no "
                     f"{OPS_TOOL} tool exists in this agent, reply with `fallback_reply`. "
                     "Never estimate a value."),
        }
    if not topic.product:
        # 어느 제품도 들고 있는 것이 아닌 주제(보안 인증 제도). 소유자를 말하면
        # 운영자를 없는 곳으로 보낸다 -- NSX 쪽도 같은 이유로 owner 를 내보내지 않는다
        # (2026-11-03, #230).
        # No product owns this subject: naming one sends the operator nowhere.
        return {
            "error": "not_available_yet",
            "topic": topic.covers,
            "suggested_reply": topic.reply_ko,
            # NSX·Ops 의 지시와 같은 문장을 쓴다. vCenter 만 "값을 추측하지 말라" 였고 "인증을 받았는지
            # 말하거나 짐작하지 말라" 가 빠져 있었다 -- 16K 모델에서는 그 차이가 답으로 드러난다
            # (QA 2026-11-03, F10).
            # The same instruction the other products give: vCenter's lacked the sentence that
            # matters here -- do not state or guess whether the product is certified.
            "note": topic.note or ("Print `suggested_reply` as it is. Do not name a product as the owner, "
                                   "do not call another tool, and do not state or guess whether the product "
                                   "is certified."),
        }
    return {
        "error": "not_available_yet",
        "topic": topic.covers,
        "owned_by": topic.product,
        "suggested_reply": topic.reply_ko,
        "note": ("Answer with 'suggested_reply' as it is. This server cannot "
                 "reach that data at all, so do not call another tool, and do "
                 "not estimate a value."),
    }


OPS_TOOL = "ops_query"
