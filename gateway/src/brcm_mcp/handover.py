"""Answer a question the first product passed on, with the product it named.

Each product was written to run alone, so when a question belongs to another
product it says so and stops: vcenter_query answers "VM CPU 사용률 추이" with
error=not_available_yet, owned_by="VCF Operations" and a suggested_reply that
says Operations support comes "in the next version". Behind the gateway that
sentence is false -- Operations is mounted on the same endpoint -- and the
note in the same result tells the model NOT to call another tool, so the
user is told "not available" about data one tool away.

The product code stays as it is (the gateway does not edit servers/). This
middleware sees the refusal on its way out, calls the owning product's
query tool with the same sentence, and returns that answer instead. The
model still makes one call per question, which is what keeps a turn alive
on a 16K-context endpoint.

It also owns "나머지 보여줘" and a bare "해결 방법" across products. The products
remember their own last list, but none of them knows the gateway answered from
another product, and their own hand-off records (MCP_HANDOFF_DIR) are off inside
the gateway -- a call the gateway made and threw away wrote "I answered last"
there (#669 R669-1). Turn.last_product is the one record: after an
Operations answer, "나머지 보여줘" sent to vcenter_query paged the VM list
from two questions earlier (2026-10-14 QA). The gateway knows which product
answered last, so it sends the continuation there -- or, for Operations,
which has no paging, says so.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import json
import os
import logging
import re
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from .backends import (logs_kb_patterns, logs_object_name, logs_searched_phrases, ops_alert_topics, ops_capacity_words,
                       ops_detail_topics, vcenter_asks_space_users)
from . import backends, charts, colourkind, incident, infra, infraline, infratypo, issues, ledger, logdiskother, logsdocs, starter, statefine
from . import avisehost, future, language, notgreen, opsown, restaside, vccolour, vkspresence, vmlb, vmotionsum
from . import fleet as fleet_mod
from . import targets as targets_mod
from .vmtopo import complete as complete_vm_topology, is_vm_topology, segments_of, wire_len
from . import askback, halfanswer, helpask, issuesfirst, readonlyask, rowpick

log = logging.getLogger("brcm_mcp.handover")

# A forwarded call is never forwarded again: two products naming each other
# would otherwise bounce the sentence back and forth inside one request.
_forwarding = contextvars.ContextVar("brcm_handover_forwarding", default=False)
# The legacy vCenter (fleet key) the user's sentence names while its call is answered (targets.gate): the NSX lookup a
# VM picture makes on the side stays off -- its sentence is the gateway's and names no target, so the router would send
# it to VCF's NSX (2026-11-17). The other product's documents need no such switch: that call carries the user's
# sentence, and the router refuses it.
_legacy_held = contextvars.ContextVar("brcm_handover_legacy_held", default="")
# True while the middleware asks pre_route whether the place of a named log would be vCenter's to answer under its mark
# (logsdocs.COMPONENT; _log_place). Off, _logs_docs leaves the where shape to Logs: pre_route alone has asked nobody, and
# must not name a route that holds only when vCenter answers with the rows (the routing baseline reads it bare).
_log_component_named = contextvars.ContextVar("brcm_handover_log_component", default=False)
# The page chips the component answer before this call handed out (Turn.where_chips), for this call only.
_where_offered = contextvars.ContextVar("brcm_handover_where_offered", default=())

# Words that name a product this gateway does not mount even though they
# contain "Operations": vCenter's "operations" topic caught "VCF Operations
# for Logs 에서 로그 보여줘" and the gateway sent it to ops_query.
_NOT_MOUNTED = ("for logs", "for networks", "log insight", "loginsight",
                "로그 인사이트", "operations for log", "operations for network")

# Avi's members' VM column (#1092) and Avi's engine hosts (avisehost.py, #959 A-04) ask vCenter a question of the gateway's
# own, in follow_call's inner box. Its writes stay out of the user's memory only for the groups vCenter reads from the
# ledger, so both are added only where vCenter reads every group of its memory from it (ledger.follow_reads_vcenter) --
# not the groups the lookups were measured to write. That measurement (#1092 QA r5/r6, #1101 before QA r1) counted only
# the fields a lookup set to a value, and both lookups end in remember_fleet, which also empties rest_page/no_more_hint
# (rest) and kb_page/last_was_kb (doc): with doc or rest kept in vCenter's own slot, the page the user saw before Avi's
# answer was gone at "다음 페이지" (#1101 QA r1 P2-1). test_avi_se_host and test_avi_members_vm measure the writes as a
# diff from a full seed and check them against this gate.


def _vcenter_reads_ledger(turn: "Turn") -> bool:
    """Whether a lookup of the gateway's own may be asked of vCenter in this call: vCenter reads every group of its memory
    from the ledger (the setting), and this Turn was not made while the ledger's file rested. The setting alone is not
    enough: a Turn made in the rest (Turn.unread) is read by no group until the file is read again (A's #1104), so in that
    minute vCenter answers from its own slot and the lookup's remember_fleet emptied the list the user saw -- "VM 목록 ->
    Avi 점검 -> 다음 페이지" was "없습니다" (A's review on #1101, P2). One test for every question of the gateway's own to
    vCenter -- Avi's members' VM column, Avi's engine hosts, the vMotion summary's two (vmotionsum.run's `vcenter_ok`) --
    so they cannot drift (#1104 QA r1: the VM column's was left on the setting alone while the vMotion summary's had the
    Turn). Every merged answer's call (Handover._caller's required `vcenter_ok`) takes it too, or is a named exemption
    whose answer stands on vCenter's part -- the cause analysis, the vCenter's colour, the main issues, the VM's load
    balancer, the infrastructure overview (G-1 of #1104 QA r2 and A's review on #1113;
    test_turn_reread_779.TestEveryHiddenVcenterQuestionHasOneGate holds both lists)."""
    return ledger.follow_reads_vcenter() and turn.unread is None

# Only a bare continuation counts: "계속 발생하는 알람 보여줘" carries "계속" and
# is a new question. The products' own word lists are broader because each
# only pages its own list; the gateway moves the call to another product.
_PAGING = re.compile(
    # "다음 10줄 보여줘": Logs pages a plain view ten lines at a time (2026-10-21).
    r"^(?:나머지|계속|다음|그다음|이어서|더)(?:\d+(?:줄|개|건))?(?:것|거|도|들)?(?:은|는|도)?"
    r"(?:보여줘|보여주세요|보여|알려줘|알려주세요|줘|해줘|봐)?$"
    r"|^(?:showmore|therest|showtherest|continue|next|nextpage|more)$")

# Every mounted product pages its own answers now, so "나머지 보여줘" always goes to the product that
# answered last: Operations since 2026-10-19 (product_mcp/paging.py: "35개 중 11개" had no way to the
# rest), Logs since 2026-10-21 (a plain view ten lines at a time, and it says itself when there is
# nothing to continue). The gateway's "no paging" sentences for them went with that (removed 11-09).


# A question number typed in front of the question ("Q4 나머지 보여줘", "Q2. ESXi …"): the showcase
# sheet numbers its questions and the user pasted them with the number (159, 2026-10-22). "Q4 나머지
# 보여줘" then missed the continuation match, and the products' own word lists saw a stray "q4".
# Not "Q1 2026 …" -- a quarter, followed by a year.
_QUESTION_LABEL = re.compile(r"^\s*[Qq]\d{1,2}\s*[.):\]-]?\s+(?!\d)(?=\S)")


def strip_question_label(request: str) -> str:
    return _QUESTION_LABEL.sub("", request or "", count=1)


# A run of blanks longer than BLANK_RUN is cut to BLANK_RUN at the door (#627): "알림" + 20,000 blanks took
# pre_route 4.2 s (100,000: 106 s), the event loop and so every other call held meanwhile. The sentence patterns
# here and in the products read "\s*(…)?\s*" in hundreds of places and each such pair costs the square of a long
# run; cut, every run is short and they stay linear. No sentence needs more than 32 blanks in a row, and the
# products in this process see the cut sentence too (vcenter_mcp/nsx_mcp kb.fold_blank_runs is the same cut at
# their own door, for a server run alone).
BLANK_RUN = 32
_LONG_BLANKS = re.compile(r"\s{%d,}" % (BLANK_RUN + 1))


def fold_blank_runs(request: str) -> str:
    return _LONG_BLANKS.sub(lambda m: m.group()[:BLANK_RUN], request) if request else request


# The length limit at the gateway's door (#767 O-42, #696 Q696-4, #640 1·3). Only Operations had one (product_mcp/door.py):
# the same long sentence was refused or judged by whichever tool the model picked, and a non-blank repeat ("1" x 20,000,
# "a-" x 10,000) still cost the gateway's own patterns and vCenter's and NSX's seconds that a fold of blanks does not
# save. One door, before any routing, with Operations' value and answer, so that a long input gets the same reply from
# every tool. Copies of door.py's MAX_CHARS, SENTENCE_ARGS, TOO_LONG and the way it measures (squeeze, `name` stripped):
# a guarded import would switch the limit off unseen if Operations' package failed to load, and a limit must hold for the
# other products too. test_gateway compares every copy with door.py.
MAX_CHARS = 4_000
SENTENCE_ARGS = ("request", "name", "metric", "kind", "sort")
SQUEEZED_ARGS = ("request", "metric", "kind", "sort")
TOO_LONG = "request_too_long"
_BLANK_ANY = re.compile(r"\s+")
_UNSEEN = re.compile("[\u200b\ufeff]")


def _measured(key: str, value: str) -> str:
    """The argument as Operations' door reads it before it counts: blank runs one space (newlines too, U+200B/U+FEFF gone) in
    the sentence arguments, `name` with its ends stripped. Only for the count -- the products get what the fold left."""
    if key in SQUEEZED_ARGS:
        return _BLANK_ANY.sub(" ", _UNSEEN.sub("", value)).strip()
    return fold_blank_runs(value).strip() if key == "name" else fold_blank_runs(value)


def too_long(args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Operations' request_too_long answer when the sentence arguments together are over MAX_CHARS, else None. The sum, not
    each one, as door.too_long: the tools join request and metric before judging. The input is not echoed (the cap)."""
    sizes = {k: len(_measured(k, v)) for k, v in args.items() if k in SENTENCE_ARGS and isinstance(v, str) and v}
    sizes = {k: n for k, n in sizes.items() if n}
    total = sum(sizes.values())
    if total <= MAX_CHARS:
        return None
    arg = max(sizes, key=sizes.get)
    reply = (f"입력이 너무 깁니다(긴 공백을 줄인 뒤 {total:,}자, 상한 {MAX_CHARS:,}자). 읽지 않았습니다 -- "
             "질문을 줄여 다시 물어봐 주세요.")
    return {"error": TOO_LONG, "detail": f"입력이 {total:,}자입니다(가장 긴 칸 `{arg}` {sizes[arg]:,}자, 상한 {MAX_CHARS:,}자). "
                                         "판정하지 않았습니다(not read).",
            "suggested_reply": reply, "used": {"argument": arg, "chars": total, "max_chars": MAX_CHARS}}


def asks_for_rest(request: str) -> bool:
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    return bool(_PAGING.match(packed))


# A continuation said with the name of the list it continues: "알림 나머지 보여줘" after an alert list (#659 G-07, #372 4).
# No product pages on it -- each reads only a bare "나머지 보여줘" -- so Operations answered its first page again. A noun is
# taken only when it names the list the last answer gave: the last question asked for that kind of list (or, for alerts,
# Operations' last alert answer promised more), and the product that gave it lists that kind. Matched on the product
# alone, "알람 나머지" after a VM list went on with the VMs and "호스트 나머지" after an alert list with the alerts (review
# R760-2). The general nouns (목록·결과·표·항목) need only a question before them. Anything else is main's: a new question.
_LIST_NOUNS = (
    ("alert", re.compile(r"알림|알람|경보|(?<![a-z])(?:alerts?|alarms?)(?![a-z])", re.I), ("ops", "vcenter", "nsx")),
    ("log", re.compile(r"로그|(?<![a-z])logs?(?![a-z])", re.I), ("logs",)),
    ("vm", re.compile(r"가상\s*머신|(?<![a-z])vms?(?![a-z])", re.I), ("vcenter", "ops")),
    ("host", re.compile(r"호스트|(?<![a-z])hosts?(?![a-z])", re.I), ("vcenter", "ops")),
    ("datastore", re.compile(r"데이터스토어|(?<![a-z])datastores?(?![a-z])", re.I), ("vcenter", "ops")),
    ("cluster", re.compile(r"클러스터|(?<![a-z])clusters?(?![a-z])", re.I), ("vcenter", "ops")),
    ("list", re.compile(r"목록|리스트|결과|표|항목|(?<![a-z])lists?(?![a-z])", re.I), ("vcenter", "ops", "logs", "nsx")),
    # Avi's pool members ("멤버 나머지 보여줘" after "big-pool 풀 멤버 상태"): Avi's own continuation is the gateway's
    # (avi_members_rest below) -- the noun is taken only after a members answer that offered more.
    ("member", re.compile(r"멤버|서버|백엔드|(?<![a-z])(?:members?|servers?|backends?)(?![a-z])", re.I), ("avi",)),
)
# The noun first, at most one more list noun after it ("알림 목록 나머지"), one particle, then the continuation.
_NOUN_LEAD = (re.compile(r"^\s*([A-Za-z가-힣]+)\s+(\S.*)$", re.S),
              re.compile(r"^\s*([A-Za-z가-힣]+\s+[A-Za-z가-힣]+)\s+(\S.*)$", re.S))
_NOUN_PARTICLE = re.compile(r"(?<=[가-힣])(?:의|은|는|도)$")


def _names_the_last_list(word: str, product: str, listed: Optional[str], ops_alerts: bool) -> bool:
    for kind, noun, owners in _LIST_NOUNS:
        if noun.fullmatch(word):
            if product not in owners or listed is None:
                return False
            return kind == "list" or bool(noun.search(listed)) or (kind == "alert" and product == "ops" and ops_alerts)
    return False


# How the products offer the rest of a list: the chip "나머지 보여줘" (vCenter, NSX), or the sentence that names it -- Operations'
# "WARNING 4건은 '나머지 보여줘' 로", Logs' "다음 10줄을 보려면 '다음 10줄 보여줘'".
_PAGE_OF = re.compile(r"^(\d+)(?:\s*-\s*(\d+))?\s+of\s+(\d+)$")
_MORE_SAID = re.compile(r"['‘\"“](?:나머지\s*보여줘|다음\s*\d+\s*줄\s*보여줘)['’\"”]")


def offers_more(payload: Any) -> bool:
    """Whether an answer offers more of its list."""
    if not isinstance(payload, dict) or not answered(payload):
        return False
    chips = payload.get("next") if isinstance(payload.get("next"), list) else []
    if any(isinstance(c, str) and asks_for_rest(c) for c in chips) \
            or _MORE_SAID.search(f"{payload.get('reply') or ''}\n{payload.get('note') or ''}"):
        return True
    # vCenter's later pages drop the chip and say where they are instead: page "16-30 of 188".
    m = _PAGE_OF.match(str(payload.get("page") or payload.get("showing") or "").strip())
    return bool(m) and int(m.group(2) or m.group(1)) < int(m.group(3))


# "나머지 다 보여줘", "남은 거 전부 보여줘": the continuation with "all" in it (#852 G-71). No product pages on it and the
# gateway did not take it for a continuation, so a redirect pointing back at the tool went out and the model called
# again. Asked as the bare continuation: the products answer one page within the cap either way, and say what is left.
# "전부 다"·"모두 다" said twice and a polite "요" end (review R928 P3-1: "나머지 전부 다 보여줘" still went out twice).
_REST_ALL = re.compile(r"^\s*(?:나머지|남은\s*(?:거|것|건)?)\s*(?:것|거)?\s*(?:도|은|는)?\s*"
                       r"(?:(?:전부|모두)\s*다|다|전부|모두|전체|싹\s*다)\s*"
                       r"(?:보여\s*줘요?|보여\s*주세요|보여\s*줄래요?|보여요?|알려\s*줘요?|알려\s*주세요|줘요?|주세요)?\s*[.?!~]*\s*$"
                       r"|^\s*(?:show\s+(?:me\s+)?)?(?:all\s+the\s+rest|the\s+rest\s+all|everything\s+else|all\s+remaining)"
                       r"\s*[.?!]*\s*$",
                       re.I)


# The same continuation with a particle, "좀" or an asking end on it: "나머지만 보여줘", "그 나머지 보여줘", "나머지 좀 보여줄래?".
# _PAGING above does not take these, vCenter's own rule does (any sentence with "나머지" in it), so they stayed with the tool
# they were asked of: "VM 목록 -> an NSX document -> 나머지만 보여줘" of vcenter_query went on with the VM list of two answers
# back, and "나머지 보여줘" there with the document (QA of #1156). Asked as the bare one, every wording goes to the product that
# answered last. The whole sentence only: a noun before or after it ("VM 나머지만 보여줘", "나머지 VM 보여줘") names its list and
# is read as before, and so does "다음 페이지", which goes on with the list seen last in the tool asked.
_REST_ASK = r"(?:줘(?:요|봐요?)?|주세요|주라|줄래요?|주실래요?|주시겠어요?|(?:줄|주실)\s*수\s*있(?:어요?|나요|을까요?|습니까))"
_REST_SAID = re.compile(r"^\s*(?:그\s*)?나머지\s*(?:것|거)?\s*(?:들)?\s*(?:만|을|를|도|은|는)?\s*(?:좀|마저)?\s*"
                        r"(?:(?:보여|알려)\s*" + _REST_ASK + r"|보여요?|볼래요?|볼게요?|" + _REST_ASK + r"|부탁(?:해요?|드려요|합니다)?)?"
                        r"\s*[.?!~]*\s*$")


def _rest_tail(text: str) -> bool:
    return asks_for_rest(text) or bool(_REST_ALL.match(text or ""))


# A document by its number ahead of a bare continuation: "KB 440685 나머지만 보여줘", "p.529 나머지 보여줘", the chip's
# "VCF 9.1 문서 p.529 나머지 보여줘". The whole sentence: the number at its head, and what is left a continuation the
# gateway knows bare (_rest_tail) -- "나머지만" read as "나머지" (the admin's call on #1091, (나) for the document number
# only; test_cover_discarded G61-5r and G61-5s).
# The page: whatever names the document ahead of "p.N" (the chip's "VCF 9.1 문서 p.529", another manual's "Lenovo SR650 V4
# 이벤트 코드 p.52", or nothing) -- read against the page vCenter showed last, not against a list of document names (#1103
# QA r2 P3-B: "vcf x 문서" only, and the other manuals' chips stopped).
_DOC_LEAD = re.compile(r"^\s*(?:kb\s*[-#]?\s*\d{4,8}|(?P<doc>[^\n]{0,120}?)(?<![a-z0-9])p\s*\.?\s*(?P<page>\d{1,5}))(?:\s*의)?\s+",
                       re.I)
# The page of a document answer's head as the gateway kept it (Turn.last_ref, "VCF 9.1 문서 p.529 · VCF Operations").
_REF_PAGE = re.compile(r"^(?P<doc>.*?)\bp\.(?P<page>\d{1,5})\b")
_ONLY = re.compile(r"^(\s*(?:나머지|남은\s*(?:거|것)?))\s*만(?=\s|$)")
# A polite end on the continuation ("나머지 보여줘요"): the chip's sentence as the user may type it (#1103 QA r2 P3-B).
_POLITE_END = re.compile(r"요(?=\s*[.?!~]*\s*$)")


def _same_document(said: str, seen: str) -> bool:
    """Whether the document named ahead of "p.N" is the one vCenter showed: the same words, spaces and case aside, a version
    said shorter standing for the one shown ("VCF 9 문서" for "VCF 9.1 문서" -- not "VCF 9.0 문서")."""
    said, seen = (re.sub(r"\s+", "", x.lower()) for x in (said, seen))
    if not said or said == seen:
        return True
    shape = re.sub(r"\d+(?:\\\.\d+)*", lambda m: m.group(0) + r"(?:\.\d+)*", re.escape(said))
    return bool(re.fullmatch(shape, seen))


def doc_number_rest(request: str, reading: str = "") -> bool:
    """Whether the sentence is a document's number and a bare continuation, nothing else (see _DOC_LEAD), that vCenter is
    the one to answer. A KB number names one article whichever product holds it. A page number does not: each product's
    bundle numbers its own copy of the manual -- NSX's p.2773 is "Deploy an NSX Edge Cluster …", vCenter's "Set the
    Standby NSX Global Manager"; NSX's p.8786 "Port Groups", vCenter's "Sample Code for Storage" (#1103 QA r1 P2-1:
    handed on always, "p.2773 나머지 보여줘" after NSX's page opened vCenter's other page). So "p.N" is vCenter's only
    when the page vCenter showed last (`reading`, Turn.last_ref -- "" once another product answered) is that page of that
    document."""
    m = _DOC_LEAD.match(request or "")
    tail = _ONLY.sub(r"\1", request[m.end():]) if m else ""
    # The sentence as said first, the polite end taken off only where that does not read: "보여주세요" is a shape the bare
    # forms know, and taking its "요" leaves "보여주세", which they do not (#1103 QA r3 R3-1).
    if not (m and (_rest_tail(tail) or _rest_tail(_POLITE_END.sub("", tail)))):
        return False
    if m.group("page") is None:
        return True                                   # a KB number
    seen = _REF_PAGE.match(reading or "")
    if not seen or int(seen.group("page")) != int(m.group("page")):
        return False
    return _same_document(m.group("doc") or "", seen.group("doc"))


def continuation_shaped(request: str) -> bool:
    """Whether the sentence is a continuation in any shape the gateway knows: bare ("나머지 보여줘"), with "all" ("나머지 다
    보여줘"), or after one or two words ("호스트 나머지 보여줘", "알람 목록 나머지") whatever list they name. Only for
    back_to_the_caller: whether a redirect that points back at the tool called is the end of a continuation (#852 G-71 --
    the noun forms outside the last list kept that redirect, and the model's second call was the one cut, two calls)."""
    return _rest_tail(request or "") or names_its_list(request)


def names_its_list(request: str) -> bool:
    """A continuation said after one or two words -- "세그먼트 나머지 보여줘", "알람 목록 나머지" -- in the shapes
    continuation_shaped knows (the bare one and "나머지 다 보여줘" are not it)."""
    request = request or ""
    if _rest_tail(request):
        return False
    return any(m is not None and _rest_tail(m.group(2)) for m in (lead.match(request) for lead in _NOUN_LEAD))


def bare_continuation(request: str, product: str, listed: Optional[str] = None, ops_alerts: bool = False) -> str:
    """The bare continuation in "<list noun> 나머지 보여줘" when the noun names the list `listed` (the last question that
    was not a continuation) asked for of `product`, and for "나머지 다 보여줘" and "나머지만 보여줘" (_REST_ALL, _REST_SAID)
    always; else "". `ops_alerts`: Operations' last alert answer promised more."""
    if asks_for_rest(request):
        return ""
    if _REST_ALL.match(request or "") or _REST_SAID.match(request or ""):
        return "나머지 보여줘"
    for lead in _NOUN_LEAD:
        m = lead.match(request or "")
        if not m or not _rest_tail(m.group(2)):
            continue
        words = m.group(1).split()
        words[-1] = _NOUN_PARTICLE.sub("", words[-1])
        if all(_names_the_last_list(w, product, listed, ops_alerts) for w in words):
            # The words every product pages on, not the user's: vCenter reads "다음"/"next"/"more" only in some shapes and
            # Operations not "continue" at all, so "VM next" without its noun came back as no_match (review R760r3-1). A tail
            # with a number ("다음 10줄 보여줘", "나머지 15개") says how much, and goes as said.
            tail = m.group(2).strip()
            return tail if re.search(r"\d", tail) and asks_for_rest(tail) else "나머지 보여줘"
        return ""
    return ""


# Whether logging is on, wired up or kept is the product's setting, not log
# lines: "NSX 방화벽 로그 활성화된 규칙 목록" is a DFW rule list, "Log Insight 연동
# 상태" and "이벤트 로그 보존 정책" are configuration (QA 2026-10-16). Only those
# settings shapes: the bare words (연동, 보존, 꺼진, 비활성, integration) also
# name events people search logs for -- "NSX 연동 실패 로그", "VM 꺼진 시점 로그",
# "SSH 비활성화 로그", "esx08 로그 보존된거" (QA round 2).
_LOG_CONFIG = re.compile(
    r"연동\s*(?:상태|설정|여부)|(?:보존|보관)\s*(?:정책|기간|설정)|활성화\s*(?:여부|상태)"
    r"|(?:활성화\s*(?:된|되어\s*있는|돼\s*있는)|켜진|켜져\s*있는)[^.?!]{0,20}?(?:규칙|목록|설정|rules?|list)"
    r"|\bretention\b|\bintegration\s+status\b|\benabled\s+(?:rules?|list)\b", re.I)
# Something that happened -- a failure, a reason, a moment, a person, a record
# -- makes even a settings-shaped sentence a search of the log lines.
_LOG_EVENT = re.compile(r"실패|오류|에러|이유|원인|시점|언제|누가|사람|이후|이전|기록"
                        r"|\b(?:fail\w*|errors?|why|when|who)\b", re.I)


# Failed logins are log events (vCenter SSO, ESXi hostd, NSX): "지난 24시간 로그인 실패 이벤트 있어?" went to
# ops_query as an alert question and listed NTP alerts (developer A, 2026-10-19).
_LOGIN_FAIL = re.compile(r"로그인\s*실패|인증\s*실패|login\s*fail|failed\s*log\s*-?in|authentication\s*fail|"
                         r"비밀번호\s*(?:틀|실패)|password\s*fail")


# The log storage filling up -- an appliance partition, not the lines in it (#513, 159 11-11): "/storage/log 가 꽉 찼어"
# went to logs_query on the word 로그 and came back as "전체 106217372줄 중 1~10번째 줄" of every host, which the model read
# as the cause; KB 313077 "vCenter log disk exhaustion or /storage/log full" was the answer.
# What names the storage: a partition path or 로그 with a storage word. /var/log only bare -- "/var/log/hostd.log 에 full
# 이라는 말 있어?" names a FILE to search, and with the path alone counting it lost its log search (review R528-1).
_LOG_STORE = re.compile(r"/?storage/log(?![a-z])|/?var/log(?![a-z])(?!/[\w.-])|(?<![a-z])storage\s+log(?![a-z])"
                        r"|/scratch(?![a-z])|(?<![a-z])scratch\s*(?:파티션|partition)"
                        r"|로그\s*(?:디스크|파티션|볼륨|저장\s*(?:소|공간))"
                        r"|(?<![a-z])logs?\s*(?:disk|partition|volume|storage)(?![a-z])", re.I)
# 찬 too: "/storage/log 가 꽉 찬 원인", "가득 찬 상태야" are the same symptom in the attributive form (R528-3).
# "다 찼어" is the same symptom (#659 G-9: "/storage/log 다 찼어", "로그 파티션이 다 찼어" went to the log search). "다" takes the
# filled forms only: 찼, 찬 (not 찬찬히·찬성), 찹니다, and 차 with 서·있·버 behind it ("다 차서", "다 차 있어", "다 차버렸어") --
# not 참 ("로그 다 참조해서 원인 알려줘" went to the partition documents, review R750-1) and not a bare 차 ("다 차단").
_FULL_KO = r"(?:(?:꽉|가득)\s*(?:찼|참|차|찬)|다\s*(?:찼|찬(?!찬|성)|찹니다|차(?=\s*(?:서|있|버))))"
# 용량·공간 only with what happened to it ("남은 공간이 없어"): alone they are part of the storage's own name, and "로그 저장 공간 설정",
# "/storage/log 공간", "로그 파티션 용량 확인" were taken for the symptom (R528-13). Read on the sentence WITHOUT the storage word
# for the same reason (log_store_space).
_SPACE_GONE = r"(?:용량|공간|자리)\s*(?:(?:이|가|도)\s*)?없"
_LOG_FILLED = re.compile(_FULL_KO + r"|넘쳤|넘침|부족|모자라|(?<![a-z])full(?![a-z])|exhaust|" + _SPACE_GONE +
                         r"|(?<!\d)100\s*%|정리|비우|비워|삭제|지우|늘리|확장|증설", re.I)
# Without a storage word only 로그 with its own predicate right behind it ("로그가 꽉 찼어", "로그 용량이 부족해"). The first cut
# took 로그 and a full word ANYWHERE in the sentence, and every search for lines that say so went to the documents
# even from logs_query: "어제 disk full 로그 있어?", "esx08 heap full 로그 원인", "데이터스토어가 꽉 찼어 로그 확인해줘" (R528-1).
# Not "꽉 찼다는 …": that reports what an alert or a line said ("로그 꽉 찼다는 알림 원인" is an alert and its logs).
# Not a kind of log either ("감사 로그가 가득 찼어"): whether that is the partition or the audit trail is not ours to guess,
# so the answer main gave -- the log search -- stays.
_LOG_ITSELF_FULL = re.compile(r"(?<!감사\s)(?<!감사)(?<!audit\s)(?<!이벤트\s)(?<!이벤트)(?<!보안\s)(?<!보안)"
                              r"로그(?:가|이)?\s*(?:" + _FULL_KO + r"(?!\s*다는)|(?:용량|공간)\s*(?:(?:이|가)\s*)?(?:부족|모자라))", re.I)
# A figure about the partition ("/storage/log 사용량 보여줘", "얼마나 남았어") is not the symptom whose fix is in the
# documents, and not a log search either.
_LOG_STORE_FIGURE = re.compile(r"사용량|사용률|추이|얼마|몇\s*(?:%|퍼센트|기가|gb)|남았|남은|usage|trend", re.I)
# ... unless the figure IS the symptom: "/storage/log 사용률 100%", "사용량이 꽉 찼어" (R528-3).
_LOG_FIGURE_FULL = re.compile(_FULL_KO + r"|넘쳤|넘침|부족|모자라|(?<![a-z])full(?![a-z])|exhaust|(?<!\d)100\s*%|" + _SPACE_GONE, re.I)
# Lines asked for in so many words stay a log search: "syslog 서버 디스크 full 오류 로그 보여줘", "/var/log 삭제 로그 있어?",
# "디스크가 꽉 찼다는 로그 있어?", "… full 이라는 말 있어?". One optional particle with ITS OWN spaces: `\s*(?:를|들)?\s*` put two
# runs of spaces side by side and "로그" + 32,000 spaces took 23 seconds (R528-4).
# A storage word does not change that (R528-12): "esx08 로그 디스크 full 로그 봐줘", "지난 1시간 로그 파티션 부족 로그" (로그 as the
# sentence's last word is what is asked for -- the storage's own name never ends in it), "search logs for log disk full".
# English only with the plural or "log lines": "the log volume is full" and "show log disk usage" name the storage.
# The run after show/find is bounded: `.*` from every "show" of a long input is the quadratic shape of R528-4 again.
_LOG_LINES_ASKED = re.compile(r"로그\s*(?:(?:를|들|가|이|도|좀)\s*)?(?:보여|찾|검색|분석|조회|에서|있|나왔|나와|찍혔|찍혀|확인|알려|봐|줘)"
                              r"|로그[\s?.!]*$"
                              r"|(?:오류|에러|error)\s*로그|메시지\s*(?:가\s*)?있"
                              r"|다는\s*(?:로그|메시지)|라는\s*(?:말|로그|메시지|문구)"
                              r"|(?<![a-z])(?:show|search|find|any|get)(?![a-z])[^.?!\n]{0,60}?(?<![a-z])logs(?![a-z])"
                              r"|(?<![a-z])log\s+lines(?![a-z])|(?<![a-z])logs?\s+(?:about|for|with|saying)(?![a-z])", re.I)
# "logs" as the last word, as 로그 is above: "log partition full logs" asks for them (#659 G-10) -- unless they are what
# filled the partition: "/storage/log is full of logs", "/var/log full because of hostd logs" are the symptom (A's review R760b-2).
_LOGS_LAST = re.compile(r"(?<![a-z])logs[\s?.!]*$", re.I)
_LOGS_FILLED_IT = re.compile(r"(?<![a-z])(?:of|with|by|from)\s+(?:[a-z][\w.-]*,?\s+(?:(?:and|or)\s+)?){0,3}logs[\s?.!]*$", re.I)
# An alert about the log disk is an alert question -- its list, its count, its logs, whether it fired -- and main's answer for
# it stays, the same from every tool: read as the symptom, "로그 디스크 공간 부족 알림 목록" went to the documents from vcenter_query
# and to Operations' alert list from logs_query (R528-10). No exception by wording held: "…알림이 떴어" took "알림 떴나?" and "발생 여부" with
# it (R528-15), and "조치·해결·어떻게" took "알림 해결됐어?", "조치 이력", "어떻게 됐어" (R528-17). So this route leaves every
# sentence with an alert word alone (admin, 2026-11-14). 경보 is an alert word too: "로그 파티션 부족 경보가 울려" went to the
# documents while the same sentence with 알림 was main's (#659 G-10, #630). Not 경고: it is also a log level, the alert routes do
# not count it (see asks_for_alert_logs), and left out of the documents here "로그 파티션 부족 경고가 떴어" fell to a search of
# the lines (A's review R760b-1) -- a warning banner about the partition is the symptom.
_LOG_ALERT_SAID = re.compile(r"알림|알람|경보|(?<![a-z])(?:alerts?|alarms?)(?![a-z])", re.I)


def log_store_space(request: str) -> bool:
    """A sentence about the space of a log partition (the symptom or a figure): never a search of the log lines."""
    text = request or ""
    if _LOG_LINES_ASKED.search(text) or (_LOGS_LAST.search(text) and not _LOGS_FILLED_IT.search(text)):
        return False
    if _LOG_ALERT_SAID.search(text):
        return False
    if _LOG_STORE.search(text):
        return bool(_LOG_FILLED.search(_LOG_STORE.sub(" ", text)) or _LOG_STORE_FIGURE.search(text))
    # Without a storage word a Kubernetes sentence is about that workload's logs ("파드 로그가 꽉 찼어 원인", "CrashLoopBackOff
    # 원인 로그가 가득 찼어"): the cause rungs' own judgement of what a Kubernetes sentence is, and main's answer (R528-16).
    return bool(_LOG_ITSELF_FULL.search(text)) and not _kubernetes_said(text)


def asks_log_disk(request: str) -> bool:
    """"/storage/log 가 꽉 찼어", "로그 파티션 공간 부족": the symptom -- its fix is in the documents (#513)."""
    text = request or ""
    return log_store_space(text) and bool(not _LOG_STORE_FIGURE.search(text) or _LOG_FIGURE_FULL.search(text))


def asks_for_log_lines(request: str) -> bool:
    low = (request or "").lower()
    if log_store_space(request):
        return False
    # Settings, policy and definition questions about failed logins stay with the product
    # ("ESXi 로그인 실패 잠금 횟수 설정", "인증 실패 KB", QA 7c5bad6 M2).
    if _LOGIN_FAIL.search(low) and not re.search(
            r"설정|정책|policy|config|\bkb\b|문서|정의|definition|몇\s*번이면|잠금\s*횟수|lockout", low):
        return True
    if any(w in low for w in ("설정", "config", "loghost", "loglevel", "로그 레벨", "for networks", "flow")):
        return False
    if _LOG_CONFIG.search(low) and not _LOG_EVENT.search(low):
        return False
    return "로그" in low or bool(re.search(r"\b(logs?|syslog)\b", low))


# 위치 only as a word: "스위치" holds it, and every distributed-switch cause or
# log question was taken for a how-to and kept away from logs (lab 2026-10-16).
# "경로" and "어떻게" are how-to words: "vCenter 로그 경로 알려줘", "어떻게 다운로드해",
# "syslog 어떻게 보내?" are document questions, and listing only some how-to
# verbs sent the rest to logs_query (QA round 2). Two exceptions, not a list
# of verbs: "경로" in a storage fault is a path that failed ("esx08 APD 경로
# 다운 로그", "HBA 경로 실패 원인"), and "어떻게 돼?" without a procedure verb
# asks for a state ("장애 원인은 어떻게 돼?").
# "지정하는 법", "받는 법" are the same question as "방법" (QA round 2 script).
# "어디서 봐?", "로그 내보내기", "Logs 로 보내려면?" are the same document
# question in other words; without them the sentence went to logs_query and
# came back as log lines (QA round 3). "~려면" counts only as a question
# ("보내려면?", "보내려면 어떻게"): "esx08 장애 원인 파악하려면 로그 보여줘" asks
# for the logs (final review 2026-10-16).
# Paired quotes only (same rule as logs_mcp.service._QUOTED): an apostrophe makes no phrase.
_QUOTED = re.compile(r"[\"“”][^\"“”]{2,80}[\"“”]|['‘’`][^'‘’`]{2,80}['‘’`]|[「『][^」』]{2,80}[」』]")
_HOW_TO = re.compile(r"방법|절차|어떻게|(?<![가-힣])위치|경로|번들|bundle|수집|는\s*법(?![가-힣])"
                     r"|어디서\s*(?:봐|보|확인)|내보내기|\bexport"
                     r"|려면\s*(?:[?？.]|$|어떻게|뭘|무엇|뭐|어디)"
                     r"|how (do|to)|\bwhere\b", re.I)
_STORAGE_PATH = re.compile(r"스토리지|storage|hba|multipath|다중\s*경로|\bpaths?\b|apd|pdl|lun", re.I)
# 다운 but not 다운로드: "로그 다운로드 경로" is where to download, not a path that went down.
_PATH_FAULT = re.compile(r"장애|실패|다운(?!로드)|끊|에러|오류|\b(?:down|fail\w*|errors?|lost)\b", re.I)
# Without a storage word only an outage counts ("esx08 경로 다운 로그", QA round
# 3); "로그 경로 오류" may well mean a wrong log path setting, so error words do not.
_PATH_OUTAGE = re.compile(r"장애|실패|다운(?!로드)|끊|\b(?:down|fail\w*|lost)\b", re.I)
# Where a log file is, even about a failure: "vMotion 실패 로그 경로 어디야?" read the
# 경로 as a failed path and came back as log lines (BACKLOG #70, 100-question run).
_LOG_FILE_PATH = re.compile(r"로그\s*(?:파일\s*)?(?:의\s*)?경로|경로\s*(?:가|는|이)?\s*어디|log\s*(?:file\s*)?(?:path|location)", re.I)
_HOW_STATE = re.compile(r"어떻게\s*(?:돼|되어|된|됐|되나|되는지)")
# What already happened -- "어떻게 된건지", "어떻게 됐는지" -- or a bare "어떻게 돼?"
# is a state even next to a procedure verb: "esx08 어떻게 된건지 로그 확인해줘"
# asks for the log lines, the 확인 is the request, not the topic (QA round 3).
# "어떻게 되는지 확인" stays a how-to (QA round 2 test).
_HOW_HAPPENED = re.compile(r"어떻게\s*(?:된|됐|되었|돼(?=\s*(?:[?.!]|$)))")
_PROCEDURE = re.compile(r"확인|설정|조회|봐|보나|보면|보는|볼\s*수|다운로드|내려\s*받|받(?:아|나|는|으)"
                        r"|남기|남겨|보내|변경|지정|생성|만들|해야|하나요|하면|하는\s*법")
# Log forwarding that is not working is a state for logs_query, not "how to
# collect": "esx08 로그 수집 안 되는 이유", "로그 수집되고 있어?" stayed with the
# product (QA round 3). "로그 수집 방법" keeps its 방법 and stays a how-to.
_COLLECT_STATE = re.compile(r"수집[^.?!]{0,8}?(?:안\s*(?:되|돼|됨)|실패|이유|(?:되|돼)고\s*있|돼\s*있)")


def is_how_to(request: str) -> bool:
    """A question about how to do something, which the documents answer."""
    # Quoted words are what a log line says, not the question: "'NFS datastore export' 들어간
    # 로그 찾아줘" asks for lines, and its "export" sent it to the documents (159, 2026-10-21).
    # Only when logs_query would search for them (its own searched_phrases): '"vCenter 로그 번들
    # 수집 방법" 문서 보여줘' quotes the document's title, and without its 방법 it went to the logs
    # (QA H3 on the rehearsal branch).
    text = request or ""
    if logs_searched_phrases(text):
        text = _QUOTED.sub(" ", text)
    if _STORAGE_PATH.search(text) and _PATH_FAULT.search(text):
        text = re.sub(r"경로", " ", text)
    elif ("경로" in text and _PATH_OUTAGE.search(text) and not _LOG_FILE_PATH.search(text)
          and ("로그" in text or re.search(r"\blogs?\b", text, re.I) or object_name(text))):
        # A path on a named object or in a log question that went down is a
        # fault; "HBA 경로 장애 해결 방법" still has 방법, "경로 다운 시 조치"
        # names nothing and stays with the documents.
        text = re.sub(r"경로", " ", text)
    if _COLLECT_STATE.search(text):
        text = re.sub(r"수집", " ", text)
    text = _HOW_HAPPENED.sub(" ", text)
    if not _PROCEDURE.search(text):
        text = _HOW_STATE.sub(" ", text)
    return bool(_HOW_TO.search(text))


def asks_for_alert_logs(request: str) -> bool:
    """"심각 알람 난 객체의 관련 로그 분석해줘": an alert AND its logs.

    The model sent it to ops_query (first lab, 2026-10-15), which lists the
    alert and stops -- the logs half is lost and no refusal comes back for
    the owner handover to act on. Only logs_incident reads both. A how-to
    ("vCenter 알람 로그 수집 방법") stays with the documents, as in
    asks_for_log_search (QA 2026-10-16).
    """
    low = (request or "").lower()
    # 경고 is also a log level ("vCenter 경고 로그" = warning lines), so it counts as an alert only next to
    # an Operations alert topic ("NTP 경고 로그 보여줘"), exactly where topic_alert counts it: asked of
    # logs_incident that sentence got alert='ntp', asked of ops_query it went to logs_query (QA #55).
    return ((bool(_ALERT_WORD.search(low)) or bool(topic_alert(request))) and asks_for_log_lines(request)
            and not is_how_to(request))


def asks_for_log_search(request: str) -> bool:
    """"NSX 지난 1시간 오류 로그 보여줘": log lines of a product, asked of that
    product's tool. nsx_query answered "not a topic I cover" and stopped --
    its refusal names no owner, so the owner handover never fired (first
    lab, 2026-10-15). A how-to about logs ("로그 번들 수집 방법") stays with
    the product's documents."""
    return asks_for_log_lines(request) and not is_how_to(request)


# An alert in the sentence: logs_incident's question (alert + logs), not a log search alone.
# re.I: the alert-list rung runs it on the sentence as typed, and "Alert 현황", "ALERT 목록" stayed with
# logs_query as the 24-hour log summary while "alert 현황" moved (#234 by spelling; refactor B1, 11-09).
_ALERT_WORD = re.compile(r"알람|알림|경보|alert|alarm", re.I)
# vCenter's own alarms ("vCenter 알람", "트리거된 알람", "vSphere 알람"): vcenter_query's, never Operations' (#234 boundary 1).
_VC_ALARM_WORD = re.compile(r"vcenter|vsphere|트리거|triggered", re.I)
# An alert's own name in the sentence ("Host has lost connection to vCenter Server 알림 어떤 호스트에서 났어?"): a run of
# four or more English words with no alarm/list word of its own. Its "vCenter" is the object of the name, not whose
# alarms are asked, so the vCenter-alarm boundary reads the sentence without it (#659 G-06). "show me vCenter alarms"
# and "vCenter 알람" keep their word -- the alarm word is in the run, or there is no run.
# Latin words only ("vCenter의" is not one of the run, review R750r2-2). The product's name in the run is whose alarms are
# asked ("vCenter Host connection and power state 알람", "VMware vCenter Server Appliance 알람", "ks-vcs9 vCenter Server
# Appliance 에 뜬 알람") unless it is the object of the alert's name ("… lost connection to vCenter Server", "… protected by
# vSphere HA") or the subject of its verb ("vCenter Server is down": a statement about vCenter, an alert another product raises).
_ALERT_NAME_RUN = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z][A-Za-z0-9.-]*(?:\s+[A-Za-z][A-Za-z0-9.-]*){3,}(?![A-Za-z0-9])")
_RUN_KEEPS = re.compile(r"alarm|alert|list|show|triggered|트리거"
                        r"|(?<!\bto\s)(?<!\bby\s)(?<!\bof\s)(?<!\bfrom\s)(?<!\bwith\s)(?<![A-Za-z])(?:vcenter|vsphere|vcsa)(?![a-z])"
                        r"(?!(?:\s+(?:server|appliance))*\s+(?:is|has|was|are|not)\b)", re.I)


def _vc_alarm_word(request: str) -> bool:
    plain = _ALERT_NAME_RUN.sub(lambda m: m.group(0) if _RUN_KEEPS.search(m.group(0)) else " ", request)
    return bool(_VC_ALARM_WORD.search(plain))
# "X 말고/제외하고 …": X is excluded, never the object of the forwarded question (A's review on #371).
_EXCLUDING = re.compile(r"제외|말고|빼고|뺀|빼면|외에|except|excluding|besides|other\s+than", re.I)
# What Operations reports about Kubernetes objects: their state, counts and colours.
_K8S_STATE = re.compile(r"상태|status|health|노란|빨간|주황|색|개수|수가|숫자|count|버전|version")
# The bare state word, which a pod state named in the sentence is ("CrashLoopBackOff 상태 원인").
_K8S_STATE_WORD = re.compile(r"상태|status")
_CAUSE = re.compile(r"원인|이유|왜|무슨 ?일|root cause|\bwhy\b", re.I)
# "원인 찾는 법", "원인을 파악하는 방법": how to find a cause -- a procedure the documents hold, not a cause
# analysis of one object (#396, 159 journal 2026-11-09). Read where _CAUSE would otherwise close the KB route.
_CAUSE_HOWTO = re.compile(r"원인[^.?!\n]{0,6}(?:찾|파악|확인)[^.?!\n]{0,4}(?:법|방법|절차)(?![가-힣])")
# Not a procedure: a period ("지난주 CPU 급증 원인 분석 방법") is Operations' trend, and an object named in the
# sentence ("esx08 장애 원인 찾는 법") is that object's incident even when the model left `name` empty (A's P3 on #405).
_CAUSE_HOWTO_NOT = re.compile(r"지난|최근|어제|오늘|이번|\d+\s*(?:분|시간|일|주|개월|달)|급증|추이|trend", re.I)
_SEVERITY = re.compile(r"심각(?!하게|한|히)")
# A fault, said plainly. "문제/이슈" alone are too broad ("이번 주 이슈와 원인
# 요약" is Operations' environment review), and alerts have their own route.
_FAULT = re.compile(r"에러|오류|장애|실패|크래시|error|fail|crash|panic|psod|xid", re.I)
# Kept with the product the instructions name (QA 2026-10-15, second pass):
# alerts and their recommended actions are ops (an NSX alarm is nsx), a lost
# host connection has its own Operations path, performance and capacity are
# ops, documents answer "원인과 해결/조치/KB".
_CAUSE_ELSEWHERE = re.compile(
    r"알람|알림|경보|alarm|alert|"
    # Operations' own subjects: backups, password rotation, certificates (QA 2026-10-15).
    r"백업|backup|비밀번호|password|rotation|로테이션|인증서|certificate|"
    r"not.?responding|응답 ?없|응답하지|응답이 없|연결 ?끊|연결이 끊|끊겼|끊긴|끊어|disconnect|lost connection|"
    r"연결 해제|호스트 ?다운|호스트가 다운|host down|통신 ?두절|통신이 끊|"
    r"cpu|메모리|memory|사용률|usage|성능|performance|용량|capacity|느려|slow|latency|지연|contention|"
    r"drop|공간|부족|"
    r"해결|조치|kb\b|문서|가이드|guide|방법|절차", re.I)
def object_name(request: str) -> str:
    """The object a cause question is about, exactly as logs_incident finds it.

    Handing over a sentence logs_incident finds no object in brings back the
    worst alert anywhere, so the decision must be logs' own: this calls
    logs_mcp.timewin.object_name through the guarded import in backends.py.
    A copy kept here drifted ("e1000e 드라이버 장애 원인" went to logs_incident
    after logs learnt driver words, QA round 2).
    """
    return logs_object_name(request)


def asks_for_cause(request: str, has_name: bool) -> bool:
    """"esx08 장애 원인이 뭐야?" asked of ops_query: Operations hands cause
    questions to the documents (vcenter_query), and the logs were never
    read (QA 2026-10-15). Only logs_incident reads alerts and logs. Narrow
    on purpose: a cause question that belongs to another product stays.

    Only with a target -- the name argument or an object in the sentence.
    Without one ("vMotion 실패 원인 알려줘", "BGP 세션 실패 원인", "이 호스트의
    에러 원인") logs_incident analysed the worst alert anywhere, an unrelated
    GPU alert (QA 2026-10-16); the product's own documents answer those.
    """
    text = request or ""
    if not (_CAUSE.search(text) and _FAULT.search(text)):
        return False
    if _CAUSE_ELSEWHERE.search(text) or is_how_to(text):
        return False
    return has_name or bool(object_name(text))


# Why/what about an alert, and the alert words themselves (경고 too: Operations' alert word).
_ALERT_DETAIL_ASK = re.compile(r"왜|원인|이유|상세|자세히|자세한|떴|뜨는|\bwhy\b|cause|detail", re.I)
_ALERT_ANY = re.compile(r"알람|알림|경보|경고|alert|alarm", re.I)


def asks_ops_alert_detail(request: str) -> bool:
    """"지난 24시간 NTP 알림 왜 떠?", "지난 30일 라이선스 알림 왜 떴어?" asked of logs_incident: a question
    about one alert topic Operations' alert detail answers (its symptoms, objects, period). logs_incident
    picked the most severe alert anywhere and ignored the topic (159 Open WebUI, 2026-10-22). Not when
    the sentence asks for logs ("NTP 알림 관련 로그 보여줘", "… 원인 로그 분석") or how to do something.

    The topic is Operations' own: a _DETAIL_TOPIC word (NTP, 라이선스/license), or two or more of its
    Korean alert-name words ("데이터스토어 디스크") -- the same two-word rule the ops path uses to match
    an alert definition by Korean words.
    """
    text = request or ""
    low = text.lower()
    if not (_ALERT_ANY.search(low) and _ALERT_DETAIL_ASK.search(text)):
        return False
    if asks_for_log_lines(text) or is_how_to(text):
        return False
    topics, ko_words = ops_alert_topics()
    if any(re.search(r"(?<![a-z0-9_-])" + re.escape(t) + r"(?![a-z0-9_-])" if t.isascii() else re.escape(t), low)
           for t in topics):
        return True
    return sum(1 for w in ko_words if w in low) >= 2


# A request for a fix or a procedure: what the KB's Resolution sections answer. Narrower than
# is_how_to on purpose -- its 경로/위치/수집/where also mean a disk path or a VM's location
# ("vm01 디스크 경로"), and with a name those are inventory questions.
_KB_ASK = re.compile(r"방법|절차|해결|조치|는\s*법(?![가-힣])|how\s+(?:do|to)\b"
                     r"|\b(?:resolve|resolution|fix|workaround|troubleshoot\w*)\b", re.I)
# Words a bare follow-up is made of ("조치 방법은?", "구체적인 해결 방법 KB 문서를 확인"). Such a
# sentence refers to the previous answer, which the tool that gave it remembers (instructions:
# "goes to the tool that answered the previous question"), so it is never moved.
_KB_FILLER = re.compile(
    r"방법|절차|해결|조치|법|알려|보여|주세요|줘|좀|구체적인?|자세한?|자세히|상세한?|kb|문서|확인|해|하|뭐|무엇|어떻게"
    r"|은|는|이|가|을|를|요|야|의|도|그|이거|그거|저거|위|앞|이것|그것"
    r"|how|to|do|i|it|this|that|the|fix|resolve|resolution|workaround|please", re.I)
# Operations answers these how-tos itself: an alert's recommendation ("NTP Servers are not reachable
# 의 조치 방법은?", ops _alert_fix_query), its own subjects (backups, passwords, certificates,
# licences) and VKS documents. Moving them would replace that answer with a vCenter KB search.
_OPS_OWN_HOWTO = re.compile(r"백업|backup|비밀번호|패스워드|password|rotation|로테이션|인증서|certificate"
                            r"|라이[선센]스|licens|\bntp\b", re.I)
_NSX_WORD = re.compile(r"(?<![a-z])(?:nsx|t0|t1|dfw|edge|tep|geneve|bgp|ospf)(?![a-z])|엣지|세그먼트|분산\s*방화벽",
                       re.I)
# Subjects only NSX has, asked of ops_query/vcenter_query without a product word: "서비스 정의 목록" sent
# to ops_query ended as "no route" (ops200 #127, 159, 2026-10-30). Narrow on purpose -- the words
# vCenter and Operations also use (segment, edge, uplink) stay with the tool the model picked.
# 트랜스포트 is NSX's own wording -- its follow-up chips say "트랜스포트 노드 상태 보여줘" -- and it was
# missing here, so "트랜스포트 노드 연결 끊김 조치 방법" asked of logs_query was handed to vCenter's
# documents, which have no transport node (QA 2026-11-03). 전송 노드 alone was the Korean here.
_NSX_ONLY = re.compile(r"서비스\s*정의|service\s*definitions?|전송\s*(?:노드|영역|존)|transport\s*(?:nodes?|zones?)"
                       r"|트랜스포트\s*(?:노드|영역|존)"
                       r"|분산\s*방화벽|(?<![a-z])dfw(?![a-z])|tier\s*-?\s*[01]\s*(?:게이트웨이|gateway)", re.I)


# How a fix is asked for, spaced or not: "해결방법" typed without the space was a subject and went
# to a plain KB search (KB 344773, VCSA backup partitions; 159 showcase F3, 2026-10-22), and so were
# "해결법", "조치방법", "어떻게 해결하나", "어떻게 풀어", "고치는 방법". Taken out before the words are
# read, so what is left is the subject, if any.
_FIX_ASK = re.compile(
    r"(?:어떻게\s*)?(?:해결|조치|수정|복구)\s*(?:방법|법|책|절차|해\w*|하\w*|할\w*|되\w*)?"
    # Not a bare 풀: "리소스 풀", "스토리지풀" are pools.
    r"|(?:어떻게\s*)?(?:고치\w*|고쳐\w*|고칠\w*|풀어\w*|푸는|풀려면|풀\s*수)\s*(?:방법|법)?"
    r"|\bhow\s+(?:do\s+i\s+|can\s+i\s+|to\s+|should\s+i\s+)?(?:fix|resolve|solve)\w*(?:\s+(?:it|this|that))?", re.I)


# "알려줘", "보여주세요" typed as one word were a subject too ("해결방법 알려줘").
_ASK_TAIL = re.compile(r"(?:알려|보여|가르쳐|설명해)\s*(?:줘|주세요|줄래|주라|줄\s*수\s*있어)|해\s*(?:줘|주세요)")


def asks_fix(request: str) -> bool:
    """Whether the sentence asks how to fix something, in any of the spellings _FIX_ASK knows."""
    return bool(_FIX_ASK.search(request or "") or _KB_ASK.search(request or ""))


def _has_subject(request: str, also: Optional[re.Pattern] = None) -> bool:
    """Whether the sentence says what it is about, beyond how-to and filler words (and `also`)."""
    for word in re.findall(r"[0-9A-Za-z가-힣]+", _ASK_TAIL.sub(" ", _FIX_ASK.sub(" ", request or ""))):
        stem = re.sub(r"(?:은|는|이|가|을|를|에|의|도|요|야)$", "", word) or word
        if not any(rx.fullmatch(w) for rx in (_KB_FILLER, also) if rx for w in (word, stem)):
            return True
    return False


# A fix for failed logins is a document question, not a log search: "vCenter SSO 로그인 실패 해결 방법"
# was taken for log lines (_LOGIN_FAIL) and stayed with logs_incident, which has no Resolution (159
# showcase F3, 2026-10-22). Only while the sentence asks for no lines, records or counts ("로그인" is
# no 로그).
_FIX_WORD = re.compile(r"해결|조치|방법|절차|\b(?:fix|resolve|resolution|workaround)\b", re.I)
_LINES_WORD = re.compile(r"로그(?!인)|\blogs?\b|syslog|기록|이벤트|\bevents?\b|찾아|검색|몇\s*번|건수|언제|누가", re.I)


def login_failure_fix(request: str) -> bool:
    low = (request or "").lower()
    return bool(_LOGIN_FAIL.search(low) and _FIX_WORD.search(low) and not _LINES_WORD.search(low))


def asks_kb_resolution(request: str) -> bool:
    """"ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘": a fix the KB answers,
    whichever tool the model picked and whatever it put in `name`.

    In the 159 showcase rehearsal (2026-10-22) the same sentence opened KB 344682 in a new chat but,
    after a host list in which esx11 was NOT_RESPONDING, the model called with the host as name and/or
    logs_incident: vcenter_query with a name answers the host's state (its KB path runs only without
    one), logs_incident analysed esx11's log lines, and the model then wrote a fix from memory with
    no KB. Not when the sentence asks for log lines or is about an alert (Operations' and logs'
    questions), and not a bare follow-up, which belongs to the tool that answered before it.
    """
    text = request or ""
    if not _KB_ASK.search(text) or (not is_how_to(text) and not re.search(r"해결|조치", text)):
        return False
    if (asks_for_log_lines(text) and not login_failure_fix(text)) or _ALERT_ANY.search(text):
        return False
    if asks_for_maintenance_precheck(text) or _VKS_WORD.search(text.lower()):
        return False
    return _has_subject(text)


# The route reason for a fix question sent to the KB the previous logs answer named; the request
# becomes "KB <n> 해결 방법" (the number is after the colon).
KB_FOLLOWUP = "kb follow-up:"


def _fix_not_lines(text: str) -> bool:
    """A fix question that asks for no log lines and is not about an alert: what both pinned-KB
    routes start from (an alert's fix is Operations', lines are the logs')."""
    return bool(asks_fix(text) and (_FIX_ASK.search(text) or is_how_to(text))
                and not _ALERT_ANY.search(text) and not _LINES_WORD.search(text))


# What a lock follow-up is made of besides the filler: "잠금 해제 방법은?", "계정 unlock 방법" right
# after the SSO answer mean its KB. The pack's own words are account-bound ("계정 잠", "account
# unlock") so that "VM 파일 잠금 해제" never names the pattern (QA H2); these let the bare follow-up
# through without that.
_LOCK_FILLER = re.compile(r"잠금|잠김|잠겼어?|잠긴|해제|풀기|unlock|locked|lock|lockout|계정|account|user", re.I)


def kb_followup(request: str, last_kb: Optional[List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """The KB a fix question means when the logs answer before it named one (its `kb_followup`).

    In the 159 showcase F3 rehearsal (2026-10-22, same chat) the logs answer found the SSO login
    failures, and the fix question that followed -- the bare "해결 방법", rewritten by the model as
    "vCenter SSO 로그인 실패 해결 방법" and sent to logs_incident with the vCenter as name -- came back
    as the worst Operations alert; vCenter's own search for that sentence picks a certificate KB.
    The logs answer knows the KB (KB 326186, pinned to the pattern): a bare fix question gets the
    first one, a sentence that says what it is about gets the one whose pattern words it uses
    ("잠금 해제 방법", "SSO 로그인 실패 해결 방법"). Anything else -- another subject, a request for
    lines, an alert -- is not a follow-up.
    """
    text = request or ""
    if not last_kb or not _fix_not_lines(text):
        return None
    if not _has_subject(text):
        return None if _excluded(text, last_kb[0]) else last_kb[0]
    if not _has_subject(text, _LOCK_FILLER):
        return next((e for e in last_kb if any(re.search(r"잠|lock", w or "", re.I) for w in e.get("words") or ())
                     and not _excluded(text, e)), None)
    return _named_entry(text, last_kb)


# An unlock is an account's only when the sentence says so: "vmdk 파일 unlock 방법", "VM 파일 잠금 해제
# 방법" are a locked file (QA H2), "SSO 계정 잠금 해제 방법" is the SSO KB.
_UNLOCK_WORD = re.compile(r"잠금\s*해제|unlock", re.I)
_ACCOUNT_WORD = re.compile(r"계정|사용자|account|user", re.I)


def _pack_rule(entry: Dict[str, Any], key: str) -> Optional["re.Pattern[str]"]:
    """The pack's `with` / `without` regex for this KB entry. A logs answer sends only kb, tool and
    words, so the memory's entries are looked up in the same packs (backends.logs_kb_patterns)."""
    rx = entry.get(key)
    if rx is None:
        same = next((p for p in logs_kb_patterns()
                     if p.get("kb") == entry.get("kb") and p.get("tool") == entry.get("tool")), None)
        rx = (same or {}).get(key)
    try:
        return re.compile(rx, re.I) if rx else None
    except re.error:
        return None


def _excluded(text: str, entry: Optional[Dict[str, Any]]) -> bool:
    """Another subject that the pattern's words also fit ("VCSA /storage/core 가득", a vSAN datastore
    for the NFS/VMFS KB 318352 -- 3rd QA H1/M2), with an earlier answer or without."""
    rx = _pack_rule(entry, "without") if entry else None
    return bool(rx and rx.search(text or ""))


def _named_entry(text: str, entries, scoped: bool = False) -> Optional[Dict[str, Any]]:
    """The first entry whose words the sentence uses and that is not excluded; with `scoped`, also
    one whose scope (the pack's `with`, else its tool's) the sentence names."""
    low = (text or "").lower()
    account = bool(_ACCOUNT_WORD.search(low))
    for entry in entries or ():
        if not any(w and w.lower() in low and (account or not _UNLOCK_WORD.search(w))
                   for w in entry.get("words") or ()):
            continue
        if _excluded(text, entry):
            continue
        if scoped:
            scope = _pack_rule(entry, "with") or _KB_SCOPE.get(entry.get("tool", ""))
            if not (scope and scope.search(text)):
                continue
        return entry
    return None


# Another product's login or lock: "ESXi 로그인 실패 해결 방법", "SSH 계정 unlock 방법", "NSX Manager
# 계정 잠금 해제" are not the vCenter SSO KB the logs pattern pins. A certificate is another cause
# of a failed login ("vCenter 인증서 만료로 로그인 실패"), with its own KBs (QA H2).
_OTHER_LOGIN = re.compile(r"esxi?(?![a-z])|(?<![a-z])(?:nsx|ssh|root|linux|windows|ops|operations|sddc|"
                          r"vrops|vrli|logs?|idrac|xcc|ilo|bmc)(?![a-z])|호스트|host|오퍼레이션"
                          r"|인증서|certificate|(?<![a-z])certs?(?![a-z])", re.I)
# Without an earlier answer the sentence must say whose login it is: the pattern words alone are
# also "AD 계정 잠금 해제", "VCF Automation 로그인 실패", "PAIS Agent Builder 로그인 실패" (QA H2).
# By the tool that opens the KB -- vCenter's SSO or NSX -- not a list per pattern. Not "vcsa": a
# question about the appliance itself ("vcsa 인증서 만료") is not an SSO account question.
# A pattern that says its own scope (`asked_with` in the logs pack, e.g. KB 318352's datastore words)
# uses that instead: per tool, a datastore word also let "iSCSI 데이터스토어 CHAP 로그인 실패" reach the
# SSO KB (3rd QA M1).
_KB_SCOPE = {
    "vcenter_query": re.compile(r"(?<![a-z])sso(?![a-z])|vsphere\.local|administrator@|vcenter|v센터|브이센터", re.I),
    "nsx_query": _NSX_WORD,
}


def kb_by_pattern(request: str) -> Optional[Dict[str, Any]]:
    """The pinned KB of the logs pattern a fix question names, with no earlier answer needed.

    The gateway's memory is one slot for every chat (single tenant): on 159 another chat's logs
    answer in between cleared it, and "최근 10분 vCenter 로그인 실패 해결방법" asked of logs_incident
    went to vCenter's generic KB search, which picked KB 344773 (2026-10-22). The logs pack says the
    pattern's KB (vc.sso_login_failed -> KB 326186) and how a question names it (`asked_as`), read
    through backends.logs_kb_patterns -- no copied lists here.
    """
    text = request or ""
    if not _fix_not_lines(text) or _OTHER_LOGIN.search(text):
        return None
    return _named_entry(text, logs_kb_patterns(), scoped=True)


def _with_words(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The logs answer's KB entries with the words a follow-up names them by. At a small cap the
    answer sends only kb and tool, to stay within it (QA M4): the words are the same packs'."""
    packs = logs_kb_patterns()
    out = []
    for e in entries:
        if isinstance(e, dict) and not e.get("words"):
            same = next((p for p in packs if p.get("kb") == e.get("kb") and p.get("tool") == e.get("tool")), None)
            e = dict(e, words=list(same["words"]) if same else [])
        out.append(e)
    return out


def _has_word(word: str, en: str, low: str) -> bool:
    # ASCII topics as whole words: "ntpd 서비스 알림" is about the daemon, not Operations' NTP alert. Where
    # the fragment is shorter than the word ("licens" of "license"), any word on that stem counts, so
    # "licensing" and "licenses" are the license topic too (QA #55); "ntp" has no stem to widen.
    if word.isascii():
        stem = en.lower() if word.lower().startswith(en.lower()) and en.lower() != word.lower() else ""
        body = re.escape(stem) + r"[a-z]*" if stem else re.escape(word.lower())
        return bool(re.search(r"(?<![a-z0-9_-])" + body + r"(?![a-z0-9_-])", low))
    return word in low


def topic_alert(request: str) -> str:
    """The `alert` to give logs_incident for a sentence that names an Operations alert topic, or "".

    "NTP 알림 관련 로그 보여줘" asks for logs, so it stays with logs_incident (not the alert detail),
    but logs_incident without `alert` analysed the most severe alert ("Objects are not receiving
    data from adapter instance") and the agent told the user no NTP alert existed while "NTP Servers
    are not reachable" was ACTIVE on two Operations nodes (159, 2026-10-22). With `alert` set,
    logs_incident keeps only alerts whose name holds it, at every severity, an active one first, and
    says "0건" when there is none instead of switching to another alert.

    The fragment is Operations' own (_DETAIL_TOPIC: "ntp", "licens"), the substring its alert detail
    matches alert names with. Only with an alert word, and only one topic: "NTP 랑 라이선스 알림"
    cannot be one `alert`, so logs keeps its own choice there.
    """
    low = (request or "").lower()
    if not _ALERT_ANY.search(low):
        return ""
    found = list(dict.fromkeys(en for word, en in ops_detail_topics() if _has_word(word, en, low)))
    return found[0] if len(found) == 1 else ""


def product_of(tool: str) -> str:
    return (tool or "").split("_", 1)[0]


_VKS_WORD = re.compile(
    r"(?<![a-z0-9])(?:vks|tkgs?|tkc|tanzu|k8s|kubernetes|supervisor|pods?|pvcs?|kubelet|etcd)(?![a-z0-9])"
    r"|쿠버네티스|슈퍼바이저|수퍼바이저|파드|게스트\s*클러스터")
_VKS_CHANGE = re.compile(r"생성해|생성하|만들어|만들기|만드는|삭제해|삭제하|변경해|변경하|바꿔|배포해|재시작해"
                         r"|(?<![a-z])(?:create|delete|deploy)(?![a-z])")


def owner_tool(owner: str, request: str = "") -> Optional[str]:
    """Map a product's "owned_by"/"owner" text to the tool that answers it.

    Products name the owner in prose ("VCF Operations", "vCenter
    (vcenter-mcp)"). Only the products this gateway can mount map to a
    tool; "VCF Operations for Networks" and Avi are not mounted, and their
    refusal is the truthful answer.

    VKS goes to Operations: its metrics are collected there and ops_query
    answers VKS clusters, Supervisor nodes, namespaces, pods (2026-10-16).
    vCenter hands Kubernetes to "VCF Operations (VKS)" (vcenter_mcp/roadmap.py),
    which the "vcf operations" prefix below maps to ops_query, a how-to included
    (ops_query reads the same KB for VKS documents). The bare owner text "vks"
    is the shape vCenter sent before A's snapshot 2 (2026-10-19); its branch
    stays for the gateway tests that pin it.
    """
    text = (owner or "").strip().lower()
    if text == "vks":
        # vCenter's VKS triggers also hold 워크로드·컨테이너·네임스페이스: "워크로드 도메인 목록",
        # "네임스페이스 생성해줘" are no VKS state question and reached Operations' generic
        # search (QA 2026-10-16). Only a Kubernetes word, and no change or how-to.
        low = (request or "").lower()
        # A how-to goes too: vCenter refuses "Supervisor 문서 보여줘" before its own document
        # search, and ops_query answers VKS documents from the same KB (vks.docs_answer).
        # A change request too: vCenter's refusal said Kubernetes is "다음 버전" for
        # "vSphere 네임스페이스 생성해줘"; ops_query says it is read-only (100-question run).
        if _VKS_WORD.search(low) or re.search(r"네임스페이스|namespaces?", low):
            return "ops_query"
        # "워크로드 도메인 목록" got vCenter's Kubernetes refusal (lab 2026-10-16, the 워크로드
        # trigger); VCF domains are Operations' VCFDomain objects.
        if re.search(r"도메인|domains?(?![a-z])", low) and not _VKS_CHANGE.search(low) and not is_how_to(request):
            return "ops_query"
        return None
    if "operations for logs" in text and not text.startswith("sddc"):
        return "logs_query"
    if text.startswith("vcf operations for") or text.startswith("nsx advanced"):
        return None
    if text.startswith("vcf operations") or text.startswith("aria operations"):
        return "ops_query"
    if text.startswith("vcenter"):
        # Operations hands every documentation question to "vCenter MCP (문서
        # 검색)"; an NSX procedure lives in nsx_query's documents, not vCenter's.
        if "문서" in text and "nsx" in (request or "").lower():
            return "nsx_query"
        return "vcenter_query"
    if text.startswith("nsx"):
        return "nsx_query"
    return None


def result_payload(result: Any) -> Optional[Dict[str, Any]]:
    """The product's JSON answer, from structured content or the text block."""
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        inner = structured.get("result")
        return inner if isinstance(inner, dict) and len(structured) == 1 else structured
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                data = json.loads(text)
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
    return None


def refused_for(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    """The owner a product handed the question to, or None for a real answer."""
    if not payload or payload.get("error") != "not_available_yet":
        return None
    return payload.get("owned_by") or payload.get("owner")


def redirected_to(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    """The tool a `redirect: other_tool` note tells the model to call next."""
    if not payload or payload.get("redirect") != "other_tool":
        return None
    # A's snapshot 3 (2026-10-19) names the tool in its own field; older notes only in prose.
    if payload.get("other_tool") in QUERY_TOOLS:
        return payload["other_tool"]
    m = re.search(r"\b(" + "|".join(QUERY_TOOLS) + r")\b", str(payload.get("note", "")))
    return m.group(1) if m else None


# The model answered the next question from a document result without calling a tool: on 159
# (2026-10-22, same chat) "ESXi Management Agents 재시작 방법" and "나머지 보여줘" after a KB 344682
# answer made no call -- the journal shows only ListTools -- and the screen showed KB 344682's
# headline over steps from memory. Every document answer (vCenter's and NSX's KB, found, not
# found or ended) carries this sentence so the result itself says the next question is a call.
# Here, not in the products: one place for both, and the 4K notes stay as short as they are.
NEXT_TURN = ("Next question, even \"나머지 보여줘\": a NEW tool call -- never answer it from this "
             "result or reuse this KB.")


# The same, said short, for a document answer with little room left under its cap. It keeps the words that set off the
# 10-22 call-less answer: the pages that lose room are the middle pages, the very place the next message is "나머지 보여줘"
# (#1040 QA P2: 11 of 77 document pages; admin 12-11 -- keep this middle form, drop the sentence only when it does not fit).
NEXT_TURN_SHORT = "Next, even \"나머지 보여줘\": a NEW tool call."
# The cap the product fitted its document answer to: *_KB_RESPONSE_CHARS, or the product's answer cap when that is not
# set (vcenter_mcp.server and nsx_mcp.server pick it the same way).
_DOCUMENT_CAP_ENV = {"vcenter": ("VC_KB_RESPONSE_CHARS", "VC_MAX_RESPONSE_CHARS"),
                     "nsx": ("NSX_KB_RESPONSE_CHARS", "NSX_MAX_RESPONSE_CHARS"),
                     "ops": ("OPS_MAX_RESPONSE_CHARS", "API_MAX_RESPONSE_CHARS"), "logs": ("LOGS_MAX_RESPONSE_CHARS",)}


def document_cap(tool: str) -> int:
    """The wire cap of a document answer of `tool`'s product, read as the product reads it (scaled, #990)."""
    from .incident import _chars
    return _chars(*_DOCUMENT_CAP_ENV.get(product_of(tool), _DOCUMENT_CAP_ENV["vcenter"]))


def steer_next_turn(payload: Optional[Dict[str, Any]], cap: int = 0) -> bool:
    """Add NEXT_TURN to a document answer's note; True when the payload changed.

    Within `cap` (wire_len): the sentence went on top of an answer the product had fitted to its cap, so a page of 2,372
    characters left as 2,475 with the cap at 2,400 (#1038 QA P3; rule 5). The whole sentence where it fits, the short one
    where only that does, and nothing where neither does -- the product's answer is not cut for it. `cap` 0: not
    measured."""
    if not isinstance(payload, dict) or payload.get("source") != "kb":
        return False
    note = str(payload.get("note") or "").rstrip()
    if NEXT_TURN in note or NEXT_TURN_SHORT in note:
        return False
    for sentence in (NEXT_TURN, NEXT_TURN_SHORT):
        added = f"{note} {sentence}" if note else sentence
        if not cap or wire_len(dict(payload, note=added)) <= cap:
            payload["note"] = added
            return True
    return False


def answered(payload: Optional[Dict[str, Any]]) -> bool:
    return bool(payload) and not payload.get("error") and not payload.get("redirect")


# A document answer from the other product's tool (#659 G-01, review on #526 P3): the model sent "vCLS VM 이 없어졌어 왜
# 그래?" to nsx_query, NSX's documents gave "Multi-Rack L2" at ★☆☆ (or "찾지 못했습니다"), and the gateway passed that on
# as an answer -- no refusal, so post_route never moved it -- while vCenter holds KB 376425 for it. When the chosen tool's
# document answer is weak (★☆☆·★★☆) or a miss, the other document product is asked the same sentence once, and its
# answer is taken only when it is a found page matched surely enough (★★☆ or better) and better than the one in hand.
# vCenter and NSX only: they are the two that carry documents, and the same kb.py writes both answers' match line.
DOC_PEERS = {"vcenter_query": "nsx_query", "nsx_query": "vcenter_query"}
_MATCH_LINE = re.compile(r"근거 일치도:\s*(★☆☆|★★☆|★★★)")
_MATCH_RANK = {"★☆☆": 0, "★★☆": 1, "★★★": 2}
_DOC_MISS = "문서에서 해당 내용을 찾지 못했습니다"
# A sentence that names the chosen product asked that product's documents: its weak page is the answer.
_NAMES_PRODUCT = {"nsx_query": re.compile(r"nsx|엔에스엑스", re.I),
                  "vcenter_query": re.compile(r"vcenter|v\s*센터|vsphere|브이센터", re.I)}


def document_rank(payload: Optional[Dict[str, Any]]) -> Optional[int]:
    """How surely a document answer found its page: 2 (★★★, a high match says nothing), 1 (★★☆), 0 (★☆☆),
    -1 for "찾지 못했습니다"; None for anything that is not a document answer (a table, a refusal, a continuation)."""
    if not isinstance(payload, dict) or payload.get("source") != "kb" or not answered(payload):
        return None
    rows = payload.get("data") or []
    if not isinstance(rows, list):
        return None
    if not rows:
        if str(payload.get("headline") or "").startswith(_DOC_MISS):
            return -1
        # A document answer the product wrote out whole, with no passages: vCenter's vSphere lifecycle table (#692
        # R692-1). Read as "not a document answer", it was dropped after vCenter was asked -- "vSphere 8 EOGS" sent
        # to nsx_query got NSX's miss, and "ESXi 6.7 EOL 언제?" an NVDS workaround KB, where main gave the notice.
        return 2 if str(payload.get("reply") or "").strip() else None
    first = rows[0] if isinstance(rows[0], dict) else {}
    # The match line sits in the first passage, or in `summary` when the answer has summary lines or a titled first
    # passage (kb.py puts it there for the model to copy). Read from the first only, four ★☆☆·★★☆ answers read as ★★★
    # and swapped against the rule (#669 review R669-2); `used.match` when it is there (not lean).
    level = (((payload.get("used") or {}).get("match") or {}).get("level") if isinstance(payload.get("used"), dict) else None)
    if level in ("low", "medium", "high"):
        return {"low": 0, "medium": 1, "high": 2}[level]
    m = _MATCH_LINE.search(str(payload.get("summary") or "")) or _MATCH_LINE.search(str(first.get("excerpt") or ""))
    return _MATCH_RANK[m.group(1)] if m else 2


def no_environment_value(payload: Optional[Dict[str, Any]]) -> bool:
    """An answer that holds no environment's value: a document answer (document_rank -- a page, a miss, vCenter's
    lifecycle table), or a product's hand-off that names who answers (refused_for -- Operations' "확인할 곳: vCenter MCP
    (문서 검색)", "성능 지표 … vCenter"; redirected_to). The hand-over moves a hand-off on, and that call is judged where it
    lands. Anything else -- a table, a count, a reading, a "0줄", a not_found about a name -- is a value of the
    environment the product reads. Read by the fleet router's last door for a how-to about a legacy vCenter asked of
    Operations or Logs: those are VCF's, so only an answer of this kind may stand under the legacy vCenter's name
    (review R705r2-2)."""
    if not isinstance(payload, dict):
        return False
    return document_rank(payload) is not None or bool(refused_for(payload)) or bool(redirected_to(payload))


# vCenter -> NSX only when the sentence is about something NSX has (#659 G-36): "호스트가 다운되어 있을 때 방법" sent to
# vcenter_query lost vCenter's KB 344682 (★☆☆, the right one) to NSX's KB 395208 (transport nodes degraded after an NSX
# upgrade, ★★☆) -- the two bundles' match grades are not one scale, and a host question is not NSX's. An error text
# (three English words in a row, one of them a failure word) is asked of both: the message names its article wherever it is (NSX's license error,
# KB 446503). The other way, NSX -> vCenter, stays as it was: its 44 changes on the kb-line sentences were the fixes.
_NSX_SUBJECT = re.compile(r"(?<![a-z])(?:nsx|segments?|edges?|tier-?[01]|t[01]|gateways?|dfw|firewall|transport|teps?|bgp|nat|"
                          r"vpn|ipsec|load\s*balancer|lb|avi|vrf|evpn|geneve|overlay|federation|uplink\s*profile)(?![a-z])|"
                          r"세그먼트|엣지|에지|게이트웨이|방화벽|트랜스포트|라우터|로드\s*밸런서|오버레이|페더레이션", re.I)
_ERROR_TEXT = re.compile(r"[A-Za-z][A-Za-z'-]+(?:\s+[A-Za-z][A-Za-z'-]+){2,}")
# An error text says something went wrong; three English words alone were also a product's name ("vSAN ESA cluster",
# "ESXi hostd service") and sent a vCenter question to NSX's documents (#680 review R680-1, #659 G-37).
# fail(s|ed|ure|ing), not failover/failback: "Fault Tolerance failover 테스트 방법" is a feature (#686 review R686-1).
_FAILURE_WORD = re.compile(r"(?<![a-z])(?:fail(?:s|ed|ures?|ing)?|errors?|unable|cannot|can't|could\s+not|not|no|invalid|denied|refused|"
                           r"time[ds]?\s*out|timeout|expired?|unreachable|lost|missing|mismatch\w*|unsupported|"
                           r"incompatible|exception|violat\w*|exceed\w*|disconnected|down|degraded|unavailable)(?![a-z])", re.I)


# Feature names that hold a failure word: vSAN's "failures to tolerate", HA's "host failures cluster tolerates" (#687 R687-3),
# and the vSphere Client's own setting names (#659 G-42, R687r2-4): HA's "Failures and responses" with its "Host failure
# response" / "VM Component Protection failure response", Proactive HA's "failure conditions", HA admission control's
# "host failures", the vDS teaming "Network failure detection". Each was asked of NSX's documents as a pasted message.
# Named whole -- not "failure" before any setting word, which would also take "failure response failed" apart.
_FAILURE_FEATURE = re.compile(r"(?<![a-z])(?:(?:host\s+)?failures?\s+(?:to\s+tolerate|cluster\s+tolerates)"
                              r"|failures?\s+(?:response|detection|conditions)|failures\s+and\s+responses"
                              r"|admission\s+control\s+host\s+failures?)(?![a-z])", re.I)


def _error_text(request: str) -> bool:
    """Three English words in a row of which one says a failure: a message the user pasted.

    The run of words is found in the sentence as typed, and a feature name is set aside only inside it while its
    failure word is looked for (#659 G-42, R687r2-3): taken out of the whole sentence first, "Failures to tolerate not
    supported" kept two words and was no message any more -- the "not" beside the name is the message's."""
    return any(_FAILURE_WORD.search(_FAILURE_FEATURE.sub(" ", m.group(0)))
               for m in _ERROR_TEXT.finditer(request or ""))


# What a sentence that is a vSphere release's end of support and nothing else is made of (review R771-3): the releases, the
# words of the end of support and the asking words. Like nsx_alarm_only, an allow-list: one other word -- "Compute Manager",
# "Transport Node 상태", "Segment 포트" -- and the sentence is also about what NSX answered, so NSX's answer stays.
_EOS_ONLY = re.compile(
    # The polite and common endings first, before their shorter pieces below (review R771r2-1: "알려주세요" left 주세 and
    # kept NSX's p.3190; "끝나면" lost 끝 to the end-of-support words and left 나면).
    r"(?:알려|보여)\s*(?:주세요|주실래요|줄래요|줄래|줘요|줘|주라)|주세요|줄래|예요|에요|이에요|일까요|인지|죠|지요"
    r"|얼마나|남았어요|남았나요|남았어|끝나면|끝나요|끝나|하고|궁금해요|궁금해|궁금|좀|일자|시점|언제지|래요"
    r"|(?<![a-z])(?:vmware\s+)?(?:vsphere|esxi?|vcenter|vsan)(?![a-z])|브이스피어|\d+(?:\s*\.\s*\d+)*(?:\s*u\d+[a-z]?)?"
    r"|(?<![a-z])(?:update|u)\s*\d+(?![a-z])"
    r"|지원|서포트|종료|만료|기간|끝|일반|기술|안내|수명|주기|일정|공지|날짜|버전별|버전|모든|전체"
    r"|(?<![a-z])(?:eo[gt]?s|eotg|eol|end|of|general|technical|guidance|support|life|lifecycle|date|dates|every|all|release|releases"
    r"|show|the|me|when|is|does|do|what|vs|and|or|reach|kb|notice|version|versions|later|earlier|newer|older|above|below"
    r"|ends|ending|ended|please|tell|it|will|could|would|can|you|i|want|know|to)(?![a-z])"

    r"|언제까지|언제|비교해\s*줘|비교|알려\s*줘|보여\s*줘|어떻게|되나요|되나|돼요|돼|됐어|됐나요|됐나|된|되는|되|인가요|이야|야|나요|있어"
    r"|맞아|맞나요|맞지|까지|기준으로|기준|으로|개월|남음|남은|남았|없어|없나|해요|전|월|년|시"
    r"|아니야|안|이상|이하|이전|부터|후|뒤|에|일|은|는|이|가|을|를|의|과|와|이랑|랑|중|뭐가|먼저|요"
    r"|[\s?.!,~·/()\-]+", re.I)


# What may be left once _EOS_ONLY took its words (review R771r3-1): the syllables of Korean asking and requesting -- endings,
# particles and the verbs of asking (알려·보여·정리·궁금·알고 싶·뭐·언제·몇·어떻게·끝나·남았 …). One rule for every ending instead of
# one entry each ("알려줄 수 있어?", "뭐야", "알고 싶어", "언제임?", "정리해줘", "알려주시겠어요?", "…되면 어떻게 돼?" were left
# out one at a time). Most nouns have a syllable outside it -- 포트, 규칙, 현재, 관리자, 라이선스, 업그레이드, 연장, 호스트 -- and an
# English word stays (Transport Node, Edge), so the sentence is about something else and NSX's answer stays. Not every noun
# (review R771r4-2): 주의·고려·이전·정지·제거·해지·시나리오·주말·수정·부하 are made of these syllables ("시"·"전" go first), and
# "vSphere 7 지원 종료되면 이전해야 돼?" gets vCenter's lifecycle table -- dates, not the steps asked; main gave NSX's vDS page.
_ASKING_SYLLABLES = frozenset("알려보여주줘줄세요시겠어래수있없니냐나까죠지야이인임일가는은을를도면게고며해하했돼되됐된될끝났남았맞"
                              "뭐무엇언제몇떻때정리궁금싶확말르쳐부탁좀혹거건데예에습다와과랑의로으중터쯤든던요오아")


def eos_words_only(request: str) -> bool:
    """Nothing in the sentence but its releases, end-of-support words and asking words (see _EOS_ONLY, _ASKING_SYLLABLES)."""
    rest = re.sub(r"\s+", "", _EOS_ONLY.sub("", request or ""))
    return all(ch in _ASKING_SYLLABLES for ch in rest)


def asks_vcenters_lifecycle(source: str, request: str, payload: Optional[Dict[str, Any]] = None) -> bool:
    """A vSphere release's end of support sent to nsx_query (#768 G-49, R697-5), which vCenter is asked for whatever page
    NSX found.

    vCenter was asked only after a weak NSX document (below), so NSX's ★★★ page or its miss (no_match) stayed the answer to
    "ESXi 6.7 EOS". Whether the sentence is one is the product's judgement (backends.vcenter_asks_vsphere_eos), and only
    when NSX answered with a document or no_match and the sentence says nothing else (eos_words_only, review R771-3): with
    NSX's own subject in it ("vSphere 7 지원 종료 후 Transport Node 상태") or a value of this environment as NSX's answer
    ("전체 6대입니다."), NSX's answer stands and vCenter is not asked -- an answer asked and dropped still changes the
    product's conversation (R771-4). Not a route before NSX: the judgement also takes sentences vCenter answers with its
    licence table, its hosts or no_match, so vCenter's answer replaces NSX's only when it is the lifecycle table
    (_other_documents)."""
    if source != "nsx_query" or asks_for_rest(request) or backends.asks_for_solution(request):
        return False
    if payload is not None and document_rank(payload) is None and (payload or {}).get("error") != "no_match":
        return False
    return eos_words_only(request) and backends.vcenter_asks_vsphere_eos(request)


# vCenter's end-of-support reason (vcenter_mcp/kb.py EOS_REASON_NOTE, the gateway's copy; test_gateway checks it against the
# real answer, TestTheLifecycleTableIsADocumentAnswer).
EOS_REASON = "(end-of-support reason:"


def eos_reason_stands(source: str, mine: Optional[Dict[str, Any]]) -> bool:
    """vCenter's end-of-support reason ("문서에서 해당 내용을 찾지 못했습니다 -- 적재된 KB 에 VCF 의 지원 종료 공지가 없습니다 …")
    is the answer, and NSX's documents are not asked for it (review R771r2-2, R771r4-1): read as a miss, any NSX page beat it
    once the sentence had an NSX word ("VCF 5.2 지원 종료되면 Edge 어떻게 돼?" -> KB 430825, "vSAN 지원 종료된 디스크 컨트롤러
    Edge" -> "vSAN Support for Oracle RAC"). Asked and dropped, that page stayed in NSX's "나머지" memory and came back a
    question later ("… → VM 목록 보여줘 → 나머지 보여줘" -> "vSAN Support for Oracle RAC (이어서)", where main had nothing to
    continue). A page that names the part might have been an answer -- no case was found in the corpora -- so it is not asked."""
    return source == "vcenter_query" and EOS_REASON in str((mine or {}).get("note") or "")


# A document answer's headline as both products write it (kb.py: `f"{ref} · {title}"`, ref "VCF 9.1 문서 p.2773" or "KB 324542",
# " (이어서)" on a continued page): the document and its page, then the section's title.
_PAGE_HEAD = re.compile(r"^\s*(?P<page>.*?(?:KB\s?\d{5,7}|p\.\d+))(?:\s*·\s*(?P<title>.*?))?\s*(?:\(이어서\))?\s*$")


def page_of(payload: Optional[Dict[str, Any]]) -> Optional[Tuple[str, str]]:
    """(document and page, section title) of a document answer's headline, or None for a headline that names no page."""
    m = _PAGE_HEAD.match(str((payload or {}).get("headline") or ""))
    if not m:
        return None
    return re.sub(r"\s+", "", m.group("page")), " ".join((m.group("title") or "").split())


def same_page(mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]]) -> bool:
    """Both answers open the same page ("VCF 9.1 문서 p.2773 · Deploy a …" from vCenter's and NSX's copy of the manual): the
    dropped one's "나머지" goes on with the page the user saw, as on main -- not a dropped answer (Turn.dropped).
    The document, the page and the section's title all match (#768 G-60): the page number alone took other pages for it --
    the bundles hold more than one document ("NVIDIA vGPU 19 문서 p.115" is no "VCF 9.1 문서 p.115"), and NSX's copy of the
    VCF 9.1 manual has 332 page numbers under more than one section (p.2773 is "Deploy an NSX Edge Cluster …", "Set the
    Standby NSX Global Manager" and "Stretch the VCF Fleet Management Segment …"; review R771r5-3)."""
    a, b = page_of(mine), page_of(theirs)
    return bool(a and b and a == b)


def rest_of_an_unseen_list(source: str, request: str, args: Dict[str, Any], turn: "Turn") -> bool:
    """Whether vcenter_query, asked with this sentence, would go on with the list the last hand-over asked of it and dropped
    (#953 C-07). vCenter pages on more wordings than the gateway takes for the bare "나머지 보여줘" -- "나머지 VM만 보여줘",
    "나머지 목록 보여줘", "다음 페이지" -- and such a sentence is not sent to the product that answered last but asked of vCenter as it
    came: "전체 18대 중 16~18번째" under NSX's document page. The caller asks it as the bare one, so every wording gets one
    answer. Only where vCenter's memory is the process's (BRCM_LEDGER_FOLLOW off, or the ledger's file resting): read from
    the ledger, it never held the dropped list. A document's number at the head names what to go on with (_DOC_LEAD)."""
    return (source == "vcenter_query" and turn.dropped == "vcenter" and turn.last_product not in (None, "vcenter")
            and not args.get("name") and not _vcenter_reads_ledger(turn)
            and not _DOC_LEAD.match(request or "") and backends.vcenter_reads_rest(request))


def dropped_rest(request: str, target: str, dropped: Optional[str], ledger_holds_nsx: bool = False) -> bool:
    """Whether "나머지 보여줘", handed on to `target`, would continue the document the other product's was weighed against and
    dropped on an earlier question (Turn.dropped, written by _other_documents alone; review R771r3-2). Only "나머지" and only
    that product: any other question goes on.

    NSX's half is off where NSX reads its memory from the ledger (`ledger_holds_nsx`, nsx_reads_the_ledger: both of NSX's
    groups read, the Turn read, and both products' boxes there -- a guarded import that failed gives none, #1105 QA r1 P2-1,
    r2 P3-b; #982 decision (나), the last step): a page of NSX's dropped answer is in no row, NSX
    reads the row of what the user saw at the start of the call, and the "나머지" is answered from that -- nothing to go on
    with, NSX's own sentence (the guard after this one, paging_nothing), never the page. Measured on both products' real
    code (the 51 first questions whose NSX answer is dropped, four flows, VC_TURN_MEMORY global and none): with the
    groups read, 154 of 408 cells change and only in wording -- this sentence becomes NSX's "이전 답이 완결됐거나 세션이
    바뀌었습니다" -- and no page the user did not see comes out; with "nsx.none" or the follow off, NSX's memory is the
    process's, and the same removal brings back 102 such pages and 3 list ends: the record stands there. vCenter's half
    stands in every setting (QA r2 of #1078, P1).
    Turn.dropped is cleared only where it is written -- a question the chosen tool answered with no hand-over, where the
    other documents are weighed again (_other_documents) -- so a question handed to another tool before or after its answer
    (pre_route, post_route) or answered by a gateway merge leaves it, and the "나머지" after it is stopped too: always a page
    the user never saw (review R771r5-2). A question answered with no hand-over in between clears it, and a later "나머지"
    can still reach the dropped page -- the limit main's weak-document swap (G-01) has too (R771r4-1).

    What is left of the device (W-779 step 5): the hand-overs that ask a product first and go on with main's route when its
    answer is not the one wanted (PNIC_NOW, PNIC_LONGER, LOGS_DOCS) write no record any more. What they drop is vCenter's
    or Operations', the turn is put back as it was (Turn.books) and vCenter reads its memory from the ledger's follow, so
    the record changed one sentence's wording and no page. NSX's memory is not in the ledger: a page of NSX's dropped
    here is still in it, and a "나머지" asked of vcenter_query is handed to NSX where vCenter has nothing of its own to go on
    with: right after the question where it holds no memory (VC_TURN_MEMORY off, or session with no conversation header),
    and with its memory on (159) once a question answered by a hand-over has come in between (QA of #1052). That is the
    road this record still stands on where NSX's memory is not read from the ledger (test_cover_dropped)."""
    if dropped == "nsx" and ledger_holds_nsx:
        return False
    return bool(dropped) and asks_for_rest(request) and product_of(target) == dropped


def nsx_reads_the_ledger(turn: Optional["Turn"]) -> bool:
    """NSX's continuation memory at this call is the ledger's row, not the process's: both of NSX's groups read
    (ledger.READ_GROUPS_NAMED, the default since the admin's decision 3 on #1083), the conversation's follow read -- a
    Turn made while the file rested (Turn.unread) is not, and the products answer from their own memory until it is --
    and NSX given the box at all: follow_box sets it on both products' variables, and a guarded import that failed
    (backends.turn_context, backends.nsx_turn_context) sets none, so NSX answers from its own memory whatever the setting
    says (#1105 QA r1 P2-1: the cover was off there and the page NSX was asked for and dropped came out, 6 of 8 cells)."""
    return (turn is not None and turn.unread is None
            and set(ledger.READ_GROUPS_NAMED) <= ledger.follow_groups()
            and backends.turn_context()[0] is not None and backends.nsx_turn_context()[0] is not None)


def reason_over_miss(source: str, mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]]) -> bool:
    """NSX's bare miss gives way to vCenter's end-of-support reason (review R771r3-3): "vSphere 8 NFS 3 지원 종료" sent to
    nsx_query said "찾지 못했습니다" while vcenter_query said why -- the same sentence answers the same from either tool."""
    return (source == "nsx_query" and document_rank(mine) == -1
            and EOS_REASON in str((theirs or {}).get("note") or ""))


def part_page_missed(source: str, request: str, mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]]) -> bool:
    """A vSphere part's end of support ("vSAN 지원 종료된 디스크 컨트롤러") sent to nsx_query (review R771-2): NSX's weak page
    that does not name the part ("vSAN Support for Oracle RAC") gives way to vCenter's miss, which says why -- where main
    gave vCenter's release table, an unrelated page is worse than both."""
    rank = document_rank(mine)
    if source != "nsx_query" or document_rank(theirs) != -1 or rank is None or rank < 0:
        return False
    part = backends.vcenter_eos_part(request)
    return bool(part) and part not in str((mine or {}).get("headline") or "").lower()


def asks_the_other_documents(source: str, request: str, payload: Optional[Dict[str, Any]]) -> Optional[str]:
    """The other document tool to ask, or None: a weak or missed document answer to a new question that does not name
    the chosen product -- or a vSphere release's end of support sent to NSX (asks_vcenters_lifecycle)."""
    peer = DOC_PEERS.get(source)
    if peer and asks_vcenters_lifecycle(source, request, payload):
        return peer
    if eos_reason_stands(source, payload):
        return None
    rank = document_rank(payload)
    # A follow-up ("해결 방법", "조치 방법은?") is about the answer before it: the other product would read it as the
    # follow-up of its own last question, another subject (#669 review 2, P3-1).
    if not peer or rank is None or rank >= 2 or asks_for_rest(request) or backends.asks_for_solution(request):
        return None
    named = _NAMES_PRODUCT.get(source)
    if named and named.search(request or ""):
        return None
    if source == "vcenter_query" and not (_NSX_SUBJECT.search(request or "") or _error_text(request)):
        return None
    return peer


# The header of vCenter's vSphere lifecycle table (vcenter_mcp/kb.py vsphere_eos_catalog); test_gateway checks it against the
# real answer (TestTheLifecycleTableIsADocumentAnswer).
LIFECYCLE_TABLE = "| 버전 | GA¹ | EoGS² | EoTG³ | 공지 KB |"


# The chip under one release's row of that table (vcenter_mcp/kb.py VSPHERE_EOS_ALL and _EN; test_gateway compares the copies):
# a sentence with no release in it, which the products answer with every row.
EOS_ALL = "vSphere 모든 버전 지원 종료일"
EOS_ALL_EN = "show the end of support of every vSphere release"
# The route of "다른 버전은?" right after the table cut to the release asked (#768 G-50, #702 R702-3): the products read it as
# no question of theirs (no_match, "무엇의 목록인지 알려 주세요"); the user asked for the rows the answer left out, so the
# product that answered is asked the chip. Only the subject and asking words, nothing else -- an allow-list, as
# nsx_alarm_only: "다른 버전으로 업그레이드 방법", "다른 버전 호환성", "8 은?" keep their own way.
EOS_OTHERS = "eos other releases"
# The gateway's turn is one for every chat while the ledger is off ("global"): a "다른 버전은?" of another chat much later is
# not this follow-up.
EOS_OTHERS_TTL = 15 * 60
_EOS_OTHERS_SUBJECT = re.compile(
    r"(?:다른|나머지|그\s*밖의|그\s*외의?|전체|모든)\s*(?:vsphere\s*)?(?:버전|릴리[스즈])(?:들)?(?:은|는|도|의|이|가|을|를)?"
    r"|(?<![a-z])(?:the\s+)?(?:other|remaining|rest\s+of\s+the|all(?:\s+the)?)\s+(?:vsphere\s+)?(?:versions?|releases?)(?![a-z])",
    re.I)
_EOS_OTHERS_ASKING = re.compile(
    r"그럼|그러면|그리고|지원\s*종료\s*(?:일|일정|날짜)?(?:은|는|도)?|일정(?:은|도)?|날짜(?:는|도)?|언제(?:야|예요|에요|인가요|까지)?"
    r"|보여\s*(?:줘|주세요|줄래)|알려\s*(?:줘|주세요|줄래)|어때(?:요)?|궁금(?:해|해요|합니다)?|는요|은요|요"
    r"|(?<![a-z])(?:what|how|about|and|show|me|please|dates?|eos|eogs|eotg|eol|end|of|general|support)(?![a-z])"
    r"|[\s?.!,~]+", re.I)


# The subject words that lean on the answer before ("다른 버전", "the remaining releases"), as against "전체/모든/all", which
# make a question of their own (review A781-1).
_EOS_OTHERS_LEANING = re.compile(r"다른|나머지|그\s*밖의|그\s*외|(?<![a-z])(?:other|remaining|rest\s+of\s+the)(?![a-z])", re.I)


def asks_other_releases(request: str) -> bool:
    """The sentence asks for the other releases and nothing else ("다른 버전은?", "나머지 버전도 보여줘", "what about the other
    versions?"). Read only right after a lifecycle answer (EOS_OTHERS, EOS_EVERY_SHOWN)."""
    rest, n = _EOS_OTHERS_SUBJECT.subn(" ", request or "")
    return bool(n) and not _EOS_OTHERS_ASKING.sub("", rest).strip()


def leans_on_the_table(request: str) -> bool:
    """Whether the subject of asks_other_releases leans on the table before ("다른 버전은?", "the remaining releases") rather
    than naming every release ("모든 vSphere 버전 지원 종료일", "all vsphere versions end of support"). Only a leaning subject
    after every row is "nothing left" (EOS_EVERY_SHOWN): a sentence of its own is a question main answers with the table
    (or, with no product word, asks back), and must stay one -- with the ledger off the turn is every chat's, so it may
    come from a chat that never saw that table (review A781-1)."""
    return any(_EOS_OTHERS_LEANING.search(m.group(0)) for m in _EOS_OTHERS_SUBJECT.finditer(request or ""))


def eos_rows_shown(payload: Any) -> Optional[str]:
    """Which rows of a product's lifecycle table the answer showed: "asked" (cut to the release asked), "every", or None for
    no lifecycle table. vsphere_eos_catalog's used.rows, or -- the lean servers' slim_result keeps only used.source -- the
    rows of the table in the finished reply: that answer is either the release asked alone or every row (a second release,
    a span or a release outside the table all give every row, #702 R702-1), so more than one row is every row."""
    if not isinstance(payload, dict):
        return None
    used = payload.get("used")
    if isinstance(used, dict) and used.get("matched_by") == "vsphere-eos":
        return "asked" if used.get("rows") == "asked" else "every"
    reply = str(payload.get("reply") or "")
    if LIFECYCLE_TABLE not in reply:
        return None
    rows = sum(line.startswith(("| vSphere ", "| **vSphere ")) for line in reply.splitlines())
    return "asked" if rows == 1 else "every" if rows else None


# What vCenter says to "나머지 보여줘" after every row of the table (vcenter_mcp/tools.py EOS_LIST_NO_MORE, the gateway's copy;
# test_gateway compares them). "다른 버전은?" after every row (#768 G-60, review R771r5-1) has no rows left to show either:
# "vSphere 5.5 와 7 지원 종료일" gives every row with "5.5 의 일정은 아래 표에 없습니다", and the follow-up went to the products
# as a question of its own -- vCenter's no_match ("Say that this question is not covered"), NSX's menu. Asking the
# products for every row again would only print the same table a second time.
EOS_LIST_NO_MORE = ("이어서 보여줄 내용이 없습니다. 직전 답은 vSphere 지원 종료 일정 표 전부였습니다 -- 공지 내용은 표의 '공지 KB' 번호로 "
                    "'KB 번호 요약해줘' 라고 물어 주세요.")
EOS_EVERY_SHOWN = {"status": 200, "ok": True, "data": [], "reply": EOS_LIST_NO_MORE, "used": {"source": "gateway-eos-every"}}


def better_document(mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]]) -> bool:
    """Whether the other product's answer replaces the chosen one's: a found page at ★★☆ or better, above the chosen.
    Over a ★★☆ page only a KB article does: both bundles carry the VCF 9.1 documentation, and over vCenter's KB 374141 for
    "스냅샷 통합이 실패하는 원인" NSX's copy of the same manual ranked a snapshot overview ★★★ -- the same pages, ranked
    by the other product's words, are no better answer (measured on the kb-line sentences, 11-15)."""
    a, b = document_rank(mine), document_rank(theirs)
    if a is None or b is None or b < 1 or b <= a:
        return False
    # vCenter's vSphere lifecycle table counts as a KB article too: its chip ("vSphere 모든 버전 지원 종료일") sent to
    # nsx_query kept NSX's ★★☆ "Product Support Notes" page over it (#702 R702-2, R697-5).
    return a <= 0 or str((theirs or {}).get("headline") or "").startswith("KB ") or LIFECYCLE_TABLE in str(
        (theirs or {}).get("reply") or "")


# Operations pages its alert list from one slot of its own memory, shared by every chat and cleared by any other question it gets
# (product_mcp/paging.py: `paging.clear()` on each non-"나머지" ops_query; 15 minutes). 159 11-05: "나머지 보여줘" gave "이어서 보여줄 Operations 목록이
# 없습니다" with WARNING 18건 and INFORMATION 4건 still unseen -- another question to Operations in between had cleared it. The gateway keeps
# what the last alert answer promised ("WARNING 18건, INFORMATION 4건은 '나머지 보여줘' 로.") and, when Operations says it has nothing to
# continue, asks for the next level by name -- a level asked by name is a complete answer, and it remembers the levels below it again.
OPS_NEXT_TTL = 15 * 60
# The agent asks "나머지 보여줘" a second time in the same turn the moment the first answer comes back (159 #728, 11-18: two calls 0.4 s
# apart, the second sent as soon as the first returned; the model showed the second, which had moved the list past the rows the first
# showed). No person asks again that fast -- the model writes its answer and the user reads and types first -- so a second one from the
# agent within these seconds of the last answer gets that answer again. Only for the agent's calls (HTTP, not the scripted raw client
# `brcm-setup ask` uses, nor an in-memory one), which ask in a row on purpose. 0 turns it off.
def rest_again_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("BRCM_REST_AGAIN_SECONDS", "2")))
    except ValueError:
        return 2.0


def from_agent() -> bool:
    """A call the agent made over HTTP -- not the raw scripted client, not an in-memory test or stdio."""
    try:
        from fastmcp.server.dependencies import get_http_headers
        headers = {str(k).lower(): str(v) for k, v in (get_http_headers(include_all=True) or {}).items()}
    except Exception:  # noqa: BLE001 - no HTTP request
        return False
    from .plain import RAW_HEADER
    return bool(headers) and headers.get(RAW_HEADER, "").strip().lower() not in ("1", "true", "yes", "on")
_OPS_PROMISE = re.compile(r"((?:CRITICAL|IMMEDIATE|WARNING|INFORMATION)\s+\d+건(?:,\s*(?:CRITICAL|IMMEDIATE|WARNING|INFORMATION)\s+\d+건)*)"
                          r"은 '나머지 보여줘' 로\.")
# "나머지 보여줘" after an answer whose other product's answer was asked for and dropped (Turn.dropped, review R771r3-2).
DROPPED_REST = {"status": 200, "ok": True, "data": [],
                "reply": "이어서 보여줄 내용이 없습니다. 직전 답은 이어서 볼 쪽이 없는 답이었습니다 -- 궁금한 것을 다시 물어 주세요.",
                "used": {"source": "gateway-no-rest"}}
OPS_NO_LIST = "이어서 보여줄 Operations 목록이 없습니다"
# "나머지 보여줘" that would reach NSX after a "괜찮아?" verdict read its alarms (Turn.nsx_side): NSX would continue that table,
# which the user never saw, not the list the user was reading (review A783-1, the R783-5 rule). NSX's memory lasts
# turn_memory_ttl (600 s), so the door does too.
NSX_SIDE_REST = {"status": 200, "ok": True, "data": [],
                 "reply": "이어서 보여줄 NSX 목록이 없습니다 — 방금 상태 확인이 NSX 알람을 읽어 앞의 NSX 목록을 이어 볼 수 없습니다. "
                          "앞 목록은 다시 물어 주세요.",
                 "used": {"source": "gateway-no-rest"}}
# The same continuation when NSX had answered the user nothing in NSX's memory span before the verdict: there is no list
# of the user's to speak of, and "앞의 NSX 목록" named one (review A783r2, the reviewer's note).
NSX_SIDE_NONE = {"status": 200, "ok": True, "data": [],
                 "reply": "이어서 보여줄 NSX 목록이 없습니다 — 방금 상태 확인이 읽은 NSX 알람 표는 이어 볼 목록이 아닙니다. "
                          "궁금한 NSX 목록을 물어 주세요.",
                 "used": {"source": "gateway-no-rest"}}
NSX_SIDE_SECONDS = 600.0

# Avi's pool members table goes on after the last row it showed (#1094, #959 A-01): its answer names the place in `more.after`,
# and Avi reads it back off the sentence as "[avi-members-after <place>]" (avi_mcp/check.py MEMBERS_AFTER -- this is the
# gateway's copy of the shape; no import crosses into the product). Avi keeps no memory of its own, so the gateway holds the
# place of the last members answer the user got (Turn.avi_after) and asks Avi the same question with it when "나머지 보여줘"
# comes next -- before this, "나머지" reached Avi bare and Avi answered its virtual-service list.
AVI_AFTER = re.compile(r"\s*\[avi-members-after [A-Za-z0-9_-]*\]")
# The place as Avi writes it (base64url of the row's pool, address, ...). Its length is the pool name's: 512 refused a
# 400-character name's place that Avi had carried, and the next "나머지" was told the table had ended (#1107 QA r1, 400:2800).
# The place rides in an answer within Avi's cap, so that bounds it; this only keeps out what is not one.
AVI_AFTER_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,8192}$")
# How long the place is held: as long as the products hold a list ("나머지" after ten minutes is a new question there too).
AVI_REST_SECONDS = 600.0
# "나머지 서버 보여줘", "남은 멤버 보여줘": the continuation with the members named after it -- read only where the last answer
# was Avi's members table that offered more (the noun first, "멤버 나머지 보여줘", is bare_continuation's).
# Also the polite and asking ends ("나머지 보여줘요", "나머지 멤버들도 보여줄래?") and a list word after the noun ("남은 서버
# 목록 보여줘"), which no product pages on (#1107 QA r1 P3-3) -- read only there, so "나머지" alone is the table's too.
_AVI_REST_END = (r"(?:보여\s*줘요?|보여\s*주세요|보여\s*줄래요?|보여\s*주실래요?|보여\s*주시겠어요?|보여요?|볼래요?"
                 r"|알려\s*줘요?|알려\s*주세요|알려\s*줄래요?|줘요?|주세요)?")
_AVI_REST_NAMED = re.compile(r"^\s*(?:나머지|남은)\s*(?:거|것)?\s*(?:풀\s*)?(?:(?:멤버|서버|백엔드)\s*(?:들)?\s*(?:목록|리스트|표)?)?\s*"
                             r"(?:도|은|는|를|을|들도)?\s*" + _AVI_REST_END + r"\s*[.?!~]*\s*$"
                             r"|^\s*(?:show\s+(?:me\s+)?)?the\s+rest\s+of\s+the\s+(?:members|servers|backends)\s*[.?!]*\s*$", re.I)
# The member words and the general list words: "멤버 나머지 보여줘", "서버 목록 나머지" before the continuation.
_AVI_REST_NOUNS = re.compile(r"멤버|서버|백엔드|목록|리스트|표|(?:members?|servers?|backends?|lists?)", re.I)
AVI_REST_CHIP = "나머지 보여줘"
# The continuation after a members answer that showed its last row (one page of all of them, or the last page): there is no
# place to go on from, and asked bare Avi answered its virtual-service list (159, run 49959736277: "Avi 풀 멤버 상태 보여줘"
# -> "나머지 보여줘" -> "Avi 가상 서비스 5개").
AVI_MEMBERS_END = {"status": 200, "ok": True, "data": [],
                   "reply": "이어서 보여줄 서버가 없습니다 — 직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다.",
                   "next": ["Avi 풀 상태 보여줘", "Avi 가상 서비스 목록 보여줘"],
                   "used": {"source": "gateway-no-rest"}}
# ... and after one whose rows Avi cut at its cap with no place to go on from (a long pool name at a low cap -- avi-mcp's
# last_resort, #1094 QA r3 Q2): rows were left out, so "the last server was shown" would be untrue (#1107 QA r1 P2-1). The
# same words as Avi's own last note on such a page (#1106, NO_MORE_HERE).
AVI_MEMBERS_STOPPED = {"status": 200, "ok": True, "data": [],
                       "reply": "여기서 더 이어 볼 수 없습니다(상한) — 직전 답의 Avi 풀 멤버 표는 상한 때문에 서버를 다 싣지 못했고, "
                                "풀 이름이 길어 다음 쪽을 이어 물을 수 없습니다.",
                       "next": ["Avi 풀 상태 보여줘", "Avi 가상 서비스 목록 보여줘"],
                       "used": {"source": "gateway-no-rest"}}
# The continuation when the answer the user saw last was Avi's and not its virtual-service list: a check ("VIP 10.0.0.10 접속이
# 안 돼"), the problem summary, the pool, service engine or alert list, a VRF answer, an error (#959 A-03, from the #935
# review). Avi pages on nothing and keeps no memory, so "나머지 보여줘" reached Avi bare and Avi read it as "list the virtual
# services" -- a table the user never asked for, given as if it went on from the answer above. Only after the service list
# is that Avi's own continuation (the same list again, as on main); the members table is #1107's (Turn.avi_after) first.
# With its particle: "점검 결과로", "풀 목록으로".
AVI_KIND_SAID = {"check": "Avi 점검 결과로", "summary": "Avi 문제 요약으로", "pool": "Avi 풀 목록으로",
                 "serviceengine": "Avi 서비스 엔진 목록으로", "alert": "Avi 알림 목록으로", "vrf": "Avi VRF 답으로",
                 "out_of_scope": "Avi 범위 밖 안내로"}
AVI_KIND_SAID_ELSE = "Avi 의 답으로"      # a kind added later, or an answer with none (Avi's read error)
AVI_LISTS_AGAIN = "virtualservice"       # the one Avi answer whose bare "나머지" Avi answers itself (its list again)
AVI_NO_REST_NEXT = ["Avi 가상 서비스 목록 보여줘", "Avi 알림 보여줘"]


def avi_no_rest(kind: Optional[str], cut: str = "") -> Dict[str, Any]:
    """The nothing-to-continue answer after an Avi answer of `kind` that is not the service list. `cut` ("3개", "2대·1건")
    is what that answer said it left out at its cap: then "nothing" would be untrue -- rows were left out, they just cannot
    be paged to -- so it says so and how to reach them, as AVI_MEMBERS_STOPPED does for the members table (#1126 QA r1 P3-1)."""
    said = AVI_KIND_SAID.get(kind or "", AVI_KIND_SAID_ELSE)
    if cut:
        josa = "은" if cut.endswith("건") else "는"
        reply = (f"줄인 {cut}{josa} 이어 볼 수 없습니다 — 직전 답은 {said}, 이어서 볼 쪽이 없는 답입니다. "
                 "이름(name)이나 상태로 좁혀 물어보세요.")
    else:
        reply = f"이어서 보여줄 내용이 없습니다 — 직전 답은 {said}, 이어서 볼 쪽이 없는 답입니다."
    return {"status": 200, "ok": True, "data": [], "reply": reply,
            "next": list(AVI_NO_REST_NEXT), "used": {"source": "gateway-no-rest"}}


# Avi's lines under any table it cut (service._fit "…외 3개는 줄였습니다.", vrf._fit "…외 3개는 줄였습니다. 이름(name)으로 …",
# check.Table "…외 2대는 줄였습니다(상한)." or "(풀 서버 2대는 상한으로 줄였습니다.)"): the count and the unit, read for
# avi_no_rest's "줄인 N개" -- read off the reply because Avi carries no field for it on every kind.
_AVI_ANY_CUT = re.compile(r"^…외 (\d+)(개|대|건)(?:은|는) 줄였습니다|^\(\S.*? (\d+)(개|대|건)(?:은|는) 상한으로 줄였습니다\.\)$", re.M)


def avi_cut_said(payload: Any) -> str:
    """What an Avi answer said it left out ("3개", "2대·1건" for two tables), "" when it left out nothing."""
    if not isinstance(payload, dict):
        return ""
    cuts = [f"{m.group(1) or m.group(3)}{m.group(2) or m.group(4)}"
            for m in _AVI_ANY_CUT.finditer(str(payload.get("reply") or ""))]
    return "·".join(cuts)


# Avi's line under a members table it cut at its cap (check.Table): "…외 N대는 줄였습니다(상한)." under the rows shown, or
# "(풀 서버 N대는 상한으로 줄였습니다.)" where none is. The VM column keeps it right under the table (vmlb.members_reply).
_AVI_MEMBERS_CUT = re.compile(r"^…외 \d+대는 줄였습니다\(상한\)\.$|^\(풀 서버 \d+대는 상한으로 줄였습니다\.\)$", re.M)


def is_avi_members(payload: Any) -> bool:
    """Avi's own members answer (kind "members"), with or without a place to go on from."""
    return isinstance(payload, dict) and payload.get("kind") == "members" and payload.get("source") == "avi"


def avi_kind(payload: Any) -> Optional[str]:
    """The kind of Avi's own answer ("" for one with none, an error), or None when the answer is not Avi's."""
    if not isinstance(payload, dict) or payload.get("source") != "avi":
        return None
    return str(payload.get("kind") or "")


def avi_kind_rest(request: str) -> bool:
    """The bare continuation ("나머지 보여줘", on any tool): the paging route sends it to the product that answered last,
    Avi, which pages on nothing and reads it as "list the virtual services" -- so it is answered before Avi is asked.
    Every other shape is judged by what Avi answers (avi_rest_shaped, OwnerHandover._avi_no_rest_after), not by guessing
    how Avi reads it: the guess took "남은 멤버 보여줘" -- Avi's members table -- for the service list (#1126 QA r1 P2-1)."""
    return asks_for_rest(strip_question_label(fold_blank_runs(request or "")))


def avi_rest_shaped(request: str) -> bool:
    """A continuation that names no list before it and is not the bare one ("남은 거 보여줘", "나머지 서버 보여줘", "the
    rest of the members" -- #1107's _AVI_REST_NAMED): if Avi answers it with its virtual-service list, Avi read it as that
    list from nothing to go on from. "나머지 다 보여줘" and "나머지 보여줘요" (_REST_ALL, _REST_SAID) are not read here:
    bare_continuation has asked them as the bare one before, so avi_kind_rest stopped them before Avi. A question that names the list ("Avi 가상 서비스 목록 보여줘",
    "나머지 가상 서비스 보여줘") is not this shape: the list it gets is the one asked for."""
    return bool(_AVI_REST_NAMED.match(strip_question_label(fold_blank_runs(request or ""))))


def avi_members_rest(request: str) -> bool:
    """A continuation Avi's members table can be asked with: the bare one ("나머지 보여줘"), one naming its members after
    ("나머지 서버 보여줘") or before ("멤버 나머지 보여줘" -- bare_continuation's shape, which it takes only while the last
    answer offers more; after the last page it is read here, #1107 QA r1 P3-1)."""
    text = strip_question_label(fold_blank_runs(request or ""))
    if _rest_tail(text) or _AVI_REST_NAMED.match(text):
        return True
    for lead in _NOUN_LEAD:
        m = lead.match(text)
        if m and (_rest_tail(m.group(2)) or _AVI_REST_NAMED.match(m.group(2))):
            words = m.group(1).split()
            words[-1] = _NOUN_PARTICLE.sub("", words[-1])
            if all(_AVI_REST_NOUNS.fullmatch(w) for w in words):
                return True
    return False


def avi_members_cut(payload: Dict[str, Any], continued: bool) -> bool:
    """Whether Avi's members answer left out rows at its cap: its cut line under the table, or -- for a first answer, whose
    rows are all of them -- fewer rows carried than `member_count`. An answer that goes on carries only rows from its place,
    so there only the line says it."""
    rows, total = payload.get("pools"), payload.get("member_count")
    if not continued and isinstance(rows, list) and isinstance(total, int) and len(rows) < total:
        return True
    return bool(_AVI_MEMBERS_CUT.search(str(payload.get("reply") or "")))


def avi_place(payload: Any) -> Optional[str]:
    """The place an Avi members answer goes on from (`more.after`), or None when it offers no more or is not that answer."""
    if not is_avi_members(payload):
        return None
    more = payload.get("more")
    token = more.get("after") if isinstance(more, dict) else None
    return token if isinstance(token, str) and AVI_AFTER_TOKEN.match(token) else None


def with_rest_chip(payload: Dict[str, Any], cap: int) -> Dict[str, Any]:
    """Avi's members answer with "나머지 보여줘" as its first chip. It takes the place of the last of Avi's chips when there are
    two or more (shorter than either, so the answer stays within the room it was fitted to); added alone only within `cap`."""
    chips = [c for c in (payload.get("next") or []) if isinstance(c, str) and c != AVI_REST_CHIP]
    if len(chips) >= 2:
        chips = chips[:-1]
    out = dict(payload, next=[AVI_REST_CHIP] + chips)
    if not chips and wire_len(out) > cap:
        return payload
    return out


def back_to_the_caller(payload: Optional[Dict[str, Any]], tool: str) -> Optional[Dict[str, Any]]:
    """The nothing-to-continue answer when the redirect `payload` sends the model back to `tool`, the tool this call came
    in on; None for every other answer (#768 G-66).

    vCenter's and NSX's "nothing to continue" each name the other tool ("call nsx_query ONCE with 나머지 보여줘"). When the
    gateway has already taken the continuation from one to the other -- pre_route's paging to the product that answered
    last, or post_route following the first redirect -- the second product's redirect names the tool the model just
    called, with the same sentence: called again, it is routed the same way and gets the same note, a loop and a breach
    of one question, one call. Asked again, the tool would only be routed to the same place (after pre_route's paging
    the tool's own product was never asked -- the call is not its to continue -- and after post_route it was asked
    first), so the product's own sentence for "it also has nothing" is the answer. Decided by the redirect's target
    against the incoming tool, not by any words.

    The answer keeps what the steps after this one read off the payload it replaces to know whose answer it was: the
    fleet router's `target` (a copy's answer -- the document being read (_note_reading), infraline's line,
    starter's chips, logdiskother's chips, the flow log all read it; dropped, a legacy copy's "nothing" counted as the
    mounted vCenter's and shut the "해결 방법" door of the page set aside, review R812-1), and the keys the products and
    the router put in `used` (the router's vm_check, read by infraline), under the gateway's own `source`."""
    if not tool or redirected_to(payload) != tool:
        return None
    return nothing_here(payload, redirect_to=tool)


def paging_nothing(payload: Optional[Dict[str, Any]]) -> bool:
    """A product's paging saying "nothing here to continue -- ask the other tool". Not the other answers that name
    another tool (`redirect: other_tool` is also how a product hands a whole question on: a licence server's outage is
    vCenter's, an ESXi host list is vCenter's): those carry `error` and a `used.source` of their own."""
    if not isinstance(payload, dict) or payload.get("redirect") != "other_tool" or payload.get("error"):
        return False
    used = payload.get("used")
    return isinstance(used, dict) and used.get("source") == "paging"


def nothing_here(payload: Optional[Dict[str, Any]], **used_too: Any) -> Dict[str, Any]:
    """A product's "nothing to continue, ask the other tool" as the end of it: its own sentence, the redirect gone."""
    payload = payload or {}
    said = payload.get("suggested_reply")
    used = payload.get("used") if isinstance(payload.get("used"), dict) else {}
    out = dict(DROPPED_REST, used=dict(used, source=DROPPED_REST["used"]["source"], **used_too))
    if isinstance(said, str) and said.strip():
        out["reply"] = said.strip()
    if payload.get("target"):
        out["target"] = payload["target"]
    return out


def ops_promised_levels(payload: Optional[Dict[str, Any]]) -> List[str]:
    """The alert levels an Operations alert answer says "나머지 보여줘" will open next ("IMMEDIATE 3건, WARNING 4건은 '나머지 보여줘' 로."), in order;
    [] for any other answer, and for a level cut by the page size ("나머지 1건은 ...": its rest has no name to ask by)."""
    reply = str(payload.get("reply") or "") if isinstance(payload, dict) else ""
    head = reply.split("\n", 1)[0]
    if not head.startswith("알림(Alerts)"):
        return []
    found = _OPS_PROMISE.search(head)
    return re.findall(r"CRITICAL|IMMEDIATE|WARNING|INFORMATION", found.group(1)) if found else []


def as_result(payload: Dict[str, Any]):
    """A ToolResult carrying `payload` both as text and as structured content.

    A forwarded answer is returned as the result of the tool the model
    called. ops_query declares an output schema, so the MCP server rejects a
    result without structured content ("outputSchema defined but no
    structured output returned"): every question Operations passed to NSX or
    vCenter ended in an MCP error (2026-10-14 QA).
    """
    from fastmcp.tools.tool import ToolResult
    from mcp.types import TextContent
    return ToolResult(content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, indent=2))],
                      structured_content=payload)


# The product query tools a question can be moved away from.
QUERY_TOOLS = ("vcenter_query", "nsx_query", "ops_query")
# The tools whose `name` the gateway puts right before routing (name_from_question, name_from_recent):
# first Logs, where the kind-suffix bug was seen, since 10-29 every tool that takes a name -- the
# model shortened "261018-esx09-vcf911-esx-04a" to "esx09" for ops_query, and vCenter's VM picture
# needs the name.
NAMED_TOOLS = QUERY_TOOLS + ("logs_query", "logs_incident", "logs_correlate", "ops_get_metric", "ops_top_n")


def _target_name(args: Dict[str, Any]) -> str:
    """The object the model named, as text: `name`, or the `object_name` some tools take instead.

    Returned as sent, not stripped: pre_route counts a blank name as a name (pinned by
    test_a_blank_name_still_counts_as_named_in_pre_route); callers that compare it strip it themselves.
    """
    return str(args.get("name") or args.get("object_name") or "")


CONFIG_CHANGE = "config change"
# A host network change asked about after the fact -- when, by whom (showcase F4 Q4, 159 10-23: Logs
# holds vCenter's task events under the host's name). One rule in two copies, kept the same:
# brcm_mcp.handover.asks_config_change_log and logs_mcp.service.asks_change_history (the gateway test
# TestChangeHistoryRule runs one sentence list through both). Two copies, not a guarded import (which
# CLAUDE.md rule 1 would allow), by a decision before the 10-27 show: no new cross-package import then.
_CH_TARGET = re.compile(
    r"vmk\d*|vmkernel|vmotion|브이모션|서브넷|subnet|(?<![a-z])ip(?![a-z])|(?<![a-z])mtu(?![a-z])"
    r"|포트\s*그룹|port\s*groups?|portgroups?|(?<![a-z])v[ds]s(?![a-z])|vswitch|분산\s*스위치|업링크|uplinks?"
    r"|네트워크|network|마스크|netmask|게이트웨이|gateway", re.I)
_CH_CHANGE = re.compile(r"바뀐|바뀌|바꾼|바꿨|변경|수정|(?<![a-z])(?:changed?|changes|modified)(?![a-z])", re.I)
_CH_HISTORY = re.compile(r"이력|기록|내역|언제|누가|사용자|사람|작업자|(?<![a-z])(?:history|who|when)(?![a-z])", re.I)
# "esx08 서브넷 바뀌었어(?)", "네트워크 설정 바뀐 거 있어", "변경된 거 있어": a past change asked about, at the end.
_CH_ASKED = re.compile(r"(?:바뀌었|바뀐\s*(?:거|것|게)\s*있|(?:변경|수정)\s*(?:됐|되었|된\s*(?:거|것|게)\s*있))"
                       r"[가-힣]{0,4}\s*[?？]?\s*$")
# Not a question about a past change: an order or a plan ("MTU 9000으로 변경", "변경해줘", "변경 가능해?",
# "변경할 수 있어?", "변경 시 영향"), a how-to, a metric trend, a cause, an alarm, and what these host
# events do not cover: a VM (not the "VM Network" port group), NSX T0/T1, segments, a gateway other
# than a vmk's default one, and the appliances (vCenter, SDDC Manager, NSX Manager).
_CH_NOT = re.compile(
    r"(?:으로|로)\s*(?:변경|수정|바꿔|바꾸)|(?:변경|수정)\s*(?:해|하자|할|하려|하는|하면)|바꿔|바꾸려|가능"
    r"|(?:변경|수정)\s*시|주의|영향|방법|how\s*to|추이|trend|사용량|usage|원인|(?<![a-z])(?:why|cause)(?![a-z])"
    r"|알람|알림|경보|경고|alert|alarm"
    r"|(?<![a-z])vms?(?![a-z])(?!\s*network)|가상\s*머신|(?<![a-z0-9])t[01](?![a-z0-9])|tier-?[01]|세그먼트|segments?"
    r"|(?<![a-z])nsx(?![a-z])|(?<!기본 )(?<!기본)게이트웨이|(?<!default )gateways?"
    r"|vcenter|v센터|브이센터|(?<![a-z])vcsa(?![a-z])|sddc|어플라이언스|appliance|매니저|manager", re.I)

def asks_config_change_log(request: str) -> bool:
    """A network target, a change word, and a history word or a past-change question; no order,
    plan, how-to, trend, cause, VM or NSX object."""
    text = request or ""
    return bool(_CH_TARGET.search(text) and _CH_CHANGE.search(text)
                and (_CH_HISTORY.search(text) or _CH_ASKED.search(text)) and not _CH_NOT.search(text))


# "호스트를 유지보수 모드로 넣으면 데이터 이동량·소요 시간" is vSAN's pre-check.
# Operations answered "see vCenter's Data Migration Pre-check (0 in Operations)"
# (2026-10-15 lab); vcenter_query runs the check (vcenter_mcp/vsan, moved from
# the retired vsan-mcp module), so the gateway sends the sentence there.
# Kept identical to servers/vcenter-mcp/src/vcenter_mcp/vsan/maintenance.py
# (test_gateway checks): vcenter_query decides the same way when called directly.
_MAINT = re.compile(r"유지\s*보수|maintenance|메인터넌스|\bmm\b")
# Data movement itself: the pre-check's own question.
_MAINT_DATA = re.compile(r"이동량|데이터\s*이동|데이터[^.?!]{0,8}옮|옮길\s*데이터|evacuat|data\s*(?:to\s*)?move"
                         r"|data\s*migration|사전\s*점검|pre-?check")
# Duration / impact / capacity only count with a vSAN or data word: "NSX Edge 유지보수
# 영향", "vMotion 소요 시간" are not vSAN pre-checks (QA 2026-10-15).
_MAINT_SOFT = re.compile(r"소요\s*시간|얼마나\s*걸|영향|impact|how\s+(?:long|much)|남는\s*용량|용량\s*충분|옮[기겨길]"
                         r"|접근\s*불가|inaccessible|정책\s*위반|non-?compliant|resync|재동기화")
# "괜찮아?" alone is about the host or its VMs; only with a vSAN or data word is it the pre-check.
_MAINT_OK = re.compile(r"괜찮")
_MAINT_STORAGE = re.compile(r"vsan|데이터|data|스토리지|storage|객체|object")
# The state of a maintenance already under way ("resync 끝났어?", "진행 상황", "후 남은
# 데이터") is a question for Operations, not an entry pre-check (QA round 3).
_MAINT_NOW = re.compile(r"끝났|끝나고|진행|상황|상태|남은|나오면|(?:^|\s)후(?:\s|$|에)|\bafter\b|\bstatus\b|\bprogress\b")
_MAINT_VSAN = re.compile(_MAINT_STORAGE.pattern + r"|esx[\w.-]*\d|호스트|\bhost")
# Never the pre-check: other products, upgrades, how-to and documents, leaving
# maintenance, vMotion; since the full review (2026-10-15) also logs, causes,
# past tasks ("얼마나 걸렸어", "task 이력"), vLCM remediation and an explanation
# of the data-migration options. Narrow on purpose: a bare "vCenter" or "how
# much" is how operators ask for the pre-check itself, and "넣어도 실패할까?" is a
# pre-check question (QA re-check: failure words must not be here).
# vLCM image/compliance checks and HCX migration are not it either (QA V1).
# English words take boundaries: "how" must not drop "show data to move".
_MAINT_NOT = re.compile(r"nsx|\bedge\b|엣지|매니저|\bmanager\b|업그레이드|upgrade|패치|\bpatch"
                        r"|방법|절차|\bhow\s+to\b|\bkb\b|문서|해제|\bexit\b|에서\s*나오|빠져\s*나오"
                        r"|vmotion|일정|\bschedule\b|이미지|\bimage|compliance|규정\s*준수|hcx"
                        r"|로그|\blogs?\b|원인|걸렸|이력|\bhistory\b|\btask\b|vlcm|remediation|sddc"
                        r"|옵션[^.?!]*차이|차이[^.?!]*설명|(?:ensure\s*accessibility|full\s*data\s*migration)[^.?!]*차이"
                        r"|옵션\s*(?:은|이|들)?\s*(?:뭐|무엇|종류|의미)|무슨\s*(?:뜻|의미)|뜻이\s*뭐|의미(?:가|는)?\s*뭐")
# Tense, not more words (BACKLOG #42, QA round 3): a pre-check asks what WOULD
# happen ("넣으면", "넣어도 실패할까"); a past or running fault ("실패했어",
# "65% 에서 안 넘어가", "데이터 이동 중 에러", "어제 … 얼마였어") is a question
# about what happened, even with data-movement words in it.
# A finished or running event outranks every conditional: "진입 시 실패했어",
# "넣을 때 에러 났어", "들어가면 계속 65% 에서 멈춰" are reports (QA round 4).
_MAINT_PAST = re.compile(r"했어|했는데|했었|였어|였는데|났어|났는데|멈췄|멈춰|하던데|되던데|안\s*넘어|계속"
                         r"|중\s*(?:에러|오류)|\bfailed\b|\bstuck\b|\bwas\b")
# Weaker: a time in the past or a fault word decides only without a conditional
# ("어제 교체한 esx08 넣으면 데이터 이동량", "넣어도 실패할까?").
_MAINT_EARLIER = re.compile(r"어제|어젯밤|yesterday|걸린")
_MAINT_IF = re.compile(r"넣으면|넣어도|들어가면|들어가도|넣을\s*때|할까|될까|되나|되나요|가능해|진입\s*(?:시|전)|전에"
                       r"|없이|\bif\b|\bputting\b|\bwould\b|\bwhat\s+happens\b")
_MAINT_FAULT = re.compile(r"실패|오류|에러|\berror|\bfail")
# "Which hosts are in maintenance" is a list question, unless it also asks for data movement.
_MAINT_LIST = re.compile(r"목록|\blist\b|인\s*호스트")
# Compute, not vSAN data: HA, DRS, CPU/memory, where the VMs go. These lose to a
# data-movement word ("VM 데이터 이동량" is still the pre-check).
# Lookarounds, not \b: Korean particles are \w ("VM이", "HA가", QA re-check).
_MAINT_COMPUTE = re.compile(r"(?<![a-z0-9])(?:vms?|ha|cpu)(?![a-z0-9])|가상\s*머신|drs|메모리|memory|어디로"
                            r"|operations|오퍼레이션")


# What already happened ("지난주 데이터 이동량", "이동 기록") is Operations' history,
# and a datastore without a data-movement word is the datastore's own question
# ("유지보수 넣으면 NFS 데이터스토어 괜찮아?"). Here, not only on vcenter_query, so the
# gateway never hands vcenter_query a sentence it would not run (QA W1).
_MAINT_HISTORY = re.compile(r"이력|기록|지난\s*(?:주|달|번|\d)|history")
_MAINT_DSTORE = re.compile(r"datastore|데이터\s*스토어")


def asks_for_maintenance_precheck(request: str) -> bool:
    """A question about entering maintenance mode that vSAN's pre-check answers."""
    low = (request or "").lower()
    if not _MAINT.search(low) or _MAINT_NOT.search(low) or _MAINT_HISTORY.search(low):
        return False
    if _MAINT_DSTORE.search(low) and not _MAINT_DATA.search(low):
        return False
    if _MAINT_PAST.search(low):
        return False
    if (_MAINT_EARLIER.search(low) or _MAINT_FAULT.search(low)) and not _MAINT_IF.search(low):
        return False
    if _MAINT_DATA.search(low):
        return True
    if _MAINT_LIST.search(low) or _MAINT_NOW.search(low) or _MAINT_COMPUTE.search(low):
        return False
    if _MAINT_SOFT.search(low) and _MAINT_VSAN.search(low):
        return True
    return bool(_MAINT_OK.search(low) and _MAINT_STORAGE.search(low))


def logs_mounted(mounted_tools: Set[str]) -> bool:
    # compose() passes only the *_query names; logs_incident and
    # logs_correlate come with logs_query, so its presence stands for all three.
    return "logs_query" in mounted_tools


# The physical topology (vmnic -> switch port over LLDP/CDP) is vcenter_query's: only the ESXi host
# hears its neighbours. A copy of vcenter physical.asks_physical_topology (root rule 1: no product
# import); test_gateway checks the copy. "물리 토폴로지" asked of nsx_query or ops_query drew their own
# pictures, and vcenter_query's inventory chart before that (159, 2026-10-21).
_PHYS = re.compile(r"물리|physical|배선|결선|cabling", re.I)
_DRAWISH = re.compile(r"토폴로지|topology|구성도|다이어그램|diagram|그려|그림|연결|connect|네트워크|network"
                      r"|스위치|switch|이웃|neighbou?r|포트|(?<![a-z])ports?(?![a-z])|구성|배선|결선|cabling", re.I)
_LDP = re.compile(r"(?<![a-z])(?:lldp|cdp)(?![a-z])", re.I)
# "LLDP 설정 확인": the answer carries each switch's Discovery setting.
_LDP_SHAPE = re.compile(r"이웃|neighbou?r|토폴로지|topology|구성도|그려|그림|연결|connect|설정", re.I)
_PORT_LINK = re.compile(r"어느\s*스위치\s*포트\S*\s*연결|which\s+switch\s+port"
                        r"|(?<!분산)(?<!분산 )(?:스위치|업링크|uplink|switch)\s*(?:토폴로지|topology|연결도)"
                        r"|호스트\s*네트워크\s*(?:연결도|토폴로지|구성도)", re.I)
# Not this answer: NSX's own picture, how-to and documents, metrics
# (Operations), and the physical server's hardware (the hardware sweep).
_NOT_PHYS = re.compile(r"nsx|(?<![a-z])edge|엣지|방법|절차|how\s+to|문서|(?<![a-z])kb(?![a-z])|매뉴얼|가이드|guide"
                       r"|사용률|사용량|트래픽|traffic|추이|성능|performance|에러|error|드롭|drop|패킷|packet"
                       r"|하드웨어|hardware|제조사|vendor|시리얼|serial|bios|펌웨어|firmware|물리\s*(?:메모리|cpu|코어|서버)"
                       # A setting to change or learn ("포트 설정", "설정은?"); reading it
                       # ("LLDP 설정 확인/상태/보여줘") is this answer's Discovery line.
                       r"|설정(?!\s*(?:확인|상태|보여))|켜\s*줘|바꿔|변경|configure"
                       # Documents and advice (QA on #50, H2): requirements, design,
                       # commands, examples, why/how -- the KB answers those. A vendor
                       # name alone is not one ("Arista 물리 토폴로지", QA2).
                       r"|요구\s*사항|권장|설계|명령|예시|이유|어떻게|차이|best\s*practice|해야|원인"
                       # Logical / virtual switches are NSX's or vCenter's own (QA2 N1).
                       r"|논리|logical|세그먼트|segment|가상\s*스위치|vswitch"
                       # Alerts, events, logs, rates and latency are Operations' / logs';
                       # Tier gateways, TEPs and BGP are NSX's (M1).
                       r"|알림|경고|알람|alert|이벤트|event|로그|(?<![a-z])logs?(?![a-z])|대역폭|bandwidth|처리량"
                       r"|throughput|지연|latency|보안|security|(?<![a-z0-9])t[01](?![a-z0-9])|tier|(?<![a-z])tep"
                       r"|bgp|overlay|오버레이|분산\s*스위치|(?<![a-z])(?:vds|dvs)(?![a-z])\s*(?:토폴로지|구성도)"
                       r"|디스크|disk"
                       # A switch's alarms, health, CPU or state: no ESXi host reads them, and the
                       # picture would pose as that answer. "X 관계" is Operations'; the fleet
                       # ("인프라 구성도"), standard switches and VM networks have charts of their own
                       # (A's re-review of #50, 1). A fault on the link ("esx08 물리 연결 장애") is
                       # the picture's, as "문제" is.
                       r"|alarm|health|헬스|cpu|메모리|memory|상태\s*확인|(?<!연결)(?<!연결 )장애|관계|relation"
                       r"|인프라|infra|표준|standard|(?<![a-z])vss(?![a-z])|vm\s*네트워크", re.I)


def asks_physical_topology(request: str) -> bool:
    """"물리 토폴로지 보여줘", "물리 스위치 토폴로지", "물리 네트워크 구성도",
    "physical topology", "esx08 물리 연결", "esx08 어느 스위치 포트에 연결돼?",
    "LLDP 이웃" -- the vmnic-to-switch picture."""
    text = request or ""
    if _NOT_PHYS.search(text):
        return False
    if _PHYS.search(text) and _DRAWISH.search(text):
        return True
    if _LDP.search(text) and _LDP_SHAPE.search(text):
        return True
    return bool(_PORT_LINK.search(text))


# A relationship chart or a fleet diagram is Operations' (its relationships; ops topology.py,
# 2026-10-20): vCenter and NSX have neither. Kept narrow -- a plain "VCF 현황" stays with the
# instructions, and logs around an object stay logs_correlate's.
_RELATION = re.compile(r"(?<!상관)(?<!인과)관계(?!\s*없)|부모\s*(?:와|랑|및|,)?\s*자식|상위\s*객체|하위\s*객체|연관\s*(?:된\s*)?객체"
                       r"|토폴로지|topology|relationships?", re.I)
_DIAGRAM = re.compile(r"구성도|구조도|다이어그램|diagram|도식|그림으로", re.I)
_FLEET = re.compile(r"vcf|플릿|fleet|인프라|infrastructure|sddc", re.I)
_FLEET_STATE = re.compile(r"상태\s*(?:요약|현황|개요|구성도|그림)")
# The NSX network picture asked with fleet words ("VCF 인프라 전체 네트워크 토폴로지", issue #94 item 3).
_NET_TOPOLOGY = re.compile(r"(?:네트워크|network)\s*(?:전체\s*)?(?:토폴로지|구성도|topology|diagram)", re.I)
# vSphere's own network pictures stay vCenter's: "vMotion 네트워크 구성도" is the VMkernel table, "분산 스위치
# 네트워크 구성도" the switch list (A's review of #141, M1).
_VSPHERE_NET = re.compile(r"분산\s*스위치|(?<![a-z])(?:vds|dvs|vmotion|vsan|vmk\d*|vmkernel|vswitch)(?![a-z])|포트\s*그룹|표준\s*스위치", re.I)


def asks_network_topology(request: str) -> bool:
    """"VCF 인프라 전체 네트워크 토폴로지 보여줘" (issue #94 item 3): with "네트워크" the picture is NSX's
    (Tier-0 -> Tier-1 -> segments), whichever product the "VCF 인프라" words made the model pick.
    Not vSphere's own network pictures (_VSPHERE_NET, A's M1 on #141), not the physical one
    (asks_physical_topology), not an object's own picture (the VM probe), not a how-to."""
    text = request or ""
    if not _NET_TOPOLOGY.search(text) or _VSPHERE_NET.search(text) or object_name(text) or _sentence_name(text):
        return False
    return not asks_physical_topology(text) and not is_how_to(text)
# Kept with the chosen product (QA 95299d7 H2/M3/L6): NSX's BGP/OSPF "이웃 관계" and HA pairs, documents,
# alerts/metrics/certificates, causes and comparisons (logs), a period ("오늘 인프라 상태 요약" is not
# the fleet diagram for Ops either), and a summary of one product's own state ("vCenter 인프라 상태 요약").
# A superset of ops topology._REL_NOT (a copy, root rule 1): a sentence moved here that Operations then
# refuses is a dead end -- "ks-vsan-ds01 지연 관계", "top5 VM 부모 호스트" (refactor review 2026-10-20).
_TOPOLOGY_NOT = re.compile(
    r"로그|\blogs?\b|설정|추가|삭제|만들|변경|bgp|ospf|peer|피어|이웃|인접|neighbor|\bha\b|문서|\bkb\b|가이드|매뉴얼"
    r"|guide|아키텍처|architecture|알림|알람|경고|alert|alarm|cpu|메모리|memory|사용률|사용량|usage|성능|performance"
    r"|지표|metric|지연|latency|인증서|cert|비밀번호|패스워드|password|상관|인과|correlat|vsan|supervisor|vks|tkg"
    r"|실행\s*안|재시작|restart|top\s*\d|상위\s*\d|하위\s*\d|가장"
    r"|원인|이유|비교|의심|오류|에러|장애|심각|critical|건강|헬스|health"
    # vCenter's own relations and lists, and event/time words (QA round 2 M1/H1); same as ops _REL_NOT.
    r"|스냅샷|snapshot|linked\s*clone|클론|템플릿|template|drs|affinity|어피니티|vmk\d|목록|\blist\b|전원|power"
    r"|이벤트|event|실패|fail|문제|이상\s*징후|warning|다운|\bdown\b|psod|timeout|syslog|무슨\s*일|먼저"
    r"|어제|오늘|새벽|어젯밤|지난|\d+\s*분|\d{1,2}:\d{2}|시간대|업링크|uplink|vmnic|lldp|스위치|switch|stretched|witness|연결\s*끊|disconnect|error", re.I)
# What a bare relationship sentence may hold besides names, for a call the model already sent to
# logs_correlate: anything else (a period, "무슨 일", "2단계", "같은 시간대") is the log comparison it
# chose (QA round 2 H1: 43 such sentences were moved to the relationship chart).
_BARE_RELATION = re.compile(
    r"관계도?|부모|자식|상위|하위|연관된?|연결된?|객체|토폴로지|topology|relationships?|구성도|그림으로|그려\s*줘?"
    r"|보여\s*줘|알려\s*줘|보여\s*주세요|알려\s*주세요|show|의|와|과|랑|및|는|은|를|을|이|가|좀|,|\.|\?", re.I)
_FLEET_NOT = re.compile(r"이번\s*주|지난|어제|오늘|금주|최근|this\s*week|vcenter|vsan|nsx|esxi|호스트|host"
                        r"|클러스터|cluster|(?<![a-z])vms?(?![a-z])|가상\s*머신|데이터스토어|datastore|네트워크|network", re.I)
# Product names and object names are not the scope: "VCF Operations 구성도", "ks-vcf-ops01 구성도" are
# one appliance, which Ops cannot draw (refactor review). Same rule as ops _OVERVIEW_PRODUCT/_NAME_TOKEN.
_FLEET_PRODUCT = re.compile(r"vcf\s*(?:operations|automation|ops|logs?)\w*(?:\s*for\s*\w+)?|sddc\s*manager", re.I)
# Name tokens (hyphen, dot or digit in an ASCII word; IPv4): the stop words are looked for after they
# are taken out -- "edge-ha-01 관계" is a relationship question, not an HA one. "top5" stays.
# A digit-leading name with two letters somewhere ("261018-esx09-vcf911-esx-04a") is a name too, as
# vcenter_mcp.vmtopology._NAME_TOKEN reads it since #110; dates, versions and IPs have no two letters.
# Without it the gateway saw no name in that sentence (159, 2026-10-29: the model sent name="esx09").
# Not a decimal with a unit ("1.5TB", "2.5GB", "10.5 GHz" without the space): "여유 1.5TB 넘는 데이터스토어"
# lost its vCenter route when 1.5TB counted as a name (QA round 2 F2).
_NAME_WORD = re.compile(r"(?<![\w.\-])(?:\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z][\w.\-]*[\d\-.][\w.\-]*[\w]"
                        r"|(?!\d+(?:[.,]\d+)?[A-Za-z]{1,4}(?![\w.\-]))(?=[\w.\-]*[A-Za-z]{2})[0-9][\w.\-]*[\-_.][\w.\-]*\w)(?![\w.\-])")
_RANK_WORD = re.compile(r"(?:top|bottom)\d+", re.I)


def _without_names(text: str, name: str = "") -> str:
    out = text.replace(name, " ") if name else text
    return _NAME_WORD.sub(lambda m: m.group(0) if _RANK_WORD.fullmatch(m.group(0)) else " ", out)


def asks_for_topology(request: str, named: bool = False, name: str = "") -> bool:
    """A relationship chart needs an object ("bvx-testvm01 관계 보여줘"): without one, "VM 과
    데이터스토어 관계" is a vCenter question about which datastores VMs use."""
    text = request or ""
    bare = _without_names(text, name or "")
    # The physical picture's own sentences, not the word "물리": "물리 인프라 구성도" is the
    # fleet diagram as on main (A's re-review of #50, 1); "esx08 물리 토폴로지" is vCenter's.
    if _TOPOLOGY_NOT.search(bare) or is_how_to(text) or asks_physical_topology(text):
        return False
    scope = _FLEET_PRODUCT.sub(" ", bare)
    if (_FLEET.search(scope) and (_DIAGRAM.search(scope) or _FLEET_STATE.search(scope))
            and not _FLEET_NOT.search(scope)):
        return True
    return bool(_RELATION.search(text) or _DIAGRAM.search(text)) and (named or bool(object_name(text)))


def bare_relation(request: str, name: str = "") -> bool:
    """Nothing but names and relationship words: "ks-mgmt-cl01 관계 보여줘", "esx08 의 부모와 자식 객체"."""
    rest = _BARE_RELATION.sub(" ", _without_names(request or "", name or ""))
    return not re.search(r"[0-9A-Za-z가-힣]", rest)


def _kb_route(entry: Optional[Dict[str, Any]], mounted_tools: Set[str]) -> Route:
    """The route to a pinned KB, or []: the receiving tool opens "KB <n> 해결 방법" by number, so a page
    id that is not a number ("vcf91-nsx-edge-...") and a tool that is not mounted have none."""
    if entry and entry.get("tool") in mounted_tools and re.fullmatch(r"\d{4,}", str(entry.get("kb", ""))):
        return [(entry["tool"], f"{KB_FOLLOWUP}{entry['kb']}")]
    return []


# Asked of ops_query, a fix goes to the vCenter documents only for the vSphere faults the F1/F2/F4/F5
# rows are about (an ESXi host, its agents, a virtual disk, a snapshot, vMotion), and never with an
# Operations subject: "Datastore is running out of disk space 조치 방법은?", "Host CPU usage is high
# ...", "vSAN 용량 부족 해결방법" are Operations' alert recommendations and capacity answers, and the
# KB route replaced them with a vCenter search (QA H1 on the rehearsal branch; main sent none).
_VSPHERE_FIX = re.compile(r"esxi|vmotion|스냅샷|snapshot|virtual\s*disk|가상\s*디스크|vmdk|management\s*agents?"
                          r"|hostd|vpxa", re.I)
_OPS_SUBJECT = re.compile(r"용량|capacity|부족|running\s*out|disk\s*space|사용률|usage|(?<![a-z])cpu(?![a-z])|메모리"
                          r"|memory|성능|performance|온도|temperature|gpu|어댑터|adapter|컬렉터|collector|수집"
                          r"|receiving\s*data|vsan|out\s*of\s*sync", re.I)


# "데이터스토어 목록이랑 용량 보여줘" asked of an Operations tool (159 rehearsal F2, issue #57 section 2):
# Operations collects every ~5 minutes, so the datastore that had just filled up still read 96.9% free
# while vCenter read 1.4% within 30 seconds, and the answers were Capacity Provisioned only or the top 5.
# Only what vCenter answers with its datastore list moves (QA on 9c6d42b, each sentence run through
# demo_dryrun's vCenter): "데이터 스토어" with a space was no_match there, a format word (VMFS, NFS) or a
# cluster got the VM or cluster list, a host or datastore name got the whole list unfiltered.
DATASTORE_SPACE = "datastore space"
DATASTORE_USAGE = "datastore usage now"
DATASTORE_USERS = "datastore space users"
EVALUATION = "evaluation licence"
STS_CERTS = "sts certificate"
VM_ALLOCATED = "vm allocation ranking"
NETWORK_COUNT = "network count"
HOST_LIST = "host list"
_DS_USAGE_WORD = re.compile(r"사용률|사용율|utili[sz]ation|(?<![a-z])usage(?![a-z])", re.I)
_DS_USAGE_NOT = re.compile(r"추이|트렌드|trend|예측|forecast|지난|최근|어제|오늘|이번|\d+\s*(?:분|시간|일|주|개월|달)"
                           r"|hours?|days?|weeks?|months?|상위|하위|(?<![a-z])(?:top|bottom)(?![a-z])|순위|rank"
                           r"|평균|최대|최소|avg|max|min|알림|알람|경보|alert|alarm|operations|오퍼레이션|(?<![a-z])ops(?![a-z])"
                           r"|vsan|(?<![a-z])vms?(?![a-z])|가상\s*머신|cpu|메모리|memory|원인|이유|왜|why|방법|해결|조치", re.I)

_DS_WORD = re.compile(r"데이터스토어|datastores?", re.I)
# "사용량" holds "용량": usage is Operations' metric (QA H1). English words take boundaries:
# "namespace", "workspace" are not space.
# "전체 데이터스토어 사용량 확인해줘" (demo rehearsal, 2026-10-30): the whole list's 사용 column, not a top-N
# metric -- fleet-wide usage with no ranking word is the list. One pattern: _DS_SPACE lets it in and
# asks_datastore_space_list takes it out before the Operations words, so the two must stay the same.
_DS_FLEET_USAGE = re.compile(r"(?:전체|모든|목록)[^.?!\n]{0,12}사용량|사용량[^.?!\n]{0,8}(?:목록|현황|확인)", re.I)
_DS_SPACE = re.compile(r"(?<!사)용량|여유|남은\s*공간|빈\s*공간|공간|(?<![a-z])(?:capacity|free|space)(?![a-z])"
                       r"|(?:가득|꽉)\s*차|(?:가득|꽉)\s*찬"
                       r"|" + _DS_FLEET_USAGE.pattern, re.I)
# Questions vCenter's own `next` offers ("여유 공간이 가장 적은 데이터스토어 3개") are its list sorted; a
# ranking over a period stays with Operations through the period words below (QA M3).
_DS_RANK_ON_LIST = re.compile(r"(?:여유|용량|공간)[^.?!]{0,12}가장\s*(?:적은|큰|많은|작은)")
_DS_OPS_OWN = re.compile(
    r"추이|트렌드|trend|예측|forecast|predict|상위|하위|(?<![a-z])(?:top|bottom)(?![a-z])|순위|rank|가장|많이|적은\s*순"
    r"|지난|최근|이번\s*(?:주|달)|어제|오늘|\d+\s*(?:분|시간|일|주|개월|달)|일주일|주간|월간|hours?|days?|weeks?|months?"
    r"|알림|알람|경보|경고|alert|alarm|권장|추천|recommend|용량\s*계획|capacity\s*plan|남은\s*(?:일|기간|시간|용량)|잔여"
    r"|remaining|언제|소진|부족|증가|늘어|늘었|감소|줄어|변화|시간대|operations|오퍼레이션|(?<![a-z])ops(?![a-z])"
    r"|평균|최대|최소|비교|대비|%|퍼센트|이상|미만|초과|이하|프로비저닝|provision|오버커밋|overcommit|(?<![a-z])thin(?![a-z])"
    r"|지연|latency|iops|성능|스냅샷|snapshot|회수|reclaim|reclam|확보|what\s*if|상태|health|건강|위험|risk|효율"
    r"|사용|usage|utiliz|그래프|graph|차트|chart|그려|그림|대시보드|dashboard|분석|analy|합계|총합|합산|(?<![a-z])sum(?![a-z])"
    r"|문서|(?<![a-z])kb(?![a-z])|매뉴얼|manual|가이드|guide"
    # Formats and scopes vCenter's list does not filter by (QA H2).
    r"|vmfs|nfs|vsan|vvol|클러스터|cluster|호스트|(?<![a-z])host|(?<![a-z])vms?(?![a-z])|가상\s*머신"
    # Kubernetes storage: vCenter declines it as VKS, Operations answers it (vks.py).
    r"|namespace|네임스페이스|supervisor|vks|pvc|쿠버네티스|kubernetes|k8s|컨테이너|container", re.I)
# English with no "list"/"free" ("show datastore capacity") reached vCenter's manual page on the
# Datastore Capacity Dashboard.
_DS_ENGLISH_LIST = re.compile(r"(?<![a-z])(?:list|free)(?![a-z])", re.I)
# A `name` that is the kind itself: ops_get_metric requires one and the model filled it in (QA M1).
_DS_KIND_NAME = re.compile(r"데이터스토어|datastores?|all|전체|\*", re.I)


def asks_datastore_space_list(request: str) -> bool:
    """The datastores' space as vCenter's list answers it, nothing Operations computes."""
    text = request or ""
    if not (_DS_WORD.search(text) and _DS_SPACE.search(text)):
        return False
    rest = text if not _DS_RANK_ON_LIST.search(text) else _DS_RANK_ON_LIST.sub(" ", text)
    # The fleet-wide "사용량" phrase is the list's 사용 column (above); taken out before the Operations words.
    rest = _DS_FLEET_USAGE.sub(" ", rest)
    if _DS_OPS_OWN.search(rest) or _NAME_WORD.search(text):
        return False
    if not re.search(r"[가-힣]", text) and not _DS_ENGLISH_LIST.search(text):
        return False
    return not (is_how_to(text) or asks_kb_resolution(text) or _CAUSE.search(text))


# "여유 공간이 20% 미만인 데이터스토어 있어?" asked of ops_top_n (158, 12-28) was "20.0GB 미만 1개": its metric is GB, and the 20 lost its %.
# An allow-list -- the line, the datastores and the words that ask, each once -- so "… 에 할당된 VM 목록", a name, a period, a "말고" stay.
_DS_FREE_LINE = re.compile(r"(?:여유|남은)\s*(?:공간|용량|율|비율)?\s*(?:이|가|은|는)?\s*\d{1,3}(?:\.\d+)?\s*(?:%|퍼센트|프로)\s*(?:미만|이하|이상|초과)"
                           r"(?:\s*(?:인|으?로\s*남은))?(?![가-힣]*\s*(?:아닌|아니))", re.I)
_DS_FREE_WORDS = re.compile(r"중(?:에서?)?(?=\s|$)|(?<![가-힣])(?:것|거|게)|목록|리스트|몇\s*개(?:야|예요|인가요|인지)?|있(?:어요?|나요?|는지|습니까)"
                            r"|(?:(?:조회|확인)(?:\s*해)?\s*)?(?:보여|알려|찾아)?\s*(?:줘요?|주세요|줄래요?)|조회|확인"
                            r"|(?<![가-힣])(?:현재|지금|전체|모든|좀)(?![가-힣])", re.I)


def asks_datastore_free_now(request: str) -> bool:
    """The datastores by a line on their free %, which vCenter's list computes now, and nothing else."""
    text = request or ""
    if re.match(r"\s*(?:이|그|저|해당)\s*데이터", text):
        return False                                       # leans on the answer before it
    rest, stores = re.subn(r"데이터\s*스토어(?:들)?|(?<![a-z])datastores?(?![a-z])", " ", text, flags=re.I)
    rest, lines = _DS_FREE_LINE.subn(" ", rest)
    return stores == 1 and lines == 1 and not re.sub(r"[은는이가을를의도만]|[\s?.!,~]+", "", _DS_FREE_WORDS.sub(" ", rest))


def asks_datastore_usage_now(request: str) -> bool:
    """The datastores' used % as vCenter's list computes it now: a line ("80% 이상", or "여유 공간 20% 미만") or an order."""
    text = request or ""
    if asks_datastore_free_now(text):
        return True
    if not (_DS_WORD.search(text) and _DS_USAGE_WORD.search(text)):
        return False
    if _DS_USAGE_NOT.search(text) or _NAME_WORD.search(text) or is_how_to(text):
        return False
    return bool(re.search(r"[가-힣]", text))


# "교체 필요한 호스트 인증서 있어?" asked of ops_query got the SDDC component list with no ESXi in it
# (159, 2026-10-30): the hosts' own certificates are vCenter's host_certs sweep.
_HOST_CERTS = re.compile(r"(?:esxi?|호스트|hosts?)\s*(?:의\s*)?(?:ssl\s*)?인증서|hosts?\s+certificates?", re.I)
# Not vCenter's, NSX's or the SDDC's certificate, not a how-to.
_HOST_CERTS_NOT = re.compile(r"vcenter|v센터|nsx|sddc|방법|절차|어떻게|how", re.I)


# The sweep handovers' own guards (QA F2, 11-02): an alert question stays Operations' ("Tools 오래된 VM
# 알림"); the NSX routes need an NSX word (nsx, lb, 로드밸런서, admin/audit/root, security-only, nsx on dvpg,
# 매니저/노드 커널) and never a VCF-account or SDDC Manager word.
# The plain alert words (no 경보/경고): shared with the issues summary's "이슈와 알람" rule below
# (_ISSUES_ALERT_WORD), one pattern so the two cannot drift.
_ALERT_PLAIN = re.compile(r"알림|알람|alert|alarm", re.I)
_SWEEP_VC_NOT = _ALERT_PLAIN
# vSAN and a rebuild word, either order: the reserve (slack) table of Operations' vsan_groups.
_VSAN_REBUILD = re.compile(r"vsan[^.?!\n]{0,60}(?:리빌드|rebuild|재구축)|(?:리빌드|rebuild|재구축)[^.?!\n]{0,60}vsan", re.I)
# The words that keep a login-failure sentence with Logs: a log word ("로그인" is not one), syslog, a host,
# or a log-search verb (기록 찾아줘, 검색).
_LOGIN_LOG_WORD = re.compile(r"로그(?!인)|(?<![a-z])logs?(?![a-z])|syslog|hostd|esx\d|호스트|기록|찾아|검색|search", re.I)
_SWEEP_NSX_OWN = re.compile(r"nsx|(?<![a-z])lb(?![a-z])|로드\s*밸런|load\s*balanc|virtual\s*server|가상\s*서버|풀\s*멤버|pool"
                          r"|\badmin\b|\baudit\b|\broot\b|security[\s-]*only|보안\s*전용|보안\s*모드|호스트\s*스위치|host\s*switch"
                          r"|매니저|manager|커널|kernel|ubuntu|우분투", re.I)
_SWEEP_NSX_NOT = re.compile(r"sddc|vcf\s*계정|fleet|플릿|만료\s*임박|expir|관리\s*계정|sso|vcenter|v센터|esx\d|포트그룹\s*목록|dvpg\s*목록", re.I)


def asks_host_certs(request: str) -> bool:
    """The ESXi hosts' own certificates (vCenter's host_certs sweep), not another product's or a how-to."""
    text = request or ""
    return bool(_HOST_CERTS.search(text)) and not _HOST_CERTS_NOT.search(text)


# A `name` the model took from an earlier table that only extends a name in the sentence (159 F2,
# 10-23 00:20 KST): after the datastore list, "sc-nfs01 최근 10분 로그에 오류 있어?" was called as
# logs_query(name="sc-nfs01-ds"), and Logs answered esx11 (where the datastore is mounted) instead of
# the NFS server VM sc-nfs01. The sentence's own name wins when the model's name is that name plus a
# "-", "_" or "." part. Not for an FQDN of the same short host ("esx11" / "esx11.rainbow.lab"): that
# is one object and Logs matches either, so the name the model sent stays.
_NAME_SEPARATORS = "-_."
# 3rd QA M3: only a kind suffix is the model's table name for the object the sentence names; a longer
# name is another object ("ks-vcs9" / "ks-vcs9-mgmt", "web_01" / "web_01_db") ...
_KIND_SUFFIX = re.compile(r"(?:ds|datastores?|vmk\d*|pg|portgroups?|dvpg|seg|segments?|ls|vds|dvs)", re.I)
# ... and a sentence that names the kind asks for that object ("sc-nfs01 데이터스토어 로그",
# "ks-mgmt 클러스터 로그 비교").
_KIND_WORD = re.compile(r"데이터\s*스토어|datastores?|포트\s*그룹|port\s*groups?|세그먼트|segments?|클러스터|cluster",
                        re.I)
# A Korean particle glued to a name ("sc-nfs01에서", "sc-nfs01의"): _NAME_WORD's \w takes Hangul too.
_NAME_PARTICLE = re.compile(r"(?:에서|으로|에게|의|에|은|는|이|가|을|를|로|과|와|도|만)$")


def name_from_question(request: str, name: Optional[str]) -> Optional[str]:
    """The name in the sentence to use instead of `name`, or None to keep `name`."""
    if not name or not isinstance(name, str):
        return None
    low = name.strip().lower()
    text = request or ""
    if not low:
        return None
    tokens = [_NAME_PARTICLE.sub("", m.group(0)) for m in _NAME_WORD.finditer(text)]
    # "esx09" sent for "261018-esx09-vcf911-esx-04a CPU 히트맵": the model shortened the VM's name to the
    # host-like piece inside it, and Operations drew the host (159, 2026-10-29). When the name occurs
    # only as an inner segment of one longer token in the sentence, that token is the name. An FQDN
    # whose first label is the name ("esx09.rainbow.lab") keeps the short name: the products resolve it.
    if not any(t.lower() == low or t.lower().split(".")[0] == low for t in tokens):
        inner = [t for t in tokens if len(t) > len(low)
                 and re.search(r"(?:^|[-_.])" + re.escape(low) + r"(?:[-_.]|$)", t.lower())]
        if len(inner) == 1:
            return inner[0]
    if low in text.lower() or _KIND_WORD.search(text):
        return None
    best = None
    for token in tokens:
        t = token.lower()
        if (len(t) < len(low) and low.startswith(t) and low[len(t)] in _NAME_SEPARATORS
                and _KIND_SUFFIX.fullmatch(low[len(t) + 1:])
                and low.split(".")[0] != t and (best is None or len(token) > len(best))):
            best = token
    return best


# A second call in the same instant (159, 11-04 17:57): the model sent logs_incident("esx08-xcc 인증서 만료 로그
# 보여줘", name="esx08") and 0.4 s later logs_query("esx08 인증서 만료 로그 보여줘", name="esx08"). The first was
# put right by name_from_question; the second's own sentence had lost "-xcc", so it had nothing to be put
# right by, and its answer (esx08's lines) went to the screen as the answer about esx08-xcc. Only when the two
# sentences are the same but for that one name -- the model shortened it, the user did not ask twice.
RECENT_WINDOW_S = 10.0
RECENT_KEEP = 6


def _name_tokens(text: str) -> List[str]:
    return [_NAME_PARTICLE.sub("", m.group(0)) for m in _NAME_WORD.finditer(text or "")]


def _without_token(text: str, token: str) -> str:
    return " ".join(re.sub(re.escape(token), " ", text or "", count=1, flags=re.I).split())


def name_from_recent(request: str, name: Optional[str], recent: List[Tuple[float, str]], now: float) -> Optional[str]:
    """A longer name from a call made moments ago, when this call's sentence is that call's sentence with
    the name cut short ("esx08-xcc" -> "esx08"); None to keep `name`."""
    if not name or not isinstance(name, str) or not name.strip():
        return None
    low = name.strip().lower()
    if not any(t.lower() == low for t in _name_tokens(request)):
        return None                                  # the sentence does not say the name: not this case
    rest_now = _without_token(request, name.strip())
    for when, earlier in reversed(recent):
        if now - when > RECENT_WINDOW_S:
            break
        for token in _name_tokens(earlier):
            t = token.lower()
            # A longer name that starts with this one and a separator; not an FQDN of the same host.
            if (len(t) > len(low) and t.startswith(low) and t[len(low)] in _NAME_SEPARATORS
                    and t.split(".")[0] != low and _without_token(earlier, token) == rest_now):
                return token
    return None


# Hand-offs that return to the tool the model chose when their target declines (QA H2): a datastore
# sentence vCenter cannot list is still Operations' to answer. Others keep the target's refusal.
# Operations' capacity answer for a sentence sent to vcenter_query/nsx_query/logs_* (A's M2 on #150); when
# Operations declines (no_match: a shape its words matched but its path refused), the chosen tool answers.
CAPACITY = "capacity"
# An alarm name told as a symptom, sent to the product's documents (#393): when no document knows the alarm
# (the KB path falls through to the roadmap refusal), the alert answer the model asked for stands.
KB_SYMPTOM = "kb symptom"
# How to set alerts up, sent from logs_query to the documents (#659 G-07): when the documents' tool refuses the sentence
# ("Log Insight 알림 설정 방법", "알림 설정 방법 말고 진행 중 알림 보여줘" -- vCenter's roadmap says "call ops_query", and
# ops_query sends the same words back to vCenter), logs_query answers as on main rather than start that loop (R760-4).
ALERT_SETUP = "alert setup how-to"
# A chip of a document answer that logs_query handed out, asked of logs_query again ("KB 312194 요약해줘", "… (p.5346) 보여줘",
# "관련 문서" -- review R782r3-4): the product whose page it is answers; a refusal leaves it to Logs as on main.
LOGS_DOC_REF = "chip of a document answer"
FALL_BACK_ON_REFUSAL = (DATASTORE_SPACE, CAPACITY, KB_SYMPTOM, ALERT_SETUP, EOS_OTHERS, LOGS_DOC_REF, "avi service check")


# The route reason that also drops `name`: the documents are searched by the sentence, and a
# name sends vcenter_query to that object's state instead.
KB_HOWTO = "kb how-to"
# A document question asked of logs_query (_logs_docs, #766 L-14): only a document answer is taken -- anything else (a refusal,
# vCenter's "어떤 문제의 해결 방법인지" follow-up) leaves the sentence to logs_query as on main.
LOGS_DOCS = "logs document question"
LOGS_WHERE = "logs: the place of a named log"
# The documents chip under Logs' answer to an ambiguous how-to, pressed (logsdocs.py): the documents' answer, a page or their
# miss -- a refusal is said as not found, never Logs' summary again.
LOGS_DOCS_CHIP = "logs document chip"
# The chip back to the lines under the documents' answer to a clear procedure, asked of vcenter_query or nsx_query: Logs
# answers it.
LOGS_LINES_CHIP = "logs lines chip"
# "나머지 보여줘" carrying a name the model lifted from an earlier table ("esx11.rainbow.lab"):
# vcenter_query answers that host's state instead of the rest of the previous answer.
PAGING_UNNAMED = "paging, name dropped"
# A datastore space list is routed only without a real name (a kind word in `name` is dropped, QA M1).
# Two VMs that cannot talk, asked of a tool that is not NSX's (#417): the names are in the sentence, and a `name`
# the model lifted (one of the two) would turn nsx_query's answer into that one object's.
VM_PAIR = "vm pair firewall"
# An Avi service (a VIP, a virtual service) that cannot be reached, asked of another tool (admin 12-06): Avi's own check.
AVI_SERVICE = "avi service check"
# A VM's packet drops asked of another tool (#418): Operations reads the rx/tx drop counters.
PACKET_DROP = "packet drop counters"
# A host's physical NICs' drops with no period or one of an hour at most (#768 G-62): vCenter's physical NIC table.
PNIC_NOW = "physical nic drops, last hour"
# The same sentence over a longer period Operations reads the same (#768 G-62, R786-2): Operations' host drop counters,
# with one line saying they are the host's sum and not one vmnic's (pnic_sum_line, R786-7).
PNIC_LONGER = "physical nic drops, longer period"
VKS_CERTS = "vks certificates"
VCF_EOS = "vcf end of support"
# The accounts whose password expired or is expiring, asked of logs_query (#1096 QA F2, issues.asks_password_accounts):
# Operations' password table. Taken only when it is that table (issues.read_passwords); anything else Operations answers
# -- no password API on it, a refusal -- is dropped and Logs answers as on main.
LOGS_PASSWORD = "logs: password expiry accounts"
# Not in FALL_BACK_ON_REFUSAL: netdrop's "no_data" (a counter not collected) carries an "error" key but is the honest
# answer ("읽지 못함, 0 이 아님"); the refusals QA saw ("확인할 곳: NSX", "이름을 말해 주세요") are kept out by the rung's
# own conditions instead (a name, no NSX object, no "why").
# A full log partition told as a symptom (#513): the documents, asked as a fix question (see _log_disk).
LOG_DISK = "log disk full"
# The second chip under another product's full log partition, pressed (logdiskother.py, #768 G-51).
OTHER_LOG_DOCS = logdiskother.ROUTE
# Product words a model puts in `name` on an sweep route ("vSAN CMMDS 마스터 누구야" + name="vSAN", 159 11-19). Products only --
# not fleet.GENERIC_NAMES, whose prod·lab·management·workload·cluster are the cluster names of many sites (review R750-5).
_PRODUCT_WORDS = frozenset({"vsan", "cmmds", "vcenter", "vc", "vcsa", "esx", "esxi", "nsx", "nsxt", "nsx-t", "vcf", "sddc",
                            "sddc-manager", "sddcmanager", "ops", "operations", "vrops", "aria", "vks", "supervisor", "vsphere"})


def _sends_name(why: str, name: str) -> bool:
    """Whether the `name` the model sent travels with a hand-over. A product word is no object: on an sweep route it made
    vCenter look for a cluster called "vSAN" (159, 11-19), and on the host-uptime hand-over "esxi 의 업타임 시간 알려줘" +
    name="esxi" made Operations look for a host called "esxi" and answer not-found instead of the hosts' uptime -- the very
    failure that hand-over is for (Codex on #1167, 12-24). A real host name travels.
    On the host-uptime hand-over the kind word is no object either: name="호스트", "host" and "esxi 호스트" made Operations
    look for an object of that name and answer not-found (admin's post-merge review of #1167, P3)."""
    low = name.strip().lower()
    if why == HOST_UPTIME:
        words = low.split()
        # "모든 호스트", "전체" (#1195): how many are meant, and no name either.
        return not (words and all(w in _PRODUCT_WORDS or w in _HOST_KIND_WORDS or w in _ALL_WORDS for w in words))
    if why == VMOTION_FAILED:
        return not vmotionsum.is_the_word(name)
    return not (why.startswith("sweep ") and low in _PRODUCT_WORDS)


_HOST_KIND_WORDS = frozenset({"호스트", "호스트들", "host", "hosts"})
_ALL_WORDS = frozenset({"모든", "전체", "전부", "all", "목록", "리스트"})


def _uptime_request(request: str) -> str:
    """The sentence the host-uptime hand-over sends when the `name` was a kind word and is not sent: "업타임 알려줘" +
    name="호스트" was moved for the host in the name, and without it Operations would read a sentence that says no kind.
    The kind is said in the sentence instead. A sentence that says a host already travels as it is."""
    return request if _HOST_SAID.search(request) else f"호스트 {request}"


_DROP_NAME = (VCF_EOS, KB_HOWTO, LOGS_DOCS, LOGS_WHERE, LOGS_DOCS_CHIP, LOGS_DOC_REF, KB_SYMPTOM, PAGING_UNNAMED, DATASTORE_SPACE, VM_PAIR, LOG_DISK, ALERT_SETUP, EOS_OTHERS, OTHER_LOG_DOCS,
              DATASTORE_USAGE, HOST_LIST, VM_ALLOCATED, STS_CERTS, EVALUATION, NETWORK_COUNT)

# Operations' vSAN adapter names its cluster object "vSAN Cluster(<cluster>)" (VirtualSANDCCluster), and a model lifts that name
# into `name` along with the MTU chip the answer offered ("ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", #768 G-59, #624 621-9).
# Handed over as it was, vCenter read its "vSAN" as a VMkernel service and answered the vMotion and the vSAN adapters (8 rows)
# for a vMotion chip (4 rows); vCenter knows the cluster by the bare name. Only that one shape -- a copy of the product's
# alert_checks._VSAN_OBJECT, which reads the same object for the chip (test_gateway compares the two): any word before a
# bracket took real names apart, "Prod(old)" -> "old", "DR(esx08)" -> host esx08's adapters (review R770-1); vSphere
# allows brackets in names.
VSAN_OBJECT = re.compile(r"^\s*vSAN Cluster\(([A-Za-z0-9][A-Za-z0-9._-]*)\)\s*$", re.I)


def vmk_mtu_args(payload: Optional[Dict[str, Any]], args: Dict[str, Any]) -> Dict[str, Any]:
    """The arguments to hand over with Operations' VMkernel MTU hand-over (its `topic: vmkernel_mtu`): Operations' vSAN cluster
    object "vSAN Cluster(<name>)" in `name`/`object_name` becomes the bare name. Anything else is passed on as it came."""
    if not (isinstance(payload, dict) and payload.get("topic") == "vmkernel_mtu"):
        return args
    from .flow import note_route          # imported where used, as make_middleware does
    out = dict(args)
    for key in ("name", "object_name"):
        value = out.get(key)
        found = VSAN_OBJECT.match(value) if isinstance(value, str) else None
        if found:
            out[key] = found.group(1)
            note_route(f"vmkernel mtu: {key} {value!r} -> {found.group(1)!r}, the object's bare name")
    return out

# "esx11 연결 문제 해결방법" with the host in `name`: the name is dropped (above) and the words left,
# "연결 문제 해결 방법", rank the KMS connectivity article first (B, 2026-11-02). What counts as a host's
# connection problem is the product's own definition (vcenter_mcp.kb.host_connection_hint, reached
# through the guarded import) -- vcenter adds the same subject to its own search for a sentence that
# never reaches this handover, and one definition keeps the two from drifting. This constant is not
# read by any route: it is what the gateway expects the product's hint to be, and test_gateway
# compares the two so a change in the product shows up here.
KB_HOST_HINT = "ESXi 호스트 vCenter 연결 끊김 not responding"
# "ESXi 호스트가 Not Responding 인데 어떻게 하지": a plea for help that asks_kb_resolution does not
# count (no 방법/절차/해결/조치 in it). Used ONLY together with kb_host_hint, whose subject is narrow
# enough to carry it -- on its own this shape would take half the fix questions in the product.
_ASKS_WHAT_TO_DO = re.compile(r"어떻게\s*(?:하|해)|어쩌(?:지|나|죠|야)|뭘\s*해|무엇을\s*해")


def kb_host_hint(request: str, name: str) -> str:
    """The subject to add to a KB how-to search for a host's connection problem, or ""."""
    return backends.host_connection_hint(request, name)


def asks_host_connection_help(request: str, name: str) -> bool:
    """A host lost its vCenter connection and the sentence asks what to do about it.

    vCenter's documents own this subject (#190, KB 344682). Asked of nsx_query, NSX answered from
    its own KB: "rolling reboot of NSX manager cluster" (KB 449608) for "ESXi 호스트 연결 끊김 해결
    방법", "Restore a Backup" for "ESXi 연결 끊김 복구 절차" -- a backup restore recommended to an
    operator whose host had merely dropped out of vCenter (QA 2026-11-03).
    """
    text = request or ""
    if not kb_host_hint(request, name):
        return False
    # The refusals asks_kb_resolution has: log lines are logs', an alert is Operations'. A bare 복구/
    # 대응/조치 is not a request for a procedure -- "esx11 연결 끊김 복구됐어?", "...알림 조치 이력",
    # "...로그에서 복구 흔적" asked for a state, a history, lines (review of #209).
    if asks_for_log_lines(text) or _ALERT_ANY.search(text):
        return False
    return bool(is_how_to(text) or _ASKS_WHAT_TO_DO.search(text))


# The "is this a VM?" call to vcenter_query: its marker (a copy of vcenter_mcp.vmtopology.PROBE_MARK;
# gateway/tests/test_vm_topology checks they are equal) and how long it may take.
VM_PROBE_MARK = "[vm-topology-only]"
# The second call, once the name is a VM: draw it (vcenter_mcp.vmtopology.DRAW_MARK). Only the name
# check is held to the time limit -- a slow vCenter still draws a VM it has (A's review, low).
VM_DRAW_MARK = "[vm-topology]"


def _seconds(env: str, default: float) -> float:
    # "10s" in the env file must not stop the gateway at import (A's review, low).
    try:
        return float(os.getenv(env, "") or default)
    except ValueError:
        return default


VM_PROBE_TIMEOUT = _seconds("BRCM_VM_PROBE_TIMEOUT", 5.0)

# A VM's network path: "어느 포트그룹·T1·T0 를 통해?", "네트워크 경로". t0/t1 only as words --
# "t1-vks-data" is a name (the lookarounds take the hyphen as part of it).
_VM_PATH = re.compile(r"(?<![a-z0-9-])t[01](?![a-z0-9-])|tier\s*-?\s*[01](?![0-9])|티어\s*-?\s*[01]"
                      r"|네트워크\s*(?:경로|토폴로지|구성도|흐름)|network\s*(?:path|topology|diagram)"
                      # "ks-translate 어떤 포트그룹에 맵핑되어 있어?" (the admin's words, QA on #43).
                      r"|포트\s*그룹[^.?!]{0,12}(?:맵핑|매핑)|(?:맵핑|매핑)[^.?!]{0,12}포트\s*그룹"
                      r"|port\s*groups?[^.?!]{0,20}mapp|mapped\s+to\s+(?:which\s+|what\s+)?port\s*group"
                      # "<vm> 어느 세그먼트에 붙어 있어?" went to nsx_query and died as "no segment of that name"
                      # (ops200 #193, 159, 2026-10-30): which segment a VM sits on is the VM's own picture.
                      r"|(?:어느|어떤|무슨)\s*세그먼트|세그먼트에\s*(?:붙|연결|물려)|which\s+segment", re.I)
# "sc-fill01 이 붙은 세그먼트 이름이랑 게이트웨이 IP" (159, 12-29): "'sc-fill01' 이름의 세그먼트는 없습니다". Of one name, to the sentence's
# end: "… 세그먼트 말고", "… 세그먼트의 다른 VM" and two VMs' stay where they were.
_VM_ITS_SEGMENT = re.compile(
    r"(?:이|가)\s*(?:현재\s*|지금\s*)?(?:붙은|붙어\s*있는|연결된|연결되어\s*있는|연결돼\s*있는|물린|물려\s*있는)\s*(?:nsx\s*)?세그먼트"
    r"(?:\s*(?:이름|게이트웨이|gateway|ip|서브넷|주소|정보|대역|이랑|랑|와|과|하고|및|,|의|은|는|이|가|을|를|좀|뭐(?:야|예요|지)?|어디(?:야|예요)?"
    r"|(?:보여|알려|찾아)\s*(?:줘(?:요)?|주세요|줄래)))*\s*[?.!]*\s*$", re.I)
# Other relations of a named object, kept where they were: NSX group/tag membership and DFW,
# Operations' capacity (QA on #43: "ks-translate 그룹 관계" became the VM chart). Not "포트그룹".
_VM_NOT = re.compile(r"(?<!포트)(?<!포트 )그룹|(?<!port)(?<!port )groups?|태그|(?<![a-z])tags?(?![a-z])|dfw|방화벽"
                     r"|firewall|용량|capacity|정책|polic"
                     # NSX routing services and vCenter's own stop words (A's review #3).
                     r"|(?<![a-z])nat(?![a-z])|라우팅|routing|(?<![a-z])routes?(?![a-z])|bgp|vpn|dhcp|gpu|iops", re.I)
# "seg-test 와 연결된 VM 보여줘" (159, 11-05): the VMs on one NSX segment. NSX has no such question
# (nsx_query answers no_match); vCenter reads them from the port group of the same name. Only the
# sentence shape, not the name: vCenter says so itself when the name is none of the networks VMs are on.
_SEGMENT_VMS = re.compile(r"(?:연결(?:된|되어\s*있는|돼\s*있는)|붙(?:은|어\s*있는)|속한|물려\s*있는)\s*(?<![a-z])(?:vms?|가상\s*머신)(?![a-z])", re.I)
# What stays where it was: another kind of thing the VMs hang on (a datastore, a host, a cluster, a switch),
# NSX group/tag/firewall membership (_VM_NOT), and a gateway's own words.
_SEGMENT_VMS_NOT = re.compile(r"데이터\s*스토어|datastores?|(?:^|[-_\s])ds(?![a-z0-9])|호스트|(?<![a-z])hosts?(?![a-z])|esxi?\d|클러스터|cluster"
                              r"|스위치|switch|vsan|게이트웨이|gateway|엣지|edge|(?<![a-z0-9-])t[01](?![a-z0-9])|tier\s*-?\s*[01]", re.I)


def asks_segment_vms(request: str) -> bool:
    """Is this "the VMs on <a segment or network>" -- the sentence shape vCenter answers from its
    networks, asked of a tool that cannot (NSX, Operations)?

    Args:
        request: The user's sentence.

    Returns:
        True for "<name> 와/에 연결된·붙은·속한 VM", unless it is about a datastore, host, cluster,
        switch, gateway, group or tag.
    """
    text = request or ""
    return bool(_SEGMENT_VMS.search(text)) and not _SEGMENT_VMS_NOT.search(text) and not _VM_NOT.search(text) \
        and not is_how_to(text)


# Names that are not VMs, so the "is it a VM?" call is not made for them (QA on #43, cost): an IP,
# a dotted FQDN (hosts, appliances), an ESXi host, and the shapes of clusters, switches, datastores,
# vSAN, NSX managers/edges/gateways/segments and Operations / SDDC appliances.
_NOT_VM_NAME = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$|\.[a-z]|^esxi?\d|vsan|nsx|sddc"
                          r"|(?:^|[-_])(?:cl|cluster|vds|dvs|ds|datastore|mgr|manager|ops|edge|gw|seg|t[01]|tier[01]?"
                          r"|uplink|vlan|wld|vc|vcs|vcsa)\d*(?=[-_]|$)", re.I)
# Names that are NSX's own objects: NSX keeps their pictures (segment, gateway, edge, uplink).
_NSX_OBJECT_NAME = re.compile(r"^(?:seg|t[01]|tier|gw|edge|vlan|nsx)(?:[-_]|\d)"
                              r"|[-_](?:gw|t[01]|seg|edge|uplink)(?:[-_.]|\d|$)|uplink|segment", re.I)
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
_TIER_TOKEN = re.compile(r"tier-?[01]s?|t[01]", re.I)


def sentence_names(text: str) -> List[str]:
    """The object names in the sentence ("ks-translate", "sc-fill01"), in order, once each; a top-N word,
    an IP and a tier token are not names."""
    found: List[str] = []
    for token in _NAME_WORD.findall(text or ""):
        if _RANK_WORD.fullmatch(token) or _IPV4.fullmatch(token) or _TIER_TOKEN.fullmatch(token):
            continue
        if token not in found:
            found.append(token)
    return found


def _sentence_name(text: str) -> str:
    """The one object name in the sentence, or "" for none or several.
    Logs' object rule wants a digit or a known shape and misses "ks-translate" (159, 2026-10-21)."""
    found = sentence_names(text)
    return found[0] if len(found) == 1 else ""


# VM names vcenter_query has drawn lately (name -> when). A real VM named like an appliance or an
# FQDN ("ks-vc01", "app01.corp.local") is then checked from Operations/NSX/logs questions too,
# despite _NOT_VM_NAME (QA2 on #43). Learnt from answers only; no lookup of its own.
_KNOWN_VMS: Dict[str, float] = {}
KNOWN_VM_TTL = 600.0


def remember_vm(name: str) -> None:
    if name:
        _KNOWN_VMS[name.lower()] = time.time()
        if len(_KNOWN_VMS) > 500:                 # a bound, not a policy: oldest out
            for old in sorted(_KNOWN_VMS, key=_KNOWN_VMS.get)[:100]:
                _KNOWN_VMS.pop(old, None)


def known_vm(name: str) -> bool:
    at = _KNOWN_VMS.get((name or "").lower())
    return at is not None and time.time() - at <= KNOWN_VM_TTL


def vm_picture_sentence(request: str, name: str) -> str:
    """The sentence vCenter is asked for the picture. It reads "어느 세그먼트에 붙어 있어?" as one and "… 이 붙은 세그먼트" not: with the user's words
    the probe said "not_a_vm" of a VM that is there, and NSX's "no such segment" stood (159, 12-29)."""
    return f"{name} 은 어느 세그먼트에 붙어 있어?" if _VM_ITS_SEGMENT.search(request or "") else request


def vm_topology_name(request: str, args: Dict[str, Any], exclude: bool = True) -> str:
    """The name to ask vcenter_query about first, when the sentence is a named object's picture,
    relationships or network path -- a VM's own topology if the name is a VM -- else "".

    "ks-translate 와 연관된 개체와 topology 보여줘" reached no answer that draws the VM: the agent
    drew its own chart with placeholder boxes (159, 2026-10-21). Only vCenter knows whether a name
    is a VM, so it is asked first; anything else continues to the route it had (Operations'
    relationship chart, NSX's picture, the chosen tool).
    """
    text = request or ""
    name = (_target_name(args).strip()
            or _sentence_name(text) or object_name(text))
    # "네트워크 경로" is the path a VM's traffic takes, not a how-to's "경로" (where a file is).
    if not name or is_how_to(re.sub(r"(?:네트워크|network)\s*경로", " ", text, flags=re.I)):
        return ""
    if _VM_ITS_SEGMENT.search(text):
        # "sc-fill01이 붙은 세그먼트": the particle written on the name was read as its last letter, and no VM is called that.
        name = re.sub(r"(?<=[A-Za-z0-9])(?:이|가)$", "", name)
    bare = _without_names(text, name)
    if _TOPOLOGY_NOT.search(bare) or _VM_NOT.search(bare):
        return ""
    # `exclude` False: the sentence came to vcenter_query, where the check is a cheap name lookup
    # and vCenter decides -- a VM may well be called "ks-vc01" or "app01.corp.local" (QA2 on #43).
    if exclude and _NOT_VM_NAME.search(name) and not known_vm(name):
        return ""
    if _VM_ITS_SEGMENT.search(text) and len(sentence_names(text)) <= 1:
        return name
    if _VM_PATH.search(text) or _RELATION.search(text) or _DIAGRAM.search(text):
        return name
    return ""


# A cause question about one named object, answered from vCenter, Operations and Logs together
# (incident.py; 159 chat 2026-10-26: "esx11 응답없음 에러 관련 원인 분석해봐" got logs_incident's remote-syslog
# lines while vpxa had lost vCenter). The same cause-plus-fault words asks_for_cause sends to
# logs_incident, with a lost vCenter connection allowed in (it is the admin's case; asks_for_cause keeps
# it with Operations' 30-day history), and "무슨 일이야" about one object. Not, and so unchanged:
# an alert named in the sentence (Operations' alert detail and logs_incident's alert topic), Operations'
# own subjects, a fix or a document, log lines asked for by name ("esx08 알림 원인 로그 분석" is the
# logs answer the fleet chip means), a change asked about (logs' also_changes path, F4), a period
# (Operations' and logs' windows; the merged answer reads the state now), NSX and Kubernetes objects.
_INCIDENT_NOT = re.compile(
    r"알람|알림|경보|경고|alarm|alert|"
    r"백업|backup|비밀번호|password|rotation|로테이션|인증서|certificate|"
    r"cpu|메모리|memory|사용률|usage|성능|performance|용량|capacity|느려|slow|latency|지연|contention|drop|공간|부족|"
    r"해결|조치|kb\b|문서|가이드|guide|방법|절차|"
    r"로그|logs?\b|syslog|기록|이벤트|events?\b|"
    r"변경|바뀐|바뀌|바꾼|바꿨|수정|changed?\b|modif|"
    r"어제|어젯밤|지난|최근|오늘|그제|\d+\s*월|\d+\s*일(?![a-z가-힣])|\d+\s*시간|\d+\s*분|\d{1,2}:\d{2}|yesterday|last\s|ago\b|today|"
    r"비교|compare|심각|critical|"
    # Faults with a topic of their own, which logs_incident's patterns and advice answer better than a
    # state-plus-alerts summary: storage paths, vSAN, GPU, vMotion, HA, drivers, upgrades, logins.
    r"vsan|gpu|xid|psod|vmotion|브이모션|스냅샷|snapshot|디스크|disk|데이터\s*스토어|datastore|hba|multipath|다중\s*경로"
    r"|apd|pdl|lun|iscsi|nfs|스토리지|storage|(?<![a-z])ha(?![a-z])|fdm|drs|ntp|dns|ssh|ssl|tls|인증|login|로그인"
    r"|라이선스|licens|드라이버|driver|펌웨어|firmware|vib|업그레이드|upgrade|패치|patch|(?<![a-z])mtu(?![a-z])|vmk\d", re.I)
# The question words of a cause analysis: a fault, a lost connection, or "what happened".
_INCIDENT_ASK = re.compile(r"무슨\s*일|what\s+happened|문제|이슈|issue|problem|다운(?!로드)|(?<![a-z])down(?![a-z])", re.I)
# The fleet summary's chip "esx11.rainbow.lab 이 왜 RED 상태야?" (159, 10-26 22:00): asked of logs_incident it
# analysed the logs alone and blamed the remote-syslog lines, while vpxa being stopped -- the cause --
# shows in vCenter's connection state and Operations' alert, which only the merged analysis reads. A
# health colour asked about an ESXi host is that analysis; other objects keep Operations' own path.
_COLOUR_ASK = re.compile(r"(?<![a-z])(?:red|orange|yellow)(?![a-z])|빨간|빨강|주황|노란|노랑", re.I)
_ESX_NAME = re.compile(r"^esxi?\d[\w.-]*$", re.I)


# "<vm> 언제부터 느려졌는지 모르겠어" is Operations' slowdown answer (slowdown.py: the T±2h chart and the
# baseline comparison). On 159 (2026-10-30) the model sent it to logs_incident, then asked ops_query
# "<vm> 성능 추이" -- a rewrite that never reaches that route. A slowdown sentence with a target goes to
# ops_query unchanged, from whichever tool. Not a cause question ("느려진 원인 분석" is incident.py's),
# not a ranking ("느린 VM top 5" is Operations' own ranking, asked as written).
# A hunch is a slowdown question too (Operations' suspect.py, 2026-10-30): "db-01 에 문제가 있는 것 같아",
# "네트워크 문제로 느려진 것 같아", "데이터스토어 레이턴시 때문에 영향 간 것 같아".
# The hunch part is suspect._HUNCH's shape (QA F9): "… 보여줘" and "문제가 있어?" are not hunches (QA F1).
_SLOWDOWN = re.compile(r"느려|느림|느린|성능\s*(?:저하|이슈|문제)|응답이?\s*(?:늦|느)|slow|sluggish"
                       r"|(?:문제|이상|영향|때문|탓|원인인)[^.?!\n]{0,10}(?:같아|같은데|같습니다|같아요|같네|싶어|싶은데|느껴)"
                       r"|이상해(?:요)?|이상하다|seems?\s+(?:slow|off|wrong)|something\s+(?:is\s+)?wrong", re.I)
# Another source's question keeps its route: alerts, logs, certificates, sensors, hardware, KB (QA F1).
_SLOWDOWN_NOT = re.compile(r"원인|분석|이유|왜|cause|why|가장|제일|상위|top|순위|목록|리스트|\d+\s*(?:개|대)\b|방법|how"
                           r"|알림|알람|경보|alert|alarm|로그|(?<![a-z])logs?(?![a-z])|인증서|cert|센서|sensor|하드웨어|hardware"
                           r"|(?<![a-z])kb(?![a-z])|문서|설정|config", re.I)
# The chips of that answer, bare: "다음 변화점 보여줘" / "다음 그래프 보여줘" asked of another tool.
# Anywhere in the sentence: the model rewrites the chip with the target and a metric in front
# ("esx09 CPU 사용률 다음 변화점 보여줘", 159, 2026-10-30), and Operations decides whether one is pending.
# "ks-ops의 다음 성능 변화 시점을 찾아줘": the model's paraphrase of the chip (159, 2026-10-30 21:17).
_SLOWDOWN_NEXT = re.compile(r"(?:다음|그다음)\s*(?:성능\s*|지표\s*)?(?:변화\s*점|변화\s*시점|그래프|차트)\s*(?:을|를|은|는|도)?\s*(?:보여|그려|찾아|알려)"
                            r"|변화\s*(?:점|시점)\s*(?:더|다음)", re.I)


# What Operations' capacity path itself refuses (capacity.asks_for_runway / asks_for_headroom / asks_vm_fit,
# QA 7c5bad6 H1): expiry questions, GPU/vSAN, a host name, and the gateway's own: a datastore (vCenter's list),
# snapshots/logs/alerts (their own answers). QA on #152: "esx08 인증서 남은 기간" and "edge 남은 용량" were
# handed over and answered with the mgmt cluster's headroom.
_CAPACITY_NOT = re.compile(r"인증서|certificate|(?<![a-z])cert(?![a-z])|라이선스|라이센스|license|비밀번호|password|만료|expir"
                           r"|gpu|vsan|(?<![a-z0-9])esx\w*\d|스냅샷|snapshot|로그|(?<![a-z])logs?(?![a-z])|알림|알람|alert|alarm"
                           r"|vmotion|백업|backup|공간|(?<![a-z])space(?![a-z])", re.I)   # "왜 공간이 부족해?" is the datastore users' question


def asks_ops_capacity(request: str) -> bool:
    """Operations' capacity question (how much is left, for how long, how many more VMs) by Operations'
    own words (backends.ops_capacity_words), minus what it refuses and what belongs to vCenter or NSX."""
    text = request or ""
    runway, headroom, fit = ops_capacity_words()
    if not (runway or headroom or fit):
        return False
    low = text.lower()
    if (_DS_WORD.search(text) or _CAPACITY_NOT.search(text) or _NSX_WORD.search(text) or _NSX_ONLY.search(text)
            or is_how_to(text) or asks_kb_resolution(text) or _CAUSE.search(text)):
        return False
    if any(w in low for w in runway) or any(w in low for w in headroom):
        return True
    # VM fit needs the VM word, as capacity.asks_vm_fit does ("Critical 알림 몇 개 더 있어?" is not it).
    return bool(fit and fit.search(text) and re.search(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|가상머신", low))


def slowdown_route(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str]) -> bool:
    """Whether the sentence is Operations' slowdown question (or its next-chart chip) sent elsewhere."""
    # Not from nsx_query and not about NSX's objects: an edge or a gateway is no VM/host for Operations
    # ("edge-ha-01 BGP 문제 있는 것 같아", QA F5).
    if "ops_query" not in mounted_tools or source in ("ops_query", "nsx_query") or _NSX_WORD.search(request or ""):
        return False
    text = request or ""
    if _SLOWDOWN_NEXT.search(text):
        return True
    name = _target_name(args) or _sentence_name(text) or object_name(text)
    return bool(name) and bool(_SLOWDOWN.search(text)) and not _SLOWDOWN_NOT.search(_without_names(text, name))


def _merge_products(mounted_tools: Set[str]) -> Dict[str, bool]:
    """Which of the three products a merged answer (incident.py, issues.py) can read here."""
    return {"vcenter": "vcenter_query" in mounted_tools, "ops": "ops_query" in mounted_tools,
            "logs": logs_mounted(mounted_tools)}


def _merge_source_ok(source: str, mounted_tools: Set[str]) -> bool:
    """Whether a merged three-product answer may take a call from `source` here: from the query tools
    and the logs tools, never from nsx_query (NSX's objects have NSX's own alarms, which neither merge
    reads -- the "괜찮아?" verdict counts the mounted NSX's, statefine.py, and shows none), and only with two or more of vCenter, Operations and Logs mounted -- one alone is that
    product's own answer."""
    if source == "nsx_query" or source not in QUERY_TOOLS + ("logs_incident", "logs_query"):
        return False
    return sum(_merge_products(mounted_tools).values()) >= 2


def incident_target(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str],
                    any_host_name: bool = False) -> str:
    """The object a cause question is about, when the merged three-product analysis answers it; "".

    Only with two or more of the three products mounted (one alone is that product's own answer),
    from the query tools and the logs tools, never from nsx_query (NSX's objects have NSX's own
    alarms, which this analysis does not read). The name is the call's `name` or the sentence's
    one name token (digit, hyphen or dot in it); an address or an NSX object is not one.
    """
    text = request or ""
    if not _merge_source_ok(source, mounted_tools):
        return ""
    if not _CAUSE.search(text):
        return ""
    colour = bool(_COLOUR_ASK.search(text))
    fault = bool(_FAULT.search(text) or incident.CONNECTION_FAULT.search(text) or _INCIDENT_ASK.search(text))
    if not (fault or colour):
        return ""
    if _INCIDENT_NOT.search(text) or _NSX_WORD.search(text) or _VKS_WORD.search(text.lower()) or is_how_to(text):
        return ""
    name = _target_name(args).strip()
    if name and not _NAME_WORD.fullmatch(name):
        name = ""
    # The sentence's object as logs_incident finds it (object_name: a driver or a protocol word is
    # not one), and only one name in the sentence.
    name = name or (object_name(text) if _sentence_name(text) else "")
    if not name or _IPV4.fullmatch(name) or _NSX_OBJECT_NAME.search(name) or _RANK_WORD.fullmatch(name):
        return ""
    # A colour question with no fault word is the analysis only for an ESXi host name -- by its shape here, or, with
    # `any_host_name`, by Operations' objects after this returns (colourkind.py, #659 G-04).
    if colour and not fault and not _ESX_NAME.match(name) and not any_host_name:
        return ""
    return name


# The fleet's main issues, with no object named (issues.py; issue #114, 2026-10-29): "현재 VCF 인프라
# 주요 이슈를 정리해봐" reached ops_query alone (its tiered ACTIVE list). The same sentence now also reads
# the week's logs and vCenter's alarms. A period word stays in (the logs window follows it); a name,
# a product of its own (NSX, VKS), a maintenance or upgrade pre-check and a how-to keep their routes.
_ISSUES_ASK = re.compile(
    r"주요\s*이슈|이슈\s*(?:를|들을|들)?\s*(?:정리|요약)|문제\s*(?:를|들을|들)?\s*(?:정리|요약)|뭐가\s*문제|무슨\s*문제"
    r"|main\s+issues|what(?:'s| is)\s+wrong", re.I)
# "문제 있어?", "이상 있는지", "점검해줘" and the strong words alike are the summary only with no subject of their
# own: "데이터스토어 용량 문제 있어?" is the datastore list (showcase F2), "GPU 이슈 정리" the GPU's, "esx08 상태 점검"
# the host's. The fleet words ("인프라", "전체", "VCF") are not subjects.
_ISSUES_WEAK = re.compile(r"문제\s*(?:가\s*)?(?:있|없)|이상\s*(?:이\s*)?(?:있|없)|이상한\s*(?:거|것|게)\s*(?:있|없)|상태\s*점검"
                          r"|점검\s*(?:해|좀|부탁)|health\s*check"
                          # "문제되는 거 알려줘" (159 40-question run, 2026-10-29: no_match on Operations). "상태 어때?" of the
                          # same run is asks_fleet_fine's now (G-53).
                          r"|문제\s*(?:되는|될|인)\s*(?:거|것|게|건)", re.I)
# "상태 어때?" (the same 159 run). Taken as on main whatever stands beside it, less the subjects a product answers or
# would be asked about (_HOW_SUBJECT): an allow-list of the words around it (asks_fleet_fine alone, #768 G-53 as first
# written) sent every sentence with a word it did not list to no_match -- 94 of the first review's sentences, then 85 of
# 118 new ones ("인프라 상태 어떤지 보여줘", "일단 상태 어때?", reviews R780-1, R780r2-1). The admin's decision 11-22: the
# deny-list, so an unknown word is main's answer. A listed word that is not the subject can still lose it (_ESTATE_STATE
# takes the plain cases back; "DNS 바꾼 뒤 상태 어때?" with no estate word stays lost).
_ISSUES_HOW = re.compile(r"상태\s*(?:가\s*|는\s*)?(?:어때|어떤지|어떻)")
# The English words bounded as words ("PowerCLI", "syncing" are not power, sync), and "연결" not as the adjective of
# "연결된 인프라" -- the fleet's own word (review R780r3-1).
_HOW_SUBJECT = re.compile(
    r"스냅\s*샷|하드웨어|sddc\s*manager|sddc\s*매니저|tier[-\s]?[01]|(?<![a-z0-9])t[01](?![a-z0-9])"
    r"|전원|연결(?!\s*(?:된|돼|되어|되는))|복제|로드\s*밸런서|load\s*balancer|오퍼레이션|엣지|vmk|vmkernel|vmnic"
    r"|센서|온도|팬(?![가-힣])|펌웨어|드라이버|컨트롤러|동기화|수집|어댑터|에이전트|계정|업링크|템플릿|리소스\s*풀|resource\s*pool|태그"
    r"|(?<![a-z])(?:snapshot|hardware|ha|drs|ntp|dns|power|connection|replication|lb|operations|vmotion|evc|edge|bgp|vds"
    r"|tools|sensor|firmware|driver|controller|sync|collector|adapter|agent|account|uplink|nic|template|tag)s?(?![a-z])", re.I)
# "인프라 상태", "전체 상태": the state asked about is the estate's, whatever else the sentence mentions -- "vMotion 이후
# 인프라 상태 어떤지 알려줘", "하드웨어 포함해서 전체 상태 어때?", "tools 말고 인프라 상태 어때?" lost main's summary to a word
# that was a time, a criterion or the thing set aside (review R780r3-1: 42 of 73 lost sentences).
_ESTATE_STATE = re.compile(r"(?:인프라|infra(?:structure)?s?|전체|환경|시스템|system|플릿|fleet|vcf|vmware)(?:들)?(?:가|는|은|의)?\s*상태", re.I)
# "VMware 인프라 상태 괜찮아?" (QA 620-9: no_match) is "상태 어때" asked another way -- but only as a whole sentence of these
# words. Added to _ISSUES_WEAK it was filtered by _ISSUES_SUBJECT alone, a list of subjects that is always short: "스냅샷 /
# 하드웨어 / SDDC Manager / vSphere HA … 상태 괜찮아?" (46 sentences of the review corpus) became the summary's question
# back (review R761-1). So the reverse: the fleet words, the state word, the health word and asking words, nothing else.
# "상태 어때" itself was the same subject list's (_ISSUES_WEAK) and had the same hole: "스냅샷 / DRS / NTP / Tier-0 상태
# 어때?" asked which infrastructure (#768 G-53, the admin 11-21: "어때" the same way). Its health words join "괜찮…" here,
# with "좋아?"/"정상이야?" -- the neighbours "인프라 상태 좋아?", "연동된 인프라 상태 괜찮아?" were no answer at all.
# The allow-list as first written lost main's answer for the neighbours it did not list (review R780-1: 94 sentences of
# 102 went from the summary to no_match on Operations and vCenter, the 10-29 symptom again): the polite "저희", the adverbs
# ("요즘", "오늘", "혹시", "대체로"), "궁금해", the words written together ("상태어때", "인프라상태"), and the words for the
# estate a site uses ("운영 환경", "프로덕션", "사이트", "DC", "클라우드", "장비", "서버들", "vSphere 환경"). "플릿"/"Fleet" too, with
# "괜찮아" as with "어때" (the admin 11-22: asked whether it is fine, the answer is the summary -- all fine said so, or the
# main issues; #763 had left "Fleet 상태 괜찮아?" to Operations, which has no answer of its own for it).
_FINE_HEALTH = re.compile(r"괜찮[가-힣]*|어때[가-힣]*|어떤지[가-힣]*|어떻[가-힣]*|좋[가-힣]*|정상[가-힣]*")
_FINE_WORDS = re.compile(
    r"(?:인프라|infra(?:structure)?s?|환경|전체|전반|시스템|system|vmware|vcf|vsphere|데이터\s*센터|datacenter|상태"
    r"|플릿|fleet|운영|프로덕션|production|prod|사이트|site|dc|idc|클라우드|cloud|장비|서버|servers?|센터|전산실)"
    r"(?:들)?(?:가|는|은|이|의|도|들|쪽)?"
    r"|전반적(?:인|으로)?|전체적(?:인|으로)?|대체로|대략|등록된|연동된|연결된|회사|저희|요즘|요새|오늘|혹시|근데|그래서"
    r"|궁금해[가-힣]*|궁금합니다|궁금한데|말해\s*줘|말해주세요"
    r"|" + _FINE_HEALTH.pattern + r"|돼|돼요|되나요|되는지"
    r"|지금|현재|좀|우리|전부|모두|다|한번|알려\s*줘|알려주세요|봐\s*줘|봐주세요|확인해\s*줘|확인해주세요|봐",
    re.I)
_FINE_SPLIT = re.compile(r"[\s?!.,~…]+")
# The allowed words of two parts, joined before the split: "알려 줘", "데이터 센터" were split first, and the \s* in
# _FINE_WORDS never met a space (review R761r2-1).
_FINE_JOIN = re.compile(r"(알려|봐|확인해)\s+(줘|주세요)|(데이터)\s+(센터)")


def asks_fleet_fine(text: str) -> bool:
    """"상태 어때?", "VMware 인프라 상태 괜찮아?", "인프라 상태가 어떤지 확인해줘", "인프라 상태 정상이야?": how the estate is --
    every word one of _FINE_WORDS, a health word and the state word among them (review R761-1, #768 G-53)."""
    joined = _FINE_JOIN.sub(lambda m: "".join(g for g in m.groups() if g), text or "")
    # "상태어때", "인프라상태어때": the state word written together with its neighbours.
    joined = re.sub(r"(?<=[가-힣A-Za-z])(?=상태)|(?<=상태)(?=(?:가|는|은|이)?(?:어때|어떤|어떻|괜찮|좋|정상))", " ", joined)
    words = [w for w in _FINE_SPLIT.split(joined) if w]
    return (any(_FINE_HEALTH.fullmatch(w) for w in words) and any(w.startswith("상태") for w in words)
            and all(_FINE_WORDS.fullmatch(w) for w in words))
_ISSUES_FLEET = re.compile(r"인프라|infra|전체|전반|환경|플릿|fleet|vcf|시스템|system|데이터\s*센터|datacenter", re.I)
_ISSUES_SUBJECT = re.compile(
    r"데이터\s*스토어|datastore|용량|capacity|cpu|메모리|memory|네트워크|network|스토리지|storage|디스크|disk|가상\s*머신"
    r"|호스트|host|esxi|클러스터|cluster|스위치|switch|gpu|성능|performance|사용률|usage|알림|알람|alert|alarm|로그|log|인증서|비밀번호"
    r"|password|서비스|service|노드|node|파드|pod|도메인|domain|워크로드|workload|mgmt|관리\s*도메인|포트|port|방화벽|firewall"
    r"|세그먼트|segment|백업|backup|라이선스|licens|(?<![a-z])vm(?![a-z])", re.I)
_ISSUES_ALERT_WORD = _ALERT_PLAIN
_ISSUES_WITH_ALERTS = re.compile(
    r"이슈\s*(?:와|과|및|랑|하고|,|·|/)\s*알[림람]|알[림람]\s*(?:와|과|및|이랑|하고|,|·|/)\s*(?:주요\s*)?이슈"
    r"|issues?\s*(?:and|&|,|/)\s*alerts?|alerts?\s*(?:and|&|,|/)\s*issues?", re.I)
# A compatibility question ("vcf 호환성 문제 있어?") is Operations' version table checked against the BOM (#439): the
# summary took it on 159 (11-10) because "문제 있어" is a summary word and "호환성" was no subject.
_ISSUES_NOT = re.compile(r"사전\s*점검|유지\s*보수|maintenance|업그레이드|upgrade|패치|patch|백업|backup|인증서|certificate"
                         r"|라이선스|licens|vsan|supervisor|vks|kubernetes|쿠버네티스|파드|vcenter|nsx|avi"
                         r"|호환|compatib|interop|상호\s*운용|(?<![a-z])bom(?![a-z])", re.I)


def _estate_state(text: str) -> bool:
    """The sentence says the estate's state ("인프라 상태", "전체 상태") -- and the estate word is not the measure of a
    product's subject right before it: "스냅샷 전체 상태 어때?" is every snapshot, "HA 시스템 상태" the HA system
    (A's review A780-1: 16 of 18 such sentences went back to the question G-53 set out to remove)."""
    for found in _ESTATE_STATE.finditer(text):
        before = re.sub(r"(?:의)?\s*$", "", text[:found.start()])
        tail = _HOW_SUBJECT.search(before[-24:])
        if tail is None or before[-24:][tail.end():].strip():
            return True
    return False

def asks_for_issues(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str]) -> bool:
    """Whether the sentence is the fleet's main-issues summary (issues.py): from the query tools and
    the logs tools (not nsx_query), with two or more of Operations, Logs and vCenter mounted, no
    object named, and none of the subjects that have a route of their own."""
    text = request or ""
    if not _merge_source_ok(source, mounted_tools):
        return False
    listed = _ISSUES_ASK.search(text) or _ISSUES_WEAK.search(text) or asks_fleet_fine(text)
    if not (listed or _ISSUES_HOW.search(text)):
        return False
    # A subject of its own ("GPU 이슈 정리", "워크로드 도메인 이슈 정리") is that subject's question, whichever
    # words ask it (QA F2); the fleet words are not subjects.
    # The model rewrote the showcase sentence as "주요 이슈와 알람을 정리해줘" (11-02 rehearsal): an alert word
    # coordinated with the issues ("이슈와 알람", "알림 및 이슈") lists what to summarise -- the summary's own
    # first section -- and is not a subject of its own. An alert word that is the subject ("warning 알림
    # 이슈 정리", "어제 알람 주요 이슈", "알림 심각도별 문제 정리") keeps Operations' alert answer (QA F1).
    subject_text = _ISSUES_FLEET.sub(" ", text)
    if _ISSUES_ASK.search(text) and _ISSUES_WITH_ALERTS.search(text):
        subject_text = _ISSUES_ALERT_WORD.sub(" ", subject_text)
    if _ISSUES_SUBJECT.search(subject_text) or (not listed and not _estate_state(text) and _HOW_SUBJECT.search(subject_text)):
        return False
    return _issues_unnamed(text, args)


def _issues_unnamed(text: str, args: Dict[str, Any]) -> bool:
    """The summary's last tests, the same for asks_what_state: no route of its own, no name."""
    if _ISSUES_NOT.search(text) or _NSX_WORD.search(text) or is_how_to(text) or asks_for_rest(text):
        return False
    if _target_name(args).strip() or _sentence_name(text) or _IPV4.search(text):
        return False
    return True


# "vMotion 이후 상태 어때?" (#768 G-67): the product word is a time, a condition or the thing set aside, and the state asked
# about is no one's in particular. Only these shapes are asked back (the admin's decision on review R783-2..4): the
# product word, then one of these marks, then "(이제|지금) 상태 어때/어떤지/어떻…" ending the sentence. Every other shape --
# the product word beside "상태" ("스냅샷상태", "vmk0 상태"), a noun between them ("HA 구성 상태", "업링크 이중화 상태"), no
# mark at all -- is the product's sentence as on d034fa3: a rule over what is not the subject asked back sentences the
# product answered (17 of 61 in the review's corpus B).
_STATE_MARK = (
    r"(?:(?<=\s)|(?<=^)|(?<=[a-z0-9]))(?:이후|이전)(?:에|로|부터)?"              # "vMotion 이후", "vMotion이후"
    r"|(?:(?<=\s)|(?<=^))(?:후|뒤|다음|전)(?:에|로|부터)?(?=\s)"               # "교체 후", "끝난 뒤로", "바꾼 다음에"
    r"|(?:(?<=\s)|(?<=^))(?:동안|중에|부터)(?=\s)"
    r"|[가-힣]*고\s*(?:나서|난\s*(?:뒤|후|다음))"                              # "켜고 나서", "올리고 난 뒤"
    r"|[가-힣]*(?:하|되|나|치|리|우|추|꾸|켜|끄|풀|붙|내|해)고(?=\s)"           # "동기화 끝나고", "스냅샷 지우고"
    r"|[가-힣]+는데(?=\s)"                                                     # "끝났는데", "뺐는데", "풀었는데"
    r"|(?:(?<=\s)|(?<=^))(?:바꾼|바뀐|교체한|변경한|적용한)(?=\s)"
    r"|(?:(?<=\s)|(?<=^))(?:말고|빼고|제외하고|제외하면|없이|아니고)(?=\s)"     # set aside
    r"|(?:(?<=\s)|(?<=^))(?:기준(?:으로|에서)?|때문에|덕분에)(?=\s)"
    r"|(?:(?<=\s)|(?<=^))(?:으로|로|에서)\s*보면(?=\s)"
    r"|(?<=[가-힣])(?:으로|로|에서)\s+보면(?=\s)")
_STATE_ASKED = re.compile(
    r"^(?P<before>.*?)(?:" + _STATE_MARK + r")\s*(?:이제|지금|요즘|현재)?\s*상태\s*(?:가|는)?\s*(?:어때|어떤지|어떻)[가-힣]*"
    r"(?:\s+(?:알려\s*줘|알려\s*주세요|봐\s*줘|봐\s*주세요|확인해\s*줘|확인해\s*주세요|말해\s*줘|궁금해[가-힣]*|돼|돼요|되나요|되는지"
    r"|되었어|됐어|될까))*[\s?!.~]*$", re.I)
# The questions of their own the sentence may carry ("vMotion 이후 esx11 느려진 뒤 상태 어때?"): a cause, a slowdown, a
# colour, a drop, capacity -- the rungs' sentences, never asked back.
_STATE_OTHER_ASK = re.compile(r"원인|왜|느려|느린|느림|지연|latency|색깔|(?<![a-z])(?:red|yellow|green)(?![a-z])|빨간|노란|패킷"
                              r"|드롭|(?<![a-z])drops?(?![a-z])|용량|버틸|여유|capacity|성능|사용률", re.I)


def asks_what_state(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str]) -> bool:
    """Whether "상태 어때" is asked back -- the state of what? (statefine.py, #768 G-67, the admin 11-22): a product word
    (_HOW_SUBJECT) as a time, a condition or the thing set aside (_STATE_ASKED), with nothing else that says whose
    state -- no estate word, no subject of the summary's list, no name, no other question. Asked before the rungs, so
    ops_query, vcenter_query and logs_query give the same answer (review R783-4)."""
    text = " ".join((request or "").split())
    if not (statefine.ask_enabled() and issues.enabled()) or not _merge_source_ok(source, mounted_tools):
        return False
    if _ISSUES_ASK.search(text) or _ISSUES_WEAK.search(text) or asks_fleet_fine(text):
        return False
    shape = _STATE_ASKED.match(text)
    if shape is None or not _HOW_SUBJECT.search(shape.group("before")):
        return False
    # An estate word says whose state ("vMotion 이후 인프라 상태") -- d034fa3's judgement (_ESTATE_STATE) answers it.
    if _ISSUES_FLEET.search(text) or _estate_state(text) or _ISSUES_SUBJECT.search(text):
        return False
    if _STATE_OTHER_ASK.search(text):
        return False
    return _issues_unnamed(text, args)


# "ks-vcs7 인프라 상태 괜찮아?": the name is an infrastructure's only with the estate's word beside it. "ks-vcs7 상태 괜찮아?" may
# be a VM's (the vCenter appliance is one) and stays as on d034fa3.
_FINE_NAMED_BY = re.compile(r"\s*(?:의\s*)?(?:인프라|환경|infra(?:structure)?(?![a-z]))", re.I)


def fine_pick(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str]):
    """(the infrastructure, the sentence without its name) when a "괜찮아?" sentence (statefine.asks_fine) names one
    registered infrastructure with "인프라/환경" right after the name -- "ks-vcs7 인프라 상태 괜찮아?" (review R783-9:
    no_match) -- else None. The summary of that one with the verdict first answers it (statefine.answer)."""
    text = " ".join((request or "").split())
    if not (statefine.fine_enabled() and issues.enabled() and infra.enabled() and "vcenter_query" in mounted_tools):
        return None
    if not statefine._YES_NO.search(text):
        return None
    estate = infra.infras(infra._no_call)
    hits, label = infra.named(text, estate)
    if len(hits) != 1 or issues.set_aside(text, _target_name(args), estate) is not None:
        return None
    given = _target_name(args).strip().lower()
    if given and given not in infra._labels(hits[0]):
        return None
    from .fleet import _bare_label_rx, _target_label_rx
    bare = _bare_label_rx(label).search(text)
    if bare is None or not _FINE_NAMED_BY.match(text, bare.end()):
        return None
    rest = " ".join(_target_label_rx(label).sub(" ", text, count=1).split())
    if not (statefine.asks_fine(rest) and asks_for_issues(source, rest, {}, mounted_tools)):
        return None
    return hits[0], rest


def issues_pick(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str]):
    """(the infrastructure, the sentence without its name) when the sentence is the main-issues summary of one
    registered infrastructure -- the chip the summary's question leaves, "ks-vcs7 주요 이슈 정리해줘" -- else None.

    asks_for_issues refuses any name; with two or more infrastructures registered an infrastructure's name is what the
    summary asks for (issues.ask_back). Only for the words that are the summary whatever stands beside them
    (_ISSUES_ASK): "ks-vcs7 상태 어때", "ks-vcs7 문제 있어?" stay that vCenter's own questions.
    (None, the sentence without the names) when a name is set aside (issues.set_aside): the summary asks back."""
    # The words first: this is asked of every call, and the registered infrastructures are read only for a sentence
    # that could be the summary.
    if not _ISSUES_ASK.search(request or ""):
        return fine_pick(source, request, args, mounted_tools)
    if not (issues.enabled() and issues.ask_enabled() and infra.enabled() and "vcenter_query" in mounted_tools):
        return None
    # A name set aside ("ks-sddc9-mgr 환경 말고 다른 인프라 주요 이슈", "ks-vcs7 말고 ks-vcs8 …"): the summary still, and its
    # question back -- issues.answer finds no pick in it (named_pick, family_pick). (None, the rest) keeps the route
    # fixed past the legacy gate as a pick does (_issues_only): "ks-vcs7 말고 ks-vcs8" was the vCenter-tools-only
    # reply of both on Operations and query_failed on vCenter (#768 G-63).
    if issues.choice_to_make():
        rest = issues.set_aside(request or "", _target_name(args))
        if rest is not None:
            return (None, rest) if asks_for_issues(source, rest, {}, mounted_tools) else None
    found = issues.named_pick(request or "", _target_name(args))
    if found is None or not asks_for_issues(source, found[1], {}, mounted_tools):
        return None
    return found


# The admin's own sentence (2026-11-17) is two clauses: "현재 발생 중인 주요 장애 또는 이슈를 요약해서 보여주고, 가장 시급하게
# 조치 취해야 하는 알람에 대한 조치 방안 상세하게 정리해봐." The second clause's "알람" read as the subject of the whole sentence,
# so asks_for_issues refused it and Operations answered its improvement list for the VCF without saying whose (review
# R718-3). The clauses are judged one by one instead of loosening the subject rule: "가장 시급한 알람 조치 방안 알려줘" alone
# is still Operations' question.
# Where one clause ends: punctuation, or a connective ending ("보여주고", "정리하고", "요약해서 보여주며") before a blank.
# A noun that ends the same way ("경고 알람") only makes more pieces, and every piece must pass a rule below.
_CLAUSE_END = re.compile(r"[,;.?!\n]+|(?<=[가-힣]고)\s+|(?<=[가-힣]며)\s+|\s+(?:그리고|and|then)\s+", re.I)
# The follow-up clause, word by word: every word must be one of these, and one of each of the first three kinds must
# be there. The reverse of a list of other answers' words (infra.py's lesson, QA 605-1..20): a name, a severity, "KB",
# "차트", a product -- any word not known here -- leaves the sentence where it was.
_ACT_RANK = re.compile(r"가장|제일|최우선\w*|우선\w*|먼저|시급\w*|긴급\w*|급한|급하게", re.I)
_ACT_ALERT = re.compile(r"(?:알림|알람|alerts?|alarms?)들?", re.I)
_ACT_FIX = re.compile(r"(?:해결|조치|대응)(?:방안|방법|법|책|해\w*|하\w*|할\w*)?", re.I)
_ACT_FILL = re.compile(r"방안|방법|대책|취해야|취할|해야|하는|할|필요한|대한|대해|대해서|관한|관해|상세\w*|자세\w*|구체\w*"
                       r"|정리\w*|요약\w*|알려\w*|보여\w*|설명\w*|제시\w*|해|줘|주세요|것|건|하나|한|좀|그|또|함께|같이|그리고|중|현재|지금")
_ACT_PARTICLE = re.compile(r"(?:에서|으로|은|는|이|가|을|를|에|의|도|로|과|와|만)$")


def _urgent_alert_action(clause: str) -> bool:
    """Whether a clause only asks what to do about the most urgent alarm -- what the summary's lead chips open
    (lead_chips, #412): a rank word, an alert word and a fix word, and no word besides the ones that ask."""
    seen = set()
    for word in re.findall(r"[0-9A-Za-z가-힣]+", clause or ""):
        stem = _ACT_PARTICLE.sub("", word) or word
        kind = next((k for k, rx in (("rank", _ACT_RANK), ("alert", _ACT_ALERT), ("fix", _ACT_FIX), ("fill", _ACT_FILL))
                     if rx.fullmatch(word) or rx.fullmatch(stem)), None)
        if kind is None:
            return False
        seen.add(kind)
    return {"rank", "alert", "fix"} <= seen


def issues_with_action(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str]) -> bool:
    """Whether the sentence is the main-issues summary followed by "and what to do about the most urgent alarm" --
    only where the summary asks which infrastructure first (two or more registered, BRCM_ISSUES_ASK on).

    One clause must be the summary by itself, by its strong words (asks_for_issues, _ISSUES_ASK), and every other
    clause the action follow-up (_urgent_alert_action). With one infrastructure or the switch off the sentence is not
    taken: it answers as it did (Operations' own list)."""
    text = request or ""
    # The words first, as issues_pick: this is asked of every call.
    if not (_ISSUES_ASK.search(text) and _ISSUES_ALERT_WORD.search(text)) or _target_name(args).strip():
        return False
    if issues.SET_ASIDE.search(text):
        return False                    # "주요 이슈 말고 …", "주요 이슈는 됐고 …": the summary is what is not asked
    if not (issues.enabled() and issues.ask_enabled() and infra.enabled() and "vcenter_query" in mounted_tools):
        return False
    if asks_for_issues(source, text, args, mounted_tools):
        return False                    # one clause already: the rung takes it as it always did
    clauses = [c.strip() for c in _CLAUSE_END.split(text) if c and c.strip()]
    if len(clauses) < 2:
        return False
    summary = [c for c in clauses if _ISSUES_ASK.search(c) and asks_for_issues(source, c, {}, mounted_tools)]
    others = [c for c in clauses if c not in summary]
    if not summary or not others or not all(_urgent_alert_action(c) for c in others):
        return False
    return issues.choice_to_make()


# The rungs of pre_route. Each takes the call as one _Call -- most read three or four of its eight fields, and as
# eight positional arguments a field added or swapped had to be followed through every rung by hand, with nothing
# failing when one was missed (BACKLOG #67) -- and answers one of three ways:
#   None       this rung does not apply; the next one is asked
#   []         stop: the tool the model chose answers (a route found "nothing to move")
#   [(target, why), ...]   the routes, in the order to try
# _RUNGS holds them in the order the inline code had; the order IS the decision (QA-dated rungs
# depend on the ones before them), so a new rung goes where its words demand, not at the end.
# Every rung's docstring is the comment the inline code carried, with its QA date.
Route = List[Tuple[str, str]]


class _Call(NamedTuple):
    """One call as the rungs see it: the tool asked, the sentence (never None), its arguments, the
    product that answered last, the mounted tools, the KBs the last logs answer named, and the target
    the model named -- `name`, or `object_name` that some tools take instead -- as sent and as a flag."""
    source: str
    request: str
    args: Dict[str, Any]
    last_product: Optional[str]
    mounted_tools: Set[str]
    last_kb: Optional[List[Dict[str, Any]]]
    target_name: str
    named: bool


Rung = Callable[[_Call], Optional[Route]]


def _alarm_symptom(source: str, request: str) -> bool:
    """An alarm NAME told as a symptom, asked of a tool that is not the documents' (#393): read by two rungs --
    the alert-list rung must not take "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" asked of logs_query as a list, and the
    KB how-to rung sends it to the product's documents (KB_SYMPTOM). One definition, in the product."""
    return bool(source in ("ops_query", "logs_incident", "logs_query") and _ALERT_ANY.search(request)
                and backends.vcenter_alert_symptom(request))


def _paging(c: _Call) -> Optional[Route]:
    """A continuation answers alone: the paging route is the whole answer, and a bare "나머지 보여줘" has
    none of the words the rungs below look for (pinned by test_a_paging_sentence_routes_alone, 11-09)."""
    if asks_for_rest(c.request):
        if c.named:
            # Sent to the product that answered last -- with nothing answered yet, the product of the
            # tool asked ("esx08 다음 10줄" asked of logs_query pages Logs' view, QA L1) -- without the name.
            product = c.last_product or product_of(c.source)
            target = f"{product}_query"
            if target in c.mounted_tools or (target == "logs_query" and logs_mounted(c.mounted_tools)):
                return [(target, PAGING_UNNAMED)]
        # "나머지 보여줘" goes to the product that answered last. `name` only: an object_name whose
        # target is not mounted still pages here (the shape before the two blocks were one).
        if not c.args.get("name") and c.last_product:
            target = f"{c.last_product}_query"
            if c.last_product != product_of(c.source) and target in c.mounted_tools:
                return [(target, "paging")]
    return None


# "KB 문서 몇 개야?" is about the documents held, not the remedy of the answer before it: vCenter keeps it from its own follow-up, and right after an NSX
# document it was sent to NSX for that document's next page (159, 12-29). The whole sentence, no "관련" and no subject.
_COUNTS_DOCUMENTS = re.compile(r"\s*(?:(?:지금|현재|총|전체|이\s*서버(?:가|에|의)?|가진|가지고\s*있는|보유한|있는)\s*)*(?:(?:broadcom\s*)?kb\s*(?:문서|자료)?|문서|매뉴얼|자료)\s*(?:들)?\s*(?:은|는|이|가)?\s*(?:총|전부|모두|다)?\s*"
                               r"(?:몇\s*(?:개|편|건)|개수|수)\s*(?:(?:나|이나)?\s*(?:야|예요|이야|인가요?|있어요?|있나요?|돼요?|되나요?|가지고\s*있어요?))?(?:\s*(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?.!~]*\s*", re.I)


def _solution(c: _Call) -> Optional[Route]:
    """"해결 방법" about the answer before it goes to the product that gave that answer -- what the products' hand-off
    records did before the gateway turned them off for its own products (backends.product_handoff_env, #669).
    vCenter and NSX only: they keep the last question to find its remedy; a Logs answer's follow-up is _kb_followup's."""
    if c.args.get("name") or c.last_product not in ("vcenter", "nsx") or c.last_product == product_of(c.source):
        return None
    target = f"{c.last_product}_query"
    if target in c.mounted_tools and backends.asks_for_solution(c.request) and not _COUNTS_DOCUMENTS.fullmatch(c.request):
        return [(target, "follow-up")]
    return None


# The traffic between two VMs is Operations for Networks' when the user names it, and without the name when ni_query was called and the record is
# plainly asked for (admin 12-24, _asks_the_record; it was only by name from 12-01). Whether they can talk, the rules, and a plain "X 와 Y 통신" stay
# nsx_query. #417 is from before that server was here, and took "NI web-01 통신 db-01 빼고" to the rules that cover both.
_NI_NAMED = re.compile(r"Operations\s*for\s*Networks|Network\s*Insight|(?<![\w-])NI(?![A-Za-z0-9-])|vRNI|네트워크\s*인사이트", re.I)
_TRAFFIC_SAID = re.compile(r"통신|트래픽|흐름|플로우|(?<![a-z])(?:flows?|traffic)(?![a-z])", re.I)
# Whether they CAN talk, and what is wrong when they do not, is the rules' to answer: "통신 돼?", "막혔어?", "통신 오류".
_NOT_ITS_RECORD = re.compile(
    # 막히다 / 막다 in any ending (막혔·막힌·막는·막아), not 마지막
    r"허용|차단|(?<!마지)(?:막[가-힣]|막\s|막$)|거부|거절|방화벽|규칙|룰(?!렛)|정책|왜|이유|원인|문제|오류|에러|장애|이상|점검|진단|불가|가능|못\s*[하해]|안\s*[돼되됨된]|않|끊|실패|드롭|드랍"
    r"|(?:통신|트래픽|연결)\s*(?:이|은|는|도)?\s*(?:잘\s*)?(?:돼|되(?:나|니|는|고\s*있|어|요|지)|됩|될|됨)"
    r"|(?<![a-z])(?:dfw|acls?|allow|permit|den(?:y|ied|ies)|block|drop|reject|firewall|rules?|polic|why|fail|error|problem|issue|reachable|can(?:no|'?)t|can(?=\s))", re.I)


# Without NI named (admin 12-24, changing 12-01) the record has to be asked for plainly: a time, something left out, the most, the amount,
# which ports. "web-01 과 db-01 통신" alone is as well about the rules and stays theirs.
_RECORD_TIME = re.compile(
    r"(?:최근|지난|이번|저번)\s*(?:\d{1,3}\s*)?(?:분|시간|주일|주말|주|일|개월|달)|(?<![\w.\-])\d{1,3}\s*(?:분|시간|주일|주|일|개월|달)|오늘|어제|그제|그저께|하루|이틀|사흘|일주일"
    r"|(?<![a-z])(?:(?:last|past|this)\s+(?:\d{1,3}\s+)?(?:minutes?|hours?|days?|weeks?|months?)|today|yesterday)(?![a-z])", re.I)
_RECORD_MARK = re.compile(
    r"(?:빼|제외|말)(?:고|하고|한)|가장|많이|많은|제일|상위|트래픽|통신량|전송량|기록|내역|이력|(?:어느|어떤|무슨|몇\s*번)\s*포트|포트\s*(?:목록|별)"
    r"|(?<![a-z])(?:traffic|flows?|except|excluding|without|most|top|history|(?:which|what)\s+ports?)(?![a-z])", re.I)
# Allow-list (docs/KOREAN-PHRASING-CHECKLIST.md rule 1): one word outside it ("열어줘", "보안 그룹", "설정") and the sentence stays with the rules.
_RECORD_WORD = re.compile(
    r"(?:VM|서버|가상|머신|가상머신|호스트|둘|두|대|사이|간|서로|통신|통신한|통신하는|통신했던|트래픽|통신량|전송량|흐름|플로우|기록|내역|이력|포트|번|어느|어떤|무슨|몇|목록|리스트|별|상위|순위|순|가장|많이|많은|제일|주고받은|오간|빼고|제외|제외하고|제외한|말고|중|중에|동안|얼마나"
    r"|얼마|총|전체|모든|지금|현재|언제|마지막|뭐|있어|있나|있었어|했어|했나|했는지|해|하나|한|거|것|건|좀|다시|보여|보여줘|보여주세요|알려|알려줘|알려주세요|확인|확인해|확인해줘|조회|조회해|조회해줘|요약|정리|줘|해줘|봐줘)"
    r"(?:에서|에는|에|의|은|는|이|가|을|를|도|만|으로|로|부터|까지|별로|야|이야|인지|과|와|이랑|랑|하고)?|에서|에게|에|의|은|는|이|가|을|를|과|와|이랑|랑|하고|으로|로|부터|까지|동안|간|만|도"
    r"|vms?|traffic|flows?|show|me|list|the|of|between|and|from|to|with|on|in|for|over|during|since|except|excluding|without|most|top|history|which|what|how|much|many|ports?|talk(?:ed)?|please", re.I)
# A letter in it, or an address: "24" of "최근 24시간" was a name, and the time was gone.
_RECORD_NAME = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"
                          r"|(?<![A-Za-z0-9_.\-])(?=[A-Za-z0-9_.]*[\d\-_])(?=[0-9_.\-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9_.\-]*[A-Za-z0-9](?![A-Za-z0-9_\-])")


def _asks_the_record(request: str) -> bool:
    words = _RECORD_NAME.sub(" , ", request)               # a digit of a name is no time
    if not (_RECORD_TIME.search(words) or _RECORD_MARK.search(words)):
        return False
    return all(_RECORD_WORD.fullmatch(w) or w.isdigit() for w in re.findall(r"[가-힣]+|[A-Za-z]+|\d+", _RECORD_TIME.sub(" ", words)))


def _ni_traffic(request: str) -> bool:
    """Is a sentence sent to ni_query about the traffic that was, and not about whether it may or can pass?"""
    return bool(_TRAFFIC_SAID.search(request) and not _NOT_ITS_RECORD.search(request) and (_NI_NAMED.search(request) or _asks_the_record(request)))


def _vm_pair(c: _Call) -> Optional[Route]:
    """"sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐" (159, 2026-11-10, #417): asked of vcenter_query
    the answer was one VM's alarms and a menu of policy names; asked of logs_incident, that VM's logs. NSX's own
    route (dfw_between, the rules that cover both VMs) is the first layer of the connectivity check
    (docs/CONNECTIVITY-20261109.md, L2), so the sentence goes there from any other tool. NSX decides what
    the sentence is (backends.nsx_asks_vm_pair = routes.match_route, one definition); a cause analysis of ONE
    named object does not match it and keeps the incident route below."""
    if c.source == "ni_query" and _ni_traffic(c.request):
        return None
    if c.source != "nsx_query" and "nsx_query" in c.mounted_tools and backends.nsx_asks_vm_pair(c.request):
        return [("nsx_query", VM_PAIR)]
    return None


# "web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상이야 원인 알려줘" (#1195): NSX takes "게이트웨이는 정상인데" for the clue it is, and "정상이야" for a question about the gateway
# ("정상이야?"), so the sentence went to a KB. With the cause asked right behind it, it is a statement, and is said to NSX in the ending that it reads. The whole
# sentence only: two names, that they cannot talk, the gateway, and the ask for the cause.
_NAME_OF_TWO = r"(?!(?:gw|g/w|gateway)(?![\w.-]))[A-Za-z][\w.-]*[A-Za-z0-9]"
_PAIR_CLUE = re.compile(
    rf"\s*{_NAME_OF_TWO}\s*(?:vm\s*)?(?:이랑|랑|과|와|하고)\s*{_NAME_OF_TWO}\s*(?:vm\s*)?(?:이|가|은|는|의|끼리|간|사이)?\s*(?:통신|핑|ping)\s*(?:이|가|은|는)?\s*"
    r"(?:불가(?:능)?(?:한|인)?데|안\s*(?:되는데|돼는데|됨|돼))\s*,?\s*(?:게이트웨이|gateway|g/w|gw)\s*(?:는|은|쪽은)?\s*정상(?P<said>이야|이에요|입니다)\s*[.,]?\s*"
    r"(?:원인|이유)\s*(?:을|를|이|가)?\s*(?:좀\s*)?(?:(?:알려|찾아|분석해|파악해|확인해)\s*(?:줘요?|주세요|봐)|뭐(?:야|예요|지)|분석|파악)\s*[?.!~]*\s*", re.I)


def pair_clue_said(request: str) -> str:
    m = _PAIR_CLUE.fullmatch(request) if request and len(request) <= 200 else None      # a long run of spaces took seconds
    said = f"{request[:m.start('said')]}인데{request[m.end('said'):]}" if m else ""
    return said if said and backends.nsx_asks_vm_pair(said) and not backends.nsx_asks_vm_pair(request) else ""


# The sentence says it is about a load-balanced service: an address alone may be a VM's or a host's ("10.0.0.5 연결 안 돼"),
# which is not Avi's to answer. "로드 밸런서" alone is not here: NSX's own LB has its route (review R931-1).
_AVI_SAID = re.compile(r"nsx[-\s]?alb|nsx\s*advanced\s*load\s*balancer|avi\s*lb|(?<![a-z])(?:vips?|avi|alb)(?![a-z])|"
                       r"(?<![a-z])vs(?![a-z.])|가상\s*서비스|virtual\s*services?", re.I)
# Allow-list (docs/KOREAN-PHRASING-CHECKLIST.md rule 1): the sentence is taken only when every word left, once the service
# words and the target (an address, a name with a VS/VIP part) are taken out, is a known word -- a trouble word, an ending, a
# request ("알려줘", "부탁드려요"), a port -- after its particle (a word's end only). Anything else -- a product (NSX
# Manager, T0, Supervisor, vCenter), a log, a document, a metric, "말고", a second name, "vs" between two names -- leaves the
# sentence where it went (review R931-1 P1-1, P2-1). Wide on endings (R931-2 P1-A): Avi's "no such service" sends the call
# back to the tool the model chose, so a wider net costs one Avi call, never an answer.
_AVI_PRODUCT = re.compile(r"(?:vmware\s*)?(?:avi|nsx[-\s]?alb)\s*(?:로드\s*밸런서|load\s*balancer)", re.I)
_AVI_TARGET = (
    re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])"),
    re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9_.-]*[-_.](?:vs|vip)(?:\d+)?(?:[-_.][A-Za-z0-9]+)*(?![A-Za-z0-9_.-])"
               r"|(?<![A-Za-z0-9_.-])(?:vs|vip)[-_.][A-Za-z0-9_.-]+(?![A-Za-z0-9_.-])", re.I),
)
_AVI_PARTICLE = re.compile(r"(?:으로|에서|에게|이랑|랑|이나|이|가|은|는|을|를|의|에|로|도|만)$")
_AVI_KNOWN = re.compile(
    r"(?:접속|연결|통신|점검|진단|원인|이유|왜|불가|실패|실패했어|실패해|실패함|끊김|끊겼어|끊겼|끊겨|끊어짐|끊긴|문제|오류|에러|장애|"
    r"확인|체크|안|못|안돼|안돼요|안됨|안되요|안되는|안되네|안되고|돼|돼요|됨|되|되는|되요|됩니다|되나요|되네요|되고|돼서|되서|"
    r"되는지|되는데|되는데요|돼요|되나|되네|있어|있어요|있나|있나요|있는지|줘|줘요|해봐|해볼래|할래|하는데|"
    r"알려|알려줘|알려줘요|알려주세요|알려줄래|보여|보여줘|보여주세요|부탁|부탁해|부탁해요|부탁드려요|부탁드립니다|해|해줘|해요|해주세요|"
    r"확인해|확인해줘|확인해주세요|확인해봐|봐|봐줘|봐주세요|주세요|좀|지금|갑자기|계속|자꾸|요|"
    r"https?|포트|port|\d{1,5}번?|"
    r"unreachable|reachable|connect(?:s|ed|ion|ivity)?|reach|check|troubleshoot|why|can'?t|cannot|not|don'?t|doesn'?t|does|do|"
    r"to|the|is|are|my|our|i|we|users?|clients?|from|on|please|failing|fails?|failed|down)", re.I)


def _known_word(word: str) -> bool:
    """The word is known words glued together ("점검해줘" = 점검 + 해줘, "접속안돼" = 접속 + 안돼, R931-3 P2-1 / P3-2), a
    particle at its end allowed; "해결방법" is not ("결" and "방법" are no known words)."""
    for w in dict.fromkeys([word, _AVI_PARTICLE.sub("", word)]):
        if not w:
            return True              # a particle standing alone ("10.0.0.10 으로")
        ok = [True] + [False] * len(w)
        for i in range(1, len(w) + 1):
            ok[i] = any(ok[j] and _AVI_KNOWN.fullmatch(w[j:i]) for j in range(max(0, i - 12), i))
        if ok[-1]:
            return True
    return False


def avi_service_sentence(request: str) -> bool:
    # Two addresses ("10.0.0.10 vs 10.0.0.11", "10.0.0.10, 10.0.0.99") ask of two services; Avi's check reads one (R931-3 P3-3).
    if len(_AVI_TARGET[0].findall(request or "")) > 1:
        return False
    text = _AVI_PRODUCT.sub(" ", request or "")
    for rx in _AVI_TARGET:
        text = rx.sub(" ", text)
    text = _AVI_SAID.sub(" ", text)
    return all(_known_word(word) for word in re.split(r"[\s?!.,~:;()？！。、]+", text) if word)


def _avi_service(c: _Call) -> Optional[Route]:
    """"VIP 10.0.0.10 접속이 안 돼" asked of vcenter_query or nsx_query: Avi's one-service check (its engines and their
    hosts, the pool's servers, its alerts) -- only where avi_query is mounted, only when the sentence is nothing but a
    load-balanced service in trouble (avi_service_sentence) and Avi itself reads it as a check (backends.avi_asks_check).
    Avi's "no such service" or "not mine" sends the call back to the tool the model chose (FALL_BACK_ON_REFUSAL)."""
    if (c.source != "avi_query" and "avi_query" in c.mounted_tools
            and (_AVI_SAID.search(c.request or "") or _AVI_PRODUCT.search(c.request or ""))
            and avi_service_sentence(c.request) and backends.avi_asks_check(c.request, (c.args or {}).get("name", "") or "")):
        return [("avi_query", AVI_SERVICE)]
    return None


def avi_checked(payload: Optional[Dict[str, Any]]) -> bool:
    """Whether Avi's answer is a service it checked (kind "check", found > 0) -- not "no such service" or out of scope."""
    return isinstance(payload, dict) and payload.get("kind") == "check" and bool(payload.get("found"))


# A physical NIC or the counter's meaning is vCenter's or the documents' ("물리 NIC rx dropped 카운터 의미", #397); an NSX
# object's drops (edge, T0/T1, TEP, segment) are NSX's; a "why" is a diagnosis, not a count. "카운터" alone is not here:
# "sc-fill01 드롭 카운터 보여줘" is the count (QA of #457).
_DROP_PHYSICAL = r"vmnic|물리|physical|pnic"
_DROP_WHY = r"의미|뜻|meaning|왜|이유|(?<![a-z])why(?![a-z])"
_DROP_NOT_OPS = re.compile(_DROP_PHYSICAL + "|" + _DROP_WHY, re.I)
# Two names ("sc-fill01 VM 과 sc-mig01 VM 사이 drop 있어?") are a pair question: one VM's counters would answer half of it.
_NAME_TOKEN = re.compile(r"(?<![\w.-])[A-Za-z][\w.-]*\d[\w.-]*")


# The kinds a model puts in `name` instead of a name (#474, A's review of #457).
_DROP_KIND_ONLY = re.compile(r"(?:vms?|가상\s*머신|virtual\s*machines?|호스트|hosts?|esxi?|서버|servers?|보안\s*그룹|그룹|groups?)",
                             re.I)


def _drop_names(request: str, target_name: str) -> Set[str]:
    """The names a drop sentence reads counters of: the sentence's own and a real `name` (a kind is none, #474)."""
    # A NIC by its number ("esx10 vmnic2 드롭") is no second object: the host is the one name.
    names = {n.lower() for n in _NAME_TOKEN.findall(request) if not re.fullmatch(r"vmnic\d+", n, re.I)}
    given = "" if _DROP_KIND_ONLY.fullmatch((target_name or "").strip()) else (target_name or "").strip()
    return names | ({given.lower()} if given else set())


_ANALYSIS_SAID = re.compile(r"분석|정리|요약|진단|(?<![a-z])(?:analy[sz]\w*|summar\w*|diagnos\w*)(?![a-z])", re.I)


def nic_drop_window_enabled() -> bool:
    """BRCM_NIC_DROP_WINDOW=off: host NIC drop sentences go where they went before #768 G-62 (review R786-12)."""
    return os.getenv("BRCM_NIC_DROP_WINDOW", "on").strip().lower() not in ("off", "0", "false", "no")


def _host_nic_window(request: str, target_name: str, args: Dict[str, Any], mounted_tools: Set[str]) -> str:
    """"now", "longer" or "" for a drop sentence about a host's physical NICs (#768 G-62, admin decision 2026-11-21 20:30).

    vCenter decides what the sentence asks (backends.vcenter_pnic_drop_window = pnic_health.drop_window, one definition):
    no time in it or the last hour is its physical NIC table, a longer period Operations' counters. Only a sentence both
    products are sure of moves; anything else is "" and keeps main's route (admin decision after review R786, 11-22):
      - "longer" needs exactly one name (Operations reads one object's drops; without one it asks which host) and
        Operations reading the period the sentence asks -- the same length where vCenter read a count
        (backends.ops_drop_period_minutes): "새벽" came back as Operations' time-of-day refusal, "48시간" as its default
        24 hours under the 48 hours asked (R786-1·2);
      - a slowdown, a cause analysis or the main issues keep their rung (R786-3: "esx10 NIC 드롭 때문에 느려?" from
        ops_query and nsx_query was the table where main gave Operations' slowdown analysis); a how-to, a "why", an
        NSX object or two names keep the route the #418 rung gives.
    A real `name` counts as the sentence's own: "NIC 드롭 있어?" + name=esx10 is "esx10 NIC 드롭 있어?" (R786-11)."""
    if not nic_drop_window_enabled():
        return ""
    if is_how_to(request) or re.search(_DROP_WHY, request, re.I) or _NSX_WORD.search(request):
        return ""
    if re.search(r"사이|끼리|(?<![a-z])between(?![a-z])", request, re.I):
        return ""
    # Asked as if from vcenter_query: these rungs skip some tools (slowdown_route never moves ops_query's own sentence),
    # but the question is the same whichever tool the model picked, and main's answer to it is the analysis.
    # An analysis, a summary or a health colour asked beside the drops ("esx10 NIC 드롭 장애 분석", "… 문제 정리해줘",
    # "esx10 RED 상태인데 NIC 드롭 있어?") is no plain count either: main gave Operations' answer, and it stays.
    if (_SLOWDOWN.search(request) or _CAUSE.search(request) or _ANALYSIS_SAID.search(request)
            or _COLOUR_ASK.search(request)
            or incident_target("vcenter_query", request, args, mounted_tools)
            or asks_for_issues("vcenter_query", request, args, mounted_tools)):
        return ""
    names = _drop_names(request, target_name)
    if len(names) >= 2:
        return ""
    given = (target_name or "").strip()
    named = given and given.lower() in names and given.lower() not in request.lower()
    text = f"{given} {request}" if named else request
    window = backends.vcenter_pnic_drop_window(text)
    if window == "longer":
        if len(names) != 1:
            return ""
        # Every period drop_window takes as longer has its minutes (pnic_health.asked_minutes): a word too -- "어제" is
        # 1440, "지난주" 10080 -- so a reading of the same words into another span is caught (R786r2-1).
        theirs = backends.ops_drop_period_minutes(request)
        ours = backends.vcenter_pnic_drop_minutes(request)
        if not theirs or ours != theirs:
            return ""
    return window


def _packet_drop(c: _Call) -> Optional[Route]:
    """A packet-drop sentence: a host's physical NICs over the last hour are vCenter's, anything else Operations'.

    #418 (159, 2026-11-10): "sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐." went to nsx_query twice and came back as
    "확인할 수 없습니다"; Operations' netdrop reads the VM's rx/tx drops in one call. #768 G-62 (admin decision 11-21):
    the same host NIC question split on its words -- "esx10 NIC 패킷 드롭" to Operations' 24 hours, "esx10 vmnic 드롭"
    to vCenter's last hour. Now a host's physical NIC with no period or one of an hour at most goes to vCenter's table
    (PNIC_NOW, a name that is not esx-shaped checked to be a host first -- see _pnic_host -- and only its NIC table
    taken), a longer period Operations reads the same with one name to Operations, even with a vmnic word; anything
    else, a trend among them, keeps main's route (_host_nic_window). A VM word keeps #418's route."""
    if "ops_query" not in c.mounted_tools or not backends.ops_asks_packet_drop(c.request):
        return None
    window = _host_nic_window(c.request, c.target_name, c.args, c.mounted_tools)
    main = None if c.source.startswith("ops_") else _ops_packet_drop(c.request, c.target_name)
    if window == "now" and "vcenter_query" in c.mounted_tools:
        if c.source == "vcenter_query" and main is None:
            return None             # vCenter's table already answers it, as on main
        # What main would do comes after: the route taken when the name is not a host or vCenter does not answer.
        rest = main if main is not None else _rungs_after(_packet_drop, c)
        return [("vcenter_query", PNIC_NOW)] + list(rest)
    if window == "longer" and not c.source.startswith("ops_"):
        # What main would do comes after: the route taken when Operations does not answer the whole period (see
        # ops_whole_period) -- rarely, since _host_nic_window asked Operations' own reader first.
        rest = main if main is not None else _rungs_after(_packet_drop, c)
        return [("ops_query", PNIC_LONGER)] + list(rest)
    return main


def ops_whole_period(payload: Optional[Dict[str, Any]]) -> bool:
    """Whether Operations' drop answer counted every hour of the period it names. Over three days it reads the server's
    hourly sums, and its client cuts a list at its first 1000 items (api_client.redact): "작년" came back as 1000 of 8760
    hours and a total of those (review R786-2, an aside) -- on main that sentence was vCenter's "물은 기간(작년)의 값은 …
    없음", which is not worse. Read from the answer's own numbers (its period, its roll-up, each count's samples); a count
    with fewer samples than hours and under the cut is a host Operations did not collect every hour, and stands."""
    if not answered(payload):
        return False
    used = payload.get("used") if isinstance(payload.get("used"), dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    period = data.get("period") or used.get("period") or []
    if "HOURS" not in str(used.get("rollUp") or "") or not (isinstance(period, list) and len(period) == 2):
        return True
    try:
        hours = (int(period[1]) - int(period[0])) // 3600000
    except (TypeError, ValueError):
        return True
    counts = [v.get("samples") for v in (data.get("drops") or {}).values() if isinstance(v, dict)]
    return not any(isinstance(n, int) and _OPS_LIST_CUT <= n < hours - 1 for n in counts)


_OPS_LIST_CUT = 1000


def pnic_sum_line(payload: Dict[str, Any], limit: int) -> Optional[Dict[str, Any]]:
    """Operations' drop answer to a host's physical NIC sentence, saying what its counts are; None leaves it as it was
    (not a host's answer, or no room under `limit` even for the short form).

    Operations reads the host's net|droppedRx/Tx_summation, one sum for the host, and its answer does not say so in
    the line asked about the physical NICs (review R786-7; whether vmk and vSwitch ports are in that sum is not
    measured, so the line names the counter rather than say what it holds). The answer is Operations' own and B's code:
    the gateway does not add to it what does not fit. Operations fills its answer up to its own cap (the deployed
    template's 1500 left no room for a line added under it, R786r2-4), so the line takes the place of its advice for a
    VM's NIC ("수신은 게스트 vNIC 드라이버·링 버퍼와 …" -- not a host question's), and when even that does not fit, the
    short form goes at the end of the first line (and of `verdict`, the line the model is told to copy first).
    No chip: whether vCenter knows this host is not known here -- "ks-host-07" is a host in Operations only, and its chip
    was a question vCenter answered with "no such host" (R786r2-5)."""
    reply = payload.get("reply") if isinstance(payload, dict) else None
    if not isinstance(reply, str) or not reply.strip() or payload.get("error"):
        return None
    used = payload.get("used") if isinstance(payload.get("used"), dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    # Operations takes `data` off first under its cap; the object's name is in `used` too.
    target = str(data.get("target") or used.get("resource") or "")
    # Only a host's answer: "esx-mgmt-vm01 최근 7일 NIC 드롭" has the host words ("esx") and names a VM, which Operations
    # resolved as one -- its counters are the VM's, not a host's sum. Not said either once Operations cut `used` to the
    # name: what kind it resolved is then not known.
    if not target or used.get("resolved_kind") != "HostSystem":
        return None
    line = (f"이 수는 Operations 의 호스트 {target} 드롭 합계(net|droppedRx·Tx_summation)이며 vmnic 별 값이 아닙니다 — "
            "vmnic 별 값은 vCenter 물리 NIC 표(최근 60분)에만 있습니다.")
    advice = _OPS_VM_ADVICE.search(reply)
    lead, rest = (reply.split("\n", 1) + [""])[:2]
    marked = f"{lead} {PNIC_SUM_SHORT}" + (f"\n{rest}" if rest else "")
    if advice:
        shapes = [reply[:advice.start()] + line + " " + reply[advice.end():],
                  _OPS_VM_ADVICE.sub("", marked, count=1)]
    else:
        shapes = [reply.rstrip() + "\n\n" + line, marked]
    tries = [(shapes[0], False), (shapes[1], True), (shapes[1], False)]
    for text, in_verdict in tries:
        out = dict(payload, reply=text)
        if in_verdict and isinstance(out.get("verdict"), str):
            out["verdict"] = f"{out['verdict']} {PNIC_SUM_SHORT}"
        if wire_len(out) <= limit:
            return out
    return None


# The short form of pnic_sum_line's line, for an answer with no room for the line.
PNIC_SUM_SHORT = "(호스트 합계 — vmnic 별 아님)"
# Operations' advice under a drop answer with drops seen (netdrop.answer's `tail`), written for a VM's vNIC and port:
# "드롭이 0 이 아니면: 수신은 게스트 vNIC 드라이버·링 버퍼와 … 어느 포트인지는 Operations 가 모른다(포트 통계는 vCenter·NSX). "
# test_gateway checks the real product still writes it (test_the_line_takes_the_place_of_the_vm_advice).
_OPS_VM_ADVICE = re.compile(r"드롭이 0 이 아니면: [^\n]*?\(포트 통계는 vCenter·NSX\)\.\s*")


def pnic_table(payload: Optional[Dict[str, Any]]) -> bool:
    """Whether vCenter's answer is its physical NIC table (a vmnic column), not a document, a refusal or a question."""
    if not answered(payload) or document_rank(payload) is not None or no_environment_value(payload):
        return False
    data = payload.get("data")
    if isinstance(data, dict):
        columns = data.get("columns") or []
        return "vmnic" in columns or "| vmnic |" in str(data.get("table") or "")
    if isinstance(data, list):
        return any(isinstance(r, dict) and "vmnic" in r for r in data[:1])
    return "| vmnic |" in str(payload.get("reply") or "")


def _rungs_after(rung: Rung, c: _Call) -> Route:
    """What pre_route answers when `rung` and every rung before it have nothing to say."""
    for later in _RUNGS[_RUNGS.index(rung) + 1:]:
        found = later(c)
        if found is not None:
            return found
    return []


def _ops_packet_drop(request: str, target_name: str) -> Optional[Route]:
    """#418's route from a tool that is not Operations': a how-to, a physical NIC or the counter's meaning stays where
    it was sent."""
    if is_how_to(request) or _DROP_NOT_OPS.search(request) or _NSX_WORD.search(request):
        return None
    # Only with a name to read the counters of: without one Operations asks for it, which is not better than the
    # chosen tool's answer ("패킷 드롭이 왜 생겨?" came back as "이름을 말해 주세요", QA of #457).
    names = {n.lower() for n in _NAME_TOKEN.findall(request)}
    # A kind the model put in `name` ("VM", "호스트", "보안 그룹") is no name: netdrop would look for an object called
    # "VM" and answer "'VM' 이름의 VM·호스트 0개" -- worse than the chosen tool's answer (A's review of #457, #474's shape).
    given = "" if _DROP_KIND_ONLY.fullmatch((target_name or "").strip()) else (target_name or "").strip()
    if not (given or names) or len(names) >= 2 or re.search(r"사이|끼리|(?<![a-z])between(?![a-z])", request, re.I):
        return None
    return [("ops_query", PACKET_DROP)]


def _vks_certs(c: _Call) -> Optional[Route]:
    """"VKS 인증서 만료일 조회해줘" (2026-11-12, admin request): asked of ops_query it came back as the VCF Fleet
    certificate list -- other certificates -- and vcenter_query handed every VKS sentence to Operations. vCenter now
    reads the Supervisor's API certificate and every VKS control plane's (vks_certs.py) and decides the sentence
    itself (backends.vcenter_asks_vks_certs: no how-to, symptom, log, alert or other product's certificate), so a
    replace how-to still reaches the documents and "VKS 인증서 오류 로그" the logs. Early: "VKS 인증서 문제 있는지
    확인해줘" is no incident and no issue list. A name travels with it (a VKS cluster narrows the table)."""
    if c.source.startswith("vcenter_") or "vcenter_query" not in c.mounted_tools or not backends.vcenter_asks_vks_certs(c.request):
        return None
    return [("vcenter_query", VKS_CERTS)]


def _vcf_eos(c: _Call) -> Optional[Route]:
    """"VCF 9 지원 종료일" (2026-12-24): vCenter's server holds the dates and their sources (vcenter_mcp.vcf_eos); ops_query said "no
    route", Logs has none, and NSX showed a page of its manual. The product judges the whole sentence (backends.vcenter_dates_the_end),
    so one that asks anything beside the date stays. The name the model lifted ("VCF 9") is no object: dropped (_DROP_NAME)."""
    if c.source.startswith("vcenter_") or "vcenter_query" not in c.mounted_tools or not backends.vcenter_dates_the_end(c.request):
        return None
    return [("vcenter_query", VCF_EOS)]


def _kb_followup(c: _Call) -> Optional[Route]:
    """A fix question about what the logs answer just found goes to the KB that answer named, from
    whichever tool the model picked (159 showcase F3, 2026-10-22); the same KB when the sentence
    names the pattern, whatever came before it (another chat's answer may sit in between: the
    memory is shared)."""
    got = (_kb_route(kb_followup(c.request, c.last_kb), c.mounted_tools) if c.last_kb else []) \
        or _kb_route(kb_by_pattern(c.request), c.mounted_tools)
    if got:
        return got
    return None


def _alert_detail(c: _Call) -> Optional[Route]:
    """An alert-topic question the model sent to logs_incident/logs_query goes to Operations' alert
    detail, the sentence unchanged (159, 2026-10-22)."""
    if (c.source in ("logs_incident", "logs_query") and "ops_query" in c.mounted_tools
            and asks_ops_alert_detail(c.request)):
        return [("ops_query", "alert detail")]
    return None


def _alert_list(c: _Call) -> Optional[Route]:
    """An alert LIST question the model sent to logs_query answered as the last 24 hours' log summary (#234, 159 11-03
    16:30: "활성 알림 보여줘", "esx08 알림 현황"). Operations' alerts, with A's four boundaries (11-04): a vCenter alarm word
    keeps vCenter's own route (the next rung), a log word keeps the log search, logs_incident (alert + logs = a cause) is
    untouched, and a how-to or cause is not a list."""
    if (c.source == "logs_query" and "ops_query" in c.mounted_tools and _ALERT_WORD.search(c.request)
            and not asks_for_log_lines(c.request) and not _vc_alarm_word(c.request)
            and not _NSX_WORD.search(c.request) and not is_how_to(c.request) and not _CAUSE.search(c.request)
            and not _alarm_symptom(c.source, c.request)                 # "<alarm name> 이 떠" is the document's (#393)
            and not charts.kind_of(c.request)):                        # "진행 중 알림 간트 차트로" is the chart route's
        return [("ops_query", "alert list")]
    return None


# An alert word with its settings right behind it: "알림 설정", "알람 정의 설정", "경보 규칙", "alert settings", "알림 메일 설정".
_ALERT_SETTING = re.compile(r"(?:알림|알람|경보|(?<![a-z])(?:alerts?|alarms?)(?![a-z]))\s*(?:메일\s*|이메일\s*|e-?mail\s*)?"
                            r"(?:을|를)?\s*(?:설정|구성|정의|규칙|(?<![a-z])(?:settings?|configuration|definitions?|rules?)(?![a-z]))",
                            re.I)


# What may follow the alert's settings in a how-to about setting alerts up: the asking words only. A tail with anything else
# asks something else about the settings -- "알림 설정 변경 이력 어떻게 봐?", "알림 설정 변경 로그 확인 방법", "알림 설정한
# 사람 로그 찾는 방법" are log searches, "알림 설정 방법 말고 진행 중 알림 보여줘" an alert list (review R760-4) -- and stays main's.
# The polite and spaced endings are asking words too: "알림 설정 방법 알려 주세요", "… 알려줄래?", "… 뭐예요", "… 궁금해" were
# left to logs_query's 24-hour summary, the symptom this route was made for (#768 G-57).
_SETUP_TAIL = frozenset("""방법 방법은 방법이 방법을 절차 절차는 법 하는 하는법 하는지 하나 하나요 하지 해 해야 해요 어떻게 어떡해 알려 알려줘
알려주세요 가르쳐 가르쳐줘 설명 설명해 설명해줘 좀 뭐야 은 는 을 를 이 가 요 설정 설정하는 설정하려면 설정해 구성 구성하는 등록 등록하는
추가 추가하는 만드는 만들기 만들어 how to do i can configure set up create add
줘 줘요 주세요 주실래요 알려줘요 알려줄래 알려줄래요 알려주실래요 가르쳐주세요 가르쳐줄래 설명해주세요 설명해줄래
뭐예요 뭐에요 뭔가요 뭐지 궁금해 궁금해요 궁금합니다""".split())


def _sets_alerts_up(request: str) -> bool:
    """"알림 설정 방법", "syslog 알림 설정 방법", "알림 규칙 만드는 방법", "how to configure alert rules": the alert's settings,
    then only the asking words (or the asking words first, in English). The shape only: "syslog 알림 규칙 만드는 방법" has it but
    is still a log question (asks_for_log_lines: syslog with no 설정), and the route leaves it (A's review, note 2)."""
    m = _ALERT_SETTING.search(request or "")
    return bool(m) and all(w in _SETUP_TAIL for w in re.findall(r"[a-z가-힣]+", request[m.end():].lower()))


def _kb_howto(c: _Call) -> Optional[Route]:
    """A fix/procedure question goes to the documents, without the name (rehearsal 2026-10-22): a host
    in `name` turns vcenter_query into that host's state, and logs_*/ops_query have no KB to answer
    from. NSX's procedures are in nsx_query's documents. Not with a cause word: "esx08 장애 원인과
    해결 방법" lost logs_incident's cause analysis to a KB search (QA M2).
    A host's connection problem reaches here from ANY other tool, nsx_query included, and in a
    shape asks_kb_resolution does not count ("...인데 어떻게 하지"). The subject is the product's
    own definition, so a sentence naming NSX lands on nsx_query's documents above, not here.
    Not a self-handover from an unnamed vcenter_query -- it answers that itself (#190). With a name
    it still comes here, like the 해결 방법 shape below, so the name is dropped and the KB path runs."""
    host_help = (asks_host_connection_help(c.request, c.target_name)
                 and (c.source != "vcenter_query" or c.named))
    # "TRUSTED_ROOTS 인증서 만료 alarm 이 떠", "Operations 에 NSX password expired 경고가 계속 떠" (#393, 159 journal
    # 2026-11-09): the model sent an alarm NAME told as a symptom to ops_query, as the instructions say alerts are
    # Operations', and the Fleet certificate / password tables came back as the answer -- a state, for a sentence
    # that asked what the alarm is (KB 326288 / 448813 say; the second even says the alert is a false positive).
    # The product's ladder decides (backends.vcenter_alert_symptom = vcenter_mcp.kb.alert_symptom, A's rung 5',
    # one definition), and only with an alert word, so "ESXi NTP 시간이 안 맞아" asked of ops_query keeps its route. A
    # record word ("지금 떠 있어?", "몇 건") is not a symptom there, so alert lists and counts stay Operations'.
    alarm_symptom = _alarm_symptom(c.source, c.request)
    # "알림 설정 방법" asked of logs_query was answered with the last 24 hours' log summary (#659 G-07, #372 4): an alert word
    # keeps a sentence out of asks_kb_resolution (an alert's FIX is Operations'), and no other rung took it. How to set
    # alerts up is a procedure in the documents -- Operations itself answers it "확인할 곳: vCenter MCP (문서 검색)", and
    # vCenter with the KB loaded opens "Configure Mail Server" / "Setup Syslog Configuration". Only the shape that says
    # it: a how-to whose alert word is followed by its settings. logs_incident keeps its alert-detail path as on main, and
    # Operations' own how-to subjects (NTP, certificates, passwords -- _OPS_OWN_HOWTO) stay where the plain how-to rung leaves them.
    if (c.source == "logs_query" and is_how_to(c.request) and _sets_alerts_up(c.request)
            and not asks_for_log_lines(c.request) and not _CAUSE.search(c.request) and not _OPS_OWN_HOWTO.search(c.request)):
        docs = "nsx_query" if _NSX_WORD.search(c.request) or _NSX_ONLY.search(c.request) else "vcenter_query"
        if docs in c.mounted_tools:
            return [(docs, ALERT_SETUP)]
    # "ESXi 호스트가 예고 없이 재부팅됐어 원인 찾는 법" asked of logs_incident went to ops_query four times in a row,
    # no_match each time (159 journal, 2026-11-09): a HOW TO FIND the cause is a procedure, not a cause analysis of
    # one object (which needs a name: "esx08 장애 원인과 해결 방법", QA M2). Only the "원인 … 찾는/파악하는 법" shape,
    # unnamed, passes the cause gate below.
    cause_howto = (bool(_CAUSE_HOWTO.search(c.request)) and not c.named
                   and not _CAUSE_HOWTO_NOT.search(c.request) and not sentence_names(c.request))
    if (asks_kb_resolution(c.request) or host_help or alarm_symptom) and (not _CAUSE.search(c.request) or cause_howto):
        # NSX-only subjects (transport nodes, service definitions...) have their KB at nsx_query (A's L1 on #130).
        docs = "nsx_query" if _NSX_WORD.search(c.request) or _NSX_ONLY.search(c.request) else "vcenter_query"
        host_conn = docs == "vcenter_query" and host_help
        if docs in c.mounted_tools and (
                (c.source == docs == "vcenter_query" and c.named)
                or host_conn
                or (cause_howto and c.source != docs)
                or ((c.source.startswith("logs_")
                     or (c.source == "ops_query" and _VSPHERE_FIX.search(c.request)
                         and not _OPS_SUBJECT.search(c.request)))
                    and not _OPS_OWN_HOWTO.search(c.request))):
            return [(docs, KB_HOWTO)]
        # The alarm-name symptom alone (no fix word): its own reason, so a refusal from the documents falls back
        # to the alert answer the model asked for (FALL_BACK_ON_REFUSAL) instead of standing as the reply.
        if alarm_symptom and docs in c.mounted_tools and c.source != docs:
            return [(docs, KB_SYMPTOM)]
    return None


# A document question asked of logs_query (#766 L-14, the #769 baseline): "로그 번들 수집 방법 알려줘", "hostd 로그 위치 알려줘",
# "PSOD 트러블슈팅 KB 알려줘", "How do I collect ESXi log bundles?". Logs reads any sentence with 로그 in it as a request for
# lines (asks_for_log_lines), so asks_kb_resolution said no and _kb_howto left them; the product then answered with the last
# 24 hours' summary. Not by the words of a subject -- each list of those widened here took a neighbour (#760, #762, #774) --
# but by the shape of the ask: what the sentence ends on, once its asking words are off, is a document or a procedure.
# The asking words that may follow (allow-list, one at a time from the end).
_DOC_TAIL = re.compile(r"(?:(?:좀\s*)?(?:알려|보여|찾아|가르쳐|설명해)\s*(?:줘요|줘|주세요|줄래요|줄래|주실래요|주라)"
                       r"|있어요|있어|있나요|있나|있니|이에요|이야|예요|에요|인가요|야|요|좀|please|[\s?？.!~])$", re.I)
# What it ends on, when that is a document or a procedure. "어떻게" only before a doing verb in a form that asks or requests
# (_DOC_HOW): "어떻게 수집해/받아/설정하나" asks for the steps, "어떻게 수집되고/하고/보내지고 (있어)" asks how it is going now --
# the collection state Logs answers (review R782-2) -- and "어떻게 돼/됐어" is a state (_HOW_STATE, _HOW_HAPPENED).
_DOC_END = re.compile(r"(?:방법|절차|(?:는\s*|[가-힣])법|(?<![\w./{}-])(?<!\d\s)kb|문서|가이드|매뉴얼|(?<![a-z])(?:guide|documentation|docs?)"
                      r"|려면)$", re.I)
_DOC_HOW = re.compile(
    r"어떻게\s*(?:"
    # a 하다 verb, its noun before it or not: 해 / 하나 / 하지 / 하는지 / 합니까 / 하면 / 할 수 / 해야 (돼)
    r"(?:(?:실행|설정|수집|설치|확인|활성화|변경|지정|다운로드|전달|구성|생성|조회)\s*)?"
    r"(?:해야(?:\s*(?:돼|되나|되지|해|하나|하지|할까|합니까))?|해|하나|하지|하는지|합니까|하면|할\s*수|하죠|하는\s*(?:거|건|지))"
    r"|(?:내려\s*)?받(?:아|나|지|는지|으면|을\s*수|습니까)"
    r"|(?:내)?보(?:내|내나|내지|내는지|내면|낼\s*수|냅니까)"
    r"|(?:봐|보나|보지|보는지|보면|볼\s*수|봅니까|봐야(?:\s*(?:돼|하나|해))?)"
    r"|켜(?:|나|지|는지|면)|켤\s*수"
    r"|남(?:겨|기나|기지|기는지|기면|길\s*수)"
    r"|가져(?:와|오나|오지|오는지|오면|올\s*수)"
    r"|모(?:아|으나|으지|으는지|으면|을\s*수)"
    r"|만(?:들어|드나|들지|드는지|들면|들\s*수))$")
# "<…> 로그 KB/문서" is the KB of those lines ("PSOD 로그 KB", "hostd 로그 KB 있어?", "로그 문서"), which Logs attaches to the
# patterns it finds (#207 4절); "로그 보려면/확인하려면" asks to see them. Both stay (review corpus2).
_DOC_LOGS_OWN = re.compile(r"(?:(?:로그|(?<![a-z])logs?|\.log)\s*(?:의\s*)?(?:kb|문서|매뉴얼|가이드|guide|docs?)"
                           r"|(?:보|확인하|조회하|찾으|읽으|열)려면)$", re.I)
# The where family is an allow-list of whole sentences, not a list of exclusions (review R782-1: each exclusion let a
# neighbour through). What is left before 위치/경로/어디 must be a log's name and nothing else: components or products
# (_DOC_PART), a log word (_DOC_LOG_TOKEN), 파일/번들/디렉터리. "로그 오류 어디야", "esx08 로그 어디야", "vMotion 실패 로그 경로" carry
# a word outside it -- an error, an object, a topic -- and stay with Logs, which answers with that environment's lines.
# 위치/경로/어디 and nothing after them but asking words (있어, 야 -- _DOC_TAIL): "어디서 봐", "어디서" are where a log is viewed or
# came from, which a Logs answer is as likely to be the reply to ("Edge 로그 어디서 봐", review corpus), so they stay.
_DOC_WHERE_END = re.compile(r"\s*(?:위치|경로|어디)(?:가|는|이|에)?(?:\s*(?:어디(?:에)?|위치))?$")
_DOC_PART = re.compile(r"esxi|vcenter|vcsa|vsphere|vsan|nsx|edge|manager|sddc|vcf|operations|for|logs?|log\s*insight|insight"
                       r"|hostd|vpxd|vpxa|vmkernel|vmkwarning|vobd|fdm|syslog|auth|shell|esxupdate|sts|sso|lookupsvc|envoy|rhttpproxy"
                       r"|호스트|서버|어플라이언스|appliance|에이전트|agent|시스템|system|support|vm-support|[\w-]+\.log", re.I)
_DOC_LOG_TOKEN = re.compile(r"로그|logs?|syslog|[\w-]+\.log|번들|bundles?", re.I)
_DOC_FILE = re.compile(r"파일|files?|번들|bundles?|디렉터리|디렉토리|폴더|directory|folder", re.I)
_DOC_PARTICLE = re.compile(r"(?:의|은|는|이|가|을|를|에서|에|도)$")
# English where only as the place of a log: "Where are the vCenter logs stored?", "where do I find the hostd log file". Not
# "where are the errors" or "where is the log error" (R782-1).
_DOC_EN_WHERE = re.compile(r"^\s*where\s+(?:are|is|(?:do|can|should)\s+(?:i|we|you)\s+(?:find|see|get|look\s+for))\s+(?:the\s+)?"
                           r"(?:(?:esxi|vcenter|vcsa|nsx|edge|manager|sddc|vcf|hostd|vpxd|vpxa|vmkernel|fdm|vsan|appliance|server|host)\s+){0,3}"
                           r"(?:log\s+files?|logs?|log\s+bundles?|support\s+bundles?|syslog|[\w-]+\.log)"
                           r"(?:\s+files?)?(?:\s+(?:stored|located|kept|saved|written))?"
                           r"(?:\s+(?:on|in)\s+(?:an?\s+|the\s+)?(?:esxi|vcenter|vcsa|nsx|edge|manager|sddc|appliance|server|host)s?"
                           r"(?:\s+(?:esxi|vcenter|vcsa|nsx|edge|manager|sddc|appliance|server|host)s?)?)?\s*[?.!]*\s*$", re.I)
_DOC_EN_START = re.compile(r"^\s*(?:how\s+(?:do|can|should)\s+(?:i|we|you)|how\s+to|kb\s+articles?\s+(?:for|about|on))(?![a-z])", re.I)
# A sentence that asks for a value of the environment is the log search even in this shape: a period ("지난 1시간 … 로그 위치"),
# a phrase Logs searches the lines for, a cause (the analysis keeps it, QA M2), an alert (its own routes: ALERT_SETUP above,
# Operations' alert detail and list). The period is Logs' own reading (backends.logs_reads_period): the list of period words
# kept here until review R782r3-1 was a copy of it, and did not read "새벽 3시", "2시부터 3시까지", "어젯밤", "2026-11-20".
# What a follow-up is made of besides _KB_FILLER: "같은 문서", "관련 문서", "이어서 보려면", "어떻게 다운로드해" point at the answer
# before, which the tool that gave it holds -- the same reason _has_subject keeps bare "해결 방법" where it is.
_DOC_REFERS = re.compile(r"같은|관련된?|이어서|다른|어떤|위의?|아래|이전|앞의|서버가?|가진|하지|하나요|보나요|보려면|보면|봐|다운로드해"
                         r"|문서|가이드|매뉴얼|guide|사용법|위치|경로|어디|어디서|어디야|있어|해야", re.I)
# The fault words that make an English how ask for lines: "how do I find the errors" is where they were logged, and Logs
# answers it with the lines. (The where family needs no such list: it takes a log's name and nothing else.)
_DOC_FAULT = re.compile(r"에러|오류|장애|실패|크래시|문제|이상|경고|끊|폭주|많이|안\s*(?:되|돼|됨|될|된|됐)|"
                        r"(?<![a-z])(?:errors?|fail\w*|crash\w*|panic|warnings?|problems?|issues?)(?![a-z])", re.I)
# A word that points at an answer before -- "방금 로그 KB 있어?", "그 오류 문서", "위에 나온 로그 KB", "이 로그 문서" (review R782-3):
# the KB of the lines the user just saw, which Logs' answer names (#207 4절), not a new search of the documents.
_DOC_POINTS = re.compile(r"(?:아까|방금|위|위에|위에서|위의|앞|앞서|앞에서|이|그|저|해당|이번|지금|나온|나왔던|본|봤던|뜬|떴던|보인"
                         r"|that|this|those|these|same|above|previous)", re.I)
_DOC_IN_LINES = re.compile(r"로그\s*(?:에서|에|상|속)(?![가-힣])|(?<![a-z])(?:in|from)\s+(?:the\s+)?logs?(?![a-z])"
                           r"|[\w-]+\.log\s*(?:에서|에|상|속)(?![가-힣])", re.I)


def _where_of_a_log(rest: str) -> bool:
    """Whether `rest` (asking words off) is a named log and then 위치/경로/어디, and nothing else (_DOC_WHERE_END)."""
    m = _DOC_WHERE_END.search(rest)
    if not m:
        return False
    words = rest[:m.start()].split()
    if not words:
        return False
    logged = named = False
    for word in words:
        stem = _DOC_PARTICLE.sub("", word) or word
        if any(_DOC_LOG_TOKEN.fullmatch(w) for w in (word, stem)):
            # "hostd.log" names its log itself.
            logged = True
            named = named or "." in stem
            continue
        if any(_DOC_PART.fullmatch(w) for w in (word, stem)):
            named = True
            continue
        if not any(_DOC_FILE.fullmatch(w) for w in (word, stem)):
            return False
    # Which log: a bare "로그 어디 있어?" is as likely to ask where this environment's lines are (review corpus) -- it stays.
    return logged and named


# A clear procedure (logsdocs.DOCUMENTS, the admin's plan on PR #782): a procedure word heads the ask. Not a word anywhere in
# the sentence -- "로그 수집 상태 확인 방법" has 수집 and asks to SEE the collection state, which Logs answers (review R782r2-1:
# "확인/보는/찾는 + 방법" are the reviewer's value questions, 114 of 128 stay when only these heads go). 보내 is 전달 said
# plainly ("ESXi 로그를 … 로 보내려면?"); 구성·포워딩 are 설정·전달 in other words.
# 변경·지정·등록·생성 are the reviewer's further procedure nouns (R782r2-1, plan 1): a read-only Logs has no value for "로그
# 레벨 변경 방법", "syslog 원격 서버 지정하는 법", "… 에 ESXi 등록하는 방법". 바꾸·늘리 are 변경 said plainly.
_PROC_WORD = r"(?:수집|설정|구성|설치|보존|전달|포워딩|활성화|비활성화|변경|지정|등록|생성)"
_PROC_END = re.compile(
    r"(?:" + _PROC_WORD + r"(?:\s*(?:하는|하기|할|시키는))?|보내는|보내기|바꾸는|바꾸기|늘리는|늘리기)\s*(?:데\s*)?(?:방법|절차|(?<![가-힣])법|가이드|매뉴얼)(?:[\"'”’]?\s*문서)?$"
    r"|(?:" + _PROC_WORD + r"\s*(?:하|시키)|보내|바꾸|늘리)려면$"
    r"|어떻게\s*(?:" + _PROC_WORD + r"\s*(?:해야(?:\s*(?:돼|되나|되지|해|하나|하지|할까|합니까))?|해|하나|하지|하는지|합니까|하면|할\s*수|하죠"
    r"|하는\s*(?:거|건|지))|보(?:내|내나|내지|내는지|내면|낼\s*수|냅니까))$"
    r"|" + _PROC_WORD + r"\s*(?:은|는|을|를)?\s*어떻게\s*(?:해야(?:\s*(?:돼|되나|하나|해|합니까))?|해|하나|하지|하는지|합니까|하면|할\s*수|하죠)$")
# A support bundle has procedure verbs of its own -- 받다, 실행하다(사용법), 만들다 ("ESXi 로그 번들 어떻게 받아?", "vm-support 어떻게
# 실행해?"; 수집·생성 are _PROC_WORD's) -- and, like every procedure here, the verb must head the ask (_BUNDLE_END, _BUNDLE_EN).
# The word 번들 anywhere with any how-to ending took "누가 로그 번들 수집했는지 확인하는 법", "support bundle 수집 이력 어떻게 봐",
# "vm-support 실행 기록 어떻게 봐?" to a document page: who ran it and when is in shell.log and hostd, which only Logs reads
# (review R782r3-1, fourteen sentences). 확인·보는·찾는 heads are the unclear shape, as without the bundle.
_BUNDLE = re.compile(r"번들|(?<![a-z])bundles?(?![a-z])|vm-support|support\s*bundle", re.I)
_HOW_DONE = r"(?:해야(?:\s*(?:돼|되나|되지|해|하나|하지|할까|합니까))?|해|하나|하지|하는지|합니까|하면|할\s*수|하죠|하는\s*(?:거|건|지))"
_BUNDLE_END = re.compile(
    r"(?:(?:내려\s*)?받는|(?:내려\s*)?받기|만드는|만들기|돌리는|돌리기|(?:실행|사용)(?:\s*(?:하는|하기|할|시키는))?)\s*(?:데\s*)?"
    r"(?:방법|절차|(?<![가-힣])법|가이드|매뉴얼)(?:[\"'”’]?\s*문서)?$|사용법$"
    r"|(?:(?:내려\s*)?받으|만들|돌리|실행\s*(?:하|시키))려면$"
    r"|어떻게\s*(?:(?:내려\s*)?받(?:아|나|지|는지|으면|을\s*수|습니까|아야(?:\s*(?:돼|하나|해))?)"
    r"|만(?:들어|드나|들지|드는지|들면|들\s*수)|돌(?:려|리나|리지|리는지|리면|릴\s*수)|실행\s*" + _HOW_DONE + r")$"
    r"|실행\s*(?:은|는|을|를)?\s*어떻게\s*" + _HOW_DONE + r"$")
_BUNDLE_EN = re.compile(r"^\s*(?:how\s+(?:do|can|should)\s+(?:i|we|you)|how\s+to)\s+(?:run|create|make|take|get|pull)(?![a-z])", re.I)
# A log word, for the chip back to the lines: "VM 생성 방법 로그에서 찾아줘" asked of vcenter_query is no question about logs,
# and went to Logs' 24-hour summary where main answered with the KB (review R782r3-6). 로그인·로그아웃 are not logs.
_LOG_WORD = re.compile(r"로그(?!인|아웃|온)|(?<![a-z])logs?(?![a-z])|syslog|\.log(?![a-z])|번들|(?<![a-z])bundles?(?![a-z])|vm-support", re.I)
_PROC_EN = re.compile(r"^\s*(?:how\s+(?:do|can|should)\s+(?:i|we|you)|how\s+to)\s+(?:collect|gather|generate|configure|set\s*up|setup"
                      r"|install|enable|forward|send|retain|keep|rotate|change|increase|register|specify)(?![a-z])", re.I)


def _asking_words_off(text: str) -> str:
    rest = text
    while True:
        cut = _DOC_TAIL.sub("", rest)
        if cut == rest:
            return rest
        rest = cut


def _lines_asked(text: str) -> bool:
    """The part of _value_asked a chip is read by too: what makes any sentence a request for lines, however it is put."""
    if backends.logs_reads_period(text) or logs_searched_phrases(text) or _ALERT_ANY.search(text) or issues.SET_ASIDE.search(text):
        return True
    return bool(_DOC_IN_LINES.search(text)) or any(_DOC_POINTS.fullmatch(w) for w in re.findall(r"[0-9A-Za-z가-힣]+", text))


def _value_asked(text: str) -> bool:
    """Whether a sentence asks for this environment's lines even in a how-to's words -- main's answer, nothing added: a
    period, a phrase Logs searches the lines for, an alert, a cause (but an unnamed "원인 찾는 법", as _kb_howto reads it),
    a continuation or a follow-up, no subject of its own, the lines as the place ("로그에서", "hostd.log 에서"), an answer
    before pointed at ("방금 로그 KB 있어?" -- the KB of the lines just seen, which Logs names, review R782-3)."""
    # A how-to set aside ("how to fix 말고 esx08 로그 보여줘", "PSOD 찾는 방법 말고 그냥 보여줘") asks for the lines (issues.SET_ASIDE).
    if _lines_asked(text):
        return True
    if _CAUSE.search(text) and not (_CAUSE_HOWTO.search(text) and not _CAUSE_HOWTO_NOT.search(text)
                                    and not sentence_names(text)):
        return True
    return bool(asks_for_rest(text) or backends.asks_for_solution(text) or not _has_subject(text, _DOC_REFERS))


def _how_shaped(text: str, rest: str) -> bool:
    """Whether the sentence is put as a how-to or a document ask at all (the shapes of the first two commits)."""
    return bool(_DOC_EN_WHERE.search(text) or _DOC_EN_START.search(text) or _DOC_END.search(rest) or _DOC_HOW.search(rest)
                or _DOC_LOGS_OWN.search(rest) or _where_of_a_log(rest))


# What the place of a named log ("hostd 로그 위치", "Where are the vCenter logs stored?" -- place_of_a_named_log) is read as.
# Until 2026-11-25 it was logsdocs.AMBIGUOUS (admin's decision 2026-11-23 on review R782r3-2): the pages are loaded, but the
# document search does not tie a component word to its product -- of 33 Korean where sentences sent to the documents about
# 11 opened the right page ("vmkernel 로그 위치" got the note 'NSX 로그 위치', "hostd 로그 어디" a miss) in the place of Logs'
# topic lines. The component dictionary is there now (#764 K-61, PR #801): vCenter answers a named component from the
# operations note's own rows. Which sentence names one only vCenter can say, so the sentence is asked of it once under a
# mark (logsdocs.LOG_PLACE_MARK, the middleware's _log_place, LOGS_WHERE): the rows are the answer, or vCenter says "not
# a component" and has remembered nothing. Every other where sentence -- "vCenter 로그 위치", "Operations 로그 위치", "envoy
# 로그 경로", an NSX word -- is AMBIGUOUS in all but name: Logs' answer, the line and the chip, and no other call (reviews
# R807-2, R807b-1: an answer asked for and dropped is one vCenter goes on remembering). The one place to change it:
# nothing else in this file names the where shape's class.
WHERE_SHAPE = logsdocs.COMPONENT


def place_of_a_named_log(text: str, rest: str) -> bool:
    """The where shape, whole: a named log and then 위치/경로/어디 (`rest`: the asking words off), or the English where."""
    return bool(_DOC_EN_WHERE.search(text) or _where_of_a_log(rest))


def logs_document_shape(request: str) -> Optional[str]:
    """What a sentence asked of logs_query is, by its shape (logsdocs.py): logsdocs.DOCUMENTS (a clear procedure),
    logsdocs.CHIP (the documents chip pressed), logsdocs.COMPONENT (the place of a named log: the documents' component
    rows, or else as AMBIGUOUS), logsdocs.AMBIGUOUS (any other how-to: Logs answers, the gateway
    adds a line and the chip) or None (a value question: main, nothing added). Nothing here decides between documents and
    lines where the shape cannot tell (reviews R782, R782r2): only the clear shapes move."""
    text = (request or "").strip()
    if not text or not logsdocs.enabled():
        return None
    core = logsdocs.chip_core(text)
    if core is not None:
        # The chip says where to search: what it asks about was a how-to when the chip was made, and still is -- read by
        # _lines_asked only, as the chip's core has lost the name that made "esx08 로그 KB" a subject, and "로그 오류 해결 방법"
        # read alone is a bare follow-up (asks_for_solution) that the sentence it came from was not.
        if _lines_asked(core):
            return None
        return logsdocs.CHIP if _how_shaped(core, _asking_words_off(core)) else None
    if _value_asked(text):
        return None
    # "vCenter 로그 번들 어디서 받아?" -- where a vCenter support bundle is got, the whole sentence (the product's own allow-list):
    # the documents (vCenter's memo section), not Logs' 24-hour lines or its "내보내기는 하지 않음" (#831 review R831-4).
    if backends.vcenter_support_bundle(text):
        return logsdocs.DOCUMENTS
    rest = _asking_words_off(text)
    if not _how_shaped(text, rest):
        return None
    # An export Logs answers itself ("내보내기는 하지 않음 … 화면에서", backends.logs_asks_export), an object Logs knows by name
    # ("esx08 로그 확인 방법" -- that host's lines, R782-4), a fault or a Logs topic ("vMotion 실패 로그 수집 방법", "PSOD 로그
    # 수집 방법"): the shape cannot tell lines from a procedure, so Logs answers.
    named = bool(object_name(text))
    if backends.logs_asks_export(text) or named:
        return logsdocs.AMBIGUOUS
    # The place of a named log, and nothing else (the allow-list both reviews closed, R782-1): before the topic test, so
    # that WHERE_SHAPE alone says which of the two shapes it is ("hostd 로그 위치" names hostd, which is also a Logs topic).
    if place_of_a_named_log(text, rest):
        return WHERE_SHAPE
    if _DOC_FAULT.search(text) or backends.logs_topic_label(text):
        return logsdocs.AMBIGUOUS
    if _PROC_EN.search(text) or _PROC_END.search(rest):
        return logsdocs.DOCUMENTS
    if _BUNDLE.search(text) and (_BUNDLE_END.search(rest) or _BUNDLE_EN.search(text)):
        return logsdocs.DOCUMENTS
    return logsdocs.AMBIGUOUS


# The chip of a sentence that itself ends on a document word says that word once: "로그 수집 문서" -> "로그 수집 관련 문서에서
# 찾아줘", not "로그 수집 문서 문서에서 찾아줘", and "syslog 설정 KB" -> "syslog 설정 관련 문서에서 찾아줘", not "… KB 문서에서 찾아줘"
# (review R782r3-6). logsdocs.chip_core reads "<…> 관련 문서에서 찾아줘" back as "<…> 관련 문서", which ends on 문서 and so is a
# document ask by itself. Any other "<…> 문서에서 찾아줘" whose core is no how-to stays what it was ("vSAN 정책 문서에서 찾아줘").
_DOC_WORD_END = re.compile(r"\s*(?:(?:관련\s*)?(?:kb\s*)?문서|(?<![\w./{}-])kb)$", re.I)


def asks_logs_document(request: str) -> bool:
    """Whether logs_query's sentence goes to the documents (a clear procedure or the documents chip)."""
    return logs_document_shape(request) in (logsdocs.DOCUMENTS, logsdocs.CHIP)


def logs_chip_core(request: str) -> str:
    """What the documents chip asks about, and what the documents are asked when it is pressed: the sentence without its
    asking words, without the chip's own ending, and without the name of an object Logs knows -- the documents do not know
    "esx08", and with it in the sentence the vCenter KB matched the name to a server manual's event log (review R782-4)."""
    text = (request or "").strip()
    core = logsdocs.chip_core(text)
    core = _asking_words_off(core if core is not None else text).strip()
    name = object_name(core)
    if name:
        cut = re.sub(rf"(?<![\w.-]){re.escape(name)}(?:의|에서|에|은|는|이|가|을|를)?(?![\w.-])\s*", "", core, count=1, flags=re.I).strip()
        core = cut or core
    return core


def logs_document_chip(request: str) -> str:
    """The documents chip under Logs' answer to `request`, or "" when no chip of it would be read as that chip. A core that
    ends on a document word is not said twice (_DOC_WORD_END) where the shorter chip is still read as one."""
    core = logs_chip_core(request)
    stem = _DOC_WORD_END.sub("", core).strip()
    for chip in ((logsdocs.related_chip(stem),) if stem and stem != core else ()) + (logsdocs.document_chip(core),):
        # A chip that, pressed, would not reach the documents would be a promise the gateway does not keep.
        if logs_document_shape(chip) == logsdocs.CHIP:
            return chip
    return ""


# The request words a chip back to the lines drops: only the request itself ("알려줘", "보여줘", "?"). The asking words that are
# part of the question stay -- "vCenter 로그 파일 경로 어디야 로그에서 찾아줘", not "… 경로 어디 로그에서 찾아줘" (R782r3-6).
_REQUEST_TAIL = re.compile(r"(?:(?:좀\s*)?(?:알려|보여|찾아|가르쳐|설명해)\s*(?:줘요|줘|주세요|줄래요|줄래|주실래요|주라)|좀|please|[\s?？.!~])$", re.I)


def logs_lines_chip(request: str) -> str:
    """The chip back to this environment's lines under a document answer to `request`, or "" when the sentence has no log
    word: pressed from vcenter_query or nsx_query such a chip is not Logs' (_logs_docs), and the gateway offers no chip
    that goes somewhere else by the tool it is pressed with."""
    text = (request or "").strip()
    core = logsdocs.chip_core(text)
    rest = core if core is not None else text
    while True:
        cut = _REQUEST_TAIL.sub("", rest)
        if cut == rest:
            break
        rest = cut
    rest = rest.strip()
    return logsdocs.procedure_chip(rest) if rest and _LOG_WORD.search(rest) else ""


def _logs_docs_chip(c: _Call) -> Optional[Route]:
    """The documents chip pressed (logsdocs.CHIP), before _kb_howto: the chip's own route, so its answer is the documents'
    page or "찾지 못했습니다" whichever rung would read its words -- _kb_howto's KB_HOWTO passed vCenter's not_available_yet
    to "how to find failed logins 문서에서 찾아줘". Below Operations' alert rungs (a chip never carries an alert word)."""
    if c.source in ("logs_query", "vcenter_query") and logsdocs.chip_core(c.request) is not None:
        return _logs_docs(c)
    return None


# What a chip of a document answer carries: the article or the page it opens ("KB 312194 요약해줘", "VCF 9.1 문서 p.5682 요약해줘",
# "Use Log Assist … (p.5346) 보여줘", "KB 312194 · Cause"), or bare "관련 문서".
_DOC_REF = re.compile(r"(?<![\w./{}-])kb\s*\d{4,}(?![\w.-])|(?<![\w.])p\.\s*\d{1,5}(?![\w.])", re.I)
_RELATED_DOCS = re.compile(r"^\s*관련\s*(?:된\s*)?문서(?:는|도|가)?$|^\s*related\s+(?:docs?|documents?|articles?)$", re.I)


def _logs_doc_ref(c: _Call) -> Optional[Route]:
    """A chip of the document answer logs_query just handed out, asked of logs_query again (review R782r3-4): with this
    route vCenter's and NSX's pages are answers of a logs_query call, and a model that pressed "KB 326327 요약해줘" with the
    tool it had just used got Logs' 24-hour summary. Only when a document product gave the last answer, and only what names
    a page or an article (or bare "관련 문서"); with 로그 or a named object in it ("esx08 로그에 나온 KB 318050", "KB 318050 관련
    로그 보여줘") it may ask for this environment's lines and stays Logs' -- as does everything when the product declines
    (FALL_BACK_ON_REFUSAL). Below _kb_followup, which opens the KB a Logs answer named."""
    if c.source != "logs_query" or c.last_product not in ("vcenter", "nsx") or not logsdocs.enabled():
        return None
    docs = f"{c.last_product}_query"
    if docs not in c.mounted_tools or _DOC_IN_LINES.search(c.request) or "로그" in c.request or object_name(c.request):
        return None
    if _DOC_REF.search(c.request) or _RELATED_DOCS.search(_asking_words_off((c.request or "").strip())):
        return [(docs, LOGS_DOC_REF)]
    return None


def _logs_docs(c: _Call) -> Optional[Route]:
    """A clear procedure asked of logs_query, or the documents chip pressed, goes to the documents (logs_document_shape,
    #766 L-14): NSX's subjects to nsx_query, the rest to vcenter_query, whose bundle also carries the VCF Operations for
    Logs pages. The name is dropped, as for any how-to (LOGS_DOCS and LOGS_DOCS_CHIP in _DROP_NAME). The chip asked of
    vcenter_query asks vcenter_query itself, so a `name` the model lifted does not turn it into that object's state.
    Every other sentence is left to the rungs below and to Logs (the line and chip are added after Logs answers)."""
    if c.source not in ("logs_query", "vcenter_query", "nsx_query"):
        return None
    shape = logs_document_shape(c.request)
    if c.source != "logs_query":
        if shape == logsdocs.CHIP and c.source == "vcenter_query":
            # Asked of the documents' own tool: asked again by its core -- vCenter reads "<…> 방법 문서에서 찾아줘" as a bare
            # follow-up ("어떤 문제의 해결 방법인지", no_previous_question) and redirects "<…> 로그 어떻게 봐" to Logs, whose
            # summary the user already had; the core alone is its document search (LOGS_DOCS_CHIP in _forward).
            return [(c.source, LOGS_DOCS_CHIP)]
        lines = logsdocs.lines_core(c.request)
        if (lines is not None and "logs_query" in c.mounted_tools and _LOG_WORD.search(lines)
                and logs_document_shape(lines) in (logsdocs.DOCUMENTS, logsdocs.COMPONENT, logsdocs.AMBIGUOUS)):
            # The chip back to the lines, asked of the documents' tool (vCenter's or NSX's -- NSX answered it with the same
            # page again, R782r3-4): a how-to about logs, as every sentence the chip is offered under is. Not any procedure:
            # "VM 생성 방법 로그에서 찾아줘" has no log in it and is vCenter's KB as on main (R782r3-6).
            return [("logs_query", LOGS_LINES_CHIP)]
        return None
    if shape not in (logsdocs.DOCUMENTS, logsdocs.COMPONENT, logsdocs.CHIP):
        return None
    docs = "nsx_query" if _NSX_WORD.search(c.request) or _NSX_ONLY.search(c.request) else "vcenter_query"
    if shape == logsdocs.COMPONENT:
        # Only when the middleware asks on behalf of the marked call (_log_component_named says why), and only vCenter:
        # kb/nsx has no operations note, so an NSX word's where sentence has no rows to be answered with and stays Logs'.
        named = _log_component_named.get() and docs == "vcenter_query" and docs in c.mounted_tools
        return [(docs, LOGS_WHERE)] if named else None
    if docs not in c.mounted_tools:
        if shape == logsdocs.DOCUMENTS or "vcenter_query" not in c.mounted_tools:
            return None
        docs = "vcenter_query"              # the chip was pressed for the documents: the ones mounted, not Logs' summary again
    return [(docs, LOGS_DOCS if shape == logsdocs.DOCUMENTS else LOGS_DOCS_CHIP)]


# The five sentence-shape rungs that follow (chart follow-up, slowdown, incident, issues, NSX subject) each
# answer alone. Their order is the order they were added, not a priority: the shapes exclude one another,
# and a new one must keep that -- a chart follow-up has no name (charts.base_question) while a slowdown
# sentence needs one; a slowdown sentence has no cause/ranking word (_SLOWDOWN_NOT) while an incident
# needs a cause (_CAUSE); the issues summary has no name and none of the subjects that own a route;
# the NSX subject is unnamed and its words (_NSX_ONLY, _NSX_WORD) are refused by the other four.
# Why they sit here at all: asked of a tool that is not the answer's (logs_incident, 159 2026-10-30:
# "db-01 언제부터 느려졌는지 모르겠어"), nothing below would move them and the wrong tool answered.


def _chart_followup(c: _Call) -> Optional[Route]:
    """"진행 중 알림 간트 차트로 그려줘", "로그 패턴 원형 그래프로 그려줘": the chips a table answer left when
    its charts did not fit the cap (charts.py). The chart is drawn from the base question's answer."""
    if charts.enabled() and charts.kind_of(c.request) and charts.base_question(c.request, c.mounted_tools):
        return [(charts.ROUTE, "chart follow-up")]
    return None


def _chart_bare(c: _Call) -> Optional[Route]:
    """A bare "원형 차트로 보여줘" with a chart of that kind drawn in the last 15 minutes: that chart (11-02)."""
    if (charts.enabled() and charts.bare_chart_ask(c.request)
            and charts.recent_any(charts.kind_of(c.request)) is not None):
        return [(charts.ROUTE, "chart follow-up")]
    return None


def _slowdown(c: _Call) -> Optional[Route]:
    """"<vm> 어제 15시부터 느려졌어", "언제부터 느려졌는지 모르겠어", "다음 변화점 보여줘": Operations'
    slowdown answer, the sentence unchanged (slowdown.py / slowchart.py), from whichever tool."""
    if (c.source in QUERY_TOOLS or c.source.startswith("logs_") or c.source.startswith("ops_")) \
            and slowdown_route(c.source, c.request, c.args, c.mounted_tools):
        return [("ops_query", "slowdown")]
    return None


def _incident(c: _Call) -> Optional[Route]:
    """A cause question about one object: vCenter's state and alarms, Operations' alerts and the logs
    in one answer (incident.py), whichever tool the model picked -- before the logs rungs below,
    which would send it to logs_incident alone."""
    if incident_target(c.source, c.request, c.args, c.mounted_tools):
        return [(incident.ROUTE, "incident analysis")]
    return None


# "vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?" (159, 2026-11-11): the model sent it to logs_incident, which read the
# compute cluster of the same name ("no severe alert on the cluster") and then its hosts' logs, while the vSAN object
# had two CRITICAL alerts -- the colour's basis. A health colour is Operations' own: the ACTIVE alerts on that object,
# which ops_query reads (the vSAN cluster object when the sentence says vSAN; a quoted name whole). An ESXi host's
# colour goes to the merged analysis (_incident, above); any other named object's colour goes to ops_query, whichever
# query or logs tool the model picked. nsx_query keeps its own: NSX objects have NSX's own alarms. Log, change and
# how-to sentences keep their routes (_COLOUR_NOT, is_how_to). An alert or metric word does not: "ks-mgmt-cl01 알림
# 때문에 왜 RED야?" is answered by the ACTIVE alerts behind the colour, which is this route (#659 G-05).
# _INCIDENT_NOT is too wide here: it sends vSAN and alert sentences away from the merged host analysis, and those
# are exactly the colours Operations explains.
# From vcenter_query only the Operations chip shapes move (a quoted name, a vSAN object, or Operations answered
# last): vCenter has its own alarm colours (triggeredAlarmState) for a VM or host asked about in its own terms.
# The shapes are Operations' own rule for its target (product_mcp.tools _health_reason_target and
# _names_the_vsan_object, #524 B review P2-1/P2-2): a quote counts only when nothing outside it names an object
# (operators quote the alert name: "web01 VM 이 'CPU usage' 알람 때문에 왜 빨간색이야?"), and vSAN only when it is
# attached to the name and is not the cause or said to be fine ("ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데",
# "ks-mgmt-cl01 vSAN 때문에 왜 RED야?"). Anywhere in the sentence, those moved vCenter's own colours (#557 2-1, G-03).
_COLOUR_NOT = re.compile(
    r"로그|logs?\b|syslog|기록|이벤트|events?\b|"
    r"변경|바뀐|바뀌|바꾼|바꿨|수정|changed?\b|modif|"
    r"해결|조치|kb\b|문서|가이드|guide|방법|절차|비교|compare", re.I)
_VSAN_WORD = re.compile(r"vsan", re.I)
_QUOTED_NAME = re.compile(r"['\"“‘「][^'\"”’」]{2,80}['\"”’」]")
# Operations' _VSAN_NOT_IT, character for character (test_incident compares the two strings): a vSAN that is the cause
# or is said to be fine is not the object asked about. Widening it is a follow-up with B (#683 was cut back to main's rule
# after three review rounds each found new neighbours lost -- #659 G-43).
_VSAN_NOT_IT = (r"(?!\s*(?:은|는|이|가|도)?\s*(?:정상|문제\s*없|괜찮|멀쩡|green|초록|녹색|때문|탓|문제|영향|으로\s*인)"
                r"|\s*(?:(?:클러스터|cluster|health|헬스)\s*)?(?:is\s+|looks?\s+|seems?\s+)+(?:fine|ok|okay|healthy|good|green)(?![a-z])"
                r")")
# (#830 G-43) Before the name, and in the widened branch after it, only the English said-fine forms ("vSAN x looks fine but").
# #832 review Q832-1: the Korean ones (정상·괜찮 after 클러스터/health/상태 or the name) also took "정상 아님", "정상이었는데",
# "정상인지" -- 21 questions about the vSAN object, the same way #683 was cut back three times. Those are main's.
_VSAN_SAID_FINE = (r"(?!\s*(?:is\s+|looks?\s+|seems?\s+)+(?:fine|ok|okay|healthy|good|green)(?![a-z])"
                   r")")


def _names_the_vsan_object(text: str, name: str) -> bool:
    """vSAN attached to the name ("vSAN 클러스터 (x)", "x 의 vSAN 이 왜", "x(vSAN)"), not the cause or said to be fine.
    A copy of Operations' ToolService._names_the_vsan_object; test_incident runs both on the same sentences."""
    if not name:
        # No name: Operations has no target rule for it -- "vSAN 클러스터 왜 빨간색이야?" moved there came back as a raw
        # resource list (#683 review R683-2). It stays with the tool the model picked.
        return False
    who = re.escape(name)
    before = (r"(?<![a-z])vsan\s*(?:클러스터|cluster)?\s*[(（\[]?\s*['\"“‘「]?" + who + r"(?![A-Za-z0-9_\-])"
              r"(?=(?P<shut>\s*['\"”’」]?\s*[)）\]]?))(?P=shut)" + _VSAN_SAID_FINE)
    after = (r"(?<![A-Za-z0-9_.\-])" + who + r"\s*[)）\]]?\s*(?:의\s*)?[(（\[]?\s*vsan(?![a-z])(?:\s*(?:클러스터|cluster))?"
             + _VSAN_NOT_IT)
    return bool(re.search(before, text, re.I) or re.search(after, text, re.I))


def _ops_colour_shape(text: str, name: str) -> bool:
    """The Operations chip shapes: a quoted name with no name outside it, or the vSAN object (see above)."""
    quoted = _QUOTED_NAME.search(text)
    if quoted and not sentence_names(text[:quoted.start()] + " " + text[quoted.end():]):
        return True
    return bool(_VSAN_WORD.search(text)) and _names_the_vsan_object(text, name)
_VCENTER_WORD = re.compile(r"vcenter|v\s*센터|브이센터", re.I)


def asks_health_colour(source: str, request: str, args: Dict[str, Any], mounted_tools: Set[str],
                       last_product: Optional[str] = None) -> bool:
    """A "why is <object> RED/YELLOW" sentence that ops_query answers from the object's ACTIVE alerts."""
    text = request or ""
    if source in ("ops_query", "nsx_query") or "ops_query" not in mounted_tools:
        return False
    if not (_COLOUR_ASK.search(text) and _CAUSE.search(text)):
        return False
    if _COLOUR_NOT.search(text) or is_how_to(text):
        return False
    name = _target_name(args).strip() or _sentence_name(text)
    if name and _ESX_NAME.match(name):
        return False                     # an ESXi host: the merged analysis, or the tool the model picked
    ops_shape = _ops_colour_shape(text, name)
    if source == "vcenter_query" and not (ops_shape or last_product == "ops"):
        return False
    return bool(name or ops_shape or _VCENTER_WORD.search(text))


def _vm_lb(c: _Call) -> Optional[Route]:
    """"web01 VM 이 붙은 로드밸런서 상태": one VM by its name beside a load-balancer word -- vCenter's guest address and
    Avi's pools with that address as a server in one answer (vmlb.py, #959 A-01). Asked of vCenter or of Avi; only
    where both are mounted. vCenter alone knew the VM and not Avi; Avi alone had no service of that name."""
    if (c.source not in ("vcenter_query", "avi_query") or "avi_query" not in c.mounted_tools
            or "vcenter_query" not in c.mounted_tools):
        return None
    if vmlb.asks(c.request, c.target_name.strip()):
        return [(vmlb.ROUTE, "vm load balancer")]
    return None


def _vcenter_colour(c: _Call) -> Optional[Route]:
    """"왜 vc가 레드야": the vCenter by the word, no object named -- Operations' colour basis for the mounted vCenter and
    vCenter's triggered alarms side by side (vccolour.py, demo 11-19). Operations alone answered no_match."""
    if c.source == "nsx_query" or "ops_query" not in c.mounted_tools or "vcenter_query" not in c.mounted_tools:
        return None
    if vccolour.asks(c.request, c.target_name.strip(), bool(sentence_names(c.request or ""))):
        return [(vccolour.ROUTE, "vcenter colour")]
    return None


def _health_colour(c: _Call) -> Optional[Route]:
    """The health colour of a named object: Operations' alerts on it (see asks_health_colour)."""
    if asks_health_colour(c.source, c.request, c.args, c.mounted_tools, c.last_product):
        return [("ops_query", "health colour")]
    return None


def _vmotion_summary(c: _Call) -> Optional[Route]:
    """"vMotion 현황", "vMotion 문제 있어?": Operations' counts and vMotion alerts with vCenter's failed tasks and VMkernel table in
    one answer (vmotionsum.py, #957 G-68). Before the issues rung: "vMotion 문제 있어?" was the whole fleet's issues summary.
    From the query tools and logs_query (as issues), with vCenter and Operations both mounted -- one alone is its own answer."""
    if (c.source not in ("vcenter_query", "ops_query", "logs_query") or "ops_query" not in c.mounted_tools
            or "vcenter_query" not in c.mounted_tools):
        return None
    if vmotionsum.asks(c.request, c.target_name):
        return [(vmotionsum.ROUTE, "vmotion summary")]
    return None


VMOTION_FAILED = "failed vmotion"


def _vmotion_failed(c: _Call) -> Optional[Route]:
    """"실패한 vMotion 있어?" asked of ops_query (158, 12-28) was "모르는 질문": Operations counts vMotions, the failed tasks are vCenter's
    (its own judgement, backends.vcenter_lists_failed_vmotion). A VM's name goes along; one the sentence does not have stays."""
    name = c.target_name.strip()
    if (c.source.startswith("ops_") and "vcenter_query" in c.mounted_tools
            and (not c.named or name and name.lower() in c.request.lower())
            and backends.vcenter_lists_failed_vmotion(c.request, name)):
        return [("vcenter_query", VMOTION_FAILED)]
    return None


def _logs_password(c: _Call) -> Optional[Route]:
    """"비밀번호 만료된 계정 보여줘" asked of logs_query -- the main-issues summary's own chips, pressed with the tool that
    summary came from (#1096 QA F2) -- was Logs' search of lines with those words, not the accounts the summary named.
    The same sentence asked of vcenter_query or ops_query reaches Operations' table (vCenter hands it on); from logs_query
    it goes there too. Only the closed sentence (issues.asks_password_accounts): a log search ("비밀번호 만료 로그 찾아줘")
    stays Logs'. No `name`: the table is the fleet's, and a name the model put there is Logs' object, not an account.
    BRCM_ISSUES_PASSWORD=off promises no password call to Operations, so it leaves the sentence to Logs as on main."""
    if (c.source == "logs_query" and "ops_query" in c.mounted_tools and not c.named
            and issues.passwords_enabled() and issues.asks_password_accounts(c.request)):
        return [("ops_query", LOGS_PASSWORD)]
    return None


def _issues(c: _Call) -> Optional[Route]:
    """The fleet's main issues with no object named: Operations' ACTIVE alerts, the week's log patterns
    and vCenter's alarms in one answer (issues.py). BRCM_ISSUES=off leaves the sentence where it was."""
    if issues.enabled() and asks_for_issues(c.source, c.request, c.args, c.mounted_tools):
        return [(issues.ROUTE, "issues summary")]
    if issues_pick(c.source, c.request, c.args, c.mounted_tools) is not None:
        return [(issues.ROUTE, "issues summary of one infrastructure")]
    return None


def _infra(c: _Call) -> Optional[Route]:
    """"VMware 인프라 현황 보여줘", "7버전 환경 보여줘", "VCF 인프라 항목별 현황", "ks-vcs7 인프라 현황 보여줘":
    the list of the registered infrastructures (two or more), those of one kind, or one of them item by
    item (infra.py, 2026-11-14). From the query tools (not nsx_query) with vcenter_query mounted; a named
    object refuses unless it is an infrastructure -- the one the sentence names, or the one a plain
    "인프라 현황 보여줘" is about. "VMware 인프라 현황" with one infrastructure registered stays Operations' fleet
    picture; plain "VCF 인프라 현황" is the VCF infrastructure's answer under that picture since 11-17 (infra.FLEET).
    BRCM_INFRA=off leaves the sentence where it was."""
    if infra.enabled() and c.source in ("vcenter_query", "ops_query") and "vcenter_query" in c.mounted_tools:
        scope = infra.asks_for_infra(c.request, c.target_name)
        if scope == infra.FLEET:
            # "VCF 인프라 현황": Operations' own answer until 11-17. When no vCenter answers, the merge gives the
            # sentence back (infra.Unanswered) and it goes where it went on main -- the routes the later rungs give.
            rest = _rungs_after(_infra, c)
            return [(infra.ROUTE, f"infra overview ({scope})")] + list(rest)
        if scope:
            return [(infra.ROUTE, f"infra overview ({scope})")]
    return None


def _ops_own(c: _Call) -> Optional[Route]:
    """A subject only Operations answers, asked of another product's tool (opsown.py, #1164): a host that dropped off in a
    period, the HA admission control choice here, a failed upgrade precheck, vGPU per host, rightsizing, the alert
    definitions. After the merged analysis (a host's fault now is its answer) and before the logs rungs, which took the
    precheck. Operations' refusal is the answer (opsown.TOPIC says why), so asked of ops_query the precheck stays there.
    A legacy vCenter's sentence stays: Operations reads only the mounted one. Behind it stand the routes of the sentence
    without Operations, for when it cannot be reached (opsown.unreachable) or does not answer in time."""
    if "ops_query" not in c.mounted_tools:
        return None
    why = opsown.route(c.source, c.request, c.target_name)
    if not why or targets_mod.legacy_named(targets_mod.configured(), c.request, c.target_name):
        return None
    if c.source.startswith("ops_"):
        return [] if why == opsown.PRECHECK else None
    return [("ops_query", why), *_pre_route(c.source, c.request, c.args, c.last_product, set(c.mounted_tools) - {"ops_query"}, c.last_kb)]


def _capacity(c: _Call) -> Optional[Route]:
    """"클러스터별 남은 용량 얼마나 돼?", "ks-mgmt-cl01 에 VM 몇 대 더 올릴 수 있어?" asked of vcenter_query
    came back as the cluster list / 15 VMs (A's M2 on #150): Operations' capacity answer (headroom,
    runway, VMs more), the sentence unchanged. Not with a datastore word: the datastore list and its
    free space are vCenter's (asks_datastore_space_list below)."""
    if not c.source.startswith("ops_") and "ops_query" in c.mounted_tools and asks_ops_capacity(c.request):
        return [("ops_query", CAPACITY)]
    return None


def _cluster_list(c: _Call) -> Optional[Route]:
    """"클러스터 목록/현황/조회" asked of Operations (demo rehearsal, 2026-10-30): vCenter's clusters sweep
    (hosts, VMs, CPU, memory, DRS, HA, status; #142). A capacity, usage, trend or vSAN question stays."""
    if (c.source.startswith("ops_") and "vcenter_query" in c.mounted_tools and not c.named
            and re.search(r"클러스터\s*(?:목록|현황|조회|리스트|정보|전체)", c.request)
            and not re.search(r"용량|사용률|사용량|추이|예측|남은|여유|runway|vsan|k8s|kubernetes|vks|supervisor|알림|알람|구성도|토폴로지|관계",
                              c.request, re.I)
            # "NSX edge 클러스터 현황" is the edge clusters, NSX's (A's review of #111); the next rung takes it.
            and not _NSX_WORD.search(c.request)):
        return [("vcenter_query", "cluster list")]
    return None


# vSphere's hosts asked for as a list, or their connection, power or maintenance state, and nothing else (#953 C-06). An
# allow-list: what is left of the sentence once these words are gone has to be empty, so an object's name, an NSX word
# ("NSX 호스트 목록", "호스트 스위치 모드"), a cause, a how-to or a thing to do ("호스트 연결해줘") keeps its own way.
_HOST_LIST_SUBJECT = re.compile(r"호스트(?:들)?|(?<![a-z])hosts?(?![a-z])", re.I)
_HOST_LIST_WORDS = re.compile(
    # The state left out, right behind its own word ("유지보수 모드 아닌 호스트", "유지보수 모드인 호스트 빼고"): "호스트 말고 …" asks for no hosts.
    r"(?<=모드)\s*(?:인|이|가)?\s*(?:것|거)?\s*(?:아닌|빼고|제외하고|말고(?!\s*도))|"
    r"목록|리스트|현황|몇\s*대(?:야|예요|인가요|인지|나)?|연결|접속|전원|파워|상태|유지\s*(?:보수|관리)|메인터넌스|모드|중인|켜진|꺼진"
    r"|(?:끊긴|끊어진|인)(?:\s*(?:것|거|게))?|있(?:어요?|나요?|는지|습니까)"
    r"|(?:(?:조회|확인|정리)(?:\s*해)?\s*)?(?:보여\s*|알려\s*|뽑아\s*)?(?:줘요?|주세요|줄래요?)|조회|확인"
    r"|(?<![a-z])(?:list|show|get|connection|connected|disconnected|power(?:ed)?|state|states|status|maintenance|mode"
    r"|how\s+many|are\s+there)(?![a-z])", re.I)
_HOST_LIST_FILL = re.compile(
    r"(?<![a-z])(?:esxi?|vsphere|vcenter|me|the|all|of|and|with|their|in|its|please)(?![a-z])|전체|모든|모두|전부|현재|지금|각"
    r"|그리고|및|이랑|랑|하고|[과와의을를은는이가도에]|[\s?.!,~·]+", re.I)
# "연결된 호스트", behind an NSX answer as well the hosts connected to that segment.
_JOINED_HOSTS = re.compile(r"(?:연결|접속)\s*(?:된|되는|(?:돼|되어)\s*있는)|(?<![a-z])(?<!not )(?<!not-)connected(?![a-z])", re.I)


def asks_host_list(request: str) -> bool:
    """The vSphere hosts, or their connection / power / maintenance state, and nothing else (see _HOST_LIST_WORDS). "이 호스트들
    목록" leans on the answer before it, whose product the model picked."""
    if re.match(r"\s*이\s*호스트", request or ""):
        return False
    # "응답 없는 호스트 있어?", "연결 안 된 호스트 빼고 보여줘": the condition vCenter picks its hosts by, as vCenter reads it.
    if not _JOINED_HOSTS.search(request or "") and backends.vcenter_picks_hosts_by_connection(request or ""):
        return True
    rest, hosts = _HOST_LIST_SUBJECT.subn(" ", request or "")
    rest, asked = _HOST_LIST_WORDS.subn(" ", rest)
    return bool(hosts and asked) and not _HOST_LIST_FILL.sub("", rest)


# Asked of an Operations tool, only the states vCenter alone has: its list there is names and health, and "호스트 목록", "호스트 상태"
# stay its. "호스트 전원" alone may be the watts Operations measures, and "호스트 연결 끊김" its record of the past disconnects.
_HOST_STATE = re.compile(r"유지\s*(?:보수|관리)|메인터넌스|(?<![a-z])maintenance(?![a-z])|(?:연결|접속|전원|파워)\s*상태|켜진|꺼진"
                         r"|(?<![a-z])(?:connection|power)\s+stat(?:e|us)(?![a-z])", re.I)
_HOST_CUTS = re.compile(r"끊(?:김|어짐)(?!\s*상태)", re.I)
_HOST_KIND_NAME = re.compile(r"(?:esxi?\s*)?(?:호스트(?:들)?|hosts?|hostsystem)|esxi?|all|전체|\*", re.I)


def asks_host_state(request: str) -> bool:
    """The hosts by their maintenance, connection or power state now, and nothing else (asks_host_list's allow-list): a
    period, a history or a cause is a word outside it, so "지난주 끊긴 호스트" and "연결 끊긴 원인" stay with Operations (#1164)."""
    text = request or ""
    return (asks_host_list(text) and not _HOST_CUTS.search(text)
            and bool(_HOST_STATE.search(text) or backends.vcenter_picks_hosts_by_connection(text)))


# vCenter picks its hosts by "유지보수" and does not by these two: "메인터넌스 모드인 호스트 있어?" was "호스트 4대를 표시합니다", with no mode in the
# table (QA of this rung).
_MODE_BY_OTHER_WORDS = re.compile(r"유지\s*관리|메인터넌스", re.I)


def host_list_question(request: str) -> str:
    """The sentence vCenter is sent for the hosts by their state (_MODE_BY_OTHER_WORDS)."""
    return _MODE_BY_OTHER_WORDS.sub("유지보수", request)


def _host_list(c: _Call) -> Optional[Route]:
    """"ESXi 호스트 목록이랑 연결 상태 보여줘" asked of nsx_query (#953 C-06). NSX hands a VM, datastore or cluster list on by its
    own table of topics, but reads its documents first, and the hosts' sentences are close enough to one: "문서에서 해당 내용을
    찾지 못했습니다", or KB 380439 on the exclusion list for "호스트 목록 보여줘". vCenter was asked beside it, and its host table
    dropped as no document (_other_documents). The hosts are vCenter's; NSX's own are the transport nodes, by that name. It
    moves right after their table too: NSX has no answer to "연결 끊긴 호스트 있어?" there but a KB about something else (QA of #1178)."""
    if c.source == "nsx_query" and "vcenter_query" in c.mounted_tools and not c.named and asks_host_list(c.request):
        return [("vcenter_query", HOST_LIST)]
    # 158, 12-28: "유지보수 모드인 호스트 있어?" asked of ops_query was a miss the model read out as "none", and "연결 끊긴 호스트 있어?" the
    # disconnect alarms of 30 days. Operations has neither state.
    if _from_ops(c, _HOST_KIND_NAME) and asks_host_state(c.request):
        return [("vcenter_query", HOST_LIST)]
    return None


def _from_ops(c: _Call, kind: "re.Pattern[str]") -> bool:
    """Asked of an Operations tool with vCenter mounted, about no object: no `name`, or the kind itself in it (`kind`), which a
    model fills in and _DROP_NAME leaves behind. `metric`, `kind` and `top` of ops_top_n never travel (_forward)."""
    return (c.source.startswith("ops_") and "vcenter_query" in c.mounted_tools
            and (not c.named or bool(kind.fullmatch(c.target_name.strip()))))


# "메모리를 가장 많이 할당받은 VM 5개는?" asked of ops_top_n (158, 12-28) was the usage-% ranking: Operations ranks what a VM uses, the size
# it was given is vCenter's. Whole sentences: 할당 beside anything else ("할당량 대비 사용률", "할당된 호스트", a cluster) stays.
_VM_WORD = r"(?:vms?|가상\s*머신)(?:들)?"
_MOST = r"(?:가장|제일)"
_GIVEN = r"할당\s*(?:받은|된|한)"
_COUNT = r"(?:\s*(?:상위|top)?\s*\d{1,2}\s*(?:개|대)?)?"
_SHOWN = (r"(?:\s*(?:은|는|을|를|이|가))?(?:\s*(?:목록|리스트|순위))?(?:\s*(?:뭐야|뭐예요|무엇인가요|(?:좀\s*)?(?:보여|알려|찾아)\s*(?:줘요?|주세요|줄래요?)))?"
          r"\s*[?.!]*\s*")
_VM_ALLOCATED = re.compile(
    rf"\s*(?:(?P<a>메모리|램|v?cpu|디스크)\s*(?:를|을)?\s*{_MOST}\s*많이\s*{_GIVEN}\s*{_VM_WORD}{_COUNT}"
    rf"|{_MOST}\s*많은\s*(?P<b>메모리|램|v?cpu)\s*(?:를|을)\s*{_GIVEN}\s*{_VM_WORD}{_COUNT}"
    rf"|(?P<c>메모리|램|v?cpu|디스크)\s*할당량\s*(?:이|은)?\s*{_MOST}\s*(?:큰|많은)\s*{_VM_WORD}{_COUNT}"
    rf"|(?P<d>메모리|램|v?cpu)\s*할당량\s*(?:상위|top)\s*\d{{1,2}}\s*(?:개|대)?\s*(?:의\s*)?{_VM_WORD})"
    rf"(?P<stores>\s*(?:와|과|랑|이랑|하고)?\s*(?:그|각)?\s*(?:{_VM_WORD})?\s*(?:이|가)?\s*(?:쓰는|사용하는|사용\s*중인|있는|의)?\s*데이터\s*스토어)?{_SHOWN}", re.I)
# "VM 디스크 할당 용량 상위 5개", "디스크 큰 VM 5개" (159, 12-29) were rankings by CPU usage: no metric was read. The same shapes as Operations'
# own asked_shapes.disk_allocation, which refuses them when it stands alone.
_VM_DISK_SIZE = re.compile(
    rf"\s*(?:{_VM_WORD}\s*(?:의|중(?:에서?|에)?)?\s*)?(?:(?P<sized>(?:디스크\s*)?(?:할당|프로비저닝)(?:된|한|받은)?\s*(?:디스크\s*)?(?:용량|크기|량)?|디스크\s*(?:용량|크기))|디스크)\s*(?:이|가)?\s*"
    rf"(?:(?:{_MOST}\s*)?(?:큰|(?(sized)(?:많은|높은)|(?!)))\s*{_VM_WORD}(?:\s*(?:상위|top)?\s*\d{{1,2}}\s*(?:개|대)(?!\s*(?:이상|이하|초과|미만|넘|월)))?"
    rf"|(?(sized)(?:상위|top)\s*\d{{1,2}}\s*(?:개|대)?(?:\s*(?:의\s*)?{_VM_WORD})?|(?!))){_SHOWN}", re.I)
_VM_KIND_NAME = re.compile(r"(?:vms?|가상\s*머신|virtual\s*machines?|all|전체|\*)", re.I)


def asks_vm_allocation(request: str) -> str:
    """"memory", "cpu" or "disk" when the whole sentence ranks the VMs by what they were given, else ""."""
    text = re.sub(r"\s+", " ", request or "").strip()          # blank patterns in a row go back over a run of blanks for seconds
    if len(text) > 120:
        return ""
    found = _VM_ALLOCATED.fullmatch(text)
    if not found:
        sized = _VM_DISK_SIZE.fullmatch(text) and re.search(_VM_WORD, text, re.I) and re.search(r"디스크|프로비저닝", text)
        return "disk" if sized else ""
    what = next(v for v in (found["a"], found["b"], found["c"], found["d"]) if v).lower()
    what = "disk" if what == "디스크" else "cpu" if what.endswith("cpu") else "memory"
    return "" if found["stores"] and what != "disk" else what


def vm_allocation_question(request: str) -> str:
    """The sentence vCenter is sent. It sorts by the given disk only in the table with the datastores ("전체 188대 중 15대를 표시합니다.
    … 조건으로 적용하지 않았습니다" without them), so a disk ranking asks for that table; the rest travel as written."""
    if asks_vm_allocation(request) != "disk" or _DS_WORD.search(request.replace("데이터 스토어", "데이터스토어")):
        return request
    count = re.search(r"\d{1,2}", request)
    return f"디스크를 가장 많이 할당받은 VM {count.group(0) if count else 5}개와 그 VM들이 쓰는 데이터스토어"


def _vm_allocated(c: _Call) -> Optional[Route]:
    """See _VM_ALLOCATED. "메모리 많이 쓰는 VM" has no 할당 and is Operations' as before."""
    if _from_ops(c, _VM_KIND_NAME) and asks_vm_allocation(c.request):
        return [("vcenter_query", VM_ALLOCATED)]
    return None


# vCenter's errors that say it was not read, for the sentences of 12-28 that another tool was asked. A refusal ("no_match") or "none" is an answer.
_VCENTER_NOT_READ = ("request_failed", "vim_request_failed", "vim_unavailable", "query_failed", "license_read_failed", "license_assignments_failed")


def vcenter_unread(why: str, source: str, request: str, payload: Optional[Dict[str, Any]]) -> str:
    """Why vCenter could not be read, where Operations may know the fact itself: "연결 끊긴 호스트 있어?" with vCenter down lost its
    "esx11 … 아직 복구 안 됨" (QA, 12-28). Then the chosen tool is asked, and answers if it knows (operations_knows). "" for the rest of
    that day's routes, whose failure stands: Operations' "0건" of the maintenance mode, its list of every host for the evaluation licence,
    "0개" for the STS certificate and its usage ranking for the allocated size all read as an answer."""
    ours = (why == VMOTION_FAILED or why == DATASTORE_USAGE and asks_datastore_free_now(request)
            or why == HOST_LIST and source.startswith("ops_") and not _IN_MODE_SAID.search(request))
    if not ours or not isinstance(payload, dict):
        return ""
    if payload.get("error") in _VCENTER_NOT_READ:
        return str(payload["error"])
    status = payload.get("status")
    return f"HTTP {status}" if isinstance(status, int) and (status in (401, 403) or status >= 500) else ""


_IN_MODE_SAID = re.compile(r"유지\s*(?:보수|관리)|메인터넌스|maintenance", re.I)
# What an answer of Operations to those three has in it when it is one. Its names of every host ("응답 없는 호스트 있어?"), its GB for the %
# asked and a ranking by the metric the model picked have not. "vCenter disconnect 알람 0건" neither: with vCenter unread, no alarm is not
# "every host is connected".
_OPERATIONS_KNOWS = {HOST_LIST: re.compile(r"vCenter disconnect(?![^\n]*알람 0건)", re.I), DATASTORE_USAGE: re.compile(r"\d\s*%\s*(?:미만|이하|이상|초과)"),
                     VMOTION_FAILED: re.compile(r"vmotion[^\n]*(?:실패|fail)|(?:실패|fail)[^\n]*vmotion", re.I)}


def operations_knows(why: str, payload: Optional[Dict[str, Any]]) -> bool:
    """Whether the chosen tool's answer states the fact vCenter could not be read for (_OPERATIONS_KNOWS)."""
    return answered(payload) and bool(_OPERATIONS_KNOWS[why].search(str((payload or {}).get("reply") or "")))


# "네트워크 몇 개야?" asked of nsx_query (158, 12-28) was "이 질문은 NSX 서버가 답하는 항목에 없습니다": NSX counts segments by that name. Only the
# count of all of them; any other word keeps the sentence with NSX.
_NETWORK_COUNT = re.compile(r"\s*(?:(?:현재|지금|전체|우리)\s*)?네트워크\s*(?:가|는|은)?\s*(?:(?:총|모두|전부)\s*)?"
                            r"(?:몇\s*개(?:야|예요|인가요|인지|\s*있(?:어요?|나요?|습니까))?|(?:개수|갯수)(?:는|를|가)?)"
                            r"(?:\s*(?:알려|보여)\s*(?:줘요?|주세요|줄래요?))?\s*[?.!]*\s*", re.I)
_NETWORK_KIND_NAME = re.compile(r"(?:네트워크|networks?|all|전체|\*)", re.I)


def _network_count(c: _Call) -> Optional[Route]:
    """The number of networks asked of nsx_query is vCenter's count (see _NETWORK_COUNT). Operations found nothing of it ("이 질문에 해당하는
    값을 Operations 에서 찾지 못했습니다", #1195)."""
    if ((c.source == "nsx_query" and "vcenter_query" in c.mounted_tools and not c.named or _from_ops(c, _NETWORK_KIND_NAME))
            and _NETWORK_COUNT.fullmatch(c.request)):
        return [("vcenter_query", NETWORK_COUNT)]
    return None


def _nsx_fault(c: _Call) -> Optional[Route]:
    """"NSX 에 오류 난 거 있어?" asked of vcenter_query opened a KB (159, 2026-10-30): an NSX fault question
    with no how-to is NSX's alarm list."""
    if (c.source in ("ops_query", "vcenter_query") and "nsx_query" in c.mounted_tools and not c.named
            and re.search(r"(?<![a-z])nsx(?![a-z])", c.request, re.I)
            # "NSX 현황", "NSX edge 클러스터 현황" asked of Operations or vCenter (A's M1 on #174, review of #111):
            # NSX's one-answer overview (#174), not Operations' objects or vCenter's cluster list.
            and re.search(r"에러|오류|장애|문제|이상|알람|경보|error|alarm|현황|overview", c.request, re.I)
            # A cause question is a document's or an incident's -- except the one NSX answers from its alarm table, each
            # alarm with its own cause: "NSX 알람 원인 알려줘" (#652 admin QA, R652-1). The product decides which sentences
            # those are (nsx_asks_alarm_cause): an alarm, a node or a document named is not one, and stays.
            and not is_how_to(c.request)
            and (not _CAUSE.search(c.request) or backends.nsx_asks_alarm_cause(c.request))):
        return [("nsx_query", "nsx subject")]
    return None


# How NSX Manager's backup is set up and how it stands: on or off, the schedule, the file server (#449).
# Operations answers "NSX Manager 마지막 백업 시각" from its own backup records and, asked for the period or the
# setting, said "not available, look in the NSX console" (159, 2026-11-10); NSX's /cluster/backups/overview has it.
# What moves from Operations or vCenter is the setting itself. The route also answers "NSX 마지막 백업 시각" and "백업 상태" when
# NSX is asked; asked of Operations those are its own backup records (159, 11-10), so the sentence stays there.
_NSX_BACKUP_SETTING = re.compile(r"주기|스케줄|스케쥴|일정|설정|구성|여부|서버|켜져|켜졌|꺼져|활성|schedule|interval|enabled", re.I)


def _nsx_backup(c: _Call) -> Optional[Route]:
    """"NSX Manager 백업 주기/설정 여부" asked of Operations or vCenter is NSX's own backup configuration.
    The route's own words and exclusions decide whether NSX answers it (`nsx_asks_backup_setting`: a how-to, a restore, a
    failure, another product's backup are not); the setting words decide whether it is moved."""
    if (c.source in ("ops_query", "vcenter_query") and "nsx_query" in c.mounted_tools and not c.named
            and _NSX_BACKUP_SETTING.search(c.request) and backends.nsx_asks_backup_setting(c.request)):
        return [("nsx_query", "nsx backup")]
    return None


def _nsx_only(c: _Call) -> Optional[Route]:
    """An NSX-only subject asked of another product's query tool goes to NSX, the sentence unchanged.
    A how-to too: vCenter's bundle has no NSX KB, so "전송 노드 Unknown 해결 방법" answered KB 318642
    there (A's review of #130, L1); nsx_query searches its own documents."""
    if (c.source in ("ops_query", "vcenter_query") and "nsx_query" in c.mounted_tools
            and not c.named and _NSX_ONLY.search(c.request)):
        return [("nsx_query", "nsx subject")]
    return None


# "ks-nsx9-edge-01 어느 호스트에 떠 있어?" asked of nsx_query (159, 12-29) was a KB on the transport node's state: which ESXi host an
# Edge node's VM runs on is vCenter's placement. One name and nothing but the asking.
_ON_WHICH_HOST = re.compile(r"\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:엣지|edge)?\s*(?:노드|node|vm)?\s*(?:은|는|이|가)?\s*(?:지금|현재)?\s*(?:어느|어떤|무슨)\s*(?:esxi?\s*)?호스트\s*(?:에서?|위에)?\s*"
                            r"(?:떠|올라가|올라|돌고|돌아가고|실행\s*중이|배치돼|배치되어|있)?\s*(?:있(?:어(?:요)?|나(?:요)?|니|는지|습니까)|(?:이)?야|인가요)?"
                            r"\s*(?:(?:알려|보여)\s*(?:줘(?:요)?|주세요))?\s*[?.!]*\s*", re.I)
VM_HOST = "vm host"


def _vm_host(c: _Call) -> Optional[Route]:
    """Which host a named VM (an Edge node's is one) runs on, asked of nsx_query: vCenter's."""
    m = _ON_WHICH_HOST.fullmatch(c.request) if c.source == "nsx_query" and "vcenter_query" in c.mounted_tools else None
    if (m and _NAME_WORD.fullmatch(m.group("name")) and not re.fullmatch(r"esxi?-?\d+[a-z]?(?:\..+)?", m.group("name"), re.I) and not _TIER_TOKEN.fullmatch(m.group("name")) and not _IPV4.fullmatch(m.group("name"))
            and (not c.named or c.target_name.strip().lower() == m.group("name").lower())):
        return [("vcenter_query", VM_HOST)]
    return None


# "NSX 인증서 만료일", "NSX 인증서 중 60일 안에 만료되는 것" asked of nsx_query (159, 12-29) opened a KB on another certificate. NSX's are in
# Operations' fleet certificate list. The dates alone: how to replace one is a document's, an alarm on one is NSX's own.
_NSX_CERT_DATES = re.compile(
    r"\s*(?:nsx(?:-t)?(?:\s*(?:manager|매니저))?)\s*(?:의\s*)?인증서(?:들)?\s*(?:의|은|는|이|가|중(?:에서?|에)?)?\s*"
    r"(?:(?:\d{1,3}\s*(?:일|주|개월|달)|한\s*달|이번\s*달)\s*(?:안에|이내(?:에)?|내에?)?\s*)?(?:언제\s*)?"
    r"만료(?:일(?:자)?|\s*(?:날짜|예정일|시점|기한))?\s*(?:되는|될|돼|되나요|예정인?|임박(?:한)?|인|이|은|는|을|를)?\s*(?:인증서|것|거|게)?\s*(?:은|는|이|가|만)?\s*"
    r"(?:언제(?:야|예요|인가요)?|며칠\s*남았(?:어|나요)|있(?:어(?:요)?|나(?:요)?)|(?:알려|보여)\s*(?:줘(?:요)?|주세요)|확인\s*(?:해\s*줘)?|목록)?\s*(?:(?:알려|보여)\s*(?:줘(?:요)?|주세요))?\s*[?.!]*\s*", re.I)
NSX_CERTS = "nsx certificates"


def _nsx_certs(c: _Call) -> Optional[Route]:
    """When NSX's certificates expire, asked of nsx_query: Operations' certificate list (NSX's own server reads none)."""
    if (c.source == "nsx_query" and "ops_query" in c.mounted_tools and not c.named and _NSX_CERT_DATES.fullmatch(c.request)):
        return [("ops_query", NSX_CERTS)]
    return None


def _segment_vms(c: _Call) -> Optional[Route]:
    """"seg-test 와 연결된 VM 보여줘" asked of nsx_query came back no_match ("NSX 서버가 답하는 항목에 없습니다"):
    the VMs on a segment are vCenter's, from the port group of the same name (159, 2026-11-05)."""
    if (c.source in ("nsx_query", "ops_query") and "vcenter_query" in c.mounted_tools
            and asks_segment_vms(c.request)):
        return [("vcenter_query", "segment vms")]
    return None


def _login_events_stay(c: _Call) -> Optional[Route]:
    """Login failures and lockouts, once the model has sent them to vcenter_query, stay there: _LOGIN_FAIL took
    "bxadm@sample.local 로그인 실패 이력" for log lines and moved it to Logs, so no path reached vCenter's
    event sweep (vim_client login_failures) at all (A's H1 on #165, reproduced on 159 with Logs mounted).
    Not changed: sentences asked of ops_query/nsx_query (Logs answers them from the lines, #165's table),
    a log word, a host ("esx09 로그인 실패": hostd's lines carry SSH and DCUI logins the events lack) and the
    log-search verbs of the showcase ("최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘" is Logs')."""
    if (c.source == "vcenter_query" and logs_mounted(c.mounted_tools) and not is_how_to(c.request)
            and not _SWEEP_VC_NOT.search(c.request) and not _LOGIN_LOG_WORD.search(c.request)
            and backends.vcenter_sweep_key(c.request) == "login_failures"):
        return []
    return None


# /storage/log is the vCenter appliance's partition, and the documents are searched by the sentence's words: "/storage/log 정리
# 방법" alone found no passage and fell through to vCenter's "로그·이벤트" refusal, the same words after "vCenter" open KB 313077
# (real service + kb/vcenter, R528-2).
# Only when the sentence has no word for the symptom: with one the search already lands on a /storage/log article ("/storage/log 용량
# 부족 해결 방법" -> KB 323922) and the extra word moved it to /storage/archive's (KB 318803).
_VCSA_LOG_PATH = re.compile(r"/?storage/log(?![a-z])|(?<![a-z])storage\s+log(?![a-z])", re.I)
_VCENTER_SAID = re.compile(r"vcenter|vcsa|브이센터", re.I)


def log_disk_question(request: str, target: str) -> str:
    """The sentence as the documents' tool is asked it: a bare symptom as a fix question, a fix question about
    /storage/log with the product it belongs to."""
    if not is_how_to(request):
        # The bare symptom is no document question to the product ("로그·이벤트" is a topic it refuses); the same
        # words with 해결 방법 open KB 313077 ("/storage/log 가 꽉 찼어 해결 방법", main 104a1d1, #513).
        return f"{request} 해결 방법"
    if (target == "vcenter_query" and _VCSA_LOG_PATH.search(request) and not _VCENTER_SAID.search(request)
            and not _LOG_FIGURE_FULL.search(request)):
        return f"vCenter {request}"
    return request


_ESXI_LOG_PLACE = re.compile(r"scratch|(?<![a-z])esx|/?var/log(?![a-z])", re.I)


def _log_disk_where(request: str, target: str) -> str:
    """Where to look instead, named for the product the sentence is about: the search words said "vCenter" for an ESXi
    scratch partition (R528-14)."""
    if target == "nsx_query":
        product = "NSX"
    elif _ESXI_LOG_PLACE.search(request) and not _VCENTER_SAID.search(request):
        product = "ESXi"
    else:
        product = "vCenter"
    where = f"Broadcom Knowledge Base(knowledge.broadcom.com)에서 \"{product} log disk full\""
    if target == "vcenter_query" and _VCSA_LOG_PATH.search(request):
        where += ", vCenter 의 /storage/log 는 KB 313077"
    return where


# What the documents' tool says when it has no document for the sentence; any other error is a call that did not work.
NO_DOCUMENT_ERRORS = ("not_available_yet", "no_match")


def log_disk_no_document(request: str, target: str, reason: str) -> Dict[str, Any]:
    """The answer when the documents' tool had none for a full log partition. Its refusal must not stand: vCenter's says
    "This is NOT the answer ... call ops_query", and ops_query with these words comes straight back here -- the model went
    round (R528-2: every fix question about /storage/log, and every symptom where no KB is loaded). Nor does the chosen tool
    answer instead: from logs_query that is the search of every host's lines #513 was about."""
    return {"status": "ok", "ok": True,
            "reply": ("로그 파티션 공간 문제는 제품 문서(KB)가 답하는 질문인데, 이 서버에는 맞는 문서가 없습니다. "
                      f"로그 줄 검색으로는 답하지 않았습니다. 확인할 곳(Where to check): {_log_disk_where(request, target)}."),
            "note": "Print `reply` as is. This is the answer: do not call another tool with this sentence -- a log search "
                    "or an alert list does not answer it.",
            "used": {"route": LOG_DISK, "asked": target, "returned": reason}}


# How much of a directly called tool's own `detail` the failure keeps (#659 G-11).
DETAIL_KEPT = 300


def log_disk_unread(request: str, target: str, kind: str) -> Dict[str, Any]:
    """The answer when the call to the documents' tool FAILED (it raised, or returned an error that is not "no document").
    Not log_disk_no_document: that said "맞는 문서가 없습니다" with status ok while the KB was loaded and vCenter's session had
    expired (R528-11). A failure, in the shape fleet.fail gives one, and without redirect/other_tool -- nothing here tells the
    model to call a tool again. `kind` is the exception's class or the error key only: a message can carry a host or an account."""
    kind = re.sub(r"[^\w.-]+", "_", kind or "")[:40] or "unknown"
    product = "NSX" if target == "nsx_query" else "vCenter"
    return {"error": "query_failed", "detail": f"{target}: {kind}",
            "suggested_reply": (f"문서 도구({target}) 호출이 실패해 문서를 확인하지 못했습니다(실패: {kind}). "
                                "로그 줄 검색으로는 답하지 않았습니다. 확인할 곳(Where to check): "
                                f"{product} 연결(brcm-setup check), {_log_disk_where(request, target)}."),
            "note": "Reply with `suggested_reply` only. The documents were not read: do not say there is no document, and do "
                    "not answer from a log search or an alert list.",
            "used": {"route": LOG_DISK, "asked": target, "returned": f"failed: {kind}"}}


def _log_disk(c: _Call) -> Optional[Route]:
    """A full log partition ("/storage/log 가 꽉 찼어") goes to the product's documents from any tool, vcenter_query itself
    included: there its "로그·이벤트" topic refused the bare symptom before the document check ran (#513 -- A's part
    is that check), and from logs_query it was read as a search of every host's lines. NSX's own partitions go to
    nsx_query's documents. A sentence with an alert word is never the symptom (log_store_space) and passes through to the
    alert rungs below. Above _kb_howto and with no "stay" for a fix question: "/storage/log 정리 방법" needs the same
    rewording and the same end as the symptom (log_disk_question, log_disk_no_document) -- left to the plain how-to route
    it ended in a refusal that sent the model in a circle (R528-2). The name is dropped (LOG_DISK in _DROP_NAME).
    Only the tools a question is asked of: `request` is also an argument of logs_correlate and ops_get_metric, whose
    calls are not sentences to re-route (R528-6)."""
    if c.source not in QUERY_TOOLS + ("logs_query", "logs_incident") or not asks_log_disk(c.request):
        return None
    docs = "nsx_query" if _NSX_WORD.search(c.request) or _NSX_ONLY.search(c.request) else "vcenter_query"
    if docs not in c.mounted_tools:
        return None
    return [(docs, LOG_DISK)]


def _other_log_docs(c: _Call) -> Optional[Route]:
    """"VCF Operations 로그 파티션 정리 문서 찾아줘" -- the chip under another product's full log partition (#768 G-51): the
    documents searched by that product's name, its page or "찾지 못했습니다" (logdiskother). Above _log_disk, which would
    open the vCenter appliance's /storage/log article for these words again, as if it were the product's."""
    if c.source not in QUERY_TOOLS + ("logs_query", "logs_incident") or "vcenter_query" not in c.mounted_tools:
        return None
    if logdiskother.chip_pressed(c.request) is None:
        return None
    return [("vcenter_query", OTHER_LOG_DOCS)]


def _logs(c: _Call) -> Optional[Route]:
    """The logs routes: an alert plus its logs (logs_incident, with logs_query second), log lines, a
    network change asked about after the fact, a cause with a target. Logs first: "어젯밤 유지보수 모드
    사전 점검 실패 원인" is a question about what happened, not a new check (full review 2026-10-15)."""
    routed = c.source in QUERY_TOOLS
    logs: Route = []
    if routed and logs_mounted(c.mounted_tools):
        # An alert plus its logs is logs_incident's question, whichever
        # query tool the model picked.
        if asks_for_alert_logs(c.request):
            logs.append(("logs_incident", "alert+logs"))
        if asks_for_log_search(c.request):
            logs.append(("logs_query", "log lines"))
    # Not from nsx_query: NSX's own changes are not in these host events (QA M3). Not a cause question:
    # logs_incident's analysis keeps it (QA M1).
    if (not logs and c.source != "nsx_query" and (c.source in QUERY_TOOLS or c.source.startswith("ops_"))
            and logs_mounted(c.mounted_tools) and asks_config_change_log(c.request)
            and not asks_for_cause(c.request, c.named)):
        logs.append(("logs_query", CONFIG_CHANGE))
    if routed and logs_mounted(c.mounted_tools):
        if not logs and asks_for_cause(c.request, c.named):
            logs.append(("logs_incident", "cause"))
    if logs:
        return logs
    return None


def _vsan_precheck(c: _Call) -> Optional[Route]:
    """"호스트를 유지보수 모드로 넣으면 데이터 이동량" asked of Operations or NSX is vSAN's pre-check, which
    vcenter_query runs (asks_for_maintenance_precheck; 2026-10-15 lab)."""
    if (c.source in ("ops_query", "nsx_query") and "vcenter_query" in c.mounted_tools
            and asks_for_maintenance_precheck(c.request)):
        return [("vcenter_query", "vsan pre-check")]
    return None


def _vsan_rebuild(c: _Call) -> Optional[Route]:
    """The vSAN rebuild reserve ("사용률 70% 초과 ... 리빌드 용량 부족 ... 리스크 점검", sweep 원문 4번) is
    Operations' vsan_groups table. Asked of vcenter_query, the 70% in it made the datastore list the answer
    (A's M2 on #165); the vsan word and a rebuild word together are enough to hand it over."""
    if (c.source in ("vcenter_query", "nsx_query") and "ops_query" in c.mounted_tools
            and _VSAN_REBUILD.search(c.request) and not is_how_to(c.request)
            and not asks_for_maintenance_precheck(c.request)):
        return [("ops_query", "vsan rebuild")]
    return None


def _datastore_space(c: _Call) -> Optional[Route]:
    """After the pre-check: "유지보수 모드 남는 용량" is that check, not a list. Unnamed only: vCenter
    answers the list, and one named datastore has no vCenter path that answers its space (the
    routing baseline's "ds detail" is no_match) while ops_get_metric reads it by name."""
    if (c.source.startswith("ops_") and "vcenter_query" in c.mounted_tools
            and (not c.named or _DS_KIND_NAME.fullmatch(c.target_name.strip()))
            and asks_datastore_space_list(c.request)):
        return [("vcenter_query", DATASTORE_SPACE)]
    return None


def _host_certs(c: _Call) -> Optional[Route]:
    """The hosts' own certificates are vCenter's host_certs sweep (asks_host_certs; 159, 2026-10-30)."""
    if c.source.startswith("ops_") and "vcenter_query" in c.mounted_tools and not c.named and asks_host_certs(c.request):
        return [("vcenter_query", "host certs")]
    return None


# "STS 인증서 만료일" asked of ops_query (158, 12-28) was Operations' certificate list, which has no STS certificate; "평가판으로 도는 호스트
# 있어?" its host list, which has no licence. vCenter decides whether it answers the sentence; the words here keep the move to
# these two subjects, and another product's word keeps Operations' own certificates and licences with it.
_STS_WORD = re.compile(r"(?<![a-z])sts(?![a-z])|토큰\s*서명", re.I)
_EVALUATION = re.compile(r"평가판|평가\s*모드|(?<![a-z])evaluation(?![a-z])", re.I)
_EVALUATED = re.compile(r"호스트(?:들)?|(?<![a-z])(?:hosts?|esxi?\d*|vcenter|vsphere)(?![a-z])", re.I)
# What may stand beside those two: what is left is empty, or the sentence asks something else of the hosts ("평가판 호스트 CPU 사용률",
# "지난달 평가판이던 호스트", "평가판 만료되면 호스트 어떻게 돼?" were answered with the licence table; QA of this rung).
_EVALUATION_ASKED = re.compile(
    r"(?:라이[선센]스|상태|모드|도는|돌아가는|돌고|쓰는|쓰고|사용하는|사용\s*중인|있는|중인|인|목록|리스트|현재|지금|전체|모든|어떤|어느|몇|(?:몇\s*)?대(?:야|예요|인가요|인지)?|것|거"
    r"|남은|기간|만료일|언제|이름|혹시|우리|있어|있나|있는지|있습니까|이야|야|인가|인지|맞아|좀|(?:보여|알려|확인|조회|찾아)?(?:해)?(?:줘|주세요|줄래)?"
    r"|licen[cs]es?|mode|running|using|on|with|in|is|are|any|which|what|list|show|me|the|a|an|there|do|we|have)"
    r"(?:으로|로|이|가|은|는|을|를|의|에|만|요)?", re.I)
_OTHER_OWN = re.compile(r"(?<![a-z])(?:vcf|sddc|nsx|avi|aria|operations|ops|fleet)(?![a-z])|플릿|오퍼레이션", re.I)
_STS_NAME = re.compile(r"(?:vcenter\s*)?sts(?:\s*인증서)?|인증서|certificates?|vcenter", re.I)


def _sts_certs(c: _Call) -> Optional[Route]:
    """The STS signing certificate is in vCenter's own table only (see _STS_WORD)."""
    if (_from_ops(c, _STS_NAME) and _STS_WORD.search(c.request) and not _OTHER_OWN.search(c.request)
            and backends.vcenter_reads_certificates(c.request)):
        return [("vcenter_query", STS_CERTS)]
    return None


def asks_evaluation_hosts(request: str) -> bool:
    """Which hosts (or the vCenter) run on the evaluation licence, and nothing else (_EVALUATION_ASKED)."""
    rest, hosts = opsown._ESX.subn(" ", request or "")
    rest, evaluated = _EVALUATION.subn(" ", rest)
    rest, said = _EVALUATED.subn(" ", rest)
    # A word taken out leaves its particle as a token of its own ("평가판으로", "호스트가").
    left = [t for t in re.split(r"[\s?.!,~]+", rest) if t and not _PARTICLE.fullmatch(t) and not _EVALUATION_ASKED.fullmatch(t)]
    return bool(evaluated and (hosts or said)) and not left


_PARTICLE = re.compile(r"으로|로|이|가|은|는|을|를|의|에|중|중에|중에서", re.I)


def _evaluation(c: _Call) -> Optional[Route]:
    """The hosts that run on the evaluation licence are in vCenter's licence table only (see _STS_WORD)."""
    if (_from_ops(c, _HOST_KIND_NAME) and asks_evaluation_hosts(c.request)
            and backends.vcenter_reads_licenses(c.request)):
        return [("vcenter_query", EVALUATION)]
    return None


def _sweep_vcenter(c: _Call) -> Optional[Route]:
    """The sweep fleet queries (docs/fleet-sweeps-20261102.md): Tools status, host builds, fault domains and login
    events are vCenter's whichever of Operations' or Logs' tools the model picked; the login events
    leave Logs alone (Logs answers them from the log lines too). A name stays with the sentence."""
    if (not c.source.startswith("vcenter_") and "vcenter_query" in c.mounted_tools and not is_how_to(c.request)
            and not _SWEEP_VC_NOT.search(c.request)):
        sweep = backends.vcenter_sweep_key(c.request)
        if sweep == "vm_uptime" and not _VM_UPTIME_OWN.search(c.request):
            # "서버 업타임", "가동시간 알려줘" asked of Operations or Logs are not a VM's question:
            # Operations has its uptime metric (sys|uptime_latest), and the VM table would answer a host
            # or an appliance (A on #741). Only a VM word or a VM's power-on phrase moves them -- not the `name`
            # argument: esx08, a cluster or a vCenter in it went to the VM table, while the same name in the
            # sentence stayed with Operations (A's re-review 3 on #741).
            return None
        if sweep and not (sweep == "login_failures" and c.source.startswith("logs_")):
            return [("vcenter_query", f"sweep {sweep}")]
    return None


_VM_UPTIME_OWN = re.compile(r"\bvms?\b|vm\s*(?:들|의|이|가|을|를|은|는)|가상\s*머신|켜졌|켜진\s*(?:시각|시간|시점|지|날)|"
                            r"언제\s*(?:켜|부팅|재부팅|기동)|부팅된\s*지|기동됐|power\s*-?\s*on|파워\s*온", re.I)


def _ip_owner(c: _Call) -> Optional[Route]:
    """"192.168.201.8 업타임", "192.168.201.59 는 어떤 VM이야?" are vCenter's (admin, 12-24): only it has both the hosts' vmk and the VMs'
    guest addresses. Operations gave every host's uptime for an address it has no object by. Asked of vCenter it stays: _host_uptime
    would send it away. A legacy vCenter named by its address stays as it was."""
    if "vcenter_query" not in c.mounted_tools:
        return None
    # The model asked ni_query for "192.168.201.119 업타임" and NI said it has no uptimes (159, 12-25). Avi keeps all of them: the address may be
    # a VIP, which vCenter does not know ("10.0.0.11 는 어떤 VM이야?" lost its virtual service, QA of 4597ba8f). NSX, whose uplinks and gateways
    # have addresses too, and Logs give up an uptime only.
    if not (c.source == "vcenter_query" or c.source.startswith(("ops_", "ni_"))
            or c.source in ("nsx_query", "logs_query") and _UPTIME_ASKED.search(f"{c.request} {c.target_name}")):
        return None
    if not backends.vcenter_ip_owner(c.request, c.target_name) or targets_mod.legacy_named(targets_mod.configured(), c.request, c.target_name):
        return None
    return [] if c.source == "vcenter_query" else [("vcenter_query", IP_OWNER)]


IP_OWNER = "ip owner"
HOST_UPTIME = "host uptime"
FUTURE_ASIDE = "바로 앞의 답(아직 오지 않은 기간)에는 이어 볼 것이 없어, 그 앞에 보던 것을 이어서 보여 드립니다."
_UPTIME_ASKED = re.compile(r"업\s*타임|가동\s*(?:시간|기간|일수)|\buptime\b", re.I)
# A host said as a host: the kind word, the product word ("esxi 의 업타임"), or a host-shaped name -- esx08,
# esx08.rainbow.lab, esxi01, esxi-01.corp.local, ks-esx01. Not a name that only starts like one: "esx08-holodeck-911"
# is a VM.
_HOST_NAME = r"(?<![a-z0-9_.-])(?:[a-z0-9]+-)*esxi?-?\d+[a-z0-9]*(?:\.[a-z0-9.-]+)?(?![a-z0-9_-])"
_HOST_SAID = re.compile(r"호스트|(?<![a-z0-9_.-])(?:esxi?|hosts?)(?![a-z0-9_-])|" + _HOST_NAME, re.I)
# The sentence is an allow-list (QA r1 F-1 on #1167): with the host names, host words and uptime words taken off, only the
# words below -- asking, ranking, threshold and trend words Operations' uptime answers read (#956 O-59) -- and particles
# may be left. The first cut moved every sentence holding the two words: "esx08 업타임 말고 상태 알려줘", "호스트 업타임
# 말고 버전 알려줘", "esx08 상태와 버전, 업타임" and "호스트 인증서와 업타임" all lost vCenter's answer to an Operations
# "not found". One word outside the list and the sentence stays where the model sent it.
# Only what Operations was seen to answer on 158 (12-23): "esx08 업타임", "호스트별 업타임 보여줘", "업타임 긴 호스트 3대" give System
# Uptime; "esx08 업타임 추이" came back as the CPU usage trend, so 추이 is not in the list. Operations answers it with the uptime
# now since #1192, and the sentence still gets there: vCenter hands a trend over as it does any other. "esx08 가동 기간" was
# no_match then and is read as uptime since #1180 (uptime._WORD), so 가동 기간 is in the list again (admin's post-merge review
# of #1167, P3).
# A pointer before the host word ("이 호스트 업타임은?", "그 호스트 업타임", "해당 호스트 업타임") is part of the shape, and
# _host_uptime moves such a sentence only with a host name in the `name` argument (see _HOST_POINTED).
_UPTIME_SHAPE = re.compile(
    r"(?<![가-힣a-z0-9])(?:이|그|해당)\s*(?=호스트|(?:esxi?|hosts?)(?![a-z0-9_-]))|"
    + _HOST_NAME + r"|호스트(?:들)?|(?<![a-z0-9_.-])(?:esxi?|hosts?)(?![a-z0-9_-])"
    r"|업\s*타임|가동\s*(?:시간|기간|일수)|\buptime\b"
    r"|알려\s*(?:줘요?|주세요|줄래)|보여\s*(?:줘요?|주세요|줄래)|확인\s*(?:해\s*(?:줘요?|주세요))?|정리\s*(?:해\s*(?:줘요?|주세요))?"
    r"|얼마나?\s*(?:돼|됐어|됐나요|되나요|되었어|인가요|야)?|몇\s*(?:일|시간)(?:째|이야|인가요|이나)?|어때|어떻게\s*(?:돼|되나요)"
    r"|현재|지금|각각?|모든|전체|목록|리스트|현황|정보|값|시간|표로"
    r"|별(?:로)?|가장|제일|긴|짧은|오래된|오래|순(?:으로|서)?|정렬|상위|하위|\btop\b|\blongest\b|\bshortest\b"
    r"|\d+\s*(?:대|개|일|시간|주|days?|hours?|d|h)?|넘은|넘는|넘긴|이상|초과|미만|이하|인|된|것"
    r"|\b(?:show|me|list|what|is|are|the|of|for|all|please|by|per|each|current|and)\b|\bwhat's\b", re.I)
_UPTIME_LEFT = re.compile(r"[\s?.!,~·:;'\"()\[\]/-]+|[은는이가을를의에도과와랑로만들좀]")


# "이 호스트 업타임은?" after "esx08 정보": which host a pointer means is vCenter's memory (vcenter_mcp.pointing), and the
# gateway cannot read it. The sentence was moved without a name ("이" is a particle to _UPTIME_LEFT) and Operations answered
# every host's table for the one host asked -- a wrong answer that looks right. With "그"·"해당" the same question stayed with
# vCenter whatever the model sent. Now the three are one: moved when the model sent the host as `name` (it travels), and
# left with the tool the model chose when it did not (admin's post-merge review of #1167, P3).
# What counts as the host in `name` is any name that is not a kind word, a product word or the pointer itself
# (_names_a_host). The first cut took only the esx shape (_HOST_NAME), and "이 호스트 업타임은?" + name="10.10.10.8" or
# "호스트01" -- a site that registers its ESXi by address -- lost the uptime main answered (QA of #1203, U-1). Which
# names are a host's is the allow-list's call as before (_host_uptime_only reads the name too): "bvx-testvm02" and
# "ks-mgmt-cl01" never reach this check.
_HOST_POINTED = re.compile(r"(?<![가-힣a-z0-9])(?:이|그|해당)\s*(?:호스트|(?:esxi?|hosts?)(?![a-z0-9_-]))", re.I)


_POINTER_WORDS = frozenset({"이", "그", "해당", "저"})
# "이 서버 업타임", "저 호스트 업타임", "이거 업타임" + name=esx08 (#1195): no_match, the host's state without its uptime, or the VMs on it. "서버",
# "장비" and "이거" are a host's only by the name beside them, so only an esx-shaped one counts -- name="bvx-testvm01" is that VM's uptime.
_POINTED_BY_NAME = re.compile(r"(?<![가-힣a-z0-9])(?:(?:이|그|저|해당)\s*(?:서버|장비|호스트)|(?:이|그|저)(?:거|것|건))(?=\s|은|는|의|이|가|$)", re.I)


def _said_as_host(request: str, name: str) -> str:
    """The sentence with its pointer said as "호스트", when the `name` beside it is a host's by its shape."""
    if not re.fullmatch(_HOST_NAME, (name or "").strip(), re.I) or re.search(_HOST_NAME, request, re.I):
        return request
    return _POINTED_BY_NAME.sub("호스트", request, count=1)


def _names_a_host(name: str) -> bool:
    """The `name` beside a pointed host says an object: not empty, and not only kind, product and pointer words
    ("호스트", "esxi 호스트", "이 호스트")."""
    # "이호스트", "이 호스트의": the pointer written together, or with its particle.
    text = re.sub(r"(?<![가-힣a-z0-9])(이|그|저|해당)(?=(?:호스트|서버|장비|esxi?|host)(?:들)?(?:의|은|는)?(?:\s|$))", r"\1 ", name.strip().lower())
    words = [w for w in (re.sub(r"(?<=[트버비])(?:의|은|는)$", "", w) for w in text.split()) if w not in _POINTER_WORDS]
    return bool(words) and not all(w in _PRODUCT_WORDS or w in _HOST_KIND_WORDS or w in _ALL_WORDS for w in words)


def _host_uptime_only(text: str) -> bool:
    """The whole sentence is a host's uptime question: nothing is left once the shape's words are taken off."""
    return not _UPTIME_LEFT.sub("", _UPTIME_SHAPE.sub(" ", text.lower()))


def _host_uptime(c: _Call) -> Optional[Route]:
    """A host's uptime asked of vcenter_query is Operations' (sys|uptime_latest): the reverse of _sweep_vcenter's
    stay. Asked of ops_query the sentence already stayed there (A on #741), but the model also picks vcenter_query
    for it, and vCenter has no host uptime -- on 159 "esx08 호스트 업타임 알려줘" ended in "상세 업타임 정보는 제공되지
    않습니다" and "esxi 의 업타임 시간 알려줘" in "'esxi' 이라는 이름의 객체가 없습니다", while Operations answers both with
    the hosts' System Uptime (#1161, B 12-22). Only when the whole sentence is that question (_host_uptime_only) and a
    host is said as a host; a VM word or a power-on phrase is vCenter's VM table (_VM_UPTIME_OWN), a how-to is the
    documents', a sentence naming a legacy vCenter stays -- Operations reads only the mounted one -- and so does one
    asking every vCenter ("전체 환경 호스트 업타임", targets.asks_all: main asks all the registered ones, QA r1 F-2)."""
    text = f"{_said_as_host(c.request, c.target_name)} {c.target_name}".strip()
    if (c.source == "vcenter_query" and "ops_query" in c.mounted_tools and _UPTIME_ASKED.search(text)
            and _HOST_SAID.search(text) and not _VM_UPTIME_OWN.search(text) and not is_how_to(c.request)
            and not targets_mod.asks_all(c.request)
            and not targets_mod.legacy_named(targets_mod.configured(), c.request, c.target_name)
            and _host_uptime_only(text)):
        # A host named in the sentence is moved only when Operations reads that very name there (uptime.named): its reader is
        # narrower than this allow-list, and a sentence it does not take as named lost the name -- "esx08 호스트 업타임 보여줘요"
        # came back as every host's table (Codex on #1167, 12-23). A name sent as the `name` argument travels with the call.
        said = re.search(_HOST_NAME, c.request, re.I)
        if said and backends.ops_uptime_named(c.request).lower() != said.group().lower():
            return None
        if _HOST_POINTED.search(f"{c.request} {c.target_name}") and not said and not _names_a_host(c.target_name):
            return None                     # a pointer and no host to send: see _HOST_POINTED
        return [("ops_query", HOST_UPTIME)]
    return None


_POOL_MEMBERS = re.compile(r"(?:풀|(?<![a-z])pool)\s*(?:의\s*)?(?:멤버|members?)", re.I)
_AVI_VS_SAID = re.compile(r"(?<![A-Za-z0-9_-])(?:avi|alb|vs|vip)(?![A-Za-z0-9_-])|가상\s*서비스|virtual\s*services?", re.I)
_NSX_LB_SAID = re.compile(r"nsx|(?<![a-z])lb(?![a-z])|로드\s*밸런|load\s*balanc|가상\s*서버|virtual\s*server|세션", re.I)


_OPS_NODE = re.compile(r"(?:^|[-_.\d])ops\d*(?:[-_.]|$)", re.I)


def _names_operations(request: str, name: str = "") -> bool:
    """Whether the sentence is of an Operations node: "ks-ops root 비밀번호 만료일" (159, 12-29) was answered "NSX has no node user of that name",
    for `root` is one of NSX's words too. The accounts of Operations are in Operations' own table. Never with NSX said beside it."""
    text = f"{request or ''} {name or ''}"
    if re.search(r"nsx", text, re.I):
        return False
    own = infra._ops_host().lower()
    said = [_NAME_PARTICLE.sub("", m.group(0)).lower() for m in _NAME_WORD.finditer(text)]
    return any(w in (own, infra._short(own)) or _OPS_NODE.search(infra._short(w)) for w in said)


def _sweep_nsx(c: _Call) -> Optional[Route]:
    """The sweep NSX routes: LB configuration, the node password policy, the host switch mode (NSX on
    DVPG) and the node OS asked of vcenter_query or ops_query. Only with an NSX word of their own
    (QA F2): "비밀번호 만료 임박 계정" is Operations' VCF-account password answer, "DVPG 목록" vCenter's
    portgroup table, "비밀번호 정책" alone may be SSO's."""
    if (c.source == "avi_query" and _POOL_MEMBERS.search(c.request) and _AVI_VS_SAID.search(c.request)
            and not _NSX_LB_SAID.search(c.request)):
        # The model chose Avi and the sentence says a virtual service: "풀 멤버 172.30.0.2 는 어느 VS 뒤에 있어?" came back as NSX's
        # 100 pools (159, 12-29). "다운된 풀 멤버 있어?" with neither word stays NSX's, as the admin decided.
        return None
    if (not c.source.startswith("nsx_") and "nsx_query" in c.mounted_tools and not is_how_to(c.request)
            and _SWEEP_NSX_OWN.search(c.request) and not _SWEEP_NSX_NOT.search(c.request)):
        sweep = backends.nsx_sweep_key(c.request)
        if sweep == "node_password_policy" and _names_operations(c.request, c.target_name):
            return [("ops_query", "Operations node password")] if not c.source.startswith("ops_") and "ops_query" in c.mounted_tools else None
        if sweep:
            return [("nsx_query", f"sweep {sweep}")]
    return None


def _datastore_usage(c: _Call) -> Optional[Route]:
    """"데이터스토어 사용률 80% 이상", "데이터스토어 사용률 높은 순으로": the list's used_pct now. Asked
    of ops_query on 159 (2026-10-26) it reached Operations' metric path, which read 80 as GB.
    A trend, a period or a ranking stays Operations' (its usage-% top N and trend, #78)."""
    if (c.source.startswith("ops_") and "vcenter_query" in c.mounted_tools
            and (not c.named or _DS_KIND_NAME.fullmatch(c.target_name.strip()))
            and asks_datastore_usage_now(c.request)):
        return [("vcenter_query", DATASTORE_USAGE)]
    return None


def _space_users_after_vcenter(c: _Call) -> Optional[Route]:
    """"왜 공간이 부족해?" with no name, right after a vCenter answer (its datastore list or the
    KB it led to): vCenter remembers the datastore and answers with the VMs on it. Asked of
    ops_query on 159 (2026-10-26) it was the cluster capacity forecast. Only after vCenter:
    with no such context vCenter would ask which datastore, no better than today's answer."""
    if (c.source != "vcenter_query" and "vcenter_query" in c.mounted_tools and not c.named
            and c.last_product == "vcenter" and vcenter_asks_space_users(c.request)):
        return [("vcenter_query", DATASTORE_USERS)]
    return None


def _space_users_named(c: _Call) -> Optional[Route]:
    """With the datastore named in the sentence ("esx10-datastore-bay9 데이터스토어 사용률이 높은 이유가
    뭐야?", rehearsal 2026-10-30) no earlier answer is needed: the model sent it to ops_get_metric,
    which answered a 24-hour usage trend. The VMs on it are vCenter's answer whatever came before."""
    if (c.source != "vcenter_query" and "vcenter_query" in c.mounted_tools
            # "sc-nfs01-ds 사용률이 높은 이유": "-ds" followed by a space is a datastore name too (A's L2 on #150).
            # "sc-nfs01-ds에 연결된 VM들의 디스크 사용량" (159, 11-02 12:57; #166): Hangul is \w, so "\b" never
            # falls between "ds" and a particle -- the lookahead vCenter's own rule uses (A's review of #111).
            and re.search(r"데이터스토어|datastore|(?:^|[-_])ds(?![a-z0-9])", c.request + " " + c.target_name, re.I)
            and vcenter_asks_space_users(c.request)):
        return [("vcenter_query", DATASTORE_USERS)]
    return None


def _physical_topology(c: _Call) -> Optional[Route]:
    """"물리 토폴로지" asked of nsx_query or ops_query drew their own pictures (159, 2026-10-21): the
    vmnic-to-switch picture is vcenter_query's (asks_physical_topology)."""
    if (c.source in ("ops_query", "nsx_query") and "vcenter_query" in c.mounted_tools
            and asks_physical_topology(c.request)):
        return [("vcenter_query", "physical topology")]
    return None


def _network_topology(c: _Call) -> Optional[Route]:
    """The fleet's network picture is NSX's (asks_network_topology; issue #94 item 3) -- after the physical
    one above, before an object's own picture (the VM probe below)."""
    if (c.source in ("ops_query", "vcenter_query") and "nsx_query" in c.mounted_tools and not c.named
            and asks_network_topology(c.request)):
        return [("nsx_query", "network topology")]
    return None


def _topology(c: _Call) -> Optional[Route]:
    """A named object's picture and the relationship chart.

    logs_correlate too: the agent sent "ks-mgmt-cl01 관계 보여줘" there (159, 2026-10-20) -- but only a
    bare relationship sentence; with anything more the log comparison the model chose stands.
    NSX keeps its own relations (T1 -> T0, segment, DFW rule and group): its policy API is the
    authority there; only the fleet diagram moves from it (QA round 2 M1).
    A named object's picture asks vcenter_query first whether the name is a VM (its own topology:
    NICs, port groups, NSX segment -> Tier-1 -> Tier-0; 2026-10-21). Not for NSX's own objects
    asked of nsx_query, and from logs_correlate only a bare relationship sentence, as below.
    """
    routed = c.source in QUERY_TOOLS
    probe: Route = []
    if "vcenter_query" in c.mounted_tools and (routed or c.source == "logs_correlate"):
        vm_name = vm_topology_name(c.request, c.args, exclude=c.source != "vcenter_query")
        if vm_name and c.source == "nsx_query" and _NSX_OBJECT_NAME.search(vm_name):
            vm_name = ""
        if vm_name and c.source == "logs_correlate" and not bare_relation(c.request, vm_name):
            vm_name = ""
        if vm_name:
            probe = [("vcenter_query", "vm topology")]
    if ("ops_query" in c.mounted_tools and asks_for_topology(c.request, c.named, c.target_name)
            and (c.source == "vcenter_query"
                 or (c.source == "logs_correlate" and bare_relation(c.request, c.target_name))
                 or (c.source == "nsx_query" and not _RELATION.search(_without_names(c.request, c.target_name))
                     and not object_name(c.request) and not c.target_name))):
        return probe + [("ops_query", "topology")]
    # Asked of vcenter_query with no move to make, vCenter decides itself (its VM path runs first).
    if probe and c.source != "vcenter_query":
        return probe
    return None


def _vks_docs(c: _Call) -> Optional[Route]:
    """A VKS/Supervisor document question asked of vCenter: vCenter's search over the whole
    bundle picked "Upgrading to VCF Operations 9.1" for "VKS 클러스터 업그레이드 방법" and a
    certmgr section for "Troubleshooting vSphere Supervisor 문서 보여줘" (100-question
    run, 2026-10-17). ops_query searches the same KB among the Supervisor/VKS documents
    (vks.docs_answer); vCenter's own search has no VKS section to narrow to, so the move stays."""
    if (c.source == "vcenter_query" and "ops_query" in c.mounted_tools and not c.args.get("name")
            and _VKS_WORD.search(c.request.lower())
            and (is_how_to(c.request) or re.search(r"문서|kb\b|가이드|매뉴얼|troubleshoot", c.request, re.I))):
        return [("ops_query", "vks docs")]
    return None


def _kubernetes_alert_cause(c: _Call) -> Optional[Route]:
    """"파드가 계속 재시작되는 원인" asked of ops_query ended in VKS's "not supported here" while
    "CrashLoopBackOff 원인 로그" went to the logs (QA M13): a Kubernetes cause is the
    Supervisor's logs, which logs_query reads when the sentence names Kubernetes. Not a cause
    that is a document, a metric, a certificate or a state Operations reports ("Supervisor CPU
    사용률 높은 이유", "노드 수가 0 으로 나오는 이유", "...원인 문서"; QA H3 2026-10-19).
    "Supervisor 심각 문제 원인": ops_query's VKS answers no cause and pointed at logs_incident
    (159, 2026-10-19) -- send it there: the worst alert among the Supervisor's own objects and its
    nodes' logs (logs_incident scopes a Kubernetes sentence itself, #495)."""
    routed = c.source in QUERY_TOOLS
    low = c.request.lower()
    if (routed and logs_mounted(c.mounted_tools) and _kubernetes_said(c.request) and _CAUSE.search(c.request)
            # A question about the alerts themselves is Operations' at every severity; only the cause of the fault an alert
            # points at is the logs' (admin decision 11-21, #850 L-04b). The 심각 rung takes only the allow-list reading
            # (_asks_alerts_themselves): a looser one moved "심각 알림 메일 받았는데 원인" and "심각 알림 후 파드가 안 뜨는 원인"
            # away from logs_incident (R678r3-1), and a 20-character window with a block list moved thirty fault causes
            # ("심각 알림 메모리 많이 쓰는 원인", "… etcd 리더 자주 바뀌는 원인") the same way (R906-1). The other severities
            # keep main's two patterns and add the same allow-list reading.
            and not _asks_alerts_themselves(c.request)
            and (_SEVERITY.search(low)
                 or (_K8S_ALERT.search(low) and not _K8S_ALERT_NOT.search(c.request) and not _ALERTS_THEMSELVES.search(c.request)
                     and not _ALERTS_UNDELIVERED.search(c.request)))
            and not is_how_to(c.request) and not c.args.get("name")):
        return [("logs_incident", "kubernetes alert cause")]
    return None


# An alert of any severity, not only 심각: "VKS 알림 원인" and "Supervisor 긴급 알림 원인" stayed with ops_query, whose VKS
# answer is "not supported here -- ask logs_incident", so every one cost a second call (#532 QA-7, #657 L-04). logs_incident
# already scopes a Kubernetes alert sentence to the Supervisor's objects at each severity (긴급 = Immediate, 경고 = every
# severity, as its _criticality reads them). 경고 too, as logs' own ALERT_WORD, so _kubernetes_cause's 경고 exclusion lands here.
_K8S_ALERT = re.compile(r"알람|알림|경보|경고|긴급|(?<![a-z])(?:alerts?|alarms?|immediate|critical)(?![a-z])")
# Not for the words added above (the 심각 path never checked these and is left as it was): a document about such an
# alert, a count of alerts (Operations' list answers it), and a Kubernetes Warning event -- an event of the cluster, not an
# Operations alert (R678-2: "VKS 알림 원인 docs/관련 자료/몇 개야", "파드 경고 이벤트 원인" moved).
_K8S_ALERT_NOT = re.compile(r"문서|docs?(?![a-z])|자료|(?<![a-z])kb(?![a-z])|가이드|매뉴얼|troubleshoot"
                            # A count said as the alert's condition is not a count of alerts: "VKS 노드 개수 부족 알림 원인"
                            # asks the cause of a node-shortage alert (R678r2-5).
                            r"|(?:몇\s*(?:개|건)|개수|건수)(?!\s*(?:가|이)?\s*(?:부족|초과|미달|모자|넘|불일치))"
                            r"|(?<![a-z])(?:count(?!\s+(?:is\s+)?(?:low|insufficient|exceed|mismatch|below|above))|how\s+many)(?![a-z])"
                            r"|이벤트|(?<![a-z])events?(?![a-z])", re.I)
# The alert word a question about the alerts themselves is said after (경고 too: logs' ALERT_WORD, and _K8S_ALERT takes it;
# "Supervisor 경고 왜 안 떠" went to logs_incident, R678r2-3).
_ALERT_LEAD = r"(?:알림|알람|경보|경고|alerts?|alarms?)[^.?!\n]{0,10}?"
# An alert that does not arrive or is not delivered, at any severity, 심각 too: its answer is Operations' alert definitions
# and notifications; logs_incident answered "VKS 알림이 왜 안 와?" with "조건에 맞는 알림 1건" -- the opposite of what was
# asked (R678-1; "심각 알림 왜 안 와" did so on main). Right after the alert word, so a fault said elsewhere in the sentence
# ("응답 없음 심각 알림 원인") is still a cause. English says the absence before the word too ("why no VKS alerts",
# R678r2-3); its filler is Kubernetes and severity words only, so "no response alert" stays a fault.
_ALERTS_UNDELIVERED = re.compile(
    _ALERT_LEAD + r"(?:안\s*(?:와|오|옴|뜨|떠|떴|들어|울|나와|나오|생기)|메일|e-?mail|notification|webhook|웹훅|통지|발송"
    r"|(?:not|never|n't)\s+(?:been\s+|being\s+|be\s+)?(?:fir|sen|receiv|show|com|trigger|arriv|rais|generat))"
    r"|(?<![a-z])no\s+(?:(?:vks|supervisor|kubernetes|k8s|pods?|tkg|harbor|new|critical|immediate|warning)\s+){0,2}"
    r"(?:alerts?|alarms?)(?![a-z])", re.I)
# The rest of the questions about the alerts themselves -- missing, too many, their settings -- only for the alert words
# added above. The 심각 rung sent "알림 설정 변경 후 Supervisor 심각 알림 원인", "Supervisor 심각 알림이 많이 오는 원인" and
# "Supervisor 심각 알림 응답 없음 원인" to logs_incident on main, and a flood of critical alerts is a fault going on; taking
# them out of that rung moved causes back to ops_query's "not supported here" (R678r2-2). 없 only as "없는/없어/없이":
# "응답 없음" and "노드 없음" are alert names that say the fault. "안 돼" is not a delivery word, so the 심각 rung keeps it as on
# main. A count right after the alert word is the alerts' own ("VKS 알림 개수가 부족"), whatever follows it.
_ALERTS_THEMSELVES = re.compile(_ALERT_LEAD + r"(?:없(?:는|어|이)|사라|많|too\s+many|안\s*(?:돼|되|됨)|설정|정의|규칙|definition"
                                r"|몇\s*(?:개|건)|개수|건수|count)", re.I)


# _asks_alerts_themselves: the words after the first alert word must be a judgement said OF the alert plus known filler,
# nothing else (KOREAN-PHRASING-CHECKLIST principle 1). One unknown word -- a subject (메모리, etcd, 파드), a fault
# (초과, 그대로인데, 사라지지), a clause (받았는데, 와서 보니) -- and the sentence is read as main reads it.
_ALERT_HEAD = re.compile(r"(?<![a-z])(?:알림|알람|경보|alerts?|alarms?)(?![a-z])|(?<![가-힣])경고(?![가-힣])", re.I)
_ALERT_TOKEN = re.compile(r"(?:알림|알람|경보|경고)(?:이|가|은|는|을|를|의|도|만)?|(?:alerts?|alarms?)", re.I)
_ITSELF_JUDGE = re.compile(
    # Too many: "많이 와/떠/울려", "많아", "자주 와", "계속 와/울려" (not "계속 떠 있는" -- an alert not clearing is the fault).
    r"많이\s*(?:와요|와|오는|오고|옴|옵니다|오네|떠요|떠|뜨는|울려|울리는|발생(?:해|하는|함)?|들어와|들어오는|쌓여|쌓이는)"
    r"|(?<![가-힣])많(?:아요|아|음|네|은|다)(?![가-힣])"
    r"|자주\s*(?:와요|와|오는|옴|떠|뜨는|울려|울리는|발생(?:해|하는|함)?)"
    r"|계속\s*(?:와요|와|오는|옴|울려|울리는|들어와|들어오는)"
    r"|폭주(?:해|하는|함)?|(?<![a-z])(?:flood(?:ing)?|too\s+(?:many|often)|frequent)(?![a-z])"
    r"|중복(?:으로)?\s*(?:와|오는|돼|되는|됨|발생)|반복(?:돼|되는|됨|해서|적으로)|늘어(?:난|났어|나는)|급증(?:해|한|함)?"
    # Missing or not delivered.
    r"|안\s*(?:와요|와|오는|오네|오나|옴|옵니다|왔어|왔다|왔음|뜨는|떠요|떠|뜬다|뜸|뜨네|뜨나|떴어|들어와|들어오는|들어오나|울려|울리는|울리나|나와|나오는|생겨|생기는)"
    r"|오지\s*않(?:아|는|음|습니다|아요)?|(?:받지|수신)\s*(?:못|안)\s*(?:한|해|하는|함|했어|됨|돼)?|못\s*받(?:은|아|는|음|았어)?"
    r"|안\s*(?:감|가요|가|갔어)(?![가-힣])|전달\s*안\s*(?:돼|됨|되는)|누락(?:돼|된|됨|되는)?|(?<![a-z])stopped(?![a-z])"
    r"|(?<![가-힣])없(?:어요|어|는|음|다)(?![가-힣])|사라졌(?:어|다|음)?|사라진(?=\s*(?:이유|원인|거|$))"
    r"|발송\s*(?:실패|안\s*(?:돼|됨|되는))|전송\s*실패"
    r"|(?<![a-z])(?:not|never)\s+(?:being\s+)?(?:firing|fired|sent|received|showing|coming|arriving|triggered|raised|generated)(?![a-z])"
    # Their settings and how many there are.
    r"|(?<![가-힣])(?:설정|정의|규칙|정책|기준|임계값|임계치|임계)(?:이|가|은|는|을|를|의)?(?![가-힣])"
    r"|(?<![a-z])(?:threshold|definition|policy)s?(?![a-z])"
    r"|몇\s*(?:개|건)|(?<![가-힣])(?:개수|건수)(?:가|는|이)?(?![가-힣])|(?<![a-z])(?:count|how\s+many)(?![a-z])", re.I)
_ALERT_SCOPED = re.compile(r"(?:(?:vks|supervisor|kubernetes|k8s|tkg|쿠버네티스|심각|심각한|긴급|critical|immediate|warning)\s+)+"
                           r"(?:알림|알람|경보|alerts?|alarms?)\S*", re.I)
_ITSELF_FILLER = frozenset("""
왜 이렇게 너무 갑자기 하나도 계속 요즘 최근 최근에 어제부터 오늘 오늘부터 지난주부터 며칠째 자꾸 또 아예 전혀 뜬금없이 그냥
원인 이유 뭐야 뭐지 뭘까 원인이 이유가 알려줘 찾아줘 확인해줘 해줘 좀 거야 걸까 인지 일까 인가 때문 때문에
변경 변경한 변경했는데 후 뒤로 바뀐 바꾼 바꿨는데 업그레이드 패치 등록 등록했는데 켜놨는데 켰는데 설정했는데 안 돼 되 됨 이래 하루에 수백 건
메일 메일이 이메일 이메일이 notification 통지 웹훅 webhook smtp
알려주세요 뭘까 뭔가 인가 왜죠
why the are is so my i we do does don't did didn't any
""".split())


def _asks_alerts_themselves(request: str) -> bool:
    """A question about the Kubernetes alerts themselves, read on an allow list (#850 L-04b, R906)."""
    low = (request or "").lower()
    head = _ALERT_HEAD.search(low)
    if not head:
        return False
    rest = low[head.start():]
    judged = bool(_ITSELF_JUDGE.search(rest))
    if not judged:
        return False
    # "업그레이드 후 안 뜨는" reads both ways (the alert does not show up / something does not come up): main's reading
    # (R906r2 P3). "안 와" after an upgrade is the alert's.
    if re.search(r"업그레이드|패치|재부팅|upgrade|patch", rest) and re.search(r"안\s*(?:뜨|떠|뜸|뜬)", rest):
        return False
    # A second alert phrase with its scope ("알림 설정 변경 후 Supervisor 심각 알림 원인") is the alert again, not a subject.
    left = _ALERT_SCOPED.sub(" ", _ITSELF_JUDGE.sub(" ", rest))
    for tok in re.split(r"[\s,.!?~？()]+", left):
        # A polite or topic ending on a known word ("뭘까요", "원인은", "이유는") or alone ("울려|요" after the judgement).
        # Kubernetes and severity words are not filler here: after the alert word they are the subject of the judgement
        # ("알림 tkg 안 떠" -- R906r2-1); before it they are outside `rest`.
        bare = re.sub(r"(?:요|은|는)$", "", tok)
        if not tok or not bare or _ALERT_TOKEN.fullmatch(tok) or tok in _ITSELF_FILLER or bare in _ITSELF_FILLER:
            continue
        return False
    return True


def _kubernetes_said(request: str) -> bool:
    """A Kubernetes word, or a pod state Logs knows (CrashLoopBackOff …: backends.logs_pod_states, one list in Logs).
    "CrashLoopBackOff 원인" names no other Kubernetes word and stayed with ops_query ("no data") or vcenter_query
    (no_match); only "... 원인 로그" reached the logs (admin QA on #503, QA-6). Only these two cause rungs read the
    states -- the other _VKS_WORD uses (VKS documents, owner_tool, the incident guard) are left as they were."""
    return bool(_VKS_WORD.search(request.lower()) or backends.logs_pod_states(request))


def _asks_ops_state(request: str, low: str) -> bool:
    """A state, count, colour or version Operations reports -- not the pod state the sentence names.
    "CrashLoopBackOff 상태 원인", "파드가 CrashLoopBackOff 상태야 원인 찾아줘", "OOMKilled 상태 원인": the 상태 there is the
    pod's state, and kept with ops_query they got an unrelated API's 404 or not_supported, so a second call (admin re-QA
    on #503, 503-2). A count or a colour beside it ("CrashLoopBackOff 파드 개수") still is Operations'."""
    if not _K8S_STATE.search(low):
        return False
    return not (backends.logs_pod_states(request) and not _K8S_STATE.search(_K8S_STATE_WORD.sub(" ", low)))


def _kubernetes_cause(c: _Call) -> Optional[Route]:
    """A Kubernetes cause with no severity word: the Supervisor's logs (see _kubernetes_alert_cause)."""
    routed = c.source in QUERY_TOOLS
    low = c.request.lower()
    if (routed and "logs_query" in c.mounted_tools and _kubernetes_said(c.request) and _CAUSE.search(c.request)
            and not is_how_to(c.request) and not c.args.get("name")
            and not _CAUSE_ELSEWHERE.search(c.request) and not _asks_ops_state(c.request, low)
            # 경고 too, as logs' own ALERT_WORD: "VKS 경고 원인" keeps the alert path both ways (review Q4).
            # 심각 as a severity is an alert: "Supervisor 심각 문제 원인" is Operations' alert list (QA L9).
            # Not 심각한/심각하게/심각히, which only say how bad a fault is (QA on f139cf1).
            and "경고" not in low and not _SEVERITY.search(low)):
        return [("logs_query", "kubernetes cause")]
    return None


# The order the inline code had (f612990); see the note above _Call.
_RUNGS: Tuple[Rung, ...] = (
    _paging, _vm_pair, _avi_service, _vm_lb, _ip_owner, _kb_followup, _solution, _vks_certs, _vcf_eos, _other_log_docs, _log_disk, _alert_detail, _alert_list, _logs_doc_ref, _logs_docs_chip, _kb_howto, _logs_docs,
    _chart_followup, _chart_bare, _slowdown, _incident, _vcenter_colour, _health_colour, _infra, _vmotion_summary, _vmotion_failed, _issues,
    _logs_password, _ops_own,
    _packet_drop,
    _capacity, _cluster_list, _host_list, _vm_allocated, _network_count, _nsx_fault, _nsx_backup, _nsx_only, _vm_host, _nsx_certs, _segment_vms, _login_events_stay,
    _logs, _vsan_precheck, _vsan_rebuild, _datastore_space, _host_certs, _sts_certs, _evaluation, _sweep_vcenter, _host_uptime, _sweep_nsx,
    _datastore_usage, _space_users_after_vcenter, _space_users_named,
    _physical_topology, _network_topology, _topology,
    _vks_docs, _kubernetes_alert_cause, _kubernetes_cause,
)


def pre_route(source: str, request: str, args: Dict[str, Any], last_product: Optional[str],
              mounted_tools: Set[str], last_kb: Optional[List[Dict[str, Any]]] = None,
              log_component: bool = False) -> Route:
    """Where to send a call before the chosen tool runs: [(target, why), ...]
    in the order to try, empty to let the chosen tool answer.

    The middleware tries them in turn and falls back to the chosen tool when
    every one raises. An alert+logs question also lists logs_query second, so
    a failing logs_incident still gets a log answer (the order the inline code
    had; review 2026-10-15).

    The decision is _RUNGS, asked in order; the first rung that answers (a route list, or [] for
    "stay") decides, and each rung's docstring says why it exists. In outline: paging (a continuation
    answers alone) -> the KB a logs answer named -> Operations' alert detail and alert list (from
    logs_*) -> the documents for a fix/procedure question -> the sentence shapes that answer alone
    (chart follow-up, slowdown, incident, a named object's health colour to Operations, issues, capacity,
    cluster list, host list (from nsx_query, a state from ops_*), VMs by what they were given, NSX subjects, segment VMs)
    -> login events stay with vCenter -> logs (alert+logs, log lines, a config change, a cause) ->
    vcenter_query for vSAN's pre-check, Operations for the rebuild reserve, vCenter for the datastore
    space/usage lists, host certificates and the sweep fleet queries, NSX for its sweep routes, the
    datastore's space users -> the physical, network and object topologies -> VKS documents on
    ops_query -> a Kubernetes cause to logs_incident (an alert) or logs_query.

    `log_component`: asked by the middleware before its marked call to vcenter_query -- would the place of a named log
    asked of logs_query be that call's (LOGS_WHERE)? The rung keeps its place in the order either way, so whatever came
    before it still comes before it.
    """
    token = _log_component_named.set(bool(log_component))
    try:
        return _pre_route(source, request, args, last_product, mounted_tools, last_kb)
    finally:
        _log_component_named.reset(token)


def _pre_route(source: str, request: Optional[str], args: Dict[str, Any], last_product: Optional[str],
               mounted_tools: Set[str], last_kb: Optional[List[Dict[str, Any]]]) -> Route:
    target_name = _target_name(args)
    call = _Call(source, request or "", args, last_product, mounted_tools, last_kb, target_name, bool(target_name))
    # First (G-67): "vMotion 이후 상태 어때?" is asked back from whichever tool it reaches. At the end it depended on the
    # tool -- a rung that moves a sentence to vCenter is no rung on vcenter_query, and "tools 설치 상태 어때?" was the Tools
    # table on two tools and the question on the third (review R783-4). The shape is narrow enough to come first.
    if asks_what_state(source, request or "", args, mounted_tools):
        return [(statefine.ROUTE, "the state of what")]
    for rung in _RUNGS:
        found = rung(call)
        if found is not None:
            return found
    return []


# The routes that analyse why something is wrong with one object (incident.py, Operations' slowdown answer and an object's
# health colour, logs_incident's cause analysis): what a legacy vCenter's sentence would be sent to, were it a VCF
# object's. targets.upgrade_reply answers those for a legacy vCenter (the admin, 2026-11-17).
_ANALYSIS_ROUTES = {("ops_query", "slowdown"), ("ops_query", "health colour"), ("logs_incident", "cause")}
# Judged as if every product were mounted and from every tool that is not the answer's: the decision is about the
# sentence, so each tool gives the same answer (health colour is not moved from vcenter_query, the logs cause only from
# the query tools -- one source alone would miss one of them). nsx_query takes no analysis route at all.
_ANALYSIS_MOUNT = frozenset({"vcenter_query", "ops_query", "logs_query", "logs_incident"})
_ANALYSIS_SOURCES = ("vcenter_query", "ops_query", "logs_query")


def _legacy_object(target, request: str, args: Dict[str, Any]) -> str:
    """The one object of the legacy vCenter the cause sentence names ("ks-vcs7 의 ks-esx7-01 응답없음 원인 분석" ->
    ks-esx7-01), or "": the `name` argument when it is not the vCenter's own, else the sentence's one name once the
    vCenter's name is out. A candidate only: that vCenter says whether it is one of its objects (targets.legacy_alarms)."""
    labels = target.domain.labels()
    name = _target_name(args).strip()
    if name and name.lower() not in labels and _NAME_WORD.fullmatch(name):
        return name
    bare = fleet_mod.without_target_name(target, request or "")
    found = _sentence_name(bare) if bare and bare != (request or "") else ""
    return "" if not found or found.lower() in labels else found


def asks_legacy_cause(request: str, args: Dict[str, Any], target) -> bool:
    """Whether the sentence naming legacy `target` is a cause analysis, by the gateway's own routes: the sentence as
    written, or without the target's name ("ks-vcs7 의 ks-esx7-01 응답없음 원인 분석" names one host of it). A how-to
    never reaches here (targets.gate returns before)."""
    name = _target_name(args).strip()     # the vCenter's own name too: "원인 분석해줘" + name ks-vcs7 is its analysis
    texts = [request or ""]
    bare = fleet_mod.without_target_name(target, request or "")
    if bare and bare != texts[0]:
        texts.append(bare)
    for text in texts:
        for source in _ANALYSIS_SOURCES:
            first = pre_route(source, text, {"name": name} if name else {}, None, set(_ANALYSIS_MOUNT), None)[:1]
            if first and (first[0][0] == incident.ROUTE or first[0] in _ANALYSIS_ROUTES):
                return True
    return False


# NSX as the alarms' owner (#659 G-44): "NSX 알람이 뜬 이유", "NSX 의 알람 원인", "NSX alarm root cause", "alarms in NSX why",
# "Why does NSX have alarms?". An allow-list, not a list of set-aside words (review R748-2, R748b-2: "NSX 알람 이외의",
# "말곤", "외에", "없이" each slipped past the word list): the subject is cut out, then the asking words, and only a
# sentence with nothing left is NSX's -- one unknown word ("호스트 쪽", "vCenter 알람", "말고 …", "인증서 때문") keeps Operations.
_NSX_ALARM_SUBJECT = re.compile(
    r"(?<![a-z])nsx(?:-t)?(?![a-z])(?:\s*(?:manager|매니저|edge|엣지)(?![a-z]))?\s*(?:(?:의|에서|에|쪽)\s*)?(?:뜬\s*)?"
    r"(?:알람|알림|경보|alarms?|alerts?)(?:이|가|은|는|을|를|들)?"
    r"|(?:alarms?|alerts?)\s+(?:of|in|on|from)\s+nsx(?:-t)?(?![a-z])"
    r"|(?<![a-z])nsx(?:-t)?\s+(?:have|has|got|raised?)\s+(?:any\s+|so\s+many\s+)?(?:alarms?|alerts?)", re.I)
_NSX_ALARM_ASKING = re.compile(
    r"원인(?:이|은|을)?|이유(?:가|는|를)?|왜|뜬|떴어|떴지|떠\s*있(?:지|어|나요|나)?|떠요|떠|뜨는|안\s*사라지(?:는|나|지)|계속|분석(?:해\s*줘)?"
    r"|보여\s*줘|알려\s*줘|정리(?:해\s*줘)?|뭐야|뭔가요|무엇|있어|있나요|"
    r"(?<![a-z])(?:why|does|do|is|are|the|root|cause|causes|reason|what|show|me|so|many|any)(?![a-z])"
    r"|[\s?.!,~]+", re.I)


def nsx_alarm_only(request: str) -> bool:
    """The sentence is NSX's alarms and the asking words, nothing else (#659 G-44, R748b-2)."""
    rest, n = _NSX_ALARM_SUBJECT.subn(" ", request or "")
    return bool(n) and not _NSX_ALARM_ASKING.sub("", rest).strip()


def post_route(payload: Optional[Dict[str, Any]], source: str, request: str,
               mounted_tools: Set[str]) -> Optional[Tuple[str, str]]:
    """Where to send a call after the chosen tool refused it: (target, why), or None."""
    target = owner_tool(refused_for(payload) or "", request)
    why = "owner"
    if target == "ops_query" and any(w in request.lower() for w in _NOT_MOUNTED):
        # "VCF Operations for Logs 에서 ..." is a logs question, not an Operations one.
        target = "logs_query" if "log" in request.lower() or "로그" in request else None
    if target == "logs_query" and not asks_for_log_lines(request):
        # vCenter's "로그·이벤트" topic also catches "syslog 설정 보여줘"
        # (a host setting) and "vCenter 이벤트" (not syslog): their
        # refusal is the honest answer, not a log search.
        target = None
    if (target == "ops_query" and source == "vcenter_query" and "nsx_query" in mounted_tools
            and "알람" in str((payload or {}).get("topic", ""))
            and nsx_alarm_only(request) and not is_how_to(request)):
        # vCenter refuses its alerts topic to Operations, but an NSX alarm is NSX's: "NSX 알람이 뜬 이유", "NSX alarm root
        # cause" that the product's alarm-cause judgement does not take (_nsx_fault) ended in Operations' alert table
        # (#659 G-44). nsx_query answers NSX's alarms with each alarm's cause.
        target, why = "nsx_query", "nsx alarm"
    if target is None:
        target, why = redirected_to(payload), "redirect"
    # Same product: its own refusal stands. Not mounted: the
    # refusal ("next version") is then the truth for this site.
    if not target or target not in mounted_tools or product_of(target) == product_of(source):
        return None
    return target, why


class Turn:
    """What the gateway remembers between questions: the product that answered last (paging) and
    the KBs the last logs answer named (fix follow-ups)."""
    __slots__ = ("not_green", "_last_product", "answers", "last_kb", "recent", "ops_next", "ops_cut", "ops_gantt", "rest_flight", "rest_done",
                 "listed", "more", "dropped", "eos_rows", "not_found", "copy_key", "last_ref", "last_ref_ended", "nsx_side", "nsx_seen",
                 "where_chips", "follow", "follow_written", "seen_too", "shadow_said", "unread", "avi_after",
                 "avi_kind", "avi_cut", "about_vm", "one_vm", "vc_log", "answer_of", "issues_seen", "rows", "drawn_at", "future_aside")

    def __init__(self) -> None:
        # How many times last_product was written: a call that wrote it ended with that product's answer (or, written
        # None, with the gateway's own), and one that did not left a value of an earlier call (infraline.py).
        self.answers = 0
        self._last_product: Optional[str] = None
        # (monotonic seconds, levels) the last Operations alert answer promised "나머지 보여줘" for (ops_promised_levels).
        self.ops_next: Optional[Tuple[float, List[str]]] = None
        # (monotonic seconds, level, rows drawn) of an alert gantt the shrink ladder cut (charts.cut_level): "나머지 보여줘" asks that level by name.
        self.ops_cut: Optional[Tuple[float, str, int]] = None
        # True from the first "나머지 보여줘" a cut gantt answered until the next alert question: the levels that follow come as gantts too.
        self.ops_gantt = False
        # The answer of a "나머지 보여줘" still being worked out: a second one that arrives meanwhile is the agent's parallel call, not the user.
        self.rest_flight: Optional["asyncio.Future"] = None
        # (monotonic seconds it came back, answer) of the last "나머지 보여줘", while no other question has come since (see REST_AGAIN_SECONDS).
        self.rest_done: Optional[Tuple[float, Any]] = None
        self.last_kb: Optional[List[Dict[str, Any]]] = None
        # The product whose document the other's was weighed against and dropped on the last question (_other_documents, and
        # nowhere else since W-779 step 5): its own "나머지" memory holds that page, which the user never saw (review R771r3-2).
        # NSX's is read only where NSX does not read its memory from the ledger (dropped_rest, nsx_reads_the_ledger).
        self.dropped: Optional[str] = None
        # The product whose answer to this question was asked for and not shown, while the answer that was shown opens the
        # very same page (same_page): the user saw that page, and that product's memory of it is written to the follow as
        # seen (follow_pick). Of this answer only -- follow_box clears it. (#1025, the NSX part, step 3)
        self.seen_too: Optional[str] = None
        # The VM the gateway's own answer of this call is about, by vCenter's name for it (the VM's load balancer): what
        # "이 VM" means after it (follow_commit, #953 C-09). Taken by the commit of the same call.
        self.about_vm: str = ""
        # (target, VM name) while the answer the user got last is vCenter's and about one VM: "스냅샷은?" right after it is that
        # VM's (ContextBox.last_vm). None after any other answer -- another product's, an error, one of the gateway's own.
        self.one_vm: Optional[Tuple[str, str]] = None
        # The answers of this conversation, the latest VC_LOG_KEPT: (the vCenters -- targets -- that gave it, empty for any other
        # answer and a failure; what it says about hosts, clusters ... -- pointing.digest). Each vCenter reads what came after
        # its own last one: "이 호스트" is not a host the user has left (turn_memory.Boundary). With the follow off as well.
        self.vc_log: List[Tuple[frozenset, Dict[str, Any]]] = []
        # The vCenters (targets) the last vCenter answer the user got came from: "총 188대 맞지?" after "ks-vcs7 VM 몇 대야?"
        # asks about ks-vcs7's (ContextBox.last_of, #1186 QA r1 P2-2), another product's answer between them or not (r2 P3).
        self.answer_of: Optional[frozenset] = None
        # (monotonic seconds, notgreen.Shown) of the not-GREEN list in the answer the user got last, None after any other answer: "red 는
        # 왜 그런거야?" is about it for notgreen.SECONDS (#1144).
        self.not_green: Optional[Tuple[float, "notgreen.Shown"]] = None
        # group -> (the product's value, the ledger's) of the difference the shadow reported last in this conversation: the
        # same difference at a later call is marked "again" (follow_shadow_report; QA r2 of #1082, P3).
        self.shadow_said: Dict[str, Tuple[Any, Any]] = {}
        # (monotonic seconds, product, rows shown) when the answer the user got last was a lifecycle table (eos_rows_shown):
        # "다른 버전은?" then asks that product for every row (EOS_OTHERS), or says every row was shown (EOS_EVERY_SHOWN).
        self.eos_rows: Optional[Tuple[float, str, str]] = None
        # (monotonic seconds, the question, its name, the place) of the last Avi members answer the user got: "나머지 보여줘"
        # asks Avi that question again from the place; with no place (None: its last row shown) it is said there is no more
        # (avi_members_rest, AVI_MEMBERS_END; #959 A-01), and with "" (rows cut by Avi's cap and no place to go on from) that
        # it cannot go on (AVI_MEMBERS_STOPPED; #1107 QA r1 P2-1).
        self.avi_after: Optional[Tuple[float, str, str, Optional[str]]] = None
        # The kind of Avi's answer while it is the answer the user got last (avi_kind; None after any other answer): after
        # any but the service list "나머지 보여줘" is told there is nothing to go on with (avi_no_rest, #959 A-03) instead of
        # reaching Avi, which would answer its virtual-service list.
        self.avi_kind: Optional[str] = None
        # What that answer said it left out at Avi's cap ("3개"; avi_cut_said), for avi_no_rest's words (#1126 QA r1 P3-1).
        self.avi_cut: str = ""
        # (monotonic seconds, request) of the latest calls, for name_from_recent.
        self.recent: List[Tuple[float, str]] = []
        # The user's last question that was not a continuation and was answered: the list "알림 나머지 보여줘" may continue.
        self.listed: Optional[str] = None
        # Whether the last answer offered more of that list ("나머지 보여줘" among its chips, "'다음 10줄 보여줘'" in its words).
        self.more = False
        # The last answer the user got was the second log-document chip's "찾지 못했습니다" (logdiskother.NotFound): right
        # after it a "나머지" continues nothing and a "해결 방법" follows nothing up, said in the gateway's words. Gone with the
        # next answer of anything else. What the user is shown after that is the ledger's to know -- the product reads its
        # memory from what the user was last shown (BRCM_LEDGER_FOLLOW=read, the default), so the page the search made
        # vCenter open is not what it continues (W-779 step 5: `vc_called`, `seen_doc`, the look at vCenter's answers for
        # that page's rest and the record's `asked` and `since` made up for a memory that was not read from the ledger).
        # The question back about an infrastructure's name is such an answer too (askback.Asked, #1025).
        self.not_found: Optional[Any] = None
        # The main-issues summary the user got, while no other answer has come since and it is younger than a question
        # back is kept (issuesfirst.Seen, #1146): whose it was and the object it named first -- what "가장 먼저 볼 것
        # 자세히" right after it is about, and what the summary's question back says was analysed.
        self.issues_seen: Optional[Any] = None
        # The names in the table the user got last (rowpick.Rows), and when a picture with numbers on it was: what "1번 VM 상세"
        # right after them is about.
        self.rows: Optional[Any] = None
        # The registered copy that gave the last answer (its domain key), "" for the default vCenter's and the other products'.
        self.copy_key = ""
        # The last answer was the ask-again about a period to come (_future_period): a "나머지" right after it goes on with the list before.
        self.future_aside = False
        self.drawn_at: Optional[float] = None
        # The "document · section" of the last vCenter document answer the user was shown ("KB 440685 · Cause"), "" once
        # another product answer was (_note_reading): what the chip offered under a held rest is chosen by.
        self.last_ref = ""
        # Whether that answer was the document's last page (vCenter says `more: "no"`): its rest is "문서의 끝입니다", so the
        # chip back to it under a held rest opens it again instead (logdiskother.NotFound.ended).
        self.last_ref_ended = False
        # Monotonic seconds when a "괜찮아?" verdict read the mounted NSX's alarms with no fleet router to ask the user's NSX
        # list again (statefine.read_nsx_alarms): NSX's "나머지" memory is that table until NSX answers the user again.
        self.nsx_side: Optional[float] = None
        # Monotonic seconds when NSX last answered the user: whether NSX_SIDE_REST may speak of the user's NSX list.
        self.nsx_seen: Optional[float] = None
        # The page chips the component answer the user got last handed out ("ESXi 호스트 로그 위치 (p.1) 보여줘", LOGS_WHERE),
        # character for character: only such a sentence asked of logs_query next opens its page in vcenter_query. Any
        # other call ends them (on_call_tool). Review R807-1: a pattern for "a page chip" in their place took every
        # "… (p.N) 보여줘" asked of logs_query after a vCenter answer -- "esx08 로그 위치 (p.1) 보여줘" opened an Arista
        # manual page where main gave esx08's lines. Not restored from the ledger: after a restart vCenter's own memory
        # of that answer is gone too, and the chip is Logs' sentence again, as on main.
        self.where_chips: Tuple[str, ...] = ()
        # W-779 step 2 (BRCM_LEDGER_FOLLOW): what vCenter's own memory held after the answers the user got, {target: {"ts":
        # time, "slot": {field: value}}} -- written by follow_commit only for an answer that reached the user -- and the part
        # of it the ledger has been given, {target: slot}: a row carries what changed since. Nothing reads them yet.
        self.follow: Dict[str, Dict[str, Any]] = {}
        self.follow_written: Dict[str, Dict[str, Any]] = {}
        # A Turn made while the ledger's file was resting (ledger.BACKOFF_SECONDS after a failure) started with no follow
        # though the file may hold this conversation's rows: None, or -- until the file is read (follow_late, at the next
        # question it can be) -- what the answers since then were: {"by": the products that answered, "wrote": the
        # question vCenter's memory was left with by an answer that was not its own (None: no such answer; SEVERAL: more
        # than one)}. Enough to treat the file's slots as follow_commit would have, answer by answer.
        self.unread: Optional[Dict[str, Any]] = None

    @property
    def last_product(self) -> Optional[str]:
        return self._last_product

    @last_product.setter
    def last_product(self, product: Optional[str]) -> None:
        self._last_product = product
        self.answers += 1

    def books(self) -> Tuple[Any, ...]:
        """What an answer the hand-over asks for writes here as it comes back (_forward: the product that answered, the
        count of answers, the KBs it named, what an Operations alert answer promised next). Taken before the question and
        put back when the answer is dropped: an answer the user never got is not the one that was answered last -- a turn
        left as vCenter's sent the next "나머지" there and wrote vCenter's memory of that answer into the ledger as the
        user's (follow_pick; QA of #1034)."""
        return (self._last_product, self.answers, self.last_kb, self.ops_next, self.ops_cut, self.ops_gantt)

    def put_back(self, books: Tuple[Any, ...]) -> None:
        self._last_product, self.answers, self.last_kb, self.ops_next, self.ops_cut, self.ops_gantt = books


# Conversations whose Turn stays in memory (ledger on); an older one starts again from its ledger row.
TURNS_KEPT = 500


def memory_key(context: Any) -> str:
    """Whose memory a call reads and writes. One slot for every chat ("global", single tenant, like the products' own
    VC_TURN_MEMORY=global): on 159 another chat's answer in between cleared the F3 follow-up (2026-10-22). With the
    conversation ledger on (BRCM_LEDGER=on, #672) the conversation the request names, when it names one."""
    from . import ledger
    # The header names are logged whether or not the ledger opens: on 159 (11-16) the file could not be opened, the
    # ledger was off, and the one fact the run was for -- which header carries a chat id -- was never logged (#672).
    key = ledger.conversation_key()
    return key if ledger.get() is not None else "global"


_follow_noted = False


@contextlib.contextmanager
def follow_box(turn: "Turn"):
    """The context box (W-779 step 2) set around the product call of an answer the user gets, so vCenter's own memory
    hands over what it wrote (vcenter_mcp.turn_memory.ContextBox). The box, or None -- BRCM_LEDGER_FOLLOW off, or no
    vcenter_mcp: then nothing is set and the product behaves as before. The box and Turn.follow do not need the ledger: with
    the ledger off (or its file not opening, or without the follow column) the follow of this process still works and only
    the recovery after a restart is missing (admin QA of #983: the first aim, answers the user never got not soiling the
    memory, is a matter of one process)."""
    global _follow_noted
    turn.seen_too = None
    if not ledger.follow_enabled():
        yield None
        return
    book = ledger.get()
    if (book is None or not book.has_follow) and not _follow_noted:
        _follow_noted = True
        # With the ledger simply off this is the plain default (follow read from the process): said once, not a warning.
        (log.warning if ledger.enabled() else log.info)(
            "handover ledger: the follow is kept in this process only -- the ledger is not open (BRCM_LEDGER=on and a "
            "file that opens) or has no follow column, so a restart forgets it")
    var, cls = backends.turn_context()
    if var is None:
        yield None
        return
    # The seed carries the time of each row too. Rows read from the file are already cut at BRCM_LEDGER_FOLLOW_HOURS
    # (ledger.last_follow); the ones this process wrote (Turn.follow) are not cut by time: what the product dropped is told
    # by TurnMemory._dropped, and a row it still holds must go on being read as off reads it (admin QA of #1001, P2-1).
    # A Turn made while the ledger's file rested (Turn.unread) has an empty follow that means "not read", not "no rows":
    # read from it, the products had nothing to go on with and answered worse than with the follow off (QA r1 of #1093,
    # F-3; CLAUDE.md's second exception, condition 2: no context, the product's memory as it is). Until the file is read
    # (follow_late) the box reads nothing and compares nothing -- the products answer from their own memory, as off --
    # and still holds what they write, so the answers in between are taken into the Turn as before.
    unread = turn.unread is not None
    box = cls(dict(turn.follow), shadow=ledger.follow_shadow() and not unread,
              read=frozenset() if unread else ledger.follow_groups())
    box.last_vm, box.last_of = turn.one_vm, turn.answer_of
    token = var.set(box)
    # The same box for NSX (#1025, the NSX part, step 1): its continuation memory writes its slot there under its own key
    # (nsx_mcp.turn_context.TARGET). A variable of its own package -- no import crosses the two products.
    nsx_var = backends.nsx_turn_context()[0]
    nsx_token = nsx_var.set(box) if nsx_var is not None else None
    try:
        yield box
    finally:
        if nsx_token is not None:
            nsx_var.reset(nsx_token)
        var.reset(token)


@contextlib.contextmanager
def vcenter_boundary(turn: "Turn"):
    """Around the product call: tells each vCenter what the user was answered since its own last answer, and takes which ones
    were asked this time. None when there is no vcenter_mcp."""
    cls = backends.turn_context()[1]
    if getattr(cls, "Boundary", None) is None:              # no vcenter_mcp, or one from before it: the feature is off, the call goes on
        yield None
        return
    boundary = cls.Boundary(turn.vc_log)
    token = cls.BOUNDARY.set(boundary)
    try:
        yield boundary
    finally:
        cls.BOUNDARY.reset(token)


VC_LOG_KEPT = 30


def vcenter_logged(turn: "Turn", boundary, payload: Any, answered_by: Optional[str], args: Any, said: str) -> None:
    """Add the answer the user got to Turn.vc_log. Never fails the answer."""
    if boundary is None:
        return
    try:
        # The gateway's own answer about one VM (Turn.about_vm) is the vCenter's it asked about that VM.
        gave = frozenset(boundary.answered) if answered_by == "vcenter" or (answered_by is None and turn.about_vm) else frozenset()
        if answered_by is None and isinstance(payload, dict) and (payload.get("used") or {}).get("source") == rowpick.SOURCE:
            # "9번 VM 상세" of a table of four: nothing was answered, and "2개만" after it is of the list on screen still.
            payload = {"ok": False, "error": "no_such_row"}
        about = boundary.digest(payload, said, str((args or {}).get("name") or ""))
        turn.vc_log = (turn.vc_log + [(gave, about)])[-VC_LOG_KEPT:]
    except Exception:                       # noqa: BLE001
        log.debug("the answer could not be read for vCenter's pointers", exc_info=True)


@contextlib.contextmanager
def follow_call(tool: str):
    """Around a question the gateway asks a product itself (Handover._call): what the product writes goes to a box of its
    own, kept with the tool in the outer box, so follow_pick can tell the answer the user got from the one thrown away."""
    var, cls = backends.turn_context()
    outer = var.get() if var is not None else None
    if outer is None:
        yield
        return
    # The inner box starts from what the outer one holds: the seed with this call's own writes over it (so a question of
    # ours reads what the answer so far wrote, not the ledger's older row).
    now = time.time()
    seed = dict(outer.seed)
    seed.update({t: {"ts": now, "slot": s} for t, s in outer.out.items()})
    inner = cls(seed, shadow=outer.shadow, read=outer.read)
    inner.last_of = outer.last_of
    inner.last_vm = outer.last_vm                       # "스냅샷은?" asked of another tool and handed to vCenter
    token = var.set(inner)
    nsx_var = backends.nsx_turn_context()[0]            # NSX writes to the same inner box (follow_box)
    nsx_token = nsx_var.set(inner) if nsx_var is not None else None
    try:
        yield
    finally:
        if nsx_token is not None:
            nsx_var.reset(nsx_token)
        var.reset(token)
        outer.calls.append((tool, inner.out))
        if tool == "vcenter_query" and inner.one_vm is not None:
            outer.one_vm = inner.one_vm                 # the last of our questions, as follow_pick takes its slots
            outer.answered = set(inner.answered)
        outer.compared.extend(inner.compared)           # a question of ours is a read of the product's memory too
        outer.epoch += 1                                # its writes may be dropped: the product reads its groups again


# vCenter's own words for the same reading (vcenter_mcp.tools._ASSUMED_VM; test_legacy_targets compares them): the conversation is one for every
# user until the ids come, so the VM may be another user's.
ASSUMED_VM = "직전에 다룬 {} 에 대한 질문으로 보고 답했습니다. 다른 대상이면 이름을 알려주세요."


def vm_just_shown(turn: "Turn", tool: str, request: str, args: Dict[str, Any]) -> str:
    """The VM "이 VM CPU 사용률은?" is about, "" where Operations goes on asking which (158, 12-29): the one of vCenter's answer right before it (Turn.one_vm), by the
    rule and the switches "스냅샷은?" follows there. The mounted vCenter's alone, and no longer than vCenter itself remembers; nothing new is kept for it."""
    if tool not in ("ops_query", "ops_get_metric") or turn.one_vm is None or turn.one_vm[0] or turn.unread is not None or "object" not in ledger.follow_groups():
        return ""
    at = float((turn.follow.get("") or {}).get("ts") or 0)
    return turn.one_vm[1] if time.time() - at <= askback.ttl() and backends.ops_points_at_a_vm(request, str(args.get("name") or "")) else ""


def vm_shown(box, answered_by: Optional[str]) -> Optional[Tuple[str, str]]:
    """(target, VM name) when the answer the user got is vCenter's and about one VM (Turn.one_vm), else None. What vCenter was
    asked for and another product or the gateway itself answered is not what the user saw."""
    said = box.one_vm if box is not None and answered_by == "vcenter" else None
    return said if said and said[1] else None


def follow_pick(box, answered_by: Optional[str], seen_too: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """The slots the answer the user got left: {target: slot}. The mounted vCenter's ("") and a fleet copy's (any other
    target) alike: when vCenter is the one that answered, the last question the gateway asked vcenter_query that wrote
    anything -- all its targets -- else the call's own writes. An answer of another product, or one the gateway asked for
    and dropped, leaves the mounted vCenter's memory out of the ledger (that was the "I answered last" of #669 R669-1). A
    copy's writes in the call's own box are kept as they are whoever answered (the limit of #983 QA P2-2: a copy that
    wrote inside a call another product answered is still written).

    NSX's slot (its own key, nsx_mcp.turn_context.TARGET; #1025, the NSX part) by the same rule as the mounted vCenter's:
    taken only when NSX is the one that answered -- the last question the gateway asked nsx_query that wrote it, else the
    call's own write. An NSX answer the gateway asked for and dropped (the document comparison, _other_documents) is not
    the user's, and its write stays out -- unless the answer that was shown opens the very same page (`seen_too`,
    Turn.seen_too): the user saw that page, NSX's memory of it is what a "나머지" handed to NSX goes on from, and it is
    written as seen (step 3; the same_page exception of the cover, kept by the ledger)."""
    if box is None:
        return {}
    nsx = backends.nsx_turn_context()[1]                # "" without nsx_mcp: no slot has that key
    picked = {t: s for t, s in box.out.items() if t not in ("", nsx)}
    default = None
    if answered_by == "vcenter":
        for tool, out in reversed(box.calls):
            if tool == "vcenter_query" and out:
                # the answer the gateway asked for: the mounted one and the copies
                picked.update({t: s for t, s in out.items() if t != nsx})
                default = out.get("")
                break
        else:
            default = box.out.get("")
    if default is not None:
        picked[""] = default
    if nsx and (answered_by == "nsx" or seen_too == "nsx"):
        for tool, out in reversed(box.calls):
            if tool == "nsx_query" and nsx in out:
                picked[nsx] = out[nsx]
                break
        else:
            if nsx in box.out:
                picked[nsx] = box.out[nsx]
    return picked


# The shadow period (W-779 step 3): every comparison counted per group, the differences logged -- at most
# SHADOW_LINES_PER_MINUTE lines a minute, and a summary every SHADOW_SUMMARY_EVERY comparisons, so a log that is read once
# a day still says how often the product's memory and the ledger disagreed.
SHADOW_SUMMARY_EVERY = 200
SHADOW_LINES_PER_MINUTE = 30
SHADOW_VALUE_CHARS = 40
_shadow_stats: Dict[str, List[int]] = {}               # group -> [compared, differ]
_shadow_state: Dict[str, Any] = {"total": 0, "held": 0, "window": 0.0, "lines": 0, "again": 0}


def shadow_reset() -> None:
    """Forget the counts (tests)."""
    _shadow_stats.clear()
    _shadow_state.update(total=0, held=0, window=0.0, lines=0, again=0)


def _shadow_text(value: Any) -> str:
    """A value as the log shows it: masked like the request column, cut short."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
        except (TypeError, ValueError):
            text = str(value)
    text = ledger.masked(text)
    return text if len(text) <= SHADOW_VALUE_CHARS else text[:SHADOW_VALUE_CHARS] + "..."


def _shadow_empty(value: Any) -> bool:
    return value in ("", 0, None) or value == {} or value == ("", "", "")


def follow_shadow_report(box, turn: Optional["Turn"] = None) -> None:
    """After the product call: the comparisons its read methods left in the box (turn_memory.ContextBox.compared), counted,
    and the differences logged. NSX's lines are in the same list under group names of their own ("nsx.doc", "nsx.rest";
    nsx_mcp.turn_context.compare -- #1025, the NSX part, step 2). Never changes the answer and never raises.

    `turn`: the conversation. A difference of a group whose two values are the ones this conversation's last line of that
    group had is the same finding met again -- NSX looks at the document it holds on every question that reaches its
    document path, so one stale document gave a line per question (QA r2 of #1082, P3). It is still counted and still
    logged, marked ", again", and the summary says how many were; a group that compares equal in between starts over."""
    if box is None or not getattr(box, "shadow", False) or not box.compared:
        return
    try:
        said = getattr(turn, "shadow_said", None)
        for target, group, method, same, mine, theirs, seed_age, slot_age in box.compared:
            counts = _shadow_stats.setdefault(group, [0, 0])
            counts[0] += 1
            _shadow_state["total"] += 1
            if same and said is not None:
                said.pop(group, None)
            if not same:
                counts[1] += 1
                again = said is not None and said.get(group) == (mine, theirs)
                if said is not None:
                    said[group] = (mine, theirs)
                if again:
                    _shadow_state["again"] += 1
                now = time.monotonic()
                if now - _shadow_state["window"] >= 60:
                    _shadow_state["window"], _shadow_state["lines"] = now, 0
                if _shadow_state["lines"] < SHADOW_LINES_PER_MINUTE:
                    _shadow_state["lines"] += 1
                    kind = ("the ledger has nothing" if _shadow_empty(theirs)
                            else "the product has nothing" if _shadow_empty(mine) else "they differ")
                    log.info("handover ledger shadow: %s.%s: %s%s (target %r, ledger row %s): product %s, ledger %s",
                             group, method, kind, ", again" if again else "", target,
                             "none" if seed_age is None else f"{seed_age:.0f} s old",
                             _shadow_text(mine), _shadow_text(theirs))
                else:
                    _shadow_state["held"] += 1
            if _shadow_state["total"] % SHADOW_SUMMARY_EVERY == 0:
                parts = ", ".join(f"{g} {d}/{c}" for g, (c, d) in sorted(_shadow_stats.items()))
                log.info("handover ledger shadow: %d comparisons, %d differ (%s), %d of them again; %d lines held back",
                         _shadow_state["total"], sum(d for _, d in _shadow_stats.values()), parts, _shadow_state["again"],
                         _shadow_state["held"])
    except Exception:                       # noqa: BLE001 - the shadow is a log, not a part of the answer
        log.debug("handover ledger shadow: report failed", exc_info=True)


# More than one question (Turn.unread["wrote"]): no slot can equal them all.
SEVERAL = object()


def _blanked(held: Dict[str, Any], names) -> Dict[str, Any]:
    """The fields of `names` that hold something, each as the empty value of its own type."""
    return {name: type(held[name])() for name in names if held.get(name)}


def _asked_of_vcenter(box) -> Optional[Dict[str, Any]]:
    """What a call left the mounted vCenter's memory with: the last question the gateway asked vCenter that wrote anything,
    else the call's own write. None: vCenter's memory was not written."""
    wrote = None
    for tool, out in reversed(box.calls if box is not None else []):
        if tool == "vcenter_query" and out:
            wrote = out.get("")                 # the last question the gateway asked vCenter that wrote anything
            break
    if wrote is None and box is not None:
        wrote = box.out.get("")
    return wrote


def _vcenter_faded(held: Dict[str, Any], another_answered: bool, wrote, cls) -> Dict[str, Any]:
    """The fields of the mounted vCenter's slot that answers which were not vCenter's empty (follow_commit; follow_late
    for the answers of a Turn made while the file rested). `another_answered`: one of them was another product's;
    `wrote`: what they left vCenter's memory with (_asked_of_vcenter; SEVERAL when they were not one question)."""
    emptied: Dict[str, Any] = {}
    if another_answered:
        # The last answer the user saw is another product's: the document vCenter held before it (or the one a question
        # of ours made it open and was dropped) is not what "더 자세히" is about any more -- the document group is emptied.
        emptied = _blanked(held, cls.group_fields("doc"))
    if wrote is not None:
        # vCenter's own memory took a new question (or lost it: a failed answer) in this call, and the answer the user
        # got was not vCenter's -- an error it gave, a page the gateway dropped, another product's answer (W-779 5,
        # QA of #1021 P1, P2-1). What the user was last shown is then not the question the row before it holds, and
        # a "해결 방법" is not to follow that one up: the group "question" is emptied, as the product emptied it.
        fields = cls.group_fields("question")
        if wrote is SEVERAL or any(wrote.get(name) != held.get(name) for name in fields):
            emptied.update(_blanked(held, fields))
    return emptied


def _nsx_faded(held: Dict[str, Any], nsx_groups) -> Dict[str, Any]:
    """The fields of NSX's slot that an answer of another product empties: the last answer the user saw is that product's,
    so the document NSX held before it is not what the next "나머지" continues."""
    emptied = _blanked(held, nsx_groups.get("doc", ()))
    if held.get("last_was_kb"):
        # The document was NSX's last answer and stood over the list before it: with the document gone that list
        # would be "the last thing NSX showed" again, and a "나머지" read from the ledger went on with rows from
        # two answers back (QA of #1080, P3-2: "세그먼트 목록" -> "NSX Edge 배포 방법" -> vCenter's "VM 목록" -> NSX
        # "나머지" gave segments 16~19). The list goes with the document that covered it. A list that was NSX's
        # last answer stays, as vCenter's rest group does.
        emptied.update(_blanked(held, nsx_groups.get("rest", ())))
    return emptied


def _unread_note(notes: Dict[str, Any], box, answered_by: Optional[str]) -> None:
    """One answer of a Turn whose follow has not been read from the file yet (Turn.unread), for follow_late."""
    notes["by"].add(answered_by)
    wrote = _asked_of_vcenter(box) if answered_by != "vcenter" else None
    if wrote is not None:
        mine = {name: wrote.get(name) for name in type(box).group_fields("question")}
        notes["wrote"] = mine if notes["wrote"] in (None, mine) else SEVERAL


def _nsx_page_read_on(entry: Dict[str, Any], row: Dict[str, Any]) -> None:
    """NSX's slot written in the window by an answer that went on with a document (F-3 of #1093's QA): NSX hands over what
    the ledger says the user saw with its call's writes over it (nsx_mcp.turn_context.hand_over), and in the window the
    box had no row -- so the page it moved on to came with no document name ("kb_article") and no "the last answer was a
    document" ("last_was_kb"), and the next "나머지" had nothing to go on with. When the page is of the document the file's
    row was reading, those two are the row's: the window read on in it."""
    slot = entry.get("slot") or {}
    page = slot.get("kb_page") if isinstance(slot.get("kb_page"), dict) else {}
    if slot.get("kb_article") or not page.get("kb_id") or page.get("kb_id") != row.get("kb_article"):
        return
    entry["slot"] = {**slot, "kb_article": row["kb_article"], "last_was_kb": bool(row.get("last_was_kb"))}


def follow_late(turn: "Turn", found: Dict[str, Dict[str, Any]]) -> None:
    """The follow of a Turn made while the ledger's file rested, read now (`found`: ledger.last_follow). A slot an answer
    has written since is the newer one and stays -- it was written over an empty seed, and what it lacks of the file's
    row is not put back: which of its empty fields the product emptied cannot be told. A slot only the file has is taken
    with its row's time, less what the answers since would have emptied in it (Turn.unread), and counts as written."""
    notes, turn.unread = turn.unread, None
    if not notes:
        return
    try:
        cls = backends.turn_context()[1]
        _nsx_var, nsx, nsx_groups = backends.nsx_turn_context()
        since = "" in turn.follow
        for target, row in found.items():
            if target in turn.follow:
                if nsx and target == nsx:
                    _nsx_page_read_on(turn.follow[nsx], row["slot"])
                continue
            held = row["slot"]
            emptied: Dict[str, Any] = {}
            if target == "" and cls is not None:
                emptied = _vcenter_faded(held, any(by not in (None, "vcenter") for by in notes["by"]), notes["wrote"], cls)
            elif nsx and target == nsx and any(by not in (None, "nsx") for by in notes["by"]):
                emptied = _nsx_faded(held, nsx_groups)
            turn.follow[target] = {"ts": row["ts"], "slot": {**held, **emptied} if emptied else held}
            turn.follow_written[target] = held
        if notes.get("object") and not since:
            # The gateway's own answer about one VM since, and no answer of vCenter's: "이 VM" is that VM (#953 C-09).
            # With the time it was shown, not this one: a file that rested longer than vCenter's memory lasts gave a VM the
            # product had dropped ten minutes of life again (#1159 Codex P2, second). And not over a row written since.
            shown, at = notes["object"]
            row = turn.follow.get("") or {}
            if float(row.get("ts") or 0) <= at:
                turn.follow[""] = {"ts": at, "slot": _about(row.get("slot") or {}, float(row.get("ts") or 0), shown, at)}
    except Exception:                       # noqa: BLE001
        log.debug("handover ledger: the follow read late could not be taken", exc_info=True)


def _vcenter_memory_ttl() -> float:
    """How long vCenter keeps its memory without a write (VC_TURN_MEMORY_TTL, its own setting and default)."""
    try:
        return float(os.environ.get("VC_TURN_MEMORY_TTL") or 600)
    except ValueError:
        return 600.0


def _object_shown(box, vm: str) -> Dict[str, Any]:
    """The object group vCenter's memory took in this call when that object is `vm`, else {}: the gateway's answer names a
    VM vCenter found, and the question it asked vCenter about that VM is the one that wrote it."""
    wrote = _asked_of_vcenter(box) if vm else None
    if not wrote or wrote.get("name") != vm:
        return {}
    # `seen` as it was written, or not at all; the other fields are strings.
    return {name: wrote.get(name) or "" for name in type(box).group_fields("object") if name != "seen" or wrote.get(name)}


def _about(held: Dict[str, Any], ts: float, shown: Dict[str, Any], at: Optional[float] = None) -> Dict[str, Any]:
    """vCenter's slot after an answer of the gateway's own about one VM: "이 VM" is that VM, and what the user saw before
    it goes on as before ("VM 목록" -> this answer -> "나머지 보여줘"). `at`: when it was given, now unless said. A slot older by then than vCenter's memory lasts gives only the
    object: with a new time the list in it, which the product has dropped, would be continued again."""
    if (time.time() if at is None else at) - ts > _vcenter_memory_ttl():
        held = {**held, **_blanked(held, list(held))}
    return {**held, **shown}


def follow_commit(turn: "Turn", box, answered_by: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """Take the answer's slots into the turn (Turn.follow) and return the ones the ledger does not have yet, this answer's
    or an earlier one's that could not be written -- the follow of this answer's row ({} writes NULL: nothing changed). An answer of another product (not vCenter) also empties the
    document group of the mounted vCenter's slot, once -- and an answer of a product that is not NSX the document group
    of NSX's slot, by the same reasoning. Never fails the answer: it is the gateway's record."""
    try:
        picked = follow_pick(box, answered_by, getattr(turn, "seen_too", None))
        keep_ts: Dict[str, float] = {}
        about, turn.about_vm = getattr(turn, "about_vm", ""), ""
        shown = _object_shown(box, about) if answered_by is None else {}
        if turn.unread is not None:
            _unread_note(turn.unread, box, answered_by)
            if shown and "" not in turn.follow:
                turn.unread["object"] = (shown, time.time())        # put over the file's row when it is read (follow_late)
                shown = {}
        if answered_by != "vcenter" and "" not in picked and "" in turn.follow:
            held = turn.follow[""].get("slot") or {}
            emptied = _vcenter_faded(held, answered_by is not None, _asked_of_vcenter(box), type(box))
            if emptied:
                picked[""] = {**held, **emptied}
                # Only the document and question groups are changed: the slot keeps the time of the row it came from, so a list
                # the product has dropped since stays dropped (admin QA of #1001, P2-2). The ledger row of this answer is a new row.
                keep_ts[""] = turn.follow[""].get("ts") or 0
        if shown:
            row = turn.follow.get("") or {}
            picked[""] = _about(picked.get("") or row.get("slot") or {}, float(row.get("ts") or 0), shown)
            keep_ts.pop("", None)                   # written now, as vCenter's own slot is
        _nsx_var, nsx, nsx_groups = backends.nsx_turn_context()
        if nsx and answered_by not in (None, "nsx") and nsx not in picked and nsx in turn.follow:
            # The same for NSX's slot. Its list fields stay (as vCenter's rest group does), and so does the time of the row
            # the slot came from.
            held = turn.follow[nsx].get("slot") or {}
            emptied = _nsx_faded(held, nsx_groups)
            if emptied:
                picked[nsx] = {**held, **emptied}
                keep_ts[nsx] = turn.follow[nsx].get("ts") or 0
        now = time.time()
        for target, slot in picked.items():
            turn.follow[target] = {"ts": keep_ts.get(target) or now, "slot": slot}
        # And what the file still lacks of the answers before (#1159 Codex P2): a slot taken while the file rested, or laid
        # over its row by follow_late, was never a write of a later answer -- the file kept the VM of two answers back,
        # and after a restart "이 VM" was that one. Not while the row is unread, and not one older than the products keep
        # their memory: with this row's time it would be continued again.
        late = {} if turn.unread is not None else {
            t: e["slot"] for t, e in turn.follow.items() if now - float(e.get("ts") or 0) <= _vcenter_memory_ttl()}
        return {t: s for t, s in {**late, **picked}.items() if turn.follow_written.get(t) != s}
    except Exception:                       # noqa: BLE001
        log.debug("handover ledger: the follow column of this answer could not be made", exc_info=True)
        return {}


def make_middleware(mounted_tools: Set[str]):
    """Build the middleware; only forward to tools that are actually mounted."""
    from .flow import note_route
    from fastmcp.server.middleware import Middleware
    from mcp.types import CallToolRequestParams

    class OwnerHandover(Middleware):
        def __init__(self) -> None:
            super().__init__()
            # Per memory_key: one "global" slot today (see memory_key).
            self._turns: Dict[str, Turn] = {}

        def _turn(self, context) -> Turn:
            key = memory_key(context)
            turn = self._turns.pop(key, None)
            if turn is None:
                if len(self._turns) >= TURNS_KEPT:
                    # Keyed by conversation the dict would grow for ever; the least recently used goes (R674-7), and
                    # the ledger keeps what it needs.
                    self._turns.pop(next(iter(self._turns)))
                turn = Turn()
                book = ledger.get()
                if book is not None:
                    # A restart, or a conversation first seen by this process: the product whose answer the user saw
                    # last, when recent (#672). Only the product: its page memory is the product's, in-process and one
                    # for all chats -- after a restart "나머지" reaches the right product, which may have nothing left.
                    turn.last_product = book.resume(key)
                    if ledger.follow_enabled() and book.has_follow:
                        turn.follow = book.last_follow(key)
                        turn.follow_written = {t: v["slot"] for t, v in turn.follow.items()}
                        if book.paused():
                            # The file is resting, or this read failed: {} is "not read", not "no rows". The Turn would
                            # keep it for as long as it lives, and the first answer after the rest would write its slot
                            # over the row the file still has (admin decision on #1083, 4). Read at a later question.
                            turn.unread = {"by": set(), "wrote": None}
            elif turn.unread is not None:
                book = ledger.get()
                found = book.last_follow(key) if book is not None else {}
                if book is None or not book.paused():
                    # Read (or the ledger has been closed since, and there is nothing to wait for). While the file
                    # rests {} is still "not read" -- a read that fails rests it again -- and the next question tries.
                    follow_late(turn, found)
            self._turns[key] = turn                     # most recently used last
            return turn

        async def on_call_tool(self, context, call_next):
            if _forwarding.get():
                return await call_next(context)
            # The answer the user gets, not the gateway's own questions (they returned above): which infrastructure it
            # was read from, when several are registered (infraline.py). Only an answer this call ended with.
            turn = self._turn(context)
            # The chips of the component answer before this call hold for this call alone: whatever is answered now,
            # by any return below, they are no longer under the last answer (Turn.where_chips).
            offered, turn.where_chips = turn.where_chips, ()
            _where_offered.set(offered)
            request = str((context.message.arguments or {}).get("request") or "")
            # "알림 나머지 보여줘": asked as the bare continuation from here on -- the routing, the repeat guard below and the
            # product all read only that (#659 G-07). Before the rest of the call, so every reader sees one sentence.
            said = request
            # A rest that is turned down or ordered about is not asked to be shown (restaside.py, QA of #1173): answered here,
            # no product asked, the list left where it was. "나머지는 됐고, 호스트 목록 보여줘" is asked as what is behind it.
            aside = restaside.read(strip_question_label(fold_blank_runs(request)))
            if aside:
                log.info("handover: %r does not ask for the rest (%s); answered here", request, aside)
                note_route(f"the rest {aside}: not continued")
                # An answer the user gets, though it returns before the rest of the call: the summary's record ends
                # with it as with any other (QA of #1193 F5).
                issuesfirst.expire(turn)
                issuesfirst.after(turn, turn.issues_seen, None)
                return as_result(restaside.answer(aside, turn.more))
            # A greeting, or a question about the assistant itself: no product has an answer to it (helpask.py). The turn is left as it was, as above.
            about_us = helpask.asked(strip_question_label(fold_blank_runs(request)), dict(context.message.arguments or {}))
            if about_us:
                log.info("handover: %r is about the assistant (%s); answered here", request, about_us)
                note_route(f"{about_us}: answered by the gateway")
                turn.rest_done = None
                issuesfirst.expire(turn)
                issuesfirst.after(turn, turn.issues_seen, None)
                return as_result(helpask.answer(about_us, mounted_tools, language.current() == "en" or (language.enabled() and language.asked_in(request) == "en")))
            behind = restaside.asked_behind(strip_question_label(fold_blank_runs(request)))
            if behind:
                log.info("handover: %r turns the rest down; asked as %r", request, behind)
                note_route(f"the rest turned down, asked as {behind!r}")
                args = dict(context.message.arguments or {})
                args["request"] = request = behind
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            alone = restaside.beside_a_declined_list(strip_question_label(fold_blank_runs(request))) if context.message.name == "vcenter_query" else ""
            alone = alone or (pair_clue_said(request) if "nsx_query" in mounted_tools and context.message.name in QUERY_TOOLS else "")
            if alone:
                log.info("handover: %r asked as %r", request, alone)
                note_route(f"asked as {alone!r}")
                args = dict(context.message.arguments or {})
                args["request"] = request = alone
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            by_version, whose = await self._vcenter_of_version(context, call_next, request, turn)
            if by_version:
                log.info("handover: %r asked as %r", request, by_version)
                note_route(f"vCenter said by its version: asked as {by_version!r}")
                args = dict(context.message.arguments or {})
                args["request"] = request = by_version
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            ops_alerts = bool(turn.ops_next and time.monotonic() - turn.ops_next[0] <= OPS_NEXT_TTL)
            askback.expire(turn)
            issuesfirst.expire(turn)
            rowpick.expire(turn)
            request = askback.named_list(turn, request, dict(context.message.arguments or {}), ops_alerts)
            # A list that was shown whole has nothing to continue: "호스트 목록 나머지" after all four hosts, or "알림 나머지" after
            # vCenter's one-page alarm table, is asked as said, as on main (review R760r2-2).
            plain = bare_continuation(strip_question_label(fold_blank_runs(request)),
                                      turn.last_product or product_of(context.message.name or ""),
                                      turn.listed if turn.more else None, ops_alerts)
            if not plain and rest_of_an_unseen_list(context.message.name or "", strip_question_label(fold_blank_runs(request)),
                                                    dict(context.message.arguments or {}), turn):
                plain = "나머지 보여줘"
            if plain:
                log.info("handover: %r continues the last list; asked as %r", request, plain)
                note_route(f"continuation with its list noun: asked as {plain!r}")
                args = dict(context.message.arguments or {})
                args["request"] = request = plain
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            why_red = self._why_red(context, request, turn)
            if why_red is not None and why_red.ask is None:
                # Nothing of the call as it came: another tool may be asked, and `alert`, `limit` ... are not its arguments.
                request = why_red.request
                context = context.copy(message=CallToolRequestParams(name="ops_query", arguments={"request": request}))
            row = None if plain or why_red is not None else await self._row_said(context, call_next, request, turn)
            if row is None and not plain and why_red is None and rowpick.enabled() and "ops_query" in mounted_tools \
                    and context.message.name in ("vcenter_query", "ops_query") and not _names_a_host(str((context.message.arguments or {}).get("name") or "")):
                row = rowpick.these_hosts(strip_question_label(fold_blank_runs(request)), turn.rows)
                if row is not None:
                    note_route("the hosts of the last table: " + ("asked of every host" if isinstance(row, rowpick.Picked) else "not known which"))
            # A chip of Operations' own table about its VM that has a legacy vCenter's name: refused, it could be asked no way at all (#1195, 158 12-28).
            of_vm = rowpick.its_own_chip(turn.rows, request, str((context.message.arguments or {}).get("name") or "")) \
                if row is None and not plain and why_red is None and rowpick.enabled() and "ops_query" in mounted_tools \
                and context.message.name in ("vcenter_query", "ops_query") else ""
            if of_vm and [t.domain.name.lower() for t in targets_mod.legacy_named(targets_mod.configured(), request)] == [of_vm.lower()]:
                note_route(f"row: {of_vm!r} is the VM of Operations' table, not the legacy vCenter")
                row = rowpick.Picked(of_vm, request, f"앞 표의 VM {of_vm} 로 읽었습니다(같은 이름의 레거시 vCenter 가 아님).", "ops_query", turn.rows)
            else:
                of_vm = ""
            row_held = rowpick.held(row, turn.rows) if isinstance(row, str) else None
            if of_vm:
                context = context.copy(message=CallToolRequestParams(name="ops_query", arguments={"request": request}))
            elif isinstance(row, rowpick.Picked):
                args = dict(context.message.arguments or {})
                args["request"] = request = row.request
                args["name"] = row.name
                if row.tool and row.tool in mounted_tools and row.tool != context.message.name:
                    note_route(f"row: asked of {row.tool}, not {context.message.name}")
                    args = {"request": row.request, "name": row.name}                   # nothing else of the call as it came: `alert`, `metric` ... are not its arguments
                    context = context.copy(message=CallToolRequestParams(name=row.tool, arguments=args))
                else:
                    context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            # A registered infrastructure's name with one letter wrong, in a sentence that picks an infrastructure by
            # name: asked with the registered name in its place, the answer headed with how it was read (infratypo.py --
            # 159 11-21, the model sent "ks-sddd9-mgr… 주요 이슈 정리해줘" for the user's "ks-sddc9-mgr…" and got Operations'
            # "객체 0개"; 11-23 #790, asked back, it misspelt the chip again and printed the chip as its answer).
            typo = await self._misspelt_infra(context, call_next, request)
            read_as = name_ask = None        # name_ask: the reading the user is asked about instead of an answer
            exact = typo is not None and typo.scope and typo.right
            if exact and typo.unconfirmed:
                typo = None      # a right name that may be a VM's: nothing misread, so nothing to ask -- asked as it came
            if typo is not None and typo.beside_only:
                # The sentence says the registered name; only the argument beside it is a letter off. The sentence
                # stands, with the argument as the sentence has it -- no question whose chip is the sentence itself.
                log.info("handover: name %r beside a sentence that names %r right; asked with the sentence's", typo.said, typo.label)
                note_route(f"infrastructure name one letter off in `name` only: {typo.said!r} set to {typo.name!r}")
                args = dict(context.message.arguments or {})
                args["name"] = typo.name
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            elif typo is not None and (typo.unconfirmed or (infratypo.ask_back() and not exact)):
                # Not confirmed that the name is no VM's (the probe failed or timed out): the name may be right, and a
                # question costs one press where a wrong infrastructure's answer costs trust. BRCM_INFRA_TYPO_ASK=on: always.
                log.info("handover: %r is not a registered infrastructure; asked whether %r was meant", typo.said, typo.label)
                note_route(f"infrastructure name one letter off: {typo.said!r}, asked whether {typo.label!r} was meant"
                           + (" (VM not confirmed)" if typo.unconfirmed else ""))
                name_ask = typo
            elif typo is not None:
                # The question is answered as if it had come spelt right -- the same route, the same memory (Turn, ledger,
                # the fleet router's `last`): it is the answer the user gets.
                log.info("handover: %r is not a registered infrastructure; read as %r", typo.said, typo.label)
                note_route(f"infrastructure name one letter off: {typo.said!r} read as {typo.label!r}" if not exact else
                           f"`name` is the registered infrastructure {typo.label!r}: Operations asked for all of it")
                if typo.scope:
                    note_route(f"`name` taken off: the infrastructure {typo.label!r} is the scope")
                args = dict(context.message.arguments or {})
                args["request"] = request = typo.request
                if typo.scope:
                    args.pop("name", None)         # the infrastructure is the scope; Operations answers for all of it
                elif "name" in args or typo.name:
                    args["name"] = typo.name
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
                read_as = typo
            pointed = vm_just_shown(turn, context.message.name or "", request, dict(context.message.arguments or {})) if name_ask is None else ""
            if pointed:
                log.info("handover: %r asked of %s is about %s, the VM the last answer was about", request, context.message.name, pointed)
                note_route(f"the VM pointed at is the one just shown: {pointed!r}")
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=dict(context.message.arguments or {}, name=pointed)))
            # Read as the routing reads it: 159 asks with the sheet's question number ("Q4 나머지 보여줘", round-2 review).
            # Not where the name is asked about: the question is the answer, whatever the sentence it stands in would continue.
            rest = name_ask is None and asks_for_rest(strip_question_label(fold_blank_runs(request)))
            if not rest and name_ask is None:
                asked_again = self._future_period(context, request, said, turn)
                if asked_again is not None:
                    return asked_again
            if rest and self._nsx_side_rest(context, turn):
                log.info("handover: %r would continue the NSX alarm table a verdict read; said so", request)
                note_route("rest of NSX after the verdict's alarm read: not continued")
                listed = turn.nsx_seen is not None and turn.nsx_side - turn.nsx_seen <= NSX_SIDE_SECONDS
                return as_result(dict(NSX_SIDE_REST if listed else NSX_SIDE_NONE))
            avi_from = self._avi_members_rest(turn, request) if name_ask is None else None
            if avi_from is not None and "request" not in avi_from:
                if avi_from.get("stopped"):
                    log.info("handover: %r after Avi's members table cut at its cap with no place; cannot continue", request)
                    note_route("avi members: the rest after a table cut with no place; cannot continue")
                    return as_result(dict(AVI_MEMBERS_STOPPED))
                log.info("handover: %r after Avi's members table showed its last row; nothing to continue", request)
                note_route("avi members: the rest after the last row; nothing to continue")
                return as_result(dict(AVI_MEMBERS_END))
            if avi_from is not None:
                # Avi's members table goes on from the place its last answer named, whichever tool the continuation came in
                # on: asked of avi_query as that question with the place (Turn.avi_after) -- the routing, the VM column and
                # the bookkeeping below see an avi_query call, as for the first page.
                log.info("handover: %r continues Avi's members table; asked of avi_query from its place", request)
                note_route("avi members: the rest asked of avi_query from the place of the last answer")
                rest = True
                context = context.copy(message=CallToolRequestParams(name="avi_query", arguments=avi_from))
            if (name_ask is None and turn.avi_kind is not None and turn.avi_kind not in (AVI_LISTS_AGAIN, "members")
                    and turn.last_product == "avi" and "avi_query" in mounted_tools
                    and avi_kind_rest(request)):
                # Right after Avi's answer the bare continuation is routed to Avi (last_product), and Avi -- with no paging
                # and no memory -- reads it as "list the virtual services": a table the user never saw. The members
                # table's continuation is #1107's (avi_after, above); the service list's is Avi's own list again. The other
                # shapes go to Avi and are judged by its answer (_avi_no_rest_after).
                log.info("handover: %r after Avi's %s answer; nothing to continue", request, turn.avi_kind or "kindless")
                note_route(f"avi {turn.avi_kind or 'kindless'}: the rest after an answer that is no service list; nothing to continue")
                return as_result(avi_no_rest(turn.avi_kind, turn.avi_cut))
            if rest and turn.rest_flight is not None:
                # The agent called "나머지 보여줘" twice in one turn, the second while the first was still running (159 #728, 11-18:
                # two vcenter_query calls 0.4 s apart; the first answered WARNING's rows left out of the gantt, the second moved the
                # list on to rows 16~17, and the model showed the second -- the rows in between were skipped). Each call moves a
                # list on, so the second gets the first one's answer instead of a page nobody asked for. Only while the first runs:
                # a client that waits for an answer before it asks again is never caught.
                log.info("handover: %r asked again while the first was running; the same answer", request)
                note_route("rest asked twice at once: the first one's answer")
                try:
                    return await asyncio.shield(turn.rest_flight)
                except Exception:  # noqa: BLE001 - the first one failed: this one is asked as it came
                    pass
            if not rest:
                turn.rest_done = None
            elif turn.rest_done is not None and time.monotonic() - turn.rest_done[0] <= rest_again_seconds() and from_agent():
                log.info("handover: %r again %.1f s after the last one, nothing asked between; the same answer",
                         request, time.monotonic() - turn.rest_done[0])
                note_route("rest asked again at once: the last answer")
                return turn.rest_done[1]
            aside_before, turn.future_aside = turn.future_aside, False
            flight = asyncio.get_running_loop().create_future() if rest else None
            if flight is not None:
                turn.rest_flight = flight
            box = boundary = None                       # the context box of the product call (follow_box), vcenter_boundary
            try:
                before, product_before = turn.answers, turn.last_product
                said_before, seen_before = turn.not_found, turn.issues_seen
                avi_before = (turn.avi_kind, turn.avi_cut)
                room = infratypo.reserve(read_as) if read_as is not None else None
                of_token = fleet_mod.OF_OBJECT.set(of_vm) if of_vm else None
                try:
                    with vcenter_boundary(turn) as boundary, follow_box(turn) as box:
                        # The question goes the way every answer goes from here: the ledger's row, and the end of what the
                        # answer before it had left to continue (#957 G-64 (3): returned above, it left neither).
                        result = (self._ask_which(turn, why_red.ask) if why_red is not None and why_red.ask is not None
                                  else self._ask_name(turn, name_ask) if name_ask is not None
                                  else as_result(row_held) if row_held is not None
                                  else await self._on_call_tool(context, call_next))
                        # Inside the box: the vCenter question it asks is ours, kept off the ledger (follow_call).
                        result = await self._avi_member_vms(context, call_next, result, turn, before)
                        result = await self._avi_se_hosts(context, call_next, result, turn, before)
                        result = self._avi_members_place(context, result, turn, before)
                        result = self._avi_no_rest_after(result, turn, before, avi_before, request)
                finally:
                    if of_token is not None:
                        fleet_mod.OF_OBJECT.reset(of_token)
                    if room is not None:
                        infratypo.release(room)
                if rest or continuation_shaped(strip_question_label(fold_blank_runs(said))):
                    # A continuation only: the products' redirect to the other tool is their paging's "nothing here"
                    # (back_to_the_caller says why the one that points back at this tool is the end of it). Any shape of
                    # it, also the noun forms that are not the last list's ("호스트 나머지 보여줘" after an alert answer,
                    # #852 G-71): the redirect's target against the tool decides, as for the bare one.
                    ended = back_to_the_caller(result_payload(result), context.message.name or "")
                    if ended is not None:
                        log.info("handover: %r on %s was redirected back to %s; nothing to continue", request,
                                 context.message.name, context.message.name)
                        note_route(f"rest redirected back to {context.message.name}: nothing to continue")
                        # After another registered vCenter's answer the starting questions would be the default one's lists
                        # (#1195 G-70): they name the one the user was reading.
                        here = next((t for t in targets_mod.configured() if t.domain.key == turn.copy_key), None) if turn.copy_key and not ended.get("target") else None
                        if here is not None and starter.enabled() and not starter.has_chips(ended):
                            ended = dict(ended, next=[targets_mod.chip_for(here, c) for c in starter.chips_for("vcenter")])
                        result = as_result(ended)
                else:
                    ended = None
                if ended is None:
                    turn.copy_key = str((result_payload(result) or {}).get("target") or "")
                askback.note(turn, result_payload(result), product_before)
                self._after_not_found(turn, said_before)
                issuesfirst.after(turn, seen_before, result_payload(result))
                rowpick.after(turn, row is not None, result_payload(result), row if isinstance(row, rowpick.Picked) else None)
                if isinstance(row, rowpick.Picked) and row.line and isinstance(result_payload(result), dict):
                    result = as_result(rowpick.headed(rowpick.with_address(rowpick.not_there(result_payload(result), row), row), row.line, turn.last_product or "vcenter"))
                    rowpick.only_shown(turn, result_payload(result))
                went_on = result_payload(result) if rest and aside_before else None
                if isinstance(went_on, dict) and answered(went_on) and not went_on.get("error") and turn.answers != before:
                    result = as_result(rowpick.headed(went_on, FUTURE_ASIDE, turn.last_product or "vcenter"))
                if pointed:
                    result = as_result(rowpick.headed(result_payload(result), ASSUMED_VM.format(pointed), (turn.last_product if turn.answers != before else None) or "ops"))
                result = self._read_only(result, context, turn, request, turn.answers != before)
                half = halfanswer.line(strip_question_label(fold_blank_runs(request)), result_payload(result)) if row is None else ("", "")
                if half[0]:
                    note_route("two asks in one: said which is answered")
                    result = as_result(rowpick.led(result_payload(result), *half, (turn.last_product if turn.answers != before else None) or product_of(context.message.name or "")))
                asked = result_payload(result) if whose else None
                if isinstance(asked, dict) and answered(asked) and not asked.get("error") and turn.answers != before and turn.last_product == "vcenter":
                    told = rowpick.headed(asked, whose, "vcenter")
                    if all(told.get(k) == asked.get(k) for k in ("data", "next")):
                        result = as_result(told)           # no row or chip is given up for it: infraline's lead names the infrastructure anyway
                self._note_reading(turn, result, turn.answers != before)
                result = infraline.headed(result, turn.last_product if turn.answers != before else None,
                                          context.message.name or "", dict(context.message.arguments or {}))
                result = infraline.lined(result, context.message.name or "")
                read_payload = result_payload(result) if read_as is not None else None
                if isinstance(read_payload, dict):
                    # Last of the layout, so the line stands first, in front of infraline's lead too.
                    result = as_result(infratypo.read_into(read_payload, read_as, context.message.name or ""))
                # Any other answer the user got ends the follow-up: only right after the table is "다른 버전은?" its rows.
                answered_by = turn.last_product if turn.answers != before else None
                # Under a finished answer that offers nothing (an error, a name that does not exist, a document not found):
                # the product's starting questions, so the chat has chips under every answer (starter.py).
                try:
                    result = starter.ensured(result, context.message.name or "", answered_by, request)
                finally:
                    starter.FROM.set(None)      # set by _forward for this call only (review Q792r2-2)
                if answered_by == "nsx":
                    # NSX answered the user: its "나머지" memory is the user's again.
                    turn.nsx_side, turn.nsx_seen = None, time.monotonic()
                shown = eos_rows_shown(result_payload(result)) if answered_by in ("vcenter", "nsx") else None
                # "다른 버전은?" asked again after "every row was shown" is still about that table.
                # By the source alone: a step after _answer may add to that answer's `used` (A781-2).
                eos_used = (result_payload(result) or {}).get("used")
                if not (turn.eos_rows and isinstance(eos_used, dict)
                        and eos_used.get("source") == EOS_EVERY_SHOWN["used"]["source"]):
                    turn.eos_rows = (time.monotonic(), answered_by, shown) if shown else None
            except BaseException as exc:
                # No answer: the VM of the answer before it is not what the next short question is about. Here and not where
                # the call starts -- the agent's second call beside this one ("IP는?" and "스냅샷은?" at once) reads it too.
                turn.one_vm = turn.not_green = None
                vcenter_logged(turn, boundary, {"ok": False, "error": "failed"}, None, context.message.arguments, said)
                if flight is not None:
                    flight.set_exception(exc if isinstance(exc, Exception) else RuntimeError("cancelled"))
                    flight.exception()              # retrieved: nobody may be waiting
                raise
            finally:
                if flight is not None and turn.rest_flight is flight:
                    turn.rest_flight = None
            if flight is not None:
                flight.set_result(result)
                # A failed answer is not held: the agent retrying it at once is asked again (review of the repeat window, 3).
                turn.rest_done = (time.monotonic(), result) if answered(result_payload(result)) else None
            if not rest:
                # A continuation keeps the list it continues; any other question is the new list, or none if it failed.
                # The sentence as it was asked: read with the registered name, it is the corrected one.
                asked = read_as.request if read_as is not None else why_red.request if why_red is not None and why_red.request else said
                turn.listed = strip_question_label(fold_blank_runs(asked)) if answered(result_payload(result)) else None
            turn.more = offers_more(result_payload(result))
            shown_red = notgreen.read(result_payload(result))
            turn.not_green = (time.monotonic(), shown_red) if shown_red is not None else None
            turn.one_vm = vm_shown(box, answered_by)
            vcenter_logged(turn, boundary, result_payload(result), answered_by, context.message.arguments, said)
            if answered_by == "vcenter":                # an error, or another product's answer, leaves whose numbers were asked
                turn.answer_of = frozenset(box.answered) if box is not None else None
            # What vCenter's memory held after this answer, for the follow column: only an answer that reached the user.
            follow = follow_commit(turn, box, answered_by)
            follow_shadow_report(box, turn)
            book = ledger.get()
            if book is not None and not book.paused():
                try:
                    # The outermost call only (the gateway's own calls return above): what reached the user -- the sentence
                    # as the user wrote it, not the bare continuation it was asked as (review R760-5).
                    book.write(memory_key(context), context.message.name or "", self._turn(context).last_product,
                               said, result_payload(result), follow=follow or None,
                               follow_ts={t: float(turn.follow[t]["ts"]) for t in follow if t in turn.follow})
                    turn.follow_written.update(follow)
                    book.recovered("write")
                except Exception as exc:  # noqa: BLE001 - the answer is delivered whether or not it is recorded
                    book.failed("write", exc)
            return result

        async def _row_said(self, context, call_next, request: str, turn: Turn):
            """rowpick.Picked for a sentence about a row of the last table by its number, the line to answer with where there is no such
            row, None for any other sentence -- and for an object that is really called "1번 VM"."""
            args = dict(context.message.arguments or {})
            if not rowpick.enabled() or context.message.name not in (*QUERY_TOOLS, "logs_query") or too_long(args) is not None:
                return None
            words = strip_question_label(fold_blank_runs(request))
            asked = rowpick.said(words, _target_name(args))
            by_number = rowpick.another_rows_name(words, _target_name(args), turn.rows) if asked is None else None
            of_it = rowpick.said_of_it(words, _target_name(args), turn.rows) if asked is None and by_number is None else None
            asked = asked or by_number or of_it
            if asked is None:
                return None
            if turn.rows is None and (turn.drawn_at is not None or not asked.thing):
                return None                 # the picture's number is vCenter's to read; "2번 자세히" may be another list's
            if any(n.lower() == asked.phrase.lower() for n in (turn.rows.names if turn.rows is not None else ())):
                return None
            if asked.kind == "vm" and "vcenter_query" in mounted_tools:
                try:
                    got = result_payload(await asyncio.wait_for(self._call(context, call_next, "vcenter_query", {
                        "request": f"{asked.phrase} VM 토폴로지 {VM_PROBE_MARK}", "name": asked.phrase}), targets_mod.vm_timeout()))
                except Exception as exc:  # noqa: BLE001 - not known to be one: the answer says which row it was read as
                    log.info("handover: VM probe of %r failed (%s)", asked.phrase, type(exc).__name__)
                    got = None
                if isinstance(got, dict) and got.get("vm_check") == "vm":
                    note_route(f"row: {asked.phrase!r} is a VM's own name")
                    return rowpick.Picked(asked.phrase, request, "")          # as `name`: without it vCenter lists every VM
            picked, why = rowpick.pick(turn.rows, asked, context.message.name or "")
            if picked is None and asked.tool and by_number is None and of_it is None:      # "9번 거": no product knows of what
                note_route(f"row: {asked.phrase!r} not in the last table; asked as it was")
                return None
            if picked is None:
                note_route(f"row: {asked.phrase!r} not in the last table; said so")
                return why
            log.info("handover: %r is row %s of the last table; asked as %r", request, asked.number, picked.request)
            note_route(f"row: {asked.phrase!r} read as {picked.name!r}")
            target = next((t for t in targets_mod.configured() if t.domain.key == picked.table.target), None) if picked.table is not None and picked.table.target else None
            if target is not None and not target.primary:
                # The table was a registered copy's: the name is asked of that copy.
                picked = picked._replace(request=targets_mod.chip_for(target, picked.request))
            return picked

        def _future_period(self, context, request: str, said: str, turn: Turn):
            """The polite ask-again when the sentence asks for records of a period that has not come yet (future.py), judged
            on the tool the routing would call -- "내일 vCenter 에러 로그" asked of vcenter_query is Logs' (review R900-P2-2);
            None otherwise. An answer the user sees: the flow log has its route, the ledger and the turn have it as the last
            answer (R900-P2-3); the turn's memory is left as it was (R900r2 P2-1)."""
            args = dict(context.message.arguments or {})
            # A long input is refused at the door below, unread (#627); a sentence with no future time word costs one search.
            if not future.enabled() or too_long(args) is not None or not future.mentions_future(request):
                return None
            source = context.message.name or ""
            try:
                first = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb)[:1]
            except Exception:  # noqa: BLE001 - the routing below decides as it always did
                first = []
            # A gateway route (issues, incident) is not a product tool: judged on the tool the model called (R900r2 P3-1).
            target = first[0][0] if first and (first[0][0] in mounted_tools or first[0][0] in future.HISTORY_TOOLS) else source
            if target not in future.HISTORY_TOOLS and "ops_query" in mounted_tools and future.asks_records(request):
                target = "ops_query"                       # the records' own product
            word = future.future_word(target, request, str(args.get("name") or ""))
            if not word:
                return None
            log.info("handover: %r asks for %r, a period that has not come yet; asked again", request, word)
            note_route(f"future period {word!r}" + (f" (routed to {target})" if target != source else "") + ": asked again")
            # plain.py decides the language before the call, but not for a raw client (brcm-setup ask): read it here then.
            english = language.current() == "en" or (language.enabled() and language.asked_in(request) == "en")
            payload = future.answer(word, target, english)
            # No product was asked, so no product's memory moved: the turn stays as it was -- "나머지" after the ask-again
            # continues the list the user last saw, and "해결 방법" the last KB (R900r2 P2-1: moving last_product to the
            # target sent "나머지" to Operations' stale alert page). The ledger records the answer the user saw.
            turn.rest_done = None
            turn.future_aside = True                       # and that "나머지" says which list it goes on with
            book = ledger.get()
            if book is not None and not book.paused():
                try:
                    book.write(memory_key(context), source, turn.last_product, said, payload)
                    book.recovered("write")
                except Exception as exc:  # noqa: BLE001 - the answer is delivered whether or not it is recorded
                    book.failed("write", exc)
            return as_result(payload)

        def _remember(self, turn: Turn, payload, why: str = "") -> bool:
            """Take kb_followup off an answer (it is the gateway's, not the model's) and keep it as
            the last answer's KBs. A KB answer reached through it keeps them: "잠금 해제 방법" after
            "해결 방법" still means the same KB. True when the payload changed.
            A failed answer is the last answer too: kept only for answered ones, the memory outlived
            a vim_request_failed in between and "해결 방법" opened the KB of two answers back (QA L1)."""
            found = payload.pop("kb_followup", None) if isinstance(payload, dict) else None
            if not why.startswith(KB_FOLLOWUP):
                turn.last_kb = _with_words(found) if isinstance(found, list) and found else None
            return found is not None

        def _note_ops_next(self, turn: Turn, tool: str, payload) -> None:
            """Keep what an Operations alert answer promises next (or forget it when it promises nothing)."""
            if tool == "ops_query" and isinstance(payload, dict) and payload.get("reply"):
                levels = ops_promised_levels(payload)
                turn.ops_next = (time.monotonic(), levels) if levels else None
                turn.ops_cut, turn.ops_gantt = None, False

        async def _resume_ops(self, context, call_next, tool: str, request: str, payload, turn: Turn):
            """The next level's answer when "나머지 보여줘" met an Operations that has no list to continue but the last alert answer
            promised more (see OPS_NEXT_TTL); None otherwise -- the product's own sentence then stands."""
            if tool != "ops_query" or not asks_for_rest(request) or not isinstance(payload, dict):
                return None
            cut = turn.ops_cut
            cut_path = bool(cut and time.monotonic() - cut[0] <= OPS_NEXT_TTL)
            if cut_path:
                # The gantt of this level was cut by the shrink ladder: whatever Operations would continue with (nothing, or its own
                # next page, which starts after the rows IT showed and so skips the ones the ladder cut), the rows left out are this
                # level's. 159 11-18: "WARNING 19건 중 5건을 그렸습니다" and "나머지 보여줘" answered "더 이상 없습니다".
                turn.ops_cut, turn.ops_gantt = None, True
                level, rest, drawn = cut[1], None, cut[2]
            else:
                if not str(payload.get("reply") or "").startswith(OPS_NO_LIST):
                    return None
                got = turn.ops_next
                if not got or time.monotonic() - got[0] > OPS_NEXT_TTL:
                    return None
                level, drawn = got[1][0], 0
                # A level asked by name lists that level and the ones above it, so its own head promises nothing below: the levels
                # still unseen are the ones the earlier answer promised after this one.
                rest = got[1][1:]
            log.info("handover: %r found no Operations list to continue; asking %s by name", request, level)
            note_route(f"ops paging lost: {level} asked by name")
            again = result_payload(await self._call(context, call_next, "ops_query", {"request": f"{level} 알림 보여줘"}))
            if not (answered(again) and again.get("reply")):
                return None
            if not cut_path:
                turn.ops_next = (time.monotonic(), rest) if rest else None
            elif turn.ops_next:
                # The levels the cut gantt promised below stay in ops_next for the next "나머지 보여줘", counted from this answer like the
                # other path's (independent review R728b-4: they ran out fifteen minutes after the gantt).
                turn.ops_next = (time.monotonic(), turn.ops_next[1])
            if turn.ops_gantt:
                # The question was a gantt: the rest comes as a gantt of that level's rows (not yet drawn), under the table, not a pie.
                again["_rest_gantt"] = (level, drawn)
            return again

        async def _other_documents(self, context, call_next, source: str, args: Dict[str, Any], request: str, payload, turn=None):
            """(tool, answer) of the other document product when its page beats the chosen tool's weak one (DOC_PEERS);
            None keeps the chosen answer. One extra call, made only for a weak or missed document answer. The product whose
            answer is dropped either way is `turn.dropped` (review R771r3-2)."""
            if turn is not None:
                turn.dropped = None
            peer = asks_the_other_documents(source, request, payload)
            if not peer or peer not in mounted_tools:
                return None
            try:
                theirs = result_payload(await self._call(context, call_next, peer, dict(args)))
            except Exception:  # noqa: BLE001 - the chosen tool's answer stands
                log.exception("handover: asking %s's documents for %r failed", peer, request)
                return None
            lifecycle = asks_vcenters_lifecycle(source, request, payload) and LIFECYCLE_TABLE in str((theirs or {}).get("reply") or "")
            if not (
                    better_document(payload, theirs) or lifecycle or part_page_missed(source, request, payload, theirs)
                    or reason_over_miss(source, payload, theirs)):
                note_route(f"weak document from {source}; {peer} not better, kept")
                if turn is not None and not same_page(payload, theirs):
                    turn.dropped = product_of(peer)
                elif turn is not None:
                    turn.seen_too = product_of(peer)        # the page the user sees is the one the peer opened too
                return None
            if turn is not None and not same_page(payload, theirs):
                turn.dropped = product_of(source)
            elif turn is not None:
                turn.seen_too = product_of(source)
            log.info("handover: %s gave a weak document for %r; %s's is better", source, request, peer)
            note_route(f"weak document from {source} -> {peer}")
            return peer, theirs

        async def _call(self, context, call_next, target, arguments):
            token = _forwarding.set(True)
            try:
                with follow_call(target):
                    result = await call_next(context.copy(
                        message=CallToolRequestParams(name=target, arguments=arguments)))
            finally:
                _forwarding.reset(token)
            return result

        async def _colour_host(self, context, call_next, source, request, args) -> str:
            """The name of a health-colour sentence when Operations says it is a host and nothing else (colourkind.py);
            "" keeps Operations' colour answer -- also when the check fails or is slow."""
            if not colourkind.enabled() or "ops_query" not in mounted_tools:
                return ""
            name = incident_target(source, request, args, mounted_tools, any_host_name=True)
            if not name or _ESX_NAME.match(name):
                return ""
            note_route(f"colour kind: ops_query {colourkind.request_for(name)!r}")
            try:
                checked = result_payload(await asyncio.wait_for(
                    self._call(context, call_next, "ops_query", {"request": colourkind.request_for(name)}),
                    colourkind.timeout()))
            except Exception as exc:  # noqa: BLE001 - Operations' colour answer beats a failed check
                log.info("colour kind: check of %r failed (%s); Operations' colour answer", name, type(exc).__name__)
                note_route(f"colour kind: failed ({type(exc).__name__})")
                return ""
            host = colourkind.is_host(checked)
            note_route(f"colour kind: {name} {'is a host' if host else (checked or {}).get('kinds') or (checked or {}).get('error')}")
            return name if host else ""

        async def _log_place(self, context, call_next, source, request, args, turn):
            """The answer to a where sentence asked of logs_query ("hostd 로그 위치") when vCenter answers its marked form
            with the rows of a component of its operations note; None for everything else -- the sentence is then routed
            as if this were not here, and nothing else has been called.

            ONE call (logsdocs.LOG_PLACE_MARK, _forward's LOGS_WHERE), inside logsdocs.where_timeout() (review R807-3):
            - the rows: the user's answer and a vCenter turn like any other -- Turn.last_product, the ledger, the
              infrastructure line -- with the chip back to this environment's lines; its page chips are
              remembered as written (Turn.where_chips).
            - "not a component", a failure, a timeout: vCenter remembered nothing and no turn is noted here either.
            There is no second call whose answer could be something else and have to be dropped: that was review
            R807b-1 ("vmkernel 로그 어디 있어?" -> vCenter's VMkernel table, dropped by the gateway and remembered by
            vCenter), and R807-2 before it."""
            if source != "logs_query" or "vcenter_query" not in mounted_tools or not logsdocs.enabled():
                return None
            if logs_document_shape(request) != logsdocs.COMPONENT or logsdocs.LOG_PLACE_MARK in request:
                # The mark's text in a user's sentence is the user's (R807b-2): never wrapped in the mark again.
                return None
            # Where the rung stands in the order is pre_route's to say: vCenter is not asked about a sentence an earlier
            # rung (or an NSX word) takes anyway.
            routes = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb, log_component=True)
            if routes[:1] != [("vcenter_query", LOGS_WHERE)]:
                return None
            result = await self._forward(context, call_next, source, "vcenter_query", args, LOGS_WHERE)
            if result is None:
                return None
            payload = result_payload(result)
            back = logs_lines_chip(request)
            turn.where_chips = tuple(c.strip() for c in ((payload or {}).get("next") or [])
                                     if isinstance(c, str) and c.strip() and c.strip() != back)
            return self._logs_lines_chip(request, "vcenter_query", result)

        async def _pnic_host(self, context, call_next, request, args) -> bool:
            """Whether the PNIC_NOW route may take the sentence: no name, an esx-shaped one, or one Operations knows as a
            host and as nothing else (colourkind's read-only kind check). "sc-fill01 업링크 드롭 있어?" names a VM in the
            lab: vCenter's NIC table would answer "no such host" where main gave the VM's counters, so a VM, an unknown
            name, a failed or a slow check keep main's route (#768 G-62)."""
            names = _drop_names(request, _target_name(args))
            odd = sorted(n for n in names if not _ESX_NAME.match(n))
            if not odd:
                return True
            if not colourkind.enabled():
                return False
            note_route(f"nic drops: is {odd[0]!r} a host? ops_query {colourkind.request_for(odd[0])!r}")
            try:
                checked = result_payload(await asyncio.wait_for(
                    self._call(context, call_next, "ops_query", {"request": colourkind.request_for(odd[0])}),
                    colourkind.timeout()))
            except Exception as exc:  # noqa: BLE001 - main's route beats a failed check
                note_route(f"nic drops: kind check failed ({type(exc).__name__}); main's route")
                return False
            host = colourkind.is_host(checked)
            note_route(f"nic drops: {odd[0]} {'is a host' if host else (checked or {}).get('kinds') or (checked or {}).get('error')}")
            return host

        async def _vks_presence(self, context, call_next, tool: str, payload, request: str = "", name: str = ""):
            """What vCenter's Supervisor list adds when Operations collected no VKS object (vkspresence.py);
            None keeps Operations' answer. `request` and `name` are the user's: in a fleet the domain they name is the
            vCenter asked (vkspresence.request_args, #659 G-20)."""
            if tool != "ops_query" or "vcenter_query" not in mounted_tools or not vkspresence.enabled():
                return None
            kind = vkspresence.ops_found_none(payload)
            if not kind:
                return None
            asked = vkspresence.request_args(targets_mod.configured(), request, name)
            note_route(f"vks presence: ops found no {kind}; vcenter_query {asked['request']!r}"
                       + (f" of {asked['name']}" if asked.get("name") else ""))
            try:
                checked = result_payload(await asyncio.wait_for(
                    self._call(context, call_next, "vcenter_query", asked),
                    vkspresence.timeout()))
            except Exception as exc:  # noqa: BLE001 - Operations' own answer beats a failed second opinion
                log.info("vks presence: vCenter check failed (%s); keeping the Operations answer", type(exc).__name__)
                note_route(f"vks presence: vcenter failed ({type(exc).__name__})")
                return None
            merged = vkspresence.merge(payload, checked, kind)
            note_route("vks presence: " + ("kept ops" if merged is None else str((merged.get("used") or {}).get("source"))))
            return merged

        def _caller(self, context, call_next, label: str, *, vcenter_ok: bool):
            """The `call(tool, arguments)` a merged answer (incident.run, issues.run) asks the products
            with: each call is a line in the flow log under `label`, and its payload comes back.

            `vcenter_ok` is required, never defaulted: every hidden question to vCenter stands behind the one gate
            (_vcenter_reads_ledger) or is a named exemption (test_turn_reread_779.TestEveryHiddenVcenterQuestionHasOneGate,
            G-1 of #1104 QA r2). Where it is false a vcenter_query raises incident.NotAsked instead of being asked: vCenter
            would answer from its own slot there, and the question would take the place of the list the user saw. The other
            products are asked as before. The gated sites (Avi's two, the vMotion summary) leave vCenter out before they
            call, so this is the backstop that keeps a gated site from asking by mistake."""
            async def call(tool, arguments):
                if tool == "vcenter_query" and not vcenter_ok:
                    note_route(f"{label}: {tool} {arguments.get('request')!r} not asked (vCenter's memory not read from "
                               "the ledger in this call)")
                    raise incident.NotAsked(tool)
                note_route(f"{label}: {tool} {arguments.get('request')!r}")
                return result_payload(await self._call(context, call_next, tool, arguments))
            return call

        async def _with_nsx(self, context, call_next, target, result, payload):
            """A vCenter VM picture with NSX segments: NSX's Tier-1/Tier-0 written in (vmtopo.py)."""
            if product_of(target) == "vcenter" and is_vm_topology(payload):
                remember_vm(str(payload["vm_topology"].get("vm") or ""))
            if product_of(target) != "vcenter" or not segments_of(payload) or _legacy_held.get():
                return None
            lookup = None
            if "nsx_query" in mounted_tools:
                async def lookup(request, name):
                    note_route(f"vm topology: nsx_query for {name}")
                    return result_payload(await self._call(context, call_next, "nsx_query",
                                                           {"request": request, "name": name}))
            else:
                note_route("vm topology: nsx_query not mounted")
            try:
                return as_result(await complete_vm_topology(payload, lookup))
            except Exception:  # noqa: BLE001 - vCenter's own picture beats a crash
                log.exception("vm topology: merging NSX into %s's answer failed", target)
                return None

        async def _legacy_upgrade(self, source, request, args, target):
            """The upgrade guidance for a legacy vCenter's cause analysis (targets.upgrade_reply), or None when building
            it raised -- then the call goes on as main's gate decides. The document search asks that vCenter's copy
            outside the router, so neither Turn.last_product nor the router's memory changes (targets.upgrade_documents)."""
            log.info("handover: %s cause analysis of legacy %s -- upgrade guidance", source, target.domain.key)
            note_route(f"legacy {target.domain.key}: {source} cause analysis, upgrade guidance")
            try:
                # The alarms and the documents side by side: each under its own timeout, so the answer waits for one.
                obj = _legacy_object(target, request, args)
                alarms, (docs, missing) = await asyncio.gather(targets_mod.legacy_alarms(target, obj),
                                                               targets_mod.upgrade_documents(target))
                note_route(f"legacy upgrade: {len(alarms.rows)} alarm rows" + (f" ({alarms.why})" if alarms.why else "")
                           + f", {len(docs)} documents" + (f" ({missing})" if missing else ""))
                return as_result(targets_mod.upgrade_reply(target, source, docs, missing, alarms=alarms, obj=obj))
            except Exception:  # noqa: BLE001 - main's answer beats a crash
                log.exception("handover: the upgrade guidance for %r failed", request)
                note_route("legacy upgrade failed")
                return None

        async def _incident(self, context, call_next, source, request, args, turn, name: str = "", host: bool = False):
            """The three-product cause analysis (incident.py) as this call's result, or None when the
            merge itself raised -- each product's own failure is already a line in the reply."""
            name = name or incident_target(source, request, args, mounted_tools)
            products = _merge_products(mounted_tools)
            log.info("handover: %s -> incident analysis of %r for %r", source, name, request)
            note_route(f"incident analysis: {name} from {source}")
            # Exempt from the gate (TestEveryHiddenVcenterQuestionHasOneGate.EXEMPT, A's review P2-1 on #1113): the host's
            # state and alarms are the analysis's body -- not asked, off (the way back to main) and the ledger's rest would
            # lose them. Where the gate is false the questions stay in vCenter's own memory, as on main (GATEWAY-RULES 1.22).
            call = self._caller(context, call_next, "incident", vcenter_ok=True)
            try:
                # Avi's section only where avi_query is mounted (admin 12-06).
                payload = await incident.run(name, request, dict(products, avi="avi_query" in mounted_tools), call,
                                             alert=topic_alert(request), host=host)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("incident analysis of %r failed", name)
                note_route("incident analysis failed")
                return None
            # No page to continue after this answer; the KB the logs piece pinned is kept for a fix follow-up.
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        async def _vm_lb(self, context, call_next, source, request, args, turn):
            """A VM's load balancer, vCenter's address and Avi's pools in one answer (vmlb.py), or None when the merge
            raised -- then the tool the model chose answers."""
            vm = vmlb.asks(request, str((args or {}).get("name") or ""))
            log.info("handover: %s -> vm load balancer of %r for %r", source, vm, request)
            note_route(f"vm load balancer: {vm} from {source}")
            # Exempt from the gate (TestEveryHiddenVcenterQuestionHasOneGate.EXEMPT): the VM's guest address is the first step of
            # the answer -- without it Avi is never asked and there is no answer to give. Where the gate is false the address
            # question stays in vCenter's own memory (the VM the user named; a list seen before it is not gone on with).
            call = self._caller(context, call_next, "vm load balancer", vcenter_ok=True)
            try:
                payload = await vmlb.run(vm, call)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("vm load balancer for %r failed", request)
                note_route("vm load balancer failed")
                return None
            turn.last_product = None          # one VM's pools on one page: nothing of either product to continue
            turn.about_vm = str((payload.get("used") or {}).get("vm") or "")
            self._remember(turn, payload)
            return as_result(payload)

        @staticmethod
        def _avi_members_rest(turn: Turn, request: str) -> Optional[Dict[str, Any]]:
            """The arguments of avi_query for a continuation of the Avi members table the user saw last, {} when that table
            showed its last row, {"stopped": True} when it was cut at Avi's cap with no place to go on from, or None:
            only right after that answer (Turn.last_product is Avi's and Turn.avi_after holds
            it, AVI_REST_SECONDS), only for a continuation (avi_members_rest), and with avi_query mounted. `name` in the call
            is not read -- the paging route pages without it too (PAGING_UNNAMED)."""
            held = turn.avi_after
            if (held is None or turn.last_product != "avi" or "avi_query" not in mounted_tools
                    or time.monotonic() - held[0] > AVI_REST_SECONDS or not avi_members_rest(request)):
                return None
            _at, asked, name, place = held
            if place is None:
                return {}
            if not place:
                return {"stopped": True}
            return OwnerHandover._avi_rest_args(asked, name, place)

        @staticmethod
        def _avi_rest_args(asked: str, name: str, place: str) -> Dict[str, Any]:
            """avi_query's arguments for the members table asked again from `place`."""
            return dict({"request": f"{asked} [avi-members-after {place}]"}, **({"name": name} if name else {}))

        def _avi_members_place(self, context, result, turn: Turn, before: int):
            """Keep the place of an Avi members answer that offers more (Turn.avi_after) and put "나머지 보여줘" under it; any
            other answer this call ended with ends the place. The question kept is the call's, its place taken off -- the
            one Avi was asked: the routes that reach avi_query forward the call's arguments as they came, and a continuation
            is asked of avi_query with them (avi_members_rest)."""
            if turn.answers == before:
                return result                 # nothing answered: the place the user has stays
            payload = result_payload(result)
            # Avi's own answer, shown as Avi's, sets the kind and any other product's answer ends it (#959 A-03). An answer
            # that is not Avi's while the product stays Avi's is Avi's refusal handed to the tool chosen (R931-4): the
            # product goes back to the one before the question, and so does the answer "나머지" is measured against.
            if turn.last_product != "avi" or "avi_query" not in mounted_tools:
                turn.avi_kind, turn.avi_cut = None, ""
            elif avi_kind(payload) is not None:
                turn.avi_kind, turn.avi_cut = avi_kind(payload), avi_cut_said(payload)
            if turn.last_product != "avi" or "avi_query" not in mounted_tools or not is_avi_members(payload):
                turn.avi_after = None
                return result
            args = dict(context.message.arguments or {})
            asked = AVI_AFTER.sub(" ", str(args.get("request") or "")).strip()
            place = avi_place(payload)
            if place is None and not (payload.get("found") and payload.get("member_count")):
                turn.avi_after = None         # no pool, or no server read: no table, so no "last row" to speak of
                return result
            if place is None and avi_members_cut(payload, bool(AVI_AFTER.search(str(args.get("request") or "")))):
                place = ""                    # rows cut at the cap and no place: "나머지" is told it cannot go on (P2-1)
            name = str(args.get("name") or "")
            if place and too_long(self._avi_rest_args(asked, name, place)):
                # A place the continuation could not be asked with: the question and the place together over the door's
                # MAX_CHARS (a pool name of thousands of characters -- QA r2 N1 of #1107, 2000:9000), so "나머지" would get
                # "질문을 줄여 다시 물어봐 주세요" and the chip would promise a page it cannot give. Held as no place.
                place = ""
            turn.avi_after = (time.monotonic(), asked, name, place)
            if not place:
                return result                 # its last row shown, or cut with no place: no chip (AVI_MEMBERS_END/STOPPED)
            return as_result(with_rest_chip(payload, max(wire_len(payload), vmlb.members_cap())))

        def _avi_no_rest_after(self, result, turn: Turn, before: int, avi_before, request: str):
            """Avi's virtual-service list given for a continuation said after another Avi answer: Avi read "나머지 서버
            보여줘" -- or any continuation shape it pages on nothing for -- as "list the virtual services", a table the user
            never saw, as if it went on from the answer above (#959 A-03). Judged by the kind Avi answered and not by the
            sentence: the same words reach its members table ("남은 멤버 보여줘", kind members) and that answer is the
            user's (#1126 QA r1 P2-1). Avi keeps no memory and only reads, so the answer set aside leaves nothing behind; the
            turn is put back to the answer the user saw last."""
            kind, cut = avi_before          # kind is None unless the answer before was Avi's (_avi_members_place)
            if (turn.answers == before or kind is None or kind in (AVI_LISTS_AGAIN, "members")
                    or turn.last_product != "avi" or avi_kind(result_payload(result)) != AVI_LISTS_AGAIN
                    or not avi_rest_shaped(request)):
                return result
            log.info("handover: %r after Avi's %s answer was answered with its service list; nothing to continue",
                     request, kind or "kindless")
            note_route(f"avi {kind or 'kindless'}: the rest read by Avi as its service list; nothing to continue")
            turn.avi_kind, turn.avi_cut = kind, cut
            return as_result(avi_no_rest(kind, cut))

        async def _avi_member_vms(self, context, call_next, result, turn, before):
            """Avi's own members answer, the one this call ended with, with a VM column from vCenter (vmlb.with_vm_names,
            #959 A-01 step 2); `result` as it came for any other answer, or when the table is not the shape read there.
            Any route that ended with Avi's members answer gets it -- the payload decides, no sentence is read."""
            if (turn.answers == before or turn.last_product != "avi" or not vmlb.members_enabled()
                    or "vcenter_query" not in mounted_tools or _legacy_held.get()):
                return result
            payload = result_payload(result)
            if not vmlb.is_members_answer(payload):
                return result
            if not _vcenter_reads_ledger(turn):
                # The address lookup is kept out of the user's memory only where vCenter reads its memory from the
                # ledger: with BRCM_LEDGER_FOLLOW=off there is no box, and with on/shadow, or read with a group of vCenter's
                # left out of BRCM_LEDGER_FOLLOW_GROUPS, the lookup's writes stay in vCenter's own slot -- a page of it the
                # user never saw ("matched 22 of 188") went on after "나머지 VM 보여줘"·"다음 페이지" (QA r4 P3-1, r5 P3 F1
                # of #1092), and a document page the user saw was emptied by it (doc kept, #1101 QA r1 P2-1). vCenter has
                # no way to be asked without remembering, so the column is not added. Nor in a Turn made while the
                # ledger's file rested: no group is read there (_vcenter_reads_ledger).
                log.info("avi members: vCenter does not read every group of its memory from the ledger in this call -- no "
                         "VM column (the lookup would stay in vCenter's memory)")
                note_route("avi members: vCenter's page memory not read from the ledger; no VM column, Avi's answer as it came")
                return result
            note_route("avi members: vcenter_query for the VMs of the members' addresses")
            try:
                named, why = await vmlb.with_vm_names(payload, self._caller(context, call_next, "avi members vm",
                                                                       vcenter_ok=_vcenter_reads_ledger(turn)))
            except Exception:  # noqa: BLE001 - Avi's own answer beats a crash
                log.exception("avi members: the VM column failed")
                note_route("avi members: VM column failed; Avi's answer as it came")
                return result
            if why == "shape" or named is None:
                note_route("avi members: Avi's table not in the shape read; Avi's answer as it came")
                return result
            if why == "room":
                # Still Avi's answer (no column), with a line saying why where it fits: Avi's memory is the user's.
                note_route(f"avi members: the answer with the VM column is past its room ({vmlb.members_cap()}); "
                           "Avi's answer as it came")
                return as_result(named) if named is not payload else result
            # Still Avi's answer (A's review P2-1 on #1092): its body is Avi's, so the turn stays Avi's -- the answer the user
            # saw last is Avi's, and another product's memory before it (a document's page, a page NSX was asked for and
            # dropped) is not what "나머지"·"더 자세히" go on with. Written as the gateway's, the turn kept those alive. The
            # vCenter lookup was a question of ours (follow_call's inner box): not written as the user's.
            self._remember(turn, named)
            return as_result(named)

        async def _avi_se_hosts(self, context, call_next, result, turn, before):
            """Avi's one-service check, the one this call ended with, with the engine hosts Avi left "-" read from vCenter
            (avisehost.fill, #959 A-04); `result` as it came for any other answer, when none was read, or when the
            engine table is not the shape read there. The payload decides -- no sentence is read."""
            if (turn.answers == before or turn.last_product != "avi" or not avisehost.enabled()
                    or "vcenter_query" not in mounted_tools or _legacy_held.get()):
                return result
            payload = result_payload(result)
            if not avisehost.is_check_answer(payload):
                return result
            if not _vcenter_reads_ledger(turn):
                # As the members' VM column: where vCenter keeps a group of its memory in its own slot (off, on, shadow,
                # read with one left out), the lookup's writes stay there -- remember_fleet empties the list and the
                # document page the user saw, so "다음 페이지" after a VM list had nothing to go on (#1101 QA r1 P2-1).
                # The same in a Turn made while the ledger's file rested (A's review on #1101, P2).
                log.info("avi se host: vCenter does not read every group of its memory from the ledger in this call -- "
                         "the host cells stay as Avi wrote them")
                note_route("avi se host: vCenter's memory not read from the ledger; Avi's answer as it came")
                return result
            note_route("avi se host: vcenter_query for the hosts of the engines Avi gave none")
            try:
                filled, why = await avisehost.fill(payload, self._caller(context, call_next, "avi se host",
                                                                      vcenter_ok=_vcenter_reads_ledger(turn)))
            except Exception:  # noqa: BLE001 - Avi's own answer beats a crash
                log.exception("avi se host: filling the engine hosts failed")
                note_route("avi se host: failed; Avi's answer as it came")
                return result
            if why == "room":
                note_route(f"avi se host: the filled answer is past its room ({avisehost.cap()}); Avi's answer as it came")
            elif why:
                note_route("avi se host: " + ("Avi's engine table not in the shape read" if why == "shape"
                                               else "no host read") + "; Avi's answer as it came")
            if filled is payload:
                return result                     # nothing changed: Avi's answer to the byte
            # Still Avi's answer (as the members' VM column, A's review P2-1 on #1092): the turn stays Avi's, and the
            # vCenter lookups were questions of ours, kept off the ledger by follow_call's inner box.
            self._remember(turn, filled)
            return as_result(filled)

        async def _vcenter_colour(self, context, call_next, source, request, turn):
            """The vCenter's colour, two products side by side (vccolour.py), or None when the merge raised."""
            log.info("handover: %s -> vcenter colour for %r", source, request)
            note_route(f"vcenter colour from {source}")
            # Exempt from the gate (EXEMPT, A's review P2-1 on #1113): the question is the vCenter's colour, and its alarms
            # are what that colour is; where the gate is false they stay in vCenter's own memory, as on main.
            call = self._caller(context, call_next, "vcenter colour", vcenter_ok=True)
            try:
                payload = await vccolour.run(request, _merge_products(mounted_tools), call)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("vcenter colour for %r failed", request)
                note_route("vcenter colour failed")
                return None
            turn.last_product = None          # nothing to continue: two products' parts, neither a list of its own
            self._remember(turn, payload)
            return as_result(payload)

        async def _vmotion(self, context, call_next, source, request, turn):
            """vMotion at a glance, Operations and vCenter side by side (vmotionsum.py), or None when the merge raised."""
            log.info("handover: %s -> vmotion summary for %r", source, request)
            note_route(f"vmotion summary from {source}")
            # The one gate of every hidden vCenter question (#1104 QA r1): not in a Turn made while the ledger's file
            # rested, where vCenter answers from its own slot and the questions would take the place of the list the
            # user saw -- as #1101's lookups. Read once: the summary's own "확인 안 함" and the call agree.
            ok = _vcenter_reads_ledger(turn)
            call = self._caller(context, call_next, "vmotion summary", vcenter_ok=ok)
            try:
                payload = await vmotionsum.run(_merge_products(mounted_tools), call, vcenter_ok=ok)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("vmotion summary for %r failed", request)
                note_route("vmotion summary failed")
                return None
            # Nothing to continue: the parts are cut to fit and each names the sentence that shows it whole. vCenter's questions
            # were ours (follow_call's inner box, and asked only where vCenter reads its memory from the ledger); Operations'
            # last one cleared its own page memory (vmotionsum.run's order) -- and with it any Operations list the user saw
            # before the summary: "나머지" after the summary goes on with neither (W-779: the summary is the last answer seen;
            # QA round 1 of #1102 P3-2, GATEWAY-RULES 1.22). Leaving last_product as it was would send "나머지" from
            # another tool back to that product, whose memory now holds our hidden questions, not the user's list.
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        async def _issues(self, context, call_next, source, request, args, turn):
            """The fleet's main issues from three products (issues.py) as this call's result, or None
            when the merge itself raised -- each product's own failure is already a line in the reply."""
            products = _merge_products(mounted_tools)
            log.info("handover: %s -> issues summary for %r", source, request)
            note_route(f"issues summary from {source}")
            # Exempt from the gate (EXEMPT, A's review P2-1 on #1113): vCenter's alarms are half the summary, and "괜찮아?"
            # counts a part not read as not fine -- off would never say "정상". Where the gate is false the alarm question
            # stays in vCenter's own memory ("VM 목록 -> 주요 이슈 정리해줘 -> 다음 페이지" as on main, the limit in 1.22).
            call = self._caller(context, call_next, "issues", vcenter_ok=True)
            try:
                # Whose issues: with two or more infrastructures registered the answer is the question, or the named
                # one's (issues.answer); with one it is issues.run as it was.
                # "괜찮아?" (G-65): the same reads with the verdict first, and one line an infrastructure for several.
                fine = statefine.asks_fine(request) or fine_pick(source, request, args, mounted_tools) is not None
                if fine:
                    # The verdict reads the mounted NSX's alarms too (review A783-1); the summary does not.
                    payload = await statefine.answer(call, dict(products, nsx="nsx_query" in mounted_tools,
                                                                avi="avi_query" in mounted_tools), request,
                                                     _target_name(args))
                else:
                    # Avi's section only where avi_query is mounted (admin 12-06); _merge_products keeps the three.
                    # Right after a summary the question back says so, not "아직 아무것도 분석하지 않았습니다" (#1146).
                    lead = issuesfirst.ask_lead(turn.issues_seen)
                    payload = await issues.answer(call, dict(products, avi="avi_query" in mounted_tools), request,
                                                  _target_name(args), ask_lead=lead,
                                                  ask_note=issuesfirst.ASK_NOTE if lead else None)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("issues summary for %r failed", request)
                note_route("issues summary failed")
                return None
            # "나머지 보여줘" after this answer opens Operations' next alert level: its tiered list was the
            # last Operations answer (issues.run asks it last in that lane). No KB is pinned.
            turn.last_product = "ops" if products["ops"] and payload.get("used", {}).get("read", {}).get("ops_alerts") == "ok" else None
            if fine and statefine.nsx_asked(payload.get("used", {}).get("read", {})) and not targets_mod.configured():
                # NSX's "나머지" memory is now the verdict's alarm table, which the user never saw. Behind the fleet router
                # the router asks the user's NSX list again (fleet.SIDE_READ); without one the hand-over says so (NSX_SIDE_REST).
                turn.nsx_side = time.monotonic()
            issuesfirst.note(turn, payload)
            self._remember(turn, payload)
            return as_result(payload)

        async def _issues_first(self, context, call_next, source, request, args, turn):
            """The object the summary before this call named first, in detail (issuesfirst.py, #1146), or None when
            building it raised -- the sentence is then routed as if this were not here."""
            seen = turn.issues_seen
            log.info("handover: %s -> the summary's first object (%s) for %r", source, seen.first or "none", request)
            note_route(f"issues first object from {source}: {seen.first or 'none named'}")
            # Behind the one gate of the hidden vCenter questions (1.22): the alarms are a part beside Operations' alerts,
            # not the body -- where vCenter answers from its own slot it is not asked and its part says 읽지 못함.
            ok = _vcenter_reads_ledger(turn)
            call = self._caller(context, call_next, "issues first", vcenter_ok=ok)
            try:
                payload = await issuesfirst.answer(seen, call, _merge_products(mounted_tools), vcenter_ok=ok)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("the summary's first object for %r failed", request)
                note_route("issues first object failed")
                return None
            # "나머지 보여줘" after it is the next level of this object's alerts: Operations' own list was the last thing
            # asked of it, and its head (printed) promises exactly that. Nothing read of Operations: nothing to continue.
            # A table the cap cut is not that: Operations remembers the whole level as shown, so "나머지" would skip the
            # rows left out (QA of #1193 F2, as Turn.ops_cut for a cut gantt). The rest is then held in the gateway's
            # words with the chip that shows the object's alerts whole (issuesfirst.Cut, through Turn.not_found's doors).
            used = payload.get("used", {})
            whole = used.get("read", {}).get("ops_alerts") == "ok" and not used.get("cut")
            turn.last_product = "ops" if whole else None
            if used.get("cut"):
                turn.not_found = issuesfirst.Cut(seen.first)
            self._remember(turn, payload)
            return as_result(payload)

        async def _infra(self, context, call_next, source, request, args, turn):
            """The list of infrastructures or one of them item by item (infra.py), as this call's result, or
            None when the merge itself raised -- each vCenter's own failure is already a row in the reply."""
            # The name beside the sentence, as the rung read it: it may be what picks the infrastructure.
            name = _target_name(args)
            scope = infra.asks_for_infra(request, name) or "all"
            log.info("handover: %s -> infra overview (%s) for %r", source, scope, request)
            note_route(f"infra overview {scope} from {source}")
            # Exempt from the gate (TestEveryHiddenVcenterQuestionHasOneGate.EXEMPT): every vCenter's overview is the whole
            # answer -- not asked, there is no infrastructure to show (infra.Unanswered) and the question goes back to the tool
            # the model chose. Its questions' writes to vCenter's own memory where the gate is false are the limit kept.
            call = self._caller(context, call_next, "infra", vcenter_ok=True)
            try:
                payload = await infra.answer(request, infra.infras(call, ops=call if "ops_query" in mounted_tools else None),
                                             name=name)
            except infra.Unanswered:
                # No vCenter answered the sentence that was Operations' own: Operations answers it as on main.
                log.info("infra overview for %r: no vCenter answered; left to the answer it had", request)
                note_route("infra overview: no vCenter answered, left to the answer it had")
                return None
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("infra overview for %r failed", request)
                note_route("infra overview failed")
                return None
            # Several vCenters answered: no one list for "나머지 보여줘" to continue.
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        async def _target_summary(self, context, call_next, source, request, args, target, turn):
            """"ks-vcs7", "ks-vcs7 상세 정보", "ks-vcs7 현황 보여줘" (the admin's decision, 11-17): a VM of that name first,
            else the infrastructure the target belongs to, read as infra.py reads one ("<이름> 인프라 현황 보여줘").

            Whether there is such a VM is asked, never guessed from the name: the VM probe (VM_PROBE_MARK -- the product
            answers "vm"/"not_a_vm" and changes no memory; the router keeps `last`) of the target's copy and of the
            default vCenter at once, each within targets.vm_timeout() -- a VCSA is a VM of its vCenter's name, in its own
            inventory or in VCF's management cluster. A VM found: that vCenter's answer about it, with the chip to the
            infrastructure. None found, or a probe failed or ran out of time: the infrastructure, with one line that
            says so. None when the infrastructure is not found or its read raised -- then the copy answers the sentence.
            """
            from .fleet import DEFAULT_MARK
            vm = targets_mod.mentioned_label(target, request, _target_name(args))
            dom = target.domain
            chip = f"{targets_mod.chip_name(target)} 인프라 현황 보여줘"

            async def probe(extra: str) -> str:
                try:
                    got = result_payload(await asyncio.wait_for(self._call(
                        context, call_next, "vcenter_query",
                        {"request": f"{vm} VM 토폴로지 {VM_PROBE_MARK}{extra}", "name": vm}), targets_mod.vm_timeout()))
                except asyncio.TimeoutError:
                    return "timeout"
                except Exception as exc:  # noqa: BLE001 - not confirmed is the infrastructure's answer, said so
                    log.info("target summary: VM probe of %r failed (%s)", vm, type(exc).__name__)
                    return "failed"
                if isinstance(got, dict) and got.get("vm_check") == "vm":
                    return "vm"
                return "no" if isinstance(got, dict) and got.get("error") == "not_a_vm" else "failed"
            own, default = await asyncio.gather(probe(""), probe(f" {DEFAULT_MARK}"))
            note_route(f"target summary: is {vm!r} a VM? {dom.key} {own}, default {default}")
            if "vm" in (own, default):
                where = "" if own == "vm" else f" {DEFAULT_MARK}"
                words = "VM 상세 정보" if re.search(r"상세|정보", request) else "VM 상태 보여줘"
                # Found in its copy a moment ago: the router keeps the name without asking again (fleet.KNOWN_VM). From
                # the default vCenter the router heads the answer with where it came from (R705r2-5).
                known = fleet_mod.KNOWN_VM.set((dom.key, vm.lower()) if own == "vm" else None)
                try:
                    payload = result_payload(await self._call(context, call_next, "vcenter_query",
                                                              {"request": f"{vm} {words}{where}", "name": vm}))
                except Exception:  # noqa: BLE001 - the infrastructure answers instead
                    log.exception("target summary: the VM answer for %r failed", vm)
                    payload = None
                finally:
                    fleet_mod.KNOWN_VM.reset(known)
                if isinstance(payload, dict) and answered(payload):
                    payload["next"] = [chip] + [c for c in payload.get("next") or [] if c != chip]
                    payload.setdefault("used", {})["vm_in"] = dom.key if own == "vm" else "default"
                    turn.last_product = "vcenter"
                    self._remember(turn, payload)
                    return as_result(payload)
                own = default = "failed"
            # Exempt as _infra: the infrastructure's overview is the whole answer (EXEMPT in the gate's test).
            call = self._caller(context, call_next, "infra", vcenter_ok=True)
            estate = infra.infras(call, ops=call if "ops_query" in mounted_tools else None)
            one = infra.infra_of(dom.vcenter.host if dom.vcenter and dom.vcenter.host else dom.name, estate)
            if one is None:
                return None
            if own == default == "no":
                line = f"'{vm}' 이라는 VM 은 {dom.name}·기본 vCenter 에서 찾지 못해 {one.name} 인프라 현황으로 답합니다."
            else:
                why = "시간 초과" if "timeout" in (own, default) else "확인 실패"
                line = f"'{vm}' 이 VM 인지 확인하지 못해({why}) {one.name} 인프라 현황으로 답합니다."
            log.info("handover: %s -> infrastructure summary of %s for %r", source, one.name, request)
            note_route(f"target summary: {dom.key} -> infra {one.name} from {source}")
            used = {"asked_as": f"summary of {dom.key}", "vm_check": {dom.key: own, "default": default}}
            try:
                if infra.has_topology(one) or infra.has_fleet(one):
                    # An infrastructure's topology is the top of the answer (the admin, 11-17 11:29 -- a legacy
                    # vCenter's own, a VCF instance's fleet picture since 14:10), the line
                    # over it: both, and the used keys, go into build() as the answer's own frame, measured with the
                    # rest against the whole cap (#710 re-check R1).
                    payload = await infra.run(one, None, estate, infra.Frame(lead=(line, ""), used=used))
                else:
                    # As main: the line goes in front of the reply, the cap the infrastructure's less its wire length.
                    payload = await infra.run(one, max(600, infra.cap() - len(json.dumps(line, ensure_ascii=False)) - 6), estate)
                    payload["reply"] = f"{line}\n\n{payload.get('reply') or ''}"
                    payload.setdefault("used", {}).update(used)
            except Exception:  # noqa: BLE001 - the copy's own answer beats a crash
                log.exception("infrastructure summary for %r failed", request)
                note_route("target summary failed")
                return None
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        async def _chart(self, context, call_next, source, request, turn):
            """A chart follow-up: the base question asked again of its product, its charts of the asked
            kind returned alone (charts.chart_only); None when the drawing itself raised."""
            kind = charts.kind_of(request)
            found = charts.base_question(request, mounted_tools)
            if found is None:
                # A bare chart sentence: the newest chart of that kind, whichever product drew it.
                tool, chart = charts.recent_any(kind)
                base = "방금 본 답"
            else:
                tool, base = found
            log.info("handover: %s -> chart %s of %r (%s) for %r", source, kind, base, tool, request)
            note_route(f"chart {kind}: {tool} {base!r} from {source}")
            # "해당 알람 간트 차트로": the chart of the answer just shown, from memory, no re-ask (11-02).
            # The answer just shown may be another product's: after "vCenter 트리거된 알람 보여줘", "해당 알람 간트" has
            # base_question's Operations default, whose memory was empty, and the Operations list was re-asked and drawn
            # instead of the vCenter alarms just seen (#360). A referring sentence takes the newest chart of that kind
            # from ANY product; the base's own product only when nothing newer is remembered.
            back = found is None
            if not back and charts.refers_back(request):
                # Of the subject the sentence names, when it names one (R750-2): "해당 알람 간트" is never the log patterns.
                newest = charts.recent_any(kind, charts.subject_tools(request))
                if newest is not None:
                    tool, base, back = newest[0], "방금 본 답", True
                    note_route(f"chart {kind}: the answer just shown ({tool})")
            payload = None
            if not back:
                try:
                    payload = result_payload(await self._call(context, call_next, tool, {"request": base}))
                except Exception as exc:  # noqa: BLE001 - a product that failed is "no chart", said so
                    log.info("chart %s: %s failed (%s)", kind, tool, type(exc).__name__)
                    payload = None
            self._note_ops_next(turn, tool, payload)
            try:
                out = charts.chart_only(payload, tool, base, kind, charts.cap(tool), back=back)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("chart %s of %r failed", kind, base)
                note_route("chart failed")
                return None
            # A chart from memory re-asked nothing: the product that drew it answered last, and "나머지 보여줘" asked of
            # another tool continues that product's list (#659 G-13; it was None, so nothing continued).
            from_memory = isinstance(out, dict) and (out.get("used") or {}).get("source") == "gateway-chart-memory"
            turn.last_product = product_of(tool) if (answered(payload) or (from_memory and tool)) else None
            # A level's gantt the shrink ladder cut: Operations showed the whole level and dropped its paging, so the rows left out
            # have no list to continue (or continue past the rows it showed). "나머지 보여줘" then asks that level by name (_resume_ops, 159 11-18).
            cut = (out.get("used") or {}).get("gantt_cut") if isinstance(out, dict) else None
            if cut:
                turn.ops_cut = (time.monotonic(), str(cut), int((out.get("used") or {}).get("gantt_drawn") or 0))
            return as_result(out)

        @staticmethod
        def _with_charts(payload, tool, request: str = "") -> bool:
            """The charts a product's answer can carry, under its cap; the rest as chips (charts.attach)."""
            rest = payload.pop("_rest_gantt", None) if isinstance(payload, dict) else None
            if not charts.enabled() or not isinstance(payload, dict):
                return False
            try:
                found = charts.charts_of(payload, tool, request=request)
                if rest:
                    found = charts.rest_gantt(found, rest[0], rest[1])
                # NSX's alarm table travels as a finished reply, so the pie's first line (its colours and size) is not retyped by the model.
                converted = bool(found) and tool == "nsx_query" and charts.table_as_reply(payload)
                if found and charts.attach(payload, found, charts.cap(tool)):
                    note_route(f"charts: {', '.join(c.kind for c in found)} on {tool}")
                    if payload.get("target") and isinstance(payload.get("next"), list):
                        # A fleet copy's answer (the router set `target`): a chart chip re-asks its base question, which names
                        # no target and would be the default vCenter's -- another environment's chart (R705-14). The charts
                        # that fit are drawn from this answer's own rows and stay.
                        payload["next"] = [c for c in payload["next"] if not (isinstance(c, str) and charts.kind_of(c))]
                    return True
                return converted
            except Exception:  # noqa: BLE001 - the answer itself beats a crash in its decoration
                log.exception("charts on %s's answer failed", tool)
            return False

        def _after_not_found(self, turn, said_before) -> None:
            """The record of the chip's "찾지 못했습니다" (Turn.not_found) after a call: the gateway's own answer about it -- the
            rest held, the remedy held -- leaves it, said "앞서 …" from then on (admin decision of 12-11: held as often as it
            is asked); any other answer ends it."""
            said = turn.not_found
            if said is None or said is not said_before:
                return                                  # none, or made by this very call
            own, said.own = said.own, False
            if own:
                said.again = True
            else:
                turn.not_found = None

        def _read_only(self, result, context, turn, request: str, product_answered: bool):
            """`result` with the line that nothing was changed in front, where the sentence orders something changed and another product than vCenter
            answered: vCenter says it itself (readonlyask.py)."""
            payload = result_payload(result)
            product = (turn.last_product if product_answered else None) or starter.FROM.get() or product_of(context.message.name or "")
            # Of a firewall rule vCenter knows nothing, and its "nothing matched" said nothing of the order either ("규칙 1005 삭제해줘").
            if not isinstance(payload, dict) or product == "vcenter" and not payload.get("error") or payload.get("redirect") or readonlyask.says_so(payload):
                return result
            line = readonlyask.line(strip_question_label(fold_blank_runs(request)), _target_name(dict(context.message.arguments or {})), product)
            if not line:
                return result
            note_route("an order: said that nothing is changed")
            return as_result(rowpick.led(payload, line, readonlyask.SHORT, product))

        def _note_reading(self, turn, result, product_answered: bool) -> None:
            """Turn.last_ref: the document and section of a vCenter document answer the user was shown ("KB 440685 · Cause"),
            "" once another product answer was -- what the user is reading when the chip is pressed. The words come from
            the answer's headline: the ledger's document group holds the article and where its reading stopped, not which
            section that was."""
            payload = result_payload(result)
            if isinstance(payload, dict) and payload.get("source") == "kb" and payload.get("data") and answered(payload) \
                    and turn.last_product == "vcenter" and not payload.get("target"):
                turn.last_ref = logdiskother.page_head(payload.get("headline"))
                turn.last_ref_ended = payload.get("more") == "no"
            elif product_answered and turn.last_product is not None and answered(payload):
                turn.last_ref, turn.last_ref_ended = "", False

        def _why_red(self, context, request: str, turn: Turn):
            """notgreen.Again when the sentence asks why the last answer's RED object is RED without naming it, else None."""
            source = context.message.name or ""
            if turn.not_green is None or time.monotonic() - turn.not_green[0] > notgreen.SECONDS or "ops_query" not in mounted_tools \
                    or not (source.endswith("_query") or source == "logs_incident"):
                return None
            try:
                again = notgreen.follow(strip_question_label(fold_blank_runs(request)),
                                        _target_name(dict(context.message.arguments or {})), turn.not_green[1])
            except Exception:  # noqa: BLE001 - a broken check must not take the answer with it (rule 3)
                log.exception("handover: which object %r is about was not read", request)
                return None
            if again is not None:
                log.info("handover: %r is about the last answer (%s); asked as %r", request, again.said, again.request)
                note_route(f"colour of the last answer, {again.said}" + (f": ops_query {again.request!r}" if again.request else ""))
            return again

        def _ask_which(self, turn, payload):
            """The question back about which object of the last answer is meant: nothing was read, no product's answer."""
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        def _ask_name(self, turn, reading):
            """Whether the registered infrastructure was meant (infratypo.question), kept as the last answer the user got: no
            product's, as the issues summary's question back, with the record that holds a rest or a remedy after it."""
            payload = infratypo.question(reading)
            turn.not_found = infratypo.NameAsked(reading, payload["next"][0], **askback.before(turn, turn.last_product))
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        async def _vcenter_of_version(self, context, call_next, request, turn):
            """(the sentence with the vCenter's name in place of its version, "") for "8.0 vCenter 에 VM 몇 대 있어" where one registered legacy
            vCenter alone is of that version; ("", a line saying whose values the answer holds) where which one is meant is not certain or none is of it; else ("", "")."""
            asked = infra.vcenter_by_version(strip_question_label(fold_blank_runs(request))) \
                if context.message.name == "vcenter_query" and infra.enabled() and not _target_name(dict(context.message.arguments or {})) else None
            if asked is None:
                return "", ""
            others = [t for t in targets_mod.configured() if t.domain.legacy and not t.primary]
            try:
                call = self._caller(context, call_next, "version", vcenter_ok=_vcenter_reads_ledger(turn))      # vcenter_server_info alone is asked
                hits, sure = await infra.of_version(asked, infra.infras(call))
            except Exception:  # noqa: BLE001 - the versions are a help: without them the sentence is asked as it came
                log.exception("handover: the vCenters' versions for %r failed", request)
                return "", ""
            if not hits:
                return "", infra.none_of_version(asked, infra.infras(call), sure)
            hosts = {s.host.strip().lower() for one in hits for s in one.sites}
            meant = [t for t in others if t.domain.vcenter and t.domain.vcenter.host.strip().lower() in hosts]
            if not meant or len(meant) != len(hits):
                return "", ""                              # none is, or the mounted vCenter or a VCF domain is one of them: as before
            names = [targets_mod.chip_name(t) for t in meant]
            if len(meant) == 1 and sure and asked.vcenter:
                return f"{names[0]} 의 {asked.ask}", ""
            mine = infra.kind_label(os.getenv("VC_HOST", "").strip().split("://")[-1].strip("/"))
            return "", (f"{mine + ' 인프라' if mine else '기본 vCenter'}의 값입니다. {asked.said + ('' if '.' in asked.said else '.x') if asked.said else '레거시'} vCenter 는 {', '.join(names[:3])}"
                        f"{' 등' if len(names) > 3 else ''} 이니 \"{names[0]} 의 {asked.ask}\" 처럼 이름을 붙여 물어보세요.")

        async def _misspelt_infra(self, context, call_next, request):
            """The misspelt infrastructure name of the sentence (infratypo.Reading) when the sentence, with the registered
            name in its place, picks that infrastructure by its name -- its main-issues summary or its overview -- and
            picks nothing as it stands; else None. Any other sentence is asked as it came: a name one letter from an
            infrastructure's may be a VM's."""
            source = context.message.name or ""
            if not (infratypo.enabled() and (source.endswith("_query") or source == "logs_incident")):
                return None
            try:
                args = dict(context.message.arguments or {})
                given = str(args.get("name") or "")
                reading = infratypo.read_as(request, given)
                if reading is None and source == "ops_query":
                    reading = infratypo.scope_reading(request, given)
                # "X 말고 다른 인프라 …" sets X aside: asking whether X was meant asks about the one not wanted (R778-5).
                if reading is None or issues.SET_ASIDE.search(request or ""):
                    return None
                fixed = dict(args, request=reading.request, name=reading.name)
                # The overview is answered from these two tools only (_infra): from Logs' the corrected sentence is
                # Logs' own question, and a line about infrastructures in front of "로그 0줄" helps nobody (R778r2-2).
                overviews = (infra.enabled() and source in ("vcenter_query", "ops_query")
                             and "vcenter_query" in mounted_tools)

                def chosen(sentence: str, given: Dict[str, Any]) -> str:
                    """"issues" / the overview's scope when the sentence chooses by name or kind, else ""."""
                    if issues_pick(source, sentence, given, mounted_tools) is not None:
                        return "issues"
                    return infra.resolve(sentence, str(given.get("name") or ""))[0] if overviews else ""

                # Nothing chosen as it stands: "vSphere7 환경 현황" chose every vSphere 7 by its kind, and is not a slip
                # of "vcenter-7" (review R778-1).
                if chosen(request, args):
                    return None
                # A kind in the sentence or beside it ("레거시 환경 주요 이슈" with the slip in `name`, or name "vSphere 7")
                # is a choice the summary makes while it answers (issues.family_pick), which nothing here sees.
                for said in (request or "", given):
                    kind = infra._words(said, [])
                    if kind.vcf or kind.vsphere or kind.version:
                        return None
                after = chosen(reading.request, fixed)
                if after not in ("issues", "one", infra.VERSIONS):
                    # An Operations question whose sentence names no infrastructure and whose `name` is the slip ("알림
                    # 보여줘" + "ks-sdd09-mgr…", 159 11-24 #797): Operations found no object of that name and answered
                    # "알람 0건" beside 32 alerts. The argument is the only name there is, so it is read as the
                    # registered one (the VM probe below still decides whether it was a VM's).
                    if not (source == "ops_query" and reading.name_only):
                        return None
                    # Operations answers for a VCF infrastructure: with the argument that is only its name -- right or one
                    # letter off -- taken off, "알림 보여줘" is that infrastructure's alerts, not "알람 0건" of one object
                    # (admin's proposal on #798, 11-24). A legacy vCenter's name stays the argument, as before.
                    if getattr(reading.infra, "platform", "") == infra.VCF:
                        reading.scope = True
                    elif reading.scope:
                        return None
                elif after != "issues":
                    hits = infra.resolve(reading.request, reading.name)[1]
                    if len(hits) != 1 or hits[0].name != reading.infra.name:
                        return None
            except Exception:  # noqa: BLE001 - a courtesy must not cost the answer (rule 3): asked as it came
                log.exception("handover: the infrastructure names of %r were not read", request)
                return None
            # A VM of exactly that name is what was asked about: "ks-sddc9-mgt 환경 버전 알려줘" where ks-sddc9-mgt is a
            # VM answered that VM's, and the name was right (review R778-3). Every form the name came in is asked of
            # the default vCenter with the VM probe, which changes no memory -- the FQDN in the sentence may be a VM
            # by its short name beside it (R778r2-3). Not confirmed either way (failed, timed out): the question is
            # asked, which costs the user one press and never a wrong answer.
            if "vcenter_query" in mounted_tools:
                from .fleet import DEFAULT_MARK
                mark = f" {DEFAULT_MARK}" if targets_mod.configured() else ""

                async def is_vm(word: str) -> str:
                    """"vm", "no" (not_a_vm), or "failed" (an error, a time-out, any other answer)."""
                    try:
                        got = result_payload(await asyncio.wait_for(self._call(
                            context, call_next, "vcenter_query",
                            {"request": f"{word} VM 토폴로지 {VM_PROBE_MARK}{mark}", "name": word}),
                            targets_mod.vm_timeout()))
                    except Exception as exc:  # noqa: BLE001
                        log.info("handover: VM probe of %r failed (%s)", word, type(exc).__name__)
                        return "failed"
                    if isinstance(got, dict) and got.get("vm_check") == "vm":
                        return "vm"
                    return "no" if isinstance(got, dict) and got.get("error") == "not_a_vm" else "failed"

                forms = reading.forms or (reading.said,)
                checks = await asyncio.gather(*(is_vm(word) for word in forms))
                if "vm" in checks:
                    note_route(f"infrastructure name one letter off: {reading.said!r} is a VM, asked as it came")
                    return None
                # Read as the infrastructure only when every form is known to be no VM's (#790 decision): a probe
                # that did not answer leaves the question asked, as before.
                reading.unconfirmed = any(check != "no" for check in checks)
            return reading

        def _reaches_vcenter(self, source, request, args, turn) -> bool:
            """Whether this sentence would be vCenter's to answer: the first route says where it goes, with none the tool
            asked answers."""
            try:
                first = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb)[:1]
            except Exception:  # noqa: BLE001 - a broken check keeps the sentence as it was (rule 3)
                log.exception("handover: the route of %r was not read", request)
                return False
            return product_of(first[0][0] if first else source) == "vcenter"

        def _solution_reaches_vcenter(self, source, request, args, turn) -> bool:
            """Whether this "해결 방법" is one vCenter's follow-up memory answers: the first route says where it goes; with none
            the tool asked answers, and Operations hands a remedy to vCenter's documents. NSX and Logs keep their own."""
            try:
                first = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb)[:1]
            except Exception:  # noqa: BLE001 - a broken check keeps the door as it was (rule 3)
                log.exception("handover: the route of %r was not read", request)
                return True
            if first:
                return product_of(first[0][0]) == "vcenter"
            return product_of(source) in ("vcenter", "ops")

        def _other_log_line(self, request, target, result):
            """A full log partition's answer, with one line and two chips when the sentence names another product
            (logdiskother.added, #768 G-51) -- the answer itself as it was."""
            try:
                out = logdiskother.added(result_payload(result), request, target, logdiskother.cap(target))
            except Exception:  # noqa: BLE001 - a line of courtesy must not cost the answer (rule 3)
                log.exception("other product log line: not added")
                return result
            if out is None:
                return result
            note_route(f"log disk: another product's name, line and chips added ({logdiskother.named(request)[0]})")
            return as_result(out)

        def _logs_document_chip(self, request, result):
            """Logs' own answer to an ambiguous how-to (logs_document_shape), with one line and the documents chip
            (logsdocs.with_document_chip) -- the answer itself as it was. Any other sentence: the result untouched."""
            if logs_document_shape(request) not in (logsdocs.AMBIGUOUS, logsdocs.COMPONENT):
                return result
            chip = logs_document_chip(request)
            if not chip:
                return result
            try:
                out = logsdocs.with_document_chip(result_payload(result), chip, logsdocs.cap("logs_query"))
            except Exception:  # noqa: BLE001 - a line of courtesy must not cost the answer (rule 3)
                log.exception("logs document chip: not added")
                return result
            if out is None:
                return result
            note_route("logs how-to of an unclear shape: Logs' answer, a line and the documents chip added")
            return as_result(out)

        def _logs_lines_chip(self, request, target, result):
            """The documents' answer to a clear procedure asked of logs_query, with the chip back to this environment's lines."""
            chip = logs_lines_chip(request)
            if not chip:
                return result
            try:
                out = logsdocs.with_logs_chip(result_payload(result), chip, logsdocs.cap(target))
            except Exception:  # noqa: BLE001 - as above
                log.exception("logs lines chip: not added")
                return result
            if out is None:
                return result
            note_route("logs procedure answered by the documents: the chip to the lines added")
            return as_result(out)

        def _other_log_docs(self, request, target, payload, result, turn):
            """The second chip's answer: the page found when it is the product's log partition page, else "찾지 못했습니다"."""
            who = logdiskother.chip_pressed(request)
            if isinstance(payload, dict) and payload.get("error") and payload["error"] not in NO_DOCUMENT_ERRORS:
                return as_result(logdiskother.unread(request, target, str(payload["error"])))
            if who and logdiskother.is_the_products(payload, who[0]):
                note_route(f"other product log docs: {who[0]}'s page")
                return result
            returned = str((payload or {}).get("error") or (payload or {}).get("redirect") or "not the product's page")
            note_route(f"other product log docs: {returned}; said not found")
            head = str((payload or {}).get("headline") or "") if isinstance(payload, dict) else ""
            reading = turn.last_ref
            if who and answered(payload) and isinstance(payload, dict) and payload.get("source") == "kb":
                # The page the search found was not shown. What the user had read of that document decides the chip the
                # held rest offers (logdiskother.NotFound: the very section, another section, another document).
                seen, read = logdiskother.read_of(head, reading)
                turn.not_found = logdiskother.NotFound(who[0], head, seen=seen, read=read,
                                                       before=logdiskother.before_of(head, reading),
                                                       ended=turn.last_ref_ended)
            elif who:
                # No page found: still the gateway's "찾지 못했습니다", after which a "나머지" continues nothing.
                turn.not_found = logdiskother.NotFound(who[0], "", before=logdiskother.page_head(reading),
                                                       ended=turn.last_ref_ended)
            else:
                turn.not_found = None
            # The gateway's own answer: no product's answer to follow up ("해결 방법") or continue. (last_kb needs nothing: _forward's
            # _remember already kept the page's own, none.)
            turn.last_product = None
            return as_result(logdiskother.not_found(request, target, returned, logdiskother.page_name(payload)))

        async def _forward(self, context, call_next, source, target, args, why):
            forwarded = {"request": args["request"]}
            if why == LOGS_DOCS_CHIP:
                # The chip's core is the documents' question (logs_chip_core): vCenter searches its KB by it, where the chip's own
                # words ("… 문서에서 찾아줘") read as a follow-up with no subject.
                forwarded["request"] = logs_chip_core(args["request"])
            if why.startswith(KB_FOLLOWUP):
                # The KB-number path of vcenter_query/nsx_query opens that article's Resolution.
                forwarded["request"] = f"KB {why[len(KB_FOLLOWUP):]} 해결 방법"
            # object_name counted as the target in pre_route; the receiving
            # tools only take `name`, so it travels as that.
            name = args.get("name") or args.get("object_name")
            if isinstance(name, str) and name and why not in _DROP_NAME and not why.startswith(KB_FOLLOWUP):
                if not _sends_name(why, name):
                    # A product word the model put in `name` ("vSAN CMMDS 마스터 누구야" + name="vSAN", 159 11-19) is no object:
                    # forwarded, vCenter looked for a cluster called "vSAN" and answered "'vSAN' 이라는 이름의 객체가 없습니다".
                    note_route(f"handover {why}: name {name!r} is a product word, not sent")
                    if why == HOST_UPTIME:
                        forwarded["request"] = _uptime_request(forwarded["request"])
                else:
                    forwarded["name"] = name
                    if why == HOST_UPTIME:
                        forwarded["request"] = _said_as_host(forwarded["request"], name)
            if why == "alert list" and "name" not in forwarded and not _EXCLUDING.search(args["request"]):
                # "esx08 알림 현황" without `name` became Operations' whole list, the host silently dropped (QA 11-07 F-2):
                # the sentence's one name travels as the object. Not for "esx08 말고 알림 현황" -- that name is excluded,
                # and as the object it answered the exact opposite (A's review on #371).
                one = _sentence_name(args["request"])
                if one:
                    forwarded["name"] = one
                    note_route(f"alert list: object {one!r} from the sentence")
            if why == OTHER_LOG_DOCS:
                forwarded["request"] = logdiskother.search_question(args["request"])
                note_route(f"other product log docs: asked as {forwarded['request']!r}")
            if why == EOS_OTHERS:
                # The chip the product put under the cut table, in the language of the sentence (the products pick theirs so).
                forwarded["request"] = EOS_ALL if re.search(r"[가-힣]", args["request"]) else EOS_ALL_EN
            if why == HOST_LIST:
                forwarded["request"] = host_list_question(args["request"])
            if why == VM_ALLOCATED:
                forwarded["request"] = vm_allocation_question(args["request"])
            if why == LOG_DISK:
                forwarded["request"] = log_disk_question(args["request"], target)
                if forwarded["request"] != args["request"]:
                    note_route(f"log disk: asked as {forwarded['request']!r}")
            if why == KB_HOWTO and target == "vcenter_query":
                hint = kb_host_hint(args["request"], name if isinstance(name, str) else "")
                if hint:
                    forwarded["request"] = f"{args['request']} ({hint})"
                    note_route(f"kb how-to: host connection, searched with {hint!r}")
            # "NTP 알림 관련 로그 분석해줘" asked of ops_query reaches logs_incident here.
            alert = topic_alert(args["request"]) if target == "logs_incident" else ""
            if alert:
                forwarded["alert"] = alert
                note_route(f"alert topic {alert!r}")
            if why == "vm topology":
                # The probe asks one thing -- is this name a VM, and if so its
                # picture. VM_PROBE_MARK makes vCenter answer only that or
                # "not_a_vm": no other route runs and nothing it remembers
                # (chart numbers, turn memory) changes for a discarded answer
                # (QA on #43). The user's words stay, so the fleet router
                # still sees the domain they named.
                vm_name = vm_topology_name(args["request"], args, exclude=source != "vcenter_query")
                forwarded = {"request": f"{vm_picture_sentence(args['request'], vm_name)} {VM_PROBE_MARK}", "name": vm_name}
            if why == LOGS_WHERE:
                # The sentence under vCenter's mark, once and inside a time limit (_log_place says why it is one call).
                # Anything but the rows is None before a word of bookkeeping: vCenter remembered nothing, so nothing
                # here says it answered.
                forwarded = {"request": logsdocs.where_request(args["request"])}
                note_route(f"log place: {target} {forwarded['request']!r}")
                try:
                    result = await asyncio.wait_for(self._call(context, call_next, target, forwarded), logsdocs.where_timeout())
                    payload = result_payload(result)
                except Exception as exc:  # noqa: BLE001 - Logs' answer beats a failed or slow vCenter (rule 3)
                    log.info("log place: %r not answered (%s); Logs answers", args["request"], type(exc).__name__)
                    note_route(f"log place: failed ({type(exc).__name__}); Logs answers")
                    return None
                if not logsdocs.names_component(payload):
                    note_route("log place: not a component; Logs answers")
                    return None
                payload.pop("log_component", None)      # the gateway's, not the model's
                note_route(f"handover {source} -> {target} ({why}): the note's rows")
                starter.FROM.set(product_of(target))
                turn = self._turn(context)
                turn.last_product = product_of(target)
                self._remember(turn, payload, why)
                steer_next_turn(payload, document_cap(target))
                return as_result(payload)
            log.info("handover: %s -> %s (%s) for %r", source, target, why, args["request"])
            note_route(f"handover {source} -> {target} ({why})")
            if why == "vm topology":
                # A hung vCenter must not hold an Operations, NSX or logs
                # question (rule 3): past the limit the question's own route answers.
                try:
                    checked = result_payload(await asyncio.wait_for(
                        self._call(context, call_next, target, forwarded), VM_PROBE_TIMEOUT))
                except asyncio.TimeoutError:
                    note_route(f"vm topology: {target} timed out after {VM_PROBE_TIMEOUT:g}s")
                    return None
                if not (isinstance(checked, dict) and checked.get("vm_check") == "vm"):
                    note_route(f"vm topology: {forwarded['name']} is not a VM")
                    return None
                forwarded = {"request": f"{vm_picture_sentence(args['request'], forwarded['name'])} {VM_DRAW_MARK}", "name": forwarded["name"]}
                result = await self._call(context, call_next, target, forwarded)
            elif why in (LOGS_PASSWORD, opsown.TOPIC, opsown.PRECHECK):
                # The sentence was asked of another tool, which answers it without Operations: a hung Operations must not
                # hold it (rule 3; #1118 QA F3 -- 32 s against main's 3). Past the issues summary's own per-call limit it
                # is None before any bookkeeping, and Logs answers as on main.
                try:
                    result = await asyncio.wait_for(self._call(context, call_next, target, forwarded), issues.CALL_TIMEOUT)
                except asyncio.TimeoutError:
                    note_route(f"{why}: {target} timed out after {issues.CALL_TIMEOUT:g}s; {'Logs' if why == LOGS_PASSWORD else 'the route without it'} answers")
                    return None
            else:
                result = await self._call(context, call_next, target, forwarded)
            payload = result_payload(result)
            if why == "vm topology" and not is_vm_topology(payload):
                note_route(f"vm topology: {forwarded['name']} is not a VM")
                return None
            starter.FROM.set(product_of(target))     # an error has no Turn.last_product: its starting questions are this product's
            turn = self._turn(context)
            resumed = await self._resume_ops(context, call_next, target, forwarded.get("request", ""), payload, turn)
            if resumed is not None:
                payload = resumed
            else:
                self._note_ops_next(turn, target, payload)
            present = await self._vks_presence(context, call_next, target, payload, forwarded.get("request", ""),
                                               _target_name(forwarded))
            if present is not None:
                payload = present
            if answered(payload):
                turn.last_product = product_of(target)
            self._remember(turn, payload, why)
            steer_next_turn(payload, document_cap(target))
            merged = await self._with_nsx(context, call_next, target, result, payload)
            if merged is not None:
                return merged
            self._with_charts(payload, target, forwarded.get("request", ""))
            return as_result(payload) if isinstance(payload, dict) else result

        async def _on_call_tool(self, context, call_next):
            source = context.message.name or ""
            args = dict(context.message.arguments or {})
            # Every string argument, not only the question (#640): nsx_query's `name` with 8,000 blanks took 29 s in
            # shape._KIND_NOUN, ops_top_n's `metric` 6.5 s -- a tool with no `request` at all included.
            # Not the API payloads (`query`, `body`, `path_params` of *_invoke_api / *_raw_request): they go to the
            # product's API as data, and a value with 33 blanks in it would be changed without a word (#694 review P3-1).
            folded = {k: fold_blank_runs(v) for k, v in args.items()
                      if k not in ("request", "query", "body", "path_params") and isinstance(v, str)}
            folded = {k: v for k, v in folded.items() if v != args[k]}
            if folded:
                args.update(folded)
                context = context.copy(message=CallToolRequestParams(name=source, arguments=args))
            refused = too_long(args)
            if refused is not None:
                # Before any routing: the gateway's patterns are what a long repeat holds first (#640 3).
                log.info("handover: %s refused, %s characters over %s", source, refused["used"]["chars"], MAX_CHARS)
                note_route(f"request too long: {refused['used']['chars']} characters, not read")
                return as_result(refused)
            request = args.get("request")
            if not isinstance(request, str) or not request:
                return await call_next(context)
            # The blanks first: the label's own "\s*...\s+" costs the square of an uncut run ("Q1" + 20,000 blanks:
            # 5.3 s, #640 631R-1).
            bare = strip_question_label(fold_blank_runs(request))
            if bare != request:
                # The product sees the question without its number (and without a long blank run, #627) too.
                args["request"] = request = bare
                context = context.copy(message=CallToolRequestParams(name=source, arguments=args))

            turn = self._turn(context)
            said = turn.not_found
            # A number set aside ("440685 말고 나머지") leaves a bare "나머지": vCenter reads it so since #1044, and with the ledger
            # read it went on with the list from before the chip (#1044 QA P2-1). Such a number names no document either
            # (NotFound.named_in, names_before).
            if said is not None and not args.get("name") and not said.names_before(bare) \
                    and not said.chosen_in(bare, "doc" in ledger.follow_groups()) \
                    and (asks_for_rest(logdiskother.without_set_aside(bare))
                         or (backends.vcenter_reads_rest(bare) and self._reaches_vcenter(source, bare, args, turn))):
                # "나머지 보여줘" right after "찾지 못했습니다" -- the gateway's own answers about it alone in between: nothing to
                # continue, whichever tool it is asked of and whatever the products or the ledger hold -- the page the search
                # found (never shown), the one the user read before the chip, a list from before it, another product's
                # (admin decisions of 12-10 and 12-11, G-61 (나)). The sentences vCenter itself reads as a rest ("VM 나머지
                # 보여줘", "1번 나머지 보여줘") are held where they would reach it -- by its own rule, before it is asked;
                # they used to be told from its answer. Each product's own paging away from the chip is as it was, and a
                # sentence that names the document the search found (NotFound.chosen_in), or the one read before the chip,
                # is not held.
                note_route("the rest right after a not-found answer: nothing to continue")
                turn.last_product = None
                said.own = True                 # the record stays (_after_not_found)
                return as_result(said.rest_held(bare))
            remedy = said.solution_held() if said is not None else None
            if remedy is not None and not args.get("name") and backends.asks_for_solution(bare) \
                    and self._solution_reaches_vcenter(source, bare, args, turn):
                # "해결 방법" right after "찾지 못했습니다": there is no answer to follow up (review R772-3 -- vCenter's memory
                # was the page not shown; read from the ledger it is none, and vCenter would ask which problem is meant).
                # Only a remedy that vCenter would answer: after an NSX answer, or one Logs answers itself, the door stood
                # before the route was known (R772r3-1) -- by now any such answer has ended the record anyway.
                note_route("solution right after a not-found answer: nothing to follow up")
                turn.last_product = None
                said.own = True
                return as_result(remedy)
            if said is not None and not args.get("name") and logdiskother.asks_only_for_detail(bare):
                # "더 자세히 알려줘" right after "찾지 못했습니다" (QA of #1015 P3-3, of #1033 P3): there is nothing to say
                # more of. vCenter read it as "more of the document I answered last" -- the page not shown with the follow
                # off, and with it read a sentence with no subject ("대상 하나 단위로 조회합니다", "클러스터 2개를 표시합니다").
                # Only the bare sentence, of whichever tool: one with a subject of its own goes where it went.
                note_route("more detail right after a not-found answer: nothing to say more of")
                turn.last_product = None
                said.own = True
                return as_result(said.rest_held(bare, detail=True))
            if source in NAMED_TOOLS:
                # The name in the question first (NAMED_TOOLS says why); only when it changed nothing, a longer
                # name from a call made moments ago.
                fixed = name_from_question(request, args.get("name"))
                if fixed:
                    log.info("handover: %s name %r -> %r, the name in the question", source, args["name"], fixed)
                    note_route(f"name from the question: {args['name']} -> {fixed}")
                    args["name"] = fixed
                    context = context.copy(message=CallToolRequestParams(name=source, arguments=args))
                moment = time.monotonic()
                longer = None if fixed else name_from_recent(request, args.get("name"), turn.recent, moment)
                if longer:
                    log.info("handover: %s name %r -> %r, the name in a call made moments ago", source, args["name"], longer)
                    note_route(f"name from a call moments ago: {args['name']} -> {longer}")
                    args["name"] = longer
                    context = context.copy(message=CallToolRequestParams(name=source, arguments=args))
                turn.recent = (turn.recent + [(moment, request)])[-RECENT_KEEP:]
            fixed = None
            try:
                # "ks-vcs7 주요 이슈 정리해줘" is not refused for naming a legacy vCenter: the summary of one infrastructure
                # reads that vCenter's alarms through vcenter_query and asks Operations and Logs nothing (issues.py).
                # Only when the summary is what the sentence gets: skipping the gate for the whole call let a rung
                # before _issues take "ks-vcs7 뭐가 문제야 원인 분석해줘" into the incident merge, with Operations and Logs
                # asked about a legacy vCenter (review R718-1). So the route is fixed to the summary alone, and any
                # other first route goes through the gate as it always did.
                fixed = self._issues_only(source, request, args, turn)
                held = None if fixed or source == "ops_query" and fleet_mod.OF_OBJECT.get() else targets_mod.gate(
                    source, request, _target_name(args), cause=lambda target: asks_legacy_cause(request, args, target))
            except Exception:  # noqa: BLE001 - a broken check must not take the answer with it (rule 3)
                log.exception("handover: the target check of %r failed", request)
                fixed = held = None
            if held is not None and held.kind == "upgrade":
                # A cause analysis of a legacy vCenter: guidance and the upgrade documents (targets.py says why).
                guided = await self._legacy_upgrade(source, request, args, held.target)
                if guided is not None:
                    return guided
                try:
                    held = targets_mod.gate(source, request, _target_name(args))
                except Exception:  # noqa: BLE001 - as above
                    log.exception("handover: the target check of %r failed", request)
                    held = None
            if held is not None and held.kind == "refuse":
                # A legacy vCenter asked of Operations, Logs or NSX: nothing is called (targets.py says why).
                log.info("handover: %s names legacy %s -- vCenter tools only", source, held.target.domain.key)
                note_route(f"legacy {held.target.domain.key}: {source} refused, vCenter tools only")
                return as_result(held.payload)
            if held is not None and held.kind == "summary":
                summary = await self._target_summary(context, call_next, source, request, args, held.target, turn)
                if summary is not None:
                    return summary
                held = None if not held.target.domain.legacy else targets_mod.Gate("vcenter", held.target)
            token = _legacy_held.set(held.target.domain.key if held is not None else "")
            try:
                return await self._answer(context, call_next, source, request, args, turn, held, fixed)
            finally:
                _legacy_held.reset(token)

        def _eos_others(self, source, request, args, turn):
            """[(the product's tool, EOS_OTHERS)] for "다른 버전은?" right after a lifecycle table cut to the release asked,
            EOS_EVERY_SHOWN right after one with every row, else None."""
            got = turn.eos_rows
            if not got or time.monotonic() - got[0] > EOS_OTHERS_TTL or not asks_other_releases(request):
                return None
            if got[2] == "every":
                if not leans_on_the_table(request):
                    return None
                note_route(f"eos: the table {got[1]} answered had every release; nothing left")
                return EOS_EVERY_SHOWN
            target = f"{got[1]}_query"
            if target not in mounted_tools:
                return None
            note_route(f"eos: the other releases of the table {got[1]} cut to the release asked")
            return [(target, EOS_OTHERS)]

        def _nsx_side_rest(self, context, turn) -> bool:
            """Whether this continuation would be NSX's while its memory is a verdict's alarm table (Turn.nsx_side): sent to
            nsx_query by the paging route, or asked of nsx_query with no route elsewhere."""
            if turn.nsx_side is None:
                return False
            if time.monotonic() - turn.nsx_side > NSX_SIDE_SECONDS:
                turn.nsx_side = None
                return False
            source = context.message.name or ""
            args = dict(context.message.arguments or {})
            request = strip_question_label(fold_blank_runs(str(args.get("request") or "")))
            try:
                routes = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb)
            except Exception:  # noqa: BLE001 - a broken check must not take the answer with it (rule 3)
                log.exception("handover: the NSX continuation check of %r failed", request)
                return False
            return product_of(routes[0][0] if routes else source) == "nsx"

        def _issues_only(self, source, request, args, turn):
            """[(issues.ROUTE, why)] when this call is answered by the main-issues summary and nothing else -- one
            infrastructure named (issues_pick) with the summary as pre_route's first answer, or the summary with its
            action clause (issues_with_action) -- else None: the call is routed as any other."""
            if issues_pick(source, request, args, mounted_tools) is not None:
                first = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb)[:1]
                return first if first and first[0][0] == issues.ROUTE else None
            if issues_with_action(source, request, args, mounted_tools):
                return [(issues.ROUTE, "issues summary, then the most urgent alarm's action")]
            return None

        async def _answer(self, context, call_next, source, request, args, turn, held, fixed=None):
            if fixed is None and held is None and issuesfirst.takes(turn.issues_seen, source, request, _target_name(args)):
                # Before every route, so each tool gives the same answer (as the state's question back, R783-4). Only
                # with a summary remembered: without one nothing here reads the sentence.
                first = await self._issues_first(context, call_next, source, request, args, turn)
                if first is not None:
                    return first
            others = None if fixed else self._eos_others(source, request, args, turn)
            if others is EOS_EVERY_SHOWN:
                # A deep copy: what later steps add to the answer's `used` must not reach the module's constant (A781-2).
                return as_result(copy.deepcopy(EOS_EVERY_SHOWN))
            routes = fixed or others
            if not routes and source == "logs_query" and "vcenter_query" in mounted_tools and logsdocs.enabled() \
                    and held is None and request.strip() in _where_offered.get():
                # A page chip of the component answer the user got last, pressed with the tool the model just used: the
                # page, in the documents (Turn.where_chips says why it is the exact chip and nothing wider, R807-1). Its
                # title has 로그 in it, which is otherwise a request for lines (_logs_doc_ref).
                note_route("the component answer's own page chip: the documents")
                routes = [("vcenter_query", LOGS_DOC_REF)]
            if not routes and held is None:
                placed = await self._log_place(context, call_next, source, request, args, turn)
                if placed is not None:
                    return placed
            if not routes:
                routes = pre_route(source, request, args, turn.last_product, mounted_tools, turn.last_kb)
            if held is not None:
                # A legacy vCenter's sentence stays with vCenter: the infrastructure overview and vCenter's own routes
                # (a VM picture) only. Every other route asks a product that does not know this vCenter -- the incident
                # and issues merges ask Operations and Logs, a chart re-asks its base question of Operations.
                kept = [(t, w) for t, w in routes if t == infra.ROUTE or product_of(t) == "vcenter"]
                if kept != routes:
                    note_route(f"legacy {held.target.domain.key}: routes {[t for t, w in routes if (t, w) not in kept]}"
                               " dropped, vCenter only")
                routes = kept
            fell_back = False               # LOGS_DOCS found no document: Logs answers as on main, with no document chip
            # (the answer, the turn as that answer left it) of a PNIC_LONGER answer not taken
            set_aside = None
            unread_vcenter = None           # (route reason, vCenter's failure, the turn as it left it): given back if Operations does not know either
            routes = list(routes)       # AVI_SERVICE's decline appends main's own routes (R931-3 P1-1)
            product_before = turn.last_product if turn is not None else None
            for target, why in routes:
                if target == incident.ROUTE:
                    merged = await self._incident(context, call_next, source, request, args, turn)
                    if merged is not None:
                        return merged
                    continue                # the merge itself failed: the tool the model chose answers
                if target == vccolour.ROUTE:
                    merged = await self._vcenter_colour(context, call_next, source, request, turn)
                    if merged is not None:
                        return merged
                    continue
                if target == vmotionsum.ROUTE:
                    merged = await self._vmotion(context, call_next, source, request, turn)
                    if merged is not None:
                        return merged
                    continue
                if target == vmlb.ROUTE:
                    merged = await self._vm_lb(context, call_next, source, request, args, turn)
                    if merged is not None:
                        return merged
                    continue
                if target == issues.ROUTE:
                    merged = await self._issues(context, call_next, source, request, args, turn)
                    if merged is not None:
                        return merged
                    continue
                if target == statefine.ROUTE:
                    # Nothing to read: the question back (G-67). Nothing to continue either -- "나머지" after it is no list.
                    log.info("handover: %s -> the state of what, for %r", source, request)
                    note_route(f"state asked back from {source}")
                    turn.last_product = None
                    payload = statefine.ask_what(request, mounted_tools)
                    self._remember(turn, payload)
                    return as_result(payload)
                if target == infra.ROUTE:
                    merged = await self._infra(context, call_next, source, request, args, turn)
                    if merged is not None:
                        return merged
                    continue
                if target == charts.ROUTE:
                    drawn = await self._chart(context, call_next, source, request, turn)
                    if drawn is not None:
                        return drawn
                    continue
                if (target, why) == ("ops_query", "health colour"):
                    # A host named any way is the merged analysis, as an esx-shaped one is (colourkind.py, #659 G-04).
                    host = await self._colour_host(context, call_next, source, request, args)
                    if host:
                        merged = await self._incident(context, call_next, source, request, args, turn, name=host, host=True)
                        if merged is not None:
                            return merged
                if why == PNIC_NOW and not await self._pnic_host(context, call_next, request, args):
                    continue
                if set_aside is not None and (target, why) == ("ops_query", PACKET_DROP):
                    # main's route asks Operations the same question with the same arguments PNIC_LONGER just did (one
                    # statistics query, 60 days of hourly sums for "지난 60일"): the answer set aside is main's answer
                    # (R786r2-7). It is the user's answer after all, so nothing of it is dropped.
                    note_route(f"handover {source} -> {target} ({why}): asked above ({PNIC_LONGER}), not again")
                    turn.put_back(set_aside[1])
                    return set_aside[0]
                asked_with = turn.books()       # the turn before this answer: put back when the answer is dropped
                try:
                    result = await self._forward(context, call_next, source, target, args, why)
                except Exception as exc:  # noqa: BLE001 - try the next route, then the tool the model chose
                    log.exception("handover to %s (%s) failed", target, why)
                    # Without this the flow log shows only "handover x -> y" while
                    # the answer came from another tool (QA 2026-10-16).
                    note_route(f"handover {source} -> {target} (failed: {type(exc).__name__})")
                    if why == OTHER_LOG_DOCS:
                        return as_result(logdiskother.unread(request, target, type(exc).__name__))
                    if why == LOGS_DOCS_CHIP:
                        return as_result(logsdocs.unread(logs_chip_core(request), target, type(exc).__name__))
                    if why == LOG_DISK:
                        if source == target:
                            # The model called this tool itself: its own error is the answer, as it was before this route.
                            raise
                        # Not the chosen tool instead: from logs_query that is the search of every host's lines (#513).
                        return as_result(log_disk_unread(request, target, type(exc).__name__))
                    continue
                if result is None:          # None: the VM probe found no VM; try the next route
                    continue
                bounced = result_payload(result)
                if why == PNIC_NOW and not pnic_table(bounced):
                    # vCenter did not answer it with its physical NIC table (no such host, a refusal, a document -- KB
                    # 317923 for "호스트별 NIC 드롭 많은 순서" with the KB loaded, R786-4): main's route, as if this one were
                    # not there. The answer is dropped: the turn is put back as it was, so no "나머지" is sent to vCenter for
                    # it, and one that reaches vCenter reads the ledger's follow, where this answer was never written.
                    note_route(f"handover {source} -> {target} ({why}) returned "
                               f"{(bounced or {}).get('error') or (bounced or {}).get('redirect') or 'no NIC table'}; main's route")
                    turn.put_back(asked_with)
                    continue
                if why == LOGS_PASSWORD and "error" in issues.read_passwords(bounced):
                    # Not Operations' password table (an Operations without the password API answers the sentence some
                    # other way, or refuses it): main's answer, Logs', as if this route were not here. The answer is
                    # dropped, so the turn is put back and nothing of it is continued.
                    note_route(f"handover {source} -> {target} ({why}) returned "
                               f"{(bounced or {}).get('error') or (bounced or {}).get('redirect') or 'no password table'}; "
                               "main's route")
                    turn.put_back(asked_with)
                    starter.FROM.set(None)
                    continue
                if why in (opsown.TOPIC, opsown.PRECHECK) and opsown.unreachable(bounced):
                    # Operations could not be asked (no connection, a refused account): what answered before this route.
                    note_route(f"handover {source} -> {target} ({why}): {opsown.unreachable(bounced)}; the route without it")
                    turn.put_back(asked_with)
                    starter.FROM.set(None)
                    continue
                unread = vcenter_unread(why, source, request, bounced)
                if unread:
                    note_route(f"handover {source} -> {target} ({why}): {unread}; back to {source}")
                    unread_vcenter = (why, result, turn.books())
                    turn.put_back(asked_with)
                    starter.FROM.set(None)
                    continue
                if why == opsown.TOPIC and "logs_query" in mounted_tools and opsown.logs_chip(bounced):
                    # No disconnect alarm: the logs of that host and period are one tap away instead of a place to go and look.
                    # In place of Operations' last general chip, so the answer stays about its size.
                    result = as_result(dict(bounced, next=[opsown.logs_chip(bounced)] + list(bounced.get("next") or [])[:2]))
                if why == PNIC_LONGER and not ops_whole_period(bounced):
                    # Not Operations' answer to the period asked (a refusal, or a total of part of it): main's route.
                    note_route(f"handover {source} -> {target} ({why}) returned "
                               f"{(bounced or {}).get('error') or 'part of the period'}; main's route")
                    set_aside = (result, turn.books())
                    turn.put_back(asked_with)
                    continue
                if why == PNIC_LONGER:
                    from .incident import _chars
                    told = pnic_sum_line(bounced, _chars("OPS_MAX_RESPONSE_CHARS", "API_MAX_RESPONSE_CHARS"))
                    if told is not None:
                        note_route("physical nic drops, longer period: Operations' host sum, said so")
                        return as_result(told)
                    return result
                if why == OTHER_LOG_DOCS:
                    return self._other_log_docs(request, target, bounced, result, turn)
                if why == LOG_DISK and bounced is not None and not answered(bounced):
                    reason = str(bounced.get("error") or bounced.get("redirect") or "declined")
                    log.info("handover: %s -> %s (%s) returned %s; said so instead of passing it on", source, target, why, reason)
                    note_route(f"handover {source} -> {target} ({why}) returned {reason}; said so")
                    if bounced.get("error") and bounced.get("error") not in NO_DOCUMENT_ERRORS:
                        unread = log_disk_unread(request, target, reason)
                        if source == target and bounced.get("detail"):
                            # Called directly, main returned this payload itself, its detail included; the failure
                            # sentence stands (its redirect sent the model round, R528-2) but keeps the detail for
                            # whoever reads the payload (#659 G-11, #630). Not for the other tools: a detail can name
                            # a host or an account that the sentence was written not to carry.
                            unread["detail"] = f"{unread['detail']}: {str(bounced['detail'])[:DETAIL_KEPT]}"
                        return as_result(unread)
                    return self._other_log_line(request, target, as_result(log_disk_no_document(request, target, reason)))
                if why == LOG_DISK:
                    return self._other_log_line(request, target, result)
                if why == LOGS_DOCS and document_rank(bounced) is None:
                    # Not a document answer (vCenter's roadmap refusal, its "어떤 문제의 해결 방법인지" follow-up question): the
                    # documents had nothing to give, and Logs answers the sentence as on main. That answer was asked and dropped:
                    # the turn is put back, Logs' answer books it, and the next bare "나머지" is Logs'.
                    reason = (bounced or {}).get("error") or (bounced or {}).get("redirect") or (bounced or {}).get("source") or "no document"
                    note_route(f"handover {source} -> {target} ({why}) returned {reason}; back to {source}")
                    fell_back = True
                    turn.put_back(asked_with)
                    starter.FROM.set(None)      # the answer taken from `target` is dropped: its product names nothing now
                    break
                if why == LOGS_DOCS_CHIP and document_rank(bounced) is None:
                    # The documents chip, pressed, and the documents were not searched: the tool declined the sentence
                    # (vCenter's not_available_yet for a log word, a question back) or answered it with a value of the
                    # environment. Said as that -- "찾지 못했습니다" claimed a search that did not happen (review R782r3-3) --
                    # and not Logs' summary again: that was the answer the user already had (logsdocs.not_searched).
                    declined = str((bounced or {}).get("error") or (bounced or {}).get("redirect") or "")
                    note_route(f"handover {source} -> {target} ({why}) returned {declined or 'a value answer'}; said not searched")
                    # The value answer is not what the user gets: the turn is not that product's (QA of #1034 -- the next
                    # "나머지" went on with rows of a list the user was never shown, from every tool).
                    turn.put_back(asked_with)
                    return as_result(logsdocs.not_searched(logs_chip_core(request), target, declined,
                                                           logs_lines_chip(request)))
                if why == LOGS_DOCS:
                    return self._logs_lines_chip(request, target, result)
                if why in FALL_BACK_ON_REFUSAL and bounced is not None and (
                        not answered(bounced) or (why == AVI_SERVICE and not avi_checked(bounced))):
                    # The target declined (no_match, not_available_yet, a redirect, unverified_name):
                    # the tool the model chose answers with its own arguments, and post_route below
                    # sees that answer, not the target's refusal -- no back and forth (QA H2).
                    reason = bounced.get("error") or bounced.get("redirect") or "declined"
                    if why == AVI_SERVICE:
                        # Avi's refusal is no answer the user sees: "나머지 보여줘" after it must not go on with Avi's
                        # list but go where it went before the question (review R931-4 P2-1). No Turn.dropped: post_route
                        # never sends a rest to avi_query (R935-1 P3-1).
                        if turn is not None:
                            turn.last_product = product_before
                        # Not the tool the model chose but the route main took for the sentence (an incident analysis, a
                        # cause to logs_incident ...): asked again as if Avi were not here (review R931-3 P1-1).
                        rest = pre_route(source, request, args, turn.last_product, set(mounted_tools) - {"avi_query"},
                                         turn.last_kb)
                        note_route(f"handover {source} -> avi_query ({why}) returned {reason or 'no such service'}; "
                                   f"main's routes {[t for t, _w in rest] or 'none'}")
                        if rest:
                            routes.extend(rest)
                            continue
                    log.info("handover: %s -> %s (%s) returned %s; back to %s", source, target, why, reason, source)
                    note_route(f"handover {source} -> {target} ({why}) returned {reason}; back to {source}")
                    starter.FROM.set(None)      # the target declined: the tool the model chose answers, and it names its own
                    break
                return result

            alert = topic_alert(request) if source == "logs_incident" and not args.get("alert") else ""
            if alert:
                log.info("logs_incident: alert topic %r for %r", alert, request)
                note_route(f"alert topic {alert!r}")
                context = context.copy(message=CallToolRequestParams(
                    name=source, arguments={**args, "alert": alert}))
            try:
                result = await call_next(context)
            except Exception:  # noqa: BLE001 - with vCenter's failure in hand, that is the answer
                if unread_vcenter is None:
                    raise
                log.exception("%s failed too, after vCenter", source)
                result = None
            payload = result_payload(result) if result is not None else None
            if unread_vcenter is not None and not operations_knows(unread_vcenter[0], payload):
                note_route(f"{source} does not know it ({unread_vcenter[0]}): vCenter's failure stands")
                turn.put_back(unread_vcenter[2])
                starter.FROM.set("vcenter")
                return unread_vcenter[1]
            resumed = await self._resume_ops(context, call_next, source, request, payload, turn)
            if resumed is not None:
                payload = resumed
                result = as_result(payload)
            else:
                self._note_ops_next(turn, source, payload)
            present = await self._vks_presence(context, call_next, source, payload, request, _target_name(args))
            if present is not None:
                payload = present
                result = as_result(payload)
            route = post_route(payload, source, request, mounted_tools)
            said = turn.not_found
            if route and product_of(route[0]) == "vcenter" and said is not None and not args.get("name") \
                    and not said.names_before(request) and not said.chosen_in(request, "doc" in ledger.follow_groups()) \
                    and backends.vcenter_reads_rest(request):
                # The door above knows where a sentence goes before anyone is asked (_reaches_vcenter). "나머지만 보여줘" asked
                # of nsx_query goes to NSX first, and NSX, with nothing of its own to continue, names vcenter_query: vCenter
                # then went on with the list from before the chip (read) or the page not shown (off) -- the answer (나)
                # holds back, by the one road the door does not see (#1044 review). Held here, before vCenter is asked.
                note_route(f"the rest right after a not-found answer, handed on by {source}: nothing to continue")
                turn.last_product = None
                said.own = True                 # the record stays (_after_not_found)
                return as_result(said.rest_held(request))
            if route and dropped_rest(request, route[0], turn.dropped, nsx_reads_the_ledger(turn)):
                # Review R771r3-2: the product the rest would be sent to holds an answer the hand-over dropped on the last
                # question -- "VCF 9.1 문서 p.2974 · vSAN Support for Oracle RAC (이어서)" under the reason the user saw.
                note_route(f"rest of a dropped {turn.dropped} answer: not continued")
                return as_result(dict(DROPPED_REST))
            if (route and route[1] == "redirect" and source == "nsx_query" and paging_nothing(payload)
                    and any(group in ledger.follow_groups() for group in ledger.READ_GROUPS_NAMED)
                    and not doc_number_rest(request, turn.last_ref)):
                # QA of #1083 (r1 P2-1) and of #1091 (r2). "세그먼트 나머지 보여줘" asked of nsx_query, where NSX reads its
                # memory from the ledger and the ledger says this user has nothing of NSX's to go on with: NSX names
                # vcenter_query, and vCenter, which pages on any sentence with "나머지" in it, went on with its VM list --
                # "전체 188대 중 16~30번째" for a question about segments. Where NSX reads the ledger its "nothing" is what
                # this conversation saw, and it is the answer: no continuation NSX has nothing for is handed to vCenter.
                # Telling the ones that name something from the bare ones by their words (rest_names, #1083 r2 to #1091
                # r1) was read wrong four ways in turn -- a shape, a glued noun, a noun that begins as an asking verb
                # does, a name with a number on it ("print01") -- each a name read as "go on", each the VM list again; the
                # admin's call on #1091 r2: none is handed on. What that costs: the bare "나머지 보여줘" the model sends to
                # nsx_query right after vCenter's list (the 159 shape of #768 G-66) is "nothing" here too -- asked again of
                # vcenter_query it goes on. Only where NSX reads the ledger: without the read NSX's memory is the
                # process's and the hand-over is as on main. And only NSX's paging answer (paging_nothing): a question NSX
                # hands on whole ("라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?") is a redirect too, and goes on.
                # A document named by its number and nothing else ("KB 440685 나머지만 보여줘", doc_number_rest) is
                # handed on: the product it goes to knows which of its documents the user saw (vCenter's names_before).
                # After the cover (dropped_rest) since NSX's groups became the default (the admin's decision 3 on #1083):
                # where the cover still stands -- vCenter's dropped answer, or NSX's where NSX does not read the ledger --
                # its own sentence says why there is nothing to go on with; the guard answers the rest, the rest after
                # an NSX answer the gateway dropped too (#982 decision (나), nsx_reads_the_ledger).
                note_route(f"a continuation handed on by {source} to {route[0]} where NSX reads the ledger: nothing to continue")
                return as_result(nothing_here(payload))
            if route and held is not None and product_of(route[0]) != "vcenter":
                # "ks-vcs7 vSAN 상태": ks-vcs7's own vCenter said Operations answers it -- and Operations would answer
                # with VCF's vSAN (159, 2026-11-17). The refusal is the answer, said for the product vCenter named.
                note_route(f"legacy {held.target.domain.key}: {source} handed it to {route[0]}; refused, vCenter only")
                return as_result(targets_mod.legacy_reply(
                    targets_mod.legacy_named(targets_mod.configured(), request, _target_name(args)) or [held.target],
                    source, handed_to=route[0], request=request))
            if not route:
                peer = await self._other_documents(context, call_next, source, args, request, payload, turn)
                if peer is not None:
                    source, payload = peer
                    result = as_result(payload)
                if answered(payload):
                    turn.last_product = product_of(source)
                changed = self._remember(turn, payload)
                steered = steer_next_turn(payload, document_cap(source))
                merged = await self._with_nsx(context, call_next, source, result, payload)
                if merged is not None:
                    return merged
                drawn = self._with_charts(payload, source, request)
                # A resumed answer's `result` was built before _with_charts took its "_rest_gantt" out (independent review R728b-2:
                # with no row left to draw, the key went to the model).
                result = as_result(payload) if steered or changed or drawn or resumed is not None else result
                if source == "logs_query" == context.message.name and not fell_back:
                    return self._logs_document_chip(request, result)
                return result
            try:
                # post_route never names the VM probe, but a None from _forward must not become
                # an empty answer: the chosen tool's refusal is then the reply.
                moved = await self._forward(context, call_next, source, route[0], vmk_mtu_args(payload, args), route[1])
                return moved if moved is not None else result
            except Exception as exc:  # noqa: BLE001 - the original refusal beats a crash
                log.exception("handover to %s failed; returning %s's reply", route[0], source)
                note_route(f"handover {source} -> {route[0]} (failed: {type(exc).__name__})")
                return result

    return OwnerHandover()
