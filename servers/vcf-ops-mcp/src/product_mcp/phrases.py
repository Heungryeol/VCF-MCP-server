"""Where the times of a sentence stand, and which of them make one phrase.

A sentence may say two times, and one of them is not the period asked for: "간밤에 재부팅한 esx08 오늘 에러 로그" asks of today. Which words are such a time was
decided by lists of words, then by reading each phrase alone, and each review found one more. So nothing here judges what a time is of: a sentence with one phrase of
time is read with every word the readers know (one_time), and one with more is read the way it was before the words learnt lately -- timewin_before in Logs,
timeofday_before and tools_before in Operations.

One pass over the text. The same file in Logs and Operations (gateway/tests/test_period_agree): a product imports no other.
(한국어: 문장에서 때를 말한 자리와, 그 가운데 한 구절인 것을 찾는다. 무엇의 때인지는 판단하지 않는다. 두 제품의 파일이 같다.)
"""
from __future__ import annotations

import re
from contextvars import ContextVar
from typing import List, NamedTuple

# Set while such a sentence is answered (Operations reads its periods in many places; Logs in one, and does not need it).
LEARNT_OFF: ContextVar[bool] = ContextVar("words_of_time_learnt_lately_off", default=False)

_PART = r"새벽|아침|오전|점심|낮|오후|저녁|밤|정오|자정"
_COUNT = r"(?:\d{1,4}|[일이삼사오육칠팔구십](?=일)|한|두|세|석|네|넉|다섯|여섯|몇)"
_WEEKDAY = r"[월화수목금토일]요일"
_EN_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?"
_LONG = r"(?:동안|간(?!격)|이내|내내)"
_TOKEN = re.compile("|".join((
    # A range or an hour. The bare number is the "9" of "9~18시".
    rf"(?P<clock>(?:(?:{_PART})\s*)?(?<![\w.:/-])(?:\d{{1,2}}(?:\s*시(?!간|작|스)(?:\s*(?:\d{{1,2}}\s*분|반(?=까지|부터|에|동안|간|[\s,.?!~)]|$)))?|:[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?![\d:]))|\d{{1,2}}(?=\s*[~∼〜–-]\s*\d{{1,2}}\s*시(?!간|작|스)))"
    r"|(?<![\w.:-])\d{1,2}(?::\d\d)?\s*[ap]m(?![a-z]))",
    # A length ("2시간", "1시간 30분"); of days, or with "지난" before it, it is a period.
    rf"(?P<length>(?<![\w.:/-])(?:\d{{1,3}}|한|두|세|네)\s*시간(?:\s*(?:\d{{1,2}}\s*분|반(?=까지|부터|에|동안|간|[\s,.?!~)]|$)))?(?!\s*전(?:에|의|부터|까지)?(?![가-힣]))(?:\s*{_LONG})?|(?<![\w.:/-])\d{{1,3}}\s*분(?!\s*전(?:에|의|부터|까지)?(?![가-힣]))(?:\s*{_LONG})?)",
    r"(?P<zone>(?<![A-Za-z])(?:(?:utc|gmt)(?:\s?[+-]\s?\d{1,2}(?::?\d\d)?)?|est|edt|pst|pdt|cst|cdt|mst|mdt|cet|cest|bst|ist|jst|kst)(?![A-Za-z0-9_-]))",
    r"(?P<date>(?:(?:(?:작년|올해|지난해|금년|\d{4}\s*년)\s*(?:도\s*)?)?(?<![\w.])\d{1,2}\s*월\s*\d{1,2}\s*일(?![가-힣]*요일)|(?<![\w.:/-])\d{4}-\d\d-\d\dt\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:z|[+-]\d\d:?\d\d)?(?![a-z0-9:])|(?<![\w.:/-])\d{4}[-./]\s?\d{1,2}[-./]\s?\d{1,2}(?!\d)\.?|(?<![\w.:/-])\d{1,2}[-/]\d{1,2}(?![\w./:-]))(?:\s*\([월화수목금토일]\))?)",
    rf"(?P<weekday>(?:(?:지지난|저저번|지난|저번|이번|다음)\s*주\s*|지난\s+)?(?<![가-힣]){_WEEKDAY}|(?<![a-z-])(?:(?:last|this|next|on)\s+)?{_EN_DAY}(?![a-z-]))",
    rf"(?P<day>(?<![가-힣])(?:엊그제|그저께|그제|어저께|어제|어젯\s*밤|지난\s*밤|간밤|엊저녁|오늘|금일|당일|내일|모레|익일|이튿날|다음\s*날|하루\s*종일)"
    r"|(?<![가-힣])(?:(?:지지난|저저번|지난|저번|이번|다음|돌아오는|최근|과거)\s*)(?:주말|주(?!요)(?:일(?!\s*전(?:에|의|부터|까지)?(?![가-힣])))?|달|분기|해|상반기|하반기)|(?<![가-힣])(?:[상하]반기|금주|차주|전주(?!\s*시)|금월|전월|재작년|작년|지난해|올해|금년)"
    rf"|(?<![가-힣\w.:/-])(?:(?:지난|최근|과거|저번)\s*)?(?:{_COUNT}\s*(?:주일?|일|개월|달|년|분기)(?![가-힣]*요일)|하루|이틀|사흘|나흘|닷새|엿새|이레|열흘|보름|며칠|일주일|반년)(?:\s*(?:전|{_LONG}))?(?=[\s,.?!()~∼〜–-]|에|의|부터|까지|이후|이전|$)"
    r"|(?<![가-힣])(?:지난|최근|과거)\s*\d{1,4}\s*(?:시간|분)|(?<![\w.:/-])(?:\d{1,3}|한|두|세|네)\s*(?:시간|분)\s*전(?![가-힣]*체)"
    r"|(?<![\w.])(?:\d{4}\s*년|\d{1,2}\s*월|\d\s*분기)(?![가-힣]*\d)(?=[\s,.?!~]|에|의|부터|까지|$)"
    r"|(?<![a-z-])(?:yesterday|today|tomorrow|tonight|last\s+night|(?:last|past|this|next)\s+(?:\d+\s+)?(?:hours?|days?|weeks?|months?|quarters?|years?|minutes?))(?![a-z-]))",
    r"(?P<part>(?<![가-힣])(?:주말|평일|주중|매일|날마다)|(?<![a-z-])(?:weekends?|weekdays?|every\s*day|daily)(?![a-z-])"
    rf"|(?<![가-힣])(?:비\s?)?(?:업무|근무)\s*(?:외\s*)?시간대?(?:\s*(?:이외|외)(?:\s*(?:의\s*)?시간대?)?(?=[에의\s()]))?|(?<![가-힣])(?:야간|심야)(?:\s*시간대?)?(?![가-힣_]*[가-힣_][-_]?\d)|(?<![가-힣])새벽\s*시간대?(?![가-힣]*\s*\d)|(?<![가-힣])(?:{_PART})(?=[\s,.?!()~]|에|의|부터|까지|$)|(?<![a-z])(?:business|working)\s*hours)",
    r"(?P<now>(?<![가-힣])(?:지금|현재|방금|최근)(?![a-z]))",
)), re.I)
# What stands between two times of one phrase: the end of a range, an "and", or nothing but a particle and brackets.
_TO = re.compile(r"\s*(?:부터|에서|[~∼〜–-]|to(?=\s)|until(?=\s)|till(?=\s)|through(?=\s))\s*", re.I)
_AND = re.compile(r"\s*(?:까지|사이)?\s*(?:와|과|랑|이랑|하고|및|그리고|또는|이?나|[,·/&+])\s*")
_BESIDE = re.compile(r"\s*\(?\s*(?:에|의|인)?\s*\(?\s*")
_BY_ZONE = re.compile(r"\s*(?:기준(?:으로)?|으?로)?\s*")                                    # "어제 UTC 로 9시부터"
_FOR_IT = re.compile(r"\s*(?:말고|빼고|제외하고|(?:이\s*)?아니라|대신)\s*")                        # "어제 야간 말고 9시부터 18시까지": of that day still
_NAMES = re.compile(r"(?:에|의)?(?:\s+(?:[A-Za-z][\w.-]*|메모리|사용률)){1,3}\s+")            # "어제 esx08 9시부터 18시까지"
_ENDED = re.compile(r"\s*까지")
_A_YEAR = re.compile(r"작년|재작년|올해|금년|지난\s*해|\d{4}\s*년")                              # "작년 12월" is one time: as two, "작년 12월 대비 올해 12월" had four
_OF_THE_YEAR = re.compile(r"\d{1,2}\s*월|\d\s*분기|[상하]반기")
# A day behind "부터" is the end of a range only as "… 까지", or with its own hour: in "어제부터 간밤에 재부팅한 …" it is another time.
_AN_END = re.compile(rf"\s*(?:의\s*)?(?:까지|사이|(?:(?:{_PART})\s*)?(?:까지|\d{{1,2}}\s*(?:시(?!간)|:\d)))")


class Phrase(NamedTuple):
    start: int
    end: int
    kinds: tuple                # the kinds of its times, in their order


def phrases(text: str) -> List[Phrase]:
    """The phrases of time in the sentence. Times that merely stand side by side are two ("어제 9시~18시 새벽 2시부터 4시까지 점검한 …", "간밤 지난주에 교체한 …"):
    a day takes one part of it and one stretch of hours, and what "부터" or an "and" joins on."""
    said = text or ""
    at = [i for i, c in enumerate(said) if not (c.isspace() and i and said[i - 1].isspace())]     # a run of blanks as one: each reading below would go through it anew (400 tabs: 27 s)
    text, out = "".join(said[i] for i in at), []
    begin, end, kinds, last, before = 0, 0, [], "", ""                           # of the phrase that is open
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup
        gap = text[end:m.start()] if kinds else None
        joined = False
        if gap is not None:
            if kind == "day" and gap.isspace() and _A_YEAR.fullmatch(before) and _OF_THE_YEAR.fullmatch(m[0]):
                joined = True
            elif _TO.fullmatch(gap):
                joined = kind not in ("day", "date", "weekday") or gap.strip() not in ("부터", "에서") or _AN_END.match(text, m.end()) is not None
            elif _AND.fullmatch(gap):
                joined = kind in ("clock", "part") and last in ("clock", "part", "zone") or kind == "weekday" and "weekday" in kinds         # "9시~12시, 14시~18시"; "간밤, 오늘" are two
            elif last == "part" and kind in ("clock", "part") and _FOR_IT.fullmatch(gap):
                joined = True
            elif _BESIDE.fullmatch(gap) or last == "zone" and _BY_ZONE.fullmatch(gap) or last in ("day", "date", "weekday") and kind in ("clock", "part") and _NAMES.fullmatch(gap):
                joined = (kind in ("clock", "part") and (last in ("day", "date", "weekday") or last == "part" and "clock" not in kinds)
                          or kind == "part" and last == "part" or kind == "zone" and last in ("clock", "day", "date", "part", "length")
                          or {kind, last} == {"date", "weekday"} or kind == last == "weekday" or kind == "length" and last in ("day", "date") or m[0].startswith("하루") and last in ("day", "date", "weekday")
                          or last == "zone" and kind == "clock" and kinds.count("clock") == 0)
        if joined:
            end, last = m.end(), kind
            kinds.append(kind)
        else:
            if kinds:
                out.append(Phrase(at[begin], at[end - 1] + 1, tuple(kinds)))
            begin, end, kinds, last = m.start(), m.end(), [kind], kind
        before = m[0]
        closed = _ENDED.match(text, end)
        if closed:
            end = closed.end()
    if kinds:
        out.append(Phrase(at[begin], at[end - 1] + 1, tuple(kinds)))
    return out


_NOT_THAT = re.compile(r"\s*(?:하루|시간|것|거|건)?\s*(?:만은|만|은|는|이|가|을|를)?\s*(?:이외(?:에는?|의)?|외에는?|말고|빼고|빼면|뺀|제외(?:하고|하면|한)?|대신|아니라|아니고|아닌)(?![가-힣])\s*,?\s*")


def set_aside(text: str) -> str:
    """The sentence without the days it sets aside ("어제 말고 간밤"). Hours, parts of a day and days of each week that are left out stay: the readers know, or say, what is left."""
    said, text = text or "", _one_blank(text)
    out, at = "", 0
    for p in phrases(text):
        down = _NOT_THAT.match(text, p.end) if set(p.kinds) <= {"day", "date", "weekday"} and p.start >= at else None
        if down:
            out, at = out + text[at:p.start], down.end()
    return out + text[at:] if at else said


def leaves_out_hours(text: str) -> bool:
    """Whether hours or days said by name are left out ("업무 시간 빼고 지난달 …"): the readers of before gave the very hours left out."""
    text = _one_blank(text)
    return any(set(p.kinds) <= {"day", "date", "weekday", "part"} and p.kinds[-1] == "part" and _NOT_THAT.match(text, p.end) for p in phrases(text))


# "지금" is a time, unless it only hurries: with nothing behind it but the asking, up to the end ("간밤 에러 로그 지금 보여줘", "… 원인 지금 당장 알려줘"). Told the other way
# round, by the words that may be asked of now, "… 로그 지금은 괜찮아?" was read as last night's.
# "최근 것부터" is an order, "최근 10건" a number of lines.
_HURRIES = re.compile(r"\s*(?:것|거|순)\s*(?:부터|으로|대로)|\s*\d+\s*(?:건|줄|개(?!월))|(?:\s*(?:바로|당장|좀|빨리|얼른|한번))*\s*(?:(?:보여|알려|정리해|찾아|말해|분석해|확인해|조회해|요약해|설명해|뽑아)\s*(?:줘(?:요)?|주세요|줄래(?:요)?|봐(?:줘)?|주십시오)?|줘(?:요)?|주세요|(?:볼|알)\s*수\s*있(?:어|나|을까|나요|어요|을까요|습니까))[\s.?!~]*$")
_A_STEP = re.compile(r"\s*(?:단위|간격|마다|씩|주기)")                                   # "5분 단위로": how the values are cut. "24시간 평균" is of a day
# When something was done to a thing, or was so with it, and nothing more: the time is not the one asked of ("닷새 전에 패치한 esx08 알림", "… 느렸던 esx08 알림" are of now).
# A time with "에", then words that end as they do before a noun (-ㄴ, -ㄹ, 던), then that noun. Of what happens itself it is asked: "간밤에 발생한 esx08 에러", "간밤에 심각한 알림".
_BY = r"\s*(?:쯤|경)?\s*(?:(?:이후|이전|이내|사이|동안|도중|중|후|전)(?=\s*에))?\s*"                        # "업무 시간 이후에 패치한", "오전 중에 꺼진"
_DEED = re.compile(_BY + r"에?\s+(?!생성(?:된|한)\s+(?:에러|오류|로그|알림|알람|경보|이벤트|메시지)(?!\s*(?:에러\s*)?(?:로그\s*)?(?:서버|파티션|정책|정의|규칙|설정|수집)))(?:새로\s+)?(?:(?:업그레이드|패치|점검|교체|설치|재부팅|재시작|재기동|배포|추가|변경|작업|이전|마이그레이션|업데이트|등록|생성|구매|도입|증설|구축|이관|복구)\s?(?:한|된|했던|됐던|시킨|할|될)"
                   r"|만든|만들어진|산|옮긴|바꾼|켠|끈|올린|띄운|넣은)\s+\S")
_THEN = re.compile(_BY + r"에(?:는|도)?\s+")
_HAPPENED = re.compile(r"(?:발생(?:한|했던|된)|난|났던|뜬|떴던|생긴|나온|울린|터진|올라온|찍힌|쌓인|남은|기록된)$")
_WHAT_HAPPENS = re.compile(r"에러|오류|경고|심각|치명|중요|주요|로그|알림|알람|경보|이벤트|장애|이슈|문제|메시지|기록|내역|원인|드롭|(?i:cpu|gpu|mem|error|alert|alarm|event|log)|메모리|사용[률량]|추이")

_HOW_MUCH, _ANY = re.compile(r"(?:높은|낮은|많은|적은|큰|작은)$"), re.compile(r"호스트|서버|클러스터|데이터스토어|가상\s*머신|(?i:vms?)(?![a-z0-9_-])|것|곳")     # "간밤에 CPU 높은 호스트": which it was, that night

# Nouns that end as a verb does before a noun: the night of "간밤에 로그인 실패 로그" was lost. Named one by one, for a word that is not here may be a verb ("손댄", "줄인", "나눈"), and told by its verbs the list was never whole.
_ENDS_LIKE_A_VERB = re.compile(r"로그인|보안|부산|인천|대전|울산|수원|용인|천안|안산|일산|군산|아산|오산|익산|과천|이천|순천|춘천|당진|울진|시간|기간|공간|구간|중간|기준|표준|일반|관련|전원|자원|화면|회선|전산|생산"
                               r"|다운|버전|도메인|토큰|(?:세|파티|커넥|트랜잭|애플리케이|솔루|하이퍼비)[션전]")
_ABOUT = re.compile(r"(?:[\w)-]*[0-9A-Za-z)]|지금|현재|[가-힣]*(?:로그|알림|알람|경보|에러|오류|이벤트|장애|이슈|문제|원인|서버|호스트))[은는]$")                                           # "간밤에 esx08은 어땠어?", "간밤 알림은 esx08만": no verb


def _done_to_a_thing(text: str, end: int) -> bool:
    if _DEED.match(text, end):
        return True
    m = _THEN.match(text, end)
    words = text[m.end():m.end() + 80].split()[:4] if m else []
    for n, word in enumerate(words[:-1]):
        if "가" <= word[-1] <= "힣" and ((ord(word[-1]) - 0xAC00) % 28 == 4 or word[-1] in "던할될") and not _ENDS_LIKE_A_VERB.fullmatch(word) and not _ABOUT.match(word):            # -ㄴ, 던, -ㄹ
            return not (word in ("어떤", "모든", "이런", "그런", "다른", "무슨") or n == 0 and _HAPPENED.search(word) or _WHAT_HAPPENS.match(words[n + 1])
                        or _HOW_MUCH.search(word) and _ANY.match(words[n + 1]))
    return False


# The same with no "에", right behind the time and of a thing called by its name. Of a few words only, all of them over: "간밤 기준 esx08", "간밤 심각한 esx08 알림" are of that time.
_SO_BESIDE = re.compile(r"\s+(?:\S*던|죽은|꺼진|멈춘|끊긴|고친|(?:장애|문제|이상)\s+(?:난|났던|생긴|있던))\s+(?=[\w.-]*\d)")


def so_with_a_thing(text: str) -> bool:
    """Whether alerts are asked for of a thing that was so at the one time said ("닷새 전 느렸던 esx08 알림"). Of a cause it is that very time that is asked ("월요일 장애 난 esx08 원인")."""
    text = _one_blank(text)
    every = times(text)
    return (len(every) == 1 and set(every[0].kinds) <= {"day", "part"} and bool(_SO_BESIDE.match(text, every[0].end)) and re.search(r"알림|알람|경보|(?<![a-z])(?:alert|alarm)", text, re.I) is not None
            and not re.search(r"원인|이유|왜|때문|해결|조치|(?<![a-z])(?:why|cause)(?![a-z])", text, re.I))


def times(text: str) -> List[Phrase]:
    """The phrases that say a time: not a step of the values, not a "지금" that only hurries."""
    return [p for p in phrases(text) if not (set(p.kinds) == {"length"} and _A_STEP.match(text, p.end) or set(p.kinds) == {"now"} and _HURRIES.match(text, p.end))]


def _one_blank(text: str) -> str:
    return re.sub(r"\s{2,}", " ", text or "")


def one_time(text: str) -> bool:
    """Whether the sentence is read with the words learnt lately: it says one time or none, and that one is not when something was done to a thing."""
    text = _one_blank(text)
    every = times(text)
    return not every or len(every) == 1 and not _done_to_a_thing(text, every[0].end)


def two_compared(text: str) -> bool:
    """Of a sentence that compares: whether its two times are the two it sets against each other. A third, or one of something done to a thing, is of neither."""
    text = _one_blank(text)
    every = times(text)
    return len(every) <= 2 and not any(_done_to_a_thing(text, p.end) for p in every)


def than(text: str) -> str:
    """The time it is set against, "" if none ("오늘 CPU 어제보다 높아?": "어제"): not "살펴보다가", nor "esx09보다"."""
    text = _one_blank(text)
    return next((text[p.start:p.end] for p in phrases(text) if re.match(r"\s*(?:에|의|때|것|거|같은\s?시간|같은\s?기간|\s)*보다(?!가)", text[p.end:])), "")


def more_than_then(text: str) -> bool:
    return bool(than(text))
