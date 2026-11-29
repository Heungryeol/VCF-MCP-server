"""Failed vMotion and migration tasks, as vCenter recorded them.

GSS runbook "vMotion" (2026-11-21). "실패한 vMotion 있어?", "최근 vMotion 실패 이력" and "bvx-dev vMotion 실패 이력" were
answered with the troubleshooting article (KB 376473) -- a way to fix a failure, for a question that asks whether there
was one; "vMotion 실패 내역 보여줘" and "실패한 마이그레이션 작업 보여줘" with "무엇의 목록인지 알려 주세요"; and "storage
vMotion 실패한 것 있어?" with a VM list. Nothing read the tasks, so a failed migration was known from the log
patterns alone.

What is read: vCenter's task history (TaskManager.CreateCollectorForTasks) filtered to the tasks that ended in error
within the window the sentence names (24 hours unless it says otherwise, at most 7 days -- the login-event answer's
window, vim_client.event_window). A task is a migration when its description id says so (VirtualMachine.migrate,
VirtualMachine.relocate, Drm.ExecuteVMotionLRO): the VM, when, who started it and the error vCenter kept. Read-only.

What is NOT in these values, and the answer says so: how many migrations succeeded (only failed tasks are asked for),
the source and destination host (the task record names the VM; the error text often names the hosts), and the cause
beyond the error text -- that is the logs' and the documents'.

실패한 vMotion·마이그레이션 작업. 실패로 끝난 작업만 읽는다. 성공 건수·출발/도착 호스트·원인 분석은 이 값에 없다.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("vcenter_mcp.vmotion_tasks")

Row = Dict[str, Any]

TASK_CAP = 500                  # failed tasks read for one answer, newest first
PAGE = 100                      # tasks per read of the collector
NEXT = ["vMotion 실패 해결 방법", "vMotion vmk MTU 보여줘"]
KEPT = "작업 기록 보존 기간 밖이면 보이지 않습니다"


# ------------------------------------------------------------------ which sentences
# A migration word, a failure word and a word that asks for the record (is there one, the list, how many, since
# when). Without the record word it is a symptom told ("vMotion 이 실패했어", "vMotion 실패") and stays the
# troubleshooting article's, as before; so do how to fix it, why, what it means, its logs and alarms, and the
# vMotion network's settings.
_MIGRATION = re.compile(r"v\s*-?\s*motion|브이\s*모션|v\s*모션|마이그레이션|이관|migrat(?:ion|ions|e|ed)", re.I)
_FAILED = re.compile(r"실패|(?<![a-z])fail(?:ed|ure|ures|s)?(?![a-z])|에러|오류|(?<![a-z])errors?(?![a-z])"
                     r"|안\s*(?:된|됐)|중단된|(?<![a-z])aborted(?![a-z])", re.I)
_RECORD = re.compile(r"있어|있나|있는|있습니까|있었|내역|이력|기록|목록|리스트|작업|(?<![a-z])tasks?(?![a-z])|보여|알려"
                     r"|몇\s*(?:건|번|개)|건수|횟수|최근|지난|오늘|어제|이번\s*주|시점|시각"
                     # "vMotion 실패 없지?", "실패가 없었는지 확인해줘", "failed vMotions in the last 7 days" (Q777-8).
                     r"|없지|없죠|없었|없나|확인|조회|찾아|체크\s*(?:해(?!야)|부탁|좀)"
                     r"|(?<![a-z])(?:list|show|recent|history|any|count|today|yesterday|last|past)(?![a-z])"
                     r"|this\s+(?:week|month)", re.I)
_NOT = re.compile(r"방법|절차|어떻게|해결|조치|복구|원인|이유|왜|(?<![a-z])(?:why|cause|how|fix|resolve|troubleshoot)(?![a-z])"
                  r"|뭐야|무엇|뜻|의미|이란|설명|(?<![a-z])kbs?(?![a-z])|문서|가이드|guide|매뉴얼"
                  r"|로그|(?<![a-z])logs?(?![a-z])|알림|알람|경보|(?<![a-z])(?:alerts?|alarms?)(?![a-z])|이벤트"
                  r"|그래프|차트|추이|추세|시간대별|(?<![a-z])(?:charts?|graphs?|trends?)(?![a-z])"
                  r"|네트워크|network|(?<![a-z])vmk\d*(?![a-z])|(?<![a-z])mtu(?![a-z])|서브넷|대역|설정|구성|요구\s*사항|호환"
                  r"|(?<![a-z])evc(?![a-z])|라이선스|licen[cs]e|권장|(?<![a-z])nsx|(?<![a-z])edge(?![a-z])|엣지"
                  r"|(?<![a-z])hcx(?![a-z])"
                  # What to do when one fails, and whether one would: a document's.
                  r"|(?:실패|안\s*되|에러\s*나|오류\s*나)\s*(?:하|나)?면|할\s*때|하는\s*경우|가능"
                  # A checklist for when one fails ("vMotion 실패했을때 알려줘", "vMotion 실패 확인 리스트") is the
                  # article's too (Q777r3-1). Only the two shapes whose every word is one the record is asked with
                  # (only_asks_the_record): the other checklist sentences have a word that is not ("시", "뭘", "점검").
                  r"|(?:했|났|됐)을\s*때|확인\s*(?:목록|리스트)", re.I)


# "마이그레이션" is also what moving a vCenter, an NSX-V estate, a host's networking to a VDS or a workload domain is
# called, and none of those is in the VM task record (HCX's are in HCX Manager, a VCSA migration's in the installer's
# log): "vCenter 마이그레이션 실패 이력" answered with the VM task table read as "none failed" (Q777-3). The word is this
# answer's only when what migrates is a VM: said with vMotion, said alone, or with one of these before it -- a VM
# word, the kind of move, a failure, record or time word, or a name (a digit or a hyphen in it). Anything else
# before it ("vCenter", "VDS", "워크로드 도메인", "VKS 클러스터") is another migration and stays where it went.
_VMOTION = re.compile(r"v\s*-?\s*motion|브이\s*모션|v\s*모션", re.I)
_MIGRATE_WORD = re.compile(r"마이그레이션|이관|migrat(?:ion|ions|e|ed)", re.I)
_MOVES_A_VM = re.compile(r"^(?:vms?|가상머신|가상시스템|머신|시스템|스토리지|storage|데이터스토어|스토어|datastores?|콜드|cold|라이브"
                         r"|live|drs|호스트|hosts?|compute|컴퓨트)$", re.I)
_OTHER_MIGRATION = re.compile(r"^(?:v2t|hcx|vds|vss|dvs|vks|tkg\w*|nsx\S*|vcf\w*|sddc|vcsa|vcenter\w*|psc|aria|ops|vrops|vra|vcd"
                              r"|p2v|v2v)$", re.I)
_PARTICLE = re.compile(r"(?:에서|으로|의|에|이|가|은|는|을|를|도|로|와|과|들)$")


_CROSS_SAID = re.compile(r"크로스|(?<![a-z])cross[\s-]*v\s*center|(?<![a-z])xvm(?![a-z])", re.I)


def migrates_a_vm(request: str) -> bool:
    """Whether the migration the sentence speaks of is a VM's (see above)."""
    text = request or ""
    if _VMOTION.search(text) or _CROSS_SAID.search(text):
        return True
    tokens = re.findall(r"[0-9A-Za-z가-힣._-]+", text)
    for i, token in enumerate(tokens):
        found = _MIGRATE_WORD.search(token)
        if not found:
            continue
        before = token[:found.start()]
        j = i - 1
        if before.endswith("간") or (not before and j >= 0 and tokens[j].endswith("간")):
            # "호스트 간·클러스터 간·vCenter 간 마이그레이션": between two of them, it is the VM that moves (Q777r2-7).
            # Between two switches it is not ("VSS 와 VDS 간", Q777r3-7): those names are not words the record is
            # asked with, and only_asks_the_record leaves such a sentence where it went.
            return True
        while not before and j >= 0:
            if not _PARTICLE.fullmatch(tokens[j]):         # "VM 의 마이그레이션": the particle is not the subject
                before = tokens[j]
            j -= 1
        word = _PARTICLE.sub("", before) or before
        if not word:
            return True
        if _OTHER_MIGRATION.match(word):
            return False
        return bool(_MOVES_A_VM.match(word) or _FAILED.search(word) or _RECORD.search(word)
                    or re.search(r"\d", word) or "-" in word)
    return True


# The record is asked for with a small vocabulary: what moved, that it failed, the record and its fields, a time, a
# name, and the words that ask. A sentence with any other word in it asks for something else -- "vMotion 실패 트러블슈팅
# 알려줘", "… 대처법 알려줘", "… 확인 포인트 알려줘" are the article's, and so were twenty more that a list of document
# words (_NOT) did not know: four rounds of adding to that list each left some out (Q777-6, r2, r3-1, r4-1). So the
# sentence is read the other way round: every word must be one known here, and one that is not leaves the sentence
# where it went before this answer existed.
_KNOWN_WORD = re.compile(
    # what moves, and between what
    r"v-?motions?|브이모션|v모션|svmotion|xvmotion|마이그레이션|이관|migrat(?:ion|ions|e|ed|ing)|스토리지|storage|콜드|cold"
    r"|라이브|live|컴퓨트|compute|drs|크로스|cross|vcenter|vms?|가상머신|가상|머신|데이터스토어|datastores?|데이터센터"
    r"|datacenters?|호스트|hosts?|클러스터|clusters?|esxi?|간|사이"
    # that it failed -- the word with a verb's ending, not with another noun stuck to it ("실패사례", "오류코드")
    r"|실패(?:한|한거|한것|한게|했[가-힣]*|된|됐[가-힣]*|난|났[가-힣]*|하는|해서|로)?|(?:에러|오류)(?:난|났[가-힣]*)?|난|났[가-힣]*|발생[가-힣]*"
    r"|안|된|됐[가-힣]*|중단된|끝난|fail(?:ed|ure|ures|s|ing)?|errors?|aborted|취소[가-힣]*|cancel(?:l?ed)?"
    # an order the answer refuses in its first line (_WRITE_ASKED)
    r"|삭제[가-힣]*|지워[가-힣]*|지우[가-힣]*|재시도[가-힣]*|다시|시도[가-힣]*|실행[가-힣]*|delete|remove|clear|retry"
    # the record and what it holds
    r"|내역|이력|기록|목록|리스트|작업|건(?:이야|인지|이나|인가|이에요|입니까|수)?|횟수|몇|번(?:이야|인지)?|개(?:야|인지)?|것|거|게|적"
    r"|총|tasks?|jobs?|list|history|records?|count|number|how|many|메시지|messages?|시각|시간|시점|언제|when|누가|who"
    # when -- only the words the window reader takes or that say no period of their own. A time of day, a weekend, a
    # weekday, "이틀" are not here: the patterns the answer reads them with take them out of the sentence first
    # (only_asks_the_record), so a time word the answer does not read is a word nobody knows (Q777r6-2).
    r"|최근|지난|지난주|지난달|오늘|어제|이번|금주|금일|올해|금년|작년|분기|주|주간|월간|연간|달|개월|일|일간|일주일"
    r"|하루|동안|전|부터|까지|이후|recent(?:ly)?|today|yesterday"
    r"|last|past|this|weeks?|months?|quarters?|years?|days?|hours?|minutes?|in|the|since|over|during|for|ago"
    # the words that ask
    r"|있[가-힣]*|없[가-힣]*|보여[가-힣]*|알려[가-힣]*|확인(?:해[가-힣]*|좀|바람|요망|부탁[가-힣]*)?|부탁[가-힣]*|줘|줘요|주세요"
    r"|줄래|좀|혹시|전체|모든|모두|다|전부|한|중|중에|중에서|조회[가-힣]*|찾아[가-힣]*|봐줘|봐주세요"
    r"|체크해(?:줘|줘요|주세요|봐|봐줘|줄래|줄래요)?|체크(?:좀|부탁[가-힣]*)?|방금|show|me|any|are|is|was|were|there|did|do|does|have|has"
    r"|had|been|of|all|a|an|on|at|from|and|or|please|what|which|that|with", re.I)
_WORD_PARTICLE = re.compile(r"(?:에서의|에서는|에서|에는|에도|으로|이랑|랑|하고|의|에|은|는|이|가|을|를|도|로|와|과|만|들|요|간)$")
_QUOTED = re.compile(r"'[^']{1,80}'|\"[^\"]{1,80}\"|`[^`]{1,80}`")


# A number that counts kinds or ranks, not tasks or time: "3가지", "top5", "Top-5", "2위" ask for a list out of a
# document (Q777r5-2).
_RANKED = re.compile(r"\d+\s*(?:가지|위|선)|top-?\d+", re.I)


def only_asks_the_record(request: str, name: str = "") -> bool:
    """Whether every word of the sentence is one the record is asked with (see above). Known besides: a number, the
    times the answer itself reads (unread_period's own patterns, so the two cannot drift apart; Q777r5-3), and a name
    -- a word with a digit in it, anything in quotes, the `name` argument, or a word with a hyphen or a dot that stands
    before the migration word ("bvx-dev vMotion 실패 이력"). After it such a word is as often an English compound
    ("vMotion 실패 best-practice 알려줘", "… trouble-shooting", "… pre-check" went to the table; Q777r5-1)."""
    text = _QUOTED.sub(" ", request or "")
    # "체크 리스트"·"체크 목록": a checklist, however it is spaced. The bare "체크" is a word of the record ("체크 좀 해줘"), and
    # "리스트"·"목록" are words of it, so the spaced form read as an ask for the table -- while "체크리스트" asks for a document
    # (#816 QA Q816-2).
    if re.search(r"체크\s*(?:리스트|목록)", text):
        return False
    for rx in (_WEEK_SAID, _PERIOD_OTHER, _PERIOD_MONTH, _PERIOD_CLOCK):
        text = rx.sub(" ", text)
    moved = _MIGRATION.search(text)
    # "관련" is a word of the record only where it joins what moved to that it failed ("vMotion 관련 실패 이력 보여줘"
    # was answered "과거 시점의 값은 vCenter API 가 제공하지 않아" -- of the very record this reads). After the failure
    # word it asks about them ("vMotion 실패 관련 알려줘": the article's; Q777r5-2, r6-3).
    failed = _FAILED.search(text)
    given = {part.strip().lower() for part in re.split(r"[,\s]+", name or "") if part.strip()}
    for found in re.finditer(r"[0-9A-Za-z가-힣._-]+", text):
        word = found.group(0).strip("._-")
        stem = _WORD_PARTICLE.sub("", word)
        if not word or not stem or word.lower() in given or stem.lower() in given:
            continue                                       # nothing but a particle, or the name that came beside it
        if _RANKED.fullmatch(word) or _RANKED.fullmatch(stem):
            return False
        if re.search(r"\d", word):
            continue                                       # a number, or a name with one
        if (re.search(r"[A-Za-z0-9가-힣][._-][A-Za-z0-9가-힣]", word) and not _VMOTION.fullmatch(word)
                and moved is not None and found.start() < moved.start()):
            continue                                       # a name before what moved: "bvx-dev", "esx.rainbow.lab"
        if stem == "관련" and failed is not None and found.start() < failed.start():
            continue                                       # "vMotion 관련 실패 이력": of the failures, not about them
        if not (_KNOWN_WORD.fullmatch(word) or _KNOWN_WORD.fullmatch(stem)):
            return False
    return True


def asks(request: str, name: str = "") -> bool:
    """"실패한 vMotion 있어?", "최근 vMotion 실패 이력", "지난 3일 vMotion 실패한 작업", "실패한 마이그레이션 작업 보여줘",
    "storage vMotion 실패한 것 있어?", "bvx-dev vMotion 실패 이력". `name` is the name argument that came with it."""
    text = request or ""
    return bool(_MIGRATION.search(text) and _FAILED.search(text) and _RECORD.search(text) and not _NOT.search(text)
                and migrates_a_vm(text) and only_asks_the_record(text, name))


# ------------------------------------------------------------------ collect
def _attr(obj: Any, *path: str) -> Any:
    for part in path:
        if obj is None:
            return None
        obj = getattr(obj, part, None)
    return obj


def is_migration(description_id: str) -> bool:
    d = (description_id or "").lower()
    return "migrate" in d or "relocate" in d or "vmotion" in d


def kind_of(description_id: str) -> str:
    """What the task did, with vSphere's own id in brackets: a host change, a relocation (a datastore or both), or
    one DRS started."""
    d = (description_id or "").lower()
    label = ("DRS 이동" if d.startswith("drm.") else "재배치" if "relocate" in d
             else "호스트 이동" if "migrate" in d or "vmotion" in d else "작업")
    return f"{label}({description_id})" if description_id else label


def _started_by(reason: Any) -> str:
    user = str(_attr(reason, "userName") or "")
    if user:
        return user
    kind = type(reason).__name__.lower() if reason is not None else ""
    return "예약 작업" if "schedule" in kind else "알람" if "alarm" in kind else "시스템" if kind else "-"


def task_row(info: Any, stamp) -> Row:
    """One TaskInfo as plain values."""
    when = _attr(info, "startTime") or _attr(info, "queueTime") or _attr(info, "completeTime")
    fault = _attr(info, "error", "fault")
    message = str(_attr(info, "error", "localizedMessage") or _attr(fault, "msg") or "").strip()
    task = str(_attr(info, "descriptionId") or "")
    if isinstance(when, datetime) and when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)        # pyVmomi hands over UTC
    return {"time": stamp(when), "_when": when if isinstance(when, datetime) else None,
            "vm": str(_attr(info, "entityName") or ""), "task": task, "migration": is_migration(task),
            "user": _started_by(_attr(info, "reason")),
            "error": " ".join(message.split()) or (type(fault).__name__ if fault is not None else ""),
            "_key": str(_attr(info, "key") or "")}


def collect_blocking(si: Any, vim: Any, hours: int, stamp=str, now: Optional[datetime] = None) -> List[Row]:
    """The tasks that ended in error in the last `hours`, newest first, at most TASK_CAP.

    The collector is read from its latest page backwards; a page that brings nothing new ends the read, so it stops
    whichever way the collector scrolls. A refused query comes back as [{"_error": ...}], never as "none".
    """
    now = now or datetime.now(timezone.utc)
    try:
        spec = vim.TaskFilterSpec()
        spec.time = vim.TaskFilterSpec.ByTime(beginTime=now - timedelta(hours=hours), endTime=now,
                                              timeType=vim.TaskFilterSpec.TimeOption.startedTime)
        spec.state = [vim.TaskInfo.State.error]
        collector = si.RetrieveContent().taskManager.CreateCollectorForTasks(filter=spec)
    except Exception as exc:                    # noqa: BLE001
        return [{"_error": f"{type(exc).__name__}: {getattr(exc, 'msg', '') or exc}"}]
    seen: Dict[str, Any] = {}
    capped = False
    try:
        try:
            collector.SetCollectorPageSize(PAGE)
        except Exception as exc:                # noqa: BLE001 - the default page size still reads
            log.info("failed tasks: page size not set (%s)", exc)
        page = list(_attr(collector, "latestPage") or [])
        repeats = 0
        while page:
            fresh = [t for t in page if str(_attr(t, "key") or id(t)) not in seen]
            for t in fresh:
                seen[str(_attr(t, "key") or id(t))] = t
            if not fresh:
                # The first read back may hand over the latest page again (where the collector stands after it is
                # made is not something the offline tests can know): one repeat is read past, a second ends it.
                repeats += 1
                if repeats > 1:
                    break
            else:
                repeats = 0
            if len(seen) >= TASK_CAP:
                capped = True
                break
            page = list(collector.ReadPreviousTasks(maxCount=PAGE) or [])
    except Exception as exc:                    # noqa: BLE001
        if not seen:
            return [{"_error": f"{type(exc).__name__}: {getattr(exc, 'msg', '') or exc}"}]
        log.info("failed tasks: read stopped after %d (%s)", len(seen), exc)
        capped = True
    finally:
        try:
            collector.DestroyCollector()
        except Exception:                       # noqa: BLE001
            pass
    rows = [task_row(t, stamp) for t in seen.values()]
    rows.sort(key=lambda r: r["_when"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)   # undated last
    if capped and rows:
        rows[0]["_capped"] = True
    return rows


# ------------------------------------------------------------------ answer
_COUNT_ASKED = re.compile(r"몇\s*(?:건|번|개)|건수|횟수|성공|전체|모든|(?<![a-z])(?:count|how\s+many|success\w*|all)(?![a-z])", re.I)


def _table(rows: List[Row]) -> str:
    if not rows:
        return ""
    cols = list(rows[0])
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(str(r[c]).replace("|", "/") for c in cols) + " |" for r in rows]
    return "\n".join(out)


_HOST_SHAPED = re.compile(r"(?<![a-z0-9])esxi?\d+[a-z0-9]*(?:\.[a-z0-9-]+)*", re.I)
_IP = re.compile(r"(?<![0-9.])\d{1,3}(?:\.\d{1,3}){3}(?![0-9.])")
_NOT_A_VM = re.compile(r"v\s*-?\s*motion|마이그레이션|migrat|v\s*center|vcsa|^(?:vms?|tasks?|작업|전체|all)$", re.I)


def _cut(text: Any, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


_WRITE_ASKED = re.compile(r"취소|삭제|지워|지우|재시도|다시\s*(?:시도|실행)|(?<![a-z])(?:cancel|delete|remove|clear|retry)(?![a-z])", re.I)
# Cancelled by a person. A vMotion the host gave up on says "canceled" too ("… was canceled because the amount of
# changing memory …"): that one is a failure with a cause, not somebody's choice (Q777r2-6).
_CANCELLED = re.compile(r"cancell?ed by (?:a |the )?user|requestcancell?ed|사용자.{0,8}취소", re.I)
_NETWORK_ERROR = re.compile(r"vmotion network|did not receive data|(?<![a-z])vmk\d*(?![a-z])|(?<![a-z])mtu(?![a-z])"
                            r"|network bandwidth|네트워크|failed waiting for data|195887179", re.I)
_EVC_ERROR = re.compile(r"(?<![a-z])evc(?![a-z])|cpuid|cpu is incompatible|hardware requirements"
                        r"|enhanced vmotion compatibility", re.I)
# What the document search is asked for by kind -- never the error text: the same words the chip asks with, so the
# chip and a bare "해결 방법 알려줘" open one article (Q777r3-2).
NETWORK_ABOUT = "vMotion 실패 해결 방법 vMotion network"
_PERIOD_LONG = re.compile(r"분기|올해|금년|작년|연간|주간|월간|(?:this|last)\s+(?:quarter|year)", re.I)
_SPACE_ERROR = re.compile(r"disk space|insufficient.*space|no space|공간", re.I)
# "주말" before "주": "이번 주말" read as "이번 주" left "말" behind, a word nobody knows, and the sentence went back to
# the article (Q777r6-1).
_WEEK_SAID = re.compile(r"(?:(?:이번|지난|저번)\s*)?주말|이번\s*주|지난\s*주|저번\s*주|금주|(?:this|last)\s+week", re.I)
# "저번"·"지난번" alone is one time before, which no window reads: said so, not taken as a word that means nothing
# ("저번 vMotion 실패 이력" was answered over 24 hours with no word of it; Q777r6-2).
_PERIOD_OTHER = re.compile(r"이번\s*달|한\s*달|그저께|그제|엊그제|[월화수목금토일]요일|this\s+month"
                           r"|저번(?!\s*(?:주|달))|지난\s*번|이틀|사흘|나흘|닷새|엿새|열흘|보름", re.I)
_PERIOD_MINUTES = re.compile(r"(\d+)\s*(?:분|minutes?|mins?)(?![a-z가-힣])", re.I)
_PERIOD_MONTH = re.compile(r"지난\s*달|저번\s*달|전\s*달|last\s+month", re.I)
# A time of day, in every word it is said with: "야간" was a known word with no note, "어젯밤"·"지난밤" were not seen
# at all (the 밤 inside them) and the commonest way to ask went to the article (Q777r6-2, r6-4).
_PERIOD_CLOCK = re.compile(r"\d{1,2}\s*시(?!간)|\d{1,2}:\d{2}|새벽|오전|오후|아침|저녁|점심\s*때?|야간|심야|어젯밤|간밤|지난\s*밤"
                           r"|(?:어제|오늘|그제|그저께|엊그제)\s*밤|(?<![가-힣])밤", re.I)


def unread_period(request: str) -> str:
    """A note for a period the window reader does not read and says nothing of: minutes, "지난달", a time of day
    ("지난 30분 vMotion 실패" was answered over 24 hours with no word that 30 minutes was asked; Q777-6)."""
    text = request or ""
    found = _PERIOD_MINUTES.search(text)
    if found:
        return f"요청 {found.group(1)}분 → 분 단위는 읽지 못함"
    if _PERIOD_MONTH.search(text):
        return "요청 지난달 → 달 단위는 읽지 못함"
    if _PERIOD_CLOCK.search(text):
        # A day the window does not read, said beside the time of day: "그제 저녁" named only the time and dropped the day
        # (#764 K-58, Q777r7-1).
        day = _PERIOD_OTHER.search(text)
        if day:
            return f"요청 {' '.join(day.group(0).split())} → 읽지 못함 · 요청한 시각 범위는 읽지 못함"
        return "요청한 시각 범위는 읽지 못함"
    other = _PERIOD_OTHER.search(text) or _PERIOD_LONG.search(text)
    if other:
        return f"요청 {' '.join(other.group(0).split())} → 읽지 못함"
    return ""


def window_for(request: str, hours: int, note: str) -> Tuple[int, str]:
    """The window and its note after the periods the shared reader does not read: "이번 주·지난주·금주·주말" are read
    as the seven days the record is asked for at most; a month, "그저께" and a weekday get a note that they were not
    read ("이번 주 vMotion 실패 이력" was answered over 24 hours with no word of it; Q777r2-3)."""
    if note:
        return hours, note
    week = _WEEK_SAID.search(request or "")
    if week and hours == 24 and not _PERIOD_MINUTES.search(request or ""):
        return 168, f"요청 {' '.join(week.group(0).split())} → 지난 7일로 조회"
    return hours, unread_period(request)


def remedy(row: Row) -> Dict[str, Any]:
    """What may be said of the newest failure's remedy: {"about", "fixed", "next", "tail"}.

    `about` is what a "해결 방법 알려줘" after the answer searches the documents for; `fixed` is what it answers
    instead when no search should be made. A search by the error text opened an unrelated article under most errors,
    headed with the error as if it were its remedy (a permission refusal -> the vMotion-network article; Q777r2-2):
    only the kinds with a document that fits are searched, and a cancelled task has nothing to fix."""
    error = str(row.get("error") or "").strip()
    quoted = _cut(error, 70)
    # The log lines of that VM's failure: the next step whatever the error is (the gateway sends it to the log search).
    logs = [f"{row['vm']} vMotion 실패 로그 보여줘"] if row.get("vm") else []
    if error and _CANCELLED.search(error):
        return {"about": "", "next": [],
                "fixed": "가장 최근 실패는 사용자가 취소한 작업이라 고칠 것이 없습니다 — 옮기려면 작업을 다시 실행합니다.",
                "tail": "사용자가 취소한 작업은 고칠 것이 없습니다."}
    if _NETWORK_ERROR.search(error):
        return {"about": NETWORK_ABOUT, "fixed": "", "next": list(NEXT),
                "tail": "원인은 \"vMotion 실패 해결 방법\"(문서)이나 로그로."}
    if _EVC_ERROR.search(error):
        return {"about": "vMotion EVC CPU 호환성", "fixed": "", "next": ["해결 방법 알려줘"] + logs,
                "tail": "원인은 \"해결 방법 알려줘\"(EVC·CPU 호환 문서)나 로그로."}
    if _SPACE_ERROR.search(error):
        return {"about": "", "next": ["여유 공간이 가장 적은 데이터스토어 3개"] + logs,
                "fixed": (f"이 오류('{quoted}')는 데이터스토어 공간 부족입니다. 맞는 조치 문서는 찾아 두지 않았습니다 — 대상 "
                          "데이터스토어의 여유 공간을 확인합니다(\"여유 공간이 가장 적은 데이터스토어 3개\")."),
                "tail": "대상 데이터스토어의 여유 공간을 확인합니다(\"여유 공간이 가장 적은 데이터스토어 3개\")."}
    said = f"이 오류 문구('{quoted}')" if error else "오류 문구가 없는 이 실패"
    return {"about": "", "next": logs,
            "fixed": f"{said}에 맞는 문서를 찾지 못했습니다 — 오류 문구 그대로와 로그를 보세요.",
            "tail": "이 오류에 맞는 문서는 찾아 두지 않았습니다 — 오류 문구와 로그로 확인합니다."}


def solution_about(row: Row) -> str:
    """What a "해결 방법 알려줘" after the answer should search the documents for: the failure as vCenter worded it.
    The question itself ("bvx-testvm01 vMotion 실패 이력") opened the vMotion-network article under a disk-space
    error (Q777-4)."""
    error = _cut(str(row.get("error") or ""), 120).rstrip("…")
    # "vMotion" and the error alone: with "실패" beside it the search leaned back to the vMotion-network article.
    return f"vMotion {error}".strip() if error else ""


_NAME_SHAPED = re.compile(r"(?<![a-z0-9._-])[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)+(?![a-z0-9_-])", re.I)


def names_asked(rows: List[Row], request: str, name: str, asked: str = "",
                known_vms: Optional[Iterable[str]] = None) -> Tuple[List[str], List[str], List[str]]:
    """(VMs of the failed tasks, VMs of the inventory with no failed task, names not known to be a VM) that the
    question is about. One name is named_vm's reading. Two or more in the sentence are each read: the longest alone
    was answered and the other VM's failure was nowhere in the answer ("A 랑 B vMotion 실패 이력"; Q777r2-1)."""
    vm, unsure = named_vm(rows, request, name, asked, known_vms)
    failed = {str(r.get("vm") or "").lower(): str(r.get("vm") or "") for r in rows if r.get("vm")}
    single = ([vm] if vm and vm.lower() in failed else [], [vm] if vm and vm.lower() not in failed else [],
              [unsure] if unsure else [])
    given = (name or "").strip()
    # The name argument may hold several ("A, B") and the sentence may name another VM beside it: all are read
    # (name `bvx-testvm00` with "bvx-testvm01 vMotion 실패 이력" answered the first alone; Q777r3-4).
    parts = [p for p in re.split(r"\s*(?:,|;|\s이?랑\s|\s(?:와|과|및|and)\s|&)\s*", f" {given} ") if p.strip()] \
        if given and not _NOT_A_VM.search(given) else []
    parts = [p.strip() for p in parts]
    low = (request or "").lower()
    spelled = sorted((low.find(v.lower()), v) for v in failed.values()
                     if re.search(rf"(?<![a-z0-9._-]){re.escape(v.lower())}(?![a-z0-9_-])", low))
    words = [failed.get(p.lower(), p) for p in parts]
    for word in [v for _, v in spelled] + [f.group(0) for f in list(_NAME_SHAPED.finditer(request or ""))
                                           + list(_HOST_SHAPED.finditer(request or "")) + list(_IP.finditer(request or ""))]:
        # A whole word each: "app-db1" beside "app-db10" is another VM (it was dropped as a part of the longer name;
        # Q777r3-3). Only a host's short name beside its own FQDN is the same thing said twice.
        if not _NOT_A_VM.search(word) and word.lower() not in [w.lower() for w in words] \
                and not any(w.lower().startswith(word.lower() + ".") for w in words):
            words.append(word)
    if len(words) < 2:
        return single
    known = {str(v).lower(): str(v) for v in (known_vms or [])}
    hit = [failed[w.lower()] for w in words if w.lower() in failed]
    calm = [known[w.lower()] for w in words if w.lower() not in failed and w.lower() in known]
    rest = [w for w in words if w.lower() not in failed and w.lower() not in known]
    return hit, calm, rest


def needs_inventory(raw: List[Row], request: str, name: str, asked: str = "") -> bool:
    """Whether the VM names of the inventory are needed to read the names of the question: not when the read failed,
    not when no name was said, not when every name is a failed task's VM already."""
    rows = [r for r in raw or [] if isinstance(r, dict)]
    if any(r.get("_error") for r in rows):
        return False
    hit, calm, rest = names_asked([r for r in rows if r.get("migration")], request, name, asked, None)
    return bool(calm or rest)


def _closed(word: str) -> bool:
    """Whether the name ends in a consonant as it is read: "app-db1" (일), not "bvx-testvm02" (이). A Latin letter is
    read too many ways to tell ("lab", "prod", "a"): it keeps the particle the lines had before (은, 이)."""
    last = (word or " ").rstrip("'\"")[-1:].lower() or " "
    if "가" <= last <= "힣":
        return bool((ord(last) - 0xAC00) % 28)
    return last not in "2459"


def _topic(word: str) -> str:
    """은 or 는 after a name: "app-db1 은", "bvx-testvm02 는"."""
    return "은" if _closed(word) else "는"


def _subject(word: str) -> str:
    """이 or 가 after a name: "'app-db1' 이 VM 인지", "'bvx-testvm02' 가 VM 인지"."""
    return "이" if _closed(word) else "가"


def named_vm(rows: List[Row], request: str, name: str, asked: str = "",
             known_vms: Optional[Iterable[str]] = None) -> Tuple[str, str]:
    """(the VM the question is about, the name that could not be taken for one).

    The task record carries the VM and neither host nor cluster, so a name narrows the answer only when it is a VM:
    one of the failed tasks' VMs, or a VM of the inventory (`known_vms`; None when it was not read). Any other name
    -- a host ("ks-esxi-01", an FQDN, an IP), a cluster, a misspelling -- comes back as the second value and the
    answer shows every VM's failures and says so: "ks-esxi-01: 실패한 vMotion 없음" over two VMs' failures was said of
    a host (Q777-1). `asked` is the name the caller lifted from the sentence when no name argument came (Q777-2)."""
    failed = {str(r.get("vm") or "").lower(): str(r.get("vm") or "") for r in rows if r.get("vm")}
    given = (name or "").strip()
    if _NOT_A_VM.search(given):
        given = ""
    if given.lower() in failed:
        return failed[given.lower()], ""
    low = (request or "").lower()
    if not given:
        for vm in sorted(failed.values(), key=len, reverse=True):
            if re.search(rf"(?<![a-z0-9._-]){re.escape(vm.lower())}(?![a-z0-9_-])", low):
                return vm, ""
    host = _HOST_SHAPED.search(request or "") or _IP.search(request or "")
    word = given or (asked or "").strip() or (host.group(0) if host else "")
    if not word or _NOT_A_VM.search(word):
        return "", ""
    known = {str(v).lower(): str(v) for v in (known_vms or [])}
    if word.lower() in known:
        return known[word.lower()], ""
    return "", word


def answer(raw: List[Row], request: str, name: str, window: Tuple[int, str], cap: int,
           known_vms: Optional[Iterable[str]] = None, asked: str = "") -> Dict[str, Any]:
    """The reply for the failed tasks read: the first line, the table of failed migrations (newest first), what was
    not read. `window` is (hours, note) as the read used it; `known_vms` the inventory's VM names (None when not
    read) and `asked` the name lifted from the sentence, for named_vm."""
    used = {"source": "vsphere-sdk", "query": "failed_tasks(migration)"}
    hours, note = window
    span = f"지난 {hours // 24}일" if hours % 24 == 0 and hours > 24 else f"지난 {hours}시간"
    span += f"({note})" if note else ""
    error = next((r.get("_error") for r in raw or [] if isinstance(r, dict) and r.get("_error")), "")
    if error:
        return {"error": "vim_request_failed", "detail": str(error), "used": used,
                "headline": f"{span} 작업 이력을 읽지 못했습니다: {str(error)[:90]}.",
                "note": "Reply with `headline` only. Do not say there were no failed migrations."}
    tasks = [r for r in raw or [] if isinstance(r, dict)]
    moves = [r for r in tasks if r.get("migration")]
    hit, calm, unsure = names_asked(moves, request, name, asked, known_vms)
    # Narrowed to the VMs named -- unless a name could not be taken for a VM and none of them has a failure: then
    # every VM's failures are shown, and that is said.
    vms = [] if (unsure and not hit) else hit + calm
    wanted = {v.lower() for v in vms}
    vm = ", ".join(hit or calm) if vms else ""
    mine = [r for r in moves if str(r.get("vm") or "").lower() in wanted] if vms else moves
    # The other failures counted beside the migrations: this VM's when the answer is one VM's -- "다른 종류의 실패
    # 작업은 1건" under bvx-testvm01 was another VM's snapshot (Q777-5).
    others = len([r for r in tasks if not r.get("migration")
                  and (not vms or str(r.get("vm") or "").lower() in wanted)])
    other_said = f" 같은 기간 {vm + ' 의 ' if vm else ''}다른 종류의 실패 작업은 {others}건." if others else ""
    capped = any(r.get("_capped") for r in tasks)
    tail = []
    if capped:
        tail.append(f"❗ 실패 작업이 {TASK_CAP}건 상한을 넘어 최신 {len(tasks)}건만 읽었습니다 — 더 오래된 실패는 빠졌을 수 있습니다.")
    if _COUNT_ASKED.search(request or ""):
        tail.append("실패로 끝난 작업만 읽어, 성공한 vMotion 건수는 세지 않았습니다.")
    who = f"{vm}: " if vm else ""
    if _WRITE_ASKED.search(request or ""):
        # An order, answered with the record: said, so the table is not read as "done" (Q777-7).
        who = "읽기 전용이라 작업을 취소·삭제·재시도하지 않습니다(실패로 끝난 작업은 취소할 것이 없습니다). 아래는 기록. " + who
    if unsure:
        # Said before anything else: what follows is every VM's, not this name's. The read-only sentence stays
        # behind it (it was overwritten; Q777r2-5).
        quoted = ", ".join(f"'{u}'" for u in unsure)
        if vms and known_vms is None:
            # Not read is not "not a VM": a real VM was told it was no VM's name (Q777r4-3).
            who = f"{quoted} {_subject(unsure[-1])} VM 인지 확인하지 못해(VM 목록 읽기 실패) 뺐습니다. " + who
        elif vms:
            who = f"{quoted} {_topic(unsure[-1])} VM 이름으로 확인되지 않아 뺐습니다. " + who
        elif known_vms is None:
            # The inventory was not read: that is what is not known, not that the name is a host's (Q777r2-4).
            who = f"{quoted} {_subject(unsure[-1])} VM 인지 확인하지 못해(VM 목록 읽기 실패) 전체 VM 의 것을 보입니다. " + who
        else:
            who = (f"{quoted} {_topic(unsure[-1])} VM 이름으로 확인되지 않아 전체 VM 의 것을 보입니다(작업 기록에는 호스트·클러스터가 없어 "
                   "그 이름으로는 가르지 못합니다). ") + who
    # A VM of the inventory named beside one that failed: said, or its silence reads as "not asked".
    calm_said = (f" {', '.join(calm)} {_topic(calm[-1])} 이 기간 실패한 vMotion·마이그레이션 없음."
                 if calm and (hit or unsure) else "")
    if not mine:
        head = f"{who}{span} 실패한 vMotion·마이그레이션 작업 없음"
        if vm and moves:
            head += f" (같은 기간 다른 VM 의 실패 {len(moves)}건은 있음)."
        else:
            head += f" (조회한 기간에 기록 없음; {KEPT})."
        head += calm_said + other_said
        reply = " ".join([head] + tail)
        return {"status": "ok", "ok": True, "reply": reply, "used": used, "next": list(NEXT),
                "note": "Print `reply` verbatim. One call answered it."}
    vms_count = len({r.get("vm") for r in mine})
    first = mine[0]
    one = len(hit) == 1 and bool(vms)
    head = (f"{who}{span} 실패한 vMotion·마이그레이션 작업 {len(mine)}건" + ("" if one else f"(VM {vms_count}대)")
            + f" — 가장 최근 {'' if one else str(first.get('vm') or '?') + ' '}{first.get('time')}: "
            + f"{_cut(first.get('error') or '오류 문구 없음', 90)}")
    head += "" if head.endswith((".", "…")) else "."
    cancelled = len([r for r in mine if _CANCELLED.search(str(r.get("error") or ""))])
    if cancelled:
        # A task its user cancelled ends in error too (RequestCanceled) and is in the count.
        head += f" 이 중 {cancelled}건은 사용자가 취소한 작업."
    head += calm_said + other_said
    # What may be said of the newest failure's remedy, by the kind of error it is.
    cure = remedy(first)
    nexts = list(cure["next"])
    table = [{"시각": r.get("time") or "-", "VM": r.get("vm") or "-", "종류": kind_of(str(r.get("task") or "")),
              "실행": r.get("user") or "-", "오류": _cut(r.get("error") or "-", 140)} for r in mine]
    tail.append("출발·도착 호스트는 작업 기록에 없어 오류 문구로만 보입니다. " + cure["tail"])

    def build(keep: int, lines: List[str]) -> Dict[str, Any]:
        first_line = head + (f" 표시 {keep}/{len(table)}(최신 순) — 이어보기 없음, VM 이름을 붙여 다시 물어 주세요."
                             if keep < len(table) else "")
        reply = "\n\n".join(b for b in (first_line, _table(table[:keep]), " ".join(lines)) if b)
        out = {"status": "ok", "ok": True, "reply": reply, "used": used,
               "solution_about": cure["about"], "solution_fixed": cure["fixed"],
               # What a nameless "왜 실패했어?" after this answer is told (Q777r4-2).
               "solution_why": why_said(first, cure),
               "solution_why_next": [f"{first['vm']} vMotion 실패 로그 보여줘"] if first.get("vm") else [],
               "note": "Print `reply` verbatim, the whole table. One call answered it."}
        if nexts:
            out["next"] = list(nexts)
        return out

    def size(value: Dict[str, Any]) -> int:
        return len(json.dumps(value, ensure_ascii=False, indent=2))
    keep, lines = len(table), list(tail)
    out = build(keep, lines)
    while len(lines) > (1 if capped else 0) and size(out) > cap:
        lines.pop()                              # the fixed lines go first; the cap warning stays
        out = build(keep, lines)
    while keep > 1 and size(out) > cap:
        keep -= 1
        out = build(keep, lines)
    return out


_WHY_ASKED = re.compile(r"왜\s*(?:실패|안\s*(?:됐|된|돼)|에러|오류)|(?:실패|에러|오류)\s*(?:한\s*|의\s*)?(?:이유|원인|사유)"
                        r"|(?<![a-z])why\s+did\s+(?:it|that|they)\s+fail", re.I)


_WHY_FILLER = re.compile(r"그럼|그러면|그건|그게|이건|이게|방금|그|이|거야|거지|건데|건가|거|했어요?|했는지|했나요?|했지|했을까|한|된"
                         r"|어|어요|나요|는지|을까|분석\S*"
                         r"|됐어요?|인지|이야|야|요|은|는|가|도|뭐야|뭔데|뭐지|알려\S*|설명\S*|말해\S*|좀|줘|주세요"
                         r"|did|it|that|they|fail(?:ed)?|please", re.I)


def asks_why(request: str) -> bool:
    """"왜 실패했어?", "실패 이유는?", "why did it fail?": the cause of what the answer before showed, with no subject
    of its own. "vMotion 왜 실패했어?" and "백업이 왜 실패했어?" name their subject and stay where they went."""
    text = (request or "").strip()
    if not text or not _WHY_ASKED.search(text):
        return False
    rest = re.findall(r"[0-9A-Za-z가-힣._-]+", _WHY_ASKED.sub(" ", text))
    return all(_WHY_FILLER.fullmatch(word) for word in rest)


def why_said(row: Row, cure: Dict[str, Any]) -> str:
    """The cause as far as the task record goes: the error vCenter kept, and where the rest is. A search by "왜
    실패했어?" opened an article about a VCSA backup (Q777r4-2)."""
    error = _cut(str(row.get("error") or "").strip(), 160)
    whose = " ".join(str(v) for v in (row.get("vm"), row.get("time")) if v)
    if not error:
        return f"가장 최근 실패({whose})의 작업 기록에는 오류 문구가 없습니다 — 원인은 로그에서 확인합니다."
    return f"가장 최근 실패({whose})에 vCenter 가 남긴 사유: '{error}'. 작업 기록에는 이 문구뿐입니다 — {cure['tail']}"
