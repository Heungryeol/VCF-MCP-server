"""What the main-issues summary pointed at first, asked about right after it (#1146, 159 2026-12-21).

The summary's second line is "가장 먼저 볼 것: esx10.rainbow.lab -- …". The user asked for exactly that -- "가장 먼저 확인이
필요한 객체 자세히 알려줘" -- and got "어느 인프라의 주요 이슈를 분석할까요? 아직 아무것도 분석하지 않았습니다 …": the summary
remembered neither whose issues it had read nor which object it had named, so the sentence the model sent (with the summary's
own words in it) was a summary with no infrastructure chosen, and bare it was no product's question at all.

The summary the user got is kept in the turn (Turn.issues_seen): whose it was and the object it named first, read from the
reply itself -- what the user saw, whichever shape the cap left. It is kept as a question back is (askback.py): as long as
a product keeps what it would go on with (askback.ttl -- the conversation is one for every chat today, so a record with no
end would answer somebody else's follow-up), and until another answer reaches the user.

While it lives:
- a sentence that is the follow-up and nothing else (asks_first: an allow-list, the whole sentence) is answered with that
  object's Operations alerts and its vCenter triggered alarms, from whichever of ops_query, vcenter_query and logs_query it
  was asked -- the first line says which summary and which object, since a small model relays that line;
- the summary's question back says what was summarised instead of "아직 아무것도 분석하지 않았습니다" (ask_lead). It still
  asks (the admin's decision of 11-17).

BRCM_ISSUES_FIRST=off: nothing is kept, so every sentence is answered as before.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Dict, Optional

from . import askback, incident, infra, issues, logdiskother, targets
from .fleet import OF_OBJECT
from .incident import Asker, Call
from .vmtopo import wire_len

SOURCE = "gateway-issues-first"
# Short: the note is under the cap with the reply, and at 600 a long one left no room for the object's alerts.
NOTE = ("The last summary's first object, read again now. Print `reply` as is, every table row; add no cause. "
        "읽지 못함 = not read, not none.")
NONE_NOTE = ("The last main-issues summary named no object to look at first. Print `reply` as is and stop; do not pick "
             "an object yourself. `next` shows the summary again.")
ASK_NOTE = ("Nothing was read in this call: it asks the user which infrastructure. The summary before it is named in "
            "`reply`. Print `reply` as is and stop; `next` are the sentences that analyse one. Never say there are no issues.")
UNREAD = "읽지 못함"


def enabled() -> bool:
    """BRCM_ISSUES_FIRST=off: no summary is remembered -- the follow-up and the question back are main's."""
    return os.getenv("BRCM_ISSUES_FIRST", "on").strip().lower() not in ("off", "0", "false", "no")


class Seen:
    """The summary the user got last: `infra` whose it was as the reply names it ("" where the reply names none -- one
    infrastructure registered, or the question back switched off), `chip` the sentence that gives that summary again,
    `first` the object of its "가장 먼저 볼 것" line ("" for none), `at` when."""
    __slots__ = ("infra", "chip", "first", "at")

    def __init__(self, infra_name: str, chip: str, first: str) -> None:
        self.infra, self.chip, self.first, self.at = infra_name, chip, first, time.monotonic()

    @property
    def whose(self) -> str:
        return f"{self.infra} 주요 이슈 정리" if self.infra else "주요 이슈 정리"


# compose()'s two lines, as they are written: the title (full and terse) and the object first to look at.
_TITLE = re.compile(r"^(.+?) 인프라 주요 이슈(?: -- |\()", re.M)
_LOGS_OF = re.compile(r"^2\. (.+?) 로그\(Logs\)", re.M)
_FIRST = re.compile(r"^가장 먼저 볼 것: (.+?)(?: -- | \(4절\)\.$)", re.M)


def read(payload: Any) -> Optional[Seen]:
    """The record of `payload` when it is a main-issues summary (not its question back, not the one-line-an-infrastructure
    verdict): whose and which object first, from the reply and `used`."""
    used = payload.get("used") if isinstance(payload, dict) else None
    if not isinstance(used, dict) or used.get("source") != "gateway-issues" or used.get("view") == "question":
        return None
    reply = str(payload.get("reply") or "")
    title = _TITLE.search(reply)
    said = str(used.get("infra") or (title.group(1) if title else "")).strip()
    # The name is an infrastructure's only when the estate has it: "VCF" is the title of a summary that chose none.
    estate = infra.infras(infra._no_call)
    one = next((o for o in estate if said and said in (o.shown, o.name)), None)
    chip = issues.BACK_CHIP
    if one is not None and len(estate) > 1:
        picked = issues.named_pick(issues.chip_for(one), "", estate)
        chip = issues.chip_for(one) if picked is not None and picked[0] is one else issues.BACK_CHIP
    # Back to the summary that was read: without its period the chip gave the seven days' (#1224).
    period, shown = str(used.get("period") or ""), _LOGS_OF.search(reply)
    period = shown.group(1) if shown and period and shown.group(1).startswith(period) else period
    if period and period != issues.DEFAULT_PERIOD:
        dated = chip.replace(issues.BACK_CHIP, f"{period} {issues.BACK_CHIP}")
        chip = dated if issues.period_of(dated) == issues.period_of(period) else chip
    first = _FIRST.search(reply)
    return Seen(one.shown if one is not None else "", chip, first.group(1).strip() if first else "")


def note(turn: Any, payload: Any) -> None:
    """Keep the summary this call answered with; anything else the summary's route answered leaves the record alone
    (the question back names it, `after` decides what ends it)."""
    if not enabled():
        turn.issues_seen = None
        return
    seen = read(payload)
    if seen is not None:
        turn.issues_seen = seen


def expire(turn: Any) -> None:
    """Forget a summary older than askback.ttl(), or any once the switch is off."""
    seen = turn.issues_seen
    if seen is not None and (not enabled() or time.monotonic() - seen.at > askback.ttl()):
        turn.issues_seen = None


def after(turn: Any, before: Optional[Seen], payload: Any) -> None:
    """After a call: the record that was there before it stays only under the answers that are about it -- the object's
    detail (and its held rest), the summary's question back, which names it, and what is held right after that question
    (askback.HELD_SOURCE: the record is alive there only when the question was the summary's -- the state's question
    ends it). Any other answer the user got is another subject, and "가장 먼저 볼 것" after it would be that answer's, not
    the summary's (as a question back ends with the next answer, askback)."""
    if before is None or turn.issues_seen is not before:
        return
    used = payload.get("used") if isinstance(payload, dict) else None
    if not isinstance(used, dict) or used.get("source") not in (SOURCE, issues.ASK_SOURCE, askback.HELD_SOURCE):
        turn.issues_seen = None


# ------------------------------------------------------------------ the sentence (docs/KOREAN-PHRASING-CHECKLIST.md)
# An allow-list over the whole sentence, as issues._PW_KO and handover._urgent_alert_action are: the summary's own words
# ("가장 먼저 볼 것"), the ways a model or a user rewrites them ("가장 먼저 확인이 필요한 객체"), where they point ("주요 이슈
# 중", "직전 요약에서"), how much ("자세히", "상세히") and the asking words. One word outside it -- a name, a period, "말고",
# "원인", "해결 방법", "KB", "차트", "나머지", a product -- and the sentence is answered as on main.
_LEAD_IN = r"(?:(?:그럼|그러면|그래서|그\s*중(?:에(?:서)?)?|이\s*중(?:에(?:서)?)?|여기서)\s*)?"
_WHERE = (r"(?:(?:(?:직전|방금|아까|앞|앞서|위)(?:의|에|에서)?\s*)?"
          r"(?:주요\s*이슈(?:\s*(?:정리|요약))?|이슈\s*(?:정리|요약)|요약|정리|브리핑)\s*(?:결과\s*)?"
          r"(?:중(?:에(?:서)?)?|에서|의|가운데)\s*)?")
_RANK = r"(?:(?:가장|제일|맨)\s*)?(?:먼저|우선(?:적으로)?|최우선(?:으로)?)"
_LOOK = (r"(?:볼|봐야\s*(?:할|하는|될|되는)|보아야\s*(?:할|하는)|살펴\s*(?:볼|봐야\s*(?:할|하는))"
         r"|(?:확인|점검)(?:이|을)?\s*(?:필요한|해야\s*(?:할|하는|될|되는)|할|하는))")
# The one-letter things -- "거", "건" (것은), "걸" (것을), "게" (것이) -- are endings too: "먼저 볼게" a promise (QA of #1193
# F3), "먼저 볼걸" a regret or a guess (QA r2 N1). Each is the thing asked about only with what marks it so behind it:
# "게" before "뭐야", "걸" before how much or an asking word, "거"/"건" before those or a question mark ("먼저 볼 건?").
_THING = r"(?:것|객체|대상|항목|오브젝트|object)(?:\s*(?:은|는|이|가|을|를|만|도|에\s*대해(?:서)?))?"
_WHAT = r"(?:뭐야|뭐지|뭐였지|뭐예요|뭔가요|무엇인가요)"
_HOW_MUCH = (r"(?:\s*(?:좀\s*)?(?:더\s*)?(?:자세히|자세하게|상세히|상세하게|구체적으로"
             r"|(?:상세|세부|자세한)\s*(?:내용|정보|사항)?(?:\s*(?:을|를))?))")
_DETAIL = _HOW_MUCH + "?"
# The asking words: tell, show, explain, "what is it" -- the list GATEWAY-RULES 1.5 gives. Not "정리해줘": that word asks
# for the summary, and "주요 이슈 중 우선 확인할 것 정리해줘" is main's question back (QA of #1193 F4).
_ASKING = (r"(?:\s*(?:좀\s*)?(?:(?:알려|보여|말해)\s*(?:줘요?|주세요|줄래요?|주실래요)"
           r"|설명\s*해\s*(?:줘요?|주세요|줄래요?)|" + _WHAT + r"))")
_ASK = _ASKING + "?"
_MARKED = r"(?:" + _HOW_MUCH + _ASK + r"|" + _ASKING + r")"          # how much, an asking word, or both: never nothing
_FOLLOW_UP = re.compile(
    _LEAD_IN + _WHERE + _RANK + r"\s*" + _LOOK + r"\s*(?:" + _THING + _DETAIL + _ASK
    + r"|(?:거(?:\s*(?:는|를|만|도))?|건)(?:" + _MARKED + r"|\s*(?=[?？]))"
    + r"|걸" + _MARKED + r"|게\s*" + _WHAT + r")[\s.?!？]*", re.I)
# The thing itself, with no asking word: what a model copies into `name` in place of a name.
_THE_THING = re.compile(_LEAD_IN + _WHERE + _RANK + r"\s*" + _LOOK + r"\s*(?:" + _THING + r"|거|건|걸|게)\s*", re.I)
SOURCES = ("ops_query", "vcenter_query", "logs_query")


def asks_first(request: str) -> bool:
    """Whether the sentence asks about the object the summary named first, and about nothing else."""
    text = " ".join((request or "").split())
    if not text or issues.SET_ASIDE.search(text):
        return False                    # "자세히 말고 요약만": what is set aside is a reading this does not make
    return bool(_FOLLOW_UP.fullmatch(text))


_QUOTES = "'\"`“”‘’「」"


def _without(first: str, text: str) -> str:
    """`text` less the name of the summary's first object, whole or short, with the quotes, brackets, particle and comma around it. Any
    other name stays, and with it in the sentence nothing is taken."""
    if not first:
        return text
    names = "|".join(re.escape(n) for n in sorted({first, issues.short(first)}, key=len, reverse=True))
    # "esx10" is not the one in "esx101", "ks-esx10" or "esx10.other.lab".
    return re.sub(rf"[{_QUOTES}(（\[]*(?<![A-Za-z0-9_.-])(?:{names})(?![A-Za-z0-9_-]|\.[A-Za-z0-9])[{_QUOTES})）\]]*"
                  r"(?:\s*(?:에\s*대해(?:서)?|을|를|은|는|이|가|의)(?![가-힣A-Za-z0-9]))?\s*[,、:]?", " ", text, flags=re.I)


def takes(seen: Optional[Seen], source: str, request: str, name: str = "") -> bool:
    """Whether this call is the follow-up of the summary `seen`: a live record, one of the three tools, no other target named, and the
    sentence itself. With no record nothing is taken -- main.

    The model fills in the name it read in the summary: "가장 먼저 확인이 필요한 객체 자세히 알려줘" came as name="esx10.rainbow.lab" and
    "가장 먼저 확인이 필요한 객체 esx10.rainbow.lab 자세히 알려줘", and no route took it (159 12-24, #1199). That object's own name says nothing
    the sentence does not, so the sentence is read without it; the sentence, or its first words, copied into `name` is no name."""
    if seen is None or not enabled() or source not in SOURCES:
        return False
    beside = " ".join(_without(seen.first, name or "").split())
    if beside and beside != " ".join(_without(seen.first, request or "").split()) and not asks_first(beside) and not _THE_THING.fullmatch(beside):
        return False
    return asks_first(_without(seen.first, request or ""))


def ask_lead(seen: Optional[Seen]) -> Optional[str]:
    """The first line of the summary's question back while a summary is remembered; None for issues.ASK_LEAD as it is."""
    if seen is None or not enabled():
        return None
    said = f"직전에는 {seen.infra} 를 정리했습니다" if seen.infra else "직전에 주요 이슈를 한 번 정리했습니다"
    return f"{issues.QUESTION} {said} — 다시 보거나 다른 인프라를 고르면 그 인프라의 알림·알람·로그를 읽습니다."


# ------------------------------------------------------------------ the answer
def ops_request(name: str) -> str:
    """Operations' alerts of one object, worst level first with its own "나머지 보여줘" ("대상(object) '<name>' 알람 N건 …")."""
    return f"{name} 알림 보여줘"


def vcenter_of(name: str) -> Optional["targets.Target"]:
    """The registered vCenter whose own name this is, None for any other object. Asked with that name vCenter gives the alarms of everything under it, for
    the fleet router reads the name as which vCenter to ask: they stood there as the vCenter's own (#1224)."""
    wanted = (name or "").strip().lower()
    return next((t for t in targets.configured() if wanted and wanted in (targets._host(t).strip().lower(), issues.short(targets._host(t)))), None)


def whole_request(name: str) -> str:
    """The sentence that shows the object's Operations alerts whole; "" for a legacy vCenter, of which the user's own sentence is refused."""
    return "" if targets.legacy_named(targets.configured(), name) else ops_request(name)


# Operations' first line when the alerts it gives are this object's and no one else's: "대상(object) '<name>' 알람 N건 …",
# or with none, "지금 진행 중(ACTIVE now) 대상(object) '<name>' 알람 0건입니다." (product_mcp.tools, read not imported).
_SCOPED = re.compile(r"^(?:지금 진행 중\(ACTIVE now\) )?대상\(object\) '([^']+)' 알람 \d+건")
NOT_FOUND = "Operations 가 이 이름의 객체를 찾지 못했거나 이 대상으로 걸러진 답을 주지 않음"
NOT_SCOPED = "not scoped"


def read_ops(payload: Optional[Dict[str, Any]], name: str) -> Dict[str, Any]:
    """{"head", "table"} of Operations' alert answer about `name`, or {"error"}.

    Only an answer whose first line says the alerts are that object's (_SCOPED, the name its own). Operations answers
    `ok` with the alerts of every object when it knows no object of the name or could not look it up -- "'<name>' 이름의
    객체 0개(no such object in Operations) -- 이름으로 거르지 않고 전체 알림(all objects): …", "'<name>' 이름 확인
    실패(object lookup failed) …" -- and the name is in that line too: a test for the name alone put everyone's alerts
    under the object's heading and offered the rest of that list (Codex on #1193). Any shape not known here is not read:
    a name with a kind word in it ("zz-no-such-host…") came back as "호스트(HostSystem) 객체의 알람 5건", no name at all."""
    if not isinstance(payload, dict):
        return {"error": incident.FAILED}
    reply = str(payload.get("reply") or "")
    if payload.get("error") or not payload.get("ok") or not reply:
        return {"error": f"Operations 조회 실패({payload.get('error') or 'no answer'})"}
    head = issues._first_line(payload)
    scoped = _SCOPED.match(head)
    if scoped is None or issues.short(scoped.group(1)).lower() != issues.short(name).lower():
        return {"error": NOT_FOUND}
    return {"head": head, "table": [ln.strip() for ln in reply.split("\n") if ln.strip().startswith("|")]}


def compose(seen: Seen, mounted: Dict[str, bool], ops: Dict[str, Any], alarms: Dict[str, Any],
            ops_rows: int = 99, vc_rows: int = 5, terse: bool = False) -> str:
    """The reply: the line that says which summary and which object, then each product's part. `ops_rows`, `vc_rows`: the
    rows kept (0: the count alone, no empty table); `terse`: the short first line and Operations' head to its counts."""
    of_all, whole = vcenter_of(seen.first) is not None, whole_request(seen.first)
    out = [f"직전 {seen.whose}의 가장 먼저 볼 것은 {seen.first} 입니다" + (
        "." if terse else f" — 아래는 이 대상의 Operations 알림과 {'이 vCenter 아래 객체들의' if of_all else 'vCenter'} 트리거된 알람입니다(지금 다시 읽음, 읽지 못한 것은 그렇게 적음).")]
    out += ["", "1. Operations 알림"]
    if not mounted.get("ops"):
        out.append(f"- {UNREAD}: {incident.NOT_MOUNTED}(없다는 뜻이 아님).")
    elif "error" in ops:
        out.append(f"- {UNREAD}: {ops['error']}(없다는 뜻이 아님).")
    else:
        # Terse, or under a table cut, the head stops after its counts: the level shown and the "나머지 보여줘" it promises
        # go with the whole table -- beside "(표 3/8행 표시 — 전체는 …)" the promise pointed the other way (QA r2 N4).
        table = ops["table"]
        rows = len(table) - 2
        out.append("- " + (ops["head"].split(". ")[0].rstrip(".") + "." if terse or rows > ops_rows else ops["head"]))
        if ops_rows and rows > 0:
            out += table[:2 + ops_rows]
            if rows > ops_rows:
                out.append(f"- (표 {ops_rows}/{rows}행 표시" + (f" — 전체는 '{whole}')" if whole else ")"))
        elif rows > 0:
            out.append(f"- (표 {rows}행 생략" + (f" — 전체는 '{whole}')" if whole else ")"))
    out += ["", "2. vCenter 알람(트리거됨)"]
    if not mounted.get("vcenter"):
        out.append(f"- {UNREAD}: {incident.NOT_MOUNTED}(없다는 뜻이 아님).")
    elif "error" in alarms:
        out.append(f"- {UNREAD}: {alarms['error']}(없다는 뜻이 아님).")
    elif not alarms["rows"]:
        out.append(f"- 이 {'vCenter' if of_all else '대상'}에 트리거된 알람 없음(vCenter 의 triggeredAlarmState).")
    elif not vc_rows:
        out.append(f"- {'이 vCenter 아래 객체들에 ' if of_all else ''}트리거된 알람 {len(alarms['rows'])}개.")
    else:
        if of_all:
            out.append(f"- 이 vCenter 아래 객체들의 알람 {len(alarms['rows'])}개입니다.")
        for r in alarms["rows"][:vc_rows]:
            # Whose it is, wherever it is not the object's own.
            whose = str(r.get("entity") or "")
            whose = f" -- {whose or '대상 이름을 읽지 못함'}" if of_all or whose and issues.short(whose) != issues.short(seen.first) else ""
            out.append(f"- {r['alarm']}{whose} ({r['status']}" + (f", {r['time']}" if r.get("time") and not terse else "") + ")")
        if len(alarms["rows"]) > vc_rows:
            out.append(f"- (알람 {vc_rows}/{len(alarms['rows'])}개 표시)")
    return "\n".join(out)


def none_named(seen: Seen) -> Dict[str, Any]:
    """The record names no object (no overlap, or a summary of vCenter alarms alone): said so, never made up."""
    return {"status": "ok", "ok": True,
            "reply": (f"직전 {seen.whose}에는 가장 먼저 볼 것으로 꼽힌 대상이 없었습니다 — 둘 이상의 제품에서 함께 보이는 대상이 "
                      "없었거나 한 제품만 읽은 정리였습니다. 아래 질문으로 정리를 다시 볼 수 있습니다."),
            "next": [seen.chip], "note": NONE_NOTE,
            "used": {"source": SOURCE, "view": "none", **({"infra": seen.infra} if seen.infra else {})}}


async def answer(seen: Seen, call: Call, mounted: Dict[str, bool], vcenter_ok: bool = True,
                 limit: Optional[int] = None) -> Dict[str, Any]:
    """The object's detail: Operations' alerts of it and vCenter's triggered alarms on it, read now and side by side, under
    the summary's own time limits and cap. `vcenter_ok` False: vCenter is not asked in this call (handover's one gate of
    its hidden questions) and its part says so."""
    if not seen.first:
        return none_named(seen)
    limit = limit or issues.cap()
    ask = Asker(call, issues.CALL_TIMEOUT, issues.TOTAL_BUDGET, 2)

    async def ops_lane() -> Dict[str, Any]:
        token = OF_OBJECT.set(seen.first)
        try:
            got, why = await ask("ops_alerts", "ops_query", {"request": ops_request(seen.first)})
        finally:
            OF_OBJECT.reset(token)
        if why:
            return {"error": f"Operations 가 {why}"}
        read = read_ops(got, seen.first)
        if "error" in read:
            # Answered, but not with this object's alerts: not "ok" -- the hand-over leaves no Operations list to go on with.
            ask.read["ops_alerts"] = NOT_SCOPED
        return read

    async def vc_lane() -> Dict[str, Any]:
        if not vcenter_ok:
            ask.read["vcenter_alarms"] = "skipped"
            return {"error": "vCenter 에 묻지 않음(이 호출에서는 vCenter 의 이어보기 기억을 건드리지 않음)"}
        # The mounted vCenter's own name is no object of its inventory: "그 이름의 객체가 없거나" was said of it. All of its alarms, as of the others'.
        own = vcenter_of(seen.first)
        whose = {} if own is not None and own.primary else {"name": seen.first}
        got, why = await ask("vcenter_alarms", "vcenter_query", {"request": incident.VC_ALARM_REQUEST, **whose})
        return incident.read_vc_alarms(got) if not why else {"error": f"vCenter 가 {why}"}

    async def unmounted() -> Dict[str, Any]:
        return {}

    ops, alarms = await asyncio.gather(ops_lane() if mounted.get("ops") else unmounted(),
                                       vc_lane() if mounted.get("vcenter") else unmounted())
    rows = max(0, len(ops.get("table") or []) - 2)
    promised = "'나머지 보여줘'" in ops.get("head", "")
    base = {"status": "ok", "ok": "error" not in ops or "error" not in alarms, "note": NOTE}
    used = {"source": SOURCE, "object": seen.first, **({"infra": seen.infra} if seen.infra else {}), "read": ask.read}

    def shaped(ops_rows: int, vc_rows: int, terse: bool, most: int) -> Dict[str, Any]:
        # "나머지 보여줘" continues Operations' memory, which holds the whole level as shown: offered only under a reply that
        # shows every row Operations gave. Under a table the cap cut, the chip is the object's alerts whole instead, and
        # `used.cut` tells the hand-over to hold a rest (QA of #1193 F2: the rows cut were skipped by "나머지").
        cut = rows > ops_rows
        whole = whole_request(seen.first)
        chips = [issues.about_chip(seen.first)] + (
            [whole] if cut else ["나머지 보여줘"] if promised else []) + [seen.chip]
        chips = list(dict.fromkeys(c for c in chips if c))
        if most == 1 and cut and whole:
            chips = [whole]     # the one chip kept is the way to the rows left out
        return dict(base, used=dict(used, **({"cut": True} if cut else {})),
                    reply=compose(seen, mounted, ops, alarms, ops_rows, vc_rows, terse), **({"next": chips[:most]} if most else {}))

    # The ladder of the merged answers (vmtopo.fullest_fitting), with the chips of each shape: detail goes first with the
    # chips on, the chips only when no reply fits beside them -- first down to one -- and past every size the smallest reply.
    shapes = ((99, 5, False), (5, 5, False), (3, 3, False), (3, 1, True), (1, 1, True), (0, 1, True), (0, 0, True))
    out: Dict[str, Any] = {}
    for most in (9, 1, 0):
        for shape in shapes:
            out = shaped(*shape, most)
            if wire_len(out) <= limit:
                return out
    return out


class Cut(logdiskother.NotFound):
    """The detail answer the user got showed Operations' table cut by the cap (Turn.not_found): a "나머지" right after it
    is held -- Operations would go on with the next level, past the rows left out -- and answered with the sentence that
    shows the object's alerts whole. It ends with the next answer of anything else, as every such record."""
    __slots__ = ("first",)

    def __init__(self, first: str) -> None:
        super().__init__(first, "")
        self.first = first

    def names_before(self, request: str) -> bool:
        """A rest that says which list it means ("VM 나머지 보여줘", "VM 목록 다음 페이지 보여줘") is not Operations' bare
        rest: it goes where it went -- to the list the user was reading before the summary (QA r2 N2: held, it was told
        about an alert table it did not ask for). As askback.named_list lets a named rest past a question back."""
        return bool(askback._kinds(request or ""))

    def chosen_in(self, request: str, doc_from_ledger: bool) -> bool:
        return False

    def rest_held(self, request: str = "", detail: bool = False) -> Dict[str, Any]:
        none = "더 자세히 볼 내용은 아래 질문으로 봅니다" if detail else "이어서 보여줄 내용이 없습니다"
        return {"status": "ok", "ok": True,
                "reply": (f"{none} — 직전 답은 {self.first} 의 Operations 알림 표를 응답 상한에 맞춰 줄여 보인 것이라, '나머지' 로 "
                          "이으면 줄인 행을 건너뜁니다." + (" 아래 질문으로 이 대상의 알림 전체를 봅니다." if whole_request(self.first) else "")),
                "next": [whole_request(self.first) or issues.about_chip(self.first)], "note": "Print `reply` as is. Do not call another tool for it.",
                "used": {"source": SOURCE, "view": "held", "returned": "nothing to detail" if detail else "nothing to continue"}}

    def solution_held(self) -> Optional[Dict[str, Any]]:
        return None
