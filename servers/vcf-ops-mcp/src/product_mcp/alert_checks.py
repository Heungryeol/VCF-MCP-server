"""알림 이름 -> 그 알림 다음에 확인할 것 하나(#384).

159, 2026-11-09·11-11: "vMotion 이 켜진 VMkernel 어댑터 사이 핑 시험 실패" CRITICAL 두 건을 보여 준 답 밑의 칩이 알림 요약·용량
질문뿐이었다. 그다음 할 일은 VMkernel MTU 확인이고, 직접 물었더니 원인(esx08 vmk1 만 MTU 1500)이 바로 보였다.

칩은 지어내지 않는다: 여기 있는 문장은 vCenter 의 VMkernel 표(vcenter_mcp.vim_client 의 host_vmk)가 답하는 문장 하나뿐이고,
이 서버(Ops 도구)는 VMkernel 어댑터의 MTU 를 읽지 않는다 -- Operations 제품에 그 값이 없다는 말이 아니다(확인하지 않았다).
그래서 이 문장이 Ops 도구로 와서 어느 전용 경로도 받지 않으면 vCenter 로 넘긴다(handover) -- 전에는 객체 목록(이름·종류·id)이
답처럼 나갔다.

칩의 클러스터 이름은 문장에 실릴 뿐이다: vCenter 의 VMkernel 표는 클러스터로 좁히지 않고 전체 호스트를 낸다(2026-11-14 확인,
리뷰 621-3 -- 좁히는 것은 vCenter 쪽의 후속 일이다). 이름이 있어도 원인(esx08 vmk1 만 1500)은 표에 보인다.

Alert name -> the one thing to check next (#384). Two CRITICAL "ping test between VMkernel adapters with vMotion
traffic" alerts were followed by summary and capacity chips only; the next step is the VMkernel MTU, and asked by hand
it showed the cause at once (esx08 vmk1 alone at MTU 1500). Nothing is invented: the only sentence here is the one
vCenter's VMkernel table (host_vmk) answers, and this server (the Ops tools) does not read a VMkernel adapter's MTU --
which is not a claim that the Operations product lacks the value (unverified). So the sentence, when it reaches an Ops
tool and no dedicated route takes it, is handed to vCenter. Before, it was answered with the bare object list.

The cluster name in the chip only rides in the sentence: vCenter's VMkernel table does not narrow to a cluster and
lists every host (checked 2026-11-14, review 621-3; narrowing is a follow-up on the vCenter side). The cause (esx08
vmk1 alone at 1500) shows in the table all the same.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional, Tuple

# 칩의 꼬리: tools._scoped_next 가 이 글자로 조치 쪽 칩(①)임을 알아본다.
# The chip's tail: tools._scoped_next recognises an action chip (group 1) by it.
VMK_MTU_TAIL = "VMkernel MTU 보여줘"

# VMkernel 어댑터 사이의 핑·MTU 시험 알림만. "vMotion" 낱말 하나로 넓히지 않는다 -- "vMotion 실패"·"vMotion 라이선스"
# 알림 밑의 MTU 칩은 그 답에서 이어지는 질문이 아니다. VMkernel 은 낱말 전체여야 하고(vmk<n>·이름 속 vmk 는 아니다),
# 시험은 MTU·packet size·jumbo·"ping test" 여야 한다: 맨 "ping" 과 vmk<n> 을 받던 때 "VM vmk-jump01 ping latency is high"·
# "Host VMkernel port vmk1 ping to gateway failed" 밑에 MTU 칩이 붙었다(리뷰 621-8). 게이트웨이의 통합 이슈 답(issues.py
# _ALERT_NEXT, #412)은 vmotion·mtu·ping test·vmkernel 가운데 하나만 있어도 같은 칩을 낸다 -- 거기가 더 넓다.
# Only a ping / MTU test between VMkernel adapters. Not any alert with "vMotion" in it: an MTU chip under a failed
# migration or a license alert does not follow from that answer. VMkernel must be the whole word (not vmk<n>, not a
# vmk inside a name) and the test must be MTU, packet size, jumbo or "ping test": with a bare "ping" and vmk<n>
# accepted, "VM vmk-jump01 ping latency is high" and "Host VMkernel port vmk1 ping to gateway failed" got the MTU chip
# (review 621-8). The gateway's issue digest (issues.py _ALERT_NEXT, #412) offers the same chip on any one of vmotion,
# mtu, ping test, vmkernel -- it is the wider of the two.
_VMK = re.compile(r"(?<![a-z0-9._-])vmkernels?(?![a-z0-9_-])", re.I)
_PROBE = re.compile(r"(?<![a-z0-9._-])mtu(?![a-z0-9_-])|packet\s*size|jumbo|ping\s*test", re.I)
# vCenter 의 VMkernel 표가 서비스로 알아듣는 말(vim_client._VMK_SERVICE_ASK). 알림 이름에서 읽는다 -- 객체 이름이 아니다:
# "vSAN Cluster(ks-mgmt-cl01)" 의 "…with vMotion traffic enabled" 는 vMotion 문제다.
# The service words vCenter's VMkernel table reads. Taken from the alert's name, not the object's: "…with vMotion
# traffic enabled" on "vSAN Cluster(ks-mgmt-cl01)" is a vMotion problem.
_SERVICES = (("vmotion", "vMotion"), ("vsan", "vSAN"))
# 알림 표의 대상 "vSAN Cluster(ks-mgmt-cl01)" -> vCenter 가 아는 클러스터 이름. 다른 꼴의 대상(VM, 어댑터 인스턴스,
# "a, b 외 2")은 이름 없이 묻는다 -- vCenter 가 모르는 이름을 문장에 실으면 그 이름을 찾다 빈손이 된다.
# The alert table's object "vSAN Cluster(ks-mgmt-cl01)" -> the cluster name vCenter knows. Any other shape (a VM, an
# adapter instance, "a, b 외 2") asks without a name: a name vCenter does not know would be looked up and miss.
_VSAN_OBJECT = re.compile(r"^\s*vSAN Cluster\(([A-Za-z0-9][A-Za-z0-9._-]*)\)\s*$", re.I)
_PLAIN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def chip(alert: Any, obj: Any = "", cluster: str = "") -> str:
    """이 알림 다음에 확인할 질문, 없으면 "". 문장에 싣는 이름은 cluster(부르는 쪽이 확인한 컴퓨트 클러스터 이름)가 이름꼴이면
    그것, 아니면 표의 대상이 "vSAN Cluster(<이름>)" 꼴일 때의 <이름>, 둘 다 아니면 없다.
    The question to check next for this alert, or "". The name in the sentence is `cluster` (a compute cluster name the
    caller confirmed) when it is name-shaped, else the <name> of an object shown as "vSAN Cluster(<name>)", else none."""
    name = str(alert or "")
    if not (_VMK.search(name) and _PROBE.search(name)):
        return ""
    low = name.lower()
    service = next((label for word, label in _SERVICES if word in low), "")
    where = cluster if _PLAIN_NAME.match(cluster or "") else ""
    if not where:
        m = _VSAN_OBJECT.match(str(obj or ""))
        where = m.group(1) if m else ""
    return " ".join(part for part in (where, service, VMK_MTU_TAIL) if part)


def first_chip(pairs: Iterable[Tuple[Any, Any]], cluster: str = "") -> str:
    """보인 알림(이름, 대상)들 가운데 첫 확인 질문. 핑 시험 알림은 작은 패킷·큰 패킷 둘이 같이 뜬다 -- 같은 질문 하나면 된다.
    The first check question among the alerts shown. The small- and large-packet alerts come together; one chip does."""
    for alert, obj in pairs:
        found = chip(alert, obj, cluster)
        if found:
            return found
    return ""


def is_chip(question: str) -> bool:
    return str(question or "").endswith(VMK_MTU_TAIL)


# Ops 도구로 온 "… VMkernel MTU 보여줘": 넘기는 문장은 양의 조건으로 정한다 -- VMkernel(또는 vmk<n>)과 MTU 가 낱말로 있고,
# 이름·숫자·서비스 낱말·어댑터/범위 낱말·읽기 낱말·조사를 빼면 남는 낱말이 없을 때만. 막는 낱말 목록(알림·방법·변경 …)으로
# 정하던 때는 목록에 없는 낱말의 문장이 전부 넘어갔다: "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아"(느려짐 분석),
# "esx08 VMkernel MTU 관계 보여줘"(관계도), "VMkernel MTU 이슈 정리해줘"(알림 표), "VMkernel MTU 어떻게 확인해?"(문서)가
# vCenter 의 VMkernel 표로 갔다(리뷰 621-1). 모르는 낱말이 하나라도 있으면 넘기지 않는다 -- 그 문장은 전의 답 그대로다.
# "… VMkernel MTU 보여줘" asked of an Ops tool: what is handed over is decided positively -- VMkernel (or vmk<n>) and MTU
# as words, and nothing left once names, numbers, service words, adapter / scope words, read words and particles are
# taken out. Decided by a list of blocking words (alert, how-to, change …), every sentence with a word off that list
# went over: a slowdown sentence, a relations sentence, an alert digest and a how-to all got vCenter's VMkernel table
# (review 621-1). One unknown word and the sentence stays with the answer it had.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*|[가-힣]+")
_VMK_WORD = re.compile(r"vmkernels?|vmk\d*", re.I)
# 이름꼴: 글자와 숫자·줄표·점이 섞인 낱말(esx08, ks-mgmt-cl01, esx08.rainbow.lab). "vmk-test-01" 도 이름이다 -- VMkernel 이 아니다.
# Name-shaped: letters mixed with digits, hyphens or dots. "vmk-test-01" is a name too, not a VMkernel adapter.
_NAME = re.compile(r"(?=.*[a-z])(?=.*[0-9._-])[a-z0-9][a-z0-9._-]*", re.I)
_LATIN_OK = frozenset(
    "mtu vmotion vsan management mgmt nsx tep provisioning replication ft "        # vim_client._VMK_SERVICE_ASK
    "adapter adapters nic nics port ports interface interfaces cluster clusters host hosts value values size "
    "show list get display check tell what whats is are me the of on in for with all every each and a an "
    "please current now "                # no "per": vCenter reads "… per host" as a count by MTU, not the VMkernel table
    "mismatch mismatched compare different differ same".split())                   # 비교·판단 (R2-2, 아래 주석)
_KO_OK = frozenset(
    "클러스터 호스트 전체 모든 모두 각 어댑터 포트 인터페이스 관리 트래픽 담당 담당하는 "
    "값 설정 설정값 구성 목록 표 현황 상태 정보 현재 지금 크기 "
    "보여줘 보여 보여주세요 알려줘 알려주세요 확인 확인해줘 확인해 확인해주세요 조회 조회해줘 정리 정리해줘 정리해서 "
    "얼마야 얼마 얼마인지 뭐야 맞아 맞는지 인 있어 줘 좀 "
    # 비교·판단(R2-2): MTU 불일치를 찾는 것이 #384 의 취지이고 vCenter 의 표는 첫 줄에 "같은 포트그룹의 다른 호스트와 다른
    # MTU: …" 를 답한다 -- 이 낱말이 없을 때 "VMkernel MTU 가 다른 호스트 찾아줘" 는 객체 목록이 ok 로 나갔다. "점검"·"문제"·
    # "이상" 은 넣지 않는다(게이트웨이의 이슈 요약·판단 근거가 필요한 문장), vDS·분산 스위치는 모르는 낱말이라 남는다.
    # Comparing / judging (R2-2): finding an MTU mismatch is what #384 is about and vCenter's table opens with the
    # adapters that differ; without these words "VMkernel MTU 가 다른 호스트 찾아줘" got the object list as ok. Not
    # 점검 / 문제 / 이상 (the gateway's digest, or a judgement needing grounds); vDS words stay unknown, so they stay.
    "불일치 비교 비교해줘 다른 같은 정상 정상이야 정상인지 찾아 찾아줘".split())
_KO_PARTICLE = ("에서의", "에서", "에는", "으로", "이랑", "의", "은", "는", "이", "가", "을", "를", "에", "로", "도", "만", "와", "과",
                "랑", "별")


def _is_read_word(tok: str) -> bool:
    if tok in _KO_OK or tok in _KO_PARTICLE:
        return True
    return any(tok.endswith(p) and tok[:-len(p)] in _KO_OK for p in _KO_PARTICLE)


def asks_vmk_mtu(request: str, name: str = "") -> bool:
    """vCenter 의 VMkernel 표가 받는 MTU 문장: VMkernel 낱말이 있거나, vMotion 이 MTU(또는 어댑터) 바로 앞에 있다 -- "vMotion MTU
    보여줘" 는 vCenter 가 VMkernel 표로 받는다(vim_client.match_fleet_query 로 확인, 11-16; management·vSAN·TEP 만 말한 문장은 받지
    않는다, #658 O-06). vMotion 이 떨어져 있으면("vMotion NIC MTU") 넘기지 않는다(#704 Q704-1, `_vmotion_before_mtu`).
    An MTU sentence vCenter's VMkernel table takes: it has a VMkernel word, or vMotion stands right before MTU (or
    어댑터) -- vCenter routes "vMotion MTU 보여줘" to that table (checked against match_fleet_query; not so for
    management, vSAN or TEP alone, nor for vMotion elsewhere in the sentence)."""
    asks, vmk, vmotion = _read_mtu(request, name)
    return asks and (vmk or vmotion)


def asks_mtu_alone(request: str, name: str = "") -> bool:
    """MTU 를 읽어 달라는데 VMkernel 낱말도, MTU 바로 앞의 vMotion 도 없는 문장("esx08 MTU 보여줘", "vSAN MTU 확인해줘",
    "vMotion NIC MTU 보여줘"). Ops 에는 MTU 값이 없고 vCenter 도 이 문장 그대로는 받지 않는다 -- 넘기지 않고, 받는 문장을 칩으로
    준다(notice).
    An MTU read with no VMkernel word and no vMotion right before MTU. Operations has no MTU value and vCenter does not
    take the sentence as it is: not handed over, answered with the sentence vCenter does take as a chip (notice)."""
    asks, vmk, vmotion = _read_mtu(request, name)
    # "MTU 가 뭐야" 는 값을 읽어 달라는 말이 아니라 낱말의 뜻을 묻는다 -- 대상(이름·서비스·종류 낱말)이 하나도 없이 "뭐야" 로
    # 끝나면 받지 않는다(문서 쪽 질문). / "MTU 가 뭐야" asks what the word means, not for a value: with no target at all
    # (a name, a service or a kind word) and a "what is" ending it is not taken (a document question).
    if asks and not (vmk or vmotion) and _WHAT_IS.search(request or "") and not _has_target(request, name):
        return False
    # NSX·TEP 의 MTU 는 NSX 의 값이다 -- "NSX VMkernel MTU" 칩을 줄 일이 아니다(QA). / NSX's own value, not this notice's.
    if re.search(r"(?<![a-z0-9_.-])(?:nsx|tep)(?![a-z0-9_.-])", request or "", re.I):
        return False
    return asks and not (vmk or vmotion)


_WHAT_IS = re.compile(r"뭐야|무엇|뭔가요|뭐에요|뭐예요|이란|(?<![a-z])what(?:'?s| is)(?![a-z])", re.I)
_TARGET_WORD = frozenset("vsan management mgmt nsx tep provisioning replication ft cluster clusters host hosts "
                         "클러스터 호스트 관리".split())


def _has_target(request: str, name: str = "") -> bool:
    if (name or "").strip():
        return True
    for tok in _TOKEN.findall(request or ""):
        tok = tok.rstrip(".").lower()
        if tok != "mtu" and (_NAME.fullmatch(tok) or tok in _TARGET_WORD
                             or any(tok.endswith(p) and tok[:-len(p)] in _TARGET_WORD for p in _KO_PARTICLE)):
            return True
    return False


def _read_mtu(request: str, name: str = ""):
    """name: 도구의 name 인자 -- 이름꼴이 아니어도(한글 이름) 대상 이름이므로 문장에서 먼저 지운다. 모델이 name 칸에
    VMkernel 낱말 자체를 넣으면(name="vmk1", "VMkernel", "MTU") 지우지 않는다 -- 지우면 문장에 VMkernel 이 없어진다(R2-3).
    name: the tool's name argument; an object name whatever its shape, so it is taken out of the sentence first. Not
    when the model put the VMkernel word itself there (name="vmk1"): removing it leaves no VMkernel in the sentence."""
    text = request or ""
    given = (name or "").strip()
    if given and not (_VMK_WORD.fullmatch(given) or given.lower() == "mtu"):
        text = re.sub(re.escape(given), " ", text, flags=re.I)
    vmk = mtu = False
    after_number = False
    for tok in _TOKEN.findall(text):
        tok = tok.rstrip(".").lower()
        # "MTU 9000 으로 설정": 숫자 + 으로/로 는 그 값으로 바꾸라는 말이다 -- 조회 표로 넘기지 않는다(R2-5). "9000 인 호스트"·
        # "9000 맞아?" 는 값을 읽는 말이라 넘긴다.
        # A number followed by 으로/로 asks to change to that value: not handed to a read table (R2-5). "9000 인 호스트" and
        # "9000 맞아?" read the value and go over.
        if after_number and tok in ("으로", "로"):
            return False, False, False
        after_number = tok.isdigit()
        if _VMK_WORD.fullmatch(tok):
            vmk = True
        elif tok == "mtu":
            mtu = True
        elif not (tok.isdigit() or tok in _LATIN_OK or _NAME.fullmatch(tok) or _is_read_word(tok)):
            return False, False, False
    return mtu, vmk, _vmotion_before_mtu(request)


def _vmotion_before_mtu(request: str) -> bool:
    """"vMotion" 낱말 바로 뒤가 MTU(또는 어댑터…)인지 -- 사용자가 쓴 문장 그대로에서 본다(name 인자를 지우기 전).
    vCenter 는 문장을 소문자로 바꾸고 글자·숫자·한글이 아닌 것을 지운 뒤 "vmotionmtu"·"vmotion어댑터" 가 들어 있을 때만 VMkernel
    표로 받는다(vim_client 의 host_vmk). 게이트웨이는 문장을 그대로 넘기므로 같은 규칙이어야 한다: vMotion 낱말이 문장 어디에든
    있으면 넘기던 때는 "vMotion NIC MTU 보여줘" 가 네트워크 목록, "esx08 MTU vMotion" 이 esx08 의 VM 47대로 ok 답이 됐다
    (#704 Q704-1). vCenter 의 규칙보다 좁은 것은 괜찮다 -- 넘기지 않은 문장은 VMkernel 낱말을 넣은 칩(notice)으로 답한다.
    이름은 낱말 전체가 "vmotion" 일 때만이다: "vmotion-test01 MTU 보여줘" 의 vmotion-test01 은 객체 이름이다.
    Whether the word vMotion stands right before MTU (or 어댑터…), in the sentence as written (before the name
    argument is taken out). vCenter lowercases the sentence, drops all but letters, digits and Hangul and takes it as
    the VMkernel table only with "vmotionmtu" or "vmotion어댑터" in it (vim_client host_vmk); the gateway hands the
    sentence over unchanged, so the rule must be the same. With vMotion counted anywhere, "vMotion NIC MTU 보여줘" got
    the network list and "esx08 MTU vMotion" esx08's 47 VMs as ok answers. Narrower than vCenter is fine: a sentence
    not handed over gets the notice whose chip carries the VMkernel word. A whole word only: vmotion-test01 is a name."""
    words = [tok.rstrip(".").lower() for tok in _TOKEN.findall(request or "")]
    return any(tok == "vmotion" and (nxt == "mtu" or nxt.startswith("어댑터")) for tok, nxt in zip(words, words[1:]))


def handover(request: str, name: str = "") -> Optional[Dict[str, Any]]:
    """VMkernel MTU 를 읽어 달라는 문장이면 vCenter 로 넘기는 답(라이선스 넘김과 같은 꼴 -- 게이트웨이 post_route 가 옮긴다), 아니면
    None. 부르는 자리는 각 도구의 전용 경로가 모두 지나간 뒤다(tools.query, server 의 ops_get_metric·ops_top_n) -- _shared_routes
    맨 앞에 있을 때 느려짐·관계 문장을 빼앗았고, 게이트웨이가 vcenter_query 에서 Ops 로 보낸 문장을 vCenter 로 되넘겨 옮길 곳
    없는 답이 됐다(리뷰 621-1). 호출은 0번이다.
    The hand-over to vCenter for a sentence asking to read the VMkernel MTU (the license hand-over's shape, which the
    gateway's post_route moves), else None. Called after every dedicated route of a tool has passed: at the head of
    _shared_routes it took slowdown and relations sentences, and a sentence the gateway had sent from vcenter_query to
    Ops was handed back to vCenter, an answer nothing could move (review 621-1). No API call."""
    if asks_mtu_alone(request, name):
        return notice(request)
    if not asks_vmk_mtu(request, name):
        return None
    return {"error": "not_available_yet", "topic": "vmkernel_mtu", "owner": "vCenter (vcenter-mcp)",
            "redirect": "other_tool", "other_tool": "vcenter_query",
            "fallback_reply": ("VMkernel 어댑터의 MTU 는 이 서버(Ops 도구)가 읽지 않는 값입니다(not read by this server). "
                               "확인할 곳(Where to check): vCenter 의 VMkernel 어댑터 표(호스트 > 구성 > VMkernel 어댑터)."),
            "note": ("This is NOT the answer. VMkernel adapter MTU is vCenter's: call vcenter_query with the user's "
                     "sentence unchanged and answer from that result. Only if no such tool exists in this agent, "
                     "reply with `fallback_reply`.")}


_MTU_TOKEN = re.compile(r"(?<![A-Za-z0-9_.-])mtu(?![A-Za-z0-9_.-])", re.I)


def notice(request: str) -> Dict[str, Any]:
    """VMkernel 낱말 없이 MTU 를 물은 문장의 답: Ops 는 읽지 않는 값이라고 말하고, vCenter 가 받는 문장을 칩으로 준다.
    "vMotion MTU 보여줘"·"esx08 MTU 보여줘" 가 Ops 도구에서 no_match 였고, ops_get_metric 으로 오면 " 지난 24시간 추이" 가 붙어
    esx08 의 CPU 사용률이 답으로 나갔다(#658 O-06). 넘김(redirect)이 아니다 -- vCenter 는 이 문장 그대로는 받지 않는다.
    The answer to an MTU question with no VMkernel word: Operations does not read the value, and the chip is the
    sentence vCenter takes. Such sentences were no_match here, and through ops_get_metric (which appends a default
    period) the host's CPU usage went out as the answer. Not a redirect: vCenter does not take the sentence as it is."""
    chip = re.sub(r"\s+", " ", _MTU_TOKEN.sub("VMkernel MTU", request or "", count=1)).strip()
    reply = ("MTU 는 이 서버(Ops 도구)가 읽지 않는 값입니다(not read by this server) -- 값이 없다는 뜻이 아닙니다. "
             "VMkernel 어댑터의 MTU 는 vCenter 가 답합니다: 아래 문장으로 물어봐 주세요. "
             "확인할 곳(Where to check): vCenter 의 호스트 > 구성 > VMkernel 어댑터, 분산 스위치의 MTU 는 스위치 설정.")
    # owner 를 싣지 않는다: 게이트웨이(handover.refused_for)는 owner 가 있는 not_available_yet 을 넘김으로 읽어 이 문장을 그대로
    # vcenter_query 로 보낸다 -- vCenter 는 이 문장을 받지 않아 안내도 칩도 사용자에게 가지 않았다(QA F4).
    # No `owner`: the gateway reads a not_available_yet that names an owner as a hand-over and sends this very sentence
    # to vcenter_query, which does not take it -- neither the notice nor the chip reached the user.
    return {"error": "not_available_yet", "topic": "mtu", "suggested_reply": reply, "next": [chip]}


# 0건 + vSAN 객체 안내 답(tools._alert_scoped)에 확인 칩을 붙일 문장인지 -- 양의 조건이다: 대상 이름을 뺀 문장의 낱말이
# 모두 알림·읽기·기간·심각도 낱말이거나 네트워크 쪽 낱말일 때만. 다른 주제 낱말이 하나라도 있으면("디스크 연결 알림",
# "스토리지 네트워크 알림") 네트워크 낱말이 있어도 그 주제가 이긴다. 알림 경로의 낱말 표로 "다른 주제" 를 찾던 때는 표에 없는
# 주제(스토리지·하드웨어·성능·라이선스·백업·보안·전원·HA·스냅샷)의 답 밑에 MTU 칩이 붙었다(리뷰 R2-1, 621-5 의 남은 틈).
# vSAN 은 통과시킨다: 안내가 바로 그 vSAN 객체의 알림이다.
# Whether a zero answer carrying the vSAN remark (tools._alert_scoped) gets the check chip -- decided positively: every
# word of the sentence without the target's names is an alert / read / period / severity word or a network word. One
# word of another topic ("disk connection alerts") wins over a network word. Looking for "another topic" in the alert
# path's word tables left the chip under topics those tables do not list (storage, hardware, performance, license,
# backup, security, power, HA, snapshot; review R2-1). vSAN passes: the remark is that object's alerts.
_NETWORK_WORD = re.compile(r"네트워크|통신|연결|핑|network|connectivity|vmotion|vsan|vmkernels?|vmk\d*|ping|mtu", re.I)
_ALERT_LATIN = frozenset(
    "alert alerts alarm alarms issue issues problem problems warning warnings critical immediate info error errors "
    "active open resolved canceled show list for the of on in any are is there all cluster last past today yesterday "
    "day days hour hours week weeks summary".split())
_ALERT_KO = frozenset(
    "알림 알람 경보 경고 이슈 문제 장애 오류 "
    "보여줘 보여 있어 있나 있는지 정리 정리해줘 정리해봐 요약 요약해줘 현황 목록 알려줘 확인 확인해줘 뭐야 줘 좀 관련 "
    "발생 발생한 생긴 뜬 난 진행 중 중인 해소 해소된 열린 심각 심각한 심각도 높은 "
    "지난 최근 오늘 어제 이번 주 일 시간 개월 달 분 부터 까지 동안 지금 현재 클러스터".split())
_ALERT_PARTICLE = _KO_PARTICLE + ("들",)


def fits_question(sentence: str) -> bool:
    """sentence: 대상 이름을 지운 문장. / sentence: the question without the target's names."""
    for tok in _TOKEN.findall(sentence or ""):
        tok = tok.rstrip(".").lower()
        if tok.isdigit() or tok in _ALERT_LATIN or _NETWORK_WORD.fullmatch(tok):
            continue
        if tok in _ALERT_KO or tok in _ALERT_PARTICLE or any(
                tok.endswith(p) and tok[:-len(p)] in _ALERT_KO for p in _ALERT_PARTICLE):
            continue
        return False
    return True
