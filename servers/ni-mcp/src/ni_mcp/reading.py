"""Is every word of the sentence read? A host's or a VM's name cuts the list only then.

There is no end to the ways of saying "not this one" ("esx08 은 안 봐도 돼", "나중에 보고 나머지", "not interested in esx08"), so they are not
collected here. What is collected is what a plain question is made of; one word outside it and the name cuts nothing, and the word is
said. A way of asking that is missing costs a filter, never the opposite list.
"""
from __future__ import annotations

import re
from typing import List, Sequence

# What the problem is like: a state, denied or not, on a word that is the host's or the problem's own.
_DONE = r"(?:해결|처리|조치|확인|응답|연결|접속|통신|동기화|수집|부팅|동작|작동|복구|갱신|설정)"
_STATE = re.compile(
    # The word it is said of is one of these or none: "해당하지 않는", "포함되지 않은", "속하지 않는" are said of the name.
    rf"(?<![가-힣])(?:{_DONE}\s*(?:이|가|을|를|은|는|도)?\s*(?:잘\s*)?(?:(?:안|못)\s*(?:하는|한|함)|(?:되|하)지\s*(?:않|못)(?:는|은|음|아|하는|한))"
    rf"|(?:{_DONE}\s*(?:이|가|을|를|은|는|도)?\s*)?(?:잘\s*)?(?:안|못)\s*(?:되(?:는|고\s*있는)?|된|돼(?:요|서)?|됨|맞는|맞아|없어지는|사라지는)|(?:맞|사라지|없어지|끝나)지\s*(?:않|못)(?:는|은|음|아|하는|한)"
    r"|(?:응답|연결|접속|통신|동기화)\s*(?:이|가|도)?\s*없는|(?:해결|처리|조치|확인|연결|복구)(?:된|되는|한|중인)"
    r"|통신\s*(?:이|은|도)?\s*안\s*보(?:여요?|임|이는)|(?:알\s*수\s*없는|알\s*수\s*없음|모를|모르는)|(?:보이|켜지|뜨|올라오|붙)지\s*않(?:는|아|음)|안\s*(?:켜지|올라오|붙|잡히|보이|나오)는"
    r"|(?:느려지|끊기|끊어지)(?:고|는)(?:\s*있는)?|(?:끊긴|끊어진|느린|멈춘|죽은|꺼진))(?![가-힣])"
    r"|(?<![a-z])(?:(?:is\s+|are\s+)?(?:not|never)\s+(?:yet\s+)?(?:resolved|fixed|handled|responding|working|reachable|syncing|booting|(?:connected|communicating)(?!\s+(?:to|with)))(?:\s+yet)?"
    r"|unresolved|unreachable|unresponsive|(?:can't|can\s*not)\s+connect|no\s+response)(?![a-z])", re.I)
# Said of a name with "에/에서" before it, the same words can mean "not there": "esx08 에 보이지 않는", "esx08 에 표시 안 된". Only what is done to a host is left.
_AT_IT = re.compile(r"\x01\s*(?:에서|에)\s*(?:보이|뜨|안\s*(?:되|된|올라오|잡히|켜지|붙|보이|나오)|(?:확인|동기화|설정|동작|작동)\s*(?:이|가)?\s*(?:안|되지))", re.I)
_ASKED = re.compile(
    r"(?:아무\s*)?(?:문제|이상|이슈)\s*(?:이|가|은|는)?\s*(?:더\s*)?없(?:어|나|지|니|는\s*지|는\s*거\s*(?:맞|확실|아니)|습니까|을까)\S*"
    r"|(?:보여|알려|확인해|조회해|찾아|봐|말해|요약해|정리해|검색해)\s*(?:줘요?|주세요|주실래요?|줄래|줄\s*수\s*있어요?|봐|봐줘)"
    r"|(?:됐(?:고|으니까?)|알(?:고\s*있(?:고|으니까?)|겠고)|봤고)(?=\s*(?:원인|이유|언제|몇|왜|어떻))|(?:이유|예고|원인)\s*없이", re.I)
# After a name the joining ones too; a word takes one or two of the others ("그만하고" is not 그 + 만 + 하고).
_PARTICLE = r"(?:들)?(?:에서의|에서는|에서도|에서|에는|에도|에게|에|의|은|는|이|가|을|를|도|만|으로|로|부터|까지|별로|별|이야|야|이에요|예요|인가요|인가|인지|인|요)?(?:만|은|는|도|요|야)?"
_AFTER_NAME = r"(?:와의|과의|와|과|이랑|랑|하고|이라는|라는|번|그|이|해당)"
_WORDS = (
    # what is asked about
    "문제|이슈|이벤트|알림|알람|경보|장애|오류|에러|통신|통신량|트래픽|플로우|흐름|연결|접속|기록|내역|이력|목록|리스트|상태|현황|건|건수|개수|것|거|게|호스트|서버|장비|노드|엣지|에지|클러스터|가상|머신|가상머신|대상|쪽|관련|관련된|관련한"
    "|네트워크|인사이트|네트워크인사이트|포트|서로|사이|간|상대|누구랑|누구와|어디랑|어디와|통신해|통신하나|통신하니|통신하고|통신되는지|연결돼|연결됐어|연결되나|연결되는지|심각도|순위|통신한|통신하는|통신했어|통신했는지|통신했나|주고받은|오간|가는|오는|보낸|받은|나간|들어온|바이트"
    # how it is asked
    "|있어|있나|있는|있는지|있니|있었어|있었나|있을까|있습니까|있음|없어|없나|없니|없지|없는지|보여|보여줘|보여주세요|알려줘|알려주세요|확인|조회|요약|정리|검색|상세|상세히|자세히|해줘|해|돼|되는|되는지|되나|했어|한|하는"
    "|뭐|뭐가|뭐지|뭔지|뭔데|무슨|무엇|어떤|어때|어떻게|어디|어느|누구|몇|몇개|몇건|건이|언제|왜|원인|이유|좀|다시|한번|혹시|그럼|및|그리고|또는"
    # which of them
    "|지금|현재|최근|최신|요즘|오늘|어제|아직|아직도|새|새로|새로운|신규|기존|계속|자꾸|자주|또|모든|전체|전부|중|중에|중에서|가운데|생긴|생겼어|생겼는지|난|났어|나는|발생|발생한|발생했어|나온|뜬|떴어|뜨는|동안|이후|이내"
    "|급한|큰|위험한|오래된|순|순으로|가장|제일|많이|많은|많아|많았던|상위|둘|두|대|개|다운|만료|세션|피어|이웃|네이버|등급|수준|레벨|단계|조건"
    # flow conditions that are read and said not to be used (flowrank.not_used)
    "|차단|차단된|허용|허용된|막힌|거부|거부된|외부|내부|인터넷")
_WORD_KO = re.compile(rf"(?!거의$)(?:{_WORDS}){_PARTICLE}|{_PARTICLE}|{_AFTER_NAME}", re.I)
_WORD_EN = re.compile(
    r"ni|vrni|operations|insight|networks?|problems?|issues?|events?|alerts?|flows?|traffic|talk(?:s|ed|ing|ers?)?|communicat(?:e|es|ed|ing|ions?)|connect(?:s|ed|ions?)?|status|list|history|severity|port|vms?|hosts?|servers?|nodes?"
    r"|on|at|from|to|of|for|in|with|between|and|or|the|a|an|by|about|regarding|named|called|involving|affecting|there|this|these|that|which|who|what|when|where|why|how|many|much|is|are|was|were|do|does|did|has|have|had|any|all"
    r"|show|me|get|give|find|see|check|view|display|tell|please|open|current|currently|now|today|yesterday|recent|latest|new|still|yet|most|top|ip|s|tcp|udp|icmp|blocked|denied|allowed|external|internal|internet|inbound|outbound", re.I)


def ends_here(behind: str) -> bool:
    """Is a Korean name over where `behind` begins, but for a particle?"""
    word = re.match(r"[가-힣]*", behind).group(0)
    return bool(re.fullmatch(rf"{_PARTICLE}|{_AFTER_NAME}", word))


def unread(text: str, names: List[str], also: "Sequence[re.Pattern[str]]" = ()) -> List[str]:
    """The words of the sentence that are none of these, in their order. What was put aside and the periods are out of the text already;
    `also` finds the topics, severities and ports the caller reads."""
    for n in sorted(names, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z0-9_.\-]){re.escape(n)}(?![A-Za-z0-9_\-])", "\x01", text, flags=re.I)
    odd = [re.sub(r"^\x01\s*", "", m.group(0)) for m in _AT_IT.finditer(text)]
    odd += [re.sub(r"\s+", " ", m) for m in re.findall(r"(?:필요|관심)\s*없\S*", text)]       # "볼 필요 없어": 없어 alone asks whether there is any
    text = _ASKED.sub(" ", _STATE.sub(" ", _AT_IT.sub(" ", text)))
    for rx in also:
        text = rx.sub(" ", text)
    for w in re.findall(r"[가-힣]+|[A-Za-z][A-Za-z']*|\d+(?:\.\d+)*", text):
        if not (w.isdigit() or _WORD_KO.fullmatch(w) or _WORD_EN.fullmatch(w)):
            odd.append(w)
    return list(dict.fromkeys(odd))


# A name the caller sent was always a filter, and most symptoms are said in words not listed above ("esx08 업링크 끊긴 문제"). It stays one unless
# an unread word can be a no, a leaving out or a turning to the others.
_AGAINST = re.compile(r"(?:안|못)$|않|없|말고|말구|말아|빼|뺀|뺄|제외|아닌|아니|아냐|다른|다르|나머지|딴|무관|상관|그만|나중|이미|벌써|알고|알겠|아는|됐|봤|외에|외의|이외|바깥|밖|대신|무시|숨기|숨긴|거르|걸러|치우|지우|떼고|덜고|버리|관두|놔두|넘기|넘어가"
                      r"|미루|스킵|제끼|제낀|접어|접고|논외|열외|패스|생략|건너|포함|속하|속한|해당|들어가|(?:not|no|non|never|none|nor|neither|without|outside|except\w*|exclud\w*|others?|rest|else|elsewhere|everything|everywhere|anything|anywhere|forget|leav\w*|skip\w*|ignor\w*"
                      r"|hid\w*|omit\w*|remov\w*|drop|mute|stop|enough|done|already|longer|but|than|besides|apart|aside|instead|unlike|opposite|far|tired|minus|beyond|unrelated|\w+n't)$", re.I)


def against(words: List[str]) -> bool:
    return any(_AGAINST.match(w) or re.search(r"않|없|말고|빼고|논외|열외|스킵", w) for w in words)


def said(words: List[str]) -> str:
    return "문장의 " + ", ".join(f"'{w}'" for w in words[:4]) + (" …" if len(words) > 4 else "") + " 을(를) 읽지 못했습니다"
