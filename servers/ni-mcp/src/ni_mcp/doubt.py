"""Which of the things a sentence names it asks to leave out, for the ways of asking that service.py does not take out exactly.

Every thing named (a host, a topic, a severity) used to be a filter unless it was recognised as left out, so each unread way of leaving
out gave the opposite list ("problems not on esx08"). Then every "no" in the sentence took every filter away, and "esx08 해결 안 된 문제" lost
its host. What decides is where the "no" stands, not which word it is:

- a word whose only work is leaving out (말고, 빼고, 제외, 숨기고; except, without, hide) is about the thing nearest to it;
- a plain "no" (없는, 안 …, 않은, 아닌; not, no) is about a thing only when it is joined to it: "esx08에 없는", "db-01 과 안 한", "not on esx08".
  Anywhere else it belongs to a predicate and describes the problem: "해결 안 된", "안 맞는", "알 수 없는", "not responding".
"""
from __future__ import annotations

import re
from typing import List, Sequence, Set, Tuple

Span = Tuple[int, int]

# Known is not unwanted: "BGP 문제는 알겠고 원인이 뭐야?". With "다른" behind it, or nothing asked behind it, it is.
KNOWN = r"(?:됐(?:고|으니까?)|알(?:고\s*있(?:고|으니까?)|겠고)|봤(?:고|으니까?))"
OTHERS_AHEAD = r"(?=.*(?:다른|나머지|딴|말고))"

_LEAVE_KO = re.compile(
    r"말(?:고|구)|빼(?![앗곡])|뺴|뺀|뺄|뺐|제외|이외|외(?:에(?:는|도)?|의)(?![가-힣])|(?<![가-힣])외(?=\s)|밖(?:의|에)(?!\s*(?:없|안))|거르|거른|걸러|숨기|숨긴|숨겨(?!진|져)|감추|감춘|감춰"
    r"|가리고|가린|가려(?!진|져)|무시(?:하|해|한)|생략(?!된)|건너뛰|건너뛴|치우고|치워|지우고|지워(?!진|져)|버리고|떼고|떼어|덜고|잘라|지\s*마(?:세요|라|요)?(?![가-힣])"
    rf"|안\s*(?:보이|나오|나타나|뜨)(?:게|도록)|{KNOWN}\s*(?:문제|통신)?\s*(?:(?:보여|알려|확인해|조회해)\s*\S*)?\s*[.?!~]*\s*$")
# "해외 지점", "국외": places.
_ABROAD = re.compile(r"[해야교국]외(?:에|의)")

_THING_WORD = r"(?:한|인|된|의)?\s*(?:문제|이슈|이벤트|알림|알람|거|것|건|게|호스트|서버|장비|VM|쪽)?(?:들)?\s*"
_APPEARED = r"(?:난|나는|나온|생긴|생기는|발생|일어난|뜬|뜨는|있는)"
_JOINED_KO = re.compile(
    rf"^\s*{_THING_WORD}(?:"
    # "esx08에 없는", "esx08에서 안 난"; "esx08에서 안 되는" is what is wrong there
    rf"(?:에서는|에서|에는|에|엔)\s*(?:없(?:는|던|을)|안\s*{_APPEARED}|(?:발생하|생기|나|일어나|있|뜨)지\s*않|아닌)"
    # "포트 다운이 아닌", "포트 다운 없는", "esx08 없이"; "BGP 가 안 되는" is BGP's trouble
    rf"|(?:이|가|은|는|도)?\s*(?:아닌|아니(?:고|라|며)|없(?:는|이|던)|안\s*{_APPEARED}|(?:필요|관심)\s*없)"
    # "db-01 과 안 한", "db-01 과 통신하지 않은"; "db-01 과 연결 안 되는" is their trouble
    r"|(?:과의|와의|과|와|이랑|랑|하고|으로|로|에게|한테)\s*(?:[가-힣]{1,6}\s*?){0,2}?\s*(?:안\s*(?:한|하는|했던|간|가는)|없는|하지\s*않|되지\s*않은|않은)"
    r"|(?:과|와|이랑|랑|하고)?\s*(?:관련|상관|관계)\s*(?:이|도)?\s*없"
    # "심각하지 않은"
    r"|하(?:지는|지|진)\s*않)")

_MISSING = re.compile(rf"^\s*(?:이|가|은|는|도)?\s*(?:없(?:는|이|던)|안\s*{_APPEARED})")

_GLUE_EN = (r"(?:(?:on|from|to|with|about|in|for|at|of|by|the|a|an|any|all|those|that|ones|which|are|is|have|having|related|going|sent|talking|connected|communicating|involving|host|hosts|named"
            r"|vms?|servers?|nodes?|clusters?|problems?|issues?|events?|alerts?|flows?|traffic)\s+){0,5}")
_LEAVE_EN = (r"(?:except\w*|exclud\w*|exclusi\w*|without|outside|than|but|ignor\w*|hid(?:e|es|ing)|skip\w*|omit\w*|remov(?:e|ing)|minus|besides|apart|aside|instead|elsewhere|beyond|unrelated"
             r"|leav(?:e|ing)\s+out|filter(?:ing)?\s+out|drop(?:ping)?|mut(?:e|ing)|suppress\w*|not|never|neither|nor|no|non|isn't|aren't|don't|doesn't|didn't|wasn't|weren't)")
_BEFORE_EN = re.compile(rf"(?<![a-z]){_LEAVE_EN}[\s\-:]+{_GLUE_EN}$", re.I)
_AFTER_EN = re.compile(r"^\s*(?:(?:is|are|problems?|issues?|flows?|traffic)\s+)?(?:excluded|ignored|hidden|removed|omitted|skipped|aside|left\s+out|out)(?![a-z])", re.I)

# The same words where nothing is left out: "빼지 말고", "문제 없는 거 맞아?", "포트 다운 아닌지", "다른 거 말고", "표 말고 목록으로", "do not exclude".
_BENIGN = re.compile(
    r"(?:빼|빠뜨리|놓치|빠트리|숨기|거르|제외하|무시하|생략하)지\s*(?:말고|말아|않고|마(?:세요|요)?)|없는\s*(?:지|거(?:야|지|\s*(?:맞|확실)|\s*아)|게\s*맞)|아닌(?:지|가|\s*건가)|아니(?:야|에요|죠|지)"
    r"|하지\s*않은지|(?<![a-z])no\s(?=.*\?\s*$)|(?<![a-z])(?:do\s+not|don't|never|without)\s+(?:exclud\w+|hid(?:e|ing)|skip\w*|ignor\w+|omit\w*|leav(?:e|ing)\s+out)"
    r"|(?:다른|나머지|딴)\s*(?:거|것|건|문제)?(?:은|는)?\s*말고|(?:요약|표|그래프|차트|목록|설명)(?:은|는|을|를)?\s*말고"
    r"|^\W*(?:NI|vRNI|네트워크)?\s*(?:전체|모든|열린)?\s*(?:문제|이슈|이벤트)(?:들)?(?:은|는|을|를)?\s*(?:말고|빼고)", re.I)

# Between two things said together: "esx08이랑 esx09 숨기고", "BGP, MTU 숨기고"; and a severity in front of its topic: "심각한 포트 다운 숨기고".
_TOGETHER = re.compile(r"^\s*(?:한|인|된)?\s*(?:문제|이슈|거|것)?\s*(?:,|·|이랑|랑|하고|과|와|및|도|and|or|&)\s*$", re.I)
_OF_A_GRADE = re.compile(r"^(?:한|인|된)?\s*$")
# "web-01 통신, 호스트 다운 숨기고": after a comma it is about what stands there, unless that is only "이건".
_ONLY_IT = re.compile(r"^\s*(?:이건|그건|이거|그거|이것|그것|걔|얘)?(?:은|는|을|를|만)?\s*$")

def _blanked(rx: "re.Pattern[str]", text: str) -> str:
    return rx.sub(lambda m: "," * len(m.group(0)), text)


def denied(text: str, things: Sequence[Span], grades: Sequence[int] = (), objects: Sequence[int] = ()) -> Set[int]:
    """The indexes of the things (their places in the text) that the sentence asks to leave out. `grades` are the ones that are a severity
    or a state, which go with the topic behind them; `objects` the ones that can be what is missing or not up ("BGP 세션이 없는", "인증서 없는", "BGP 가 안 뜨는")."""
    text = _blanked(_ABROAD, _blanked(_BENIGN, text))

    def front(at: int) -> str:
        return text[max(0, at - 90):at]
    out = {i for i, (a, b) in enumerate(things)
           if _JOINED_KO.match(text[b:]) and not (i in objects and _MISSING.match(text[b:])) or _BEFORE_EN.search(front(a)) or _AFTER_EN.match(text[b:])}
    for m in _LEAVE_KO.finditer(text):
        before = [i for i, (_a, b) in enumerate(things) if b <= m.start()]
        if not before:
            continue
        near = max(before, key=lambda i: things[i][1])
        between = text[things[near][1]:m.start()]
        if re.search(r"[.?!;]\s", between) or "," in between and not _ONLY_IT.match(between.rsplit(",", 1)[1]):
            continue
        out.add(near)
    # What was said together goes together. One pass each way over the neighbours: a list of three hundred names took half a minute.
    order = sorted(range(len(things)), key=lambda i: things[i])
    behind = {i: next((j for j in order[n + 1:n + 4] if things[j][0] >= things[i][1]), None) for n, i in enumerate(order)}
    for i in reversed(order):
        j = behind[i]
        if i in out or j is None or j not in out:
            continue
        gap = text[things[i][1]:things[j][0]]
        if i in grades and _OF_A_GRADE.match(gap) or _TOGETHER.match(gap) and ("문제" not in gap or "," not in gap or i in grades and j in grades):
            out.add(i)
    # In English the list goes on behind: "excluding esx08 and esx09".
    english = {i for i in out if _BEFORE_EN.search(front(things[i][0]))}
    for i in order:
        j = behind[i]
        if i in english and j is not None and re.match(r"^\s*(?:and|or|,\s*and|,\s*or)\s*$", text[things[i][1]:things[j][0]], re.I):
            english.add(j)
    return out | english


def places(text: str, name: str) -> List[Span]:
    return [m.span() for m in re.finditer(rf"(?<![A-Za-z0-9_.\-]){re.escape(name)}(?![A-Za-z0-9_\-])", text, re.I)] if name else []


_KNOWN_PART = re.compile(rf"^(?P<known>.*?){KNOWN}(?P<asked>.*)$", re.S)


def after_known(text: str, has) -> str:
    """The sentence without its "… 알겠고" part when both parts name a thing of the kind `has` finds; else as it is."""
    m = _KNOWN_PART.match(text)
    # "… 통신은 알고 있고": the known thing is what the word is said of, with nothing between ("중에 많이 봤으니 db-01").
    if m and re.search(r"(?:은|는|건|문제|통신)\s*$", m.group("known")) and not re.search(r"다른|나머지|딴|말고", m.group("asked")) and has(m.group("known")) and has(m.group("asked")):
        return " , " + m.group("asked")
    return text
