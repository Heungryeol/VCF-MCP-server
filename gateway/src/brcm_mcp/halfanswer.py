"""Two lists or two rankings asked in one sentence, one of them answered: a line that says which, and that the other is to be asked by itself.

"CPU 높은 VM 이랑 메모리 높은 VM 알려줘" got the memory ranking and "호스트 목록이랑 데이터스토어 목록 보여줘" the hosts, with no word on the other half
(158 sweep, 12-29). No product reads two questions in one, so what is missing is said, not looked up.

Only where both are certain, else nothing is added: the whole sentence is two asks of one form (`_LISTS`, `_RANKS`, `_EACH`), and the answer has
one of the two in it and not a word of the other. "VM 이랑 호스트 목록" may be one table of both, "메모리 많이 쓰는 VM 이랑 호스트" the VMs with their
hosts, "CPU 랑 메모리 높은 VM" those with both high: not read.

BRCM_HALF_ANSWER=off: no line.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

from . import envswitch, rowpick

_KIND = {"vm": r"(?:vms?|가상\s*머신)", "host": r"(?:(?:esxi?\s*)?호스트)", "datastore": r"(?:데이터\s*스토어)", "cluster": r"(?:클러스터)", "network": r"(?:네트워크)"}
_METRIC = {"CPU": r"(?:v?cpu|씨피유)", "메모리": r"(?:메모리|memory)", "디스크": r"(?:디스크|disk)", "네트워크": r"(?:네트워크|network)"}
# The words that show an answer has something of a metric or a kind in it, a column's head included.
_IN_ANSWER = {**_METRIC, "메모리": r"메모리|mem(?![a-z])|memory", "vm": r"(?<![a-z])vms?(?![a-z])|virtual\s*machine|가상\s*머신", "host": r"호스트|(?<![a-z])hosts?(?![a-z])", "datastore": r"데이터\s*스토어|datastore",
              "cluster": r"클러스터|cluster", "network": r"네트워크|network"}
_AND = r"\s*(?:이랑|랑|하고|과|와|그리고)\s+"
_TELL = r"(?:\s*(?:을|를|도)?\s*(?:좀\s*)?(?:알려|보여)\s*(?:줘요?|주세요|줄래요?))?\s*[?.!~]*\s*"
_ANY_KIND, _ANY_METRIC = "|".join(_KIND.values()), "|".join(_METRIC.values())
_LISTS = re.compile(rf"\s*(?P<a>(?:{_ANY_KIND})\s*(?:목록|리스트)){_AND}(?P<b>(?:{_ANY_KIND})\s*(?:목록|리스트)){_TELL}", re.I)
_HIGH = r"\s*(?:사용\s*(?:률|량)\s*)?(?:이|가|을|를)?\s*(?:(?:가장|제일)\s*)?(?:높은|많은|많이\s*(?:쓰는|사용하는))\s*"
_TOP = r"(?:\s*(?:상위\s*)?\d{1,2}\s*(?:개|대)씩?)?"
_RANKS = re.compile(rf"\s*(?P<a>(?:{_ANY_METRIC}){_HIGH}(?P<ka>{_KIND['vm']}|{_KIND['host']}){_TOP}){_AND}(?P<b>(?:{_ANY_METRIC}){_HIGH}(?P<kb>{_KIND['vm']}|{_KIND['host']}){_TOP}){_TELL}", re.I)
_EACH = re.compile(rf"\s*(?P<a>(?:{_ANY_METRIC})(?:\s*사용\s*(?:률|량))?){_AND}(?P<b>(?:{_ANY_METRIC})(?:\s*사용\s*(?:률|량))?)(?P<of>(?:이|가)?\s*(?:높은|많은)\s*(?:{_KIND['vm']}|{_KIND['host']}))\s*(?:상위\s*)?\d{{1,2}}\s*(?:개|대)씩{_TELL}", re.I)
_RANKED = re.compile(r"상위\s*\d+\s*(?:개|대)")


def enabled() -> bool:
    return envswitch.on("BRCM_HALF_ANSWER")


def _of(words: str, among) -> str:
    return next((k for k, rx in among.items() if re.match(rx, words.strip(), re.I)), "")


def asked(request: str) -> Optional[Tuple[Tuple[str, str], Tuple[str, str], bool]]:
    """((what, its words), (what, its words), is it a ranking) of the two asks, or None."""
    text = " ".join((request or "").split())
    if not text or len(text) > 100:
        return None
    m = _LISTS.fullmatch(text)
    among, of = (_KIND, "") if m else (_METRIC, "")
    if m is None:
        m = _RANKS.fullmatch(text)
        if m and _of(m.group("ka"), _KIND) != _of(m.group("kb"), _KIND):
            return None
    if m is None:
        m = _EACH.fullmatch(text)
        of = re.sub(r"^(?:이|가)", "", m.group("of")).rstrip() if m else ""
    if m is None:
        return None
    a, b = ((_of(m.group(k), among), m.group(k).strip() + (f" {of.strip()}" if of else "")) for k in ("a", "b"))
    return None if not a[0] or not b[0] or a[0] == b[0] else (a, b, among is _METRIC)


def line(request: str, payload: Any) -> Tuple[str, str]:
    """(the line for `payload`, the same said shorter), ("", "") where it is not certain that one of the two is missing from it -- and where vCenter
    has said it itself, in the same words (its asked_plainly.py)."""
    two = asked(request) if enabled() and isinstance(payload, dict) and not payload.get("error") and not payload.get("redirect") else None
    if two is None or any("만 답했습니다" in str(payload.get(k) or "")[:400] for k in ("reply", "suggested_reply", "headline")):
        return "", ""
    a, b, ranked = two
    said = json.dumps({k: payload.get(k) for k in ("reply", "suggested_reply", "headline", "data", "table")}, ensure_ascii=False)
    has = [bool(re.search(_IN_ANSWER[x[0]], said, re.I)) for x in (a, b)]
    rows = rowpick.read(payload)
    if ranked:
        first = next((str(payload[k]) for k in ("headline", "reply", "suggested_reply") if isinstance(payload.get(k), str)), "").split("\n", 1)[0]
        if has[0] == has[1] or rows is None or not _RANKED.search(first):
            return "", ""
        given = a if has[0] else b
    else:
        given = next((x for x in (a, b) if rows is not None and x[0] == rows.kind), None)
        if given is None or has[1 if given is a else 0]:
            return "", ""
    other = b if given is a else a
    short = f"'{given[1]}' 만 답했습니다."
    return f"{short} '{other[1]}' 은(는) 따로 물어 주세요.", short
