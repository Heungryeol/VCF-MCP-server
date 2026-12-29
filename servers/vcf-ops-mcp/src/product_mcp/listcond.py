"""거르지 않은 목록이 첫 줄에 말해야 하는 조건: "재부팅할 호스트 목록" 에 네 대가 다 나가면 네 대가 다 재부팅할 호스트로 읽힌다(159 12-24).

허용 목록이다. 아는 말을 지우고 남는 것을 조건이라 했더니 조건 없는 목록 문장 209개 중 141개("호스트 목록 확인해줘", "우리 회사 호스트 목록")에
헛말이 붙었다(#1188 QA). 그래서 종류 낱말을 바로 앞에서 꾸미는 말 가운데 조건임이 분명한 꼴만 읽고, 모르는 말에는 아무 말도 하지 않는다.

The condition a list that was not filtered has to name. An allow-list: calling every word left over a condition put the remark on 141 of
209 plain list sentences, so only shapes that are plainly conditions, right before the kind word, are read; an unknown word says nothing.
"""
import re

from .scope import without_name_filter

_LIST = re.compile(r"목록|리스트|명단|(?<![a-z])list(?![a-z])", re.I)
_KIND = re.compile(r"가상\s*머신|데이터\s*스토어|호스트|서버|클러스터|브이엠|저장소|(?<![a-z0-9_.-])(?:vms?|esxi?|hosts?|servers?|datastores?|clusters?)(?![a-z0-9_.-])", re.I)
# 꾸밈말과 종류 낱말 사이에 서는 말: "재부팅할 모든 ESXi 호스트". / Words standing between a modifier and the kind word.
_BETWEEN = re.compile(r"(?:모든|전체|전부|우리|물리|가상|esxi?|vsphere|vsan|vmware|vcf|그|이)", re.I)
_OS = r"(?:윈도우즈?|윈도|리눅스|우분투|센토스|레드햇|데비안|windows|linux|ubuntu|centos|rhel|red\s?hat|debian|suse)"

# 관형형("재부팅할", "만료된")은 이 동작·상태 낱말에만: 어간을 열어 두면 "담당하는", "정렬된", "보고할", "유용한" 이 조건이 된다. 부정("관리되지 않는")은 어느 낱말이든 조건이다.
# An adnominal verb counts for these words only: with the stem open "담당하는", "정렬된" and "유용한" became conditions. A negated one always does.
_DOING = (r"(?:점검|재부팅|리부팅|재시작|재기동|교체|패치|업그레이드|업데이트|마이그레이션|이전|이관|이동|백업|복제|복원|복구|삭제|제거|폐기|철거|퇴역|생성|추가|변경|증설|축소|확장|정지|중지|종료|셧다운|만료|방치|격리|암호화|해제|반납|회수"
          r"|손상|감염|분리|동기화)")
_BEING = r"(?:중요|부족|불안정|취약|노후|고장)"
_ENDS = re.compile(rf"(?:{_DOING}(?:할|한|될|된|되는|하는|했던|됐던)|{_BEING}(?:한|된)|노후화된|(?:배포|설치)(?:한|된|할|될))")
_WORDS = re.compile(
    r"끌|켤|지울|옮길|올릴|내릴|바꿀|버릴|줄일|늘릴|멈출|없앨|새|큰|작은|많은|적은|높은|낮은|느린|나쁜|바쁜|낡은|죽은|만든|옮긴|옮겨진|끊긴|끊어진|잠긴|멈춘|꺼진|켜진|느려진|고장난|버려진|오래된")
_MUST = re.compile(rf"(?:{_DOING}해|꺼|켜|옮겨|지워|바꿔|줄여|늘려|올려|내려|버려|없애|고쳐|비워|멈춰)야")
_STATE = re.compile(r"꺼져|켜져|멈춰|죽어|살아|잠겨|비어|끊겨|끊어져|[가-힣]*(?:중지|정지|만료|방치|격리|비활성화)(?:되어|돼)")
_OURS = re.compile(r"(?:우리|저희|내|제|저|나|네|회사|현재|여기|누|모두|시스템|환경)(?:가|이|는|은|에서)?")


def _modifier(words: list) -> int:
    """꾸밈말이 뒤에서 몇 낱말인가, 조건이 아니면 0. / How many words at the end are a condition; 0 when none."""
    last, before = words[-1], words[:-1]
    prev = before[-1] if before else ""
    if re.fullmatch(_OS, last, re.I):
        return 1
    if last in ("대상", "후보", "예정", "예정인", "대상인", "필요한"):
        named = prev and not _LIST.search(prev) and re.match(r"[가-힣]*(?:보고|조회|확인|관리|모니터링|감시|수집|내가|제가|우리)", prev) is None
        return 2 if named else 0
    if last in ("중인", "중"):
        return 2 if re.fullmatch(_DOING + "|실행|작동|대기", prev) else 0
    if last == "있는":
        return 2 if _STATE.fullmatch(prev) else 0
    if last in ("않은", "않는"):
        return 2 if re.search(r"지[는도]?$", prev) else 0
    if last == "없는":
        return 2 if re.search(r"[가-힣a-z]{2}", prev, re.I) and not re.search(r"수$|문제|이상|필요|중복|빠짐|누락|제한|남김|변경", prev) else 0
    if last in ("쓰는", "사용하는", "하는", "된", "되는") and prev in ("안", "못"):
        return 2 if last in ("쓰는", "사용하는") else min(3, len(before) + 1) if len(before) > 1 else 0       # "백업 안 된"
    if last == "되는" and re.fullmatch(_DOING + r"해도|꺼도|지워도|옮겨도", prev):
        return 2
    if last in ("할", "하는") and _MUST.fullmatch(prev):               # "점검해야 하는", "꺼야 할"
        return 2
    if last in ("할", "될", "된", "한") and re.fullmatch(_DOING + "[을를]?", prev):
        return 2
    if last in ("쓰는", "사용하는"):
        return 2 if re.search(r"[가-힣a-z]{2}(?:이|가|에서)$", prev, re.I) and not _OURS.fullmatch(prev) else 0
    if last[:2] in ("배포", "설치") and not prev:
        return 0                                                     # 있는 VM 은 다 배포된 VM 이다 / every VM there is was deployed
    if _WORDS.fullmatch(last) or _ENDS.fullmatch(last):
        return 1
    return 0


def _korean(text: str) -> str:
    end = _LIST.search(text)
    kinds = list(_KIND.finditer(text[:end.start()] if end else ""))
    if not kinds:
        return ""
    # "윈도우 VM 이름 목록" 도 VM 을 꾸민다. / The last kind word before the list word is the one listed.
    words = [w.strip("?.!,~\"'()") for w in text[:kinds[-1].start()].split()]
    said: list = []
    while words and len(said) < 6:
        if not said and _BETWEEN.fullmatch(words[-1]):
            words.pop()
            continue
        n = _modifier(words)
        if not n:
            break
        said[:0] = words[-n:]
        del words[-n:]
    return " ".join(said)


_EN_KIND = r"(?:virtual\s+machines?|vms?|(?:esxi?\s+)?hosts?|servers?|datastores?|clusters?)"
_EN_DONE = r"(?:re|un|de)?(?:created|deleted|added|removed|migrated|booted|started|patched|upgraded|updated|moved|cloned|suspended|stopped|retired|commissioned|replaced)"
_EN_TO = r"(?:reboot|restart|patch|upgrade|update|delete|remove|migrate|move|replace|retire|decommission|shut\s+down|power\s+(?:off|on)|back\s*up|fix|repair|evacuate|stop|start(?!\s+with)|clean\s+up|be\s+[a-z]+ed)"
_EN_FOR = r"(?:maintenance|patching|upgrade|migration|replacement|deletion|removal|decommissioning|(?:the\s+)?(?!(?:our|my|your|the|this|that)\s)[a-z]+\s+team(?!\s+[a-z]))"
_EN_BEFORE = re.compile(
    rf"(?<![\w.-])((?:(?:{_OS}|(?:new|old)(?!\s+{_EN_KIND}\s+list)|newest|oldest|idle|stale|unused|orphaned|abandoned|inactive|outdated|obsolete|expired|large|big|small|slow|busy|(?:recently\s+|newly\s+)?(?!updated){_EN_DONE})\s+)+){_EN_KIND}(?![\w.-])", re.I)
_EN_AFTER = re.compile(
    rf"(?<![\w.-]){_EN_KIND}\s+(?:list\s+)?(?:(?:that|which)\s+)?(?:(?:are|were|was|is|have\s+been|has\s+been)\s+)?"
    rf"(to\s+{_EN_TO}(?![a-z])"
    rf"|{_EN_DONE}(?![a-z])(?:\s+(?:last|this|before|after|since|in|on)\s+\w+|\s+(?:yesterday|today))?"
    rf"|for\s+{_EN_FOR}(?![a-z])"
    rf"|(?:needing|needs?|requiring|requires?)\s+(?:an?\s+)?[a-z]+)", re.I)


def _english(text: str) -> str:
    if not re.search(r"(?<![a-z])list(?![a-z])", text, re.I):
        return ""
    before, after = _EN_BEFORE.search(text), _EN_AFTER.search(text)
    return " ".join(" ".join(m.group(1).split()) for m in (before, after) if m)


def said(request: str) -> str:
    """목록 문장이 말한, 이름 조건 말고 분명한 조건("재부팅할", "윈도우"), 없으면 "". / The plain condition a list sentence says, else ""."""
    text = without_name_filter(request or "")
    return _korean(text) or _english(text)
