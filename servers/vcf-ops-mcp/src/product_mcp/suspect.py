"""느려짐 질문의 의심 층 -- "네트워크 문제로 느려진 것 같아", "데이터스토어 레이턴시 때문인 것 같아" (관리자, 2026-10-30).
The suspected layer of a slowdown question -- "slow because of the network, I think" (admin, 2026-10-30).

운영자는 짐작을 붙여 묻는다. 그러면 전체 지표를 똑같이 분석하되 **그 층의 결과를 먼저** 보이고, 그 층에 변화가 없으면
"그 층은 평소 범위" 라고 말한 뒤 최근 7일 그 층의 추이 그래프를 보이고, 다른 층의 변화는 "그 밖의 변화" 로 뒤에 붙인다.
"VM 에 문제가 있는 것 같아" 처럼 시점도 층도 없는 짐작은 되묻지 않고 30일 변화점 탐색으로 간다.
Operators ask with a hunch. The whole metric set is analysed as before, but that layer's findings come first; with no
change there, say so, show that layer's last-7-day chart, and list the other layers' changes after. A hunch with no
time and no layer ("something is wrong with the VM") goes straight to the 30-day onset search instead of asking back.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

# 층 -> (한국어 이름, statKey 접두어들). / layer -> (Korean name, statKey families).
LAYERS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "net": ("네트워크", ("net",)),
    "disk": ("디스크·데이터스토어", ("virtualDisk", "datastore")),
    "cpu": ("CPU", ("cpu",)),
    "mem": ("메모리", ("mem",)),
}
# 영문 낱말은 이름 조각이 아니어야 한다: "tx-01", "nic-test", "already", "swap-01" 이 층으로 읽혔다(QA F6).
# English words as whole words: "tx-01", "nic-test", "already", "swap-01" read as layers (QA F6).
_W = r"(?<![A-Za-z0-9_-])(?:%s)(?![A-Za-z0-9_-])"
_LAYER_WORDS = [
    ("net", re.compile(r"네트워크|네트웍|패킷|드롭|대역폭|" + _W % "nic|network|rx|tx", re.I)),
    ("disk", re.compile(r"데이터스토어|디스크|레이턴시|스토리지|읽기\s*지연|쓰기\s*지연|" + _W % "datastore|disk|latency|storage|iops|vsan", re.I)),
    ("cpu", re.compile(r"씨피유|프로세서|" + _W % "cpu|ready|co-?stop", re.I)),
    ("mem", re.compile(r"메모리|스왑|벌룬|" + _W % "memory|swap|balloon(?:ing)?", re.I)),
]
# 짐작 꼴: "문제가 있는 것 같아", "이상한 것 같아", "영향 간 것 같아", "때문인 것 같아". "… 보여줘" 와 "문제가 있어?" 는
# 짐작이 아니라 목록·상태 질문이다(QA F1: "이상 알림 보여줘", "esx11 에 문제가 있어?" 가 변화점 탐색이 됐다).
# The hunch shapes. "… 보여줘" and "문제가 있어?" are list/state questions, not hunches (QA F1).
_HUNCH = re.compile(r"(?:문제|이상|영향|때문|탓|원인인)[^.?!\n]{0,10}(?:같아|같은데|같습니다|같아요|같네|싶어|싶은데|느껴)"
                    r"|이상해(?:요)?|이상하다|seems?\s+(?:slow|off|wrong)|something\s+(?:is\s+)?wrong", re.I)
# 다른 출처의 짐작은 그쪽이 답한다: 알림·로그·인증서·센서·하드웨어·KB 낱말이 있으면 느려짐 분석이 아니다(QA F1).
# A hunch about another source is that source's: alert, log, certificate, sensor, hardware, KB words (QA F1).
_NOT_HUNCH = re.compile(r"알림|알람|경보|alert|alarm|로그|log|인증서|cert|센서|sensor|하드웨어|hardware|(?<![a-z])kb(?![a-z])|문서|설정|config", re.I)
_NAME_TOKEN = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9][A-Za-z0-9_.\-]{2,}")


def _without_names(text: str) -> str:
    """이름 조각("vsan-ds01", "tx-01")을 지운 문장. / The sentence with object-like tokens blanked."""
    return _NAME_TOKEN.sub(lambda m: " " if re.search(r"[0-9.\-]", m.group(0)) else m.group(0), text or "")


def layer_of(request: str) -> Optional[str]:
    """문장이 짚은 층(없으면 None). 여럿이면 먼저 나온 것. 이름 조각은 보지 않는다.
    The layer the sentence names, the first when several; object names are not read."""
    text = _without_names(request)
    hits = [(m.start(), layer) for layer, pat in _LAYER_WORDS for m in [pat.search(text)] if m]
    return min(hits)[1] if hits else None


def asks_trouble(request: str) -> bool:
    """"VM 에 문제가 있는 것 같아" 꼴인가 -- 느려졌다는 말 없이도 느려짐 분석으로 받는다.
    A hunch that something is wrong, taken as a slowdown question even without the word slow."""
    text = request or ""
    return bool(_HUNCH.search(text)) and not _NOT_HUNCH.search(text)


TREND_WORD = {"net": "네트워크 수신", "disk": "디스크 지연", "cpu": "CPU 사용률", "mem": "메모리 사용률"}
"""그 층의 추이 칩에 쓰는 낱말 -- 지표 사전(tools._detect_stat_key)이 아는 것만(QA F4: "디스크 읽기 지연 추이" 는 처리량으로 갔다).
The word for the layer's trend chip -- one the metric dictionary knows (QA F4)."""


def in_layer(key: str, layer: Optional[str]) -> bool:
    return bool(layer) and key.split("|", 1)[0] in LAYERS[layer][1]


def rate_keys(keys, layer: str):
    """그 층의 추이 그래프에 쓸 키: 같은 단위끼리 첫 묶음(네트워크면 rx/tx, 디스크면 지연 ms), 최대 3개.
    The keys for the layer's trend chart: the first group sharing a unit (rx/tx for net, latency for disk), up to 3."""
    mine = [k for k in keys if in_layer(k[0], layer)]
    if not mine:
        return []
    # 드롭(개)보다 처리량·지연이 먼저 -- 드롭 수만으로는 트래픽이 늘어서인지 알 수 없다(slowchart.groups_for 와 같은 이유).
    # Throughput/latency before drop counts -- the same reason as slowchart.groups_for.
    preferred = [k for k in mine if k[2] != "개"] or mine
    unit = preferred[0][2]
    return [k for k in preferred if k[2] == unit][:3]


# "변화 있음" 판정 줄의 끝말. 그래프가 상한에 안 들어가 칩이 되거나 칩마저 빠진 답에서도 "아래 표와 그래프" 라고 했다(#767 O-36,
# QA Q701-3) -- slowdown._finish 가 그래프 없는 답에서는 TABLE_BELOW 로 바꾼다(더 짧아 상한은 그대로 지켜진다).
# The tail of the "changed" verdict line. It said "the table and the chart below" on an answer whose chart had gone to
# a chip, or whose chips were gone too (#767 O-36): slowdown._finish swaps in TABLE_BELOW when no chart is in the reply
# (shorter, so the cap still holds).
CHART_BELOW = "아래 표와 그래프는 이 층이 먼저."
TABLE_BELOW = "아래 표는 이 층이 먼저."
WEEK_ATTACHED = "최근 7일 추이를 그래프로 붙입니다(last 7 days below)."
WEEK_CHIP = "최근 7일 추이는 '지난 7일 … 추이' 로 볼 수 있습니다(chart did not fit)."


def verdict_lines(layer: str, found_labels: List[str], other_labels: List[str], window: str,
                  blind: bool = False, unread: Sequence[str] = ()) -> Tuple[str, str]:
    """(의심 층 판정 한 줄, 그 밖의 변화 한 줄 또는 ""). / (the layer verdict line, the other-changes line or "").

    blind: 그 층 지표를 하나도 못 읽었다 -- "평소 범위" 라고 말하면 거짓이다(#336 1-2, 규칙 1).
    blind: none of the layer's metrics could be read, so "baseline" would be a lie (#336 1-2, rule 1).
    unread: 그 층에서 못 읽은 지표 이름. 일부만 읽혔는데(IOPS 만) "디스크·데이터스토어 지표는 평소 범위" 라고 했다 --
    물은 레이턴시는 못 읽었다(#391 M9). 판정은 읽은 지표로 한정하고 못 읽은 것을 그 줄에 적는다.
    unread: the layer's metrics that could not be read. With only IOPS read the line said "disk metrics are baseline"
    while the latency asked about was never read (#391 M9); the verdict is scoped to what was read and names the rest."""
    name = LAYERS[layer][0]
    if blind and not found_labels:
        first = (f"의심한 {name} 층(suspected layer): 그 층 지표를 읽지 못함(not read) -- "
                 f"평소 범위라는 뜻이 아님. 읽지 못한 지표는 아래.")
        other = f"그 밖의 변화(other layers): {', '.join(other_labels)}." if other_labels else ""
        return first, other
    # 이름은 꼬리의 "읽지 못함" 줄에 이미 있다 -- 판정 줄에 이름을 다시 적었더니 길어져 그래프가 칩으로
    # 밀려났다(M9 QA M-1). 판정 줄은 몇 개인지와 "판정 밖" 만.
    # The names are already on the "읽지 못함" tail; repeating them here pushed the chart out to a chip
    # (M9 QA M-1), so this line carries only the count and "outside the verdict".
    gap = f" 이 층 {len(unread)}개는 읽지 못해 판정 밖(not read, 아래)." if unread else ""
    if found_labels:
        # 변화 있음 줄에는 붙이지 않는다 -- "평소 범위" 를 말하지 않으니 거짓이 없고, 159 데모 모양(A4)은 상한까지
        # 20자 남짓이라 몇 자만 늘어도 그래프가 칩으로 밀렸다(M9 QA M-1). 못 읽은 것은 꼬리에 있다.
        # Not on the "changed" line: it claims no baseline, and the demo shape sits ~20 characters under the cap,
        # so even a few more pushed the chart to a chip (M9 QA M-1). The unread ones are on the tail.
        first = (f"의심한 {name} 층(suspected layer): 변화 있음 — {', '.join(found_labels)}. "
                 f"{CHART_BELOW}")
    elif unread:
        first = (f"의심한 {name} 층(suspected layer): {window} 읽은 {name} 지표만 변화 없음.{gap} "
                 f"{WEEK_ATTACHED}")
    else:
        first = (f"의심한 {name} 층(suspected layer): {window} 변화 없음 — {name} 지표는 평소 범위. "
                 f"{WEEK_ATTACHED}")
    other = f"그 밖의 변화(other layers): {', '.join(other_labels)}." if other_labels else ""
    return first, other
