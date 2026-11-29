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
import contextvars
import copy
import json
import os
import logging
import re
import time
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from .backends import (logs_kb_patterns, logs_object_name, logs_searched_phrases, ops_alert_topics, ops_capacity_words,
                       ops_detail_topics, vcenter_asks_space_users)
from . import backends, charts, colourkind, incident, infra, infraline, infratypo, issues, ledger, logdiskother, logsdocs, starter, statefine
from . import vccolour, vkspresence
from . import fleet as fleet_mod
from . import targets as targets_mod
from .vmtopo import complete as complete_vm_topology, is_vm_topology, segments_of, wire_len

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


def bare_continuation(request: str, product: str, listed: Optional[str] = None, ops_alerts: bool = False) -> str:
    """The bare continuation in "<list noun> 나머지 보여줘" when the noun names the list `listed` (the last question that
    was not a continuation) asked for of `product`; else "". `ops_alerts`: Operations' last alert answer promised more."""
    if asks_for_rest(request):
        return ""
    for lead in _NOUN_LEAD:
        m = lead.match(request or "")
        if not m or not asks_for_rest(m.group(2)):
            continue
        words = m.group(1).split()
        words[-1] = _NOUN_PARTICLE.sub("", words[-1])
        if all(_names_the_last_list(w, product, listed, ops_alerts) for w in words):
            # The words every product pages on, not the user's: vCenter reads "다음"/"next"/"more" only in some shapes and
            # Operations not "continue" at all, so "VM next" without its noun came back as no_match (review R760r3-1). A tail
            # with a number ("다음 10줄 보여줘", "나머지 15개") says how much, and goes as said.
            tail = m.group(2).strip()
            return tail if re.search(r"\d", tail) else "나머지 보여줘"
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


def steer_next_turn(payload: Optional[Dict[str, Any]]) -> bool:
    """Add NEXT_TURN to a document answer's note; True when the payload changed."""
    if not isinstance(payload, dict) or payload.get("source") != "kb" or NEXT_TURN in str(payload.get("note", "")):
        return False
    note = str(payload.get("note") or "").rstrip()
    payload["note"] = f"{note} {NEXT_TURN}" if note else NEXT_TURN
    return True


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


def dropped_rest(request: str, target: str, dropped: Optional[str]) -> bool:
    """Whether "나머지 보여줘", handed on to `target`, would continue the answer the hand-over asked of that product and dropped
    on an earlier question (Turn.dropped, review R771r3-2). Only "나머지" and only that product: any other question goes on.
    Turn.dropped is cleared only where it is written -- a question the chosen tool answered with no hand-over, where the
    other documents are weighed again (_other_documents) -- so a question handed to another tool before or after its answer
    (pre_route, post_route) or answered by a gateway merge leaves it, and the "나머지" after it is stopped too: always a page
    the user never saw (review R771r5-2). A question answered with no hand-over in between clears it, and a later "나머지"
    can still reach the dropped page -- the limit main's weak-document swap (G-01) has too (R771r4-1)."""
    return bool(dropped) and asks_for_rest(request) and product_of(target) == dropped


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
    fleet router's `target` (a copy's answer -- _discarded_page_kept's copy_answer and seen_doc, infraline's line,
    starter's chips, logdiskother's chips, the flow log all read it; dropped, a legacy copy's "nothing" counted as the
    mounted vCenter's and shut the "해결 방법" door of the page set aside, review R812-1), and the keys the products and
    the router put in `used` (the router's vm_check, read by infraline), under the gateway's own `source`."""
    if not tool or redirected_to(payload) != tool:
        return None
    payload = payload or {}
    said = payload.get("suggested_reply")
    used = payload.get("used") if isinstance(payload.get("used"), dict) else {}
    out = dict(DROPPED_REST, used=dict(used, source=DROPPED_REST["used"]["source"], redirect_to=tool))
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


def _kb_route(entry: Optional[Dict[str, Any]], mounted_tools: Set[str]) -> List[Tuple[str, str]]:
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


def asks_datastore_usage_now(request: str) -> bool:
    """The datastores' used % as vCenter's list computes it now: a line ("80% 이상") or an order."""
    text = request or ""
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
FALL_BACK_ON_REFUSAL = (DATASTORE_SPACE, CAPACITY, KB_SYMPTOM, ALERT_SETUP, EOS_OTHERS, LOGS_DOC_REF)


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
# A VM's packet drops asked of another tool (#418): Operations reads the rx/tx drop counters.
PACKET_DROP = "packet drop counters"
# A host's physical NICs' drops with no period or one of an hour at most (#768 G-62): vCenter's physical NIC table.
PNIC_NOW = "physical nic drops, last hour"
# The same sentence over a longer period Operations reads the same (#768 G-62, R786-2): Operations' host drop counters,
# with one line saying they are the host's sum and not one vmnic's (pnic_sum_line, R786-7).
PNIC_LONGER = "physical nic drops, longer period"
VKS_CERTS = "vks certificates"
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
_DROP_NAME = (KB_HOWTO, LOGS_DOCS, LOGS_WHERE, LOGS_DOCS_CHIP, LOGS_DOC_REF, KB_SYMPTOM, PAGING_UNNAMED, DATASTORE_SPACE, VM_PAIR, LOG_DISK, ALERT_SETUP, EOS_OTHERS, OTHER_LOG_DOCS)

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
    bare = _without_names(text, name)
    if _TOPOLOGY_NOT.search(bare) or _VM_NOT.search(bare):
        return ""
    # `exclude` False: the sentence came to vcenter_query, where the check is a cheap name lookup
    # and vCenter decides -- a VM may well be called "ks-vc01" or "app01.corp.local" (QA2 on #43).
    if exclude and _NOT_VM_NAME.search(name) and not known_vm(name):
        return ""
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


# The rungs of pre_route. Each takes the same arguments -- (source, request, args, last_product,
# mounted_tools, last_kb, target_name, named), see _Call -- and answers one of three ways:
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


def _alarm_symptom(source: str, request: str) -> bool:
    """An alarm NAME told as a symptom, asked of a tool that is not the documents' (#393): read by two rungs --
    the alert-list rung must not take "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" asked of logs_query as a list, and the
    KB how-to rung sends it to the product's documents (KB_SYMPTOM). One definition, in the product."""
    return bool(source in ("ops_query", "logs_incident", "logs_query") and _ALERT_ANY.search(request)
                and backends.vcenter_alert_symptom(request))


def _paging(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A continuation answers alone: the paging route is the whole answer, and a bare "나머지 보여줘" has
    none of the words the rungs below look for (pinned by test_a_paging_sentence_routes_alone, 11-09)."""
    if asks_for_rest(request):
        if named:
            # Sent to the product that answered last -- with nothing answered yet, the product of the
            # tool asked ("esx08 다음 10줄" asked of logs_query pages Logs' view, QA L1) -- without the name.
            product = last_product or product_of(source)
            target = f"{product}_query"
            if target in mounted_tools or (target == "logs_query" and logs_mounted(mounted_tools)):
                return [(target, PAGING_UNNAMED)]
        # "나머지 보여줘" goes to the product that answered last. `name` only: an object_name whose
        # target is not mounted still pages here (the shape before the two blocks were one).
        if not args.get("name") and last_product:
            target = f"{last_product}_query"
            if last_product != product_of(source) and target in mounted_tools:
                return [(target, "paging")]
    return None


def _solution(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"해결 방법" about the answer before it goes to the product that gave that answer -- what the products' hand-off
    records did before the gateway turned them off for its own products (backends.product_handoff_env, #669).
    vCenter and NSX only: they keep the last question to find its remedy; a Logs answer's follow-up is _kb_followup's."""
    if args.get("name") or last_product not in ("vcenter", "nsx") or last_product == product_of(source):
        return None
    target = f"{last_product}_query"
    if target in mounted_tools and backends.asks_for_solution(request):
        return [(target, "follow-up")]
    return None


def _vm_pair(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐" (159, 2026-11-10, #417): asked of vcenter_query
    the answer was one VM's alarms and a menu of policy names; asked of logs_incident, that VM's logs. NSX's own
    route (dfw_between, the rules that cover both VMs) is the first layer of the connectivity check
    (docs/CONNECTIVITY-20261109.md, L2), so the sentence goes there from any other tool. NSX decides what
    the sentence is (backends.nsx_asks_vm_pair = routes.match_route, one definition); a cause analysis of ONE
    named object does not match it and keeps the incident route below."""
    if source != "nsx_query" and "nsx_query" in mounted_tools and backends.nsx_asks_vm_pair(request):
        return [("nsx_query", VM_PAIR)]
    return None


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


def _packet_drop(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A packet-drop sentence: a host's physical NICs over the last hour are vCenter's, anything else Operations'.

    #418 (159, 2026-11-10): "sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐." went to nsx_query twice and came back as
    "확인할 수 없습니다"; Operations' netdrop reads the VM's rx/tx drops in one call. #768 G-62 (admin decision 11-21):
    the same host NIC question split on its words -- "esx10 NIC 패킷 드롭" to Operations' 24 hours, "esx10 vmnic 드롭"
    to vCenter's last hour. Now a host's physical NIC with no period or one of an hour at most goes to vCenter's table
    (PNIC_NOW, a name that is not esx-shaped checked to be a host first -- see _pnic_host -- and only its NIC table
    taken), a longer period Operations reads the same with one name to Operations, even with a vmnic word; anything
    else, a trend among them, keeps main's route (_host_nic_window). A VM word keeps #418's route."""
    if "ops_query" not in mounted_tools or not backends.ops_asks_packet_drop(request):
        return None
    window = _host_nic_window(request, target_name, args, mounted_tools)
    main = None if source.startswith("ops_") else _ops_packet_drop(request, target_name)
    if window == "now" and "vcenter_query" in mounted_tools:
        if source == "vcenter_query" and main is None:
            return None             # vCenter's table already answers it, as on main
        # What main would do comes after: the route taken when the name is not a host or vCenter does not answer.
        rest = main if main is not None else _rungs_after(_packet_drop, source, request, args, last_product,
                                                          mounted_tools, last_kb, target_name, named)
        return [("vcenter_query", PNIC_NOW)] + list(rest)
    if window == "longer" and not source.startswith("ops_"):
        # What main would do comes after: the route taken when Operations does not answer the whole period (see
        # ops_whole_period) -- rarely, since _host_nic_window asked Operations' own reader first.
        rest = main if main is not None else _rungs_after(_packet_drop, source, request, args, last_product,
                                                          mounted_tools, last_kb, target_name, named)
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


def _rungs_after(rung, *call) -> Route:
    """What pre_route answers when `rung` and every rung before it have nothing to say."""
    for later in _RUNGS[_RUNGS.index(rung) + 1:]:
        found = later(*call)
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


def _vks_certs(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"VKS 인증서 만료일 조회해줘" (2026-11-12, admin request): asked of ops_query it came back as the VCF Fleet
    certificate list -- other certificates -- and vcenter_query handed every VKS sentence to Operations. vCenter now
    reads the Supervisor's API certificate and every VKS control plane's (vks_certs.py) and decides the sentence
    itself (backends.vcenter_asks_vks_certs: no how-to, symptom, log, alert or other product's certificate), so a
    replace how-to still reaches the documents and "VKS 인증서 오류 로그" the logs. Early: "VKS 인증서 문제 있는지
    확인해줘" is no incident and no issue list. A name travels with it (a VKS cluster narrows the table)."""
    if source.startswith("vcenter_") or "vcenter_query" not in mounted_tools or not backends.vcenter_asks_vks_certs(request):
        return None
    return [("vcenter_query", VKS_CERTS)]


def _kb_followup(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A fix question about what the logs answer just found goes to the KB that answer named, from
    whichever tool the model picked (159 showcase F3, 2026-10-22); the same KB when the sentence
    names the pattern, whatever came before it (another chat's answer may sit in between: the
    memory is shared)."""
    got = (_kb_route(kb_followup(request, last_kb), mounted_tools) if last_kb else []) \
        or _kb_route(kb_by_pattern(request), mounted_tools)
    if got:
        return got
    return None


def _alert_detail(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """An alert-topic question the model sent to logs_incident/logs_query goes to Operations' alert
    detail, the sentence unchanged (159, 2026-10-22)."""
    if (source in ("logs_incident", "logs_query") and "ops_query" in mounted_tools
            and asks_ops_alert_detail(request)):
        return [("ops_query", "alert detail")]
    return None


def _alert_list(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """An alert LIST question the model sent to logs_query answered as the last 24 hours' log summary (#234, 159 11-03
    16:30: "활성 알림 보여줘", "esx08 알림 현황"). Operations' alerts, with A's four boundaries (11-04): a vCenter alarm word
    keeps vCenter's own route (the next rung), a log word keeps the log search, logs_incident (alert + logs = a cause) is
    untouched, and a how-to or cause is not a list."""
    if (source == "logs_query" and "ops_query" in mounted_tools and _ALERT_WORD.search(request)
            and not asks_for_log_lines(request) and not _vc_alarm_word(request)
            and not _NSX_WORD.search(request) and not is_how_to(request) and not _CAUSE.search(request)
            and not _alarm_symptom(source, request)                 # "<alarm name> 이 떠" is the document's (#393)
            and not charts.kind_of(request)):                        # "진행 중 알림 간트 차트로" is the chart route's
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


def _kb_howto(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A fix/procedure question goes to the documents, without the name (rehearsal 2026-10-22): a host
    in `name` turns vcenter_query into that host's state, and logs_*/ops_query have no KB to answer
    from. NSX's procedures are in nsx_query's documents. Not with a cause word: "esx08 장애 원인과
    해결 방법" lost logs_incident's cause analysis to a KB search (QA M2).
    A host's connection problem reaches here from ANY other tool, nsx_query included, and in a
    shape asks_kb_resolution does not count ("...인데 어떻게 하지"). The subject is the product's
    own definition, so a sentence naming NSX lands on nsx_query's documents above, not here.
    Not a self-handover from an unnamed vcenter_query -- it answers that itself (#190). With a name
    it still comes here, like the 해결 방법 shape below, so the name is dropped and the KB path runs."""
    host_help = (asks_host_connection_help(request, target_name)
                 and (source != "vcenter_query" or named))
    # "TRUSTED_ROOTS 인증서 만료 alarm 이 떠", "Operations 에 NSX password expired 경고가 계속 떠" (#393, 159 journal
    # 2026-11-09): the model sent an alarm NAME told as a symptom to ops_query, as the instructions say alerts are
    # Operations', and the Fleet certificate / password tables came back as the answer -- a state, for a sentence
    # that asked what the alarm is (KB 326288 / 448813 say; the second even says the alert is a false positive).
    # The product's ladder decides (backends.vcenter_alert_symptom = vcenter_mcp.kb.alert_symptom, A's rung 5',
    # one definition), and only with an alert word, so "ESXi NTP 시간이 안 맞아" asked of ops_query keeps its route. A
    # record word ("지금 떠 있어?", "몇 건") is not a symptom there, so alert lists and counts stay Operations'.
    alarm_symptom = _alarm_symptom(source, request)
    # "알림 설정 방법" asked of logs_query was answered with the last 24 hours' log summary (#659 G-07, #372 4): an alert word
    # keeps a sentence out of asks_kb_resolution (an alert's FIX is Operations'), and no other rung took it. How to set
    # alerts up is a procedure in the documents -- Operations itself answers it "확인할 곳: vCenter MCP (문서 검색)", and
    # vCenter with the KB loaded opens "Configure Mail Server" / "Setup Syslog Configuration". Only the shape that says
    # it: a how-to whose alert word is followed by its settings. logs_incident keeps its alert-detail path as on main, and
    # Operations' own how-to subjects (NTP, certificates, passwords -- _OPS_OWN_HOWTO) stay where the plain how-to rung leaves them.
    if (source == "logs_query" and is_how_to(request) and _sets_alerts_up(request)
            and not asks_for_log_lines(request) and not _CAUSE.search(request) and not _OPS_OWN_HOWTO.search(request)):
        docs = "nsx_query" if _NSX_WORD.search(request) or _NSX_ONLY.search(request) else "vcenter_query"
        if docs in mounted_tools:
            return [(docs, ALERT_SETUP)]
    # "ESXi 호스트가 예고 없이 재부팅됐어 원인 찾는 법" asked of logs_incident went to ops_query four times in a row,
    # no_match each time (159 journal, 2026-11-09): a HOW TO FIND the cause is a procedure, not a cause analysis of
    # one object (which needs a name: "esx08 장애 원인과 해결 방법", QA M2). Only the "원인 … 찾는/파악하는 법" shape,
    # unnamed, passes the cause gate below.
    cause_howto = (bool(_CAUSE_HOWTO.search(request)) and not named
                   and not _CAUSE_HOWTO_NOT.search(request) and not sentence_names(request))
    if (asks_kb_resolution(request) or host_help or alarm_symptom) and (not _CAUSE.search(request) or cause_howto):
        # NSX-only subjects (transport nodes, service definitions...) have their KB at nsx_query (A's L1 on #130).
        docs = "nsx_query" if _NSX_WORD.search(request) or _NSX_ONLY.search(request) else "vcenter_query"
        host_conn = docs == "vcenter_query" and host_help
        if docs in mounted_tools and (
                (source == docs == "vcenter_query" and named)
                or host_conn
                or (cause_howto and source != docs)
                or ((source.startswith("logs_")
                     or (source == "ops_query" and _VSPHERE_FIX.search(request)
                         and not _OPS_SUBJECT.search(request)))
                    and not _OPS_OWN_HOWTO.search(request))):
            return [(docs, KB_HOWTO)]
        # The alarm-name symptom alone (no fix word): its own reason, so a refusal from the documents falls back
        # to the alert answer the model asked for (FALL_BACK_ON_REFUSAL) instead of standing as the reply.
        if alarm_symptom and docs in mounted_tools and source != docs:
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


def _logs_docs_chip(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The documents chip pressed (logsdocs.CHIP), before _kb_howto: the chip's own route, so its answer is the documents'
    page or "찾지 못했습니다" whichever rung would read its words -- _kb_howto's KB_HOWTO passed vCenter's not_available_yet
    to "how to find failed logins 문서에서 찾아줘". Below Operations' alert rungs (a chip never carries an alert word)."""
    if source in ("logs_query", "vcenter_query") and logsdocs.chip_core(request) is not None:
        return _logs_docs(source, request, args, last_product, mounted_tools, last_kb, target_name, named)
    return None


# What a chip of a document answer carries: the article or the page it opens ("KB 312194 요약해줘", "VCF 9.1 문서 p.5682 요약해줘",
# "Use Log Assist … (p.5346) 보여줘", "KB 312194 · Cause"), or bare "관련 문서".
_DOC_REF = re.compile(r"(?<![\w./{}-])kb\s*\d{4,}(?![\w.-])|(?<![\w.])p\.\s*\d{1,5}(?![\w.])", re.I)
_RELATED_DOCS = re.compile(r"^\s*관련\s*(?:된\s*)?문서(?:는|도|가)?$|^\s*related\s+(?:docs?|documents?|articles?)$", re.I)


def _logs_doc_ref(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A chip of the document answer logs_query just handed out, asked of logs_query again (review R782r3-4): with this
    route vCenter's and NSX's pages are answers of a logs_query call, and a model that pressed "KB 326327 요약해줘" with the
    tool it had just used got Logs' 24-hour summary. Only when a document product gave the last answer, and only what names
    a page or an article (or bare "관련 문서"); with 로그 or a named object in it ("esx08 로그에 나온 KB 318050", "KB 318050 관련
    로그 보여줘") it may ask for this environment's lines and stays Logs' -- as does everything when the product declines
    (FALL_BACK_ON_REFUSAL). Below _kb_followup, which opens the KB a Logs answer named."""
    if source != "logs_query" or last_product not in ("vcenter", "nsx") or not logsdocs.enabled():
        return None
    docs = f"{last_product}_query"
    if docs not in mounted_tools or _DOC_IN_LINES.search(request) or "로그" in request or object_name(request):
        return None
    if _DOC_REF.search(request) or _RELATED_DOCS.search(_asking_words_off((request or "").strip())):
        return [(docs, LOGS_DOC_REF)]
    return None


def _logs_docs(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A clear procedure asked of logs_query, or the documents chip pressed, goes to the documents (logs_document_shape,
    #766 L-14): NSX's subjects to nsx_query, the rest to vcenter_query, whose bundle also carries the VCF Operations for
    Logs pages. The name is dropped, as for any how-to (LOGS_DOCS and LOGS_DOCS_CHIP in _DROP_NAME). The chip asked of
    vcenter_query asks vcenter_query itself, so a `name` the model lifted does not turn it into that object's state.
    Every other sentence is left to the rungs below and to Logs (the line and chip are added after Logs answers)."""
    if source not in ("logs_query", "vcenter_query", "nsx_query"):
        return None
    shape = logs_document_shape(request)
    if source != "logs_query":
        if shape == logsdocs.CHIP and source == "vcenter_query":
            # Asked of the documents' own tool: asked again by its core -- vCenter reads "<…> 방법 문서에서 찾아줘" as a bare
            # follow-up ("어떤 문제의 해결 방법인지", no_previous_question) and redirects "<…> 로그 어떻게 봐" to Logs, whose
            # summary the user already had; the core alone is its document search (LOGS_DOCS_CHIP in _forward).
            return [(source, LOGS_DOCS_CHIP)]
        lines = logsdocs.lines_core(request)
        if (lines is not None and "logs_query" in mounted_tools and _LOG_WORD.search(lines)
                and logs_document_shape(lines) in (logsdocs.DOCUMENTS, logsdocs.COMPONENT, logsdocs.AMBIGUOUS)):
            # The chip back to the lines, asked of the documents' tool (vCenter's or NSX's -- NSX answered it with the same
            # page again, R782r3-4): a how-to about logs, as every sentence the chip is offered under is. Not any procedure:
            # "VM 생성 방법 로그에서 찾아줘" has no log in it and is vCenter's KB as on main (R782r3-6).
            return [("logs_query", LOGS_LINES_CHIP)]
        return None
    if shape not in (logsdocs.DOCUMENTS, logsdocs.COMPONENT, logsdocs.CHIP):
        return None
    docs = "nsx_query" if _NSX_WORD.search(request) or _NSX_ONLY.search(request) else "vcenter_query"
    if shape == logsdocs.COMPONENT:
        # Only when the middleware asks on behalf of the marked call (_log_component_named says why), and only vCenter:
        # kb/nsx has no operations note, so an NSX word's where sentence has no rows to be answered with and stays Logs'.
        named = _log_component_named.get() and docs == "vcenter_query" and docs in mounted_tools
        return [(docs, LOGS_WHERE)] if named else None
    if docs not in mounted_tools:
        if shape == logsdocs.DOCUMENTS or "vcenter_query" not in mounted_tools:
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


def _chart_followup(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"진행 중 알림 간트 차트로 그려줘", "로그 패턴 원형 그래프로 그려줘": the chips a table answer left when
    its charts did not fit the cap (charts.py). The chart is drawn from the base question's answer."""
    if charts.enabled() and charts.kind_of(request) and charts.base_question(request, mounted_tools):
        return [(charts.ROUTE, "chart follow-up")]
    return None


def _chart_bare(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A bare "원형 차트로 보여줘" with a chart of that kind drawn in the last 15 minutes: that chart (11-02)."""
    if (charts.enabled() and charts.bare_chart_ask(request)
            and charts.recent_any(charts.kind_of(request)) is not None):
        return [(charts.ROUTE, "chart follow-up")]
    return None


def _slowdown(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"<vm> 어제 15시부터 느려졌어", "언제부터 느려졌는지 모르겠어", "다음 변화점 보여줘": Operations'
    slowdown answer, the sentence unchanged (slowdown.py / slowchart.py), from whichever tool."""
    if (source in QUERY_TOOLS or source.startswith("logs_") or source.startswith("ops_")) \
            and slowdown_route(source, request, args, mounted_tools):
        return [("ops_query", "slowdown")]
    return None


def _incident(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A cause question about one object: vCenter's state and alarms, Operations' alerts and the logs
    in one answer (incident.py), whichever tool the model picked -- before the logs rungs below,
    which would send it to logs_incident alone."""
    if incident_target(source, request, args, mounted_tools):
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


def _vcenter_colour(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"왜 vc가 레드야": the vCenter by the word, no object named -- Operations' colour basis for the mounted vCenter and
    vCenter's triggered alarms side by side (vccolour.py, demo 11-19). Operations alone answered no_match."""
    if source == "nsx_query" or "ops_query" not in mounted_tools or "vcenter_query" not in mounted_tools:
        return None
    if vccolour.asks(request, target_name.strip(), bool(sentence_names(request or ""))):
        return [(vccolour.ROUTE, "vcenter colour")]
    return None


def _health_colour(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The health colour of a named object: Operations' alerts on it (see asks_health_colour)."""
    if asks_health_colour(source, request, args, mounted_tools, last_product):
        return [("ops_query", "health colour")]
    return None


def _issues(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The fleet's main issues with no object named: Operations' ACTIVE alerts, the week's log patterns
    and vCenter's alarms in one answer (issues.py). BRCM_ISSUES=off leaves the sentence where it was."""
    if issues.enabled() and asks_for_issues(source, request, args, mounted_tools):
        return [(issues.ROUTE, "issues summary")]
    if issues_pick(source, request, args, mounted_tools) is not None:
        return [(issues.ROUTE, "issues summary of one infrastructure")]
    return None


def _infra(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"VMware 인프라 현황 보여줘", "7버전 환경 보여줘", "VCF 인프라 항목별 현황", "ks-vcs7 인프라 현황 보여줘":
    the list of the registered infrastructures (two or more), those of one kind, or one of them item by
    item (infra.py, 2026-11-14). From the query tools (not nsx_query) with vcenter_query mounted; a named
    object refuses unless it is an infrastructure -- the one the sentence names, or the one a plain
    "인프라 현황 보여줘" is about. "VMware 인프라 현황" with one infrastructure registered stays Operations' fleet
    picture; plain "VCF 인프라 현황" is the VCF infrastructure's answer under that picture since 11-17 (infra.FLEET).
    BRCM_INFRA=off leaves the sentence where it was."""
    if infra.enabled() and source in ("vcenter_query", "ops_query") and "vcenter_query" in mounted_tools:
        scope = infra.asks_for_infra(request, target_name)
        if scope == infra.FLEET:
            # "VCF 인프라 현황": Operations' own answer until 11-17. When no vCenter answers, the merge gives the
            # sentence back (infra.Unanswered) and it goes where it went on main -- the routes the later rungs give.
            after = _RUNGS[_RUNGS.index(_infra) + 1:]
            rest = next((found for found in (rung(source, request, args, last_product, mounted_tools, last_kb,
                                                  target_name, named) for rung in after) if found is not None), [])
            return [(infra.ROUTE, f"infra overview ({scope})")] + list(rest)
        if scope:
            return [(infra.ROUTE, f"infra overview ({scope})")]
    return None


def _capacity(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"클러스터별 남은 용량 얼마나 돼?", "ks-mgmt-cl01 에 VM 몇 대 더 올릴 수 있어?" asked of vcenter_query
    came back as the cluster list / 15 VMs (A's M2 on #150): Operations' capacity answer (headroom,
    runway, VMs more), the sentence unchanged. Not with a datastore word: the datastore list and its
    free space are vCenter's (asks_datastore_space_list below)."""
    if not source.startswith("ops_") and "ops_query" in mounted_tools and asks_ops_capacity(request):
        return [("ops_query", CAPACITY)]
    return None


def _cluster_list(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"클러스터 목록/현황/조회" asked of Operations (demo rehearsal, 2026-10-30): vCenter's clusters sweep
    (hosts, VMs, CPU, memory, DRS, HA, status; #142). A capacity, usage, trend or vSAN question stays."""
    if (source.startswith("ops_") and "vcenter_query" in mounted_tools and not named
            and re.search(r"클러스터\s*(?:목록|현황|조회|리스트|정보|전체)", request)
            and not re.search(r"용량|사용률|사용량|추이|예측|남은|여유|runway|vsan|k8s|kubernetes|vks|supervisor|알림|알람|구성도|토폴로지|관계",
                              request, re.I)
            # "NSX edge 클러스터 현황" is the edge clusters, NSX's (A's review of #111); the next rung takes it.
            and not _NSX_WORD.search(request)):
        return [("vcenter_query", "cluster list")]
    return None


def _nsx_fault(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"NSX 에 오류 난 거 있어?" asked of vcenter_query opened a KB (159, 2026-10-30): an NSX fault question
    with no how-to is NSX's alarm list."""
    if (source in ("ops_query", "vcenter_query") and "nsx_query" in mounted_tools and not named
            and re.search(r"(?<![a-z])nsx(?![a-z])", request, re.I)
            # "NSX 현황", "NSX edge 클러스터 현황" asked of Operations or vCenter (A's M1 on #174, review of #111):
            # NSX's one-answer overview (#174), not Operations' objects or vCenter's cluster list.
            and re.search(r"에러|오류|장애|문제|이상|알람|경보|error|alarm|현황|overview", request, re.I)
            # A cause question is a document's or an incident's -- except the one NSX answers from its alarm table, each
            # alarm with its own cause: "NSX 알람 원인 알려줘" (#652 admin QA, R652-1). The product decides which sentences
            # those are (nsx_asks_alarm_cause): an alarm, a node or a document named is not one, and stays.
            and not is_how_to(request)
            and (not _CAUSE.search(request) or backends.nsx_asks_alarm_cause(request))):
        return [("nsx_query", "nsx subject")]
    return None


# How NSX Manager's backup is set up and how it stands: on or off, the schedule, the file server (#449).
# Operations answers "NSX Manager 마지막 백업 시각" from its own backup records and, asked for the period or the
# setting, said "not available, look in the NSX console" (159, 2026-11-10); NSX's /cluster/backups/overview has it.
# What moves from Operations or vCenter is the setting itself. The route also answers "NSX 마지막 백업 시각" and "백업 상태" when
# NSX is asked; asked of Operations those are its own backup records (159, 11-10), so the sentence stays there.
_NSX_BACKUP_SETTING = re.compile(r"주기|스케줄|스케쥴|일정|설정|구성|여부|서버|켜져|켜졌|꺼져|활성|schedule|interval|enabled", re.I)


def _nsx_backup(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"NSX Manager 백업 주기/설정 여부" asked of Operations or vCenter is NSX's own backup configuration.
    The route's own words and exclusions decide whether NSX answers it (`nsx_asks_backup_setting`: a how-to, a restore, a
    failure, another product's backup are not); the setting words decide whether it is moved."""
    if (source in ("ops_query", "vcenter_query") and "nsx_query" in mounted_tools and not named
            and _NSX_BACKUP_SETTING.search(request) and backends.nsx_asks_backup_setting(request)):
        return [("nsx_query", "nsx backup")]
    return None


def _nsx_only(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """An NSX-only subject asked of another product's query tool goes to NSX, the sentence unchanged.
    A how-to too: vCenter's bundle has no NSX KB, so "전송 노드 Unknown 해결 방법" answered KB 318642
    there (A's review of #130, L1); nsx_query searches its own documents."""
    if (source in ("ops_query", "vcenter_query") and "nsx_query" in mounted_tools
            and not named and _NSX_ONLY.search(request)):
        return [("nsx_query", "nsx subject")]
    return None


def _segment_vms(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"seg-test 와 연결된 VM 보여줘" asked of nsx_query came back no_match ("NSX 서버가 답하는 항목에 없습니다"):
    the VMs on a segment are vCenter's, from the port group of the same name (159, 2026-11-05)."""
    if (source in ("nsx_query", "ops_query") and "vcenter_query" in mounted_tools
            and asks_segment_vms(request)):
        return [("vcenter_query", "segment vms")]
    return None


def _login_events_stay(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """Login failures and lockouts, once the model has sent them to vcenter_query, stay there: _LOGIN_FAIL took
    "bxadm@sample.local 로그인 실패 이력" for log lines and moved it to Logs, so no path reached vCenter's
    event sweep (vim_client login_failures) at all (A's H1 on #165, reproduced on 159 with Logs mounted).
    Not changed: sentences asked of ops_query/nsx_query (Logs answers them from the lines, #165's table),
    a log word, a host ("esx09 로그인 실패": hostd's lines carry SSH and DCUI logins the events lack) and the
    log-search verbs of the showcase ("최근 10분 vCenter 에서 로그인 실패한 기록 찾아줘" is Logs')."""
    if (source == "vcenter_query" and logs_mounted(mounted_tools) and not is_how_to(request)
            and not _SWEEP_VC_NOT.search(request) and not _LOGIN_LOG_WORD.search(request)
            and backends.vcenter_sweep_key(request) == "login_failures"):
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


def _log_disk(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A full log partition ("/storage/log 가 꽉 찼어") goes to the product's documents from any tool, vcenter_query itself
    included: there its "로그·이벤트" topic refused the bare symptom before the document check ran (#513 -- A's part
    is that check), and from logs_query it was read as a search of every host's lines. NSX's own partitions go to
    nsx_query's documents. A sentence with an alert word is never the symptom (log_store_space) and passes through to the
    alert rungs below. Above _kb_howto and with no "stay" for a fix question: "/storage/log 정리 방법" needs the same
    rewording and the same end as the symptom (log_disk_question, log_disk_no_document) -- left to the plain how-to route
    it ended in a refusal that sent the model in a circle (R528-2). The name is dropped (LOG_DISK in _DROP_NAME).
    Only the tools a question is asked of: `request` is also an argument of logs_correlate and ops_get_metric, whose
    calls are not sentences to re-route (R528-6)."""
    if source not in QUERY_TOOLS + ("logs_query", "logs_incident") or not asks_log_disk(request):
        return None
    docs = "nsx_query" if _NSX_WORD.search(request) or _NSX_ONLY.search(request) else "vcenter_query"
    if docs not in mounted_tools:
        return None
    return [(docs, LOG_DISK)]


def _other_log_docs(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"VCF Operations 로그 파티션 정리 문서 찾아줘" -- the chip under another product's full log partition (#768 G-51): the
    documents searched by that product's name, its page or "찾지 못했습니다" (logdiskother). Above _log_disk, which would
    open the vCenter appliance's /storage/log article for these words again, as if it were the product's."""
    if source not in QUERY_TOOLS + ("logs_query", "logs_incident") or "vcenter_query" not in mounted_tools:
        return None
    if logdiskother.chip_pressed(request) is None:
        return None
    return [("vcenter_query", OTHER_LOG_DOCS)]


def _logs(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The logs routes: an alert plus its logs (logs_incident, with logs_query second), log lines, a
    network change asked about after the fact, a cause with a target. Logs first: "어젯밤 유지보수 모드
    사전 점검 실패 원인" is a question about what happened, not a new check (full review 2026-10-15)."""
    routed = source in QUERY_TOOLS
    logs: List[Tuple[str, str]] = []
    if routed and logs_mounted(mounted_tools):
        # An alert plus its logs is logs_incident's question, whichever
        # query tool the model picked.
        if asks_for_alert_logs(request):
            logs.append(("logs_incident", "alert+logs"))
        if asks_for_log_search(request):
            logs.append(("logs_query", "log lines"))
    # Not from nsx_query: NSX's own changes are not in these host events (QA M3). Not a cause question:
    # logs_incident's analysis keeps it (QA M1).
    if (not logs and source != "nsx_query" and (source in QUERY_TOOLS or source.startswith("ops_"))
            and logs_mounted(mounted_tools) and asks_config_change_log(request)
            and not asks_for_cause(request, named)):
        logs.append(("logs_query", CONFIG_CHANGE))
    if routed and logs_mounted(mounted_tools):
        if not logs and asks_for_cause(request, named):
            logs.append(("logs_incident", "cause"))
    if logs:
        return logs
    return None


def _vsan_precheck(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"호스트를 유지보수 모드로 넣으면 데이터 이동량" asked of Operations or NSX is vSAN's pre-check, which
    vcenter_query runs (asks_for_maintenance_precheck; 2026-10-15 lab)."""
    if (source in ("ops_query", "nsx_query") and "vcenter_query" in mounted_tools
            and asks_for_maintenance_precheck(request)):
        return [("vcenter_query", "vsan pre-check")]
    return None


def _vsan_rebuild(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The vSAN rebuild reserve ("사용률 70% 초과 ... 리빌드 용량 부족 ... 리스크 점검", sweep 원문 4번) is
    Operations' vsan_groups table. Asked of vcenter_query, the 70% in it made the datastore list the answer
    (A's M2 on #165); the vsan word and a rebuild word together are enough to hand it over."""
    if (source in ("vcenter_query", "nsx_query") and "ops_query" in mounted_tools
            and _VSAN_REBUILD.search(request) and not is_how_to(request)
            and not asks_for_maintenance_precheck(request)):
        return [("ops_query", "vsan rebuild")]
    return None


def _datastore_space(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """After the pre-check: "유지보수 모드 남는 용량" is that check, not a list. Unnamed only: vCenter
    answers the list, and one named datastore has no vCenter path that answers its space (the
    routing baseline's "ds detail" is no_match) while ops_get_metric reads it by name."""
    if (source.startswith("ops_") and "vcenter_query" in mounted_tools
            and (not named or _DS_KIND_NAME.fullmatch(target_name.strip()))
            and asks_datastore_space_list(request)):
        return [("vcenter_query", DATASTORE_SPACE)]
    return None


def _host_certs(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The hosts' own certificates are vCenter's host_certs sweep (asks_host_certs; 159, 2026-10-30)."""
    if source.startswith("ops_") and "vcenter_query" in mounted_tools and not named and asks_host_certs(request):
        return [("vcenter_query", "host certs")]
    return None


def _sweep_vcenter(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The sweep fleet queries (docs/fleet-sweeps-20261102.md): Tools status, host builds, fault domains and login
    events are vCenter's whichever of Operations' or Logs' tools the model picked; the login events
    leave Logs alone (Logs answers them from the log lines too). A name stays with the sentence."""
    if (not source.startswith("vcenter_") and "vcenter_query" in mounted_tools and not is_how_to(request)
            and not _SWEEP_VC_NOT.search(request)):
        sweep = backends.vcenter_sweep_key(request)
        if sweep == "vm_uptime" and not _VM_UPTIME_OWN.search(request):
            # "서버 업타임", "가동시간 알려줘" asked of Operations or Logs are not a VM's question:
            # Operations has its uptime metric (sys|uptime_latest), and the VM table would answer a host
            # or an appliance (A on #741). Only a VM word or a VM's power-on phrase moves them -- not the `name`
            # argument: esx08, a cluster or a vCenter in it went to the VM table, while the same name in the
            # sentence stayed with Operations (A's re-review 3 on #741).
            return None
        if sweep and not (sweep == "login_failures" and source.startswith("logs_")):
            return [("vcenter_query", f"sweep {sweep}")]
    return None


_VM_UPTIME_OWN = re.compile(r"\bvms?\b|vm\s*(?:들|의|이|가|을|를|은|는)|가상\s*머신|켜졌|켜진\s*(?:시각|시간|시점|지|날)|"
                            r"언제\s*(?:켜|부팅|재부팅|기동)|부팅된\s*지|기동됐|power\s*-?\s*on|파워\s*온", re.I)


def _sweep_nsx(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The sweep NSX routes: LB configuration, the node password policy, the host switch mode (NSX on
    DVPG) and the node OS asked of vcenter_query or ops_query. Only with an NSX word of their own
    (QA F2): "비밀번호 만료 임박 계정" is Operations' VCF-account password answer, "DVPG 목록" vCenter's
    portgroup table, "비밀번호 정책" alone may be SSO's."""
    if (not source.startswith("nsx_") and "nsx_query" in mounted_tools and not is_how_to(request)
            and _SWEEP_NSX_OWN.search(request) and not _SWEEP_NSX_NOT.search(request)):
        sweep = backends.nsx_sweep_key(request)
        if sweep:
            return [("nsx_query", f"sweep {sweep}")]
    return None


def _datastore_usage(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"데이터스토어 사용률 80% 이상", "데이터스토어 사용률 높은 순으로": the list's used_pct now. Asked
    of ops_query on 159 (2026-10-26) it reached Operations' metric path, which read 80 as GB.
    A trend, a period or a ranking stays Operations' (its usage-% top N and trend, #78)."""
    if (source.startswith("ops_") and "vcenter_query" in mounted_tools
            and (not named or _DS_KIND_NAME.fullmatch(target_name.strip()))
            and asks_datastore_usage_now(request)):
        return [("vcenter_query", DATASTORE_USAGE)]
    return None


def _space_users_after_vcenter(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"왜 공간이 부족해?" with no name, right after a vCenter answer (its datastore list or the
    KB it led to): vCenter remembers the datastore and answers with the VMs on it. Asked of
    ops_query on 159 (2026-10-26) it was the cluster capacity forecast. Only after vCenter:
    with no such context vCenter would ask which datastore, no better than today's answer."""
    if (source != "vcenter_query" and "vcenter_query" in mounted_tools and not named
            and last_product == "vcenter" and vcenter_asks_space_users(request)):
        return [("vcenter_query", DATASTORE_USERS)]
    return None


def _space_users_named(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """With the datastore named in the sentence ("esx10-datastore-bay9 데이터스토어 사용률이 높은 이유가
    뭐야?", rehearsal 2026-10-30) no earlier answer is needed: the model sent it to ops_get_metric,
    which answered a 24-hour usage trend. The VMs on it are vCenter's answer whatever came before."""
    if (source != "vcenter_query" and "vcenter_query" in mounted_tools
            # "sc-nfs01-ds 사용률이 높은 이유": "-ds" followed by a space is a datastore name too (A's L2 on #150).
            # "sc-nfs01-ds에 연결된 VM들의 디스크 사용량" (159, 11-02 12:57; #166): Hangul is \w, so "\b" never
            # falls between "ds" and a particle -- the lookahead vCenter's own rule uses (A's review of #111).
            and re.search(r"데이터스토어|datastore|(?:^|[-_])ds(?![a-z0-9])", request + " " + target_name, re.I)
            and vcenter_asks_space_users(request)):
        return [("vcenter_query", DATASTORE_USERS)]
    return None


def _physical_topology(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"물리 토폴로지" asked of nsx_query or ops_query drew their own pictures (159, 2026-10-21): the
    vmnic-to-switch picture is vcenter_query's (asks_physical_topology)."""
    if (source in ("ops_query", "nsx_query") and "vcenter_query" in mounted_tools
            and asks_physical_topology(request)):
        return [("vcenter_query", "physical topology")]
    return None


def _network_topology(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """The fleet's network picture is NSX's (asks_network_topology; issue #94 item 3) -- after the physical
    one above, before an object's own picture (the VM probe below)."""
    if (source in ("ops_query", "vcenter_query") and "nsx_query" in mounted_tools and not named
            and asks_network_topology(request)):
        return [("nsx_query", "network topology")]
    return None


def _topology(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A named object's picture and the relationship chart.

    logs_correlate too: the agent sent "ks-mgmt-cl01 관계 보여줘" there (159, 2026-10-20) -- but only a
    bare relationship sentence; with anything more the log comparison the model chose stands.
    NSX keeps its own relations (T1 -> T0, segment, DFW rule and group): its policy API is the
    authority there; only the fleet diagram moves from it (QA round 2 M1).
    A named object's picture asks vcenter_query first whether the name is a VM (its own topology:
    NICs, port groups, NSX segment -> Tier-1 -> Tier-0; 2026-10-21). Not for NSX's own objects
    asked of nsx_query, and from logs_correlate only a bare relationship sentence, as below.
    """
    routed = source in QUERY_TOOLS
    probe: List[Tuple[str, str]] = []
    if "vcenter_query" in mounted_tools and (routed or source == "logs_correlate"):
        vm_name = vm_topology_name(request, args, exclude=source != "vcenter_query")
        if vm_name and source == "nsx_query" and _NSX_OBJECT_NAME.search(vm_name):
            vm_name = ""
        if vm_name and source == "logs_correlate" and not bare_relation(request, vm_name):
            vm_name = ""
        if vm_name:
            probe = [("vcenter_query", "vm topology")]
    if ("ops_query" in mounted_tools and asks_for_topology(request, named, target_name)
            and (source == "vcenter_query"
                 or (source == "logs_correlate" and bare_relation(request, target_name))
                 or (source == "nsx_query" and not _RELATION.search(_without_names(request, target_name))
                     and not object_name(request) and not target_name))):
        return probe + [("ops_query", "topology")]
    # Asked of vcenter_query with no move to make, vCenter decides itself (its VM path runs first).
    if probe and source != "vcenter_query":
        return probe
    return None


def _vks_docs(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A VKS/Supervisor document question asked of vCenter: vCenter's search over the whole
    bundle picked "Upgrading to VCF Operations 9.1" for "VKS 클러스터 업그레이드 방법" and a
    certmgr section for "Troubleshooting vSphere Supervisor 문서 보여줘" (100-question
    run, 2026-10-17). ops_query searches the same KB among the Supervisor/VKS documents
    (vks.docs_answer); vCenter's own search has no VKS section to narrow to, so the move stays."""
    if (source == "vcenter_query" and "ops_query" in mounted_tools and not args.get("name")
            and _VKS_WORD.search(request.lower())
            and (is_how_to(request) or re.search(r"문서|kb\b|가이드|매뉴얼|troubleshoot", request, re.I))):
        return [("ops_query", "vks docs")]
    return None


def _kubernetes_alert_cause(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """"파드가 계속 재시작되는 원인" asked of ops_query ended in VKS's "not supported here" while
    "CrashLoopBackOff 원인 로그" went to the logs (QA M13): a Kubernetes cause is the
    Supervisor's logs, which logs_query reads when the sentence names Kubernetes. Not a cause
    that is a document, a metric, a certificate or a state Operations reports ("Supervisor CPU
    사용률 높은 이유", "노드 수가 0 으로 나오는 이유", "...원인 문서"; QA H3 2026-10-19).
    "Supervisor 심각 문제 원인": ops_query's VKS answers no cause and pointed at logs_incident
    (159, 2026-10-19) -- send it there: the worst alert among the Supervisor's own objects and its
    nodes' logs (logs_incident scopes a Kubernetes sentence itself, #495)."""
    routed = source in QUERY_TOOLS
    low = request.lower()
    if (routed and logs_mounted(mounted_tools) and _kubernetes_said(request) and _CAUSE.search(request)
            # The 심각 rung is main's, untouched: excluding undelivered alerts there also took "심각 알림 메일 받았는데 원인" and
            # "심각 알림 후 파드가 안 뜨는 원인" away from logs_incident (R678r3-1, three rounds); "심각 알림 왜 안 와" going
            # there is main's known limit (#657 L-04b).
            and (_SEVERITY.search(low)
                 or (_K8S_ALERT.search(low) and not _K8S_ALERT_NOT.search(request) and not _ALERTS_THEMSELVES.search(request)
                     and not _ALERTS_UNDELIVERED.search(request)))
            and not is_how_to(request) and not args.get("name")):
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


def _kubernetes_cause(source, request, args, last_product, mounted_tools, last_kb, target_name, named) -> Optional[Route]:
    """A Kubernetes cause with no severity word: the Supervisor's logs (see _kubernetes_alert_cause)."""
    routed = source in QUERY_TOOLS
    low = request.lower()
    if (routed and "logs_query" in mounted_tools and _kubernetes_said(request) and _CAUSE.search(request)
            and not is_how_to(request) and not args.get("name")
            and not _CAUSE_ELSEWHERE.search(request) and not _asks_ops_state(request, low)
            # 경고 too, as logs' own ALERT_WORD: "VKS 경고 원인" keeps the alert path both ways (review Q4).
            # 심각 as a severity is an alert: "Supervisor 심각 문제 원인" is Operations' alert list (QA L9).
            # Not 심각한/심각하게/심각히, which only say how bad a fault is (QA on f139cf1).
            and "경고" not in low and not _SEVERITY.search(low)):
        return [("logs_query", "kubernetes cause")]
    return None


# The order the inline code had (f612990); see the note above _Call.
_RUNGS = (
    _paging, _vm_pair, _kb_followup, _solution, _vks_certs, _other_log_docs, _log_disk, _alert_detail, _alert_list, _logs_doc_ref, _logs_docs_chip, _kb_howto, _logs_docs,
    _chart_followup, _chart_bare, _slowdown, _incident, _vcenter_colour, _health_colour, _infra, _issues, _packet_drop,
    _capacity, _cluster_list, _nsx_fault, _nsx_backup, _nsx_only, _segment_vms, _login_events_stay,
    _logs, _vsan_precheck, _vsan_rebuild, _datastore_space, _host_certs, _sweep_vcenter, _sweep_nsx,
    _datastore_usage, _space_users_after_vcenter, _space_users_named,
    _physical_topology, _network_topology, _topology,
    _vks_docs, _kubernetes_alert_cause, _kubernetes_cause,
)


def pre_route(source: str, request: str, args: Dict[str, Any], last_product: Optional[str],
              mounted_tools: Set[str], last_kb: Optional[List[Dict[str, Any]]] = None,
              log_component: bool = False) -> List[Tuple[str, str]]:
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
    cluster list, NSX subjects, segment VMs)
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


def _pre_route(source, request, args, last_product, mounted_tools, last_kb) -> List[Tuple[str, str]]:
    target_name = _target_name(args)
    call = _Call(source, request or "", args, last_product, mounted_tools, last_kb, target_name, bool(target_name))
    # First (G-67): "vMotion 이후 상태 어때?" is asked back from whichever tool it reaches. At the end it depended on the
    # tool -- a rung that moves a sentence to vCenter is no rung on vcenter_query, and "tools 설치 상태 어때?" was the Tools
    # table on two tools and the question on the third (review R783-4). The shape is narrow enough to come first.
    if asks_what_state(source, request or "", args, mounted_tools):
        return [(statefine.ROUTE, "the state of what")]
    for rung in _RUNGS:
        found = rung(*call)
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
    __slots__ = ("_last_product", "answers", "last_kb", "recent", "ops_next", "ops_cut", "ops_gantt", "rest_flight", "rest_done",
                 "listed", "more", "dropped", "eos_rows", "discarded_page", "vc_called", "seen_doc", "nsx_side", "nsx_seen",
                 "where_chips")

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
        # The product whose answer to the last question the hand-over asked for and dropped (_other_documents): its own
        # "나머지" memory holds that answer, which the user never saw (review R771r3-2).
        self.dropped: Optional[str] = None
        # (monotonic seconds, product, rows shown) when the answer the user got last was a lifecycle table (eos_rows_shown):
        # "다른 버전은?" then asks that product for every row (EOS_OTHERS), or says every row was shown (EOS_EVERY_SHOWN).
        self.eos_rows: Optional[Tuple[float, str, str]] = None
        # (monotonic seconds, request) of the latest calls, for name_from_recent.
        self.recent: List[Tuple[float, str]] = []
        # The user's last question that was not a continuation and was answered: the list "알림 나머지 보여줘" may continue.
        self.listed: Optional[str] = None
        # Whether the last answer offered more of that list ("나머지 보여줘" among its chips, "'다음 10줄 보여줘'" in its words).
        self.more = False
        # The page a gateway search found and did not show (logdiskother.SetAside): vCenter keeps it as the document to continue
        # and the answer to follow up, until vCenter is called again (vc_called). Which sentences vCenter reads as "the rest" is
        # its own judgement, wider than asks_for_rest, so its answers are what is looked at (_discarded_page_kept, R772-2).
        self.discarded_page: Optional[Any] = None
        # Whether vCenter was called (unmarked) during the user's call being answered -- by the gateway or as the tool chosen:
        # 0 no, 1 asked, 2 asked and answered (_note_vcenter_called).
        self.vc_called = 0
        # The document of the last vCenter document answer the user saw ("KB 440685"): set aside again, it is not unseen.
        self.seen_doc = ""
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

    @property
    def last_product(self) -> Optional[str]:
        return self._last_product

    @last_product.setter
    def last_product(self, product: Optional[str]) -> None:
        self._last_product = product
        self.answers += 1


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
            ops_alerts = bool(turn.ops_next and time.monotonic() - turn.ops_next[0] <= OPS_NEXT_TTL)
            # A list that was shown whole has nothing to continue: "호스트 목록 나머지" after all four hosts, or "알림 나머지" after
            # vCenter's one-page alarm table, is asked as said, as on main (review R760r2-2).
            plain = bare_continuation(strip_question_label(fold_blank_runs(request)),
                                      turn.last_product or product_of(context.message.name or ""),
                                      turn.listed if turn.more else None, ops_alerts)
            if plain:
                log.info("handover: %r continues the last list; asked as %r", request, plain)
                note_route(f"continuation with its list noun: asked as {plain!r}")
                args = dict(context.message.arguments or {})
                args["request"] = request = plain
                context = context.copy(message=CallToolRequestParams(name=context.message.name, arguments=args))
            # A registered infrastructure's name with one letter wrong, in a sentence that picks an infrastructure by
            # name: asked with the registered name in its place, the answer headed with how it was read (infratypo.py --
            # 159 11-21, the model sent "ks-sddd9-mgr… 주요 이슈 정리해줘" for the user's "ks-sddc9-mgr…" and got Operations'
            # "객체 0개"; 11-23 #790, asked back, it misspelt the chip again and printed the chip as its answer).
            typo = await self._misspelt_infra(context, call_next, request)
            read_as = None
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
                return as_result(infratypo.question(typo))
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
            # Read as the routing reads it: 159 asks with the sheet's question number ("Q4 나머지 보여줘", round-2 review).
            rest = asks_for_rest(strip_question_label(fold_blank_runs(request)))
            if rest and self._nsx_side_rest(context, turn):
                log.info("handover: %r would continue the NSX alarm table a verdict read; said so", request)
                note_route("rest of NSX after the verdict's alarm read: not continued")
                listed = turn.nsx_seen is not None and turn.nsx_side - turn.nsx_seen <= NSX_SIDE_SECONDS
                return as_result(dict(NSX_SIDE_REST if listed else NSX_SIDE_NONE))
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
            flight = asyncio.get_running_loop().create_future() if rest else None
            if flight is not None:
                turn.rest_flight = flight
            try:
                before = turn.answers
                set_aside, turn.vc_called = turn.discarded_page, 0
                room = infratypo.reserve(read_as) if read_as is not None else None
                try:
                    result = await self._on_call_tool(context, call_next)
                finally:
                    if room is not None:
                        infratypo.release(room)
                if rest:
                    # A continuation only: the products' redirect to the other tool is their paging's "nothing here"
                    # (back_to_the_caller says why the one that points back at this tool is the end of it).
                    ended = back_to_the_caller(result_payload(result), context.message.name or "")
                    if ended is not None:
                        log.info("handover: %r on %s was redirected back to %s; nothing to continue", request,
                                 context.message.name, context.message.name)
                        note_route(f"rest redirected back to {context.message.name}: nothing to continue")
                        result = as_result(ended)
                result = self._discarded_page_kept(turn, result, set_aside, request)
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
                asked = read_as.request if read_as is not None else said
                turn.listed = strip_question_label(fold_blank_runs(asked)) if answered(result_payload(result)) else None
            turn.more = offers_more(result_payload(result))
            book = ledger.get()
            if book is not None and not book.paused():
                try:
                    # The outermost call only (the gateway's own calls return above): what reached the user -- the sentence
                    # as the user wrote it, not the bare continuation it was asked as (review R760-5).
                    book.write(memory_key(context), context.message.name or "", self._turn(context).last_product,
                               said, result_payload(result))
                    book.recovered("write")
                except Exception as exc:  # noqa: BLE001 - the answer is delivered whether or not it is recorded
                    book.failed("write", exc)
            return result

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
                return None
            if turn is not None and not same_page(payload, theirs):
                turn.dropped = product_of(source)
            log.info("handover: %s gave a weak document for %r; %s's is better", source, request, peer)
            note_route(f"weak document from {source} -> {peer}")
            return peer, theirs

        async def _call(self, context, call_next, target, arguments):
            token = _forwarding.set(True)
            try:
                result = await call_next(context.copy(
                    message=CallToolRequestParams(name=target, arguments=arguments)))
            finally:
                _forwarding.reset(token)
            self._note_vcenter_called(context, target, arguments, result)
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
              infrastructure line, vc_called -- with the chip back to this environment's lines; its page chips are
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
            # A marked call is otherwise not "vCenter was asked" (_note_vcenter_called); this one answered the user.
            turn.vc_called = 2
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

        def _caller(self, context, call_next, label: str):
            """The `call(tool, arguments)` a merged answer (incident.run, issues.run) asks the products
            with: each call is a line in the flow log under `label`, and its payload comes back."""
            async def call(tool, arguments):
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
            call = self._caller(context, call_next, "incident")
            try:
                payload = await incident.run(name, request, products, call, alert=topic_alert(request), host=host)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("incident analysis of %r failed", name)
                note_route("incident analysis failed")
                return None
            # No page to continue after this answer; the KB the logs piece pinned is kept for a fix follow-up.
            turn.last_product = None
            self._remember(turn, payload)
            return as_result(payload)

        async def _vcenter_colour(self, context, call_next, source, request, turn):
            """The vCenter's colour, two products side by side (vccolour.py), or None when the merge raised."""
            log.info("handover: %s -> vcenter colour for %r", source, request)
            note_route(f"vcenter colour from {source}")
            call = self._caller(context, call_next, "vcenter colour")
            try:
                payload = await vccolour.run(request, _merge_products(mounted_tools), call)
            except Exception:  # noqa: BLE001 - the chosen tool's own answer beats a crash
                log.exception("vcenter colour for %r failed", request)
                note_route("vcenter colour failed")
                return None
            turn.last_product = None          # nothing to continue: two products' parts, neither a list of its own
            self._remember(turn, payload)
            return as_result(payload)

        async def _issues(self, context, call_next, source, request, args, turn):
            """The fleet's main issues from three products (issues.py) as this call's result, or None
            when the merge itself raised -- each product's own failure is already a line in the reply."""
            products = _merge_products(mounted_tools)
            log.info("handover: %s -> issues summary for %r", source, request)
            note_route(f"issues summary from {source}")
            call = self._caller(context, call_next, "issues")
            try:
                # Whose issues: with two or more infrastructures registered the answer is the question, or the named
                # one's (issues.answer); with one it is issues.run as it was.
                # "괜찮아?" (G-65): the same reads with the verdict first, and one line an infrastructure for several.
                fine = statefine.asks_fine(request) or fine_pick(source, request, args, mounted_tools) is not None
                if fine:
                    # The verdict reads the mounted NSX's alarms too (review A783-1); the summary does not.
                    payload = await statefine.answer(call, dict(products, nsx="nsx_query" in mounted_tools), request,
                                                     _target_name(args))
                else:
                    payload = await issues.answer(call, products, request, _target_name(args))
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
            call = self._caller(context, call_next, "infra")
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
            call = self._caller(context, call_next, "infra")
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

        def _discarded_page_kept(self, turn, result, set_aside, request):
            """`result`, or "이어서 보여줄 내용이 없습니다" when it is the rest of the page the gateway set aside -- told by the
            answer (its headline is that page's, "(이어서)"), not by the words asked (review R772-2) -- unless the sentence
            named that page by its number (R772r2-2). Afterwards, for a record from before this call: vCenter asked anything
            else closes the "해결 방법" door (its follow-up memory moved on -- the incident merge, the issues summary, a not_found,
            R772r2-1), vCenter answering it ends the record ("나머지" continues that answer); its own rest and end, and a fleet
            copy's answer, change neither (logdiskother.SetAside)."""
            payload = result_payload(result)
            page = turn.discarded_page
            if page is not None and page is set_aside:
                if logdiskother.continues(payload, page.headline) and not page.named_in(request):
                    note_route("the rest of a page the gateway did not show: nothing to continue")
                    turn.last_product = None
                    out = logdiskother.nothing_to_continue(page)
                    page.since += 1
                    return as_result(out)
                # vCenter's end of that page ("문서의 끝입니다", an empty document answer) is about the page: nothing moved.
                ended = isinstance(payload, dict) and payload.get("source") == "kb" and not payload.get("data") and answered(payload)
                # A fleet copy's answer is another vCenter's memory: the mounted one still keeps the page.
                copy_answer = isinstance(payload, dict) and bool(payload.get("target"))
                if turn.vc_called and not ended and not copy_answer:
                    page.asked = True                   # its "해결 방법" is that question's now (review R772r2-1)
                if turn.vc_called == 2 and not ended and not copy_answer:
                    turn.discarded_page = None          # and "나머지" continues what it answered
                else:
                    page.since += 1
            if isinstance(payload, dict) and payload.get("source") == "kb" and payload.get("data") and answered(payload) \
                    and turn.last_product == "vcenter" and not payload.get("target"):
                # A vCenter document the user saw: found again by the second chip's search, it is not an unseen page.
                turn.seen_doc = str(payload.get("headline") or "").split(" · ")[0].strip()
            return result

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

        def _note_vcenter_called(self, context, target, arguments, result=None) -> None:
            """vCenter was asked (an unmarked call -- the marked ones change nothing there): its follow-up memory ("해결 방법") is
            that question's now (1); when it answered, its page memory ("나머지") moved on too (2) -- a not_found leaves the
            page to continue where it was (review flow B3)."""
            if target != "vcenter_query":
                return
            asked = str((arguments or {}).get("request") or "")
            from .fleet import DEFAULT_MARK
            if any(mark in asked for mark in (VM_PROBE_MARK, VM_DRAW_MARK, vkspresence.PRESENCE_MARK, DEFAULT_MARK)):
                return
            if asked.startswith(logsdocs.LOG_PLACE_MARK):
                return      # its "not a component" changes nothing there; its rows are noted where they are taken (_log_place)
            try:
                turn = self._turn(context)
                turn.vc_called = max(turn.vc_called, 2 if answered(result_payload(result)) else 1)
            except Exception:  # noqa: BLE001 - a note about memory must not cost the call
                log.exception("vcenter call not noted")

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
            if who and answered(payload) and isinstance(payload, dict) and payload.get("source") == "kb" \
                    and head.split(" · ")[0].strip() != turn.seen_doc:
                # vCenter now continues that page on "나머지 보여줘" -- a page the user never saw (R669-1's shape). Not a page the
                # user already saw from vCenter (R772r2-2): its rest is the rest of what they read.
                turn.discarded_page = logdiskother.SetAside(who[0], head)
            else:
                turn.discarded_page = None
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
                if why.startswith("sweep ") and name.strip().lower() in _PRODUCT_WORDS:
                    # A product word the model put in `name` ("vSAN CMMDS 마스터 누구야" + name="vSAN", 159 11-19) is no object:
                    # forwarded, vCenter looked for a cluster called "vSAN" and answered "'vSAN' 이라는 이름의 객체가 없습니다".
                    note_route(f"handover {why}: name {name!r} is a product word, not sent")
                else:
                    forwarded["name"] = name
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
                forwarded = {"request": f"{args['request']} {VM_PROBE_MARK}", "name": vm_name}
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
                steer_next_turn(payload)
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
                forwarded = {"request": f"{args['request']} {VM_DRAW_MARK}", "name": forwarded["name"]}
                result = await self._call(context, call_next, target, forwarded)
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
            steer_next_turn(payload)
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
            page = turn.discarded_page
            if page is not None and not page.asked and not args.get("name") and backends.asks_for_solution(bare) \
                    and self._solution_reaches_vcenter(source, bare, args, turn):
                # "해결 방법" follows up the answer before -- and vCenter's memory of it is the page the gateway asked for and set
                # aside: it answered "… (앞서 본 KB 440685 외)", a page the user never saw (review R772-3). Only while vCenter has not
                # been asked anything since: after the incident merge, the issues summary or a vCenter not_found its memory is that
                # question's (R772r2-1). An Operations or Logs answer in between leaves vCenter's memory -- and this door -- as it was.
                # Only a remedy that vCenter would answer: after an NSX answer, or one Logs answers itself, the door stood before
                # the route was known and "NSX 알람 보여줘" -> "해결 방법" got "이어 볼 해결 방법이 없습니다", NSX never asked (R772r3-1).
                note_route("solution after a page the gateway did not show: nothing to follow up")
                turn.last_product = None
                return as_result(logdiskother.no_solution(page))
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
                held = None if fixed else targets_mod.gate(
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
            fell_back = None
            set_aside = None            # (Turn.dropped before it, the answer) of a PNIC_LONGER answer not taken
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
                    turn.dropped = set_aside[0]
                    return set_aside[1]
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
                    # not there. The answer is dropped, so a "나머지" does not go on with it (Turn.dropped).
                    note_route(f"handover {source} -> {target} ({why}) returned "
                               f"{(bounced or {}).get('error') or (bounced or {}).get('redirect') or 'no NIC table'}; main's route")
                    turn.dropped = product_of(target)
                    continue
                if why == PNIC_LONGER and not ops_whole_period(bounced):
                    # Not Operations' answer to the period asked (a refusal, or a total of part of it): main's route.
                    note_route(f"handover {source} -> {target} ({why}) returned "
                               f"{(bounced or {}).get('error') or 'part of the period'}; main's route")
                    set_aside = (turn.dropped, result)
                    turn.dropped = product_of(target)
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
                    # documents had nothing to give, and Logs answers the sentence as on main. That answer was asked and dropped,
                    # so the next "나머지" must not continue it (Turn.dropped, set after the chosen tool answers).
                    reason = (bounced or {}).get("error") or (bounced or {}).get("redirect") or (bounced or {}).get("source") or "no document"
                    note_route(f"handover {source} -> {target} ({why}) returned {reason}; back to {source}")
                    fell_back = product_of(target)
                    starter.FROM.set(None)      # the answer taken from `target` is dropped: its product names nothing now
                    break
                if why == LOGS_DOCS_CHIP and document_rank(bounced) is None:
                    # The documents chip, pressed, and the documents were not searched: the tool declined the sentence
                    # (vCenter's not_available_yet for a log word, a question back) or answered it with a value of the
                    # environment. Said as that -- "찾지 못했습니다" claimed a search that did not happen (review R782r3-3) --
                    # and not Logs' summary again: that was the answer the user already had (logsdocs.not_searched).
                    declined = str((bounced or {}).get("error") or (bounced or {}).get("redirect") or "")
                    note_route(f"handover {source} -> {target} ({why}) returned {declined or 'a value answer'}; said not searched")
                    return as_result(logsdocs.not_searched(logs_chip_core(request), target, declined,
                                                           logs_lines_chip(request)))
                if why == LOGS_DOCS:
                    return self._logs_lines_chip(request, target, result)
                if why in FALL_BACK_ON_REFUSAL and bounced is not None and not answered(bounced):
                    # The target declined (no_match, not_available_yet, a redirect, unverified_name):
                    # the tool the model chose answers with its own arguments, and post_route below
                    # sees that answer, not the target's refusal -- no back and forth (QA H2).
                    reason = bounced.get("error") or bounced.get("redirect") or "declined"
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
            result = await call_next(context)
            self._note_vcenter_called(context, source, context.message.arguments, result)
            payload = result_payload(result)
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
            if route and dropped_rest(request, route[0], turn.dropped):
                # Review R771r3-2: the product the rest would be sent to holds an answer the hand-over dropped on the last
                # question -- "VCF 9.1 문서 p.2974 · vSAN Support for Oracle RAC (이어서)" under the reason the user saw.
                note_route(f"rest of a dropped {turn.dropped} answer: not continued")
                return as_result(dict(DROPPED_REST))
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
                if fell_back and turn is not None:
                    turn.dropped = fell_back
                if answered(payload):
                    turn.last_product = product_of(source)
                changed = self._remember(turn, payload)
                steered = steer_next_turn(payload)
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
