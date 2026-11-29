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
    것이 조건이 되지 않게).
  - "상태·설정·정보" 같은 약한 낱말은 맞으면 가점, 없어도 된다. 나머지(강한
    낱말)는 모두 맞아야 한다. 한 항목이 다 못 덮으면 낱말마다 가장 나은 항목을
    고르고, 그래도 빈 낱말이 있으면 "모른다" 로 돌려준다(지어내지 않는다).
"""
from __future__ import annotations

import re
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

# 한국어(와 몇몇 영어 약어) -> 카탈로그 화면 이름의 낱말들. 긴 것부터 본다.
SYNONYMS: Dict[str, FrozenSet[str]] = {k: frozenset(v) for k, v in {
    "가동 시간": {"uptime"}, "가동시간": {"uptime"}, "업타임": {"uptime"},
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
}.items()}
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

Attr = Dict[str, str]          # {"key", "name", "unit", "type": "stat"|"prop"}


def tokens(name: str) -> FrozenSet[str]:
    """화면 이름의 낱말들(소문자). "Server(s)" -> server, s."""
    return frozenset(t for t in re.split(r"[^a-z0-9]+", (name or "").lower()) if t)


def usable(attr: Attr, security: bool) -> bool:
    """카탈로그에서 후보로 쓸 항목인지."""
    name, key = attr.get("name") or "", (attr.get("key") or "").lower()
    if not name or "whatif" in key or key.startswith(("badge|", "system properties|")):
        return False
    if name.startswith("Configuration|Security|") and not security:
        return False
    return True


def query_groups(request: str, vocabulary: FrozenSet[str],
                 strip: Sequence[str] = ()) -> List[Tuple[str, FrozenSet[str], bool]]:
    """질문 -> [(원래 낱말, 맞출 낱말들, 강한가)].

    Args:
        request: 질문 원문.
        vocabulary: 그 종류 카탈로그의 모든 낱말. 영어 낱말은 여기 있을 때만 조건.
        strip: 미리 지울 말(종류 낱말 등).
    """
    low = (request or "").lower()
    for s in sorted(strip, key=len, reverse=True):
        low = low.replace(s.lower(), " ")
    groups: List[Tuple[str, FrozenSet[str], bool]] = []
    for table, strong in ((SYNONYMS, True), (WEAK, False)):
        for word in sorted(table, key=len, reverse=True):
            if word in low:
                groups.append((word, table[word], strong))
                low = low.replace(word, " ")
    for word in re.findall(r"[a-z][a-z0-9]+", low):
        if word not in STOP and word in vocabulary:
            groups.append((word, frozenset({word}), True))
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
    """질문 낱말을 덮는 항목들. ([항목], None) 또는 ([], 못 맞춘 낱말).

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
    picked: List[Attr] = []
    for g in strong:
        cand = [a for a in attrs if covers(a, g)]
        if not cand:
            return [], g[0]
        best = max(cand, key=lambda a: rank(a, strong))
        if best not in picked:
            picked.append(best)
    return picked[:3], None
