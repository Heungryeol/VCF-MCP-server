"""A sentence about "나머지" that does not ask to see it (QA of #1173, P3).

"나머지는 필요 없어", "나머지 안 보여줘도 돼", "나머지만 삭제해줘", "나머지 VM 전부 꺼줘" all showed rows 16~30: vCenter and NSX take
any sentence with "나머지" in it for the continuation, so the user who turned the rest down got it, and the one who ordered
something done to it got a page and no word that nothing was done. "나머지는 됐고, 데이터스토어 목록 보여줘" got the VM list's next page
in place of the datastores.

Read here, before any product is asked, so the list stays where it was: "나머지 보여줘" after it still goes on. The whole
sentence only, as an allow-list (docs/KOREAN-PHRASING-CHECKLIST.md): a question ("나머지는 괜찮아?", "나머지 지워도 돼?") and any word
these patterns do not know leave the sentence as it came.
"""
from __future__ import annotations

import re
from typing import Any, Dict

_LONGEST = 200                              # a longer sentence is not one of these
_END = r"\s*[.!~]*\s*$"
_LEAD = r"^\s*(?:(?:네|예|응|아니|아뇨|아니요|음|그럼|자)[,.\s]+)?(?:[\w.-]+\s+){0,3}?"
_REST = _LEAD + r"(?:그\s*)?나머(?:진|지\s*(?:[A-Za-z가-힣]+?\s*)?(?:들)?\s*(?:은|는|을|를|만|도|건|껀)?)\s*(?:이제|일단|굳이|그냥)?\s*"
_ASK = r"(?:줘(?:요)?|주세요|주라|줄래요?|주실래요?|주시겠어요?|(?:줄|주실)\s*수\s*있(?:어요?|나요|을까요?)\s*\??)"

_TURNED_DOWN = re.compile(
    _REST + r"(?:(?:볼\s*)?필요\s*(?:없|업)(?:어요?|습니다|음|네요?|을\s*것\s*같아요?)|안\s*필요\s*해요?"
    r"|안\s*(?:보여\s*(?:줘|주셔|주어)|봐|알려\s*(?:줘|주셔))도\s*(?:돼요?|됩니다|괜찮(?:아요?|습니다)|될\s*것\s*같아요?)|(?:보여\s*주|알려\s*주|보)지\s*(?:마(?:요|세요)?|말아\s*(?:줘요?|주세요)|않아도\s*(?:돼요?|됩니다))"
    r"|(?:생략|패스|스킵)(?:\s*(?:해|할게|하자|하고\s*싶어)(?:요|도\s*(?:돼요?|됩니다)|\s*" + _ASK + r")?)?|넘어가(?:자|도\s*돼요?|요)?|그만(?:\s*(?:볼게요?|봐도\s*돼요?|하자|(?:보여\s*|알려\s*)?" + _ASK + r"))?"
    r"|(?:나중에|이따가?|다음에|내일)\s*(?:볼게요?|보자|봐요?|볼래요?|할게요?))" + _END
    # "됐어" alone may be a state ("백업 나머지 됐어"), so only of "나머지는" itself. "나머지는 괜찮아" is left out: as likely a question.
    + r"|^\s*(?:(?:네|예|응|아니|아뇨|아니요|음|그럼|자)[,.\s]+)?(?:그\s*)?나머(?:지\s*(?:은|는|도|건)|진)\s*(?:이제\s*)?(?:됐|되었)(?:어요?|습니다|음|네요?|고요?|으니까?)[\s,.…!~]*$"
    # Nothing behind it: "나머지 말고", "나머지는 필요 없고". With a question behind it: _ASKED_BEHIND.
    r"|" + _REST + r"(?:말고요?|(?:볼\s*)?필요\s*(?:없|업)(?:고요?|으니까?))[\s,.…!~]*$"
    + r"|^\s*(?:please\s+)?(?:(?:don['’]?t|do\s+not|no\s+need\s+to)\s+(?:show|list)\s+(?:me\s+)?|skip\s+|never\s*mind\s+|no\s+need\s+for\s+|(?:i\s+)?(?:don['’]?t|do\s+not)\s+need\s+)"
    r"the\s+rest(?:\s+please)?" + _END, re.I)

# What is done to the rest, ending in the order itself. Not "정리해줘" (sum it up), "추가해줘"·"늘려줘" (more rows) or "정렬해줘".
_ORDERED = re.compile(
    _REST + r"(?:전부|모두|다|싹)?\s*(?:(?:삭제|제거|종료|재시작|재부팅|리부팅|셧다운|중지|정지|이동|마이그레이션|복제|변경|수정|비활성화|활성화|업그레이드|초기화)\s*(?:을|를|도|좀)?\s*(?:해|시켜)\s*"
    r"|(?:전원\s*(?:을|도|좀)?\s*)?(?:지워|꺼|켜|옮겨|없애|바꿔|멈춰)\s*)(?:버려\s*)?" + _ASK + _END
    + r"|^\s*(?:please\s+)?(?:delete|remove|power\s*(?:off|on)|shut\s*down|restart|reboot|stop|migrate|move)\s+(?:all\s+(?:of\s+)?)?the\s+rest(?:\s+(?:of\s+(?:them|the\s+\w+)|please|now))*" + _END,
    re.I)

# "나머지는 됐고, 데이터스토어 목록 보여줘": the rest turned down and another question behind it.
_ASKED_BEHIND = re.compile(
    r"^\s*(?:(?:네|예|응|아니|아뇨|아니요|음|그럼|자)[,.\s]+)?(?:그\s*)?나머(?:지\s*(?:은|는|을|를|도|건)?|진)\s*"
    r"(?:(?:볼\s*)?필요\s*(?:없|업)(?:고요?|으니까?|(?:어요?|음|습니다)\s*[,.])|(?:됐|되었)(?:고요?|으니까?|(?:어요?|음|습니다)\s*[,.])|괜찮(?:고요?|으니까?|(?:아요?|습니다)\s*[,.])"
    r"|안\s*(?:보여\s*줘|봐)도\s*(?:되니까?|되고|돼요?\s*[,.])|말고(?!\s*도)|생략하고|(?:놔|내버려)?\s*두고)\s*[,.]?\s*(?P<asked>\S.*)$", re.I | re.S)
# Behind it only an ask with nothing to ask for ("나머지 말고 보여줘"): not a question of its own.
_ONLY_AN_ASK = re.compile(r"^\s*(?:다시\s*|더\s*|좀\s*|다\s*|그냥\s*)*(?:보여|알려)?\s*(?:" + _ASK + r")?" + _END)

DECLINED, ORDERED = "declined", "ordered"


def read(request: str) -> str:
    """DECLINED for a rest turned down, ORDERED for something ordered done to it, "" for any other sentence."""
    text = request or ""
    if len(text) > _LONGEST:
        return ""
    return DECLINED if _TURNED_DOWN.search(text) else ORDERED if _ORDERED.search(text) else ""


def asked_behind(request: str) -> str:
    """The question behind a rest turned down ("나머지는 됐고, 데이터스토어 목록 보여줘" -> "데이터스토어 목록 보여줘"), or ""."""
    text = request or ""
    found = _ASKED_BEHIND.match(text) if len(text) <= _LONGEST else None
    asked = found.group("asked").strip() if found else ""
    # "나머지 말고?", "나머지는 됐으니까": a mark or the ending's own last letter is no question behind it.
    return "" if not re.search(r"\w.*\w", asked, re.S) or "나머지" in asked or _ONLY_AN_ASK.match(asked) else asked


# "호스트 목록은 필요 없어, 데이터스토어 용량": one plain list turned down and a question about another kind. vCenter reads such a clause itself (declined_rest), but not with
# "목록" in it, which is an ask's word there, and answered both (#848 K-76, #1195). Whole clauses only: one kind, "목록", the decline and a stop mark or "고".
_KINDS = {"vm": r"vms?|가상\s*머신", "host": r"(?:esxi?\s*)?호스트", "datastore": r"데이터\s*스토어", "cluster": r"클러스터", "network": r"네트워크"}
_LIST_DECLINED = re.compile(
    r"^\s*(?P<kind>" + "|".join(_KINDS.values()) + r")\s*(?:목록|리스트)\s*(?:은|는)?\s*(?:(?:볼\s*)?필요\s*없|안\s*봐도\s*(?:돼|되))"
    r"(?:(?:어요?|습니다|요)?\s*[,.]|고요?\s*,?)\s+(?P<asked>\S.*)$", re.I | re.S)


# "호스트마다 몇 대씩 있는지", "호스트당 평균 대수", "호스트별로 보여줘": what is counted is left out, and only the declined clause says it ("VM 목록은 필요 없고, …"). Asked
# alone it was the list of hosts. A cluster's own table has its hosts and its VMs in it, so there nothing is lost.
_PER = re.compile(r"별|마다|(?<=[가-힣A-Za-z])\s*당(?=\s|$|[가-힣])|씩|각각|각\s|하나에|한\s*대에|에\s*(?:몇|얼마)|중(?:에서?)?\s*(?:가장|제일)\s*(?:많|적)", re.I)
_COUNT = re.compile(r"몇|얼마나|개수|갯수|대수|숫자|(?<![가-힣])수(?![가-힣])|수(?:만|는|를|가)|평균|합계|분포|많은|적은|순위")
_PER_AND_AN_ASK = re.compile(r"\S+?\s*(?:별(?:로)?|마다)\s*(?:로\s*)?(?:만\s*)?(?:(?:보여|알려|정리해?|나눠)\s*.*|현황|정리)?[\s?.!~]*", re.I)


def beside_a_declined_list(request: str) -> str:
    """The question beside a list turned down ("호스트 목록은 필요 없어, 데이터스토어 용량" -> "데이터스토어 용량"), or "". It starts with another kind and says nothing of
    the declined one: "VM 목록은 필요 없어, 호스트별 VM 수만" is of both, "호스트 목록은 필요 없어, 개수만" of the declined one."""
    text = request or ""
    found = _LIST_DECLINED.match(text) if len(text) <= _LONGEST else None
    if not found:
        return ""
    asked = found.group("asked").strip()
    declined = next(k for k, rx in _KINDS.items() if re.fullmatch(rx, found.group("kind"), re.I))
    other = next((k for k, rx in _KINDS.items() if re.match(rf"(?:{rx})(?![A-Za-z-])", asked, re.I)), "")
    if not other or other == declined or re.search(_KINDS[declined], asked, re.I) or re.search(r"필요\s*없|말고|빼고|제외|안\s*봐도", asked) or not re.search(r"\S\s+\S", asked):
        return ""
    if other == "host" and declined == "cluster" and re.search(r"cpu|씨피유|메모리|memory", asked, re.I) and not re.search(r"사용\s*률", asked):
        return ""               # alone, "호스트 CPU 많은 순" is the hosts' names and power; the whole sentence got the table with their CPU% and memory%. "사용률" is Operations'.
        # Beside a declined VM list the whole sentence is that very list.
    if other != "cluster":
        counted = re.sub(rf"^(?:{_KINDS[other]})", "", asked, flags=re.I)
        if not any(re.search(rx, counted, re.I) for rx in _KINDS.values()) and (_PER.search(asked) and _COUNT.search(asked) or _PER_AND_AN_ASK.fullmatch(asked)):
            return ""
    return asked


def answer(kind: str, more: bool) -> Dict[str, Any]:
    """What the gateway says to `kind`. `more`: the last answer offered more of its list, so the way to it is said."""
    if kind == ORDERED:
        reply = ("이 서버는 읽기 전용이라 나머지에 아무 작업도 하지 않았습니다."
                 + (" 무엇이 남았는지는 '나머지 보여줘' 로 볼 수 있습니다." if more else ""))
    else:
        reply = "나머지는 보여 드리지 않겠습니다." + (" 다시 필요하시면 '나머지 보여줘' 라고 하세요." if more else "")
    return {"status": 200, "ok": True, "data": [], "reply": reply,
            "next": ["나머지 보여줘"] if more and kind == ORDERED else [],
            "note": "Reply with `reply` exactly and nothing else.", "used": {"source": f"gateway-rest-{kind}"}}
