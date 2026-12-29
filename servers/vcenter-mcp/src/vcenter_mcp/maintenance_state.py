"""Is this one host in maintenance mode: "esx08 유지보수 모드야?" (2026-12-24).

The mode was read as a filter over every host and the name was dropped, so the answer was "전체 4대 중 0대가 해당합니다". An allow-list of the
whole sentence (docs/KOREAN-PHRASING-CHECKLIST.md): one name, the mode, and a word that asks. "유지보수 모드인 호스트 있어?" has no name and stays
the filter; "들어가도 돼?" is the vSAN pre-check's; "바꿔줘" is an order; "였어?" and a period are not the state now.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

from .host_ip import host_shaped

_V4 = r"(?<![a-z0-9_.:/-])(?:\d{1,3}\.){3}\d{1,3}(?![a-z0-9_:/~-]|\.\w)"
_NAME = rf"(?P<who>(?<![\w.-])(?=[a-z0-9_.-]*[a-z])(?=[a-z0-9_.-]*[\d_.-])[a-z0-9][a-z0-9_.-]*[a-z0-9]|{_V4})"
_MODE = r"(?:유지\s*(?:보수|관리)|메인터넌스|maintenance)\s*(?:모드|mode)?"
_TELL = r"(?:좀\s*)?(?:(?:알려|보여)\s*(?:줘요?|주세요|줄래요?)|확인\s*(?:해\s*(?:줘요?|주세요))?)"
_ASKS = (rf"(?:(?:중|상태)?\s*(?:이?(?:야|에요|예요|지요?|죠|니|냐)|인가요?|입니까|일까요?|맞(?:아|나|지|나요|아요)|인지(?:\s*{_TELL})?)"
         rf"|(?:이|가)?\s*(?:아니(?:야|지|에요|죠|니|냐|가요)|아닌(?:가요?|지))|(?:상태|여부)(?:\s*(?:은|는|을|를|가|이))?(?:\s*(?:{_TELL}|뭐야|어때|어떻게\s*돼))?"
         rf"|(?:에|로)?\s*(?:들어가|켜져|걸려|진입해|진입돼)\s*있(?:어요?|나요?|는지(?:\s*{_TELL})?|지|습니까))")
_ASKED = tuple(re.compile(rx + r"\s*[?.!~]*\s*", re.I) for rx in (
    rf"(?:(?:esxi?\s*)?호스트\s*)?{_NAME}(?:\s*(?:의\s*)?(?:esxi?\s*)?(?:호스트|서버)(?:\s*들)?)?(?:\s*(?:은|는|이|가|의))?(?:\s*(?:지금|현재))?\s*{_MODE}\s*{_ASKS}",
    rf"(?:(?:esxi?\s*)?호스트\s*)?{_NAME}(?:\s*(?:의\s*)?(?:esxi?\s*)?(?:호스트|서버)(?:\s*들)?)?(?:\s*(?:은|는|이|가|의))?(?:\s*(?:지금|현재))?\s*{_MODE}\s*(?:을|를)?\s*{_TELL}",
    # "해제됐어?", "풀렸어?" ask what it is in now; "esx08 유지보수 모드" alone does as well.
    rf"(?:(?:esxi?\s*)?호스트\s*)?{_NAME}(?:\s*(?:의\s*)?(?:esxi?\s*)?(?:호스트|서버)(?:\s*들)?)?(?:\s*(?:은|는|이|가|의))?(?:\s*(?:지금|현재|이제))?\s*{_MODE}"
    rf"(?:\s*(?:은|는|이|가|에서|를|을)?\s*(?:다\s*)?(?:해제|종료)?\s*(?:됐|되었|풀렸|끝났|나왔|빠졌|빠져나왔)(?:어요?|나요?|지|는지(?:\s*{_TELL})?|습니까))?",
    rf"is\s+(?:the\s+)?(?:host\s+)?{_NAME}\s+(?:currently\s+)?in\s+maintenance(?:\s+mode)?(?:\s+now)?",
))
_POINTED = re.compile(r"(?<![가-힣])(?:(?:이|그|해당)\s*)?(?:esxi?\s*)?(?:호스트|서버)\s*(?:은|는|이|가|의)?(?=\s)", re.I)


def asked(request: str, name: str = "") -> str:
    """The host's name the whole sentence asks it of, or "". `name`: nothing, that name, or the one name where the sentence has none
    ("유지보수 모드야?", "이 호스트 유지보수 모드야?" with name=esx08)."""
    text, sent = (request or "").strip(), (name or "").strip()
    if not text or len(text) > 200 or len(sent) > 100:
        return ""
    for tried in (text, f"{sent} {_POINTED.sub('', text, count=1).strip()}" if sent and re.fullmatch(_NAME, sent, re.I) else ""):
        m = next((found for rx in _ASKED if (found := rx.fullmatch(tried))), None) if tried else None
        if m:
            who = m.group("who")
            same = not sent or sent.lower() in (who.lower(), text.lower()) or sent.lower().split(".")[0] == who.lower().split(".")[0]
            return who if same else ""
    return ""


def said_a_host(request: str, who: str) -> bool:
    """Whether the sentence can only mean a host by `who`: esx08, or the word in front ("호스트 ks-node-7", "host ks-node-7"). After it -- "rainbow-
    cluster 호스트", "ks-m01 호스트", "vsphere8 호스트" -- the name is as often what the hosts are of (QA of f5ee8d11)."""
    return bool(host_shaped(who) or re.search(rf"(?:호스트|(?<![a-z])host)\s*{re.escape(who)}(?![a-z0-9_-])", request or "", re.I))


def named(rows: Iterable[Dict[str, Any]], who: str) -> List[Dict[str, Any]]:
    """The hosts by that name, whole or its first label."""
    want = who.lower()
    listed = [r for r in rows if r.get("name")]
    return [r for r in listed if str(r["name"]).lower() == want] or [r for r in listed if "." not in want and str(r["name"]).lower().split(".")[0] == want]


# "나머지 보여줘" after it.
NO_MORE = "이어서 보여줄 내용이 없습니다 — 그 호스트의 상태는 앞의 것이 전부입니다."
