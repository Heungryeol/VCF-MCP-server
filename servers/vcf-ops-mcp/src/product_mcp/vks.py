"""VKS·vSphere Supervisor 상태를 ops_query 한 번으로 답한다(2026-10-16, 관리자 추가 — 소유자 B 검토 필요).

VKS 지표는 Operations 가 모은다(관리자 2026-10-16: "vks 는 ops 에 넣어야 합니다"). 종류·지표 이름은
159 랩(VCF 9.1.1)의 `brcm-setup ops-probe --adapter SupervisorAdapter` 에서 본 것만 쓴다:

    SupervisorWorld -> SupervisorCluster(ks-sup01, 어댑터 인스턴스; 부모로 VMWARE/SupervisorCluster)
        -> GuestCluster(= VKS Cluster, 부모로 vSphere 네임스페이스 VMWARE/NamespaceV2 도 가짐)
        -> KubernetesNode(Supervisor 노드: ESXi 호스트 + 제어 VM) -> KubernetesPod -> KubernetesContainer
        -> KubernetesNamespace -> Deployment/StatefulSet/DaemonSet/PVC
        -> ParentSupervisorService -> Generic/PAIS/TKG/Velero SupervisorService

랩에서 겪은 것 -- 이 모듈의 규칙이 된 것:
- KubernetesPod 객체 1,128개 중 실제로 있는 것은 139개(SupervisorCluster 의 Summary|PodCount).
  나머지는 NOT_EXISTING(이미 없어진 파드). 그대로 세면 "파드 1,128개" 라는 틀린 답이 된다.
- 지표 정의는 "CPU|Usage" 인데 최신값은 "cpu|usage" 로, 속성 정의는 "Summary|Status" 인데 값은
  "summary|Status" 로 왔다. 키는 대소문자를 가리지 않고 맞추고, 요청도 여러 표기로 보낸다.
- VKS 클러스터(GuestCluster) pais-c0965260 의 NodeCount·PodCount 가 0 이었다. 클러스터 안을
  Operations 가 수집하지 않는다는 뜻일 수 있어 "0" 을 "노드 없음" 으로 말하지 않는다.
- Supervisor 객체에 "Objects are not receiving data from adapter instance" 알림이 떠 있었다.
  수집이 멈춘 값으로 "정상" 이라 말하지 않도록 어느 보기든 첫 줄 맨 앞에 쓴다.
- 이름이 같은 VMWARE/SupervisorCluster(ks-sup01)가 넷 있었고, 하나는 STARTED 인데 REMOVING 이었다.
  vCenter 구성 상태는 SupervisorAdapter 객체의 부모로 이어진 하나에서만 읽는다(QA 2026-10-16).
- 값이 없는 것은 "0" 도 "Ready 아님" 도 아니다. 값 없음은 따로 센다(QA 2026-10-16).
- GuestCluster 의 NodeCount·PodCount 0 은 "노드 없음" 도 "수집 안 함" 도 아니었다(#497, 159 Operations 화면 2026-11-13):
  두 VKS 클러스터가 모두 0 인데, kubernetes-cluster-2zt4 의 안은 Kubernetes 통합 계정(openwebui-k8s)이 노드 2·파드 34 를
  수집하고 있었고 pais-c0965260 은 그런 계정이 없었다. 클러스터 안은 Supervisor 통합이 아니라 Kubernetes 통합
  (KubernetesAdapter: "KubernetesAdapter Instance" -> K8S-Minion, ops-probe 2026-10-20)이 수집한다. 그래서 0 인
  클러스터만 그쪽을 한 번 더 읽는다(_inside).
  A GuestCluster's NodeCount/PodCount of 0 meant neither "no nodes" nor "not collected" (#497, the 159 Operations UI,
  2026-11-13): both VKS clusters read 0 while the Kubernetes integration account openwebui-k8s was collecting 2 nodes
  and 34 pods inside kubernetes-cluster-2zt4, and pais-c0965260 had no such account. The inside of a cluster is
  collected by the Kubernetes integration (KubernetesAdapter), not the Supervisor one -- so only for a cluster at 0
  that side is read as well (_inside).

호출은 invoke_api 가 아니라 build_request + client.send(vsan_groups.py 와 같은 이유: redact 가
statKey.key 를 지운다). 부를 수 있는 것은 아래 _ALLOWED 의 읽기뿐이다.
tools.py 에는 import 한 줄과 query() 의 분기 한 줄만 있다.
"""
from __future__ import annotations

import functools
import logging
import os
import re
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .api_client import redact
from .invoker import build_request

log = logging.getLogger("product_mcp.vks")

ADAPTER = "SupervisorAdapter"
SERVICE_KINDS = ("GenericSupervisorService", "PAISSupervisorService", "TKGSupervisorService",
                 "VeleroSupervisorService")
# VMWARE 쪽 Supervisor 객체. 알림 정의 넷이 VMWARE/Pod 에 있다(vSphere HA 가 Pod 를 못 올림 등).
VC_KINDS = ("Pod", "NamespaceV2", "SupervisorCluster")
PAGE = 5000

# 이 문장이 Kubernetes(VKS·Supervisor) 질문인지. "pod" 는 vSphere Pod 도 Supervisor 안의 것이다.
_K8S = re.compile(
    r"(?<![a-z0-9])(?:vks|tkgs?|tkc|tanzu|k8s|kubernetes|supervisor|pods?|pvcs?|etcd|kubelet|"
    r"guest\s*clusters?|namespaces?|persistent\s*volumes?|deployments?|statefulsets?|daemonsets?)(?![a-z0-9])"
    r"|쿠버네티스|슈퍼바이저|수퍼바이저|파드|게스트\s*클러스터|네임스페이스|영구\s*볼륨|큐블릿|쿠블렛"
    r"|디플로이먼트|스테이트풀\s*셋|데몬\s*셋")
# 문서·방법·인증서는 앞 경로(문서 게이트, Fleet 인증서 _certificate_query)가 답한다 -- 여기서 손대지 않는다.
_DOCS = re.compile(
    r"방법|절차|how\s*to|설치\s*(?:방법|절차|해|하는|하려)|업그레이드|upgrade|문서|가이드|매뉴얼|설명서|"
    r"(?<![a-z])kb(?![a-z])|인증서|certificates?")
# 다른 Operations 경로가 답하던 질문(비용, 순위, vSAN, HA, 스냅샷). 여기서 잡으면 그 열이 없는 표가
# 나갔다(QA 2026-10-16: "namespace 별 비용" 이 chargeback 대신 네임스페이스 표).
_OTHER_ROUTE = re.compile(
    r"비용|cost|청구|chargeback|top\s*\d+|상위|하위|가장|순위|\brank|vsan|(?<![a-z])ha(?![a-z])|"
    r"스냅샷|snapshot")
# 이름 + 지표 낱말은 그 객체의 지표 경로(_metric_query) 몫이다("pais-ns-267w9 네임스페이스 CPU").
_METRIC = re.compile(r"cpu|메모리|memory|사용률|usage|지연|latency|iops|네트워크|network")
# 여기서 답하지 못하는 VKS 질문: 기간 추이·원인·로그·변경. 일반 검색으로 내려보내면 엉뚱한 API 를
# 불렀다(QA M2) -- 못 한다고 말한다. 관형어("설치된", "생성된")는 걸리지 않게 동사형만.
# 과거·저번 + 수 + 시간 단위는 "지난" 과 같은 기간이다(#767 O-53) -- "VKS 클러스터 상태 저번 7일" 이 기간 없이 지금 값으로 갔다.
# 단위 없는 수("저번 3개 클러스터", "과거 1.29 버전")는 기간이 아니다(리뷰 R813-6).
# 과거/저번 + a count + a time unit is a period like 지난 (#767 O-53): "VKS 클러스터 상태 저번 7일" went on as a question
# about now. A count with no unit ("저번 3개 클러스터", "과거 1.29 버전") is no period (review R813-6).
_UNSUPPORTED = re.compile(
    r"추이|지난|(?<![가-힣])(?:과거|저번)\s*\d+\s*(?:분(?!기)|시간|일|주|개월|달|년)|최근\s*\d|일주일|하루|동안|기간|trend|history|원인|이유|왜|로그|logs?(?![a-z])|"
    r"생성해|생성하|만들어|만드는|만들기|삭제해|삭제하|변경해|변경하|바꿔|바꾸는|배포해|재시작해|"
    r"(?<![a-z])(?:create|delete|restart)\s+(?:the|a|an)(?![a-z])")
_ALERT = re.compile(r"알림|알람|경보|경고|alerts?|alarms?")
_PVC = re.compile(r"(?<![a-z])pvcs?(?![a-z])|볼륨|volume|스토리지|storage")
_SERVICE = re.compile(r"서비스|services?(?![a-z])")
_POD = re.compile(r"파드|(?<![a-z])pods?(?![a-z])|컨테이너|container|재시작|restart")
# "Supervisor 제어 VM 상태" 는 노드 표(제어 VM 셋이 Control-Plane 노드다)였는데 개요로 갔다(100문항, 2026-10-17).
_NODE = re.compile(r"노드|(?<![a-z])nodes?(?![a-z])|kubelet|큐블릿|쿠블렛|etcd|제어\s*(?:vm|가상\s*머신)|컨트롤\s*플레인"
                   r"|control\s*plane")
_ETCD = re.compile(r"etcd")
# "컨트롤 플레인 노드 상태 보여줘" named no Kubernetes word and was no_match (159 11-19); NSX and the vCenter appliance have a
# control plane too, so only without their words.
_CONTROL_PLANE = re.compile(r"컨트롤\s*플레인|control\s*-?\s*plane|제어\s*(?:vm|가상\s*머신|플레인)|master\s*nodes?|마스터\s*노드"
                            r"|supervisorcontrolplanevm")
_PLANE_NODE = re.compile(r"노드|(?<![a-z])(?:nodes?|vms?)(?![a-z])|제어\s*(?:vm|가상\s*머신)|master|supervisorcontrolplanevm")
_OTHER_PLANE = re.compile(r"nsx|edge|엣지|에지|매니저|manager|vcenter|v센터|vcsa|esxi?|호스트|host")
# A control-plane sentence with no Kubernetes word names nothing else (R744-2): no Latin or digit word beyond the
# asking ones ("VCF Automation", "Harbor", "esx10", "HCX") and no other target noun ("트랜스포트", "매니저"). Korean
# predicates pass -- "문제 있어?", "다운된 것 있어?", "알려주세요" were dropped by an allowlist of words (R744b-2).
_PLANE_WORDS = re.compile(r"컨트롤\s*플레인|control\s*-?\s*plane|제어\s*(?:vm|가상\s*머신|플레인)|master|supervisorcontrolplanevm|"
                          r"마스터|노드|(?<![a-z])(?:nodes?|vms?)(?![a-z])")
_PLANE_LATIN_OK = re.compile(r"^(?:status|state|health|healthy|check|list|ready|not|show|me|the|of|all|how|many|what|is|are|"
                             r"please|any|down|up|nodes?|vms?|etcd|kubelet|leader|version|count|ok)$")
_PLANE_OTHER_NOUN = re.compile(r"트랜스포트|전송|엣지|에지|매니저|호스트|클러스터|게이트웨이|어플라이언스|컨트롤러|로드\s*밸런서|"
                               r"오토메이션|오퍼레이션|하버|플릿|도메인|서버")
# Other nodes asked beside the control plane, or the control plane set aside (R744-1): the whole table stays. Only an
# other node kind, a conjunction that leads to one, or a set-aside word right beside the control plane counts --
# "Ready 아닌 … 컨트롤 플레인 노드", "모든 컨트롤 플레인 노드", "상태와 버전" are still the control plane (R744b-3).
_PLANE_AND_MORE = re.compile(
    r"esxi?|워커|worker|spherelet|포함|"
    r"(?:과|와|및|(?<![a-z])and(?![a-z]))\s*(?:노드\s*전체|전체\s*노드|모든\s*노드|all\s+nodes|other\s+nodes|나머지)|"
    r"(?:컨트롤\s*플레인|control\s*-?\s*plane|제어\s*(?:vm|플레인))\s*(?:노드|nodes?|vms?)?\s*(?:은|는|을|를|이|가)?\s*"
    r"(?:아닌|빼고|제외|말고|외)|(?:except|excluding|without|other\s+than)\s+(?:the\s+)?control")
# A `name` that is only the kind the sentence asks about ("Supervisor", "VKS"): no object named. 159 11-19: the model
# put "Supervisor" in `name` and the answer said "'Supervisor' 이름의 객체 없음(no match) -- 전체 기준".
_KIND_NAME = re.compile(r"(?:vsphere\s*)?(?:supervisor|슈퍼바이저|수퍼바이저|vks|tkgs?|tkc|tanzu|kubernetes|k8s|쿠버네티스)"
                        r"(?:\s*(?:cluster|클러스터|노드|nodes?|서비스|services?))?|컨트롤\s*플레인|control\s*-?\s*plane")
# Deployment·StatefulSet·DaemonSet 은 Operations 가 따로 객체로 가진다(랩: 77·4·7개).
_WORKLOAD = re.compile(r"deployments?|statefulsets?|daemonsets?|디플로이먼트|스테이트풀\s*셋|데몬\s*셋|replica|레플리카"
                       r"|복제본")
# OOM 은 컨테이너의 Memory|OutOfMemory 로 센다(파드에는 그 지표가 없다).
_OOM = re.compile(r"(?<![a-z])oom(?![a-z])|out\s*of\s*memory|메모리\s*부족")
# "OOM 으로 죽은 컨테이너 있어?" 는 쿠버네티스 낱말이 없어 이 모듈까지 오지 못하고 no_match 였다(159 11-11 VKS 32문 #12).
# OOM 낱말과 컨테이너가 함께일 때만 받는다 -- "컨테이너" 하나로는 콘텐츠 라이브러리 같은 다른 뜻을 삼킨다.
# "OOM 으로 죽은 컨테이너 있어?" names no Kubernetes word, so it never reached this module and was no_match
# (159 11-11, VKS 32 #12). Taken only with an OOM word: "container" alone means other things too.
_CONTAINER = re.compile(r"컨테이너|(?<![a-z])containers?(?![a-z])")
# 네임스페이스의 CPU·메모리 요청·한도 속성(랩: CPU|resourceLimits 1.6 …).
_LIMITS = re.compile(r"제한|한도|limit|quota|쿼터|요청|request|할당")
_VERSION = re.compile(r"버전|version")
_USAGE = re.compile(r"cpu|메모리|memory|사용률|usage")
_CHANGE = re.compile(r"생성해|생성하|만들어|만드는|만들기|삭제해|삭제하|변경해|변경하|바꿔|바꾸는|배포해|재시작해"
                     r"|(?<![a-z])(?:create|delete|restart)\s+(?:the|a|an)(?![a-z])")
_NAMESPACE = re.compile(r"네임스페이스|namespaces?")
# "VKS 네임스페이스 목록" 은 VKS 클러스터가 사는 vSphere 네임스페이스다 -- VKS 낱말이 _GUEST 에 걸려
# 개요로 갔다(A 의 Playground, 2026-10-19).
_VSPHERE_NS = re.compile(r"(?:vsphere|(?<![a-z])(?:vks|tkgs?|tanzu))\s*(?:네임스페이스|namespaces?)")
# "VKS·TKG·Tanzu·쿠버네티스 클러스터 노드" 는 VKS 클러스터 표의 노드 열이다(Supervisor 노드가 아니다).
_GUEST = re.compile(r"(?<![a-z])(?:vks|tkc|tkgs?|tanzu)(?![a-z])|게스트\s*클러스터|guest\s*clusters?|"
                    r"kubernetes\s*clusters?|쿠버네티스\s*클러스터|워크로드\s*클러스터|workload\s*clusters?")
_RESTART = re.compile(r"재시작|restart")
_BAD_POD = re.compile(r"실행\s*(?:안|중이\s*아닌|못)|not\s*running|pending|crash|failed|비정상|문제|에러|오류|error")
_CRITICAL = re.compile(r"심각|critical|크리티컬")

# "노드 수가 0 으로 나오는 이유": 개요가 스스로 꺼낸 "노드·파드 수 0" 을 이어 물은 문장(#497, 159 11-11). 쿠버네티스 낱말이
# 없어 이 모듈에 오지 못했고(no_match), 낱말이 있으면 "이유" 때문에 "지원 안 함" 이었다 -- 답이 꺼낸 의문을 받을 곳이 없었다.
# 받는 꼴은 둘뿐이다: ① "노드/파드 (수)" 바로 옆의 0 + 이유를 묻는 말, ② VKS 클러스터 + 수집이 되는지·왜 안 되는지.
# "노드" 와 "0" 은 이 저장소의 네 제품이 모두 쓰는 말이라, 처음에는 둘이 문장 어디에 있든 받았다가 남의 문장을 가져갔다
# (리뷰 622-2: "harbor-database-0 파드 원인", "0시부터 파드가 안 뜨는 이유", "파드 CPU 사용률이 0 으로 나오는 이유",
# "트랜스포트 노드 수가 0 인 이유", "ks-mgmt-cl01 노드 수가 0 인 이유" …). 그래서 0 은 이름의 끝("-0")·시각("0시")·비율이
# 아니어야 하고, 주어와 붙어 있어야 하며, 다른 지표·다른 제품·다른 종류의 노드·기간 낱말이 있으면 받지 않는다.
# 문장에 든 이름이 VKS 클러스터인지는 글자로는 알 수 없다 -- answer() 가 클러스터 목록을 읽은 뒤에 가린다(_zero_scope).
# "노드 수가 0 으로 나오는 이유" follows up the "노드·파드 수 0" the overview itself raised (#497). With no Kubernetes
# word it never reached this module (no_match); with one, "이유" made it "not supported". Two shapes only: (1) a 0 right
# beside "node/pod (count)" plus a why word, (2) a VKS cluster plus whether / why not it is collected. All four
# products here say "node" and "0": taking the two anywhere in a sentence took other questions (review 622-2). So the
# 0 must not be a name's tail ("-0"), an hour ("0시") or a ratio, it must sit beside its subject, and a word for
# another metric, product, kind of node or a period keeps the sentence out. Whether a name in the sentence is a VKS
# cluster cannot be told from the letters: answer() decides after reading the clusters (_zero_scope).
_Z0 = r"(?<![a-z0-9._:,-])0(?![\d.,:%a-z])(?!\s*(?:%|시|건|회|번|초|분|일))(?:\s?[개대])?"
_ZS = r"(?:노드|파드)(?:\s?[·/,와과및]\s?(?:노드|파드))?"
_ZERO_BESIDE = re.compile(
    _ZS + r"\s?(?:수|개수|갯수)?\s?[가는이도은]?\s?" + _Z0
    + r"|(?<![a-z])(?:nodes?|pods?)\s(?:count\s)?(?:(?:is|are|=)\s)?" + _Z0
    + r"|" + _Z0 + r"\s(?:nodes?|pods?)(?![a-z])")
_WHY = re.compile(r"이유|원인|(?<![가-힣])왜|(?<![a-z])why(?![a-z])|(?<![a-z])reason")
# ② 는 수집이 되는지·왜 안 되는지를 물을 때만: "VKS 클러스터 수집 상태" 는 전처럼 개요다. 공백은 한 군데씩만 받는다 --
# `\s*(…)?\s*` 꼴은 공백 16,000자에 3초가 걸렸다(리뷰 622-7).
# Shape (2) only when it asks whether or why not: "VKS 클러스터 수집 상태" stays the overview. Each gap takes its
# whitespace in one place: the `\s*(…)?\s*` form took three seconds on 16,000 spaces (review 622-7).
_COLLECTED = re.compile(r"수집\s?(?:[이은을도]\s?)?(?:안|못|여부|되나|되고|되는지|돼|되지|하지|하나|하고)"
                        r"|(?<![a-z])(?:not|being|is\sit)\scollect")
_ZERO_NOT = re.compile(
    # 다른 제품·대상 / other products and objects
    r"nsx|vsan|엣지|(?<![a-z])edge|매니저|manager|transport|트랜스포트|전송|스토리지|storage|호스트|(?<![a-z])hosts?(?![a-z])"
    r"|esx|gpu|vcenter|sddc|도메인|domain|operations|오퍼레이션|(?<![a-z])ops(?![a-z])|aria|(?<![a-z])avi(?![a-z])"
    r"|(?<![a-z])ha(?![a-z])"
    # 이 모듈의 다른 보기 / this module's other views
    r"|supervisor|슈퍼바이저|수퍼바이저|네임스페이스|namespace|deployment|디플로이먼트|statefulset|daemonset|replica|레플리카"
    r"|vsphere\s?pod|etcd|kubelet|큐블릿|쿠블렛|컨트롤\s?플레인|control\s?plane|워커|worker|pvc|서비스|service"
    # 다른 지표 / other metrics
    r"|cpu|메모리|memory|사용률|사용량|usage|메트릭|metric|지표|용량|capacity"
    # 방법·로그·기간·상태 / how-tos, logs, periods, states
    r"|방법|절차|how\s?to|해결|조치|로그|(?<![a-z])logs?(?![a-z])|추이|지난|최근|trend|어제|오늘|그제|부터|이후|이전|시점|언제"
    r"|yesterday|today|since|알림|알람|alerts?|다운|(?<![a-z])down|재시작|restart|crash|pending|ready|실행\s?안|상태가")
# 종류 낱말로서의 "클러스터": 이름 속의 것("kubernetes-cluster-2zt4")은 아니다. VKS 낱말 없이 "클러스터 노드 수" 라고 하면
# 컴퓨트 클러스터의 호스트일 수 있다.
# "cluster" as a kind word, not inside a name. "클러스터 노드 수" without a VKS word may mean a compute cluster's hosts.
_CLUSTER_WORD = re.compile(r"(?<![a-z0-9._-])(?:클러스터|clusters?)(?![a-z0-9._-])")
# 이름처럼 생긴 낱말("ks-mgmt-cl01", "esx08", "pais-c0965260"). / Name-like words.
_NAME_TOKEN = re.compile(r"(?<![a-z0-9._-])(?:[a-z0-9]+(?:[._-][a-z0-9]+)+|[a-z]+\d[a-z0-9]*)(?![a-z0-9._-])")
_NOT_A_NAME = ("k8s",)
# "pais-c0965260 클러스터 노드 수가 0 인 이유": 이름 바로 뒤의 "클러스터" 는 그 이름의 종류를 말한 것이다. VKS 낱말 없는
# "클러스터" 를 통째로 막았더니 개요가 보여 준 이름을 그대로 붙여 물은 문장이 no_match 였다(#658 O-04, 리뷰 625 R2-3).
# 이름이 VKS 클러스터인지는 여기서도 글자로 정하지 않는다 -- 받기만 하고 _zero_scope 가 목록을 읽어 가린다.
# "<name> 클러스터": the word right after a name states that name's kind. Refusing every "클러스터" without a VKS word
# left the sentence built from the very name the overview shows at no_match (#658 O-04). Whether the name is a VKS
# cluster is still not decided from the letters: the sentence is only let in, and _zero_scope reads the listing.
_NAMED_CLUSTER = re.compile(_NAME_TOKEN.pattern + r"\s?(?:클러스터|clusters?)(?![a-z0-9._-])")
# 노드 하나하나를 묻는 문장: "파드 수가 0 인 노드가 있는 이유", "노드당 파드 수가 0 인 이유". zero 보기의 표는 VKS 클러스터
# 한 줄씩이고 노드별 파드 수는 이 모듈이 읽지 않는다 -- 받으면 묻지 않은 클러스터 표가 답으로 나갔다(#658 O-05, 리뷰 625 R2-4).
# 문장을 문 앞에서 내보내지 않는다: 꼴 ①(0 + 이유)로 받아 목록을 읽은 **뒤에**, VKS 클러스터가 있을 때만 "지원 안 함" 으로
# 답한다(_per_node, answer()). 문 앞에서 뺐더니 수집 여부를 묻는 꼴 ②("VKS 클러스터 노드별 수집 여부")가 개요·파드 표로
# 가고, VKS 가 없는 환경의 같은 문장은 "GuestCluster 0개"(게이트웨이가 vCenter 의 Supervisor 수와 함께 말하는 답) 대신 "지원 안
# 함" 이 됐다(리뷰 712 F3). "0 인 파드 수도 0" 처럼 0 뒤의 낱말이 다시 수를 세는 주어이면 노드 하나하나가 아니다.
# 한국어 꼴만 본다: 영어("nodes with 0 pods")는 여기서 빼면 "why" 를 원인 질문으로 막지 않는 파드 보기로 가서 더 먼 표가 나온다.
# A question about single nodes. The zero view's table has one row per VKS cluster and this module reads no per-node
# pod count: taking the sentence answered it with a cluster table nobody asked for (#658 O-05). The sentence is not
# turned away at the door: it is taken as shape (1) (0 + why) and declined only after the listing is read and holds a
# VKS cluster (_per_node, answer()). Turned away at the door, shape (2) ("VKS 클러스터 노드별 수집 여부") fell to the
# overview and pods tables, and at a site with no VKS the same sentence became "not supported" where main said
# "0 GuestCluster objects", the answer the gateway completes with vCenter's Supervisor count (review 712 F3). A word
# after the 0 that is itself the subject of a count ("0 인 파드 수도 0") is not a single node. Korean shapes only:
# an English one ("nodes with 0 pods") taken out here would land on the pods view, which does not refuse "why", and
# that table is further from the question than this one.
_PER_NODE = re.compile(_Z0 + r"\s?(?:인|의|짜리|뿐인)\s?(?:노드|파드)(?!\s?(?:수|개수|갯수))|(?:노드|파드)\s?(?:당|별|마다)")
ZERO_NEXT = "VKS 클러스터 노드 수가 0 인 이유"
# 확인할 곳: 159 의 Operations 화면에서 본 경로(2026-11-13). / Where to check: the path seen in the 159 Operations UI.
ZERO_WHERE = "Operations 의 Administration > Integrations > Accounts > Kubernetes"
K8S_ADAPTER = "KubernetesAdapter"
K8S_CLUSTER, K8S_NODE = "KubernetesAdapter Instance", "K8S-Minion"
_K8S_STATS = ("Summary|NodeCount", "Summary|PodCount", "Summary|PodsNotRunningCount")
# 계정이 여럿이면 계정마다 자식을 한 번씩 읽는다 -- 그 수의 상한. 넘으면 "확인 못 함"(리뷰 622-8: 클러스터 22개에 56회).
# With several accounts each one's children are read once; this caps how many. Beyond it: "not confirmed" (622-8).
K8S_ACCOUNTS_MAX = 8
# 계정이 그보다 많으면 노드마다 부모(계정)를 읽는다 -- 노드 수의 상한. 넘으면 "확인 못 함"(#851 O-15).
# With more accounts than that, each node's parent (its account) is read instead; this caps the nodes (#851 O-15).
K8S_NODE_PARENTS_MAX = 64


@functools.lru_cache(maxsize=64)
def _asks_zero(low: str) -> bool:
    if _ZERO_NOT.search(low) or _DOCS.search(low) or _OTHER_ROUTE.search(low):
        return False
    guest = bool(_GUEST.search(low))
    if _ZERO_BESIDE.search(low) and _WHY.search(low) and (guest or not _CLUSTER_WORD.search(low)
                                                         or _NAMED_CLUSTER.search(low)):
        return True
    return guest and bool(_COLLECTED.search(low))


def _per_node(low: str) -> bool:
    """꼴 ①(0 + 이유)로 받은 문장이 노드 하나하나를 묻는가 -- 수집 여부를 묻는 꼴 ②는 아니다(그 답이 zero 보기다).
    Whether a sentence taken as shape (1) asks about single nodes; never shape (2), whose answer is the zero view."""
    return (bool(_PER_NODE.search(low)) and bool(_ZERO_BESIDE.search(low)) and bool(_WHY.search(low))
            and not (_GUEST.search(low) and _COLLECTED.search(low)))


def asks_zero(request: str) -> bool:
    """VKS 클러스터의 노드·파드 수가 왜 0 인지(또는 클러스터 안이 수집되는지)를 묻는 문장인가. 한 질문에 asks·view·
    unsupported 가 차례로 물으므로 답을 기억해 둔다(622-7).
    Does the sentence ask why a VKS cluster's node/pod count is 0, or whether its inside is collected. asks, view and
    unsupported each ask for one question, so the answer is remembered (622-7)."""
    return _asks_zero((request or "").lower())


HEALTH = {"GREEN": "정상(GREEN)", "YELLOW": "주의(YELLOW)", "ORANGE": "경고(ORANGE)",
          "RED": "심각(RED)", "GREY": "데이터 없음(GREY)"}
HEALTH_ORDER = {"RED": 0, "ORANGE": 1, "YELLOW": 2, "GREY": 3, "GREEN": 4}
CRIT_ORDER = {"CRITICAL": 0, "IMMEDIATE": 1, "WARNING": 2, "INFORMATION": 3}
# 수집이 멈췄음을 말하는 Operations 자체 알림(랩에서 ks-sup01 에 떠 있었다).
_STALE = re.compile(r"not receiving data|error status|no data", re.I)


# 문제 종류 -> 적재된 KB(kb/vcenter, vCenter 문서 검색과 같은 묶음) 안의 문서와, 그 문서 안에서 절을
# 고를 검색어. 검색만으로 고르면 2만 절 중 엉뚱한 것이 나왔다(랩 KB 2026-10-16: "Pod Restart Count high"
# -> VCHA KB, "Http Metric Requests Dropped" -> NSX 지표표). Logs 패턴 팩의 KB 고정과 같은 이유로, 사람이
# 확인한 문서만 붙이고 묶음에 그 문서가 있을 때만 쓴다. 맞는 문서가 없으면 붙이지 않는다.
DOCS: Dict[str, Tuple[Tuple[str, ...], str]] = {
    # Not "Pod Image Pulls" first: nothing ties a ReconcileFailed service to an image pull (QA M3,
    # BACKLOG #85). The Supervisor troubleshooting overview is the page that covers services.
    "service": (("vcf91-troubleshooting-vsphere-supervisor", "kb-415800"),
                "Supervisor Services reconcile failed"),
    "supervisor": (("vcf91-troubleshooting-vsphere-supervisor", "vcf91-troubleshooting-core-supervisor-issues"),
                   "troubleshooting vSphere Supervisor control plane"),
    "node": (("vcf91-troubleshooting-core-supervisor-issues", "vcf91-how-to-approach-vsphere-supervisor-issues"),
             "Supervisor control plane node not ready"),
    "pod": (("vcf91-troubleshooting-failures-in-supervisor-services-pod-image-pu",
             "vcf91-troubleshooting-core-supervisor-issues"), "pod image pull failure"),
    "pvc": (("vcf91-monitoring-and-migrating-persistent-volumes-in-supervisor-en",
             "vcf91-storage-for-supervisor-and-vks-clusters"), "persistent volume claim"),
    "vks": (("vcf91-viewing-details-about-vks-clusters-with-vks-cluster-manageme", "kb-415800"),
            "VKS cluster health status"),
    "addons": (("vcf91-managing-add-ons-on-vks-clusters-with-vks-cluster-management",), "add-ons reconcile"),
    "cert": (("vcf91-troubleshooting-supervisor-certificate-issues", "kb-322994"), "Supervisor certificate expired"),
    "etcd": (("vcf91-troubleshooting-core-supervisor-issues", "vcf91-backup-and-restore-the-supervisor-control-plane"),
             "etcd"),
    "collect": (("vcf91-vsphere-supervisor-monitoring",), "Enabling Monitoring for vSphere Supervisor"),
}
# "How to Upgrade the vSphere Kubernetes Service (VKS) Version and Verify Compatibility". Used only when the
# bundle holds it (deploy/kb/add.sh vcenter <tar with kb-455622.html>).
UPGRADE_KB = "kb-455622"
# VKS 클러스터(게스트 클러스터) 인증서 교체 문서 / The VKS (guest) cluster certificate replacement KB.
VKS_CERT_KB = "kb-323453"
# 알림 이름 -> 문제 종류(랩의 SupervisorAdapter·VMWARE 알림 정의 10개에서).
_ALERT_DOC = ((re.compile(r"certificate", re.I), "cert"), (re.compile(r"etcd", re.I), "etcd"),
              (re.compile(r"vks cluster", re.I), "vks"), (re.compile(r"\bpod\b", re.I), "pod"),
              (_STALE, "collect"))
_KB_OBJ: Any = None                             # 테스트가 대역을 넣는 자리이기도 하다
_KB_LOCK = threading.Lock()
# 문서를 못 붙이는 까닭. 랩 첫 실행에서 harbor ReconcileFailed 답에 문서가 없었는데 왜인지 알 길이
# 없었다(2026-10-16) -- used.docs 와 로그에 남긴다.
KB_STATE = "not loaded yet"


def _kb():
    """vCenter 문서 검색과 같은 KB 색인. 같은 폴더면 vcenter_mcp.kb 의 _SHARED 로 이미 읽은 색인을
    나눠 쓴다(메모리를 한 벌 더 쓰지 않는다). vcenter_mcp 가 없거나(Ops 단독) 폴더가 없으면 끈다."""
    global _KB_OBJ, KB_STATE
    if _KB_OBJ is not None:
        return _KB_OBJ or None
    with _KB_LOCK:
        if _KB_OBJ is None:
            source = os.getenv("VC_KB_SOURCE", "").strip()
            _KB_OBJ = False
            if not source:
                KB_STATE = "off: VC_KB_SOURCE empty"
            elif not os.path.isdir(source):
                KB_STATE = f"off: {source} is not a directory"
            else:
                try:
                    from vcenter_mcp.kb import KnowledgeBase      # noqa: WPS433 - 있으면 쓴다
                    kb = KnowledgeBase(source=source).load()
                    if getattr(kb, "sections", None):
                        _KB_OBJ = kb
                        KB_STATE = f"on: {len(kb.sections)} sections from {source}"
                    else:
                        KB_STATE = f"off: no sections in {source} ({getattr(kb, 'error', '') or 'empty'})"
                except Exception as exc:                          # noqa: BLE001 - 문서는 덤이다
                    KB_STATE = f"off: {type(exc).__name__}: {exc}"
            (log.info if _KB_OBJ else log.warning)("vks: related documents %s", KB_STATE)
    return _KB_OBJ or None


# Supervisor·VKS 문서(랩 KB 묶음의 vcf91-*supervisor*, *vks*, KB 322994 등 121개)를 알아보는 낱말.
_VKS_DOC = re.compile(r"supervisor|vks|tanzu|kubernetes|tkg|vsphere-pod|harbor|velero", re.I)


def _has(kb, doc_id: str) -> bool:
    """문서가 적재돼 있는지. A 의 snapshot 3(10-19)부터 KnowledgeBase.has 가 있다 -- 내부 이름(_by_id)은
    그 전 판을 위한 대비다(병합 전 159 는 아직 그 판)."""
    has = getattr(kb, "has", None)
    return bool(has(doc_id)) if callable(has) else doc_id in getattr(kb, "_by_id", {})


def _first(kb, doc_id: str):
    """문서의 첫 절, 없으면 None. KnowledgeBase.first_section 이 있으면 그것으로."""
    first = getattr(kb, "first_section", None)
    if callable(first):
        return first(doc_id)
    parts = getattr(kb, "_by_id", {}).get(doc_id) or []
    return kb.sections[parts[0]] if parts else None


def docs_answer(svc, request: str, budget: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """VKS·Supervisor 문서 질문을 적재된 KB 로 답한다, 못 하면 None(평소 경로).

    vCenter 는 "Supervisor"·"pod" 가 든 문장을 문서 검색보다 먼저 "VKS, 다음 버전" 으로 거절하고
    (10-20 병합까지 고치지 않는다), 게이트웨이가 그 거절을 여기로 넘긴다. 그런데 Ops 의 문서 게이트는
    다시 "vCenter MCP(문서 검색)" 를 가리켜 제자리를 돌았다(랩 2026-10-16: 'Troubleshooting
    Failures in Supervisor Services Pod Image Pulls 문서 보여줘'). 같은 KB 를 여기서 읽는다."""
    low = (request or "").lower()
    if not _K8S.search(low) or not _DOCS.search(re.sub(r"인증서|certificates?", "", low)):
        return None
    kb = _kb()
    if kb is None:
        return None
    # 묶음 전체에서 고르면 엉뚱한 문서가 이겼다("VKS 클러스터 업그레이드 방법" -> VCF Operations 업그레이드,
    # 100문항 2026-10-17). Supervisor·VKS 문서 중 가장 맞는 것의 제목을 앞에 붙여 그 문서로 끌어온다.
    ask_for = request
    try:
        hits = kb.search(request, limit=40)
    except Exception:                           # noqa: BLE001 - 고르기는 덤, 답은 아래에서
        hits = []
    best = next((sec for sec, _ in hits if _VKS_DOC.search(f"{sec.kb_id} {sec.title}")), None)
    replace_cert = bool(re.search(r"교체|replace|renew|갱신", low) and re.search(r"인증서|certificate", low))
    if replace_cert and _has(kb, "kb-322994"):
        # "Supervisor 인증서 교체 방법" 에 문제 해결 문서가, 교체 KB(322994)는 엉뚱한 질문에 붙었다(QA 2026-10-17).
        best = _first(kb, "kb-322994")
    if (replace_cert and _GUEST.search(low) and not re.search(r"supervisor|슈퍼\s*바이저|수퍼\s*바이저", low)
            and _has(kb, VKS_CERT_KB)):
        # VKS 클러스터의 인증서는 Supervisor 의 certmgr(322994)가 바꾸지 않는다 -- 그 문서는 KB 323453 이다. 없던 때
        # "VKS 클러스터 인증서 교체 방법" 은 vCenter Machine SSL 교체 KB(344924)로 답했다(관리자 2026-11-12, 묶음
        # addon-vks-certs-20261112 로 323453 이 들어옴).
        # A VKS cluster's certificates are not the Supervisor's certmgr (322994): KB 323453 replaces them. Without it
        # "VKS 클러스터 인증서 교체 방법" was answered with the vCenter Machine SSL KB 344924 (admin, 2026-11-12).
        best = _first(kb, VKS_CERT_KB)
    if (re.search(r"업그레이드|upgrade", low) and (_GUEST.search(low) or "vsphere kubernetes service" in low)
            and not re.search(r"인증서|certificate|(?<![a-z])os(?![a-z])|노드\s*os", low)
            # A failed upgrade is its own KB (446912 "is not supported", added with 455622 on 10-19).
            and not re.search(r"실패|오류|에러|안\s*돼|막혀|fail|error|not\s*supported|denied", low)
            and _has(kb, UPGRADE_KB)):
        # "VKS 클러스터 업그레이드" took the Networking section: the bundle had no VKS upgrade page
        # (developer A, 10-19). KB 455622 upgrades the VKS service version -- the closest page; "업데이트"
        # and certificate / node OS questions are other work and do not take it (QA on 16965e8).
        best = _first(kb, UPGRADE_KB)
    if best is not None and (not hits or hits[0][0] is not best):
        first = _first(kb, best.kb_id) or best
        title = re.sub(r"\s*\(p\.\d+\)\s*$", "", first.heading or first.title or "")
        ask_for = f"{title} {request}"
    # vcenter_query 의 문서 답과 같은 꼴로(lean): 머리 줄 "VCF 9.1 문서 p.7070 · 제목"·KB 주소. 꼴 없이 받으니 제목이
    # 파일 이름("vcf91-troubleshooting-vsphere-supervisor")으로 나갔고, 머리 줄이 없어 모델이 지시문의 " · <source_url>"
    # 을 글자 그대로 붙였다(159 11-11 VKS 32문 #20~#23).
    # The same shape as vcenter_query's document answers (lean): a "VCF 9.1 문서 p.7070 · title" headline and the
    # KB link. Without it the title went out as the file name and, with no headline, the model printed the
    # instructions' " · <source_url>" literally (159 11-11, VKS 32 #20-#23).
    out = kb.answer(ask_for, limit=1, max_chars=budget or svc.config.max_response_chars, lean=True)
    if not isinstance(out, dict) or not out.get("ok"):
        return None
    out.pop("_continue", None)
    out.pop("_article", None)
    # answer() 의 발췌에는 KB 내부 표시(\u0004 = 코드 줄, \u0003 = 코드 줄 구분자)가 남아 있고, vCenter 는 내보내기
    # 전에 shape_excerpt 로 코드 펜스로 바꾼다. 여기서 그대로 내보내 "\u0004+-----" 가 답에 나왔다(159 100문 #37,
    # 개발자 A 확인 2026-10-19). 같은 공개 함수를 한 번 거친다.
    _shape_rows(out)
    # vCenter KB 의 "나머지 보여줘"·"KB 번호로 다시 부르기" 안내는 여기서는 막다른 길이다: 다음 질문은
    # 게이트웨이가 Ops 로 보고 "한 번에 끝남" 으로 막는다(QA 2026-10-17, 한 질문 한 호출).
    # Broadcom KB 의 공개 주소는 머리 줄 안에 -- vcenter_query 가 하는 대로(fold_source_url). 모델은 머리 줄을 그대로
    # 옮기고, 주소를 따로 붙이라고 하면 " · <source_url>" 을 글자 그대로 찍었다(159 11-11).
    # A Broadcom KB's public page rides in the headline, as vcenter_query folds it (fold_source_url): the model copies
    # a headline as given, and told to append a link separately it printed " · <source_url>" literally (159 11-11).
    url = str(out.pop("source_url", "") or "")
    head = out.get("headline")
    if not url and isinstance(head, str):
        number = re.match(r"KB (\d+)\b", head)
        maker = getattr(kb, "kb_url", None)
        url = maker(f"kb-{number.group(1)}") if number and callable(maker) else ""
    if url and isinstance(head, str) and url not in head:
        out["headline"] = f"{head} · {url}"
    for k in ("more", "next", "note", "related"):
        out.pop(k, None)
    # 대신 이 모듈이 답하는 지금 상태 질문을 권한다(문서를 읽은 다음 할 일은 실제 상태를 보는 것).
    # Offer this module's own state questions instead: after the document, the next step is the live state.
    out["next"] = next_questions("docs", request)
    used = out.get("used") if isinstance(out.get("used"), dict) else {}
    out["used"] = {**used, "source": "knowledge-base (vCenter KB, via ops_query VKS)"}
    return out


def _shape_rows(out: Dict[str, Any]) -> None:
    """발췌마다 vcenter_mcp.kb.shape_excerpt 를 한 번 거친다. 없으면(Ops 단독) KB 도 없으니 그대로 둔다."""
    try:
        from vcenter_mcp.kb import shape_excerpt      # noqa: WPS433 - 있으면 쓴다
    except Exception:                               # noqa: BLE001
        return
    for row in out.get("data") or []:
        # 꼴을 갖춘(lean) 답은 이미 거쳤다 -- 표시가 남은 발췌만 다시 거친다.
        # A lean answer is shaped already: only an excerpt that still carries the marks goes through again.
        if (isinstance(row, dict) and isinstance(row.get("excerpt"), str)
                and ("\u0004" in row["excerpt"] or "\u0003" in row["excerpt"])):
            row["excerpt"] = shape_excerpt(row["excerpt"], prose=False)


def related(problems: List[str]) -> str:
    """첫 줄 끝에 붙일 '관련 문서' 한 줄(최대 2건), 없으면 ""."""
    kb = _kb() if problems else None
    if kb is None:
        return ""
    picked, seen = [], set()
    for p in dict.fromkeys(problems):
        ids, query = DOCS.get(p, ((), ""))
        for doc in ids:
            if doc in seen or not _has(kb, doc):
                continue
            hits = [sec for sec, _ in kb.search(query, limit=60) if sec.kb_id == doc]
            sec = hits[0] if hits else _first(kb, doc)
            head = re.sub(r"\s*\(p\.\d+\)\s*$", "", sec.heading or "").strip()
            if doc.startswith("kb-"):
                label = f"KB {doc[3:]} {sec.title[:70]}" + (f" > {head[:50]}" if head and head != sec.title else "")
            else:
                # VCF 9.1 매뉴얼 문서는 id 로는 찾아지지 않고 제목으로는 그 문서가 맨 위에 온다(랩 KB 확인).
                label = f"'{head[:80] or doc}'"
            picked.append(label)
            seen.add(doc)
            break
        if len(picked) >= 2:
            break
    if not picked:
        return ""
    return (" 관련 문서(related docs, 적재된 KB 에서): " + "; ".join(picked)
            + " -- 내용은 그 제목·KB 번호로 물어보기(문서 검색).")


# "Kubernetes 통합 계정 목록": Supervisor 개요가 나갔다(#956 O-15b). 계정 그 자체를 물은 문장만 받는다 -- 다른 말이 하나라도 붙으면 전의 보기다.
# It was answered with the Supervisor overview. Only a sentence asking for the accounts themselves: with one word more it is the view of before.
_ACCOUNTS = re.compile(
    r"(?:(?:vcf\s*)?(?:operations|ops)\s*(?:의|에|에\s*등록된)?\s*)?(?:등록된\s*)?(?:kubernetes|k8s|쿠버네티스)\s*통합\s*(?:어댑터\s*)?계정(?:들)?(?:은|는|이|을|를|의)?\s*"
    r"(?:(?:이름|상태|전체)\s*)?(?:목록|리스트|현황|몇\s*개(?:야|예요|인가요|있어|\s*있어)?|뭐\s*(?:있어|야)|있어|개수)?(?:을|를|은|는)?\s*(?:좀\s*)?(?:보여\s*줘|알려\s*줘|조회(?:해\s*줘)?|보여\s*주세요|알려\s*주세요)?"
    r"|(?:(?:list|show)\s+)?(?:the\s+)?(?:kubernetes|k8s)\s+integration\s+accounts?(?:\s+list)?")


def view(request: str) -> str:
    """질문이 보려는 것: alerts / pvc / services / vsphere_ns / namespaces / oom / workloads / pods / nodes /
    overview / zero."""
    low = (request or "").lower()
    return "zero" if asks_zero(low) else _plain_view(low)


def _plain_view(low: str) -> str:
    """zero 를 뺀 보기 -- answer() 가 zero 를 받지 않기로 했을 때 main 과 같은 보기로 돌아간다.
    The view without "zero": where answer() goes back to when it declines the zero view."""
    if _ACCOUNTS.fullmatch(low.strip(" \t?!.")):
        return "accounts"
    if _ALERT.search(low):
        return "alerts"
    if _PVC.search(low):
        return "pvc"
    if _SERVICE.search(low) and not _POD.search(low):
        return "services"
    if _VSPHERE_NS.search(low):
        return "vsphere_ns"
    # "네임스페이스별 파드 수" 는 네임스페이스 표다. 파드 하나하나는 상태·재시작을 물을 때만.
    if _NAMESPACE.search(low) and not _GUEST.search(low) and not (_RESTART.search(low) or _BAD_POD.search(low)):
        return "namespaces"
    if _OOM.search(low):
        return "oom"
    if _WORKLOAD.search(low):
        return "workloads"
    if _POD.search(low):
        return "pods"
    if _NODE.search(low) and not _GUEST.search(low):
        return "nodes"
    return "overview"


def asks(request: str, name: str = "") -> bool:
    """이 문장을 여기서 받는지(답하거나, 못 한다고 말하거나)."""
    low = (request or "").lower()
    return asks_zero(low) or _plain_asks(low, name)


def _plane_only(low: str) -> bool:
    """The control-plane sentence names no other product, host or object (R744-2, R744b-2)."""
    rest = _PLANE_WORDS.sub(" ", low)
    if _PLANE_OTHER_NOUN.search(rest):
        return False
    latin = re.findall(r"[a-z0-9][a-z0-9._-]*", rest)
    return all(_PLANE_LATIN_OK.match(w) or re.fullmatch(r"\d+", w) for w in latin)


def _plain_asks(low: str, name: str = "") -> bool:
    k8s = (_K8S.search(low) or (_OOM.search(low) and _CONTAINER.search(low))
           or (_CONTROL_PLANE.search(low) and _PLANE_NODE.search(low) and not _OTHER_PLANE.search(low)
               and _plane_only(low)))
    if not k8s or _DOCS.search(low) or _OTHER_ROUTE.search(low):
        return False
    return not (name and _METRIC.search(low))


def unsupported(request: str) -> bool:
    # "0 인 이유" 는 원인 분석이 아니라 그 숫자가 무엇을 센 것인지다 -- 지금 값으로 답한다(#497).
    # "why 0" is not a cause analysis but what that number counts: answered from the values now (#497).
    return bool(_UNSUPPORTED.search((request or "").lower())) and not asks_zero(request)


# 보기마다 이어서 물어볼 것(159 11-11 VKS 32문: 상태·문서 답 23개에 칩이 하나도 없었다). 모두 이 모듈이 스스로
# 답하는 문장이다 -- test_vks 가 문장마다 이 모듈의 그 보기로 오는지 본다. 로그 칩만 예외로, 게이트웨이가
# logs_query 로 보낸다("log lines" 판정).
# The questions offered under each view (159 11-11, VKS 32: none of the 23 state and document answers carried one).
# Each is a sentence this module answers itself -- test_vks checks every one comes back to that view -- except the
# log line, which the gateway sends to logs_query.
_NEXT: Dict[str, Tuple[str, ...]] = {
    "overview": ("실행 안 되는 파드 있어?", "Supervisor 노드 상태", "Supervisor 서비스 상태"),
    "nodes": ("실행 안 되는 파드 있어?", "Supervisor 서비스 상태", "VKS 클러스터 상태 알려줘"),
    "namespaces": ("실행 안 되는 파드 있어?", "vSphere 네임스페이스 목록", "재시작 많은 파드 보여줘"),
    "vsphere_ns": ("Supervisor 네임스페이스 목록", "VKS 클러스터 상태 알려줘"),
    "pods": ("재시작 많은 파드 보여줘", "OOM 으로 죽은 컨테이너 있어?", "Supervisor Deployment 목록 보여줘"),
    "restarts": ("실행 안 되는 파드 있어?", "OOM 으로 죽은 컨테이너 있어?"),
    "oom": ("재시작 많은 파드 보여줘", "실행 안 되는 파드 있어?"),
    "workloads": ("실행 안 되는 파드 있어?", "Supervisor 네임스페이스 목록"),
    "pvc": ("Supervisor 네임스페이스 목록", "VKS 클러스터 상태 알려줘"),
    "services": ("Supervisor 노드 상태", "VKS 클러스터 상태 알려줘"),
    "alerts": ("VKS 클러스터 상태 알려줘", "Supervisor 노드 상태"),
    "docs": ("VKS 클러스터 상태 알려줘", "Supervisor 서비스 상태"),
    "zero": ("VKS 클러스터 상태 알려줘", "Supervisor 노드 상태"),
    "accounts": ("VKS 클러스터 상태 알려줘", "실행 안 되는 파드 있어?"),
}
ALERTS_NEXT = "VKS 알림 있어?"
LOGS_NEXT = "VKS 파드 로그 보여줘"


def next_questions(which: str, request: str = "", alerts: Iterable[Any] = (), rows: Iterable[Any] = ()) -> List[str]:
    """이어서 물어볼 것 셋까지. 문제가 보이면 그쪽이 먼저: 상태 보기에서 진행 중 알림이 있으면 알림, 실행 안 되는
    파드가 표에 있으면 그 로그.
    Up to three questions to ask next, the problem first: the alerts when a health view has active ones, the pods'
    log when the table lists pods that do not run."""
    key = "restarts" if which == "pods" and _RESTART.search((request or "").lower()) else which
    lines = list(_NEXT.get(key, ()))
    # 알림 칩은 상태를 보는 보기에서만: PVC·네임스페이스 표 위에 알림을 권하면 답과 이어지지 않는다.
    # The alerts offer only under the views that show health: above a PVC or namespace table it does not follow on.
    if key in ("overview", "nodes", "services", "pods") and list(alerts):
        lines.insert(0, ALERTS_NEXT)
    if key == "pods" and list(rows):
        lines.insert(0, LOGS_NEXT)
    asked = re.sub(r"\s+", "", (request or "").lower())
    out: List[str] = []
    for line in lines:
        if line not in out and re.sub(r"\s+", "", line.lower()) != asked:
            out.append(line)
    return out[:3]


class _Fail(RuntimeError):
    pass


# invoke_api 의 정책·승인 게이트를 거치지 않으므로 읽기만 못박는다. POST 셋은 조회다.
_ALLOWED = ("getResources", "getRelationship",
            "post_suite_api_api_resources_stats_latest_query",
            "post_suite_api_api_resources_properties_latest_query",
            "post_suite_api_api_alerts_query")


class _Run:
    """한 번의 답에 쓰는 것: 서비스, 그리고 첫 줄에 덧붙일 말(목록이 잘렸다 등)."""

    def __init__(self, svc):
        self.svc, self.notes, self.problems = svc, [], []
        # 개요가 "미수집" 이라고 적은 VKS 클러스터 -- answer() 가 그 이유를 묻는 칩을 붙인다(#497).
        # The VKS clusters the overview called "not collected": answer() offers the chip asking why (#497).
        self.zero: List[str] = []
        # 첫 줄에서 Kubernetes 통합을 말하는 대목의 긴 꼴·짧은 꼴(INSIDE 자리에 들어간다) -- 표가 상한에 잘리면 answer() 가
        # 짧은 꼴로 바꾼다(622-3).
        # The long and short forms of what the first line says about the Kubernetes integration (they fill INSIDE);
        # answer() switches to the short one when the cap cuts the table (622-3).
        self.inside_long, self.inside_short = "", ""

    async def send(self, op_id: str, path_params=None, query=None, body=None) -> Dict[str, Any]:
        if op_id not in _ALLOWED:
            raise _Fail(f"{op_id} 는 VKS 경로에서 부르지 않음")
        svc = self.svc
        op = svc.index.get(op_id)
        if op is None:
            raise _Fail(f"{op_id} 가 스펙에 없음")
        prepared = build_request(op, svc.config.base_url, path_params=path_params, query=query, body=body,
                                 document=svc.index.specs.get(op.spec_name))
        try:
            status, payload, _ = await svc.client.send(prepared)
        except Exception as exc:                # noqa: BLE001 - 실패는 실패로 답한다
            raise _Fail(f"{op.method.upper()} {op.path}: {type(exc).__name__}") from exc
        if not 200 <= status < 300:
            raise _Fail(f"{op.method.upper()} {op.path} HTTP {status}")
        return payload if isinstance(payload, dict) else {}

    async def objects(self, kinds: Iterable[str], adapter: str = ADAPTER) -> Tuple[List[Dict[str, str]], int]:
        """(있는 객체들, 없어진 것까지 센 수). 없어진 객체(NOT_EXISTING)는 뺀다 -- 위 docstring."""
        kinds = list(kinds)
        got = await self.send("getResources", query={"adapterKind": adapter, "resourceKind": kinds,
                                                     "pageSize": PAGE})
        raw = [r for r in got.get("resourceList") or [] if isinstance(r, dict)]
        try:
            total = int((got.get("pageInfo") or {}).get("totalCount") or 0)
        except (TypeError, ValueError):
            total = 0
        if total > len(raw):
            # 없어진 CronJob 파드가 계속 쌓인다(랩 1,128개) -- 넘으면 있는 것이 말없이 빠진다(QA L1).
            self.notes.append(f"{'/'.join(kinds)} 객체 목록은 처음 {len(raw)}/{total}개만 읽음(first page only).")
        rows = [_row(r) for r in raw]
        # resourceKind 거름을 무시하는 빌드면 다른 종류가 섞인다 -- 여기서도 거른다.
        rows = [r for r in rows if r["id"] and r["kind"] in kinds]
        return [r for r in rows if not r["gone"]], len(rows)

    async def stats(self, ids: List[str], keys: Iterable[str]) -> Dict[str, Dict[str, float]]:
        """{id: {소문자 키: 최신값}}."""
        out: Dict[str, Dict[str, float]] = {}
        keys = _spellings(keys)
        for i in range(0, len(ids), 500):       # 한 요청이 끝없이 커지지 않게
            got = await self.send("post_suite_api_api_resources_stats_latest_query",
                                  body={"resourceId": ids[i:i + 500], "statKey": keys, "currentOnly": True})
            for v in got.get("values") or []:
                rid = str(v.get("resourceId") or "")
                for s in (v.get("stat-list") or {}).get("stat") or []:
                    key = str((s.get("statKey") or {}).get("key") or "").lower()
                    nums = [x for x in s.get("data") or [] if isinstance(x, (int, float))]
                    if rid and key and nums:
                        out.setdefault(rid, {})[key] = nums[-1]
        return out

    async def props(self, ids: List[str], keys: Iterable[str]) -> Dict[str, Dict[str, str]]:
        """{id: {소문자 키: 값}}. 응답이 redact 를 거치지 않으므로 자격증명 같은 키는 묻지 않는다."""
        out: Dict[str, Dict[str, str]] = {}
        keys = [k for k in _spellings(keys) if not _SECRET.search(k)]
        for i in range(0, len(ids), 500):
            got = await self.send("post_suite_api_api_resources_properties_latest_query",
                                  body={"resourceIds": ids[i:i + 500], "propertyKeys": keys})
            for v in got.get("values") or []:
                rid = str(v.get("resourceId") or "")
                contents = v.get("property-contents") or {}
                for it in (contents.get("property-content") or []) if isinstance(contents, dict) else []:
                    key = str(it.get("statKey") or "").lower()
                    vals = it.get("values") or it.get("data") or []
                    if rid and key and vals:
                        out.setdefault(rid, {})[key] = str(redact(vals[-1]))
        return out

    async def parents(self, rid: str) -> List[Dict[str, str]]:
        return await self.related(rid, "parents")

    async def related(self, rid: str, which: str) -> List[Dict[str, str]]:
        got = await self.send("getRelationship", path_params={"id": rid, "relationshipType": which})
        return [_row(r) for r in got.get("resourceList") or [] if isinstance(r, dict)]

    async def alerts(self) -> List[Dict[str, Any]]:
        """활성 알림: SupervisorAdapter 객체 전부 + VMWARE 의 Pod·NamespaceV2·SupervisorCluster."""
        rows: List[Dict[str, Any]] = []
        for rq in ({"adapterKind": [ADAPTER]}, {"adapterKind": ["VMWARE"], "resourceKind": list(VC_KINDS)}):
            got = await self.send("post_suite_api_api_alerts_query", body={"activeOnly": True, "resource-query": rq})
            rows += [a for a in got.get("alerts") or got.get("alert") or [] if isinstance(a, dict)]
        rows = list({str(a.get("alertId") or id(a)): a for a in rows}.values())
        rows.sort(key=lambda a: (CRIT_ORDER.get(str(a.get("alertLevel") or "").upper(), 9),
                                 -int(a.get("startTimeUTC") or 0)))
        return rows


def _row(r: Dict[str, Any]) -> Dict[str, str]:
    key = r.get("resourceKey") or {}
    states = {str(s.get("resourceState") or "") for s in r.get("resourceStatusStates") or []
              if isinstance(s, dict)}
    return {"id": str(r.get("identifier") or ""), "name": str(key.get("name") or r.get("name") or ""),
            "kind": str(key.get("resourceKindKey") or ""), "adapter": str(key.get("adapterKindKey") or ""),
            "health": str(r.get("resourceHealth") or ""),
            # 상태가 하나도 없으면 있다고 본다(빌드마다 안 주기도 한다). 모두 NOT_EXISTING 이면 없어진 객체.
            "gone": "1" if states and states <= {"NOT_EXISTING"} else ""}


def _spellings(keys: Iterable[str]) -> List[str]:
    """정의 표기, 전부 소문자, 첫 마디만 소문자("Summary|Status" -> "summary|Status")."""
    out: List[str] = []
    for k in keys:
        head, _, rest = k.partition("|")
        for v in (k, k.lower(), head.lower() + ("|" + rest if rest else "")):
            if v not in out:
                out.append(v)
    return out


_SECRET = re.compile(r"password|token|secret|session|credential", re.I)


def _num(v: Any) -> Any:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f.is_integer() else round(f, 1)


def _health(h: str) -> str:
    return HEALTH.get(h.upper(), h or "-")


def _alert_name(a: Dict[str, Any]) -> str:
    return str(a.get("alertDefinitionName") or a.get("alertDefinitionId") or "?")


def _fail(detail: str, reply: str, error: str = "query_failed") -> Dict[str, Any]:
    return {"error": error, "detail": detail, "suggested_reply": reply,
            "note": "Reply with `suggested_reply` only.", "used": {"source": "VCF Operations VKS"}}


def _none(kind: str) -> Dict[str, Any]:
    # 0개는 "문제 없음" 이 아니다 -- 수집이 안 된 것일 수 있다.
    return _fail(f"no {kind}", f"Operations 에 {kind} 객체 0개(지금 있는 것 기준) -- vSphere Supervisor 수집"
                               "(SupervisorAdapter) 설정·상태 확인. 없다고 판단하지 않음.", "no_data")


def _named(rows: List[Dict[str, str]], name: str) -> Tuple[List[Dict[str, str]], str]:
    """이름으로 좁힌 행과, 그 이름이 없을 때 첫 줄에 붙일 말."""
    want = (name or "").strip().lower()
    if not want:
        return rows, ""
    hit = [r for r in rows if want in r["name"].lower()]
    if hit:
        return hit, ""
    return rows, f" '{name}' 이름의 객체 없음(no match) -- 전체 기준."


def _stale_line(alerts: List[Dict[str, Any]]) -> str:
    if any(_STALE.search(_alert_name(a)) for a in alerts):
        return ("⚠️ 수집 경고: Operations 가 Supervisor 에서 일부 데이터를 받지 못하고 있음 -- "
                "아래 값이 최신이 아닐 수 있음. ")
    return ""


def _alert_summary(alerts: List[Dict[str, Any]]) -> str:
    if not alerts:
        return BULLET + "활성 알림 0건"
    levels: Dict[str, int] = {}
    for a in alerts:
        lv = str(a.get("alertLevel") or "?").upper()
        levels[lv] = levels.get(lv, 0) + 1
    names = list(dict.fromkeys(_alert_name(a) for a in alerts))
    return (BULLET + f"활성 알림 {len(alerts)}건("
            + ", ".join(f"{k} {v}" for k, v in sorted(levels.items(), key=lambda kv: CRIT_ORDER.get(kv[0], 9)))
            + f"): {', '.join(names[:3])}{' 외' if len(names) > 3 else ''}")


# ---- 보기별 ---------------------------------------------------------------------------------

_SUP_STATS = ("Summary|NodeCount", "Summary|NodesDown", "Summary|KubeletsDown", "Summary|NamespaceCount",
              "Summary|PodCount", "Summary|NumberOfPodsNotRunning", "CPU|UsagePercent", "Memory|UsagePercent")
_SUP_PROPS = ("Summary|Distribution", "CertificateSummaryPropGroup|NumberOfDaysToExpire",
              "VcfManagementInfo|vcf_mgmt_certificate_info|vcf_mgmt_certificate_num_days_to_expire")
_GUEST_STATS = ("Summary|NodeCount", "Summary|NodesDown", "Summary|PodCount", "Summary|NumberOfPodsNotRunning")
_GUEST_PROPS = ("Status|Available", "Status|AddonsReconciled", "Summary|Distribution")


async def _nodes_not_running(run: _Run) -> Optional[Tuple[int, int]]:
    """(the Supervisor nodes' own "pods not running", summed; how many nodes had no value), or None when it could not
    be read at all (the line keeps one count)."""
    try:
        nodes, _ = await run.objects(["KubernetesNode"])
        if not nodes:
            return None
        st = await run.stats([n["id"] for n in nodes], ("Summary|NumberOfPodsNotRunning",))
    except _Fail:
        return None
    seen = [st.get(n["id"], {}).get("summary|numberofpodsnotrunning") for n in nodes]
    vals = [x for x in seen if isinstance(x, (int, float))]
    return (int(sum(vals)), len(seen) - len(vals)) if vals else None


async def _supervisor_line(run: _Run) -> str:
    sups, _ = await run.objects(["SupervisorCluster"])
    if not sups:
        return ""
    ids = [s["id"] for s in sups]
    st, pr = await run.stats(ids, _SUP_STATS), await run.props(ids, _SUP_PROPS)
    parts = []
    for s in sups[:3]:
        v, p = st.get(s["id"], {}), pr.get(s["id"], {})
        g = lambda k: _num(v.get(k.lower()))     # noqa: E731
        # 159 11-19 (admin): one run-on sentence of ten clauses with English glosses was hard to read. A title line and
        # one bullet per kind of fact: counts, usage, configuration.
        # 159 11-19(관리자): 영어 괄호가 붙은 열 마디짜리 한 문장은 읽기 어려웠다. 제목 한 줄 + 종류마다 한 줄(수·사용률·구성).
        bits: List[str] = []
        usage: List[str] = []
        meta: List[str] = []
        if p.get("summary|distribution"):
            meta.append(f"배포판 {p['summary|distribution']}")
        if g("Summary|NodeCount") is not None:
            bits.append(f"노드 {g('Summary|NodeCount')}(다운 {g('Summary|NodesDown') or 0}, "
                        f"kubelet 다운 {g('Summary|KubeletsDown') or 0})")
        if g("Summary|NamespaceCount") is not None:
            bits.append(f"네임스페이스 {g('Summary|NamespaceCount')}")
        if g("Summary|PodCount") is not None:
            raw_agg = g("Summary|NumberOfPodsNotRunning")
            agg = raw_agg or 0
            seen = await _nodes_not_running(run) if len(sups) == 1 else None
            by_nodes, unread = seen if seen is not None else (None, 0)
            if by_nodes is not None and (raw_agg is None or by_nodes != agg):
                # 159 11-19: the Supervisor's own count said 0 while its nodes counted a Failed pod and "실행 안 되는 파드
                # 있어?" listed it -- one answer said 0, the next said 1. Both counts, each with whose it is; a missing
                # value is said missing, not 0 (R744-4).
                sup_said = "값 없음" if raw_agg is None else str(agg)
                node_said = f"{by_nodes}" + (f"(값 없는 노드 {unread}개 빼고)" if unread else "")
                bits.append(f"파드 {g('Summary|PodCount')}(실행 안 됨: Supervisor 집계 {sup_said}, 노드별 합 {node_said} -- "
                            "파드 하나하나는 '실행 안 되는 파드 있어?')")
            else:
                # A missing value is said missing, also when there is one count to say (R744b-5).
                bits.append(f"파드 {g('Summary|PodCount')}(실행 안 됨 {'값 없음' if raw_agg is None else agg})")
        if g("CPU|UsagePercent") is not None:
            usage.append(f"CPU {g('CPU|UsagePercent')}%")
        if g("Memory|UsagePercent") is not None:
            usage.append(f"메모리 {g('Memory|UsagePercent')}%")
        days = (p.get("certificatesummarypropgroup|numberofdaystoexpire")
                or p.get("vcfmanagementinfo|vcf_mgmt_certificate_info|vcf_mgmt_certificate_num_days_to_expire"))
        if days not in (None, ""):
            # int() 는 0 쪽으로 버려 -0.5(이미 만료)가 "0일 남음" 이 됐다(#1074 QA P3-3). 값은 props() 가 문자열로 준다.
            # int() cuts toward zero: -0.5 (already expired) read "0일 남음". The values come as strings from props().
            try:
                d = float(days)
                meta.append(f"인증서 만료됨({int(-d) + (0 if d == int(d) else 1)}일 지남)" if d < 0
                            else "인증서 1일 미만 남음" if d < 1 else f"인증서 {int(d)}일 남음")
            except (TypeError, ValueError, OverflowError):      # "inf" raised out of the answer (#1075 review P3-3)
                pass
        vp: Dict[str, Dict[str, str]] = {}
        try:
            # 같은 이름의 VMWARE 객체 넷 중 이 Supervisor 의 부모로 이어진 것만(위 docstring).
            vc = [x for x in await run.parents(s["id"]) if x["adapter"] == "VMWARE" and x["kind"] == "SupervisorCluster"]
            vp = await run.props([x["id"] for x in vc], ("summary|config_status", "summary|kubernetes_status"))
            seen = sorted({(q.get("summary|config_status", "?"), q.get("summary|kubernetes_status", "?"))
                           for q in vp.values()})
            if seen:
                meta.append("vCenter 구성/쿠버네티스 상태 " + ", ".join(f"{a}/{b}" for a, b in seen))
        except _Fail as exc:                    # 덤이다. 본문은 살린다.
            log.info("vks: vCenter Supervisor status not read: %s", exc)
        k8s = {(q.get("summary|config_status", ""), q.get("summary|kubernetes_status", "")) for q in vp.values()}
        if (s["health"].upper() not in ("GREEN", "") or (g("Summary|NodesDown") or 0) or (g("Summary|KubeletsDown") or 0)
                or any(a not in ("RUNNING", "") or b not in ("READY", "") for a, b in k8s)):
            run.problems.append("supervisor")
        lines = [f"**Supervisor {s['name']} — 상태 {_health(s['health'])}**"]
        lines += ["- " + " · ".join(group) for group in (bits, usage, meta) if group]
        parts.append("\n".join(lines))
    return "\n".join(parts)


async def _overview(run: _Run, name: str, alerts: List[Dict[str, Any]],
                    request: str = "", exact: bool = False) -> Tuple[str, List[Dict[str, Any]], str]:
    sup = await _supervisor_line(run)
    low = (request or "").lower()
    if _VERSION.search(low):
        # 랩 Operations 에는 VKS 클러스터의 Kubernetes 버전 값이 없다(GuestCluster 속성 7개 중 버전 없음).
        run.notes.append("VKS 클러스터의 Kubernetes 버전 값은 이 Operations 에 없음(not collected) -- Supervisor 노드의 "
                         "kubelet 버전은 'Supervisor 노드 상태' 로.")
    if _USAGE.search(low) and sup and "CPU " not in sup and "메모리 " not in sup:
        # 랩: 정의에는 CPU|UsagePercent 가 있는데 최신값이 없었다 -- 없다고 말한다.
        run.notes.append("Supervisor CPU·메모리 사용률 값 없음(no value from Operations).")
    every, _ = await run.objects(["GuestCluster"])
    if not sup and not every:
        raise _NoData("SupervisorCluster/GuestCluster")
    if exact:
        # The name is one VKS cluster's exactly: that row only -- "kubernetes-cluster-2" also matched "-20" and "-2zt4"
        # and the worst-first sort put "-20" first (R744b-1).
        guests, note = [g for g in every if g["name"].lower() == name.strip().lower()], ""
    else:
        guests, note = _named(every, name)
    ids = [g["id"] for g in guests]
    st, pr = await run.stats(ids, _GUEST_STATS), await run.props(ids, _GUEST_PROPS)
    by_res: Dict[str, int] = {}
    for a in alerts:
        rid = str(a.get("resourceId") or "")
        by_res[rid] = by_res.get(rid, 0) + 1
    # 나쁜 것이 먼저: 표가 상한에 잘려도 비정상 클러스터는 남는다(QA H3).
    guests.sort(key=lambda g: (HEALTH_ORDER.get(g["health"].upper(), 5), -by_res.get(g["id"], 0), g["name"]))
    # 소유 판정에는 좁히기 전의 클러스터 이름 전체가 필요하다(_inside). / Ownership needs every cluster's name.
    inside = await _inside(run, [g["name"] for g in guests
                                 if _num(st.get(g["id"], {}).get("summary|nodecount")) == 0
                                 and _num(st.get(g["id"], {}).get("summary|podcount")) == 0],
                           [g["name"] for g in every], {g["name"].lower(): g["id"] for g in every})
    rows, unseen = [], []
    for g in guests:
        v, p = st.get(g["id"], {}), pr.get(g["id"], {})
        try:
            ns = ", ".join(x["name"] for x in await run.parents(g["id"]) if x["kind"] == "NamespaceV2")
        except _Fail:
            ns = "?"
        nodes, pods = _num(v.get("summary|nodecount")), _num(v.get("summary|podcount"))
        node_cell = f"{_dash(nodes)} ({_dash(_num(v.get('summary|nodesdown')))})"
        pod_cell = f"{_dash(pods)} ({_dash(_num(v.get('summary|numberofpodsnotrunning')))})"
        if nodes == 0 and pods == 0:
            unseen.append(g["name"])
            node_cell, pod_cell = _inside_cells(inside[g["name"]], node_cell, pod_cell)
        # Short headers (11-19 readability): eight glossed headers made the table wider than the screen.
        # 짧은 열 이름(11-19 가독성): 영어 괄호가 붙은 여덟 열이 화면보다 넓었다.
        row = {OV_CLUSTER: g["name"], "네임스페이스": ns or "-",
               "상태": _health(g["health"]),
               "Available": p.get("status|available", "-"),
               "애드온": p.get("status|addonsreconciled", "-"),
               # 값 없음은 0 이 아니다(#79, #84): 노드 수가 없으면 down 도 "-".
               OV_NODES: node_cell,
               OV_PODS: pod_cell,
               "알림": by_res.get(g["id"], 0)}
        if p.get("summary|distribution"):
            row["배포판"] = p["summary|distribution"]
        if (g["health"].upper() not in ("GREEN", "") or p.get("status|available", "").lower() == "false"
                or (_num(v.get("summary|nodesdown")) or 0)):
            run.problems.append("vks")
        if p.get("status|addonsreconciled", "").lower() == "false":
            run.problems.append("addons")
        rows.append(row)
    head = (sup or "**Supervisor 객체 없음(SupervisorCluster 0개)**") + f"\n- VKS 클러스터 {len(guests)}개"
    # 개요가 harbor ReconcileFailed 를 말하지 않았다(QA M1, BACKLOG #84): 준비 안 된 서비스만 한 줄로.
    services_line = await _odd_services(run)
    head += services_line
    if "준비 안 됨" in services_line:
        run.problems.append("service")
    # 0 을 "노드 없음" 으로 말하지 않는다(랩: pais-c0965260 의 NodeCount·PodCount 0).
    unseen = list(dict.fromkeys(unseen))
    run.inside_long, run.inside_short = (_inside_lines(unseen, inside, lead=BULLET),
                                         _inside_brief(unseen, inside, lead=BULLET))
    run.zero = [n for n in unseen if inside[n]["state"] != "linked"]
    return (head + (INSIDE if unseen else "") + _alert_summary(alerts)
            + (BULLET + note.strip() if note else ""), rows, "GuestCluster")


INSIDE = "\x00inside\x00"          # answer() puts the long or the short form here
# 개요 머리의 항목 하나. answer() 는 머리에 이것이 있으면 덧붙이는 말(알림·문서·표시)도 항목으로 단다.
# One item of the overview's head. When the head has it, answer() adds its remarks (notes, docs, shown) as items too.
BULLET = "\n- "
# 개요 표의 열 이름 / The overview table's headers
OV_CLUSTER, OV_NODES, OV_PODS = "VKS 클러스터", "노드(다운)", "파드(실행 안 됨)"


class _Unread(RuntimeError):
    """Kubernetes 통합을 끝까지 읽지 못한 까닭 -- "찾지 못함" 이 아니라 "확인 못 함" 으로 적힌다.
    Why the Kubernetes integration was not read through: written "not confirmed", never "none found"."""


async def _k8s_listing(run: _Run) -> Tuple[List[Dict[str, str]], List[Dict[str, str]], bool]:
    """(계정들, 지금 있는 노드들, 목록이 잘렸는가). 본문에 목록이 없으면 못 읽은 것이다 -- 빈 목록으로 읽으면 "계정 없음" 이
    된다(리뷰 622-12: 200 에 본문이 문자열·빈 객체).
    (accounts, the nodes that exist, whether the listing was cut). A body without the list is a failed read: taken as
    an empty list it becomes "no account" (review 622-12)."""
    got = await run.send("getResources", query={"adapterKind": K8S_ADAPTER, "resourceKind": [K8S_CLUSTER, K8S_NODE],
                                                "pageSize": PAGE})
    raw = got.get("resourceList")
    if not isinstance(raw, list):
        raise _Unread("Kubernetes 통합 목록 본문 비정상, malformed listing")
    rows = [_row(r) for r in raw if isinstance(r, dict)]
    rows = [r for r in rows if r["id"] and not r["gone"]]
    try:
        total = int((got.get("pageInfo") or {}).get("totalCount") or 0)
    except (TypeError, ValueError):
        total = 0
    return ([r for r in rows if r["kind"] == K8S_CLUSTER], [r for r in rows if r["kind"] == K8S_NODE],
            total > len(raw))


async def _accounts(run: _Run) -> Tuple[str, List[Dict[str, Any]], str]:
    """Kubernetes 통합 계정(KubernetesAdapter Instance)과 그 값. 값을 못 읽으면 이름만 내고 그렇게 적는다.
    The Kubernetes integration accounts with their counts; with the counts unread, the names alone and said so."""
    try:
        accounts, _nodes, cut_short = await _k8s_listing(run)
    except _Unread as exc:
        raise _Fail(str(exc)) from exc
    if cut_short and not accounts:
        raise _Fail("Kubernetes 통합 목록이 잘려 계정을 읽지 못함, listing cut")
    if not accounts:
        return ("Operations 의 Kubernetes 통합 계정 0개입니다(no Kubernetes integration account) -- 목록은 읽었고, 지금 있는 KubernetesAdapter 계정 객체가 없음. "
                "VKS 클러스터 자체는 'VKS 클러스터 상태 알려줘' 로 확인.", [], K8S_CLUSTER)
    try:
        values = await run.stats([a["id"] for a in accounts], _K8S_STATS)
    except _Fail as exc:
        values = {}
        run.notes.append(f"노드·파드 수는 읽지 못함(counts not read: {exc}).")
    rows = []
    for a in sorted(accounts, key=lambda a: a["name"].lower()):
        nodes, pods, idle = (_dash(_num(values.get(a["id"], {}).get(k.lower()))) for k in _K8S_STATS)
        rows.append({"계정(account)": a["name"], "건강(health)": _health(a["health"]), "노드(nodes)": nodes, "파드(pods)": pods, "실행 안 되는 파드(not running)": idle})
    head = f"Operations 의 Kubernetes 통합 계정(integration accounts) {len(rows)}개입니다: {', '.join(r['계정(account)'] for r in rows[:3])}{f' 외 {len(rows) - 3}개' if len(rows) > 3 else ''}."
    if cut_short:
        run.notes.append("목록이 잘려 계정이 더 있을 수 있음(listing cut).")
    return head, rows, K8S_CLUSTER


def _owner(node: str, names: List[str]) -> str:
    """이 노드 이름이 가리키는 VKS 클러스터: "<이름>-" 로 시작하는 이름 가운데 가장 긴 것, 없으면 "".
    The VKS cluster a node name points at: the longest name it starts with (plus "-"), else ""."""
    low = node.lower()
    owners = [n for n in names if low.startswith(n.lower() + "-")]
    return max(owners, key=len) if owners else ""


async def _vm_names(run: _Run, guest_id: str) -> Optional[set]:
    """VKS 클러스터(GuestCluster)의 VM 이름들(소문자): GuestCluster -> 자식 리소스 풀(과 그 하위 풀 한 단계) -> VM. 못 읽거나 리소스 풀이 없으면
    None -- "VM 없음" 이 아니라 "관계로 확인 못 함" 이다.
    159(lab159 run 47260695583, #851): 계정(openwebui-k8s)에서 VKS 클러스터로 가는 관계는 없고, GuestCluster 의 자식인 리소스 풀
    kubernetes-cluster-2zt4 의 자식 VM 마다 같은 이름의 K8s 노드가 있다. 그래서 노드 이름이 그 VM 이름 가운데 있으면 그 클러스터의
    노드라고 관계로 말할 수 있다.
    The VKS cluster's VM names (lowered): GuestCluster -> its resource pool -> VMs. None when unread or with no pool --
    "not confirmed by relationship", never "no VM". On 159 there is no relationship from the account to the VKS cluster,
    and every VM under the cluster's resource pool has a K8s node of the same name: a node named like one of those VMs is
    that cluster's by relationship."""
    try:
        pools = [r for r in await run.related(guest_id, "children") if r["kind"] == "ResourcePool" and not r["gone"]]
        if not pools:
            return None
        names: set = set()
        # 한 단계 아래 리소스 풀까지 내려간다: VM 이 클러스터 풀 아래 하위 풀에 있는 빌드에서 VM 0개로 읽혔다(리뷰 R911 P2-1).
        # One more level of pools: on a build with the VMs in a child pool, none were read (review R911 P2-1).
        for pool in pools:
            kids = await run.related(pool["id"], "children")
            names |= {r["name"].lower() for r in kids if r["kind"] == "VirtualMachine" and not r["gone"] and r["name"]}
            for sub in (r for r in kids if r["kind"] == "ResourcePool" and not r["gone"]):
                names |= {r["name"].lower() for r in await run.related(sub["id"], "children")
                          if r["kind"] == "VirtualMachine" and not r["gone"] and r["name"]}
        # VM 이 하나도 없으면 관계가 아직 수집되지 않았을 수 있다 -- "VM 아님" 이 아니라 못 읽은 것(R911 P2-1).
        # No VM at all may be a relationship not collected yet -- unread, never "not its VMs" (R911 P2-1).
        return names or None
    except _Fail as exc:
        log.info("vks: VM relationship of %s not read: %s", guest_id, exc)
        return None


async def _inside(run: _Run, zero: List[str], every: List[str],
                  ids: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """Supervisor 통합이 노드·파드 0 이라고 한 VKS 클러스터(zero)마다, Kubernetes 통합이 그 안을 수집하는지.
    {이름: {"state": "linked"|"none"|"unknown", ...}} -- linked 는 계정·노드·파드, unknown 은 "why"(확인 못 한 까닭).

    두 객체를 잇는 Operations 관계는 랩에서 확인하지 못했다. 확인한 것은 노드 이름이다: Kubernetes 통합의 노드(K8S-Minion)는
    "<VKS 클러스터 이름>-<풀>-<해시>" 꼴이다(ops-probe 2026-10-20: kubernetes-cluster-2zt4-pqmqc-mg7m6). 계정 이름
    (openwebui-k8s)은 클러스터 이름과 다르다. 이름으로 잇는 것은 추정이라, 틀린 계정의 수를 단정하지 않도록 좁게 잇는다
    (리뷰 622-1·6):
      - 노드의 주인은 **있는 VKS 클러스터 이름 전체**에서 가장 긴 머리로 정한다 -- 0 인 것끼리만 보면 "prod"(0)가
        "prod-2"(0 아님)의 노드를 가져갔다.
      - 계정 하나 = 클러스터 하나: 계정의 노드가 모두 한 클러스터의 것일 때만 잇는다. 다른 것이 섞인 계정, 두 계정이
        같은 클러스터를 가리키는 경우, 이름이 같은 클러스터가 둘 이상인 경우는 "확인 못 함".
      - 목록이 잘렸거나 읽기가 실패했으면 "찾지 못함" 이 아니라 "확인 못 함"(622-12).
    이름으로 이은 것은 관계로 확인한다(#851 O-15, 159 run 47260695583): 계정의 노드가 모두 그 클러스터 리소스 풀의 VM 이름이면
    "VM 관계로 확인", 하나라도 아니면 잇지 않는다(VKS 가 아닌 계정의 노드가 우연히 "<클러스터>-" 로 시작하던 한계). 관계를 못
    읽으면 이름으로 잇고 답이 그렇게 적는다(622-5).
    호출: 0 인 클러스터가 있을 때만 목록 1회, 이어진 클러스터가 있으면 값 1회와 클러스터마다 VM 관계 1~2회(이은 수는 계정 수
    이하), 계정이 여럿일 때 계정당 자식 1회(K8S_ACCOUNTS_MAX 까지), 그보다 많으면 노드마다 부모 1회(K8S_NODE_PARENTS_MAX 까지 --
    클러스터 수와 무관, 622-8).

    For each VKS cluster the Supervisor integration reports at 0 nodes and pods: does the Kubernetes integration
    collect its inside. No Operations relationship between the two objects was confirmed in the lab; the node names
    were ("<VKS cluster name>-<pool>-<hash>"), and the account's name differs from the cluster's. Matching by name is
    an inference, so it is kept narrow not to state another account's numbers (review 622-1, 622-6): a node's owner is
    the longest prefix among ALL existing VKS cluster names (among the zero ones only, "prod" took the nodes of
    "prod-2"); one account = one cluster (every node of the account must be that cluster's; a mixed account, two
    accounts on one cluster, or two clusters of one name are "not confirmed"); a cut listing or a failed read is "not
    confirmed", never "none found" (622-12). A name match is checked by relationship (#851 O-15): every node of the
    account a VM under the cluster's resource pool -> "confirmed by VM relationship", else not linked; an unread
    relationship keeps the name match and the answer says so (622-5).
    Calls: one listing only when a cluster reads 0; one stats read and one or two relationship reads per linked cluster
    (no more than the accounts); one children read per account up to K8S_ACCOUNTS_MAX, beyond it one parents read per
    node up to K8S_NODE_PARENTS_MAX (independent of the number of clusters, 622-8)."""
    out: Dict[str, Dict[str, Any]] = {}
    if not zero:
        return out

    def unknown(why: str) -> Dict[str, Any]:
        return {"state": "unknown", "why": why}
    twice = {n.lower() for n in every if [e.lower() for e in every].count(n.lower()) > 1}
    unread_for: set = set()
    try:
        accounts, nodes, cut_short = await _k8s_listing(run)
        if len(accounts) <= 1:
            of_account = {a["id"]: nodes for a in accounts}
        elif len(accounts) <= K8S_ACCOUNTS_MAX:
            alive = {n["id"] for n in nodes}
            of_account = {}
            for a in accounts:
                kids = await run.related(a["id"], "children")
                of_account[a["id"]] = [k for k in kids if k["kind"] == K8S_NODE and k["id"] in alive]
        elif len(nodes) <= K8S_NODE_PARENTS_MAX:
            # 계정이 많으면 노드 쪽에서 읽는다: 노드의 부모 가운데 계정이 그 노드의 계정이다. 계정 수가 아니라 노드 수에 비례한다
            # -- 계정 9개부터 모든 0 클러스터가 "확인 못 함" 이던 한계(#851 O-15).
            # Many accounts: read from the nodes -- a node's account is among its parents. In proportion to the nodes,
            # not the accounts; from 9 accounts every zero cluster read "not confirmed" (#851 O-15).
            of_account = {a["id"]: [] for a in accounts}
            for n in nodes:
                try:
                    owners = [r for r in await run.related(n["id"], "parents") if r["kind"] == K8S_CLUSTER]
                except _Fail as exc:
                    # 나머지 노드는 읽어 둔다(어느 노드가 실패했는지 로그에 남는다) -- 잇기는 아래에서 모두 멈춘다.
                    # The other nodes are still read (the log names the failed one); linking stops below.
                    log.info("vks: parents of node %s not read: %s", n["id"], exc)
                    unread_for.add(_owner(n["name"], every).lower())
                    continue
                for r in owners:
                    if r["id"] in of_account:
                        of_account[r["id"]].append(n)
        else:
            of_account = None
        # 계정 -> 그 계정의 노드가 모두 가리키는 한 클러스터(섞였으면 없음). / account -> the one cluster all its nodes name.
        claims: Dict[str, List[Dict[str, str]]] = {}
        for a in accounts if of_account is not None else []:
            owners = {_owner(n["name"], every) for n in of_account[a["id"]]}
            if len(owners) == 1 and "" not in owners:
                claims.setdefault(owners.pop().lower(), []).append(a)
        seen = {}
        for n in nodes:
            seen.setdefault(_owner(n["name"], every).lower(), []).append(n)
        # 잘린 목록에서는 잇지 않는다: "계정 하나 = 클러스터 하나" 는 그 계정의 노드를 **모두** 봤을 때만 참이다. 보이는
        # 노드가 모두 한 클러스터 것이어도 잘린 쪽에 다른 클러스터의 노드가 있을 수 있고, 그러면 그 계정의 노드·파드 수는
        # 여러 클러스터의 합이다(#658 O-16, 리뷰 625 R2-5). 값 조회도 하지 않는다.
        # Nothing is linked from a cut listing: "one account = one cluster" holds only when every node of the account
        # was seen. The visible nodes may all be one cluster's while the cut part holds another's, and then the
        # account's counts are several clusters' sum (#658 O-16). The stats read is skipped too.
        linked = {} if cut_short else {n: claims[n.lower()][0] for n in zero
                                       if n.lower() not in twice and len(claims.get(n.lower(), [])) == 1}
        # 이름으로 이은 것을 관계로 확인한다: 계정의 노드가 모두 그 클러스터 리소스 풀의 VM 이름이면 확인됨, 하나라도 아니면
        # 잇지 않는다 -- VKS 가 아닌 계정의 노드가 우연히 "<클러스터>-" 로 시작해 그 클러스터 값으로 붙던 한계(#851 O-15). 관계를
        # 못 읽으면 전처럼 이름으로 잇고 답이 그렇게 적는다.
        # The name match is checked by relationship: every node of the account a VM of the cluster's resource pool ->
        # confirmed; one that is not -> not linked (a non-VKS account whose nodes happened to start with the cluster's
        # name was linked, #851 O-15). An unread relationship keeps the name match, and the answer says so.
        by_vm: Dict[str, bool] = {}
        stale: Dict[str, Tuple[int, int]] = {}
        apart: List[str] = []
        # 부모를 못 읽은 노드는 어느 계정의 것인지 모른다 -- 그 노드를 품은 계정이 섞인 계정이면 그 계정의 수는 여러 클러스터의
        # 합이다. 그래서 하나라도 못 읽었으면 어느 클러스터도 잇지 않는다(R911 2회차 P3-a; 1회차의 "그 클러스터만" 은 섞인 계정의
        # 합을 한 클러스터 값으로 냈다).
        # A node whose parents were not read may be any account's -- and if that account is a mixed one, its numbers are
        # several clusters' sum. One unread node links no cluster (R911 round 2 P3-a).
        if unread_for:
            unread_for |= {x.lower() for x in zero}
            linked = {}
        for n, a in list(linked.items()):
            gid = (ids or {}).get(n.lower())
            vms = await _vm_names(run, gid) if gid else None
            mine = of_account[a["id"]]
            if vms is None or not mine:
                continue
            hits = sum(k["name"].lower() in vms for k in mine)
            if hits == len(mine):
                by_vm[n] = True
            elif hits:
                # 일부만 맞으면 다른 계정이 아니라 옛 노드일 수 있다(VKS 업그레이드는 노드를 모두 바꾼다): 이름으로 잇고 그
                # 수를 적는다(R911 P2-2).
                # Some match: likely stale nodes, not another account (a VKS upgrade replaces every node) -- linked by
                # name, and the count is said (R911 P2-2).
                stale[n] = (len(mine) - hits, len(mine))
            else:
                apart.append(n)
                del linked[n]
        st = await run.stats(sorted({a["id"] for a in linked.values()}), _K8S_STATS) if linked else {}
    except (_Fail, _Unread) as exc:
        # 덤이 본문을 죽이지 않는다 -- 개요는 그대로 나가고, 이 클러스터들은 "확인 못 함" 으로 적힌다.
        # The extra read must not kill the overview: it goes out as before and these clusters read "not confirmed".
        log.info("vks: Kubernetes integration not read: %s", exc)
        why = str(exc) if isinstance(exc, _Unread) else "Kubernetes 통합 조회 실패, lookup failed"
        return {n: unknown(why) for n in zero}
    for n in zero:
        mine = seen.get(n.lower(), [])
        if n.lower() in twice:
            count = [e.lower() for e in every].count(n.lower())
            out[n] = unknown(f"이름이 같은 클러스터 {count}개 -- 가리지 못함, {count} clusters share the name")
        elif n in linked:
            acc = linked[n]
            v = st.get(acc["id"], {})
            said = _num(v.get("summary|nodecount"))
            objects = len(of_account[acc["id"]])
            # 계정의 NodeCount 가 없거나 0 인데 노드 객체가 있으면 객체 수 -- 그리고 그렇게 적는다(622-11).
            # No NodeCount on the account, or 0 beside existing node objects: the objects are counted, and said so.
            by_account = isinstance(said, int) and not isinstance(said, bool) and said > 0
            counted = "" if by_account else ("노드 객체 수, 계정 값 0" if said == 0 else "노드 객체 수")
            if n in stale:
                off, of = stale[n]
                counted = "; ".join(x for x in (counted, f"계정 노드 {of}개 중 {off}개는 이 클러스터 VM 에 없음(옛 노드일 수 있음, "
                                                          "stale nodes?)") if x)
            out[n] = {"state": "linked", "account": acc["name"], "by_vm": by_vm.get(n, False),
                      "nodes": said if by_account else objects,
                      "counted": counted, "stale": n in stale,
                      "pods": _num(v.get("summary|podcount")), "not_running": _num(v.get("summary|podsnotrunningcount"))}
        elif n.lower() in unread_for:
            out[n] = unknown("노드의 계정(부모)을 일부 읽지 못함, node parents unread")
        elif n in apart:
            out[n] = unknown("이름이 맞는 노드가 이 클러스터 리소스 풀에서 읽은 VM 과 하나도 같지 않음 -- 다른 계정일 수 있어 "
                             "잇지 않음, nodes match none of this cluster's VMs")
        elif cut_short:
            out[n] = unknown("Kubernetes 통합 목록이 잘림, listing cut")
        elif of_account is None:
            out[n] = unknown(f"Kubernetes 통합 계정 {len(accounts)}개·노드 {len(nodes)}개 -- 노드 "
                             f"{K8S_NODE_PARENTS_MAX}개까지만 확인, too many nodes")
        elif len(claims.get(n.lower(), [])) > 1:
            out[n] = unknown(f"이 클러스터를 가리키는 계정 {len(claims[n.lower()])}개 -- 가리지 못함, several accounts")
        elif mine:
            held = {k["id"] for kids in of_account.values() for k in kids}
            out[n] = unknown("이름이 맞는 노드는 있으나 그 계정이 다른 것도 수집 -- 가리지 못함, account not this cluster's alone"
                             if any(m["id"] in held for m in mine) else
                             "이름이 맞는 노드는 있으나 어느 계정의 것인지 읽지 못함, the nodes' account was not read")
        else:
            out[n] = {"state": "none"}
    return out


def _inside_cells(found: Dict[str, Any], node_cell: str, pod_cell: str) -> Tuple[str, str]:
    """표의 노드·파드 칸. 수집 중이면 Kubernetes 통합의 값, 찾지 못했으면 "-" -- Supervisor 통합의 0 을 칸에 두면 "노드 0" 으로
    읽힌다. 확인 못 한 클러스터의 칸은 Operations 가 준 값 그대로이고 첫 줄이 그렇다고 말한다.
    The table's node and pod cells: the Kubernetes integration's values when collected, "-" when none was found (the
    Supervisor integration's 0 left in the cell reads as "no nodes"). A cluster that could not be confirmed keeps what
    Operations gave, and the first line says so."""
    if found["state"] == "unknown":
        return node_cell, pod_cell
    if found["state"] == "none":
        return "- (-)", "- (-)"
    return f"{found['nodes']} (-)", f"{_dash(found['pods'])} ({_dash(found['not_running'])})"


def _some(names: List[str], most: int = 3) -> str:
    """이름 셋까지, 나머지는 "외 N개" -- 클러스터가 많으면 이름만으로 상한을 넘겼다(622-3; main 의 0 목록도 그랬다).
    Up to three names, then "외 N개": with many clusters the names alone went over the cap (622-3; main's did too)."""
    return ", ".join(names[:most]) + (f" 외 {len(names) - most}개" if len(names) > most else "")


def _inside_lines(unseen: List[str], inside: Dict[str, Dict[str, Any]], lead: str = " ") -> str:
    """개요 첫 줄에 붙는 말: 0 이 무엇인지, 어디서 읽었는지, 무엇으로 이었는지, 어디를 확인할지. 클러스터마다 한 문장이 아니라
    경우마다 한 문장이다(622-3: 22개면 머리줄만 3,429자였다).
    What the first line says: what the 0 is, where the numbers came from, what they were matched by, where to check.
    One sentence per case, not per cluster (622-3: with 22 clusters the first line alone was 3,429 characters)."""
    out = ""
    linked = [n for n in unseen if inside[n]["state"] == "linked"]
    none = [n for n in unseen if inside[n]["state"] == "none"]
    # 모두 관계로 확인했을 때만 그렇게 적는다 -- 하나라도 이름으로만 이었으면 약한 쪽을 말한다.
    # Said as confirmed by relationship only when all were; one matched by name alone says the weaker basis.
    basis = ("노드 이름이 이 클러스터 리소스 풀의 VM 이름과 같음(VM 은 관계로 찾음), matched by VM relationship"
             if linked and all(inside[n].get("by_vm") for n in linked) else
             "노드 이름 '<클러스터>-…' 로 이음, matched by node name")
    if 0 < len(linked) <= 2:
        for n in linked:
            counted = f"; {inside[n]['counted']}" if inside[n]["counted"] else ""
            out += (f"{lead}{n}: 노드·파드 수는 Kubernetes 통합 계정 '{inside[n]['account']}' 의 값"
                    f"(Supervisor 통합의 값은 0; {basis}{counted}).")
    elif linked:
        # The one shared sentence dropped each cluster's "counted" remark, so the stale-node warning (R911 P2-2) was
        # said only with one or two clusters: the numbers stood but nothing said some nodes may be old (#956 O-15b).
        stale = [n for n in linked if inside[n].get("stale")]
        out += (f"{lead}{_some(linked)}: 노드·파드 수는 각 클러스터의 Kubernetes 통합 계정 값(Supervisor 통합의 값은 0; {basis}"
                + (f"; {_some(stale)} 은 계정 노드 일부가 이 클러스터 VM 에 없음(옛 노드일 수 있음, stale nodes?)" if stale else "")
                + f") -- 계정 이름은 '{ZERO_NEXT}' 로.")
    if none:
        # "계정 없음" 이 아니라 "찾지 못함": 본 것은 노드 이름이지 계정 목록이 아니다. / "Not found", not "none": what was
        # looked at is node names, not the account list.
        out += (f"{lead}{_some(none)}: 노드·파드 수 미수집(not collected) -- Supervisor 통합의 값은 0 이고, 이름이 "
                "'<클러스터 이름>-' 로 시작하는 노드를 수집하는 Kubernetes 통합 계정을 찾지 못함(none found). "
                f"확인할 곳(Where to check): {ZERO_WHERE}.")
    whys: Dict[str, List[str]] = {}
    for n in unseen:
        if inside[n]["state"] == "unknown":
            whys.setdefault(inside[n]["why"], []).append(n)
    for why, names in whys.items():
        out += (f"{lead}{_some(names)}: 노드·파드 수 0 -- Operations 가 이 클러스터 안을 수집하는지 확인 못 함"
                f"(not confirmed: {why}).")
    return out


def _inside_brief(unseen: List[str], inside: Dict[str, Dict[str, Any]], lead: str = " ") -> str:
    """같은 말의 짧은 꼴: 표가 상한에 잘릴 때 쓴다. / The same in short, for when the cap cuts the table."""
    if not unseen:
        return ""
    n = {s: sum(1 for c in unseen if inside[c]["state"] == s) for s in ("linked", "none", "unknown")}
    # The stale-node warning is kept in the short form too, as a count (#956 O-15b).
    stale = sum(1 for c in unseen if inside[c]["state"] == "linked" and inside[c].get("stale"))
    parts = [t for t in (f"Kubernetes 통합 값 {n['linked']}개" + (f"(옛 노드 의심 {stale}, stale?)" if stale else "")
                         if n["linked"] else "",
                         f"미수집 {n['none']}개" if n["none"] else "",
                         f"확인 못 함 {n['unknown']}개" if n["unknown"] else "") if t]
    return (f"{lead}노드·파드 수가 0 으로 온 VKS 클러스터 {len(unseen)}개(Supervisor 통합의 값): {', '.join(parts)}"
            f" -- '{ZERO_NEXT}' 로.")


async def _zero_scope(run: _Run, request: str, name: str) -> Optional[List[Dict[str, str]]]:
    """zero 보기가 답할 VKS 클러스터 목록, 받지 않을 문장이면 None(answer() 가 main 과 같은 길로 돌려보낸다).
    글자만으로는 "ks-mgmt-cl01 노드 수가 0 인 이유"(컴퓨트 클러스터)와 "pais-c0965260 노드 수가 0 인 이유"(VKS 클러스터)를
    가릴 수 없다 -- 목록을 읽어, 문장이나 `name` 의 이름꼴 낱말이 VKS 클러스터 이름이 아니면 받지 않는다(622-2). VKS
    클러스터가 하나도 없고 문장에 쿠버네티스 낱말도 없으면 이 서버가 답할 "0" 이 아니다(622-9: VKS 없는 환경에서
    "why is the node count 0" 이 "Operations 에 GuestCluster 객체 0개" 였다). 비용: 그런 문장에 목록 1회.
    The VKS clusters the zero view answers about, or None for a sentence it should not take (answer() then goes the
    way main went). The letters cannot tell a compute cluster's name from a VKS cluster's: the listing is read, and a
    name-like word in the sentence or `name` that is no VKS cluster's keeps the sentence out (622-2). With no VKS
    cluster at all and no Kubernetes word, the "0" is not this module's (622-9). Cost: one listing for such a sentence."""
    low = (request or "").lower()
    guests, _ = await run.objects(["GuestCluster"])
    known = [g["name"].lower() for g in guests]
    words = [w for w in _NAME_TOKEN.findall(f"{low} {(name or '').lower()}") if w not in _NOT_A_NAME]
    if any(not any(w in k for k in known) for w in words):
        return None
    if not guests:
        if not _K8S.search(low):
            return None
        raise _NoData("GuestCluster")
    return guests


async def _zero(run: _Run, every: List[Dict[str, str]], name: str,
                request: str = "") -> Tuple[str, List[Dict[str, Any]], str]:
    """"노드 수가 0 으로 나오는 이유": VKS 클러스터마다 Supervisor 통합의 값과 Kubernetes 통합이 수집하는지를 나란히.
    "Why is the node count 0": per VKS cluster, the Supervisor integration's values beside whether the Kubernetes
    integration collects its inside."""
    # 문장이 클러스터 이름을 말했으면 그 클러스터만("pais-c0965260 노드 수가 0 인 이유") -- 이름은 있는 객체에서만 찾는다.
    # A cluster named in the sentence narrows the answer; names are looked for among the objects that exist only.
    said = [g for g in every if g["name"].lower() in (request or "").lower()]
    guests, note = _named(said or every, name)
    st = await run.stats([g["id"] for g in guests], _GUEST_STATS)

    def read(g):
        v = st.get(g["id"], {})
        return _num(v.get("summary|nodecount")), _num(v.get("summary|podcount"))
    zero = list(dict.fromkeys(g["name"] for g in guests if read(g) == (0, 0)))
    inside = await _inside(run, zero, [g["name"] for g in every], {g["name"].lower(): g["id"] for g in every})
    rows = []
    for g in sorted(guests, key=lambda g: (g["name"] not in zero, g["name"])):
        nodes, pods = read(g)
        found = inside.get(g["name"])
        if found is None:
            account, k_nodes, k_pods = "-", "-", "-"
        elif found["state"] == "unknown":
            account, k_nodes, k_pods = "확인 못 함(not confirmed)", "-", "-"
        elif found["state"] == "none":
            account, k_nodes, k_pods = "찾지 못함(none found)", "-", "-"
        else:
            account = found["account"]
            k_nodes = f"{found['nodes']}" + (f" ({found['counted']})" if found["counted"] else "")
            k_pods = _dash(found["pods"])
        rows.append({"VKS 클러스터(cluster)": g["name"],
                     "Supervisor 통합 값(nodes/pods)": f"{_dash(nodes)}/{_dash(pods)}",
                     "Kubernetes 통합 계정(account)": account, "노드(nodes)": k_nodes, "파드(pods)": k_pods})
    if not zero:
        head = f"VKS 클러스터 {len(guests)}개 중 노드·파드 수가 0 으로 나오는 클러스터 없음(none reads 0)."
    else:
        # "노드 없음이 아님" 이라고 단정하지 않는다: 정말 노드가 0 인(만드는 중인) 클러스터에서도 참인 말만(622-4).
        # Not "it is not zero nodes": only what also holds for a cluster that really has none yet (622-4).
        head = (f"VKS 클러스터 {len(guests)}개 중 {len(zero)}개의 노드·파드 수가 0 으로 나옴 -- 이 0 은 Supervisor 통합"
                "(SupervisorAdapter)의 VKS 클러스터 객체 값이고, 이 값만으로는 노드가 없다고 볼 수 없음. 클러스터 안"
                "(노드·파드)은 Kubernetes 통합 계정이 수집함." + INSIDE)
        run.inside_long, run.inside_short = _inside_lines(zero, inside), _inside_brief(zero, inside)
    return head + note, rows, "GuestCluster"


class _NoData(RuntimeError):
    pass


def _cluster_counts(row: Dict[str, Any]) -> str:
    """"VKS 클러스터 x: 노드 2(다운 값 없음), 파드 34(실행 안 됨 0). " from the overview row's cells (R744b-6)."""
    def split(cell: Any) -> Tuple[str, str]:
        m = re.match(r"\s*(\S+)\s*\((\S*)\)\s*$", str(cell))
        return (m.group(1), m.group(2)) if m else (str(cell), "-")
    nodes, down = split(row.get(OV_NODES, "-"))
    pods, bad = split(row.get(OV_PODS, "-"))
    who = row.get(OV_CLUSTER, "")
    if nodes == "-" and pods == "-":
        return f"VKS 클러스터 {who}: 노드·파드 수 미수집(not collected). "
    return (f"VKS 클러스터 {who}: 노드 {nodes}(다운 {'값 없음' if down == '-' else down}), "
            f"파드 {pods}(실행 안 됨 {'값 없음' if bad == '-' else bad}). ")


async def _guest_named(run: _Run, name: str, request: str = "") -> bool:
    """Is `name` exactly a VKS cluster's (and not a Supervisor node's)? A fragment ("pais", "cluster") or a sentence
    that says "Supervisor 노드" keeps the node table (R744-3)."""
    if re.search(r"supervisor|슈퍼바이저|수퍼바이저", (request or "").lower()):
        return False
    want = name.strip().lower()
    nodes, _ = await run.objects(["KubernetesNode"])
    if any(want == n["name"].lower() for n in nodes):
        return False
    guests, _ = await run.objects(["GuestCluster"])
    return any(want == g["name"].lower() for g in guests)


async def _nodes(run: _Run, name: str, request: str = "") -> Tuple[str, List[Dict[str, Any]], str]:
    nodes, total = await run.objects(["KubernetesNode"])
    if not nodes:
        raise _NoData("KubernetesNode")
    gone = total - len(nodes)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    nodes, note = _named(nodes, name)
    ids = [n["id"] for n in nodes]
    etcd = bool(_ETCD.search((request or "").lower()))
    st = await run.stats(ids, ("Summary|NumberOfPods", "Summary|NumberOfPodsNotRunning")
                         + (("ETCDMetrics|HasLeader", "ETCDMetrics|IsLeader", "ETCDMetrics|MVCCDBUsage",
                             "ETCDMetrics|LeaderChanges") if etcd else ()))
    pr = await run.props(ids, ("Status|Status", "Summary|KubeletVersion", "Summary|Role", "Status|DiskPressure",
                               "Status|MemoryPressure", "Status|PIDPressure"))
    rows = []
    for n in nodes:
        v, p = st.get(n["id"], {}), pr.get(n["id"], {})
        pressure = [w for w, k in (("disk", "status|diskpressure"), ("memory", "status|memorypressure"),
                                   ("pid", "status|pidpressure")) if p.get(k, "").lower() == "true"]
        rows.append({"노드(node)": n["name"],
                     # FQDN 이면 ESXi 호스트(Supervisor 의 vSphere Pod 노드), 아니면 제어 VM(랩: 423c… 이름).
                     "역할(role)": p.get("summary|role") or ("ESXi" if "." in n["name"] else "제어 VM(control plane VM)"),
                     "상태(health)": _health(n["health"]), "Ready": p.get("status|status", "-"),
                     "kubelet": p.get("summary|kubeletversion", "-"),
                     "파드(pods)": _num(v.get("summary|numberofpods")),
                     "실행 안 됨(not running)": _num(v.get("summary|numberofpodsnotrunning")),
                     "압박(pressure)": ", ".join(pressure) or "-"})
        if etcd:
            # etcd 는 제어 VM 에만 있다. 랩에서 ESXi 노드도 0 을 돌려줘 "리더 없음" 처럼 읽혔다 -- "-".
            cp = "control" in str(rows[-1]["역할(role)"]).lower()
            rows[-1]["etcd 리더 있음(has leader)"] = _num(v.get("etcdmetrics|hasleader")) if cp else "-"
            rows[-1]["etcd 리더(is leader)"] = _num(v.get("etcdmetrics|isleader")) if cp else "-"
            rows[-1]["etcd DB 사용(MVCC)"] = _num(v.get("etcdmetrics|mvccdbusage")) if cp else "-"
            rows[-1]["리더 변경(leader changes)"] = _num(v.get("etcdmetrics|leaderchanges")) if cp else "-"
    every_node = len(rows)
    low = (request or "").lower()
    plane = bool(_CONTROL_PLANE.search(low)) and not _PLANE_AND_MORE.search(low)
    if plane:
        # Asked for the control plane: its rows only, and the count of all the Supervisor's nodes beside it.
        rows = [r for r in rows if "control" in str(r["역할(role)"]).lower() or "제어" in str(r["역할(role)"])]
    order = {"false": 0, "-": 1, "true": 2}
    rows.sort(key=lambda r: (order.get(r["Ready"].lower(), 1), -(r["실행 안 됨(not running)"] or 0)))
    not_ready = sum(1 for r in rows if r["Ready"].lower() == "false")
    unknown = sum(1 for r in rows if r["Ready"] == "-")
    if not_ready or any(r["압박(pressure)"] != "-" for r in rows):
        run.problems.append("node")
    head = ((f"Supervisor 컨트롤 플레인 노드(control plane) {len(rows)}개(Supervisor 노드 전체 {every_node}개 중), "
             f"Ready 아님 {not_ready}개") if plane else f"Supervisor 노드(nodes) {len(rows)}개, Ready 아님 {not_ready}개")
    if _USAGE.search(low):
        # The node table has no CPU or memory column; a usage question gets that said, not a table without it (R744-7).
        run.notes.append("노드 표에는 CPU·메모리 사용률 값이 없음(not in this table).")
    head = (head
            + (f", Ready 값 없음 {unknown}개(no value, 판단 안 함)" if unknown else "")
            + (f" (없어진 객체 {gone}개 제외)" if gone > 0 else "") + "."
            " VKS 클러스터 안의 노드는 'VKS 클러스터 상태' 로 물어보세요.")
    return head + note, rows, "KubernetesNode"


async def _namespaces(run: _Run, name: str, request: str = "") -> Tuple[str, List[Dict[str, Any]], str]:
    nss, total = await run.objects(["KubernetesNamespace"])
    if not nss:
        raise _NoData("KubernetesNamespace")
    gone = total - len(nss)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    nss, note = _named(nss, name)
    st = await run.stats([n["id"] for n in nss], ("Summary|PodCount", "Summary|NumberOfPodsNotRunning",
                                                   "Summary|DeploymentCount", "Summary|StatefulsetCount"))
    limits = bool(_LIMITS.search((request or "").lower()))
    pr = await run.props([n["id"] for n in nss], ("CPU|resourceRequests", "CPU|resourceLimits",
                                                   "Memory|resourceRequests", "Memory|resourceLimits")) if limits else {}
    rows = []
    for n in nss:
        v = st.get(n["id"], {})
        row = {"네임스페이스(namespace)": n["name"], "상태(health)": _health(n["health"]),
               "파드(pods)": _num(v.get("summary|podcount")),
               "실행 안 됨(not running)": _num(v.get("summary|numberofpodsnotrunning")),
               "Deployment": _num(v.get("summary|deploymentcount")),
               "StatefulSet": _num(v.get("summary|statefulsetcount"))}
        if limits:
            # 단위는 Operations 값 그대로(랩: CPU 0.4/1.6 = 코어, 메모리 0.08/5.08 = GB 로 보임, 단위 표기 없음).
            q = pr.get(n["id"], {})
            row.update({"CPU 요청/한도(request/limit)": f"{_num(q.get('cpu|resourcerequests')) or '-'}/"
                                                        f"{_num(q.get('cpu|resourcelimits')) or '-'}",
                        "메모리 요청/한도(request/limit)": f"{_num(q.get('memory|resourcerequests')) or '-'}/"
                                                         f"{_num(q.get('memory|resourcelimits')) or '-'}"})
        rows.append(row)
    rows.sort(key=lambda r: (-(r["실행 안 됨(not running)"] or 0), -(r["파드(pods)"] or 0)))
    bad = sum(1 for r in rows if r["실행 안 됨(not running)"])
    unknown = sum(1 for r in rows if r["파드(pods)"] is None)
    head = (f"Supervisor 안의 Kubernetes 네임스페이스(namespaces, vmware-system-*·svc-* 포함) {len(rows)}개, "
            f"실행 안 되는 파드가 있는 곳 {bad}개"
            + (f", 파드 값 없음 {unknown}개" if unknown else "")
            + (f" (없어진 객체 {gone}개 제외)" if gone > 0 else "")
            + ". 실행 안 됨·파드 수 순. vSphere 네임스페이스만 보려면 'vSphere 네임스페이스 목록'."
            + (" 요청/한도는 Operations 값 그대로(단위 표기 없음, units as Operations shows)." if limits else ""))
    return head + note, rows, "KubernetesNamespace"


_WORKLOAD_KINDS = (("KubernetesDeployment", "Deployment"), ("KubernetesStatefulset", "StatefulSet"),
                   ("KubernetesDaemonset", "DaemonSet"))


async def _workloads(run: _Run, request: str, name: str) -> Tuple[str, List[Dict[str, Any]], str]:
    """Deployment·StatefulSet·DaemonSet: 파드 수·실행 안 됨·가용 복제본. 물은 종류만, 없으면 셋 다."""
    low = (request or "").lower()
    asked = [k for k, label in _WORKLOAD_KINDS if label.lower() in low or
             {"Deployment": "디플로이먼트", "StatefulSet": "스테이트풀", "DaemonSet": "데몬"}[label] in low]
    kinds = asked or [k for k, _ in _WORKLOAD_KINDS]
    objs, total = await run.objects(kinds)
    if not objs:
        raise _NoData("/".join(kinds))
    gone = total - len(objs)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    objs, note = _named(objs, name)
    st = await run.stats([o["id"] for o in objs], ("Summary|NumberOfPods", "Summary|NumberOfPodsNotRunning",
                                                    "Status|AvailableReplicas", "Status|Replicas"))
    label = dict(_WORKLOAD_KINDS)
    rows = []
    for o in objs:
        v = st.get(o["id"], {})
        rows.append({"워크로드(workload)": o["name"], "종류(kind)": label.get(o["kind"], o["kind"]),
                     "상태(health)": _health(o["health"]), "파드(pods)": _num(v.get("summary|numberofpods")),
                     "실행 안 됨(not running)": _num(v.get("summary|numberofpodsnotrunning")),
                     "가용/복제본(available/replicas)": f"{_num(v.get('status|availablereplicas'))}/"
                                                       f"{_num(v.get('status|replicas'))}"
                     if v.get("status|replicas") is not None else "-"})

    def short(r):
        a, _, b = str(r["가용/복제본(available/replicas)"]).partition("/")
        try:
            return float(a) < float(b)
        except ValueError:
            return False
    bad = [r for r in rows if (r["실행 안 됨(not running)"] or 0) or short(r)]
    rows.sort(key=lambda r: (r not in bad, -(r["실행 안 됨(not running)"] or 0), r["워크로드(workload)"]))
    if bad:
        run.problems.append("pod")
    head = (f"Supervisor 워크로드({'/'.join(label[k] for k in kinds)}) {len(rows)}개, 파드가 실행 안 되거나 가용 "
            f"복제본이 모자란 것 {len(bad)}개"
            + (f" (없어진 객체 {gone}개 제외)" if gone > 0 else "") + ". 문제 있는 것 먼저.")
    return head + note, rows, "/".join(kinds)


async def _oom(run: _Run, name: str) -> Tuple[str, List[Dict[str, Any]], str]:
    """OOM 은 컨테이너의 Memory|OutOfMemory(누적)로 센다. 값 없음은 0 이 아니다."""
    objs, total = await run.objects(["KubernetesContainer"])
    if not objs:
        raise _NoData("KubernetesContainer")
    gone = total - len(objs)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    objs, note = _named(objs, name)
    st = await run.stats([o["id"] for o in objs], ("Memory|OutOfMemory", "Summary|RestartCount"))
    rows, unknown = [], 0
    for o in objs:
        v = st.get(o["id"], {})
        n = v.get("memory|outofmemory")
        if n is None:
            unknown += 1
        elif n > 0:
            rows.append({"컨테이너(container)": o["name"], "OOM": _num(n),
                         "재시작(restarts)": _num(v.get("summary|restartcount")), "health": _health(o["health"])})
    rows.sort(key=lambda r: -r["OOM"])
    if rows:
        run.problems.append("pod")
    head = (f"Supervisor 컨테이너(containers) {len(objs)}개(없어진 객체 {gone}개 제외), "
            f"메모리 부족 종료(OOM) 1회 이상 {len(rows)}개(Operations 누적값)."
            + (f" OOM 값이 없는 컨테이너 {unknown}개는 세지 않음(no value)." if unknown else "")
            + (" 값이 하나도 없어 판단할 수 없음(not collected)." if unknown == len(objs) else ""))
    return head + note, rows, "KubernetesContainer"


async def _vsphere_namespaces(run: _Run, name: str) -> Tuple[str, List[Dict[str, Any]], str]:
    # 운영자가 말하는 vSphere 네임스페이스는 VMWARE/NamespaceV2 다(랩 9개). KubernetesNamespace 36개로
    # 답하면 개수가 틀린다(QA M5).
    nss, total = await run.objects(["NamespaceV2"], adapter="VMWARE")
    if not nss:
        raise _NoData("NamespaceV2")
    gone = total - len(nss)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    nss, note = _named(nss, name)
    st = await run.stats([n["id"] for n in nss], ("summary|total_number_pods", "summary|total_number_vks_clusters",
                                                   "summary|total_number_vms", "summary|number_running_vms"))
    rows = []
    for n in nss:
        v = st.get(n["id"], {})
        rows.append({"vSphere 네임스페이스(namespace)": n["name"], "상태(health)": _health(n["health"]),
                     "VKS 클러스터": _num(v.get("summary|total_number_vks_clusters")),
                     "vSphere 파드(pods)": _num(v.get("summary|total_number_pods")),
                     "VM": _num(v.get("summary|total_number_vms")),
                     "실행 중 VM(running)": _num(v.get("summary|number_running_vms"))})
    rows.sort(key=lambda r: (HEALTH_ORDER.get(next((k for k, v in HEALTH.items() if v == r["상태(health)"]), ""), 5),
                             r["vSphere 네임스페이스(namespace)"]))
    head = (f"vSphere 네임스페이스(VMWARE NamespaceV2) {len(rows)}개"
            + (f" (없어진 객체 {gone}개 제외)" if gone > 0 else "") + ".")
    return head + note, rows, "NamespaceV2"


# 물은 파드 상태. phase 는 Operations 의 상태 값이 곧 답이고, 컨테이너의 이유(CrashLoopBackOff …)는 phase 가 Running 인 채일 수
# 있어 상태 값에 없다고 "없다" 가 아니다(QA M6). 나머지 낱말은 허용 목록 -- "Pending 아닌 파드", "Pending 으로 바뀐 때" 는 전처럼.
# The pod states a sentence asks for. A phase is Operations' own value; a container's reason may hide behind a Running
# phase, so its absence there is no "none" (QA M6). Every other word is on an allow-list: "Pending 아닌 파드" stays as it was.
_PHASES = ("Pending", "Failed", "Unknown")
_REASONS = ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError", "CreateContainerError",
            "ContainerCreating", "Evicted")
_STATE_ASKED = re.compile(r"(?<![a-z0-9_.-])(" + "|".join(_PHASES + _REASONS) + r")(?![a-z0-9_.-])", re.I)
_STATE_REST = re.compile(
    r"(?:파드|pods?|상태|status|state|vks|supervisor|슈퍼바이저|쿠버네티스|kubernetes|k8s|지금|현재|혹시|전체|모든|목록|리스트|list|show|me|any|are|there|is|in|the|all"
    r"|있어|있나|있니|있는지|있나요|있습니까|있어요|없어|없나|없지|몇|몇개|개|수|개수|개야|인|이|중|중인|보여줘|보여주세요|보여|알려줘|알려주세요|알려|줘"
    r"|확인|확인해줘|확인해|찾아줘|좀|이나|또는|혹은|에|에서|안에|중에|or|and)(?:들)?(?:은|는|이|가|을|를|의|에|과|와|도|로|으로|야|이야)?", re.I)


def _states_asked(request: str, name: str = "") -> List[str]:
    """문장이 물은 파드 상태("Pending 파드 있어?"), 다른 것을 함께 묻거나 부정하면 [].
    The pod states the sentence asks for, [] when it asks or says anything else beside them."""
    text = request or ""
    if name and not _STATE_ASKED.fullmatch(name.strip()):
        text = re.sub(re.escape(name.strip()), " ", text, flags=re.I)
    known = {w.lower(): w for w in _PHASES + _REASONS}
    said = list(dict.fromkeys(known[m.group(1).lower()] for m in _STATE_ASKED.finditer(text)))
    left = [w for w in re.split(r"[\s,./?!~·()]+", _STATE_ASKED.sub(" ", text)) if w]
    return said if said and all(_STATE_REST.fullmatch(w) for w in left) else []


def _states_said(asked: List[str], count: Dict[str, int], total: int, no_status: int, no_ready: int) -> str:
    """물은 상태의 수를 맨 앞에: Failed 1개만 보이고 "Pending 있어?" 의 답은 없었다(158, 12-28). 0 은 숫자로, 못 읽은 것은 따로.
    The asked states' counts first: the table showed one Failed pod and never answered "Pending?" (158, 12-28)."""
    out = f"Supervisor 파드 {total}개 중 " + ", ".join(f"{w} 상태 {count.get(w.lower(), 0)}개" for w in asked) + "(Operations 의 상태 값 기준)."
    if no_status:
        out += f" 상태 값이 없는 파드 {no_status}개는 확인 못 함(not read)."
    if "Evicted" in asked and not count.get("evicted"):
        # Evicted 는 이유이고 그 파드의 phase 는 Failed 다. / Evicted is a reason; such a pod's phase is Failed.
        out += f" 퇴출된(Evicted) 파드는 상태 값이 Failed 로 보임 -- Failed {count.get('failed', 0)}개(이유는 읽지 않음)."
    if any(w in _REASONS and w != "Evicted" and not count.get(w.lower()) for w in asked):
        out += (" 상태 값이 Running 이어도 컨테이너는 그 상태일 수 있음 -- Ready 아님으로 보임"
                + (f"(Ready 값이 없는 Running 파드 {no_ready}개는 확인 못 함)" if no_ready else "") + ".")
    return out + " "


async def _pods(run: _Run, request: str, name: str) -> Tuple[str, List[Dict[str, Any]], str]:
    pods, total = await run.objects(["KubernetesPod"])
    if not pods:
        raise _NoData("KubernetesPod")
    gone = total - len(pods)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    pods, note = _named(pods, name)
    asked = _states_asked(request, name)
    if asked and _STATE_ASKED.fullmatch((name or "").strip()):
        note = ""       # 모델이 상태를 name 에 넣었다 -- 객체 이름이 아니다 / the state itself in `name`, not an object
    ids = [p["id"] for p in pods]
    restart = bool(_RESTART.search((request or "").lower()))
    gone_txt = f"Operations 객체 {total}개 중 지금 있는 것; 없어진 파드 {gone}개 제외"
    if restart:
        return await _restarts(run, pods, gone_txt, note)
    pr = await run.props(ids, ("Summary|Status", "Summary|Ready"))
    rows, unknown = [], 0
    count: Dict[str, int] = {}
    no_ready = 0
    for p in pods:
        q = pr.get(p["id"], {})
        status, ready = q.get("summary|status", ""), _num(q.get("summary|ready"))
        count[status.lower()] = count.get(status.lower(), 0) + 1
        no_ready += status.lower() == "running" and ready is None
        if not status and ready is None:
            unknown += 1
            continue
        # phase 가 Running 이어도 CrashLoopBackOff 면 Ready 0 이다(QA M6) -- 둘 다 본다.
        bad_phase = bool(status) and status.lower() not in ("running", "succeeded")
        not_ready = isinstance(ready, (int, float)) and ready < 1 and status.lower() != "succeeded"
        if bad_phase or not_ready:
            rows.append({"파드(pod)": p["name"], "상태(status)": status or "-",
                         "Ready": "-" if ready is None else ready, "health": _health(p["health"])})
    if rows:
        run.problems.append("pod")
    head = (f"Supervisor 파드(pods) {len(pods)}개({gone_txt}), 실행 중이 아니거나 Ready 아님(not Running or not Ready) "
            f"{len(rows)}개.")
    if unknown:
        head += f" 상태·Ready 값이 없는 파드 {unknown}개는 판단하지 않음(no value)."
    if asked:
        # 물은 상태의 행이 먼저 -- 상한에서 뒤의 행부터 빠진다. / The asked state's rows first: the cap drops from the end.
        first = [w.lower() for w in asked] + (["failed"] if "Evicted" in asked else [])
        rows.sort(key=lambda r: r["상태(status)"].lower() not in first)
        head = _states_said(asked, count, len(pods), count.get("", 0), no_ready) + head
    return head + note, rows, "KubernetesPod"


async def _restarts(run: _Run, pods: List[Dict[str, str]], gone: str, note: str) -> Tuple[str, List[Dict[str, Any]], str]:
    """재시작 횟수. 랩에서 값은 KubernetesContainer 에서만 보였다(Pod 에는 정의만) -- 파드에 값이
    하나도 없으면 컨테이너로 센다. 값 없음은 0 이 아니다(QA H2)."""
    st = await run.stats([p["id"] for p in pods], ("Summary|RestartCount",))
    unit, objs = "파드(pod)", pods
    if not any("summary|restartcount" in v for v in st.values()):
        objs, _ = await run.objects(["KubernetesContainer"])
        unit = "컨테이너(container)"
        ids = [c["id"] for c in objs]
        st = await run.stats(ids, ("Summary|RestartCount",))
        pr = await run.props(ids, ("Summary|RestartCount",))
        for rid, q in pr.items():
            if "summary|restartcount" in q and "summary|restartcount" not in st.get(rid, {}):
                try:
                    st.setdefault(rid, {})["summary|restartcount"] = float(q["summary|restartcount"])
                except ValueError:
                    pass
    rows, unknown = [], 0
    for o in objs:
        n = st.get(o["id"], {}).get("summary|restartcount")
        if n is None:
            unknown += 1
        elif n > 0:
            rows.append({unit: o["name"], "재시작(restarts)": _num(n), "health": _health(o["health"])})
    rows.sort(key=lambda r: -r["재시작(restarts)"])
    if rows:
        run.problems.append("pod")
    head = (f"Supervisor 파드(pods) {len(pods)}개({gone}). 재시작 횟수는 {unit} 단위(Operations 누적값), "
            f"1회 이상 {len(rows)}개.")
    if unknown:
        head += f" 재시작 값이 없는 {unit.split('(')[0]} {unknown}개는 세지 않음(no value)."
    if not rows and unknown == len(objs):
        head += " 값이 하나도 없어 재시작 여부를 판단할 수 없음(not collected)."
    return head + note, rows, "KubernetesContainer" if unit.startswith("컨테이너") else "KubernetesPod"


def _dash(v: Any) -> Any:
    return "-" if v is None else v


async def _odd_services(run: _Run) -> str:
    """개요에 붙일 Supervisor 서비스 한 줄: 준비 안 된 것, 상태 값 없음, 조회 실패. 모두 정상이면 "".

    읽지 못한 것을 말없이 빼면 운영자는 서비스가 정상이라고 읽는다(QA on 16965e8)."""
    try:
        services, _ = await run.objects(SERVICE_KINDS)
        if not services:
            return ""
        pr = await run.props([x["id"] for x in services], ("Summary|Status",))
    except _Fail:
        return BULLET + "Supervisor 서비스 상태 조회 실패"
    odd, blank = [], 0
    for x in services:
        status = pr.get(x["id"], {}).get("summary|status", "")
        if not status:
            blank += 1
        elif status != "ReconcileSucceeded":
            odd.append(f"{x['name']}({status})")
    out = (BULLET + "Supervisor 서비스 준비 안 됨: " + ", ".join(odd)) if odd else ""
    if blank:
        out += BULLET + f"Supervisor 서비스 상태 값 없음 {blank}개"
    return out


_CLASS = re.compile(r"클래스|class")


def _class_totals(rows: List[Dict[str, Any]]) -> str:
    """스토리지 클래스별 PVC 수·요청 합계·최대 사용률 한 줄(QA L5, BACKLOG #84). 요청은 숫자일 때만 더한다."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(str(r["스토리지 클래스(class)"]), []).append(r)
    parts = []
    for cls, rs in sorted(by.items(), key=lambda kv: (kv[0] == "-", -len(kv[1]))):
        req = [r["요청(request)"] for r in rs if isinstance(r["요청(request)"], (int, float))]
        use = [r["사용률(usage %)"] for r in rs if isinstance(r["사용률(usage %)"], (int, float))]
        # Operations gives the request as a bare number; its unit is not in the data (QA on 16965e8).
        parts.append(f"{cls} {len(rs)}개"
                     + (f", 요청 합계 {round(sum(req), 1)}(단위는 Operations 값 그대로"
                        + (f", {len(rs)}개 중 {len(req)}개" if len(req) < len(rs) else "") + ")" if req else "")
                     + (f", 최대 사용률 {max(use)}%" if use else ""))
    return " 클래스별(by class): " + "; ".join(parts) + "." if parts else ""


async def _pvcs(run: _Run, name: str, request: str = "") -> Tuple[str, List[Dict[str, Any]], str]:
    pvcs, total = await run.objects(["KubernetesPersistentVolumeClaim"])
    if not pvcs:
        raise _NoData("KubernetesPersistentVolumeClaim")
    gone = total - len(pvcs)                   # 이름으로 좁히기 전에(랩: 1개를 물으면 '없어진 35개' 가 나갔다)
    pvcs, note = _named(pvcs, name)
    ids = [p["id"] for p in pvcs]
    st = await run.stats(ids, ("Volume|UsagePercent", "Inodes|UsagePercent"))
    pr = await run.props(ids, ("Summary|Status", "Summary|StorageClass", "Summary|StorageRequest"))
    rows = []
    for p in pvcs:
        v, q = st.get(p["id"], {}), pr.get(p["id"], {})
        rows.append({"PVC": p["name"], "상태(status)": q.get("summary|status", "-"),
                     "스토리지 클래스(class)": q.get("summary|storageclass", "-"),
                     "요청(request)": _dash(_num(q.get("summary|storagerequest"))),
                     "사용률(usage %)": _num(v.get("volume|usagepercent")),
                     "inode %": _num(v.get("inodes|usagepercent"))})
    rows.sort(key=lambda r: (r["상태(status)"].lower() in ("bound", "-"), -(r["사용률(usage %)"] or -1)))
    unbound = sum(1 for r in rows if r["상태(status)"].lower() not in ("bound", "-"))
    no_status = sum(1 for r in rows if r["상태(status)"] == "-")
    no_usage = sum(1 for r in rows if r["사용률(usage %)"] is None)
    if unbound or any((r["사용률(usage %)"] or 0) >= 80 for r in rows):
        run.problems.append("pvc")
    head = (f"Kubernetes PVC {len(rows)}개, Bound 아님 {unbound}개"
            + (f", 상태 값 없음 {no_status}개" if no_status else "")
            + (f" (없어진 객체 {gone}개 제외)" if gone > 0 else "") + ". Bound 아님·사용률 순.")
    if no_usage:
        head += f" 사용률 값이 없는 PVC {no_usage}개(no usage collected)."
    if _CLASS.search((request or "").lower()):
        head += _class_totals(rows)
    return head + note, rows, "KubernetesPersistentVolumeClaim"


async def _services(run: _Run, name: str) -> Tuple[str, List[Dict[str, Any]], str]:
    services, _ = await run.objects(SERVICE_KINDS)
    if not services:
        raise _NoData("SupervisorService")
    services, note = _named(services, name)
    pr = await run.props([s["id"] for s in services], ("Summary|ServiceId", "Summary|Version", "Summary|Status"))
    parent, _ = await run.objects(["ParentSupervisorService"])
    st = await run.stats([p["id"] for p in parent], ("Summary|NotReadySupervisorServices",))
    not_ready = sum(int(v.get("summary|notreadysupervisorservices") or 0) for v in st.values())
    rows = []
    for s in services:
        q = pr.get(s["id"], {})
        rows.append({"서비스(service)": s["name"], "버전(version)": q.get("summary|version", "-"),
                     "상태(status)": q.get("summary|status", "-"), "health": _health(s["health"])})
    rows.sort(key=lambda r: r["상태(status)"] == "ReconcileSucceeded")
    head = (f"Supervisor 서비스(services) {len(rows)}개(Operations 가 개별 객체로 가진 것)"
            + (f", Operations 집계의 준비 안 됨(NotReadySupervisorServices) {not_ready}개." if st else
               ", 준비 안 됨 집계 값 없음(no value)."))
    odd = [r["서비스(service)"] for r in rows if r["상태(status)"] not in ("ReconcileSucceeded", "-")]
    if odd:
        # 랩: harbor 가 ReconcileFailed 인데 Operations health 는 GREEN 이었다 -- 상태로 말한다.
        head += (" 준비 안 됨으로 보이는 것(not reconciled): "
                 + ", ".join(f"{r['서비스(service)']}({r['상태(status)']})" for r in rows
                             if r["서비스(service)"] in odd) + " -- Operations health 색과 따로 봄.")
    if odd or not_ready:
        run.problems.append("service")
    if not_ready and not odd:
        # 랩: 집계는 1 인데 개별 서비스 넷은 모두 ReconcileSucceeded -- 어느 것인지 말할 수 없다.
        head += " 개별 서비스 상태로는 어느 것인지 확인되지 않음(not identified; 표 밖의 서비스일 수 있음)."
    return head + note, rows, "SupervisorService"


async def _alerts_view(run: _Run, request: str, name: str,
                       alerts: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]], str]:
    scope = ""
    if _CRITICAL.search((request or "").lower()):
        crit = [a for a in alerts if str(a.get("alertLevel") or "").upper() == "CRITICAL"]
        if crit:
            alerts, scope = crit, " 심각도 Critical."
        else:
            # 운영자는 Critical 이 없으면 그다음으로 나쁜 것을 원한다 -- 넓힌 것을 말한다.
            alerts = [a for a in alerts if str(a.get("alertLevel") or "").upper() == "IMMEDIATE"]
            scope = " Critical 0건이라 Immediate 로 넓힘(widened)."
    ids = list(dict.fromkeys(str(a.get("resourceId") or "") for a in alerts if a.get("resourceId")))
    names: Dict[str, Tuple[str, str]] = {}
    if ids:
        got = await run.send("getResources", query={"resourceId": ids, "pageSize": len(ids)})
        for r in got.get("resourceList") or []:
            x = _row(r)
            names[x["id"]] = (x["name"], x["kind"])
    rows = []
    for a in alerts:
        obj, kind = names.get(str(a.get("resourceId") or ""), ("?", "?"))
        rows.append({"알림(alert)": _alert_name(a), "심각도(level)": str(a.get("alertLevel") or "-"),
                     "대상(object)": obj, "종류(kind)": kind})
    want = (name or "").strip().lower()
    note = ""
    if want:
        hit = [r for r in rows if want in r["대상(object)"].lower()]
        note = "" if hit else f" '{name}' 대상의 알림 없음 -- 전체 기준."
        rows = hit or rows
    head = (f"VKS·Supervisor 활성 알림(active alerts; SupervisorAdapter 객체와 vCenter 의 Pod·네임스페이스·"
            f"Supervisor) {len(rows)}건.{scope} 심각도 순.")
    return head + note, rows, ADAPTER


# 잘린 낱말 하나를 버릴 때 되돌아가는 최대 글자 수 -- 긴 객체 이름("kubernetes-cluster-2zt4-np-s3vq-ftjs4f9" 39자)도 들어간다.
# How far back a cut may move to drop one broken word; long object names fit.
_WORD_BACK = 48


def _at_word(text: str) -> str:
    """상한에서 자른 글을 낱말 경계까지 물린다. "…구성 상태(config/kubernetes) REMOVING/WARNING. VKS 클러스터 2개(Supervi" 처럼
    낱말 중간에서 끊기면 잘린 조각("Supervi", "CRITICA")이 이름이나 값처럼 읽힌다(#658 O-18, 리뷰 625 R2-6). 공백이 가까이에
    없으면(한 낱말이 아주 길면) 그대로 둔다 -- 더 버리면 답이 거의 남지 않는다.
    Moves a cut at the size cap back to a word boundary: cut inside a word, the stump ("Supervi", "CRITICA") reads like
    a name or a value (#658 O-18). With no blank near the end (one very long word) the cut stays where it is."""
    text = text.rstrip()
    at = max(text.rfind(" "), text.rfind("\n"))
    if at <= 0 or len(text) - at > _WORD_BACK:
        return text
    return text[:at].rstrip()


async def answer(svc, request: str, name: str = "", budget: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """한 번의 ops_query 로 VKS·Supervisor 질문에 표 하나로 답한다."""
    from .tools import wire_len                 # tools 가 이 모듈을 import 하므로 여기서
    if _CHANGE.search((request or "").lower()):
        # 읽기 전용: 바꾸는 요청에 "기간 추이는 지원 안 함" 을 답하면 엉뚱하다(100문항 "VKS 클러스터 삭제해줘").
        return _fail("read only", "이 도구는 읽기 전용이라 VKS·Supervisor 를 만들거나 바꾸거나 지우지 않음(read-only). "
                                  "지금 상태는 'VKS 클러스터 상태' 처럼 물어보세요.", "read_only")
    low = (request or "").lower()
    if name and _KIND_NAME.fullmatch(name.strip().lower()):
        if _CONTROL_PLANE.fullmatch(name.strip().lower()) and not _CONTROL_PLANE.search(low):
            request = f"{request} 컨트롤 플레인"          # name "Control-Plane": the role asked, read as the filter (R744-5)
        name = ""
    run = _Run(svc)
    zero_of = None
    if asks_zero(low):
        # zero 보기는 먼저 VKS 클러스터를 읽어 이 문장이 정말 그 질문인지 가린다(_zero_scope). 아니면 main 이 하던 대로:
        # 쿠버네티스 낱말이 없던 문장은 이 모듈 밖으로(None), 있던 문장은 아래의 원래 판정으로.
        # The zero view first reads the VKS clusters to tell whether the sentence is that question (_zero_scope). If
        # not, what main did: a sentence without a Kubernetes word leaves this module (None), one with it goes on to
        # the original checks below.
        try:
            zero_of = await _zero_scope(run, request, name)
        except _NoData as exc:
            return _none(str(exc))
        except _Fail as exc:
            return _fail(str(exc), f"Operations VKS·Supervisor 조회 실패(query failed): {exc}.")
        if zero_of is None and not _plain_asks(low, name):
            return None
    if (zero_of is None and _UNSUPPORTED.search(low)) or (zero_of is not None and _per_node(low)):
        # 뒤쪽: VKS 클러스터가 있는 환경에서 노드 하나하나를 물은 문장(O-05) -- 목록 한 번을 읽은 뒤다.
        # The second half: single nodes asked about where VKS clusters exist (O-05), after the one listing read.
        return _fail("not supported", (
            "VKS·Supervisor 는 VCF Operations 의 지금 값(상태·개수·알림)만 답함. 기간 추이·원인·로그·변경은 이 "
            "경로에서 지원 안 함(not supported here). 원인·로그는 Operations for Logs(logs_incident·logs_query), "
            "지금 상태는 'VKS 클러스터 상태', '실행 안 되는 파드' 처럼 물어보세요."), "not_supported")
    which = "zero" if zero_of is not None else _plain_view(low)
    try:
        # 계정 표는 Supervisor 알림과 무관하다: 그 조회가 실패해도 계정은 답한다. / The accounts have nothing to do with the Supervisor's alerts.
        alerts = await run.alerts() if which != "accounts" else []
        if which == "accounts":
            head, rows, kind = await _accounts(run)
        elif which == "zero":
            head, rows, kind = await _zero(run, zero_of, name, request)
        elif which in ("nodes", "overview") and name and await _guest_named(run, name, request):
            # "kubernetes-cluster-2zt4 노드 몇 개야": that VKS cluster's nodes are its row in the overview, not the
            # Supervisor's nodes (159 11-19 answered 7 Supervisor nodes for a cluster of 2). Its row only, exactly
            # (R744b-1), and its counts lead the first line whichever way the sentence came (R744b-4): under a 1000 cap
            # the row was cut and only the Supervisor's "노드 7" was left (R744-3).
            which = "overview"
            head, rows, kind = await _overview(run, name, alerts, request, exact=True)
            if rows:
                # Its own line above the Supervisor block: the counts asked about come first (readability, 11-19).
                # 물은 클러스터의 수가 Supervisor 묶음 위의 제 줄에 먼저 온다(가독성, 11-19).
                head = "**" + _cluster_counts(rows[0]).strip() + "**\n" + head
        elif which == "overview":
            head, rows, kind = await _overview(run, name, alerts, request)
        elif which == "nodes":
            head, rows, kind = await _nodes(run, name, request)
        elif which == "namespaces":
            head, rows, kind = await _namespaces(run, name, request)
        elif which == "workloads":
            head, rows, kind = await _workloads(run, request, name)
        elif which == "oom":
            head, rows, kind = await _oom(run, name)
        elif which == "vsphere_ns":
            head, rows, kind = await _vsphere_namespaces(run, name)
        elif which == "pods":
            head, rows, kind = await _pods(run, request, name)
        elif which == "pvc":
            head, rows, kind = await _pvcs(run, name, request)
        elif which == "services":
            head, rows, kind = await _services(run, name)
        else:
            head, rows, kind = await _alerts_view(run, request, name, alerts)
    except _NoData as exc:
        return _none(str(exc))
    except _Fail as exc:
        return _fail(str(exc), f"Operations VKS·Supervisor 조회 실패(query failed): {exc}.")
    # 수집 경고는 어느 보기든 맨 앞에(QA H2, L3).
    stale = _stale_line(alerts)
    if which in ("overview", "alerts"):
        for a in alerts:
            run.problems += [p for rx, p in _ALERT_DOC if rx.search(_alert_name(a))]
    if stale:
        run.problems.append("collect")
    # 관련 문서는 문제가 보일 때만(관리자 2026-10-16: "관련이 있는 KB 가 있으면 적재된 KB 에서 맵핑").
    if BULLET in head:
        # The overview's head is a title and items: its remarks are items too, the collection warning a line above.
        # 개요 머리는 제목 + 항목이다: 덧붙이는 말도 항목, 수집 경고는 그 위의 한 줄.
        docs = related(run.problems).strip()
        head = ((stale.strip() + "\n" if stale else "") + head + "".join(BULLET + n for n in run.notes)
                + (BULLET + docs if docs else ""))
    else:
        # The collection warning on its own line in every view: run into the first sentence it hid the count (11-19).
        # 수집 경고는 어느 보기든 제 줄에: 첫 문장에 붙어 있으면 수가 묻혔다(11-19).
        head = ((stale.strip() + "\n" if stale else "") + head + "".join(" " + n for n in run.notes)
                + related(run.problems))
    used = {"source": "VCF Operations", "adapterKind": K8S_ADAPTER if which == "accounts" else ADAPTER, "resourceKind": kind, "view": which}
    if run.problems:
        used["docs"] = KB_STATE
    cap = budget or svc.config.max_response_chars
    offers = next_questions(which, request, alerts, rows)
    if run.zero:
        # 답이 꺼낸 의문을 칩으로: "미수집" 이라고만 하고 그 이유를 물을 길이 없었다(#497). 진행 중 알림이 있으면 그 칩 다음이다
        # -- 알림이 먼저라는 순서(#492)는 그대로.
        # The question the answer raises becomes a chip: it said "not collected" and offered no way to ask why (#497).
        # After the alerts chip when there is one: alerts first (#492) stands.
        lead = [q for q in offers if q == ALERTS_NEXT]
        offers = (lead + [ZERO_NEXT] + [q for q in offers if q not in (ALERTS_NEXT, ZERO_NEXT)])[:3]

    def build(shown: List[Dict[str, Any]], inside: str = "") -> Dict[str, Any]:
        first = head.replace(INSIDE, inside or run.inside_long)
        if len(shown) < len(rows):
            first += (BULLET + f"표에는 {len(rows)}개 중 {len(shown)}개만 표시" if BULLET in first
                      else f" 표시(shown) {len(shown)}/{len(rows)}.")
        return {"status": "ok", "ok": True, "reply": svc._reply_with_table(first, shown), "used": used,
                "note": "Print `reply` verbatim, all tables. One call answered it.", "next": offers}

    def fit(inside: str = "") -> Tuple[int, Dict[str, Any]]:
        keep = len(rows)
        out = build(rows, inside)
        while keep > 0 and wire_len(out) > cap:
            keep -= 1
            out = build(rows[:keep], inside)
        return keep, out
    keep, out = fit()
    if keep < len(rows) and run.inside_short:
        # Kubernetes 통합 대목이 행을 밀어냈으면 짧은 꼴로 -- 표가 본문이다(622-3).
        # When the Kubernetes integration remark cost rows, its short form: the table is the answer (622-3).
        keep2, out2 = fit(run.inside_short)
        if keep2 > keep or wire_len(out) > cap:
            keep, out = keep2, out2
    # 행을 다 빼도 넘으면 칩, 그다음 첫 줄 끝을 줄인다 -- 상한을 넘긴 답은 플랫폼이 중간에서 자른다(규칙 5).
    # Still over with no row left: the chips go, then the first line's tail. An answer over the cap is cut mid-way by
    # the platform (rule 5).
    while wire_len(out) > cap and out.get("next"):
        out["next"] = out["next"][:-1]
        if not out["next"]:
            del out["next"]
    if wire_len(out) > cap:
        tail = " …(상한으로 줄임, cut at the size cap)"
        text = out["reply"]
        over = wire_len(out) - cap
        out["reply"] = _at_word(text[:max(0, len(text) - over - len(tail) - 8)]) + tail
        while wire_len(out) > cap and len(out["reply"]) > len(tail):
            out["reply"] = _at_word(out["reply"][:-len(tail) - 40]) + tail
    return out
