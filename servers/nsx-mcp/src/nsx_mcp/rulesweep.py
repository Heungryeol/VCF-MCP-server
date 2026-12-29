"""A question about the distributed firewall rules that names no policy: "비활성화된 방화벽 규칙 있어?", "로그 켜진 DFW 규칙만".

NSX lists rules a policy at a time, so each of these asked back "어느 정책의 규칙인지" over a manager with four policies
(159, 12-29 sweep, #1195). With few policies all of them are read at once, and the rows say which policy each rule is in.

An allow-list (docs/KOREAN-PHRASING-CHECKLIST.md): the conditions below and the words of asking, nothing else. One word more --
a port, a hit count, "어제", "말고" -- and the question back stays: a table that dropped the condition would read as its answer.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

Rule = Dict[str, Any]
MAX_SWEPT = 40                                             # policies read for one question; more, and the question back stays

_I = re.IGNORECASE
_IS = r"\s*(?:이|가|을|를|은|는)?\s*"
_LOG = r"(?<![a-z])(?:로그|로깅|logging|logs?)(?![a-z])"


def _any(paths: Any) -> bool:
    return not paths or list(paths) == ["ANY"]


class Condition(NamedTuple):
    said: "re.Pattern[str]"
    label: str
    holds: Callable[[Rule], bool]
    column: str = ""


def _acts(*actions: str) -> Callable[[Rule], bool]:
    return lambda r: str(r.get("action") or "").upper() in actions


# In this order: each takes its words out of the sentence, and "any any allow" holds an action of its own to read after it.
_CONDITIONS: Tuple[Condition, ...] = (
    Condition(re.compile(rf"{_LOG}{_IS}(?:꺼진|꺼져\s*있는|안\s*(?:켜진|남기는|남는)|비활성화?(?:된|인)?|없는|off|disabled)", _I),
              "로그가 꺼진", lambda r: not r.get("logged"), "logging"),
    Condition(re.compile(rf"{_LOG}{_IS}(?:켜진|켜져\s*있는|(?<!비)활성화?(?:된|인)|남기는|남는|on|enabled)", _I),
              "로그가 켜진", lambda r: bool(r.get("logged")), "logging"),
    Condition(re.compile(r"비활성화?\s*(?:된|한|인|되어\s*있는|돼\s*있는|상태인?)?|꺼진|꺼져\s*있는|(?<![a-z])disabled(?![a-z])", _I),
              "비활성화된", lambda r: bool(r.get("disabled"))),
    Condition(re.compile(r"(?<![a-z])any\s*(?:(?:to|->|→|-|,|/|에서)\s*)?any(?![a-z])", _I),
              "출발지·목적지가 모두 ANY 인", lambda r: _any(r.get("source_groups")) and _any(r.get("destination_groups"))),
    Condition(re.compile(r"(?<![a-z])drop(?:ped)?(?![a-z])|드롭", _I), "DROP", _acts("DROP")),
    Condition(re.compile(r"(?<![a-z])reject(?:ed)?(?![a-z])|리젝트", _I), "REJECT", _acts("REJECT")),
    Condition(re.compile(r"차단\s*(?:하는|된|한)?|거부\s*(?:하는|된|한)?|막는|(?<![a-z])(?:deny|block(?:ing|ed)?)(?![a-z])", _I),
              "DROP·REJECT", _acts("DROP", "REJECT")),
    Condition(re.compile(r"허용\s*(?:하는|된|한)?|(?<![a-z])allow(?:ed|ing)?(?![a-z])", _I), "ALLOW", _acts("ALLOW")),
)
# The order by when a rule was last written. "누가 바꿨어" is the change log, which query.asks_change_log says is not read.
_CHANGED = re.compile(r"(?:최근(?:에)?|마지막(?:으로|에)?)\s*(?:바뀐|변경\s*(?:된|한)?|수정\s*(?:된|한)?|고친)", _I)
_EVERY = re.compile(r"(?<![가-힣])(?:전체|모든|전부|모두|총)(?![가-힣])|몇\s*개|개수|갯수|(?<![a-z])(?:all|every|how\s+many)(?![a-z])", _I)
# "DFW 섹션별 규칙 수": the policy list has that count, one row a policy.
_PER_POLICY = re.compile(r"(?:정책|섹션|(?<![a-z])(?:section|policy))\s*(?:별(?:로)?|마다)", _I)
_COUNT = re.compile(r"(?:규칙|룰|rules?)\s*(?:의\s*)?(?:수|개수|갯수|숫자|몇\s*개)", _I)

_RULE = re.compile(r"(?:규칙|룰|(?<![a-z])rules?(?![a-z]))(?:들)?(?:은|는|이|가|을|를|의|만|도)?(?![가-힣])", _I)
_WORDS = re.compile(
    r"(?<![a-z])(?:nsx|dfw|distributed|firewalls?|show|list|me|the|are|there|is|which|what|please)(?![a-z])"
    r"|분산\s*방화벽|방화벽|(?<![가-힣])(?:중에서?|중|것|거|게|좀|현재|지금|혹시|목록|리스트|표로)(?:은|는|이|가|을|를|만)?(?![가-힣])"
    r"|(?<![가-힣])(?:수|개수|갯수|숫자)(?:는|를|가|만)?(?![가-힣])"
    r"|(?:보여|알려|찾아)\s*(?:줘(?:요)?|주세요|줄래)|(?:조회|확인)\s*(?:해\s*(?:줘(?:요)?|주세요))?"
    r"|있(?:어(?:요)?|나(?:요)?|니|는지|습니까)|(?<![가-힣])(?:야|이야|예요|인가요?|인지|뭐야|뭐가|어떤|만|은|는|이|가|을|를|의|에|로)(?![가-힣])", _I)


class Ask(NamedTuple):
    conditions: Tuple[Condition, ...]
    by_time: bool = False
    per_policy: bool = False


def _left(text: str) -> bool:
    return bool(re.sub(r"[\s,.?？!~()\"'·]+", "", _WORDS.sub(" ", text)))


def read(request: str) -> Optional[Ask]:
    """What the sentence asks of every policy's rules, None when it is not such a question as a whole."""
    text = " ".join((request or "").split())
    if not text or len(text) > 120:
        return None
    if _PER_POLICY.search(text) and _COUNT.search(text):
        rest = _RULE.sub(" ", _COUNT.sub(" ", _PER_POLICY.sub(" ", text, count=1), count=1))
        return None if _left(rest) else Ask((), per_policy=True)
    found: List[Condition] = []
    for cond in _CONDITIONS:
        text, n = cond.said.subn(" ", text)
        if n > 1:
            return None
        if n:
            found.append(cond)
    text, changed = _CHANGED.subn(" ", text)
    text, every = _EVERY.subn(" ", text)
    text, rules = _RULE.subn(" ", text)
    if rules != 1 or not (found or changed or every) or _left(text):
        return None
    if sum(c.label in ("DROP", "REJECT", "DROP·REJECT", "ALLOW") for c in found) > 1:
        return None                                        # "DROP 이나 REJECT", "허용·차단 규칙": which of the two is meant is not read
    return Ask(tuple(found), by_time=bool(changed))


def rows(ask: Ask, policies: Sequence[Rule], answers: Dict[str, Any], shape: Callable[[Rule], Rule],
         zone: Any) -> Tuple[List[Rule], int, int]:
    """(the rows that hold, how many rules were read, how many of them say no time of change), in the order NSX evaluates."""
    out: List[Tuple[Any, Rule]] = []
    read_ = undated = 0
    for policy in policies:
        got = answers.get(str(policy.get("id")))
        if not isinstance(got, list):
            continue
        for r in sorted(got, key=lambda r: (r.get("sequence_number") is None, r.get("sequence_number") or 0)):
            read_ += 1
            if not all(c.holds(r) for c in ask.conditions):
                continue
            row = {"policy": policy.get("display_name") or policy.get("id"), **shape(r)}
            if any(c.column == "logging" for c in ask.conditions):
                row["logging"] = "켜짐" if r.get("logged") else "꺼짐"
            at = r.get("_last_modified_time")
            if ask.by_time:
                known = isinstance(at, (int, float)) and not isinstance(at, bool) and at > 0
                undated += not known
                row["modified"] = datetime.fromtimestamp(at / 1000, zone).strftime("%Y-%m-%d %H:%M %Z").strip() if known else "-"
                at = at if known else 0
            out.append((at, row))
    if ask.by_time:
        out.sort(key=lambda p: -p[0])
    return [row for _, row in out], read_, undated


def headline(ask: Ask, found: int, read_: int, policies: int, unread: int, undated: int) -> str:
    """The count first. A policy that was not read is said, and nothing is then called none."""
    of = f"정책 {policies}개의 규칙 {read_}개" if not unread else f"정책 {policies}개 중 읽은 {policies - unread}개의 규칙 {read_}개"
    label = " · ".join(c.label for c in ask.conditions)
    head = f"분산 방화벽 {of}" + (f" 중 {label} 규칙 {found}개" if label else "")
    if ask.by_time:
        head += " — 마지막으로 바뀐 시각이 늦은 순서(누가 바꿨는지와 지워진 규칙은 이 답에 없습니다)"
        if undated:
            head += f". NSX 가 시각을 주지 않은 규칙 {undated}개는 맨 끝에 \"-\" 로"
    elif found:
        head += " (평가 순서대로)"
    return head + "."
