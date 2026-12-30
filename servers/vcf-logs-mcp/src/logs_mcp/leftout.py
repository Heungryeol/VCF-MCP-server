"""What a log question leaves out ("esx08 빼고 오류 로그"), and the several hosts it names together ("esx08 이랑 esx09 오류 로그").

The first host of a sentence is the one searched, so the host turned down was the only one read, and of two the second was dropped
without a word (12-28 sweep). Read only where the rest of the sentence is a plain request for logs: any other word ("esx08 빼고 교체한 …",
where the host was taken out) keeps the reading it had. "말고도"·"외에도" add, and "제외하지 말고" leaves nothing out.
"""
from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Callable, List, Optional, Tuple

from .timewin import _NO_DATE, _host_like, object_name, other_words, without_periods

# The hosts the question being answered leaves out: every search body and every line kept reads it (service._body, .kept).
EXCLUDED: ContextVar[Tuple[str, ...]] = ContextVar("logs_excluded_hosts", default=())
# Their Operations objects, while a cause question picks an alert (service._alerts).
EXCLUDED_IDS: ContextVar[Tuple[str, ...]] = ContextVar("logs_excluded_objects", default=())
MAX_TOGETHER = 4
# Words of a comparison with the objects around ("esx08 빼고 esx09 주변 객체 로그 비교").
AROUND = re.compile(r"(?:주변|관련된?|연관된?|이웃|객체|오브젝트|상관\s*관계|상관관계|함께|같이|[1-3]단계)(?:은|는|이|가|을|를|의|에서|만|까지|들)?")
WORST = re.compile(r"(?:가장|제일|최근)")                      # "esx08 빼고 가장 심각한 알림 원인"

_HOST = r"(?<![a-z0-9_.@-])(?:(?:\d{1,3}\.){3}\d{1,3}|[a-z][a-z0-9-]*(?:\.[a-z0-9-]+)*)(?![a-z0-9_-])"
_AND = r"\s*(?:,|·|와|과|이랑|랑|하고|및|and)\s*"
_HOSTS = rf"{_HOST}(?:{_AND}{_HOST})*"
_THING = r"(?:\s*(?:호스트|서버|노드|장비|hosts?))?(?:\s*(?:의\s*)?(?:(?:에러|오류)\s*)?로그)?\s*(?:을|를|은|는|만)?\s*"
# "esx08 esx09 다 빼고", "둘 모두", "두 대 빼고": with the word unread nothing was left out, and the hosts turned down were the ones shown.
_ALL = r"(?:(?:(?P<how_many>하나|둘|셋|넷|양쪽|(?:한|두|세|네|[1-4])\s*(?:대|개|곳|호스트|서버))(?:\s*(?:다|모두|전부))?|다|모두|전부)\s*(?:을|를|은|는|만)?\s*)?"
_SAID = {"하": 1, "한": 1, "1": 1, "둘": 2, "양": 2, "두": 2, "2": 2, "셋": 3, "세": 3, "3": 3, "넷": 4, "네": 4, "4": 4}
_TURN = r"(?:말고(?!도)|빼고|빼줘|뺀|제외하고|제외한|제외해(?:줘|서)?|제외(?=\s|$)|이외(?:의|에)?(?!도)(?=\s|$)|외(?:의|에)?(?!도)(?=\s|$))"
_KO = re.compile(rf"(?P<hosts>{_HOSTS}){_THING}{_ALL}{_TURN}", re.I)
_EN = re.compile(rf"(?<![a-z])(?:except(?:\s+for)?|excluding|without|other\s+than|but\s+not)\s+(?:both\s+)?(?P<hosts>{_HOSTS})", re.I)
_TOGETHER = re.compile(rf"(?P<hosts>{_HOST}(?:{_AND}{_HOST})+)", re.I)
# Words beside the plain ones that may be left: the others, and a Latin topic word ("NTP", "vMotion").
_BESIDE = re.compile(r"(?:다|모두|전부|다른|나머지|그|밖의?|외|이외|둘|비교|비교해줘|상관|호스트별|서버별|시간별|시간대별|많은|많이|상위|나는|나온|들어간|포함된|들어\s*있는|[a-z][a-z-]*)(?:은|는|이|가|을|를|의|에서|에|만|도)?|(?:로그인|인증|시간|동기화|재동기화|인증서|업링크|스위치|드라이브|이중화|단절|손실|하드웨어|고장|결함|부족|공간|패닉|격리|플랩|부팅|펌웨어|전원|온도|배터리|컨트롤러|격리된|고장난|죽은|들어오는|들어온|보내는|보낸|수집되는|오는)", re.I)
# "로그 안 들어오는 호스트", "몇 대": plain only so said. "안" by itself turns the rest round ("제외 안 해도 돼").
_SENDING = re.compile(r"(?<![가-힣])안\s+(?=들어오는|들어온|오는|보내는|보낸|수집되는)|몇\s*(?:대|곳)(?![가-힣]*\s*(?:알림|빼|말고))")


def _hosts(text: str) -> List[str]:
    words = [m.group(0).lower() for m in re.finditer(_HOST, text, re.I) if m.group(0).lower() != "and"]
    return list(dict.fromkeys(words)) if words and all(re.match(r"(?:\d+\.){3}", w) or _host_like(w) for w in words) else []


def _plain(rest: str, more: Optional["re.Pattern[str]"] = None) -> bool:
    return all(_BESIDE.fullmatch(w) or more and more.fullmatch(w) for w in other_words(_SENDING.sub(" ", _NO_DATE.sub(" ", without_periods(rest)))))


def _beside(text: str, start: int, end: int, hosts: List[str]) -> Tuple[int, int, List[str]]:
    """The span widened over the hosts that only a blank joins to it, and those hosts: "esx08 esx09 빼고 오류 로그" turned down esx09 and so read esx08 alone.
    By the rule of _side_by_side: "ks-mgmt-cl01 esx08 빼고" is of the cluster."""
    alike = {re.sub(r"\d+", "#", h) for h in hosts}
    names = [m for m in re.finditer(_HOST, text, re.I) if re.sub(r"\d+", "#", m.group(0).lower()) in alike] if len(alike) == 1 else []
    out: List[str] = []
    joined = re.compile(rf"\s+|{_AND}", re.I)
    for m in reversed(names):
        if m.end() <= start and joined.fullmatch(text[m.end():start]):
            start = m.start()
            out.insert(0, m.group(0).lower())
    for m in names:
        if m.start() >= end and joined.fullmatch(text[end:m.start()]):
            end = m.end()
            out.append(m.group(0).lower())
    return start, end, list(dict.fromkeys(out))


def left_out(request: str, more: Optional["re.Pattern[str]"] = None) -> Tuple[Tuple[str, ...], str]:
    """(the hosts turned down, the sentence without them), or ((), the sentence). The sentence may name the one asked ("esx08 말고 esx09")."""
    text = re.sub(r"\s{2,}", " ", request or "")
    if len(text) <= 300 and not re.search(r"(?:제외|빼)\s*하?지", text):
        for shape in (_KO, _EN):
            found = list(shape.finditer(text))
            hosts = _hosts(found[0]["hosts"]) if len(found) == 1 else []
            if hosts:
                start, end, more_hosts = _beside(text, found[0].start("hosts"), found[0].end("hosts"), hosts)
                hosts = more_hosts + [h for h in hosts if h not in more_hosts]
                many = found[0].groupdict().get("how_many")
                if many and _SAID[many[0]] != len(hosts):
                    continue                               # "esx08 esx09 esx10 두 대 빼고": which two is not said
                rest = " ".join(f"{text[:min(start, found[0].start())]} {text[max(end, found[0].end()):]}".split())
                if _plain(rest, more) and not (object_name(rest) and _hosts(object_name(rest)) == []):
                    return tuple(hosts), rest
    return (), text


def _side_by_side(text: str) -> Tuple[List[str], str]:
    """(the hosts with nothing but a blank between them, the rest): "esx08 esx09 오류 로그". Only names that differ in their numbers alone: beside a host,
    "slot-3" and "10.0.0.5" are of the thing asked about, not a second host."""
    found = [m for m in re.finditer(_HOST, text, re.I) if _host_like(m.group(0).lower())]
    names = list(dict.fromkeys(m.group(0).lower() for m in found))
    if len(names) != len(found) or len({re.sub(r"\d+", "#", n) for n in names}) != 1 or any(text[a.end():b.start()].strip() for a, b in zip(found, found[1:])):
        return [], text
    return names, f"{text[:found[0].start()]} {text[found[-1].end():]}"


def together(request: str) -> List[str]:
    """The hosts named side by side, when they are all the sentence names and nothing is turned down; else []."""
    text = re.sub(r"\s{2,}", " ", request or "")
    if len(text) > 300 or re.search(_TURN + r"|아닌|(?<![a-z])(?:except|excluding|without|not)(?![a-z])", text, re.I):
        return []
    found = list(_TOGETHER.finditer(text))
    hosts = _hosts(found[0]["hosts"]) if len(found) == 1 else []
    rest = _TOGETHER.sub(" ", text)
    if not found:
        hosts, rest = _side_by_side(text)
    return hosts if 2 <= len(hosts) <= MAX_TOGETHER and not object_name(rest) and _plain(rest) else []


# Which of the hosts named has more: "esx08 이랑 esx09 중 오류 로그 더 많은 쪽은?" read esx08 alone (159 sweep, 12-29). The whole end of the sentence, so that
# "더 많은 쪽 원인" is none.
_WHICH = r"(?:쪽|호스트|서버|장비|것|거|곳|데)?\s*(?:은|는|이|가)?\s*(?:어디|어느\s*(?:쪽|호스트|서버)|누구|뭐)?\s*(?:야|이야|지|예요|인가요|인지)?\s*(?:알려\s*줘요?|알려\s*주세요|보여\s*줘요?|찾아\s*줘)?\s*[?.!~？]*\s*$"
_MORE = re.compile(rf"(?:더|가장|제일)\s*많(?:(?:은|이\s*(?:낸|난|나는|나온|나오는|찍힌|찍은|남긴))\s*{_WHICH}|(?:아|아요|은가요|은지|나요|이\s*(?:났어|나와|나왔어|찍혔어))\s*(?:알려\s*줘)?\s*[?.!~？]*\s*$)")
_WHERE = re.compile(r"(?<![가-힣])(?:어디|어느\s*(?:쪽|호스트|서버)|누가)(?:이|가|에|에서|의)?(?=\s)")
_AMONG = re.compile(r"\s*(?:둘\s*)?중(?:에서?|의)?(?=\s)")


def which_has_more(request: str) -> Tuple[List[str], str]:
    """(the hosts whose lines are to be counted against each other, the sentence without the comparison), or ([], the sentence)."""
    text = re.sub(r"\s{2,}", " ", request or "").strip()
    m = _MORE.search(text)
    if not m:
        return [], request
    rest = _WHERE.sub(" ", _AMONG.sub(" ", text[:m.start()] + " ", count=1), count=1).strip()
    return (hosts, rest) if (hosts := together(rest)) else ([], request)


_TOPIC_OUT = re.compile(r"\s*(?:관련\s*)?(?:(?:에러|오류)\s*)?(?:로그|줄|메시지)?\s*(?:을|를|은|는|만)?\s*" + _TURN, re.I)


def topic_left_out(request: str, is_topic: Callable[[str], bool]) -> Tuple[str, str]:
    """(the topic turned down, the sentence without it): "hostd 로그 제외하고 에러 로그" was hostd's lines alone.
    Only the words right before the "빼고" that name it: the host and the period before them stay in the sentence."""
    text = re.sub(r"\s{2,}", " ", request or "")
    if len(text) > 300 or re.search(r"(?:제외|빼)\s*하?지", text):
        return "", text
    for m in _TOPIC_OUT.finditer(text):
        words = list(re.finditer(r"\S+", text[:m.start()]))
        for n in range(1, min(3, len(words)) + 1):
            what = text[words[-n].start():m.start()].strip()
            if (is_topic(what) or is_topic(text[words[-n].start():m.end()])) and not object_name(what):       # "디스크 오류 빼고"
                return what, " ".join(f"{text[:words[-n].start()]} {text[m.end():]}".split())
    return "", text
