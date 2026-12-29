"""How much room one named datastore has: "sc-nfs01-ds 데이터스토어 여유 공간은?", "<ds> 용량", "free space on <ds>".

The word "데이터스토어" beside a name sent these to the sweep of the VMs on it -- 32 VMs and no word of the room (admin, 12-23). The answer
that has a datastore's capacity, used and free is ToolService._datastore_space_users'; this module only tells which sentences ask for it.

An allow-list: the sentence is a name and words known here and nothing more. A trend, a forecast, a threshold, a reason, a remedy, a
negation, a second name or any word not listed leaves it to the route it had. The name may be anything, since the caller takes it only
when the inventory has a datastore of that very name.
"""
from __future__ import annotations

import re
import unicodedata

# Not the tail of a name: "vsanDatastore", vSAN's own default, is one word.
_KIND = r"(?:데이터\s*스토어|(?<![A-Za-z0-9_.-])datastore)"
_AMOUNT = (r"(?:(?:현재|지금|전체|총|남은|남아\s*있는|잔여|여유|빈|가용|사용\s*가능한?|사용\s*중인|사용된|디스크|저장|스토리지)\s*)*"
           r"(?:공간|용량|사용률|사용량|여유율|free\s*space|used\s*space|capacity|usage|utili[sz]ation)|여유")
_LEFT = r"(?:얼마나|몇\s*(?:GB|TB|기가|테라))\s*(?:정도\s*)?남(?:았어|았나요|았습니까|아\s*있어|아\s*있나요)"
# "충분해?", "부족해?": answered with the figures; whether that is enough is not for this answer to say.
_ENOUGH = r"(?:충분|부족|넉넉)(?:해|한가요?|합니까|하나요|할까요?|하지\s*않(?:아|나요))"
_ASKING = (rf"(?:{_LEFT}|{_ENOUGH}|"
           r"얼마나?(?:\s*(?:야|예요|에요|인가요|입니까|돼|되나요|됩니까|남았어|남았나요|남았습니까|있어|있나요))?"
           r"|몇\s*(?:GB|TB|기가|테라|%|퍼센트|프로)(?:\s*(?:야|예요|인가요|남았어|남았나요|있어))?|어때|어떻게\s*(?:돼|되나요)|어느\s*정도(?:야|예요)?"
           r"|있어|있나요|남았어|남았나요|궁금해|(?:좀\s*)?(?:알려|보여|확인해|조회해)\s*(?:줘|주세요|줄래|주실래요|주시겠어요)|확인|조회)")
_ROOM = (rf"(?:{_AMOUNT})(?:\s*(?:과|와|이랑|랑|하고|및|,|&|and)\s*(?:{_AMOUNT}))*\s*(?:은|는|이|가|을|를|도)?(?:\s*(?:정보|현황|상태)(?:은|는|을|를)?)?(?:\s*{_ASKING})?")
_BEFORE = r"(?:(?:지금|현재)\s+)?(?:(?:vCenter|vSphere|VMware)(?:\s*(?:에서|의))?\s+)?"
_NAME = r"(?P<name>\S(?:.*?\S)?)"
_KOREAN = re.compile(rf"{_BEFORE}(?:{_KIND}\s+)?{_NAME}\s*(?:의|에|은|는)?\s*(?:{_KIND}\s*(?:의|에|은|는)?\s*)?(?:(?:지금|현재)\s+)?"
                     rf"(?:{_ROOM}|{_LEFT})\s*[?.!~]*", re.I)
_ENGLISH = re.compile(rf"(?:(?:show(?:\s+me)?|what\s+is|what's|how\s+much|check)\s+)?(?:the\s+)?(?:free\s*space|used\s*space|capacity|usage|utili[sz]ation|space)"
                      rf"(?:\s+(?:is|does))?(?:\s+(?:left|free|available))?\s+(?:of|on|in|for)\s+(?:the\s+)?(?:{_KIND}\s+)?{_NAME}(?:\s+{_KIND})?\s*[?.!]*", re.I)
# "이 VM 디스크 사용률", "그 호스트 용량": another route's, and not worth reading the inventory for.
_POINTED_AT = re.compile(r"(?:이|그|저|해당|this|that)\s*(?:VMs?|가상\s*머신|호스트|클러스터|네트워크|장비|서버|hosts?|cluster|network)(?![a-z])", re.I)
_ONLY_KIND = re.compile(rf"{_KIND}(?:들|s)?", re.I)


def named(request: str, name: str = "") -> str:
    """The name whose room the sentence asks, "" for any other sentence.

    Args:
        request: The sentence as typed.
        name: The name the model passed; it is the sentence's when the sentence has none ("여유 공간은?", name="sc-nfs01-ds").

    Returns:
        A name that may or may not be a datastore's: the inventory says.
    """
    text = unicodedata.normalize("NFKC", request or "").strip()
    name = (name or "").strip()
    if not text:
        return ""
    if re.fullmatch(rf"{_BEFORE}(?:{_KIND}\s*(?:의|에|은|는)?\s*)?(?:{_ROOM})\s*[?.!~]*", text, re.I):
        return name                                        # the sentence names none; one that does is about the one it names
    found = _ENGLISH.fullmatch(text) or _KOREAN.fullmatch(text)
    said = found.group("name") if found else ""
    return "" if _ONLY_KIND.fullmatch(said) or _POINTED_AT.match(said) else said


def says_datastore(request: str) -> bool:
    """Whether the sentence calls it a datastore itself."""
    return bool(re.search(_KIND, request or "", re.I))
