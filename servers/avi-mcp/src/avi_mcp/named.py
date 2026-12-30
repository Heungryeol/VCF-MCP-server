"""Names and exclusions read off the sentence itself, for the answers where the model gave no `name`.

"web-vs 상태 알려줘" listed every VS and "심각한 알림 말고 알림" listed the severe ones: a condition dropped in silence, or
turned round (2026-12-28). Only whole shapes are read here; a sentence with any other word in it keeps the answer it had.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from . import check

# "Do not leave it out": "제외하지 말고", "제외하지마", "제외하진 마세요", "제외하면 안 돼", "빼지 마", "빼면 안 돼".
KEEP_IN = (r"(?:제외\s*(?:하(?:지(?:는|도)?|진)\s*(?:마(?!지막)|말|않)|하면\s*안|안|말)|"
           r"빼(?:지(?:는|도)?|진)\s*(?:마(?!지막)|말|않)|빼면\s*안)")
# The "안 돼" of those is no fault word: cut out before the state words are looked at.
KEEP_IN_FAULT = re.compile(r"(?:제외하면|빼면)\s*안\s*(?:돼|되|된|됩)[가-힣]*")
_LEFT_OUT = (r"(?:말고(?!도)|빼고(?!도)|뺀(?!다)|(?!" + KEEP_IN + r")제외(?!\s*(?:됐|되었|되(?:나|는지)|했(?:어|나)|인지|여부))|아닌(?![지가데]|\s*(?:(?:것|거)\s*같|듯))|"
             r"이외(?!에도|도)|외에(?!도|서)|외의(?!\s*대역))")
_TOO = r"(?:말고도|빼고도|이?외에도|이외도|" + KEEP_IN + r")"
_P = r"\s*(?:은|는|이|가|을|를)?\s*"
_ALERTS = r"(?:알림|알람|경보|것|거|건)"

_SEVERE_WORD = r"(?:심각|중요|크리티컬|critical|높음)"
# "심각하지 않은 알림" -- only as the whole end of the sentence: "심각하지 않은 알림은 무시하고 보여줘", "… 안 봐도 돼", "… 알림도
# 보여줘" want the severe ones, and hiding those is the worst way to be wrong (QA of 12-28, P2-1).
_NOT_SEVERE = re.compile(r"(?:(?:심각|중요)하(?:지|진)\s*않은|안\s*(?:심각|중요)한)\s*" + _ALERTS + r"(?:들)?\s*(?:만|을|를|이|가)?\s*(?:목록|리스트)?\s*(?:만|을|를)?\s*"
                         r"(?:좀\s*)?(?:(?:보여|알려)\s*(?:줘|주세요|줄래)(?:요)?|있(?:어|나|나요|어요))?\s*[.?!~]*\s*$", re.I)
_SEVERE_HEAD = _SEVERE_WORD + r"(?:한|도)?\s*(?:수준|등급)?\s*(?:의|인)?\s*" + _ALERTS + r"?" + _P
_BEAT_HEAD = r"(?:heart\s*beat|하트\s*비트)\s*(?:관련|지연|장애|문제|끊김)?\s*" + _ALERTS + r"?" + _P


# What else the sentence may say for an exclusion to be read: "심각한 알림 빼고 다 숨겨줘" and "heartbeat 말고는 필요 없어" want the
# very ones named, so any word not known here keeps the answer it had (the same rule as _NOT_SEVERE's end).
_ASIDE_REST = re.compile(r"(?<![a-z])(?:avi|alb|alerts?|heart\s*beat)(?![a-z])|하트\s*비트|알림|알람|경보|목록|리스트|다른|나머지|전체|전부|모두|모든|관련|수준|등급|"
                         r"(?:최근|지난)\s*\d+\s*(?:분|시간|일)|최근|오늘|어제|중에서?|(?:보여|알려)\s*(?:줘|주세요|줄래)(?:요)?|있(?:어|나|나요|어요)|"
                         r"(?<![가-힣])(?:하고|해서|한|다|좀|것|거|건|만|도|은|는|이|가|을|를|의)+(?![가-힣])", re.I)


def _aside(text: str, word: "re.Pattern[str]", out: List["re.Pattern[str]"], too: "re.Pattern[str]") -> str:
    """"out": every mention of the word is left out; "too": every one is wanted beside the rest; "": neither, or mixed."""
    for verdict, shapes in (("out", out), ("too", [too])):
        rest = text
        for rx in shapes:
            rest = rx.sub(" ", rest)
        if rest != text and not word.search(rest) and not re.search(r"[A-Za-z0-9가-힣]", _ASIDE_REST.sub(" ", rest)):
            return verdict
    return ""


# "심각한 알림 없이 알림" leaves them out; of an object's name ("web-vs 없이") it says something else.
_ALERTS_OUT = r"(?:" + _LEFT_OUT + r"|없이(?!도))"
_SEVERE_OUT = [_NOT_SEVERE, re.compile(_SEVERE_HEAD + _ALERTS_OUT, re.I)]
_SEVERE_TOO = re.compile(_SEVERE_HEAD + _TOO, re.I)
_BEAT_OUT = [re.compile(_BEAT_HEAD + _ALERTS_OUT, re.I)]
_BEAT_TOO = re.compile(_BEAT_HEAD + _TOO, re.I)


def severe_aside(text: str, word: "re.Pattern[str]") -> str:
    return _aside(text, word, _SEVERE_OUT, _SEVERE_TOO)


def heartbeat_aside(text: str, word: "re.Pattern[str]") -> str:
    return _aside(text, word, _BEAT_OUT, _BEAT_TOO)


# English compounds that are no object's name ("top-5 VS", "real-time", "service-engine 상태").
_NO_NAME = re.compile(r"^(?:(?:top|sub|multi|non|real|up|down|x|e)[-_].*|(?:service[-_]engine|virtual[-_]service|se[-_]group|pool[-_]member)s?|"
                      r"health[-_](?:scores?|monitors?|checks?|status)|server[-_](?:down|up|status)|(?:control|data)[-_]plane)$", re.I)


def names(text: str) -> List["re.Match[str]"]:
    return [m for m in check.OBJECT_NAME.finditer(text or "")
            if not check._SUMMARY_WORD.match(m.group(1)) and not _NO_NAME.match(m.group(1))]


# What may stand beside a name for the sentence to be "that object's state" and nothing else.
_KNOWN = re.compile(r"(?<![A-Za-z0-9])(?:avi|alb|vs|pools?|ses?|status|state|health|show|me|the|of|alerts?)(?![A-Za-z0-9])|"
                    r"가상\s*서비스|서비스\s*엔진|(?:에\s*(?:대한\s*)?)?(?:알림|알람|경보)|상태|헬스|점수|상세|정보|현황|최근|지금|현재|"
                    r"(?:보여|알려|조회해|확인해)\s*(?:줘|주세요|줄래|봐)?(?:요)?|어때(?:요)?|어떄|있(?:어|나|나요|어요|는지)|"
                    r"(?<![가-힣])(?:풀|좀|은|는|이|가|의|을|를|랑|이랑|와|과|하고|및)(?![가-힣])", re.I)


def lone_names(text: str) -> List[str]:
    """The names of a sentence that asks for those objects and says nothing else ([] otherwise, or for more than 3)."""
    found = names(text)
    if not found or len(found) > 3:
        return []
    rest = text
    for m in reversed(found):
        rest = rest[:m.start()] + " " + rest[m.end():]
    if re.search(r"[A-Za-z0-9가-힣]", _KNOWN.sub(" ", rest)):
        return []
    return list(dict.fromkeys(m.group(1).rstrip(".") for m in found))


# "web-vs 점검해줘" and "web-vs 괜찮아?": one name and nothing but the asking. Whether an object has that name is looked up.
_CHECK_ASK = re.compile(r"\s*(?:(?:avi|alb|vs|가상\s*서비스)(?![A-Za-z0-9]))?\s*(?:를|을|의|은|는|좀)?\s*(?:지금\s*|한\s*번\s*)?(?:상태\s*(?:를|을)?\s*)?(?:점검|진단)\s*(?:을|를)?\s*(?:좀\s*|한\s*번\s*)?"
                        r"(?:해\s*(?:줘|주세요|줄래|봐|봐줘|주실래|주시겠어)?(?:요)?|부탁(?:해|드려|드립니다)?(?:요)?)?\s*[.?!~]*\s*", re.I)
_LOOK = re.compile(r"\s*(?:좀\s*|한\s*번\s*)*봐\s*(?:줘|주세요|줄래)(?:요)?\s*[?.!~]*\s*")
_FINE_ASK = re.compile(r"\s*(?:(?:vs|가상\s*서비스|풀|pool|se|서비스\s*엔진)(?![A-Za-z0-9]))?\s*(?:은|는|이|가|도)?\s*(?:지금|현재)?\s*(?:상태\s*(?:는|가)?\s*)?"
                       r"(?:괜찮(?:아|나|은가|습니까|은지)(?:요)?|정상\s*(?:이야|이에요|인가|인가요|입니까|인지|이니|이지|임)?|멀쩡해(?:요)?|(?:문제|이상|장애|이상한\s*(?:거|것|점|데)|문제\s*되는\s*(?:거|것))\s*(?:는|은|가|이)?\s*(?:없(?:어|나|지|는지)|있(?:어|나|는지))(?:요)?"
                       r"|잘\s*(?:되(?:나|고\s*있(?:어|나|는지))|돼|되는지|돌아가(?:나|는지|고\s*있(?:어|나|는지))?|동작(?:해|하나|하는지|하고\s*있(?:어|나|는지)))(?:요)?|정상\s*(?:적으로\s*)?(?:동작|작동)\s*(?:해|하나|하는지|하고\s*있(?:어|나|는지)|중이(?:야|에요|지))(?:요)?|ok"
                       r"|(?:다운|down)\s*(?:됐(?:어|나|니|어요|나요)|되었(?:어|나|나요)|이야|인가|인가요|이에요|된\s*거야)?|죽(?:은\s*거야|었(?:어|나|나요|어요))|살아\s*있(?:어|나|나요|어요))"
                       r"\s*(?:(?:확인|점검)\s*해\s*(?:줘|주세요)|(?:좀\s*)?(?:알려|봐)\s*(?:줘|주세요))?(?:요)?\s*[?.!~]*\s*", re.I)


def lone_ask(text: str) -> Tuple[str, str]:
    """("check" | "fine", the name) of a sentence that asks this of one object by its name; ("", "") for any other."""
    found = names(text)
    if len(found) != 1 or re.sub(r"\s*(?:혹시|지금|현재)?\s*(?:avi|alb)?(?:\s*(?:의|에서))?\s*(?:(?:vs|가상\s*서비스|풀|pool)(?![A-Za-z0-9]))?\s*", "", text[:found[0].start()], flags=re.I):
        return "", ""
    after = text[found[0].end():]
    for what, shape in (("check", _CHECK_ASK), ("fine", _FINE_ASK), ("fine", _LOOK)):
        if shape.fullmatch(after):
            return what, found[0].group(1).rstrip(".")
    return "", ""


def without_names(text: str) -> str:
    return check.OBJECT_NAME.sub(" ", text or "")


# Right after the name only: in "app-vs 알림 말고 VS 상태" the alerts are left out, not app-vs (QA of 12-28, P2-2).
_AFTER_NAME = re.compile(_P + r"(" + _LEFT_OUT + r")", re.I)
_JOIN = re.compile(r"\s*(?:이랑|랑|와|과|하고|및|,|·)\s*")


# "web-vs 말고는 필요 없어", "web-vs 빼고 다 숨겨줘": the one named is the one wanted.
_ONLY_THAT = re.compile(r"필요\s*(?:가|는|도)?\s*없|안\s*(?:봐|볼|보)|숨[기겨긴길김]|무시|관심\s*(?:이|은|도)?\s*없|(?<![가-힣])됐(?:어|다|고|습)")


def names_left_out(text: str) -> Tuple[List[str], str]:
    """(the names the sentence leaves out, the word it does it with): "web-vs 말고 VS 목록" -> (["web-vs"], "말고")."""
    if _ONLY_THAT.search(text or ""):
        return [], ""
    found, out, word = names(text), [], ""
    for i in range(len(found) - 1, -1, -1):
        m = found[i]
        hit = _AFTER_NAME.match(text, m.end())
        if hit:
            word = word or hit.group(1)
        if hit or (out and out[-1] is found[i + 1] and _JOIN.fullmatch(text[m.end():found[i + 1].start()])):
            out.append(m)
    return list(dict.fromkeys(m.group(1) for m in reversed(out))), word


# "이름에 app 안 들어간 VS", "이름에 app 이 없는", "이름에 app 포함되지 않은".
_NAME_NOT_IN = re.compile(r"이름에\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*(?:이|가|을|를)?\s*"
                          r"(?:안\s*(?:들어간|들어가는|든)|없는|(?:들어가|들어\s*있|포함(?:되|하))지\s*않(?:은|는)|포함\s*안\s*(?:된|되는))", re.I)
_UP_NOT = re.compile(r"(?<![A-Za-z0-9_-])up\s*(?:이|가)?\s*(?:아닌(?![지가데]|\s*(?:(?:것|거)\s*같|듯))|안\s*된)", re.I)
_NO_MEMBER = re.compile(r"(?:멤버|서버|members?)\s*(?:가|이|는|도)?\s*(?:하나도\s*)?(?:없는(?![지데])|0\s*(?:개|대)\s*(?:인)?)\s*(?:풀|pool)", re.I)

NO_MEMBER = "멤버 없는 풀"


def not_applied(what: str, more: str = "") -> str:
    return f"'{what[:60]}' 조건은 적용하지 않았습니다" + (f" — {more}" if more else "") + "."


def name_not_in(text: str) -> str:
    m = _NAME_NOT_IN.search(text or "")
    return m.group(1) if m else ""


def up_not(text: str) -> bool:
    return bool(_UP_NOT.search(text or ""))


def no_member(text: str) -> bool:
    return bool(_NO_MEMBER.search(text or ""))


def absent_line(missing: List[str], tenant: str) -> Optional[str]:
    said = ", ".join(f"'{n[:60]}'" for n in missing)
    return f"{said} 이름이 든 가상 서비스·풀·서비스 엔진은 테넌트 {tenant} 에 없습니다 — 아래는 전체입니다." if missing else None
