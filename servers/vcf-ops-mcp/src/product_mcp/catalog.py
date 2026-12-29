"""Operations 지표·속성 카탈로그에서 질문이 묻는 값을 찾는다.

질문 유형마다 경로를 짜던 방식(vSAN 사용률, HA 설정, VCF 버전 ...)은 사실 모두
"어떤 종류의 객체에서 어떤 지표·속성을 읽는다" 였다. Operations 는 종류별
지표·속성 목록을 화면 이름(예: "Hardware|BIOS Version")과 단위까지 준다
(/api/adapterkinds/{a}/resourcekinds/{k}/statkeys, /properties). 이 모듈은 그
목록과 질문 낱말을 맞춘다 -- 조회는 tools.py 가 한다.

맞추는 규칙(2026-10-08, 10개 종류 5,700개 항목으로 조정):
  - 낱말 단위로 맞춘다. 글자 일부로 맞추면 "ntp" 가 Entitlement·Management 에,
    "ip" 가 아무 데나 걸렸다.
  - "Configuration|Security|..." 하드닝 항목 수백 개가 ip·boot·tools 를 가져가므로
    질문에 "보안" 이 없으면 뺀다. whatif(용량 계획 가정) 항목도 뺀다.
  - 질문 낱말은 짧은 한영 동의어표로 바꾼다. 표에 없는 한국어는 무시하고, 영어
    낱말은 그 종류의 카탈로그에 실제로 있는 낱말일 때만 쓴다(객체 이름 esx08 같은
    것이 조건이 되지 않게). 다만 사용률·사용량(usage) 바로 앞의 자원 낱말(파티션·스레드·DB …, 닫힌
    목록 USAGE_RESOURCES)은 무시하지 않는다(#1134 F-5 -- 무시하니 "로그 파티션 사용률" 이 CPU Usage 였다).
  - "상태·설정·정보" 같은 약한 낱말은 맞으면 가점, 없어도 된다. 나머지(강한
    낱말)는 모두 맞아야 한다. 한 항목이 다 못 덮으면 낱말마다 가장 나은 항목을
    고르고, 그래도 빈 낱말이 있으면 "모른다" 로 돌려준다(지어내지 않는다).
"""
from __future__ import annotations

import re
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

# 한국어(와 몇몇 영어 약어) -> 카탈로그 화면 이름의 낱말들. 긴 것부터 본다.
SYNONYMS: Dict[str, FrozenSet[str]] = {k: frozenset(v) for k, v in {
    "가동 시간": {"uptime"}, "가동시간": {"uptime"}, "가동 기간": {"uptime"}, "가동기간": {"uptime"}, "가동 일수": {"uptime"}, "가동일수": {"uptime"}, "업타임": {"uptime"},
    "시간 서버": {"ntp"}, "ip 주소": {"ip"}, "아이피": {"ip"}, "주소": {"address", "ip"},
    "펌웨어": {"bios", "firmware"}, "바이오스": {"bios"},
    "버전": {"version"}, "빌드": {"build", "version"},
    "모델": {"model"}, "제조사": {"vendor", "manufacturer"}, "벤더": {"vendor"},
    "전원": {"power"}, "전력": {"power", "energy"}, "온도": {"temperature"},
    "인증서": {"certificate"}, "만료": {"expiration", "end"}, "라이선스": {"license"},
    "코어": {"cores", "core"}, "소켓": {"sockets", "packages"},
    "운영체제": {"operating", "os"}, "게스트": {"guest"}, "툴즈": {"tools"},
    "스냅샷": {"snapshot", "snapshots"}, "용량": {"capacity"},
    "사용률": {"usage", "utilization"}, "사용량": {"usage", "used"},
    "여유": {"free", "remaining"}, "남은": {"remaining", "free"},
    "지연": {"latency"}, "메모리": {"memory"}, "디스크": {"disk"},
    "네트워크": {"network"}, "드라이버": {"driver"}, "유형": {"type"},
    # 표(tools._STAT_KEYS)에 없는 메모리·CPU 지표는 카탈로그 항목(Memory|Contention, Memory|Swapped …)이 답이다(#1059) --
    # 한국어 낱말이 표에 없어 "esx08 메모리 경합" 이 "메모리" 만으로 Memory|Usage 를 골랐다.
    # Memory / CPU metrics the word table lacks are answered from the catalog (#1059); without these the Korean words were
    # ignored and "esx08 메모리 경합" picked Memory|Usage on "메모리" alone.
    "경합": {"contention"}, "컨텐션": {"contention"}, "스왑": {"swapped", "swap"}, "스와핑": {"swapped", "swap"},
    "벌룬": {"balloon", "ballooned"},
    "벌루닝": {"balloon", "ballooned"}, "코스톱": {"co", "stop"}, "코스탑": {"co", "stop"}, "오버헤드": {"overhead"},
    "압축": {"compressed", "compression"},
}.items()}
# 영어 약어는 그 종류의 카탈로그에 풀어 쓴 낱말이 있을 때 그 낱말로 -- "net.usage" 의 net 은 카탈로그 낱말이 아니어서 버려지고
# "usage" 만 남아 "CPU Usage (MHz)" 가 나갔다(#1059 1번, 158). mem 도 같다.
# English abbreviations read as the catalog's full word when that kind has it: the "net" of "net.usage" was no catalog word and
# was dropped, so "usage" alone picked "CPU Usage (MHz)" (#1059 item 1, 158). Same for mem.
ABBREV: Dict[str, str] = {"net": "network", "mem": "memory", "proc": "processor"}
# 맞으면 가점, 없어도 되는 낱말.
WEAK: Dict[str, FrozenSet[str]] = {k: frozenset(v) for k, v in {
    "상태": {"state", "status"}, "설정": {"configuration", "settings", "setting", "config"},
    "서버": {"server", "servers"}, "정보": {"summary"},
    # "전원 꺼진 VM" -- Power State 를 Powered Off 시간 비율 같은 지표보다 앞에.
    "꺼진": {"state"}, "켜진": {"state"}, "꺼져": {"state"}, "켜져": {"state"},
}.items()}
# 영어로 물었을 때 조건에서 뺄 낱말.
STOP = {"the", "of", "and", "or", "for", "in", "on", "a", "an", "show", "list", "all",
        "current", "what", "is", "are", "vm", "vms", "host", "hosts", "esxi"}

# 사용률·사용량(usage) 바로 앞에 오면 CPU 표로 답하면 안 되는 자원 -> 그 자원을 재는 항목 이름의 낱말(빈 집합 = 재는 항목이 없다).
# 닫힌 목록이다: 여기 없는 말이 앞에 오면 main 그대로 읽는다. 1회차는 거꾸로(모르는 낱말이면 거절, 꾸밈말만 허용)였고 앞에 올 수 있는
# 꾸밈말은 끝이 없어 "호스트들의 사용률"·"관리 클러스터 사용률"·"get vcenter usage" 같은 정상 질문이 거절됐다(#1153 QA P2-1).
# 스토리지는 빈 집합이다: 이름이 맞는 "Storage|Total Usage" 는 처리량(KBps)이지 사용률이 아니다.
# Resources whose usage must not come out as the CPU table, when said right before 사용률/usage -> the words of an item that
# measures them (empty: none does). A closed list: any other word there keeps main's reading. Round 1 was the other way
# round (refuse on an unknown word, allow modifiers); modifiers are open-ended, so ordinary questions were refused (#1153 QA
# P2-1). 스토리지 is empty: the item so named, "Storage|Total Usage", is a throughput in KBps.
USAGE_RESOURCES: Dict[str, FrozenSet[str]] = {k: frozenset(v) for k, v in {
    "파티션": {"partition", "partitions"}, "스레드": {"thread", "threads"}, "쓰레드": {"thread", "threads"},
    "데이터베이스": {"database", "db"}, "디비": {"database", "db"}, "스왑": {"swap"}, "캐시": {"cache"}, "힙": {"heap"},
    "파일시스템": {"filesystem", "file"}, "파일 시스템": {"filesystem", "file"}, "지피유": {"gpu"}, "그래픽카드": {"gpu"},
    "램": {"memory"}, "대역폭": {"network"}, "트래픽": {"network"}, "스토리지": set(),
    "partition": {"partition", "partitions"}, "thread": {"thread", "threads"}, "database": {"database", "db"},
    "db": {"database", "db"}, "swap": {"swap"}, "cache": {"cache"}, "heap": {"heap"}, "filesystem": {"filesystem", "file"},
    "file system": {"filesystem", "file"}, "gpu": {"gpu"}, "ram": {"memory"}, "memory": {"memory"}, "disk": {"disk"},
    "network": {"network"}, "bandwidth": {"network"}, "traffic": {"network"}, "storage": set(),
}.items()}
# 사용률 낱말 앞을 왼쪽으로 읽어 가는 두 꼴(_usage_list): 자원 낱말 하나와 그 사이의 잇는 말. 붙여 쓴 "로그파티션사용률" 도 받는다. 다른 낱말의
# 꼬리일 수 있는 짧은 것(램 -- "프로그램", 힙·디비·캐시·스왑)은 낱말 첫머리에서만. 씨피유·메모리·디스크·네트워크·cpu 는 이미 읽는 낱말이라
# 나열을 건너는 데만 쓴다.
# The two shapes read leftwards from the usage word (_usage_list): one resource word, and what joins two. Glued "로그파티션사용률" is
# taken too; the short ones that end other words (램 in "프로그램") only at the head of a word. 씨피유, 메모리, 디스크, 네트워크 and
# cpu are read already and serve only to walk across the list.
_USAGE_WORD = re.compile(r"사용률|사용량|(?<![a-z])(?:usage|utili[sz]ation)(?![a-z])")
_RESOURCE_END = re.compile(
    r"(파티션|스레드|쓰레드|데이터베이스|파일\s*시스템|지피유|그래픽카드|대역폭|트래픽|스토리지"
    r"|(?<![가-힣])(?:램|힙|디비|캐시|스왑|씨피유|시피유|메모리|디스크|네트워크)"
    r"|(?<![a-z0-9_.\-])(?:partition|thread|database|db|swap|cache|heap|file\s*system|gpu|ram|memory|disk|network|bandwidth"
    r"|traffic|storage|cpu))s?(?:들|별)?(?:의|은|는|이|가)?\s*$")
_JOINED = re.compile(r"(?:\s*(?:[,·/&+]|및|와|과|이랑|랑|하고|그리고|(?<![a-z])and(?![a-z]))\s*)+$")
# 이 자원과 사용률을 한 항목이 함께 덮을 때만 답한다는 표시(match) -- 낱말마다 따로 고르면 그 자원 열 옆에 CPU Usage 가 다시 붙는다.
# Marks a group answered only by an item covering it together with the usage word (see match): picked word by word, CPU
# Usage came back beside the resource's own column.
WHOLE_ONLY = "whole"
# 바로 앞 자원의 일부를 말하는 꼴("디스크 캐시", "CPU 스레드") -- 앞 낱말은 나열한 자원이 아니라 꾸밈말이라 그 표를 대신 내지 않는다.
# A part of the resource right before it ("디스크 캐시", "CPU 스레드"): that word qualifies it and is no listed resource, so its
# table is not given instead.
PART_OF = "part"
_PARTS = re.compile(r"파티션|스레드|쓰레드|파일\s*시스템|힙|캐시|스왑|partition|thread|swap|cache|heap|file\s*system")
_RESOURCE_BEFORE = re.compile(r"메모리|디스크|네트워크|씨피유|시피유|cpu|memory|disk|network|gpu")

Attr = Dict[str, str]          # {"key", "name", "unit", "type": "stat"|"prop"}


# 들어온·나간 스왑은 다른 지표다: "스왑인" 을 swapped 와 같은 말로 두었더니 Swapped (KB) 가 답이고 Swap In Rate 는 맞지 않았다(#1188 Codex).
# 이름과 문장의 두 낱말을 한 낱말(swapin·swapout)로 읽어 방향까지 같을 때만 맞춘다. 영어 "swap in" 은 뒤에 이름이 오면 전치사다("swap in esx08").
# Swap in and swap out are metrics of their own: read as "swapped", 스왑인 answered Swapped (KB) and missed Swap In Rate (Codex,
# #1188). The two words are one (swapin, swapout) in names and sentences alike, so the direction has to agree. An English
# "swap in" before a name is a preposition ("swap in esx08").
_NAME_WAY = re.compile(r"swap[\s-]?(in|out)(?![a-z])")
_SAID_WAY = re.compile(r"(?<![a-z0-9_.-])swap(?:[\s-]?(out)|(in)|[\s-](in)(?=\s*(?:$|[가-힣,?!.)]|(?:rate|trend|usage|graph|chart|history)(?![a-z]))))(?![a-z0-9_])"
                       r"|(?<![가-힣a-z0-9_-])스왑\s?(인|아웃)(?:률|율|량)?(?:은|는|이|을|를|도|의|과|와)?(?![가-힣])")


def _ways(low: str) -> str:
    def one(m: re.Match) -> str:
        return " swapout " if m.group(1) or m.group(4) == "아웃" else " swapin "
    return _SAID_WAY.sub(one, low)


# 영어 활용형은 그 종류의 카탈로그에 없을 때 같은 뜻의 낱말로("ballooning" -> Memory|Balloon). / English forms the catalog spells otherwise.
FORMS: Dict[str, FrozenSet[str]] = {k: frozenset(v) for k, v in {
    "balloon": {"balloon", "ballooned"}, "ballooned": {"balloon", "ballooned"}, "ballooning": {"balloon", "ballooned"},
    "swap": {"swapped", "swap"}, "swapped": {"swapped", "swap"}, "swapping": {"swapped", "swap"},
    "compression": {"compressed", "compression"}, "costop": {"co", "stop"},
}.items()}


def tokens(name: str) -> FrozenSet[str]:
    """화면 이름의 낱말들(소문자). "Server(s)" -> server, s; "Swap In Rate" 는 swapin 도."""
    low = (name or "").lower()
    return frozenset([t for t in re.split(r"[^a-z0-9]+", low) if t] + ["swap" + m.group(1) for m in _NAME_WAY.finditer(low)])


def usable(attr: Attr, security: bool) -> bool:
    """카탈로그에서 후보로 쓸 항목인지."""
    name, key = attr.get("name") or "", (attr.get("key") or "").lower()
    if not name or "whatif" in key or key.startswith(("badge|", "system properties|")):
        return False
    if name.startswith("Configuration|Security|") and not security:
        return False
    return True


def _usage_list(low: str) -> List[Tuple[str, str]]:
    """사용률 낱말마다 그 앞에 나열한 닫힌 목록의 자원과 맞추는 방식(WHOLE_ONLY·PART_OF), 문장 순서로.

    바로 앞 낱말만 읽었더니 "VM CPU, 램, 스토리지 사용률" 의 램이 답에도 안내에도 없었다(#1153 D-1). 쉼표·와·랑·/ 는 항목을 가른다. 빈칸으로만
    이어진 것은 뜻이 둘이다: 두 낱말이면 앞이 꾸밈말("디스크 캐시", "지피유 메모리"), 셋부터는 나열("CPU 메모리 스왑").
    The closed list's resources listed before each usage word, with how to match them, in sentence order. Only the word right
    before it was read, so the 램 of "VM CPU, 램, 스토리지 사용률" was neither answered nor mentioned (#1153 D-1). A comma, 와,
    랑 or / parts the items. Blanks alone mean two things: with two words the first qualifies the second ("디스크 캐시"), three
    or more are a list ("CPU 메모리 스왑")."""
    out: List[Tuple[str, str]] = []
    for usage in _USAGE_WORD.finditer(low):
        left, items = low[:usage.start()], [[]]
        while True:
            m = _RESOURCE_END.search(left)
            if m is None:
                break
            items[0].insert(0, re.sub(r"\s+", " ", m.group(1)))
            left = left[:m.start()]
            joined = _JOINED.search(left)
            if joined is not None:
                left = left[:joined.start()]
                items.insert(0, [])
            elif not left[-1:].isspace():
                break
        items = [words for words in items if words]
        for words in items:
            part = (len(items) == 1 and len(words) == 2 and _PARTS.fullmatch(words[1])
                    and _RESOURCE_BEFORE.fullmatch(words[0]))
            for word in words[-1:] if len(words) == 2 else words:
                if word in USAGE_RESOURCES:
                    out.append((word, PART_OF if part else WHOLE_ONLY))
    return out


def query_groups(request: str, vocabulary: FrozenSet[str],
                 strip: Sequence[str] = ()) -> List[Tuple[str, FrozenSet[str], bool]]:
    """질문 -> [(원래 낱말, 맞출 낱말들, 강한가)].

    Args:
        request: 질문 원문.
        vocabulary: 그 종류 카탈로그의 모든 낱말. 영어 낱말은 여기 있을 때만 조건.
        strip: 미리 지울 말(종류 낱말 등).
    """
    low = _ways((request or "").lower())            # 이름을 지우기 전에: "swap in esx08" 의 in / before the name goes
    # 띄어 쓴 "업 타임" 은 낱말표의 키가 아니라 여기서 "업타임" 으로 읽는다: 키로 두면 부분 문자열이라 "작업 타임아웃" 안에서도 맞아
    # "호스트 작업 타임아웃 보여줘" 가 전체 업타임 표였다(#1192 QA U-3). "타임아웃" 은 업타임이 아니다.
    # The spaced "업 타임" is read here, not as a table key: a key matches as a substring, inside "작업 타임아웃" too, and
    # "호스트 작업 타임아웃 보여줘" was the whole uptime table (#1192 QA U-3). "타임아웃" is no uptime.
    low = re.sub(r"(?<![가-힣])업\s타임", "업타임", re.sub(r"타임\s?아웃", " ", low))
    for s in sorted(strip, key=len, reverse=True):
        low = low.replace(s.lower(), " ")
    groups: List[Tuple[str, FrozenSet[str], bool]] = []
    resources = _usage_list(low)
    for table, strong in ((SYNONYMS, True), (WEAK, False)):
        for word in sorted(table, key=len, reverse=True):
            if word in low:
                groups.append((word, table[word], strong))
                low = low.replace(word, " ")
    def known(word: str) -> bool:
        return word in STOP or word in vocabulary or ABBREV.get(word) in vocabulary or bool(FORMS.get(word, frozenset()) & vocabulary)

    for m in re.finditer(r"[a-z][a-z0-9]+", low):
        word = m.group()
        if word not in STOP and word in vocabulary:
            groups.append((word, frozenset({word}), True))
        elif word in ("swapin", "swapout"):
            groups.append((word, frozenset({word}), True))      # 없으면 없다고 한다: 방향 없는 스왑으로 바꾸지 않는다 / not found rather than plain swap
        elif FORMS.get(word, frozenset()) & vocabulary:
            groups.append((word, FORMS[word], True))
        elif ABBREV.get(word) in vocabulary:
            # 약어는 옆 낱말을 다 알 때만 편다 -- "net errors"·"net|droppedPct"·"mem|swapused_average" 에서 모르는 낱말을 버리고 net·mem 만
            # 남겨 Usage Rate·Memory Usage 로 답했다(#1068 QA 2회차 1번, main 은 no_metric). 같은 덩어리(공백 사이)의 영어 낱말과
            # 바로 다음 덩어리의 첫 영어 낱말을 본다: "net.usage"·"mem contention"·"net usage 추이" 는 그대로 편다.
            # An abbreviation is spelled out only beside words the catalog knows: with "net errors", "net|droppedPct" or
            # "mem|swapused_average" the unknown word was dropped and net / mem alone answered Usage Rate / Memory Usage
            # (QA r2 item 1; main stops). The English words of its own chunk and the first one of the next chunk are read.
            start = low.rfind(" ", 0, m.start()) + 1
            stop = low.find(" ", m.end())
            stop = len(low) if stop < 0 else stop
            beside = [w for w in re.findall(r"[a-z][a-z0-9]+", low[start:stop]) if w != word]
            ahead = re.match(r"\s+([a-z][a-z0-9]+)", low[stop:])
            if ahead:
                beside.append(ahead.group(1))
            if all(known(w) for w in beside):
                groups.append((word, frozenset({ABBREV[word]}), True))
    # 카탈로그에 있는 영어 낱말은 위에서 이미 읽었다. 맨 뒤에 더하므로 같은 뜻의 낱말이 있으면("네트워크 대역폭") 아래 중복 제거에서 빠진다.
    # An English word the catalog has was read above. Added last, so beside a word meaning the same ("네트워크 대역폭") it
    # drops out in the de-duplication below.
    for word, how in resources:
        if word not in vocabulary:
            groups.append((word, USAGE_RESOURCES[word], how))
    if any(g[2] in (WHOLE_ONLY, PART_OF) for g in groups):
        # 영어 usage 는 그 낱말만 뜻해 "guest filesystem usage" 가 Guest File System|Utilization 을 덮지 못했다 -- 사용률과 같은 뜻으로.
        # English "usage" meant that word alone, so "guest filesystem usage" missed Guest File System|Utilization: as 사용률.
        groups = [(w, SYNONYMS["사용률"], st) if w in ("usage", "utilization") else (w, g, st) for w, g, st in groups]
    seen, out = set(), []
    for g in groups:
        if g[1] not in seen:
            seen.add(g[1])
            out.append(g)
    return out


def _covers(attr: Attr, group) -> bool:
    return bool(tokens(attr["name"]) & group[1])


def _rank(attr: Attr, strong, weak):
    """많이 덮을수록, 약한 낱말도 맞을수록, 사용 중단(DEP) 아닐수록, 마지막
    마디가 짧을수록("Hardware|Model" 이 "CPU|CPU Model" 보다), 이름 전체가
    짧을수록(더 일반적인 항목) 앞."""
    return (sum(_covers(attr, g) for g in strong),
            sum(_covers(attr, g) for g in weak),
            "(DEP)" not in attr["name"],
            -len(tokens(attr["name"].split("|")[-1])),
            -len(tokens(attr["name"])))


def ranked(attrs: Sequence[Attr], groups) -> List[Attr]:
    """강한 낱말을 모두 덮는 항목, 나은 순. 값이 비어 있으면 다음 것을 쓰려고
    순위 목록으로 준다(호스트 "NTP Servers" 는 비고 "NTP Server(s)" 에 값이 있었다)."""
    strong = [g for g in groups if g[2]]
    weak = [g for g in groups if not g[2]]
    whole = [a for a in attrs if strong and all(_covers(a, g) for g in strong)]
    return sorted(whole, key=lambda a: _rank(a, strong, weak), reverse=True)


def match(attrs: Sequence[Attr], groups: Sequence[Tuple[str, FrozenSet[str], bool]]
          ) -> Tuple[List[Attr], Optional[str]]:
    """질문 낱말을 덮는 항목들. ([항목], None) 또는 ([], 못 맞춘 낱말), 나열한 자원 일부만 맞았으면 ([항목], 못 맞춘 낱말).

    강한 낱말이 하나도 없으면 ([], "") -- 값을 묻는 질문이 아니다(목록 질문).
    """
    strong = [g for g in groups if g[2]]
    weak = [g for g in groups if not g[2]]
    if not strong:
        return [], ""
    covers = _covers

    def rank(attr, wanted):
        return _rank(attr, wanted, weak)
    whole = ranked(attrs, groups)
    if whole:
        return [whole[0]], None
    alone = [g for g in strong if g[2] in (WHOLE_ONLY, PART_OF)]
    if alone:
        # 자원을 나열한 문장("CPU, 메모리, 스토리지 사용률")은 자원마다 "그 자원 + 사용률" 로 맞춘다: 못 맞춘 하나가 나머지 표까지 거절하게
        # 했다(#1153 재QA N-1). 나머지는 main 이 고르던 그대로이고, 그 가운데 사용률 항목을 가진 자원이 있을 때만이다.
        # A sentence listing resources is matched resource by resource, each with the usage word: one without an item had the
        # others' table refused too (#1153 re-QA N-1). The rest is picked as on main, only when one of them has a usage item.
        usage = [g for g in strong if g[1] & SYNONYMS["사용률"]]
        # 나열의 "스왑" 은 낱말표(SYNONYMS)와 자원 목록 두 곳에서 묶음이 된다. 한쪽이 항목을 고르면 찾은 것이고("Swap Used" 옆에 "'스왑' 찾지
        # 못했습니다" 였다, #1188 QA 2회차), 어느 쪽도 없으면 그 낱말만 못 찾은 것이다 -- 나머지 자원의 표는 그대로 낸다.
        # A listed 스왑 makes two groups, one from the word table and one from the resource list. Found by either it is found; by
        # neither only that word is missing and the other resources' table stands.
        twice = {g[0] for g in alone}
        rest = [g for g in strong if g not in alone and not (g[0] in twice and not any(covers(a, g) for a in attrs))]
        listed = [g for g in rest if g not in usage]
        own = [(g[0], ranked(attrs, [g] + usage)) for g in alone]
        missing = "·".join(word for word, items in own if not items)
        if any(g[2] == PART_OF for g in alone):
            return [], missing or alone[0][0]
        if listed and not any(ranked(attrs, [g] + usage) for g in listed):
            return [], missing or listed[0][0]          # not the one an item does measure
        picked, unread = match(attrs, rest + weak) if listed else ([], None)
        if listed and not picked:
            return [], unread
        for _word, items in own:
            if items and items[0] not in picked:
                picked.append(items[0])
        for g in rest:
            # 열 셋의 상한에 밀린 것도 못 찾은 것이 아니다. / One the three-column limit pushed out was found too.
            if g[0] in twice and not any(covers(a, g) for a in picked):
                picked.append(max((a for a in attrs if covers(a, g)), key=lambda a, g=g: rank(a, [g])))
        found = {g[0] for g in rest if g[0] in twice}
        return picked, "·".join(w for w in missing.split("·") if w not in found) or None
    picked: List[Attr] = []
    for g in strong:
        cand = [a for a in attrs if covers(a, g)]
        if not cand:
            return [], g[0]
        best = max(cand, key=lambda a: rank(a, strong))
        if best not in picked:
            picked.append(best)
    return picked[:3], None
