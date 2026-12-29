"""vMotion at a glance, asked as "vMotion 현황" or "vMotion 문제 있어?" (#957 G-68, admin decision 11-22 14:20).

No product answered these. vCenter and Operations said no_match for "vMotion 현황"; "vMotion 문제 있어?" and "vMotion 이상
없어?" went to the main-issues summary (issues.py) -- every alert of the fleet, vMotion or not. The admin's decision: the
values already exist, each in the product that owns it, and the gateway puts them in one answer the way the cause analysis
and the issues summary do (mounted tool calls only, CLAUDE.md rule 1):

  ① how many vMotions, and how many of them DRS started -- Operations (#767 O-48, product_mcp/vmotion.py, "지난 24시간 DRS
     vMotion 횟수": the clusters' summary|number_vmotion and summary|number_drs_vmotion summed over the period);
  ② the migrations that failed, and the error vCenter kept -- vCenter's task history (#777, vcenter_mcp/vmotion_tasks.py,
     "지난 24시간 실패한 vMotion 작업 보여줘");
  ③ the vMotion network -- Operations' alerts whose name holds "vMotion" (the ping / MTU tests between the VMkernel adapters
     with vMotion traffic: 159 has one on ks-mgmt-cl01's vSAN cluster, admin 12-16) and vCenter's VMkernel table of the
     vMotion adapters ("vMotion VMkernel MTU 보여줘", whose head line names an adapter whose MTU differs from its port group);
  ④ a legacy vCenter (targets.py): its failed tasks only -- Operations and Logs are VCF's and do not see it.

The first sentence is the admin's, its failure word made exact: "지난 24시간 vMotion N회(DRS M회) · 실패한 마이그레이션 작업
K건" ("실패 K건" read as K of the N failing, QA round 1 of #1102 P2-1). The two numbers come from two products that count
different things (Operations counts vMotion events per 5 minutes, vCenter keeps the tasks that ended in error -- a relocate
that failed for want of space among them), so they are written side by side with their source and never added up;
Operations' own failure metric stays in its table, and a line under that table says why it need not match vCenter's count
(Broadcom KB 446712: the counters do not agree, and that is normal) -- kept at every cap, the smallest included. A part
that was not read says so ("확인 못 함"), never 0 (rule 4).

What is not read, and stays so:
- vCenter only where every group of its memory is read from the ledger (ledger.follow_reads over READ_GROUPS_BUILT -- the
  lesson of #1092 and #1101): the failed-task question writes the remedy's question ("해결 방법" follows it) and the VMkernel
  table a fleet page ("나머지" pages it); in follow_call's inner box neither becomes the user's, elsewhere (BRCM_LEDGER_FOLLOW
  off, shadow, on, or read without one of the six groups) they would stay in vCenter's own slot -- a page the user never saw.
  There the vCenter parts say they were not asked, with the sentence that asks them.
- Operations has no ledger: its "나머지" memory is cleared by any question that is not a continuation (product_mcp.tools,
  paging.clear, slowchart.clear, _last_metric), so the count question is asked AFTER the alert question -- the alert list's
  page, if any, is gone again. The price (QA round 1 of #1102, P3-2): an Operations list the user saw BEFORE the summary is
  gone too, and with Turn.last_product = None after the summary, "나머지 보여줘" no longer goes on with it (off and main did).
  That is W-779's rule -- the last answer the user saw is the summary, which has nothing to continue -- so it stays, pinned by
  test_vmotion_summary.TestVcentersMemory.test_an_operations_list_before_the_summary_is_not_continued: no hidden page, no
  page of the list before.
- A legacy vCenter's copy is asked outside the router (infra._copy_call, as targets.legacy_alarms and issues do): the router
  replays the user's list on "나머지" (fleet.note_side_call), but the copy's own writes are kept in the ledger whoever answered
  (the limit of #983 QA P2-2) -- the same limit those answers have.
- A sentence with a name, another period than 24 hours, a how-to, a log, a failure word or any other word: main's answer
  (asks is an allow list -- docs/KOREAN-PHRASING-CHECKLIST.md). Counts by name and other periods are the products' own
  sentences ("ks-mgmt-cl01 vMotion 추이", "지난 3일 vMotion 실패 이력").

BRCM_VMOTION_SUMMARY=off leaves the sentences where they were; BRCM_VMOTION_SUMMARY_CHARS caps the merged reply (default:
Operations' cap, then 2800); each product call has BRCM_INCIDENT_TIMEOUT and the whole answer BRCM_INCIDENT_BUDGET
(incident.Asker), as the other merged answers.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Tuple

from . import envswitch, incident
from .vmtopo import fullest_fitting, wire_len

ROUTE = "vmotion-summary"

# The sentences each product gets: each its own route's sentence, checked against the products in
# gateway/tests/test_vmotion_summary.py (a product that stops taking one shows up there, not on 159).
OPS_COUNT_REQUEST = "지난 24시간 DRS vMotion 횟수"          # vmotion.asks: every cluster, the DRS count on line one
OPS_ALERT_REQUEST = "'vMotion' 진행 중 알림"                 # a quoted word is Operations' alert-name filter
VC_FAILED_REQUEST = "지난 24시간 실패한 vMotion 작업 보여줘"   # vmotion_tasks.asks
VC_VMK_REQUEST = "vMotion VMkernel MTU 보여줘"               # vim_client host_vmk (vmotion before mtu)
PERIOD = "지난 24시간"
LEGACY_MAX = 3                                               # legacy vCenters asked; more are named as not asked

NOT_ASKED = ("묻지 않음 — 이 게이트웨이 설정에서는 vCenter 의 이어보기 기억이 원장에서 읽히지 않아(BRCM_LEDGER_FOLLOW), "
             "따로 물으면 사용자가 보지 않은 답이 \"나머지\"·\"해결 방법\" 으로 이어집니다")


def enabled() -> bool:
    return envswitch.on("BRCM_VMOTION_SUMMARY")


def cap() -> int:
    return incident._chars("BRCM_VMOTION_SUMMARY_CHARS", "OPS_MAX_RESPONSE_CHARS")


# ------------------------------------------------------------------ which sentences (an allow list)
# The vMotion word as a word of its own: "vmotion-test01 현황" names an object, "svMotion" is another word. ASCII edges only
# -- Python's \w holds Hangul and "vMotion현황" / "vMotion은" must count (Ops' vmotion._WORD, QA round 1 of #820).
_VMOTION = re.compile(r"(?<![A-Za-z0-9_-])(?:v\s*-?\s*motions?|브이\s*모션|v\s*모션)(?![A-Za-z0-9_-])", re.I)
# What the sentence asks for: the state of vMotion as a whole. Not 횟수·추이 (Operations' own answer), not 실패·에러·오류
# (vCenter's failed tasks or the troubleshooting article), not 설정·네트워크·MTU (vCenter's tables) -- those words are not in
# the grammar below, so such a sentence keeps its route.
_HEAD = re.compile(r"현황|상황|상태|요약|정리|점검|문제|이상|이슈|괜찮|정상"
                   r"|(?<![a-z])(?:status|summary|overview|health|issues?|problems?)(?![a-z])", re.I)
# Words around it that change nothing: the one period this answer reads, the product's own names, the whole fleet. Not the
# infrastructure families (vSphere, VCF, 레거시): with two or more infrastructures registered the issues summary asks which one
# a "vSphere … 이슈 정리" is about (issues.family_pick, R718-2), and that stays its answer.
_PERIOD_OK = re.compile(r"(?:(?:지난|최근)\s*)?24\s*시간(?:\s*(?:동안|간))?|(?:지난\s*)?하루(?:\s*(?:동안|간))?"
                        r"|(?:past|last)\s+24\s*hours?|(?:past|last)\s+day", re.I)
_SCOPE_OK = re.compile(r"(?<![A-Za-z0-9_-])(?:vmware|vcenter)(?![A-Za-z0-9_-])|전체|모든|전부|클러스터"
                       r"|(?<![a-z])(?:all|clusters?|overall)(?![a-z])", re.I)
_SPLIT = re.compile(r"[\s,.?!·/~()\[\]\"'“”‘’:;？！。、]+")

# The Korean sentence as a whole, its tokens closed lists (QA round 1 of #1102, P3-1). It was a head stem followed by any
# run of endings, and the run built words no list held: 아+니(+야) "아니야", 있어+도 "있어도", 있어+야 "있어야", 해+야 "해야",
# 있나 + 봐 "있나 봐" -- a negation, a permission, a condition, a guess (checklist rows 1, 13, 14) read as "show me". Here each
# token is one whole word from a list, in its place:
#   [period/scope]* vMotion [particle] [쪽/관련/period/scope]* HEAD [second head] [asking or showing words]*
# A word not listed -- 이 before vMotion (a demonstrative), 이상 after 하루 (more than), 문제야 (a statement) -- keeps main's route.
#
# The space between two places is optional (QA round 2 of #1102, P3-A). Round 1 split the sentence on spaces and matched
# whole tokens, so "vMotion문제있어?" / "vMotion 상태확인" -- the same words written together, which Korean users do -- were
# one unknown token and fell to main, while "vMotion현황" (a space the vMotion word makes) was taken. Listing the glued
# forms would chase spellings; making the gap optional reads them with the same lists. It adds no word: every glued form
# is two listed words in their places, and a word built of a listed one and an unlisted ending (있어+도, 문제+야, 아니) still
# has a piece no list holds.
_P, _S, _V = "@p", "@s", "@v"                                      # placeholders: _SPLIT keeps them, no Korean word holds @
_GAP = " ?"
_PARTICLE = r"(?:은|는|이|가|을|를|의|에|에서|도)"
_EXIST_ASKED = r"있나|있나요|있니|있는지|있습니까|없나|없나요|없니|없지|없죠|없는지|없습니까"
# Said without a question mark these tell ("vMotion 문제 없음" is a report, not a request) -- _TOLD below.
_EXIST_TOLD = r"있어|있어요|있음|없어|없어요|없음"
_EXIST = rf"(?:{_EXIST_TOLD}|{_EXIST_ASKED})"
# Requests that end a sentence politely (P3-B): 부탁·바랍니다, and "…줄 수 있어?" as one phrase -- 수 is not a word of its own
# here, so "있을 수 있어" (it may happen) has no place.
_PLEASE = r"부탁|부탁해|부탁해요|부탁합니다|부탁드려요|부탁드립니다|바랍니다"
_CAN = (rf"(?:알려|보여|확인해|체크해|정리해|요약해|공유해)(?:줄|주실){_GAP}수{_GAP}"
        r"(?:있어|있어요|있나요|있니|있을까|있을까요|있습니까)")
_ASK = (rf"(?:{_EXIST_TOLD}|{_EXIST_ASKED}|{_CAN}|{_PLEASE}"
        r"|어때|어떄|어때요|어떤가요|어떻습니까|어떤지|알려줘|알려주세요|알려줄래|알려|보여줘|보여주세요|보여줘요"
        r"|보여줄래|보여|봐줘|줘|주세요|좀|요|확인|확인해|확인해줘|확인해주세요|체크|체크해|체크해줘|체크해주세요|해줘|해주세요)")
_NOUN_END = r"(?:은|는|이|가|을|를|도|좀)?"
_DO = r"(?:해|해줘|해주세요|해봐|해봐줘|해줄래)"
# 괜찮·정상 as a word of their own, and after another head: "vMotion 괜찮아?", "vMotion 상태 괜찮아?" (P3-B).
_FINE = (r"정상(?:이야|인가|인가요|인지|이지|이에요|이니|입니까|이죠|이냐)?"
         r"|괜찮(?:아|아요|니|나|나요|은지|은가|은가요|지|죠|습니까|을까|을까요)")
_HEAD_WORD = (
    r"(?:"
    # 이상 is "anything wrong" only as 이상 있어?/없어? -- bare it is a symptom ("상태가 이상") or "more than" ("하루 이상").
    rf"이상(?:이|은|도)?{_GAP}{_EXIST}"
    rf"|(?:현황|상황|상태|문제|이슈){_NOUN_END}"
    rf"|(?:요약|정리|점검)(?:{_DO}|{_NOUN_END})"
    rf"|{_FINE}"
    r"|status|summary|overview|health|issues?|problems?"
    r")")
# 공유·보고 (share, report) only here, after a head: "vMotion 현황 공유해줘", "vMotion 현황 보고" (P3-B).
_SECOND_HEAD = rf"(?:(?:요약|정리|점검|확인|체크|공유|보고)(?:{_DO}|{_NOUN_END})|{_FINE})"
_KO_SENTENCE = re.compile(
    rf"(?:(?:{_P}|{_S}){_GAP})*{_V}(?:{_GAP}{_PARTICLE})?(?:{_GAP}(?:{_P}|{_S}|쪽|관련|관련된))*{_GAP}{_HEAD_WORD}"
    rf"(?:{_GAP}{_SECOND_HEAD})?(?:{_GAP}{_ASK})*", re.I)
# One rule for statements (checklist row 13, P3-C): a sentence that ENDS in 있어·없어·있음·없음 with no question mark tells
# ("vMotion에 문제가 있어", "vMotion 문제 없음", "vMotion 이상 없음") -- whatever comes before it, glued or not. Round 1
# held only "가/이 있어·없어", so "vMotion 문제 있어" and "vMotion 문제 없음" were taken as asked. A question mark, an asking
# ending (있나·없지·있는지 …) or a request after it (알려줘, 확인해줘, "…줄 수 있어") asks. ("수 있어" is _CAN's.)
_TOLD = re.compile(rf"(?<!수)(?<!수 )(?:{_EXIST_TOLD})$")
# "with" (P3-B): "any issues with vMotion?" -- an unlisted word beside it still sends the sentence to main.
_EN_OK = re.compile(r"(?:any|is|are|there|the|of|with|show|me|please|check|give|tell|current|status|summary|overview|health"
                    r"|issues?|problems?|what|s)", re.I)
_HANGUL = re.compile(r"[가-힣]")


def is_the_word(name: str) -> bool:
    """"vMotion" itself, which a model puts in `name`: no object."""
    return bool(_VMOTION.fullmatch((name or "").strip()))


def _tokens(text: str) -> List[str]:
    rest = _VMOTION.sub(f" {_V} ", text)
    rest = _PERIOD_OK.sub(f" {_P} ", rest)
    rest = _SCOPE_OK.sub(f" {_S} ", rest)
    return [t for t in _SPLIT.split(rest) if t]


def asks(request: str, name: str = "") -> bool:
    """"vMotion 현황", "vMotion 문제 있어?", "지난 24시간 vMotion 상태 어때?", "any vMotion issues?" -- vMotion as a whole, nothing
    else said (module note). A `name` beside it is an object's question, not this one."""
    text = (request or "").strip()
    if not enabled() or (name or "").strip() or len(_VMOTION.findall(text)) != 1 or not _HEAD.search(text):
        return False
    tokens = _tokens(text)
    if not any(_HANGUL.search(t) for t in tokens):
        # English: a bag of the listed words (word order carries less here, and every word is on the list). "it" is not:
        # "it is vMotion issue" tells, "vMotion status is it" asks about something else.
        return all(t in (_P, _S, _V) or _EN_OK.fullmatch(t) for t in tokens)
    joined = " ".join(tokens)
    if not _KO_SENTENCE.fullmatch(joined):
        return False
    return not (_TOLD.search(joined) and not text.endswith(("?", "？")))


# ------------------------------------------------------------------ reading each product's answer
def _text(payload: Optional[Dict[str, Any]]) -> str:
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("reply") or payload.get("suggested_reply") or payload.get("headline") or "")


def _first_line(text: str) -> str:
    return (text or "").strip().split("\n", 1)[0].strip()


def _refusal(payload: Optional[Dict[str, Any]], who: str) -> str:
    """Why a product's answer is not the one asked for, in a line: its own words when it said any."""
    if not isinstance(payload, dict):
        return incident.FAILED
    said = _first_line(str(payload.get("suggested_reply") or payload.get("headline") or payload.get("detail") or ""))
    code = payload.get("error") or "no answer"
    return f"{who} 가 이 값을 돌려주지 않음({code})" + (f": {incident._trim(said, 120)}" if said else "")


_OPS_DRS = re.compile(r"\(그중 DRS ([^)]*)\)")
_OPS_TOTAL = re.compile(r"vMotion 합계 (.+?) -- ")


def read_ops_counts(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"head", "total", "drs", "table", "next"} from Operations' all-cluster vMotion count answer, or {"error"}. The total and
    the DRS count are Operations' own words ("8회", "8회 이상 -- …", "확인 못 함(not read)") -- never turned into numbers here."""
    if not isinstance(payload, dict):
        return {"error": incident.FAILED}
    reply = str(payload.get("reply") or "")
    head = _first_line(reply)
    if payload.get("error") or not payload.get("ok") or "vMotion 합계" not in head:
        return {"error": _refusal(payload, "Operations")}
    drs = _OPS_DRS.search(head)
    total = _OPS_TOTAL.search(_OPS_DRS.sub("", head))
    table = [ln.strip() for ln in reply.split("\n") if ln.strip().startswith("|")]
    return {"head": head, "total": total.group(1).strip() if total else "확인 못 함(not read)",
            "drs": drs.group(1).strip() if drs else "확인 못 함", "table": table,
            "next": [str(n) for n in payload.get("next") or []]}


_OPS_ALERTS_HEAD = re.compile(r"알람 이름에 'vmotion' 포함된 알람 (\d+)건(?:\(진행 중 (\d+)건)?", re.I)


def read_ops_alerts(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"active", "rows": [{"alert", "severity", "active", "object", "last"}]} from Operations' alert-name answer ("알람 이름에
    'vmotion' 포함된 알람 2건(진행 중 2건, 해소 0건)" and its table; "… 0건입니다" when none is active), or {"error"}. Rows with
    no active alert (resolved ones the table carries beside them) are left out: the question is what is wrong now."""
    if not isinstance(payload, dict):
        return {"error": incident.FAILED}
    reply = str(payload.get("reply") or "")
    m = _OPS_ALERTS_HEAD.search(_first_line(reply))
    if payload.get("error") or not payload.get("ok") or not m:
        return {"error": _refusal(payload, "Operations")}
    rows = []
    for t in incident._tables(reply):
        for r in t:
            alert = incident._col(r, "알람(Alert)", "알림(Alert)", "Alert")
            active = incident._col(r, "진행 중", "Active")
            if not alert or not active.strip().isdigit() or int(active) == 0:
                continue
            rows.append({"alert": alert, "severity": incident._col(r, "심각도", "Severity").upper(), "active": int(active),
                         "object": incident._col(r, "대상", "Object"), "last": incident._col(r, "최근", "Last")})
    # "(진행 중 A건, 해소 R건)" when some are listed; "지금 진행 중 … 0건입니다" when none is active now.
    active = int(m.group(2)) if m.group(2) is not None else int(m.group(1))
    return {"active": max(active, sum(r["active"] for r in rows)), "rows": rows}


_VC_FAILED_HEAD = re.compile(r"지난 (\d+)(?:시간|일)\S* 실패한 vMotion·마이그레이션 작업 (?:(\d+)건|없음)")


def read_vc_failed(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"count", "head", "rows": [{"time", "vm", "kind", "error"}], "next"} from vCenter's failed-migration answer, or {"error"}.
    The count is the head line's (the whole period's), the rows what vCenter's own cap let through."""
    if not isinstance(payload, dict):
        return {"error": incident.FAILED}
    reply = str(payload.get("reply") or "")
    head = _first_line(reply)
    m = _VC_FAILED_HEAD.search(head)
    if payload.get("error") or not payload.get("ok") or not m:
        return {"error": _refusal(payload, "vCenter")}
    rows = []
    for t in incident._tables(reply):
        for r in t:
            when = incident._col(r, "시각", "time")
            if when:
                rows.append({"time": when, "vm": incident._col(r, "VM", "vm"), "kind": incident._col(r, "종류", "kind"),
                             "error": incident._col(r, "오류", "error")})
    return {"count": int(m.group(2)) if m.group(2) else 0, "head": head, "rows": rows,
            "next": [str(n) for n in payload.get("next") or []]}


def read_vc_vmk(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"head", "odd"} from vCenter's VMkernel table of the vMotion adapters: its head line counts the adapters by MTU and names
    the one whose MTU differs from its port group's others (`odd`), or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": incident.FAILED}
    head = " ".join(str(payload.get("headline") or "").split())
    if payload.get("error") or not payload.get("ok") or "VMkernel" not in head:
        return {"error": _refusal(payload, "vCenter")}
    return {"head": head, "odd": "다른 MTU" in head}


# ------------------------------------------------------------------ the reply
def _cell(text: str, n: int) -> str:
    return incident._trim(str(text or "").replace("|", "/").replace("\n", " "), n)


# Operations' total carries its own note in brackets when it is not a plain count ("0회(이 기간에 vMotion 없음)", "읽은 N칸에서
# 0회(없는 칸은 모름)", "확인 못 함(not read)"); the DRS bracket put after it read "0회(이 기간에 vMotion 없음)(DRS 0회)" (159 run
# 49947783652, #1102). One bracket: the DRS count first, Operations' note after it, its words unchanged.
_TRAILING_NOTE = re.compile(r"^(.*?)\(([^()]*)\)$")


def _moves(total: str, drs: str) -> str:
    m = _TRAILING_NOTE.match(total)
    if m and m.group(1).strip():
        return f"vMotion {m.group(1).strip()}(DRS {drs}, {m.group(2)})"
    return f"vMotion {total}(DRS {drs})"


def first_sentence(ops: Dict[str, Any], failed: Dict[str, Any], alerts: Dict[str, Any], vmk: Dict[str, Any]) -> str:
    """The admin's line: "지난 24시간 vMotion N회(DRS M회) · 실패한 마이그레이션 작업 K건", each number with its source and nothing added up."""
    if "error" in ops:
        moves = "vMotion 횟수 확인 못 함(Operations 읽지 못함)"
    else:
        moves = _moves(ops["total"], ops["drs"])
    if failed.get("not_asked"):
        fails = "실패 작업 확인 안 함(vCenter 에 묻지 않음)"
    elif "error" in failed:
        fails = "실패 작업 확인 못 함(vCenter 읽지 못함)"
    else:
        # Not "실패 K건": beside "vMotion N회" that reads as K of the N failing, and the counts are of different things (a
        # failed relocate for want of space is no vMotion event at all) -- QA round 1 of #1102, P2-1.
        fails = f"실패한 마이그레이션 작업 {failed['count']}건"
    line = f"{PERIOD} {moves} · {fails} — 횟수는 Operations, 실패 작업은 vCenter 작업 기록(서로 더하지 않음)."
    net = []
    if "error" not in alerts:
        net.append(f"vMotion 알림 진행 중 {alerts['active']}건(Operations)")
    if "error" not in vmk and not failed.get("not_asked") and vmk.get("odd"):
        net.append("MTU 가 다른 vMotion 어댑터 있음(vCenter)")
    if net:
        line += " 네트워크: " + ", ".join(net) + "."
    return line


# Operations' table carries its own failure metric ("0회(이 기간에 vMotion 실패 없음)") a few lines above vCenter's failed tasks;
# without this line the two read as one count that disagrees with itself (QA round 1 of #1102, P2-1).
TWO_COUNTS = ("Operations 의 vMotion 실패 지표와 vCenter 의 실패한 작업은 세는 기준이 달라 서로 다를 수 있습니다"
              "(Broadcom KB 446712).")


def _two_counts(ops: Dict[str, Any], failed: Dict[str, Any]) -> bool:
    """Whether both counts are in the answer -- the only time they can be read against each other."""
    return "error" not in ops and "error" not in failed and not failed.get("not_asked")


def _not_read(why: str, meaning: str = "") -> str:
    """"확인 못 함 — <why>. <meaning>" with one full stop between them, and `meaning` said once. A product's refusal comes in its
    own words, which end in a full stop and may already say what it means: Operations' count refusal reads "… 0회라는 뜻이
    아닙니다. … 확인하세요." -- with the stop and the sentence added again it read "확인하세요.. 0회라는 뜻이 아닙니다." (QA round 2
    of #1102, P3-D)."""
    why = str(why or "").rstrip().rstrip(".").rstrip()
    out = f"확인 못 함 — {why}."
    return out + (f" {meaning}" if meaning and meaning.rstrip(".") not in why else "")


def _ops_part(ops: Dict[str, Any], rows: int) -> str:
    head = "### ① 횟수 — Operations"
    if "error" in ops:
        return f"{head}\n{_not_read(ops['error'], '0회라는 뜻이 아닙니다.')}"
    lines = [head, ops["head"]]
    table = ops.get("table") or []
    if rows and len(table) > 2:
        body = table[2:]
        lines.append("\n".join(table[:2] + body[:rows]))
        if len(body) > rows:
            lines.append(f"(표에 없는 클러스터 {len(body) - rows}줄 — 전체는 \"{PERIOD} vMotion 횟수\")")
    return "\n".join(lines)


def _vc_part(failed: Dict[str, Any], rows: int) -> str:
    head = "### ② 실패한 vMotion·마이그레이션 작업 — vCenter"
    if failed.get("not_asked"):
        return f"{head}\n{NOT_ASKED}. 직접 물으려면 \"{VC_FAILED_REQUEST}\"."
    if "error" in failed:
        return f"{head}\n{_not_read(failed['error'], '실패가 없었다는 뜻이 아닙니다.')}"
    lines = [head, failed["head"]]
    found = failed.get("rows") or []
    if rows and found:
        lines.append("| 시각 | VM | 종류 | 오류 |\n|---|---|---|---|")
        lines += [f"| {r['time']} | {_cell(r['vm'], 40)} | {_cell(r['kind'], 40)} | {_cell(r['error'], 90)} |" for r in found[:rows]]
    if failed["count"] > min(rows, len(found)) and (rows or found):
        lines.append(f"(표에 없는 실패 {failed['count'] - min(rows, len(found))}건 — 전체는 \"{VC_FAILED_REQUEST}\")")
    return "\n".join(lines)


def _net_part(alerts: Dict[str, Any], vmk: Dict[str, Any], vc_not_asked: bool, rows: int) -> str:
    lines = ["### ③ vMotion 네트워크 — Operations 알림 · vCenter VMkernel"]
    if "error" in alerts:
        lines.append(f"Operations 알림: {_not_read(alerts['error'])}")
    elif not alerts["active"]:
        lines.append("Operations 알림: 이름에 vMotion 이 든 진행 중 알림 0건.")
    else:
        lines.append(f"Operations 알림: 이름에 vMotion 이 든 진행 중 알림 {alerts['active']}건.")
        if rows:
            lines.append("| 알림 | 심각도 | 대상 | 진행 중 |\n|---|---|---|---|")
            lines += [f"| {_cell(r['alert'], 100)} | {r['severity']} | {_cell(r['object'], 50)} | {r['active']} |"
                      for r in alerts["rows"][:rows]]
            if len(alerts["rows"]) > rows:
                lines.append(f"(표에 없는 알림 {len(alerts['rows']) - rows}줄)")
    if vc_not_asked:
        lines.append("vCenter VMkernel: " + NOT_ASKED + ".")
    elif "error" in vmk:
        lines.append(f"vCenter VMkernel: {_not_read(vmk['error'])}")
    else:
        lines.append(f"vCenter VMkernel: {vmk['head']}")
    return "\n".join(lines)


def _legacy_part(legacy: List[Dict[str, Any]], skipped: List[str]) -> str:
    if not legacy and not skipped:
        return ""
    lines = ["### ④ 레거시 vCenter — 실패 작업만(Operations·Logs 는 이 vCenter 를 보지 않음)"]
    for one in legacy:
        got = one["read"]
        if got.get("not_asked"):
            lines.append(f"- {one['name']}: 확인 안 함 — {NOT_ASKED}.")
        elif "error" in got:
            lines.append(f"- {one['name']}: {_not_read(got['error'])}")
        else:
            lines.append(f"- {one['name']}: {_cell(got['head'], 220)}")
    if skipped:
        lines.append(f"- 묻지 않음(한 답에 {LEGACY_MAX}개까지): {', '.join(skipped)}")
    return "\n".join(lines)


def compose(ops, failed, alerts, vmk, legacy, skipped, detail: int) -> str:
    first = first_sentence(ops, failed, alerts, vmk)
    if detail < 0:
        # The smallest: the line alone (a 600 cap) -- with the two counts' line, which the line itself needs.
        return first + ("\n" + TWO_COUNTS if _two_counts(ops, failed) else "")
    sizes = {3: (8, 5, 5), 2: (4, 3, 3), 1: (2, 2, 2), 0: (0, 0, 0)}[detail]
    ops_part = _ops_part(ops, sizes[0]) + ("\n" + TWO_COUNTS if _two_counts(ops, failed) else "")
    parts = [first, ops_part, _vc_part(failed, sizes[1]),
             _net_part(alerts, vmk, bool(failed.get("not_asked")), sizes[2]), _legacy_part(legacy, skipped)]
    return "\n\n".join(p for p in parts if p)


def followups(ops: Dict[str, Any], failed: Dict[str, Any], alerts: Dict[str, Any], vmk: Dict[str, Any]) -> List[str]:
    """The next questions, each a sentence the product it names answers, and only about what this answer shows: the fix of
    the newest failure (vCenter's own chip for its error), the VMkernel table of the cluster an alert is on (issues.py's
    chip for a ping/MTU alert), one cluster's trend (Operations' own chip), and the failed tasks when they were not read."""
    from . import issues
    chips: List[str] = []
    if "error" not in failed and not failed.get("not_asked") and failed.get("count"):
        chips += [n for n in failed.get("next") or [] if "해결" in n][:1]
    if "error" not in alerts and alerts.get("rows"):
        first = alerts["rows"][0]
        chips += issues.alert_chips(first["alert"], first["object"])[:1]
    elif "error" not in vmk and vmk.get("odd"):
        chips.append(VC_VMK_REQUEST)
    if "error" not in ops:
        chips += [n for n in ops.get("next") or [] if "추이" in n][:1]
    if failed.get("not_asked") or "error" in failed:
        chips.append(VC_FAILED_REQUEST)
    out: List[str] = []
    for c in chips:
        if c and c not in out:
            out.append(c)
    return out[:4]


# ------------------------------------------------------------------ the reads
def vcenter_may_be_asked() -> bool:
    """Whether a question of the gateway's own may go to vCenter by the setting: only where every group of vCenter's memory
    is read from the ledger (ledger.follow_reads_vcenter, #1101 QA r1 P2-1). The gateway's call passes its own judgement
    of the conversation as well (run's `vcenter_ok` -- handover._vcenter_reads_ledger); this is the default without one."""
    from . import ledger
    return ledger.follow_reads_vcenter()


def legacy_targets() -> List[Any]:
    """The hand-listed legacy vCenters with a copy to ask (targets.configured), the mounted primary excluded."""
    from . import targets
    return [t for t in targets.configured()
            if t.domain.legacy and not t.primary and t.servers.get("vcenter") is not None]


async def run(mounted: Dict[str, bool], call: incident.Call, limit: Optional[int] = None,
              legacy: Optional[List[Any]] = None, vcenter_ok: Optional[bool] = None) -> Dict[str, Any]:
    """Operations' counts and alerts, vCenter's failed tasks and VMkernel table, merged (module note).

    Args:
        mounted: {"vcenter", "ops"}: which products this gateway mounts.
        call: call(tool, arguments) -> the product's payload, through the gateway's middleware below the hand-over.
        legacy: the legacy vCenters to ask (legacy_targets()); None reads them from the configuration.
        vcenter_ok: whether vCenter may be asked a question of ours in this conversation now -- the gateway's one test for
            every hidden vCenter question (handover._vcenter_reads_ledger: the setting, and not a Turn made while the
            ledger's file rested, where vCenter answers from its own slot and our question would stay there -- #1104).
            None: the setting alone (vcenter_may_be_asked).
    """
    from . import infra
    ask = incident.Asker(call, incident.CALL_TIMEOUT, incident.TOTAL_BUDGET)
    vc_ok = bool(mounted.get("vcenter")) and (vcenter_may_be_asked() if vcenter_ok is None else vcenter_ok)

    async def ops_lane() -> Tuple[Dict[str, Any], Dict[str, Any]]:
        if not mounted.get("ops"):
            return {"error": incident.NOT_MOUNTED}, {"error": incident.NOT_MOUNTED}
        # The alerts first, the counts last: the count question clears Operations' "나머지" memory (paging.clear), so a page
        # of the alert list the user never saw is not what a later "나머지 보여줘" continues.
        got, why = await ask("ops_alerts", "ops_query", {"request": OPS_ALERT_REQUEST})
        alerts = read_ops_alerts(got) if not why else {"error": f"Operations 가 {why}"}
        got, why = await ask("ops_counts", "ops_query", {"request": OPS_COUNT_REQUEST})
        counts = read_ops_counts(got) if not why else {"error": f"Operations 가 {why}"}
        return counts, alerts

    async def vc_lane() -> Tuple[Dict[str, Any], Dict[str, Any]]:
        if not mounted.get("vcenter"):
            return {"error": incident.NOT_MOUNTED}, {"error": incident.NOT_MOUNTED}
        if not vc_ok:
            ask.read["vcenter_failed"] = ask.read["vcenter_vmk"] = "skipped"
            return {"not_asked": True}, {"not_asked": True}
        got, why = await ask("vcenter_failed", "vcenter_query", {"request": VC_FAILED_REQUEST})
        failed = read_vc_failed(got) if not why else {"error": f"vCenter 가 {why}"}
        got, why = await ask("vcenter_vmk", "vcenter_query", {"request": VC_VMK_REQUEST})
        vmk = read_vc_vmk(got) if not why else {"error": f"vCenter 가 {why}"}
        return failed, vmk

    # The two products side by side (vccolour's R743b-2: one after the other, a slow one ate the other's time).
    (ops, alerts), (failed, vmk) = await asyncio.gather(ops_lane(), vc_lane())
    targets = legacy_targets() if legacy is None else list(legacy)
    asked, skipped = targets[:LEGACY_MAX], [t.domain.vcenter.host for t in targets[LEGACY_MAX:]]
    old: List[Dict[str, Any]] = []
    for t in asked:
        host = t.domain.vcenter.host
        if not vc_ok:
            old.append({"name": host, "read": {"not_asked": True}})
            continue
        got, why = await ask(f"vcenter_failed:{t.domain.key}", "vcenter_query", {"request": VC_FAILED_REQUEST},
                             via=infra._copy_call(t.servers["vcenter"], t.domain.vcenter, t))
        old.append({"name": host, "read": read_vc_failed(got) if not why else {"error": f"vCenter 가 {why}"}})
    base = {"status": "ok", "ok": True,
            "note": ("Operations and vCenter read in one call; print `reply` as is. Do not add the counts together and add "
                     "no cause of your own. A part that says 확인 못 함 or 확인 안 함 was not read: do not fill it in."),
            "used": {"source": "gateway-vmotion-summary", "period": PERIOD, "read": ask.read}}
    replies = [compose(ops, failed, alerts, vmk, old, skipped, detail) for detail in (3, 2, 1, 0, -1)]
    chips = followups(ops, failed, alerts, vmk)
    limit = limit or cap()
    out = fullest_fitting(base, replies, chips, limit)
    if chips and ("next" not in out or wire_len(out) > limit):
        # A small cap (600): the shorter note and `used` down to its source before the chips go -- an answer without chips
        # gets the product's generic starting questions (starter.py), which say nothing about vMotion.
        small = dict(base, note="Print `reply` as is; never add the counts or fill in 확인 못 함.",
                     used={"source": base["used"]["source"]})
        out = fullest_fitting(small, replies, chips, limit)
    return out
