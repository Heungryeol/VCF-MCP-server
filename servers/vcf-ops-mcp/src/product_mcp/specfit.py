"""사양을 말한 "VM 몇 대 만들 수 있어" -- 남은 용량 ÷ 말한 사양 (#971, 관리자 결정 2026-12-08).
A VM count for a stated size: what is left of each resource divided by the size asked (#971).

"esx08 호스트에 4cpu, 8memory, 100gb storage 기준으로 vm 몇 개 생성 가능해?" 는 받는 경로가 없어 카탈로그로 갔고,
cpu·memory·storage 낱말마다 아무 속성이나 골라 "CPU (MHz), Memory Consumed (KB), Storage Path Name" 표가 나갔다
(159 12-08, B). 모델은 그 표로 답을 만들지 못해 "확인해 드릴까요?" 를 세 번 지어냈다.
The sentence had no route, so the catalogue matched each of cpu/memory/storage to some attribute and answered a
table that says nothing of the question; the model then offered to look three times and never did.

관리자가 정한 계산(12-08):
- 자원 셋(CPU·메모리·스토리지)을 따로 계산하고 100% 기준과 80% 기준의 대수를 각각 낸다.
  남은 양 = 총용량 × 기준 − 이미 쓴 양, 대수 = 남은 양 ÷ VM 1대(내림, 음수면 0).
- CPU 는 MHz 실사용 기준: 지금 사용 MHz 를 빼고, VM 1대 = vCPU 수 × 코어당 MHz(사양을 다 쓴다고 가정).
- 메모리·스토리지는 두 기준을 모두: 실사용(지금 쓰는 양)과 할당(켜진 VM 에 구성된 메모리 합, 씬 디스크 최대 크기 합).
- 스토리지는 붙은 데이터스토어의 합으로 답하고 데이터스토어마다 몇 대인지도 적는다.
- 맺음: "가장 적은 값인 [CPU·메모리·스토리지] 용량의 한계로 N대입니다."
The admin's rules: three resources apart, at 100 % and at 80 %; CPU by MHz in use with a VM taken to use all of its
vCPUs; memory and storage by both what is used and what is allocated; storage as the sum of the datastores and
per datastore; the answer ends on the smallest count and which resource sets it.

키는 158 에서 본 것만 쓴다(B, 12-08 `probe_971.out`). 주의 둘: `cpu|speed` 는 코어당이 아니라 호스트 총 MHz 이고 VM
에서는 단위가 Hz 다 -- 쓰지 않는다. 데이터스토어의 `capacity|provisioned` 는 이름과 달리 총용량과 같은 값이라
할당량은 `capacity|consumer_provisioned`(씬 최대 크기 합)다.
Keys are those seen on 158 only. `cpu|speed` is the host's whole MHz (Hz on a VM), not per core, and is not used;
a datastore's `capacity|provisioned` equals its total, so the allocated space is `capacity|consumer_provisioned`.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from .objname import first_label

# 158 에서 값이 있는 것을 본 키들(B 12-08) -- 단위는 줄 끝에.
# The keys seen with values on 158; units at the end of each line.
CPU_TOTAL = "cpu|capacity_provisioned"                 # MHz, host and cluster
CPU_USED = "cpu|usagemhz_average"                      # MHz
PER_CORE = {"HostSystem": "cpu|mhz_per_core", "ClusterComputeResource": "cpu|max_mhz_per_core"}     # MHz
MEM_TOTAL = "mem|host_provisioned"                     # KB
MEM_USED = "mem|consumed_average"                      # KB
VM_MEM = "mem|guest_provisioned"                       # KB, the VM's configured memory
DS_TOTAL = "diskspace|capacity"                        # GB
DS_USED = "capacity|used_space"                        # GB
DS_ALLOC = "capacity|consumer_provisioned"             # GB, thin disks at their full size
POWER = "summary|runtime|powerState"
LEVELS = (100, 80)
# VM 한 대가 대상 총용량의 이만큼 이상이면 대상의 크기를 말한 것으로 보고 되묻는다. 사람은 내림·십진으로 말해서("1000gb",
# "100tb") "총용량 이상" 만 보면 빠져나갔다: "esx08 메모리 1000gb 기준으로 VM 몇 대" 가 "VM(메모리 1,000 GB) … 0대"(#973 r3 P1).
# 0.5 로 내리지 않는다 -- 8코어 호스트의 4cpu VM 이 막힌다.
# One VM at this share of the target's total or more is taken as the target's own size and asked back. People round
# down and speak decimal, so "at least the total" let "1000gb" on a 1,023.8 GB host through as "0 VMs". Not 0.5:
# a 4-vCPU VM on an 8-core host would be blocked.
NEAR_WHOLE = 0.8
KIND_KO = {"HostSystem": "호스트", "ClusterComputeResource": "클러스터"}

# 사양은 수 + 자원 낱말이 붙어 있을 때만 읽는다(어느 쪽이 앞이든). 메모리·스토리지의 단위가 없으면 GB.
# A size is a number beside its resource word, either way round; memory and storage with no unit are GB.
_NUM = r"(\d+(?:\.\d+)?)"
_UNIT = r"(tb|테라|gb|기가|g|mb|메가)?"
# "v cpu"·"가상 cpu"·"가상 코어" 도 CPU 낱말이다 -- 읽지 않았더니 "v"·"가상" 이 남아 main 의 카탈로그 표로 갔다(#1120 QA F3-3).
# "v cpu", "가상 cpu" and "가상 코어" are CPU words too; unread, the "v" or "가상" was left over and main's catalogue answered.
_CPU_W = r"(?:(?:v ?)?cpus?|v?cores?|가상 ?(?:cpus?|코어)|코어|씨피유)"
_MEM_W = r"(?:memory|mem|메모리|ram|램)"
_DISK_W = r"(?:storage|스토리지|disk|디스크|저장 ?공간|hdd|ssd)"
# 수가 앞인 꼴("4cpu, 8gb 메모리")과 낱말이 앞인 꼴("cpu 4개 메모리 8기가") -- 한 문장은 먼저 시작하는 꼴로 읽고, 그 꼴이
# 쓰지 않은 대목만 다른 꼴로 읽는다("8코어 ram 32g"). 낱말이 앞인 꼴은 낱말과 수 사이를 띄어야 한다: 붙여 쓴 "core01"·
# "ram64-esx01"·"cpu4-esx08" 은 객체 이름이고, 사양으로 읽었더니 호스트 core01 이 "1 vCPU" 가 됐다(#973 r1 P1-2).
# 이름 글자(영문·숫자·._-)에 붙은 대목은 어느 꼴로도 읽지 않는다.
# Number first or word first: the sentence is read the way that starts first, and the other way reads only what that
# left untouched. Word first needs a blank before the number -- "core01", "ram64-esx01", "cpu4-esx08" are object
# names, and reading them as sizes made host core01 "1 vCPU". Nothing glued to name characters is read either way.
_B, _E = r"(?<![a-z0-9._%:-])(?<!\d,)", r"(?![a-z0-9_%:-])(?![.,]\d)"
# "8 gb of memory" 의 of 는 한국어 "8gb 의 메모리" 의 의와 같다 -- 읽지 않았더니 영어 with 절의 "8 gb" 가 남아 되물었다(#956 O-60 ④).
# The "of" in "8 gb of memory" is the Korean "의"; unread, the "8 gb" of an English with-clause was left over and asked back.
_NUM_FIRST = {"cpu": re.compile(rf"{_B}{_NUM} ?(?:개 ?(?:의 ?)?)?{_CPU_W}{_E}"),
              "mem": re.compile(rf"{_B}{_NUM} ?{_UNIT} ?(?:(?:의|of) ?)?{_MEM_W}{_E}"),
              "disk": re.compile(rf"{_B}{_NUM} ?{_UNIT} ?(?:(?:의|of) ?)?{_DISK_W}{_E}")}
_WORD_FIRST = {"cpu": re.compile(rf"{_B}{_CPU_W} {_NUM} ?(?:개|코어|cores?)?{_E}"),
               "mem": re.compile(rf"{_B}{_MEM_W} {_NUM} ?{_UNIT}{_E}"),
               "disk": re.compile(rf"{_B}{_DISK_W} {_NUM} ?{_UNIT}{_E}")}
_VM = re.compile(r"(?<![a-z0-9._-])vms?(?![a-z0-9._-])|가상 ?머신|워크로드|(?<![a-z])workloads?(?![a-z])")
_HOW_MANY = re.compile(r"몇 ?(?:대|개)(?: ?(?:까지|나|정도|쯤))?|(?<![a-z])how many(?![a-z])")
# 만들 수 있는 수를 묻는 맺음이어야 한다(가능형). 만드는 낱말만 보았더니 "지난주에 4cpu VM 몇 대 생성됐어?",
# "8gb 메모리 VM 몇 대 더 있어?", "… have an IP address"(add), "… benefit from"(fit) 가 계산 답이었다(r1 P1-3).
# The sentence must end on whether VMs CAN be made. A make-word alone took "… 몇 대 생성됐어?", "… 몇 대 더 있어?",
# "… have an IP address" (add) and "… benefit from" (fit).
_ABLE = re.compile(
    r"(?:(?:더|추가로) ?)?(?:생성|배치|수용|프로비저닝|추가|배포) ?(?:이 ?|을 ?|를 ?)?(?:가능|할 수 ?있)"
    r"|(?:(?:더|추가로) ?)?(?:만들|올릴|넣을|띄울|들어갈|돌릴) 수 ?있"
    # could·spin up·"fit on" 도 영어의 가능형이다 -- 없어서 "how many vms could you place on esx08 with …" 가 main 의 카탈로그 표였다(#1120 QA F-5).
    # "could", "spin up" and "fit on" ask the same; without them such English sentences fell to main's catalogue table.
    r"|(?<![a-z])(?:can|could) (?:we |i |you |it |be )?(?:create|deploy|fit|place|add|provision|run|host|spin up|created|deployed|placed|provisioned)(?![a-z])"
    r"|(?<![a-z])fit (?:on|in|into)(?![a-z])")
_GB = {"tb": 1024.0, "테라": 1024.0, "gb": 1.0, "기가": 1.0, "g": 1.0, "mb": 1 / 1024.0, "메가": 1 / 1024.0, None: 1.0, "": 1.0}
# 위 대목들을 뗀 뒤 남아도 되는 말: 사양을 잇는 말, 조사, 묻는 맺음, 제품 이름. 그 밖의 낱말이나 수가 하나라도 남으면 받지 않는다 --
# 과거("생성됐어")·조건("넣으면", "빼고", "HA 고려하면")·다른 수("2022", "90%", "22.04")·기간이 모두 그렇게 걸러진다.
# 낱말 하나는 잇는 말 하나에 조사 하나까지다: 음절을 자유로 이어 붙이게 두었더니 "수요 기준으로"(수+요 -- Operations 의 다른
# 용량 모델)·"VM 인가"·"가능해도"·"의도" 가 통과했다(#973 r2 P2-4).
# What may be left once those stretches are out: joiners, particles, the asking tail, the product's name. Any other
# word or number and the sentence is not taken. One token is one joiner with at most one particle: strung freely,
# the syllables let "수요 기준으로" (demand-based, another capacity model), "VM 인가", "가능해도" through.
_WORD = r"(?:기준|사양|스펙|짜리|정도|규모|급|크기|최대|현재|지금|대략|총|약|vcf|operations|ops|aria|esxi|esx|vsphere|vcenter|오퍼레이션즈?)"
_PART = r"(?:으로|로|에서는|에서|에는|에|의|을|를|이|가|은|는|과|와|이랑|랑|도|인)"
_TAIL = (r"(?:해|해요|한가요|합니까|할까|할까요|한지|한지요|인가요|일까|일까요|나요|나|니|죠|는지|는지요|을까|을까요|을지|어|어요|"
         r"습니까|요)")
_ASK = r"(?:(?:알려|확인해|계산해)(?:줘|줘요|주세요)?|줘|줘요|주세요|네|응)"
_ENG = r"(?:with|and|of|on|in|to|the|a|an|more|for|at|most|max|maximum)"
_LEFT = re.compile(rf"{_WORD}{_PART}?|{_PART}|{_TAIL}|{_ASK}|{_ENG}")
_KIND_W = r"(?:호스트|클러스터|hosts?|clusters?)"
_HOST_W = re.compile(r"호스트|hosts?")
# 이름 자리에 와도 객체 이름이 아닌 말: "HA 클러스터에 …" 는 main 의 HA 요약이 답이었다(r2 P2-1).
# Words that stand where a name would and are no object's name; "HA 클러스터에 …" keeps main's HA answer.
_NOT_NAMES = {"ha", "vsan", "gpu", "drs", "vks", "nsx"}
_PRODUCT = {"vcf", "operations", "ops", "aria", "esxi", "esx", "vsphere", "vcenter"}
_SPECISH = re.compile(rf"\d+(?:\.\d+)?(?:tb|테라|gb|기가|g|mb|메가)?(?:{_CPU_W}|{_MEM_W}|{_DISK_W})?")


def _fold(request: str) -> str:
    # 낱말 뒤에 붙여 쓴 쉼표("4cpu,8memory")는 가르는 쉼표다 -- 천 단위 쉼표("1,500")는 수 뒤라 그대로 둔다.
    # A comma glued after a word separates; a thousands comma follows a digit and stays.
    return re.sub(r"\s+", " ", re.sub(r"(?<![\d\s]),(?=\S)", ", ", request.lower())).strip()


def names_in(request: str) -> List[str]:
    """문장에서 대상 이름으로 읽을 낱말: 이름처럼 생긴 것 가운데 사양 조각("4cpu"·"100gb")이 아닌 것과, 종류 낱말 바로 앞의 낱말.
    The words read as the target's name: name-like ones that are not a size piece, and the word right before a kind word."""
    from . import scope
    out: List[str] = []
    for tok in sum(scope.candidates(request), []):
        if not _SPECISH.fullmatch(tok.lower()) and tok.lower() not in _PRODUCT and tok not in out:
            out.append(tok)
    for m in re.finditer(r"(?<![A-Za-z0-9_.\-])([A-Za-z0-9][A-Za-z0-9_.\-]*) ?(?:클러스터|호스트)", request):
        tok = m.group(1)
        if (not _SPECISH.fullmatch(tok.lower()) and not _VM.fullmatch(tok.lower()) and tok.lower() not in _PRODUCT
                and tok not in out):
            out.append(tok)
    return out


def _without(text: str, tokens) -> str:
    for tok in sorted(tokens, key=len, reverse=True):
        text = re.sub(rf"(?<![a-z0-9_.\-]){re.escape(tok.lower())}(?![a-z0-9_\-])", " ", text)
    return text


def _read(low: str) -> Tuple[Optional[Dict[str, float]], List[Tuple[int, int]]]:
    """(사양, 사양으로 읽은 대목들의 자리). 한 자원을 두 번 말했으면 고르지 않고 읽지 않는다.
    (the size, the spans read as sizes). A resource said twice is not picked from: nothing is read."""
    first = {}
    for label, way in (("num", _NUM_FIRST), ("word", _WORD_FIRST)):
        starts = [m.start() for rx in way.values() for m in [rx.search(low)] if m]
        if starts:
            first[label] = min(starts)
    if not first:
        return None, []
    way = _NUM_FIRST if min(first, key=first.get) == "num" else _WORD_FIRST
    other = _WORD_FIRST if way is _NUM_FIRST else _NUM_FIRST
    found = {key: list(way[key].finditer(low)) for key in ("cpu", "mem", "disk")}
    taken = [m.span() for hits in found.values() for m in hits]
    spec: Dict[str, float] = {}
    spans: List[Tuple[int, int]] = []
    for key in ("cpu", "mem", "disk"):
        hits = found[key] or [m for m in other[key].finditer(low)
                              if all(m.end() <= a or m.start() >= b for a, b in taken)]
        if len(hits) > 1:
            return None, []
        if not hits:
            continue
        g = hits[0].groups()
        size = float(g[0]) * (_GB[g[1]] if key != "cpu" else 1.0)
        if size <= 0 or (key == "cpu" and size != int(size)):
            return None, []
        # 단위 없는 1024 이상("메모리 8192")은 MB 로 쓴 것일 수 있다 -- GB 로 읽었더니 "메모리 8,192 GB … 0대" 였다(r2 P2-3).
        # A bare 1024 or more ("메모리 8192") may be MB; read as GB it answered "8,192 GB ... 0".
        if key != "cpu" and not g[1] and size >= 1024:
            return None, []
        spec[key] = size
        spans.append(hits[0].span())
    return (spec or None), spans


def spec_of(request: str) -> Optional[Dict[str, float]]:
    """문장이 말한 사양 {"cpu": vCPU 수, "mem": GB, "disk": GB} -- 말한 것만. 대상 이름을 먼저 떼고 읽는다.
    The size the sentence states, only what it states; the target's name is taken out first."""
    return _read(_without(_fold(request), names_in(request)))[0]


def kinds_said(request: str) -> Dict[str, str]:
    """이름 바로 옆에 말한 종류: {이름(소문자): "HostSystem"|"ClusterComputeResource"}.
    The kind said right beside a name."""
    low, out = _fold(request), {}
    for tok in names_in(request):
        t = re.escape(tok.lower())
        m = (re.search(rf"(?<![a-z0-9_.\-]){t} ?({_KIND_W})", low) or re.search(rf"(?<![a-z])(hosts?|clusters?) {t}(?![a-z0-9_\-])", low))
        if m:
            out[tok.lower()] = "HostSystem" if _HOST_W.fullmatch(m.group(1)) else "ClusterComputeResource"
    return out


# 이름 없는 "ESXi 에"·"on an esxi" 는 호스트 한 대다 -- 클러스터 합으로 답하면 4배가 나간다(r4 P1-B). "ESXi 클러스터" 는 빼고.
# A bare "ESXi 에" / "on an esxi" is one host: answered as the cluster's sum it was four times too many.
_BARE_ESXI = re.compile(r"(?<![a-z])esxi?(?! ?(?:클러스터|clusters?))(?![a-z0-9])")
_RES_W = rf"(?:{_CPU_W}|{_MEM_W}|{_DISK_W})"
_SIZE_NUM = r"\d+(?:\.\d+)?(?![\d.,]*[%:])"


def _target_sized(low: str, names) -> bool:
    """대상의 크기를 말한 꼴: "메모리 2tb (짜리|인|의)? 클러스터", "클러스터(의) 메모리 2tb". 종류 낱말을 떼기 전에 본다.
    A size said of the target ("메모리 2tb 클러스터", "클러스터(의) 메모리 2tb"); read before kind words are taken out."""
    bare = _without(low, names)
    _spec, said = _read(bare)
    # 종류 낱말 뒤의 사양은 둘 중 하나일 때만 대상의 크기다: ① 사이에 "의·총·현재·최대·전체"("클러스터 총 메모리 512gb" —
    # 이 말이 없던 5회차 정규식을 빠져나가 VM(메모리 512 GB) 로 계산했다, r5 P1-2), ② 사양 뒤가 바로 조사("클러스터 메모리 2tb 에
    # 4cpu VM"). 사양이 이어지거나 VM 낱말이 오면("esx08 호스트 cpu 4개 메모리 8gb VM") VM 의 사양이다(r5 P2-1). 자원 낱말 뒤에 수가
    # 있어야 한다 -- "클러스터 메모리 기준으로 VM 몇 대 더" 는 사양이 없는 평균 VM 추정이다(r5 P1-1: 이것을 가렸다).
    # A size after a kind word is the target's only with "의/총/현재/최대/전체" between, or with a particle right after
    # it; more sizes or the VM word after it make it the VM's. A number must follow the resource word: "클러스터 메모리
    # 기준으로 VM 몇 대 더" has no size and is the average-VM estimate.
    unit = r"(?: ?(?:개|코어|cores?|tb|테라|gb|기가|g|mb|메가))?"
    return any(re.match(rf" ?(?:(?:짜리|인|의) ?)?{_KIND_W}", bare[b:]) for _a, b in said) or bool(re.search(
        rf"{_KIND_W} ?[(,:]? ?(?:의|총|현재|최대|전체) ?{_RES_W} ?{_SIZE_NUM}", bare)) or bool(re.search(
        rf"{_KIND_W} ?[(,:]? ?{_RES_W} ?(?:가|이|은|는)? ?{_SIZE_NUM}{unit} ?\)? ?(?:에서|에|으로|로|이면|면|인데|일 ?때)(?![가-힣])", bare))


def _stripped(low: str, names, name: str) -> str:
    """이름과 그 옆의 종류 낱말을 뗀 문장(asks·refusal 이 같은 자리로 본다).
    The sentence with the names and the kind words beside them taken out (asks and refusal read the same text)."""
    # 종류 낱말은 이름 옆에서만 뗀다. 이름 없이 남은 "호스트에" 는 받지 않는다 -- name 인자가 대상을 준 때만 한 번.
    # A kind word is taken out only beside a name; a bare one is not taken, but once when the name argument names the target.
    for tok in sorted(names, key=len, reverse=True):
        t = re.escape(tok.lower())
        low = re.sub(rf"(?<![a-z0-9_.\-]){t} ?{_KIND_W}", f" {tok.lower()} ", low)
        low = re.sub(rf"(?<![a-z])(?:hosts?|clusters?) {t}(?![a-z0-9_\-])", f" {tok.lower()} ", low)
    if name and not names:
        low = re.sub(rf"(?<![a-z가-힣]){_KIND_W}", " ", low, count=1)
    elif not names:
        # 이름 없는 "클러스터에" 는 받는다(하나면 계산, 여럿이면 어느 클러스터인지 되묻기) -- 받지 않았더니 이슈의 문장에서
        # 이름만 뺀 꼴이 이슈의 표로 돌아갔다(r3 P2-1). 이름 없는 "호스트에" 는 어느 호스트인지 알 수 없어 받지 않는다.
        # A bare "클러스터에" is taken (computed when there is one cluster, asked back when several); a bare "호스트에" is not.
        low = re.sub(r"(?<![a-z가-힣])(?:클러스터|clusters?)", " ", low, count=1)
    return re.sub(r" +", " ", _without(low, names))


# 사양 대목 사이·VM 낱말과의 사이에 올 수 있는 것. 낱말 목록으로 "대상의 크기" 꼴을 막던 다섯 회차가 매번 새었다("총", "기준으로",
# "인 esx08", "라면" …, r2~r6) -- 그래서 거꾸로, VM 한 대의 사양은 VM 낱말에 한 덩어리로 붙어 있어야 한다고 본다(r6 후속 1순위).
# What may stand between size pieces and between them and the VM word. Five rounds of word lists for "the target's
# size" leaked each time, so the other way round: the VM's size has to be one block attached to the VM word.
_BETWEEN = re.compile(r"[\s,·/+()]*(?:(?:and|그리고)[\s,]*)?")
# "정도의·급·규모의" 도 VM 한 대의 크기를 잇는 말이다 -- "4cpu 8gb 메모리 정도의 VM" 이 되묻기였다(#956 O-60 ④).
# "정도의·급·규모의" join the VM's own size too: "4cpu 8gb 메모리 정도의 VM" was asked back (#956 O-60 ④).
_BEFORE_VM = re.compile(r"[\s)]*(?:(?:기준|사양|스펙)(?: ?(?:으로|의|인))?|짜리(?: ?의)?|(?:정도|규모)(?: ?의)?|급(?: ?의)?|으로|로|의|인|of|,? ?how many(?: more)?)?[\s]*")
_AFTER_VM = re.compile(r"\s*(?:을|를|은|는|(?:(?:on|in|to) )?(?:with|of))?\s*\(?\s*")


# 영어 with 절이 대상 이름 뒤에 올 때("how many VMs can we create on esx08 with 4 vcpu and 8 gb of memory"): 이름은 떼어졌으므로
# "create on with" 꼴만 남는다. 이 꼴은 VM 의 사양으로도 대상의 크기로도 읽힌다(R998 P1: "on the cluster with 2 tb of memory" 가
# VM(메모리 2,048 GB) 0대) -- 그래서 "maybe" 로 두고 answer() 가 값으로 가른다(`AMBIGUOUS_SHARE`).
# An English with-clause after the target: with the name out, "create on with" is left. It reads as the VM's size or as
# the target's (R998 P1), so it is "maybe" and answer() decides by the value.
_AFTER_TARGET_EN = re.compile(r"\s*(?:(?:can|could) (?:we|i|you) )?(?:create|deploy|place|add|provision|run|fit|host|spin up) "
                              r"(?:on|in|to) with\s*")
# 문장 꼴로는 VM 의 사양인지 대상의 크기인지 가를 수 없는 대목("maybe")은 값으로 가른다: 대상(호스트 총용량, 클러스터는 가장 큰
# 호스트, 스토리지는 가장 큰 데이터스토어)의 이 몫 이상이면 대상의 크기로도 읽혀 되묻고, 그보다 작으면 VM 의 사양으로 계산한다.
# 꼴로만 되묻던 1회차(#1120 QA F-1)는 "esx08 은 메모리 16gb, 4cpu VM"(호스트의 1.6%) 같은 흔한 문장까지 막았다.
# 1/4 인 까닭: 이슈의 문장은 호스트의 50%(512 GB / 1,024 GB)를 말했고, 사람이 대상의 크기를 말할 때는 실제 크기를 내림·십진으로
# 말하거나 절반(소켓 하나·usable) 정도로 말한다. 158 의 VM 은 평균 20 GB(호스트의 2%), 4 vCPU 는 호스트 CPU 의 8% 다 -- 한 대가
# 호스트의 1/4 을 넘는 VM 은 호스트에 넷도 못 들어가는 크기라, 꼴이 애매한 자리에서는 묻는 값이 싸다.
# A piece whose form cannot tell the VM's size from the target's ("maybe") is told by its value: at this share of the
# target (a host's total; for a cluster its largest host; for storage the largest datastore) or more it may be the
# target's size and is asked back; below it is computed as the VM's. The form-only first round (#1120 QA F-1) also
# stopped plain "esx08 은 메모리 16gb, 4cpu VM" (1.6 % of the host). Why a quarter: the issue's sentence said 50 % of the
# host, and people say a target's size rounded down or about half (one socket, usable); 158's VMs average 20 GB (2 %)
# and 4 vCPU is 8 % of a host -- a VM over a quarter of a host fits fewer than four, so asking costs little there.
AMBIGUOUS_SHARE = 0.25


def _blocks(low: str, spans) -> List[List[Tuple[int, int]]]:
    """사양 대목을 덩어리로 묶는다 -- 사이에 잇는 것(`_BETWEEN`)만 있으면 한 덩어리.
    The size pieces grouped into blocks: only `_BETWEEN` between two pieces keeps them in one."""
    sp = sorted(spans)
    out = [[sp[0]]]
    for prev, cur in zip(sp, sp[1:]):
        if _BETWEEN.fullmatch(low[prev[1]:cur[0]]):
            out[-1].append(cur)
        else:
            out.append([cur])
    return out


def _sort_out(low: str, spans, vm, with_after_target: bool = False) -> List[Tuple[Tuple[int, int], str]]:
    """사양 대목을 문장 꼴로 가른다 -- VM 한 대의 것이 아닐 수 있는 대목을 (자리, 까닭)으로 돌려준다:
    "apart" -- VM 낱말에 붙은 덩어리 밖(꼴로 이미 VM 의 것이 아니다), "maybe" -- 꼴로는 가를 수 없어 answer() 가 값으로 가른다.
    빈 목록이면 모든 사양이 VM 한 대의 것이다. 문장(여기)과 값(answer)의 두 단계로 나눈다.
    Sorts the size pieces by the sentence's form and returns those that may not be the VM's as (span, why): "apart" --
    outside the block attached to the VM word (by form not the VM's), "maybe" -- the form cannot tell, answer() decides by
    the value. Empty: every piece is the VM's. Two steps: the sentence here, the values in answer().

    낱말 목록을 꼴마다 덧대는 대신(#973 r2~r6, #1029 의 ① 시도) 덩어리 → VM 낱말에 붙은 덩어리 → 그 안의 애매한 대목 순으로
    한 자리에서 나눈다. asks·refusal·doubts 가 같은 나눔을 본다.
    Instead of patching word lists form by form the pieces are split in one place; asks, refusal and doubts read it."""
    blocks = _blocks(low, spans)
    v0, v1 = vm.span()
    via_en = False

    def joined(b) -> bool:
        nonlocal via_en
        if b[-1][1] <= v0:
            return bool(_BEFORE_VM.fullmatch(low[b[-1][1]:v0]))
        if b[0][0] >= v1:
            if _AFTER_VM.fullmatch(low[v1:b[0][0]]):
                return True
            via_en = with_after_target and bool(_AFTER_TARGET_EN.fullmatch(low[v1:b[0][0]]))
            return via_en
        return False
    own = next((b for b in blocks if joined(b)), [])
    rest = [(s, "apart") for b in blocks if b is not own for s in b]
    if via_en:
        rest += [(s, "maybe") for s in own]
    elif own and own[-1][1] <= v0:
        # VM 낱말 앞 덩어리의 낱말이 앞인 대목("메모리 512gb" -- 서술: 그 대상의 메모리는 512gb)은 대상의 크기일 수 있다: "esx08 은
        # 메모리 512gb, 4cpu VM" 이 VM(메모리 512 GB) 0대였다(#956 O-60 ①). 가르는 것은 값이라(answer) 꼴은 넓게 본다 -- 수가 앞인
        # 대목과 꼴이 바뀔 때만 보았더니 "메모리 512gb, cpu 4개 VM" 이 VM 의 목록으로 0대였다(#1120 QA F2-4). 주제 표지·쉼표도 보지
        # 않는다(F-2 "이 클러스터", F-3 조사·쉼표 없음). vcpu·vcore 는 VM 에만 쓰는 낱말이라 대상의 크기가 아니다(F2-5).
        # A word-first piece of the block before the VM word ("메모리 512gb": its memory is 512 GB) may be the target's size.
        # The value decides (answer), so the form is read wide: only a switch from word-first to number-first left
        # "메모리 512gb, cpu 4개 VM" a 512 GB VM. vcpu and vcore are said of VMs only and are never the target's.
        # 대목 하나만 있으면 그것을 대상의 크기로 빼고 남는 VM 사양이 없다 -- VM 의 사양으로 읽는 길밖에 없다("esx08 에 메모리 512gb
        # VM", "cpu 12개 VM" 이 되묻기였다, #1120 QA F3-1). 가상 CPU("vcpu"·"v cpu"·"가상 cpu"·"vcore")는 VM 에만 쓰는 말이다(F3-3).
        # With one piece only, taking it as the target's size leaves no VM size, so it can only be the VM's ("메모리 512gb VM"
        # and "cpu 12개 VM" were asked back). A virtual CPU ("vcpu", "v cpu", "가상 cpu", "vcore") is said of VMs only.
        if len(own) > 1:
            rest += [(s, "maybe") for s in own
                     if not low[s[0]].isdigit() and not _virtual_cpu(low, s)]
    return rest


def _virtual_cpu(low: str, span) -> bool:
    """가상 CPU 를 말하는 같은 뜻의 꼴 묶음("vcpu"·"v cpu"·"가상 cpu"·"가상 코어"·"vcore") -- VM 에만 쓰는 말이다.
    The forms of one meaning, a virtual CPU; said of VMs only."""
    return bool(re.match(r"v ?cpus?|vcores?|가상", low[span[0]:span[1]]))


def _parse(request: str, name: str = ""):
    """asks·doubts 가 함께 쓰는 읽기: (이름·종류 낱말을 뗀 문장, 사양, 대목 자리, 자원 열쇠, VM 낱말들).
    The reading asks and doubts share: (text without names and kind words, size, spans, their resource keys, VM words)."""
    names = names_in(request)
    low = _stripped(_fold(request), names, name)
    spec, spans = _read(low)
    keys = [k for k in ("cpu", "mem", "disk") if spec and k in spec]      # _read appends spans in this order
    return low, spec, spans, keys, list(_VM.finditer(low))


def doubts(request: str, name: str = "") -> List[Tuple[str, str]]:
    """꼴로는 VM 의 것인지 대상의 크기인지 가를 수 없는 대목들: [(자원 열쇠, 문장 속 대목)]. answer() 가 값으로 가른다.
    The pieces the form cannot tell: [(resource key, the piece as said)]; answer() tells them by value."""
    low, spec, spans, keys, vm = _parse(request, name)
    if spec is None or len(vm) != 1:
        return []
    key_of = dict(zip(spans, keys))
    return [(key_of[s], low[s[0]:s[1]].strip()) for s, why in _sort_out(low, spans, vm[0], with_after_target=True)
            if why == "maybe"]


def refusal(request: str, name: str = "") -> Optional[str]:
    """VM 몇 대를 묻는 문장인데 받지 않는 두 꼴의 되묻기 문구. 받지 않고 main 으로 보냈더니 카탈로그의 "호스트 3개의 Memory
    Consumed (KB)" 표가 나갔다 -- 이슈 #971 의 조용히 틀린 표다(r5). 그 밖의 문장은 None(main 그대로).
    The ask-back for the two forms not computed although the sentence asks how many VMs; sent to main they got the
    catalogue's table, the silently wrong table of #971. Any other sentence: None, main's route."""
    low = _fold(request)
    # 사양을 말하지 않았으면 되묻지 않는다("말한 사양" 이 없다 — r5 P1-1). HA·vSAN·GPU 클러스터는 main 그대로.
    # No size said, no ask-back; HA/vSAN/GPU stays on main's route.
    if not (_VM.search(low) and _HOW_MANY.search(low) and _ABLE.search(low)) or _read(low)[0] is None:
        return None
    names = names_in(request)
    if any(n.lower() in _NOT_NAMES for n in names):
        return None
    if _target_sized(low, names):
        return ("말한 사양은 대상(클러스터·호스트)의 크기로 읽힙니다 -- 그 크기로는 계산하지 않습니다. 만들 VM 한 대의 사양과 "
                "클러스터나 호스트 이름으로 다시 물어봐 주세요(예: esx08 에 4cpu 8gb 메모리 100gb 디스크 VM 몇 대 생성 가능?).")
    if not names and not name and _BARE_ESXI.search(low) and _read(low)[0] is not None:
        return "어느 ESXi 호스트에 만들지 호스트 이름을 알려 주세요(예: esx08 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?)."
    # VM 낱말에 붙지 않은 사양이 있으면 VM 한 대의 사양인지 대상의 크기인지 가르지 않고 묻는다(r7).
    # A size not attached to the VM word: whether it is the VM's or the target's is asked, not guessed.
    # HA·vSAN·GPU 낱말이 있으면 main 의 HA·GPU 답이 맞는 답이다 -- 이름 검사(`_NOT_NAMES`)는 그 낱말을 이름으로 잡았을 때만
    # 걸려서 "esx08 에 4cpu 16gb 메모리 vGPU VM 몇 대" 의 GPU 표를 이 되묻기가 가렸다(r7 P1-1).
    # With an HA/vSAN/GPU word main's HA or GPU answer is the right one; the name check only caught it when read as a name.
    if re.search(r"(?<![a-z])(?:ha|vsan|v?gpus?|vram|a100|h100)(?![a-z0-9])", low):
        return None
    text = _stripped(low, names, name)
    spec, spans = _read(text)
    vm = list(_VM.finditer(text))
    # 사양으로 읽지 못한 크기("메모리가 512gb 라면" — 조사가 끼어 사양 꼴이 아니다)가 남아도 같다.
    # A size left unread as a size piece ("메모리가 512gb 라면") counts the same.
    rest = text
    for a, b in sorted(spans, reverse=True):
        rest = rest[:a] + " " + rest[b:]
    loose = re.search(r"(?<![a-z0-9_.\-])\d+(?:\.\d+)? ?(?:tb|테라|gb|기가|g|mb|메가|코어|cores?|v?cpus?)(?![a-z0-9])", rest)
    # 자원 낱말 없는 용량("4cpu 8gb VM")은 붙지 않은 사양이 아니라 어느 자원인지 모르는 크기다 -- 이유를 그대로 말한다(#956 O-60 ②).
    # A capacity with no resource word ("4cpu 8gb VM") is not a detached size but one whose resource is unknown; say so.
    bare_cap = None
    if spec is not None and len(vm) == 1:
        # VM 덩어리 안(사양 대목 사이와 VM 낱말 사이)만 본다 -- 덩어리 밖의 크기("esx08 512gb 에 …")는 VM 사양인지 대상의 크기인지가
        # 물을 것이라 옛 문구로 묻는다(#1029 QA P2-2).
        # Only inside the VM's block (between size pieces and the VM word): a size outside it is asked the old way.
        sp = sorted(spans)
        # 사양이 VM 낱말 앞에 올 때만 -- 뒤에 오는 꼴("VM 4cpu 8gb")은 옛 문구로 묻는다(#1029 QA P3-5: 그 갈래는 하는 일이 없었다).
        # Only with the sizes before the VM word; after it ("VM 4cpu 8gb") the old wording asks.
        lo, hi = (sp[0][0], vm[0].start()) if sp[-1][1] <= vm[0].start() else (0, 0)
        gap = "".join(" " if any(x <= i < y for x, y in sp) else ch for i, ch in enumerate(text) if lo <= i < hi)
        bare_cap = next((m for m in re.finditer(r"(?<![a-z0-9_.\-])(\d+(?:\.\d+)? ?(?:tb|테라|gb|기가|g|mb|메가))(?![a-z0-9가-힣])", gap)
                         if not re.search(rf"{_RES_W} ?(?:가|이|은|는|도)? ?$", gap[:m.start()])
                         and not re.match(rf" ?{_RES_W}", gap[m.end():])), None)
    if spec is not None and len(vm) == 1 and bare_cap:
        return (f"'{bare_cap.group(1)}' 이(가) 메모리인지 디스크인지 알 수 없습니다 -- 자원 낱말을 붙여 다시 물어봐 주세요"
                f"(예: {bare_cap.group(1)} 메모리 또는 {bare_cap.group(1)} 디스크).")
    # 영어 with 절은 asks 가 받을 때만 VM 의 것이다 -- 여기 왔다면 다른 말("each", "in the next week")이 남은 문장이라 전처럼
    # 붙지 않은 사양으로 되묻는다(받는 것으로 나누면 main 의 카탈로그 표로 갔다).
    # The English with-clause is the VM's only when asks takes the sentence; here something else is left ("each", "in the
    # next week"), so it is asked back as before -- sorted as the VM's it fell through to main's catalogue table.
    sorted_out = _sort_out(text, spans, vm[0]) if spec is not None and len(vm) == 1 else []
    apart = [s for s, why in sorted_out if why == "apart"]
    maybe = [s for s, why in sorted_out if why == "maybe"]
    # "esx08 의 cpu 48개로 VM" 처럼 "의" 뒤의 대목은 asks 가 대상의 크기로 보고 받지 않는다 -- 대목이 하나라 "maybe" 는 아니어도
    # 같은 꼴 되묻기다(main 의 카탈로그 표로 갔다, #1120 QA 3회차 97).
    # A piece after "의" is the target's size to asks; though one piece is never "maybe", it is asked back the same way.
    if spec is not None and len(vm) == 1:
        # 낱말이 앞인 대목만 -- "esx08 의 4cpu VM"(꾸밈)은 대상의 크기로 읽히지 않는다.
        # Word-first pieces only: "esx08 의 4cpu VM" (a modifier) does not read as the target's size.
        maybe += [s for s in spans if s not in maybe and not text[s[0]].isdigit() and re.search(r"(?:^| )의 ?$", text[:s[0]])]
    # 계산하지 않는 문장이라 값으로 가를 수 없다 -- 꼴로 애매한 대목은 꼴대로 되묻는다("만약 esx08 은 메모리 512gb, 4cpu VM" 이
    # main 의 카탈로그 표로 갔다).
    # Not computed, so not told by value: a piece the form cannot tell is asked back by form (it went to main's catalogue).
    if maybe and not apart and not loose:
        piece = text[maybe[0][0]:maybe[0][1]].strip()
        return (f"'{piece}' 은(는) 대상(클러스터·호스트)의 크기로도, VM 한 대의 사양으로도 읽혀 가르지 않습니다 -- "
                "VM 한 대의 사양만 VM 낱말 바로 앞에 붙여 다시 물어봐 주세요(예: esx08 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?).")
    if spec is not None and len(vm) == 1 and (loose or apart):
        return ("말한 사양 가운데 VM 낱말에 붙지 않은 것이 있어 VM 한 대의 사양인지 대상(클러스터·호스트)의 크기인지 가르지 않습니다 -- "
                "VM 한 대의 사양을 VM 낱말 바로 앞에 붙여 다시 물어봐 주세요(예: esx08 에 4cpu 8gb 메모리 100gb 디스크 VM 몇 대 생성 가능?).")
    return None


def asks(request: str, name: str = "") -> bool:
    """받는 문장: 대상 이름(과 그 옆의 종류 낱말)·사양·VM 낱말·"몇 대"·가능형 맺음을 떼면 잇는 말과 조사만 남는 문장.
    Taken: once the name (with the kind word beside it), the sizes, the VM word, "몇 대" and the can-be-made ending
    are out, only joiners and particles are left.

    남는 낱말만 보면 관계를 놓친다(#973 r2): "몇 대" 가 VM 을 세는지("호스트 몇 대 추가 가능? 4cpu VM 기준" 은 호스트를 센다),
    사양이 VM 의 것인지("esx08 의 48코어로 VM 몇 대" 는 호스트의 크기다 -- "VM(48 vCPU) … 0대" 가 나갔다), 종류 낱말이 어느
    이름에 붙는지("esx08 호스트의 클러스터에" 는 호스트 답이었다)를 따로 본다.
    What is left over says nothing of how the words relate, so three relations are checked apart: "몇 대" counts the VM,
    the size is the VM's and not the target's, and a kind word stands beside the name it describes."""
    names = names_in(request)
    if any(n.lower() in _NOT_NAMES for n in names):
        return False
    low = _fold(request)
    # 대상의 크기를 말한 꼴은 종류 낱말을 떼기 전에 본다: "메모리 2tb (짜리|인|의)? 클러스터에", "클러스터(의) 메모리 2tb" --
    # 이름 없는 "클러스터" 를 먼저 떼었더니 아래 검사가 꺼져 하나뿐인 클러스터에 "VM(메모리 2,048 GB) … 0대" 가 나갔다(r4 P1-A).
    # A size said of the target is checked before kind words are taken out: with the bare "클러스터" gone first, the check
    # below was off and the only cluster got "VM(메모리 2,048 GB) ... 0".
    if _target_sized(low, names):
        return False
    # "ESXi 에"·"on an esxi" 는 호스트 한 대를 말한다 -- 이름 없는 "호스트에" 처럼 받지 않는다. 하나뿐인 클러스터의 합(4배)이
    # 나갔다(r4 P1-B). "ESXi 클러스터에" 는 클러스터다.
    # "ESXi 에" / "on an esxi" means one host: not taken, like a bare "호스트에"; the only cluster's sum went out.
    if not names and not name and _BARE_ESXI.search(low):
        return False
    low = _stripped(low, names, name)
    spec, spans = _read(low)
    vm = list(_VM.finditer(low))
    # VM 낱말과 "몇 대" 는 한 번씩: "4cpu VM 과 8gb 메모리 VM 몇 대" 는 두 VM 의 사양을 한 VM 으로 합쳤다(r2 P2-2).
    # The VM word and "몇 대" once each: two VMs' sizes were merged into one VM.
    if spec is None or len(vm) != 1 or len(_HOW_MANY.findall(low)) != 1 or not _ABLE.search(low):
        return False
    # "몇 대" 가 VM 을 세야 한다: 한국어는 VM 낱말 뒤 잇는 말만 두고 "몇 대", 영어는 "how many (more) VMs".
    # "몇 대" has to count the VM: Korean has the VM word then only joiners, English "how many (more) VMs".
    many = _HOW_MANY.search(low)
    if many.group(0).startswith("how"):
        if low[many.end():vm[0].start()].strip() not in ("", "more"):
            return False
    else:
        # VM 낱말과 "몇 대" 사이에는 잇는 말이나 사양만("VM 4 cpu 몇 대", "VM 을 최대 몇 대").
        # Between the VM word and "몇 대" only joiners or the size itself.
        between = "".join(" " if any(a <= i < b for a, b in spans) else ch
                          for i, ch in enumerate(low) if vm[0].end() <= i < many.start())
        if many.start() < vm[0].end() or not all(_LEFT.fullmatch(t) for t in between.replace(",", " ").split()):
            return False
    for a, b in spans:
        # 사양 바로 뒤가 종류 낱말("메모리 64gb 호스트 esx08 에 …")이거나 사양 앞이 "의"("esx08 의 cpu 48개로")면 대상의 크기다.
        # A size right before a kind word, or right after "의", describes the target, not the VM.
        if re.match(rf" ?{_KIND_W}", low[b:]) or re.search(r"(?:^| )의 ?$", low[:a]):
            return False
    if any(why == "apart" for _s, why in _sort_out(low, spans, vm[0], with_after_target=True)):
        return False
    for a, b in sorted(spans, reverse=True):
        low = low[:a] + " " + low[b:]
    for rx in (_ABLE, _HOW_MANY, _VM):
        low = rx.sub(" ", low)
    return all(_LEFT.fullmatch(tok) for tok in re.findall(r"[0-9a-z가-힣%:]+(?:[.,][0-9]+)*", low))


def count(total: Optional[float], used: Optional[float], per_vm: float, level: int) -> Optional[int]:
    """총용량 × 기준 − 쓴 양을 VM 1대로 나눈 수(내림). 값이 없으면 None, 이미 기준을 넘었으면 0.
    (total x level - used) over one VM, rounded down; None when a value is missing, 0 when already over the level."""
    if total is None or used is None or not per_vm or per_vm <= 0:
        return None
    left = total * level / 100.0 - used
    return max(0, int(math.floor(left / per_vm + 1e-9)))


def _g(x: float) -> str:
    """사양의 수: 정수면 쉼표를 넣어 그대로, 아니면 소수 셋째 자리까지("1.024e+12 GB" 로 적혔다).
    A size as written: whole numbers with commas, else three decimals ("1.024e+12 GB" was printed)."""
    return f"{x:,.0f}" if x == int(x) else f"{x:,.3f}".rstrip("0").rstrip(".")


def _n(x: Optional[int]) -> str:
    return "확인 못 함" if x is None else f"{x:,}대"


def _q(x: Optional[float], unit: str) -> str:
    return "-" if x is None else f"{x:,.1f} {unit}"


def _limit(counts: Dict[str, Optional[int]], asked) -> Tuple[Optional[int], str, List[str]]:
    """(가장 적은 대수, 그 자원 이름들, 읽지 못한 자원). 읽지 못한 자원이 있으면 최솟값은 읽은 것 가운데서다.
    (the smallest count, the resources that set it, the resources not read); the minimum is among those read."""
    names = {"cpu": "CPU", "mem": "메모리", "disk": "스토리지"}
    read = {k: v for k, v in counts.items() if k in asked and v is not None}
    unread = [names[k] for k in asked if counts.get(k) is None]
    if not read:
        return None, "", unread
    low = min(read.values())
    return low, "·".join(names[k] for k in ("cpu", "mem", "disk") if read.get(k) == low), unread


def size_of(spec: Dict[str, float]) -> str:
    return " · ".join(x for x in ((f"{_g(spec['cpu'])} vCPU" if "cpu" in spec else ""),
                                  (f"메모리 {_g(spec['mem'])} GB" if "mem" in spec else ""),
                                  (f"스토리지 {_g(spec['disk'])} GB" if "disk" in spec else "")) if x)


async def _children_of(svc, host_ids) -> Tuple[List[str], Dict[str, str], str]:
    """호스트들의 (지금 있는 VM id, 데이터스토어 id -> 이름, 관계 조회 실패 이유). 공유 데이터스토어는 한 번만 센다.
    (the hosts' existing VM ids, datastore id -> name, why a relationship read failed); a shared datastore counts once."""
    from .tools import _as_records                      # 순환 import 를 피하려고 함수 안에서 / inside, to avoid an import cycle
    vms, stores, why = [], {}, ""
    for hid in host_ids:
        out = await svc._relationship(hid, "children")
        failed = svc._read_failed(out)
        if failed:
            why = why or failed
            continue
        for r in _as_records(out.get("data")):
            rid = r.get("id") or r.get("identifier")
            if not rid or str(r.get("state") or "").upper() == "NOT_EXISTING":
                continue
            if r.get("kind") == "VirtualMachine":
                vms.append(rid)
            elif r.get("kind") == "Datastore":
                stores[rid] = str(r.get("name") or rid)
    return sorted(set(vms)), stores, why


async def answer(svc, request: str, name: str, budget) -> Optional[Dict[str, Any]]:
    from . import capacity, scope
    from .tools import wire_len
    spec = spec_of(request)
    if spec is None:
        return None
    cap = budget or svc.config.max_response_chars
    tokens = names_in(request) + ([name] if name and name not in names_in(request) else [])
    found = await scope.find_all(svc, tokens)
    if found["why"] and not found["found"]:
        return {"error": "read_failed", "detail": f"클러스터·호스트 목록을 읽지 못했습니다({found['why']})."}
    if found["ambiguous"]:
        tok, names, what = found["ambiguous"][0]
        return svc._cannot_answer("the name matches more than one object; none is picked.",
                                  f"'{tok}' 이름의 {what}가 여럿입니다({', '.join(names)}). 온전한 이름으로 다시 물어봐 주세요.",
                                  prefix=False)
    targets = found["found"]
    # 말한 이름은 모두 클러스터나 호스트로 풀려야 한다. 하나라도 안 풀리면 다른 대상으로 바꿔 답하지 않는다 -- 이름을 못 읽고
    # 하나뿐인 클러스터로 답했더니 "core01 에 8gb 메모리 VM 몇 대" 가 클러스터의 113대였다(#973 r1 P1-2; #353 과 같은 규칙).
    # Every name said has to resolve to a cluster or a host; if one does not, nothing else is answered for instead.
    known = {t["label"].lower() for t in targets} | {first_label(t["label"]) for t in targets}
    lost = [t for t in tokens if t.lower() not in known]
    if lost:
        # 목록을 못 읽었으면 "없다" 가 아니다(r2 P2-5: 호스트 목록이 500 인데 "0 match" 라고 했다).
        # A list that was not read is not "no such object".
        why = ("목록을 끝까지 읽지 못해 확인하지 못했습니다" if found["partial"] or found["why"] else "찾지 못했습니다(0 match)")
        return svc._cannot_answer("a named object is neither a cluster nor a host that was read.",
                                  f"'{lost[0]}' 이름의 클러스터·호스트를 {why}. 클러스터나 호스트 이름으로 다시 물어봐 주세요.",
                                  prefix=False)
    stores_named = [t["label"] for t in targets if t["what"] not in KIND_KO]
    if stores_named:
        # 데이터스토어는 대상이 아니다(CPU·메모리가 없다) -- KeyError 로 죽었다(r1 P1-1). 데이터스토어별 대수는 호스트·
        # 클러스터 답의 표에 있다.
        # A datastore is not a target (no CPU or memory); it raised KeyError. Its count is in a host's or cluster's table.
        return svc._cannot_answer("a datastore is named; the count is computed for a cluster or a host.",
                                  f"'{stores_named[0]}' 은(는) 데이터스토어입니다 -- 호스트나 클러스터 이름으로 물으면 답의 "
                                  "데이터스토어별 표에 이 데이터스토어의 대수가 나옵니다.", prefix=False)
    # 이름 옆에 말한 종류가 풀린 종류와 다르면 그 이름으로 답하지 않는다("esx08 클러스터에" 가 호스트 답이었다, r2 P2-1).
    # A kind said beside the name that is not the kind it resolved to is not answered for.
    said = kinds_said(request)
    for t in targets:
        want = said.get(t["label"].lower()) or said.get(first_label(t["label"]))
        if want and want != t["what"]:
            return svc._cannot_answer("the kind said beside the name is not the kind of that object.",
                                      f"'{t['label']}' 은(는) {KIND_KO[want]}가 아니라 {KIND_KO[t['what']]}입니다 -- "
                                      f"{KIND_KO[t['what']]} {t['label']} 에 대해 물은 것이면 그렇게 다시 물어봐 주세요.", prefix=False)
    if len(targets) > 1:
        return svc._cannot_answer("more than one object is named; one size is computed for one object.",
                                  "한 번에 한 대상만 계산합니다 -- " + ", ".join(t["label"] for t in targets)
                                  + " 가운데 하나의 이름으로 다시 물어봐 주세요.", prefix=False)
    if not targets:
        picked = await svc._pick_clusters("", "")
        if picked is None:
            # pick_clusters 는 읽기 실패와 0개를 같이 None 으로 준다 -- "없음" 이라고 단정하지 않는다(r4 P2-3).
            # pick_clusters gives None both for a failed read and for none; "none" is not asserted.
            return {"error": "read_failed", "detail": "클러스터 목록을 읽지 못했거나 클러스터가 없습니다 -- 클러스터나 호스트 이름으로 다시 물어봐 주세요."}
        clusters = picked[0]
        if len(clusters) != 1:
            return svc._cannot_answer("no object is named and there is more than one cluster.",
                                      "어느 클러스터(또는 호스트)에 만들지 이름을 알려 주세요 -- 클러스터: "
                                      + ", ".join(sorted(map(str, clusters.values()))) + ".", prefix=False)
        rid, nm = next(iter(clusters.items()))
        targets = [{"label": nm, "what": "ClusterComputeResource", "rid": rid}]
    target = targets[0]
    rid, kind, label = target["rid"], target["what"], target["label"]
    host_why = ""
    under: Dict[str, Any] = {}
    if kind == "HostSystem":
        hosts = [rid]
    else:
        under, host_why = await svc._children_checked(rid, ("HostSystem",))
        hosts = list(under)
    vms, stores, rel_why = await _children_of(svc, hosts)
    rel_why = host_why or rel_why

    async def one(key, ids=(rid,), current=False):
        return await svc._latest_values(list(ids), key, current=current) if ids else {}

    rows: List[Dict[str, Any]] = []
    real: Dict[str, Dict[int, Optional[int]]] = {}        # resource -> level -> count, by what is used
    alloc: Dict[str, Dict[int, Optional[int]]] = {}       # the same by what is allocated
    basis: List[str] = []
    big: Dict[str, bool] = {}                             # resource -> one VM is as large as the whole target
    need: Dict[str, float] = {}                           # resource -> one VM, in the host totals' units (MHz, GB)
    # 자원 -> (VM 한 대가 견줄 크기, 그 이름) -- 꼴로 가를 수 없는 대목을 값으로 가를 때(`AMBIGUOUS_SHARE`).
    # resource -> (what one VM is held against, its wording), for telling "maybe" pieces by value.
    ref: Dict[str, Tuple[Any, ...]] = {}
    if "cpu" in spec:
        total, used = (await one(CPU_TOTAL)).get(rid), (await one(CPU_USED)).get(rid)
        core = (await one(PER_CORE[kind])).get(rid)
        per = spec["cpu"] * core if core else None
        big["cpu"] = bool(per and total is not None and per >= NEAR_WHOLE * total)
        if per:
            need["cpu"] = per
        # 클러스터는 아래에서 읽은 호스트 가운데 가장 큰 것과 견준다 -- 클러스터 총용량과 견주면 몫이 작아져 "메모리 512gb" 가
        # 2대로 계산됐다(#1120 QA F2-1: 못 읽은 것으로 작다 하지 않는다).
        # A cluster is held against its largest read host below; against the cluster's total the share shrank and
        # "메모리 512gb" was computed as 2 VMs.
        if total and kind == "HostSystem":
            ref["cpu"] = (total, f"CPU 총용량({total / 1000:,.1f} GHz)")
        real["cpu"] = {lv: count(total, used, per, lv) if per else None for lv in LEVELS}
        alloc["cpu"] = dict(real["cpu"])                  # CPU has the one basis (admin 12-08)
        rows.append({"자원": "CPU", "VM 1대": (f"{per / 1000:,.1f} GHz ({_g(spec['cpu'])} vCPU × {core / 1000:.2f} GHz)" if per else "-"),
                     "총용량": _q(total / 1000 if total is not None else None, "GHz"),
                     "실사용": _q(used / 1000 if used is not None else None, "GHz"),
                     "실사용 100%": _n(real["cpu"][100]), "실사용 80%": _n(real["cpu"][80]),
                     "할당": "(CPU 는 실사용 기준만)", "할당 100%": "-", "할당 80%": "-"})
    if "mem" in spec:
        total, used = (await one(MEM_TOTAL)).get(rid), (await one(MEM_USED)).get(rid)
        gb = 1024.0 * 1024.0
        total, used = (total / gb if total is not None else None), (used / gb if used is not None else None)
        # 할당 = 켜진 VM 에 구성된 메모리의 합. 전원 상태를 못 읽은 VM 은 켜진 것으로 센다(적게 잡지 않는다).
        # Allocated = the configured memory of the powered-on VMs; a VM whose power state is not read counts as on.
        # 값이 없는 켜진 VM 을 0 으로 더하면 할당이 작아져 대수가 부푼다 -- 하나라도 없으면 할당 기준은 "확인 못 함" 이다
        # (r1 P2-2: VM 하나의 값이 빠지자 95대가 111대가 됐다). VM 이 없는 대상의 할당은 0 이다.
        # A powered-on VM with no value added as 0 shrinks the allocation and inflates the count: one missing and
        # the allocated basis is "not read". A target with no VM has 0 allocated.
        given = None
        if not rel_why:
            if not vms:
                given = 0.0
            else:
                conf = await one(VM_MEM, vms)
                # 꺼졌다고 읽힌 VM 만 뺀다. 전원 상태를 못 읽은 VM 은 켜진 것으로 본다(할당을 적게 잡지 않는다) -- 꼴은
                # scope.powered_on 과 같다.
                # Only a VM read as off is left out; one whose power state is not read counts as on, so the
                # allocation is not understated. The forms are scope.powered_on's.
                props = await svc._latest_props(vms, [POWER])
                state = {v: str(p.get(POWER, "")).strip().lower() for v, p in props.items() if p.get(POWER)}
                live = [v for v in vms if v not in state or state[v] in ("powered on", "poweredon", "powered_on", "on")]
                missing = [v for v in live if v not in conf]
                if missing:
                    basis.append(f"켜진 VM {len(live)}대 중 {len(missing)}대의 구성 메모리를 읽지 못해 할당 기준 메모리는 확인 못 함")
                else:
                    given = sum(conf[v] for v in live) / gb
                    unread = sum(1 for v in live if v not in state)
                    basis.append(f"할당 메모리 = 켜진 VM {len(live)}대에 구성된 메모리 합"
                                 + (f"(전원 상태를 읽지 못한 {unread}대는 켜진 것으로 봄)" if unread else ""))
        big["mem"] = total is not None and spec["mem"] >= NEAR_WHOLE * total
        need["mem"] = spec["mem"]
        if total and kind == "HostSystem":
            ref["mem"] = (total, f"메모리 총용량({total:,.0f} GB)")
        real["mem"] = {lv: count(total, used, spec["mem"], lv) for lv in LEVELS}
        alloc["mem"] = {lv: count(total, given, spec["mem"], lv) for lv in LEVELS}
        rows.append({"자원": "메모리", "VM 1대": f"{_g(spec['mem'])} GB", "총용량": _q(total, "GB"), "실사용": _q(used, "GB"),
                     "실사용 100%": _n(real["mem"][100]), "실사용 80%": _n(real["mem"][80]),
                     "할당": _q(given, "GB"), "할당 100%": _n(alloc["mem"][100]), "할당 80%": _n(alloc["mem"][80])})
    ds_rows: List[Dict[str, Any]] = []
    if "disk" in spec:
        ids = sorted(stores)
        tot, use, giv = (await one(DS_TOTAL, ids)), (await one(DS_USED, ids)), (await one(DS_ALLOC, ids))
        have = [d for d in ids if d in tot and d in use]
        s_tot = sum(tot[d] for d in have) if have and not rel_why else None
        s_use = sum(use[d] for d in have) if have and not rel_why else None
        s_giv = sum(giv[d] for d in have) if have and not rel_why and all(d in giv for d in have) else None
        # 데이터스토어를 일부만 읽었으면 그 합은 총용량이 아니다 -- NFS 하나만 읽고 "총용량 이상" 이라 했다(r3 P2-2).
        # A sum over only some of the datastores is not the total; with one NFS read it said "as large as the whole".
        # 합이 아니라 가장 큰 데이터스토어와 견준다: VM 의 디스크는 데이터스토어 하나에 놓이고, 사용자는 vSAN 크기만 말한다 --
        # NFS 하나를 더한 합과 견주었더니 "스토리지 100tb 에 VM 몇 대" 가 "1대" 였다(r4 P2-1).
        # Against the largest datastore, not the sum: a VM's disk sits on one, and people state the vSAN size.
        big["disk"] = bool(have) and len(have) == len(ids) and spec["disk"] >= NEAR_WHOLE * max(tot[d] for d in have)
        need["disk"] = spec["disk"]
        if have and len(have) == len(ids) and not rel_why:
            top_ds = max(have, key=lambda x: tot[x])
            ref["disk"] = (tot[top_ds], f"가장 큰 데이터스토어 {stores[top_ds]}({tot[top_ds]:,.0f} GB)")
        real["disk"] = {lv: count(s_tot, s_use, spec["disk"], lv) for lv in LEVELS}
        alloc["disk"] = {lv: count(s_tot, s_giv, spec["disk"], lv) for lv in LEVELS}
        rows.append({"자원": f"스토리지(데이터스토어 {len(have)}개 합)", "VM 1대": f"{_g(spec['disk'])} GB",
                     "총용량": _q(s_tot, "GB"), "실사용": _q(s_use, "GB"),
                     "실사용 100%": _n(real["disk"][100]), "실사용 80%": _n(real["disk"][80]),
                     "할당": _q(s_giv, "GB"), "할당 100%": _n(alloc["disk"][100]), "할당 80%": _n(alloc["disk"][80])})
        for d in sorted(have, key=lambda x: -tot[x]):
            ds_rows.append({"데이터스토어": stores[d], "총용량": _q(tot[d], "GB"), "실사용": _q(use[d], "GB"),
                            "실사용 100%": _n(count(tot[d], use[d], spec["disk"], 100)),
                            "실사용 80%": _n(count(tot[d], use[d], spec["disk"], 80)),
                            "할당": _q(giv.get(d), "GB"),
                            "할당 100%": _n(count(tot[d], giv.get(d), spec["disk"], 100)),
                            "할당 80%": _n(count(tot[d], giv.get(d), spec["disk"], 80))})
        unread = [stores[d] for d in ids if d not in have]
        if unread:
            basis.append("값을 읽지 못해 뺀 데이터스토어: " + ", ".join(unread[:4]) + (f" 외 {len(unread) - 4}개" if len(unread) > 4 else ""))
        if kind == "HostSystem" and len(have) > 0:
            basis.append("공유 데이터스토어는 같은 클러스터의 다른 호스트와 함께 쓰는 공간")
    if rel_why:
        basis.append(f"관계 조회 실패({rel_why}) -- 할당 메모리·스토리지는 확인 못 함")

    # VM 한 대가 대상의 총용량 이상이면 VM 의 사양이 아니라 대상의 크기를 말한 것일 수 있다("cpu 48개 메모리 1024gb 로 VM 몇 대"
    # 가 단정적인 "0대" 였다, r2 P1-1). 계산하지 않고 되묻는다.
    # One VM as large as the whole target is likely the target's own size, not the VM's: asked back, not "0".
    # 견준 것을 그대로 적는다: 스토리지는 가장 큰 데이터스토어와 견주므로 "스토리지 총용량" 이라 하면 사실과 다르다 -- 데이터스토어
    # 넷의 22% 인 900GB 를 두고 그렇게 말했다(r5 P2-2).
    # Say what was compared: storage is compared with the largest datastore, and "스토리지 총용량" misstated a 900 GB
    # disk that is 22% of four datastores.
    over = [k for k in ("cpu", "mem", "disk") if k in spec and big.get(k)]    # 실사용 값이 없어도 본다(r4 P2-2) / even unread used
    whole = []
    if any(k in over for k in ("cpu", "mem")):
        whole.append("·".join({"cpu": "CPU", "mem": "메모리"}[k] for k in over if k != "disk") + " 총용량")
    if "disk" in over:
        d = max(have, key=lambda x: tot[x])
        whole.append(f"가장 큰 데이터스토어 {stores[d]}({tot[d]:,.0f} GB)")
    # 클러스터의 VM 한 대는 호스트 한 대에서 돈다 -- 클러스터 합과만 견주었더니 호스트 한 대보다 큰 VM 도 "1대" 였다(#956 O-60 ③).
    # 가장 큰 호스트의 총용량 이상이면 어느 호스트에도 들어가지 않으므로 계산하지 않고 묻는다. 80~100% 는 큰 DB VM 처럼 흔한
    # 크기라 계산하되 그렇다고 적는다(#1029 QA P2-3). 호스트 값을 하나라도 못 읽으면 견주지 못했다고 적는다(P3-1).
    # A cluster's VM runs on one host: at or above the largest host's total it fits none, so it is asked back; 80-100 %
    # (large DB VMs) is computed with a line saying so. A host value unread: the comparison is said not done.
    host_over: Dict[str, List[str]] = {}
    host_flags: List[str] = []                            # short forms for the first line, which every cap keeps
    if not whole and kind != "HostSystem" and hosts and not host_why:
        for k, key, scale, word in (("cpu", CPU_TOTAL, 1.0, "CPU"), ("mem", MEM_TOTAL, 1024.0 * 1024.0, "메모리")):
            if k not in need:
                continue
            # 0 이하의 총용량은 읽은 값이 아니다 -- latest_values 는 0 을 남기고, 0 과 견주면 몫을 내다 0 으로 나눴다(#1120 Codex P2).
            # A total of 0 or less is no reading: latest_values keeps 0, and the share divided by it.
            per_host = {h: v for h, v in (await one(key, hosts)).items() if v is not None and v > 0}
            # 읽은 호스트 가운데 가장 큰 것과 견준다 -- 못 읽은 호스트가 더 클 수는 있어도, 읽은 것을 버리고 클러스터 합과 견주면
            # 몫이 작아져 대상의 크기를 VM 사양으로 계산했다(#1120 QA F2-1). 하나도 못 읽으면 견줄 것이 없어 꼴대로 되묻는다.
            # Against the largest host that was read: an unread one may be larger, but dropping the read ones for the
            # cluster's sum shrank the share. None read: nothing to hold against, asked back by form.
            if per_host:
                top_read = max(per_host, key=lambda h: per_host[h])
                # 못 읽은 대수는 그 호스트의 괄호 밖에 둔다 -- 안에 두니 esx08 에 붙은 말로 읽혔다(F3-5).
                # The unread count stays outside that host's brackets; inside, it read as said of esx08.
                some = len(per_host) != len(hosts)
                ref[k] = (per_host[top_read] / scale,
                          (f"읽은 호스트 {len(per_host)}대 가운데 가장 큰 " if some else "가장 큰 호스트 ")
                          + f"{under.get(top_read) or top_read} 의 {word} 총용량("
                          + (f"{per_host[top_read] / scale / 1000:,.1f} GHz" if k == "cpu" else f"{per_host[top_read] / scale:,.0f} GB") + ")",
                          f"{len(hosts) - len(per_host)}대는 읽지 못함" if some else "")
            if len(per_host) != len(hosts):
                basis.append(f"호스트 {len(hosts) - len(per_host)}대의 {word} 총용량을 읽지 못해 VM 이 호스트 한 대에 들어가는지 견주지 못함")
                host_flags.append(f"호스트 한 대에 {word}가 들어가는지 견주지 못함")
                continue
            top = max(hosts, key=lambda h: per_host[h])
            room = per_host[top] / scale
            shown = f"{room / 1000:,.1f} GHz" if k == "cpu" else f"{room:,.0f} GB"
            name_top = str(under.get(top) or top)
            if need[k] >= room:
                host_over.setdefault(name_top, []).append(f"{word} 총용량({shown})")
            elif need[k] >= NEAR_WHOLE * room:
                basis.append(f"VM 한 대의 {word}가 가장 큰 호스트 {name_top} 의 {word} 총용량({shown})의 {need[k] / room:.0%} -- "
                             "HA·오버헤드로 실제 배치는 더 적을 수 있음")
                host_flags.append(f"VM 한 대가 가장 큰 호스트 {name_top} 의 {word} 총용량의 {need[k] / room:.0%} -- 실제 배치는 더 적을 수 있음")
    if host_over:
        where = ", ".join(f"가장 큰 호스트 {h} 의 {'·'.join(parts)}" for h, parts in host_over.items())
        return svc._cannot_answer("one VM of the stated size is larger than any host of the cluster.",
                                  f"말한 사양({size_of(spec)})은 VM 한 대가 {label}({KIND_KO[kind]})의 {where} 이상이라 어느 호스트에도 "
                                  "들어가지 않습니다 -- VM 한 대의 사양(예: 4cpu 8gb 메모리 100gb 디스크)으로 다시 물어봐 주세요.",
                                  prefix=False)
    if whole:
        return svc._cannot_answer("one VM of the stated size is as large as the whole target.",
                                  f"말한 사양({size_of(spec)})은 VM 한 대가 {label}({KIND_KO[kind]})의 {', '.join(whole)}의 80% 이상입니다 -- "
                                  "VM 한 대의 사양(예: 4cpu 8gb 메모리 100gb 디스크)으로 다시 물어봐 주세요. 단위 없는 수는 GB 로 읽습니다.",
                                  prefix=False)

    # 꼴로 가를 수 없던 대목("esx08 은 메모리 512gb, 4cpu VM" 의 "메모리 512gb")을 값으로 가른다: 견줄 크기의 1/4 이상이면
    # 대상의 크기로도 읽혀 되묻고, 견줄 크기를 못 읽었으면 꼴대로 되묻는다(못 읽은 것으로 "작다" 하지 않는다).
    # The pieces the form could not tell are told by value: a quarter of what one VM is held against or more is asked
    # back; with that unread it is asked back by form (nothing unread is taken as "small").
    unsure = []
    for k, piece in doubts(request, name):
        word = {"cpu": "CPU", "mem": "메모리", "disk": "스토리지"}[k]
        # ref 의 값은 모두 0 보다 크다: 호스트는 `if total`, 클러스터는 0 이하를 거른 호스트, 데이터스토어 0 은 위의 80% 되묻기가 먼저 받는다.
        # Every ref value is above 0: a host's by `if total`, a cluster's from hosts filtered of 0, a datastore of 0 is
        # taken first by the 80 % ask-back above.
        if k not in ref or k not in need:
            unsure.append(f"'{piece}'(견줄 {word} 크기를 읽지 못함)")
        elif need[k] >= AMBIGUOUS_SHARE * ref[k][0]:
            unsure.append(f"'{piece}'({ref[k][1]}의 {need[k] / ref[k][0]:.0%}"
                          + (f", {ref[k][2]})" if len(ref[k]) > 2 and ref[k][2] else ")"))
    if unsure:
        return svc._cannot_answer("a size the sentence does not tie to the VM is large enough to be the target's own.",
                                  f"{', '.join(unsure)} 은(는) {label}({KIND_KO[kind]})의 크기로도, VM 한 대의 사양으로도 읽혀 "
                                  "가르지 않습니다 -- VM 한 대의 사양만 VM 낱말 바로 앞에 붙여 다시 물어봐 주세요"
                                  "(예: esx08 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?).", prefix=False)

    size = size_of(spec)

    def verdict(by: Dict[str, Dict[int, Optional[int]]], word: str, notes: bool = True) -> str:
        parts = []
        for lv in LEVELS:
            low, which, unread = _limit({k: v[lv] for k, v in by.items()}, spec)
            if low is None:
                parts.append(f"{lv}% 기준 확인 못 함")
            else:
                parts.append(f"{lv}% 기준 가장 적은 값인 {which} 용량의 한계로 {low:,}대"
                             + (f"({', '.join(unread)} 은(는) 읽지 못해 뺌)" if unread and notes else ""))
        return f"{word}: " + ", ".join(parts) + "입니다."

    two = any(k in spec for k in ("mem", "disk"))
    start = f"{label}({KIND_KO[kind]})에 VM({size}) -- "
    # 두 기준의 판정이 같으면 한 번만 말한다(같은 문장 둘이 첫 줄을 두 배로 만들었다).
    # The same verdict by both bases is said once.
    same = two and verdict(real, "") == verdict(alloc, "")
    head = start + (verdict(real, "실사용·할당 기준 모두") if same
                    else verdict(real, "실사용 기준") + (" " + verdict(alloc, "할당 기준") if two else ""))
    least = start + verdict(real, "실사용 기준")
    # 호스트 한 대와 견준 결과는 첫 줄에 둔다 -- 기준 줄에만 두었더니 상한 1,500·1,000 에서 빠져 "1대" 만 나갔다(#1029 QA P2-4).
    # The host comparison goes on the first line: kept in the method lines only, it dropped out under 1,500 and 1,000.
    if host_flags:
        head += " (" + "; ".join(host_flags) + ")"
        least += " (" + "; ".join(host_flags) + ")"
    unsaid = [k for k in ("cpu", "mem", "disk") if k not in spec]
    method = ("계산 기준(Method): 남은 양 = 총용량 × 기준(100%·80%) − 이미 쓴 양, 대수 = 남은 양 ÷ VM 1대(내림). "
              "CPU 는 지금 사용 MHz 를 빼고 VM 이 vCPU 를 모두 쓴다고 가정(vCPU 수 × 코어당 MHz). "
              "실사용 = 지금 쓰는 메모리(Consumed)·데이터스토어 사용 공간, 할당 = 켜진 VM 에 구성된 메모리 합·씬 디스크 최대 크기 합. "
              "HA 예약·오버헤드는 빼지 않은 총용량 기준, Operations 수집 주기(약 5분)의 어림(estimate)."
              + (" 말하지 않은 사양(" + "·".join({"cpu": "CPU", "mem": "메모리", "disk": "스토리지"}[k] for k in unsaid) + ")은 계산하지 않음." if unsaid else "")
              + ("".join(" " + b + "." for b in basis)))
    used = {"basis": "spec_fit", "resource": label, "kind": kind, "spec": spec,
            "statKeys": [CPU_TOTAL, CPU_USED, PER_CORE[kind], MEM_TOTAL, MEM_USED, VM_MEM, DS_TOTAL, DS_USED, DS_ALLOC]}

    # 상한이 작으면 기준 줄을 줄인 꼴로, 데이터스토어 표는 대수 열만 남긴 꼴로 바꾼다 -- 관리자가 꼭 넣으라고 한 것은
    # 자원별 대수·한계 문장·계산 기준·데이터스토어별 대수이고, 159 의 상한 1,500 에 넷이 다 들어가야 한다.
    # Under a small cap the method line turns short and the datastore table keeps its counts only: what the admin
    # asked for (counts per resource, the limit, the basis, counts per datastore) has to fit 159's cap of 1,500.
    short = ("계산 기준: 남은 양 = 총용량 × 기준 − 쓴 양, CPU 는 사용 MHz 기준(vCPU × 코어당 MHz), 실사용 = 지금 쓰는 양, "
             "할당 = 켜진 VM 구성 메모리·씬 디스크 최대 크기, HA·오버헤드 미차감, 어림(estimate)."
             + ("".join(" " + b + "." for b in basis if b.startswith(("값을 읽지 못해", "관계 조회 실패", "켜진 VM", "VM 한 대의", "호스트 ")))))
    slim = [{k: r[k] for k in ("데이터스토어", "실사용 100%", "실사용 80%", "할당 100%", "할당 80%")} for r in ds_rows]
    counts_only = [{k: r[k] for k in ("자원", "VM 1대", "실사용 100%", "실사용 80%", "할당 100%", "할당 80%")} for r in rows]
    brief = {k: v for k, v in used.items() if k != "statKeys"}

    def build(n_ds: int, how: str, with_table: bool, wide: bool = True, first: str = head) -> Dict[str, Any]:
        text = first
        if with_table and rows:
            text += "\n\n" + svc._reply_with_table("", rows if wide else counts_only).strip()
        if n_ds and len(ds_rows) > 1:
            text += ("\n\n데이터스토어별(VM 한 대의 디스크는 한 데이터스토어에 놓임"
                     + (", 공유 데이터스토어는 클러스터가 함께 씀" if kind == "HostSystem" else "") + "):\n\n"
                     + svc._reply_with_table("", (ds_rows if wide else slim)[:n_ds]).strip()
                     + (f"\n\n데이터스토어 표시 {n_ds}/{len(ds_rows)} (큰 순)" if n_ds < len(ds_rows) else ""))
        if how:
            text += "\n\n" + (method if how == "full" else short)
        return {"status": "ok", "ok": True, "reply": text, "used": used if how == "full" else brief}

    # 상한에 맞추는 순서: 긴 기준 줄 → 짧은 기준 줄, 넓은 데이터스토어 표 → 대수만, 데이터스토어 행을 뒤에서부터,
    # 기준 줄, 자원 표. 첫 줄(판정)은 남는다.
    # To fit the cap: the long method line turns short, the wide datastore table narrow, datastore rows go from
    # the end, then the method line, then the resource table; the verdict stays.
    every = len(ds_rows)
    tries = [(every, "full", True, True), (every, "short", True, True), (every, "short", True, False)]
    tries += [(n, "short", True, False) for n in range(every - 1, -1, -1)]
    tries += [(0, "", True, False), (0, "", False, False)]
    out = None
    for n_ds, how, with_table, wide in tries:
        out = build(n_ds, how, with_table, wide)
        if wire_len(out) <= cap:
            return out
    # 마지막 단도 크기를 잰다: 긴 호스트 이름이나 못 읽은 자원의 덧말로 400 을 넘겼다(r2 P1-2). 덧말을 빼고, 그래도 넘으면
    # used 를 줄이고 판정 줄을 상한에 맞춰 자른다.
    # The last rung is measured too: a long host name or the "not read" notes went over 400. The notes go, then
    # `used` shrinks and the verdict line is cut to the cap.
    out = build(0, "", False, False, least)
    if wire_len(out) > cap:
        out = build(0, "", False, False, start + verdict(real, "실사용 기준", notes=False))
    if wire_len(out) > cap:
        out["used"] = {"basis": "spec_fit"}
    while wire_len(out) > cap and len(out["reply"]) > 20:
        out["reply"] = out["reply"][:max(20, len(out["reply"]) - (wire_len(out) - cap) - 1)].rstrip() + "…"
    return out
