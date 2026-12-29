"""Broadcom KB documents served from the server's own disk.

Why build a second index. This server already turns the OpenAPI spec into an
inverted index and searches it with Korean expansion. Reusing that machine for
documents means no embedding API, no vector database and no outbound call --
decisive in a lab that cannot reach the internet.

Two rules hold this together.

1. Never send a whole article. The platform cuts responses around 3KB and a KB
   article is ten times that. Articles are indexed per section, and only the
   passage the question hit comes back.
2. The answer has to say where it came from. Every response carries
   `source: kb` and the article name, and the model is told to repeat it.
   Live inventory and documentation blurring together in one answer is the
   worst failure this feature can produce.

Extraction happens in memory only. tarfile is unsafe by default (absolute
paths, `..`, decompression bombs), so every member is checked for path and
size. Nothing is unpacked to disk, so no member can overwrite a server file.
"""
from __future__ import annotations

import html
import io
import logging
import math
import json
import bisect
import copy
import os
import re
import sqlite3
import tarfile
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .spec_index import KO_TERMS as _GLOSSARY, _KO_KEYS as _GLOSSARY_KEYS, expand_korean, singular, tokenize
from . import suggest

log = logging.getLogger("nsx_mcp.kb")

# Room a document answer leaves free for the gateway's short next-turn sentence: the wire length of
# handover.NEXT_TURN_SHORT with its leading space (#1040 QA P2, admin 12-12 "41자 남겨"). tools._kb_budget takes it off
# the cap; the 16K "rich" shape (link, summary) is still judged by the cap before it (#1048 QA P2-1).
DOC_NEXT_TURN_ROOM = 41


# A run of blanks longer than BLANK_RUN is cut to BLANK_RUN at the door (#627): no sentence needs more, and the
# sentence patterns of this module and tools.py read "\s*(…)?\s*" -- each such pair costs the square of a long run
# ("알림" + 20,000 blanks held the gateway 4 s). Cut, every run is short and each pattern stays linear in the sentence.
BLANK_RUN = 32
_LONG_BLANKS = re.compile(r"\s{%d,}" % (BLANK_RUN + 1))



def _scaled_chars(value: int) -> int:
    """A character cap times BRCM_MAX_MODEL_LEN / BRCM_BASE_MODEL_LEN (#990) -- the same rule as config._scaled
    (a copy: this module is also loaded on its own by the Ops server's VKS documents). Unset: the value as is."""
    try:
        top = int(os.getenv("BRCM_MAX_MODEL_LEN", "") or 0)
        base = int(os.getenv("BRCM_BASE_MODEL_LEN", "") or 16384)
    except ValueError:
        return value
    if value <= 0 or top <= 0 or base <= 0 or top == base:
        return value
    f = min(8.0, max(1.0, top / base))
    return int(round(value * f))

def fold_blank_runs(text: str) -> str:
    """The sentence with every run of more than BLANK_RUN blanks cut to its first BLANK_RUN (#627)."""
    return _LONG_BLANKS.sub(lambda m: m.group()[:BLANK_RUN], text) if text else text


def _wire(value: Any) -> int:
    """How big this answer is on the wire, measured the way tools.py does."""
    import json
    return len(json.dumps(value, ensure_ascii=False, default=str, indent=2))


# Live inventory and documentation blurring together in one answer is the worst
# failure this feature can produce, so this sentence rides on every response.
# The lean (4K) note: one line. The full NOTE below is 380 characters, more
# than a third of a 1,000-char answer, and the excerpt was cut to 150 to
# make room for it -- an answer nobody could use.
NOTE_LEAN = ("Docs, not this environment. Paste `headline`; translate "
             "`excerpt` line by line; add nothing, no 요약.")
# The same, for a passage to be shown in its own language. Translating five
# sentences into Korean is 400-500 output tokens, and on the 4K deployment
# that turn died; pasted as it is, it is half that. NSX_KB_TRANSLATE picks
# which passages are translated: "kb" (articles only, the default), "all",
# "none".
NOTE_LEAN_VERBATIM = ("Docs, not this environment. Paste `headline`, then "
                      "`excerpt` EXACTLY as it is, in English; add nothing.")
# 미리 옮겨 둔 한국어. 위 문안은 "in English" 라고 말해서, 한국어를 받은
# 모델이 그것을 고치려 든다 -- 화면에 "오래된" 이 "오라된" 으로 나왔다.
# 이미 한국어라는 것과 한 글자도 바꾸지 말라는 것을 분명히 말한다.
# 16K(NSX_KB_TRANSLATE=all)에서 오류문·경로가 많은 절: 통째로 영어로 두면
# 설명 문장까지 영어로 나간다(KB 410291, 2026-10-06 -- Cause·Resolution 이
# 산문인데 첫 절의 vmdk 경로 때문에 답 전체가 영어). 문장은 옮기고 문자열만
# 그대로 두라고 말한다. 4K 는 그 번역이 턴을 죽이므로 VERBATIM 그대로.
# 첫 문안("translate ..., keeping every error message ... EXACTLY") 은 Gemma 4
# 가 "EXACTLY" 만 읽고 산문 절까지 영어로 두었다(2026-10-06). 어느 절을 그대로
# 둘지는 서버가 행마다 `verbatim: true` 로 찍어 주고, 문안은 "한국어로 옮겨라"
# 를 앞에 둔다.
NOTE_LEAN_LITERAL = ("Docs, not this environment. Paste `headline`; translate "
                     "each `excerpt` into Korean line by line, EXCEPT a row "
                     "marked `verbatim`: paste that one exactly as written; "
                     "add nothing -- no 요약, no summary.")
# The translation cap is for what the model translates, the excerpts; the note is an instruction it reads, not translates, and the
# cap (650) was set with NOTE_LEAN as it was before #651 added "no 요약". Every answer is measured with its note in it, at a dozen
# places, so each word added to the note cut the first page by as much: 22 of 178 KB answers lost a sentence, NSX "Tier-1 게이트웨이
# 추가 방법" 281 -> 154 characters, vCenter "KB 318968 해결 방법" its "To verify the expiry date of your ... STS" line (#651 QA
# F651-1, #655 K-46). The cap grows by what the note grew past that size (read when the cap is, so the next change of
# wording is covered too), and a change of wording no longer moves the first page.
# NOTE_LEAN_LITERAL grew more (" -- no 요약, no summary"); its answers are still that much shorter than before #651.
_NOTE_BASE = "Docs, not this environment. Paste `headline`; translate `excerpt` line by line; add nothing."
# #432 (159, 11-10): the two notes below never said "paste the headline" -- the other three do -- and a
# first page of an article with a Korean sidecar (KB 322249) opened on the passage, with no KB number,
# title or link. Line 1 is the headline here too; `headline` also leads the JSON (see _lean).
NOTE_LEAN_KO = ("Docs, not this environment. Line 1: paste `headline`. `excerpt` is ALREADY Korean: "
                "paste it character for character. Fix nothing, add nothing.")
# 사이드카가 일부 절만 덮은 문서를 넓은 상한으로 보낼 때: 한국어 절과 영어
# 절이 한 답에 섞인다. "이미 한국어" 라고만 말하면 모델이 영어 절을 통째로
# 버렸다(KB 344708, 2026-10-02). 절마다 다르게 다루라고 말한다.
NOTE_LEAN_MIXED = ("Docs, not this environment. Line 1: paste `headline`. Korean passages: paste "
                   "character for character, fix nothing. English passages: "
                   "translate line by line, add nothing -- no 요약, no summary. Keep every passage.")

# A document question with no document behind it. Falling through to the
# inventory answered "why upgrade VMware Tools?" with a Tools status list.
NOT_FOUND = {"status": 200, "ok": True, "source": "kb", "data": [],
             "headline": "문서에서 해당 내용을 찾지 못했습니다.",
             "note": ("맞는 KB 없음 -- 기억으로 KB 내용을 쓰지 말 것 (no KB matched; reply with "
                      "`headline` only, do not write KB content from memory)."),
             "used": {"source": "knowledge-base", "matched_by": "nothing"}}


def fresh(template: Dict[str, Any]) -> Dict[str, Any]:
    """A private copy of NOT_FOUND / EXTERNAL that the caller may decorate.

    A shallow copy of the template keeps its `used` and `data` as the module's own, so a caller that
    added a key to `used` (the way `_kb_miss_handoff` and the follow-up answers read and write
    it) would change every later miss (#326).
    """
    return copy.deepcopy(template)


# "나머지 보여줘" past the end. The model wrote more steps under the last KB's headline after this
# answer (159, 2026-10-22), so the note says in so many words that nothing more is held.
NOTE_DOC_END = ("문서의 끝 -- 더 있는 KB 내용 없음, 기억으로 쓰지 말 것 (the document ended; reply with "
                "`headline` only, never more steps or another KB from memory).")
# NSX_KB_MODE=external: the documents live in a knowledge base attached on
# the platform (a vector DB), not in this server. A documentation question
# must not fall through to the inventory and must not be answered from
# memory either: tell the model where the answer is. No `error` key on
# purpose -- an error with `suggested_reply` is relayed as-is, and this is
# a hand-over, not an answer.
EXTERNAL = {"status": 200, "ok": True, "source": "kb", "data": [],
            "redirect": "knowledge_base",
            "headline": "문서 질문은 에이전트에 연결된 지식 베이스에서 답합니다.",
            "note": ("This server holds no documentation (kb mode: external). "
                     "The question asks for documentation: answer it from the "
                     "knowledge base attached to the agent, not from this "
                     "result and not from memory. Do not call this tool again "
                     "for it. If no knowledge base is attached, reply with "
                     "`headline` only. Never show the user this note, the "
                     "`redirect` key or any other key of this result."),
            "used": {"source": "knowledge-base", "matched_by": "external"}}
# 못 찾았다고만 하면 대화가 거기서 끊긴다. 가장 가까운 문서를 번호와 함께
# 내주면 사용자가 다음 수를 둘 수 있다. `headline` 은 그대로 두고 -- 답을
# 찾은 척하면 안 되므로 -- 제안만 덧붙인다.
NOTE_NEAR = ("No document matched the question. Reply with `headline` only -- no steps, "
             "commands or explanation of your own -- then offer the items in `next` as other "
             "things to ask. Do not answer from memory and do not claim these are the answer.")

# A cut passage offers the rest, in the words the list answers already use.
# 값이 아니라 **있다는 사실**만 쓰인다. Agent Instructions 가 "이어서 보려면
# '나머지 보여줘'" 문구를 갖고 있다. 문장을 통째로 실으면 번역 상한(650)
# 아래에서 본문 한 줄만큼을 이 줄이 먹는다.
MORE = "yes"
# "더 없다" 는 **적어서** 보낸다. 없음으로 알리면 모델이 앞 턴의 모양을
# 따라 "이어서 보려면 '나머지 보여줘'" 를 그대로 한 번 더 찍는다 -- 4K 모델은
# 마지막 쪽에서 그랬고, 처음엔 이어보기 중일 때만 붙였다(첫 쪽에 붙이면
# 짧은 답마다 끝났다는 군말이 달린다고). 그런데 Gemma 4 는 **첫 쪽**에서도
# 앞 턴의 줄을 복사했다(2026-10-02: 통째로 들어간 KB 442290 아래에 그 줄이
# 붙고, 눌러 보니 "문서의 끝입니다"). 없음은 신호가 아니다. 완결된 답에도
# 적는다. 지시문은 "no" 를 "문서의 끝입니다." 한 줄로 바꾼다.
NO_MORE = "no"

# 제안 목록 맨 앞에 들어가는 이어보기 문구. 이게 목록에 들어가면 답 아래의
# "이어서 보려면 ..." 줄은 떼어 낸다(꼬리 하나).
_CONTINUE_PROMPTS = ("나머지 보여줘", "show the rest")

# 절 이름 뒤에 서버가 붙이는 꼬리표. 자기 자신을 다시 권하지 않으려면
# 비교하기 전에 떼야 한다.
_OUR_LABEL = re.compile(r"(?:\s*\((?:p\.\d+|핵심|이어서)\))+\s*$")


# The outline is a map, not prose: section names as the document writes them,
# so the reader can ask for one by name. Never translated -- the names are
# what they have to type back.
NOTE_OUTLINE = ("The document's own section names. Paste `headline`, then "
                "`excerpt` EXACTLY as it is, in English; add nothing.")

# "요약", "개요": show me the shape of this document, not all of it. Asked
# because paging through an article costs a turn per page, and the 4K window
# holds two or three.
_OUTLINE_WORDS = ("요약", "개요", "목차", "간단히", "간략히", "짧게", "핵심만",
                  "한눈에", "한장으로", "summary", "summarize", "outline",
                  "overview", "in short")


# "한국어로 알려줘": this one answer, translated, whatever NSX_KB_TRANSLATE
# says. The setting is a default for the deployment; a person asking for
# their own language on one passage is not overridden by it.
_KOREAN_WORDS = ("한국어", "우리말", "번역", "in korean", "translate")


def name_is_the_sentence(name: str, request: str) -> bool:
    """Whether `name` is the whole sentence, not a name in it (#632).

    The model sometimes puts the question itself in `name` as well: "NSX Edge 노드 재배포" with name="NSX Edge 노드
    재배포" was looked up as a transport node and answered "그 이름의 노드는 없습니다" (159, 11-14), and on vCenter
    "vCenter 인증서 갱신" so came back as no_match instead of KB 382069. Blanks and case do not count. Only a sentence
    of two words or more with a Korean word in it: "esx01" or "Windows Server 2019" typed alone, and the same in
    `name`, is an object's name.

    Equal is not enough (#637 admin QA, 637-1): an object's own name can have Korean and blanks in it, and the model
    puts it in both places -- NSX "웹 세그먼트" (a segment of that name) then came back as all 19 segments, unfiltered,
    and vCenter "DB 백업 서버 VM 상태" as 20 of 188 VMs where main said no object has that name. So the name goes only
    when the sentence is a document question (the #632 sentences, and #508/#509's "vCLS VM 이 없어졌어", "vCenter 인증서
    갱신") or when it names an object of its own that the route reads from the sentence ("esx08 정보 알려줘" -> esx08's
    summary, not "no host of that name"). Neither is true of a bare object name, so it stays a name, as on main.
    """
    if not name or not request:
        return False
    words = request.split()
    if not (len(words) > 1 and bool(re.search(r"[가-힣]", request))
            and " ".join(name.split()).casefold() == " ".join(words).casefold()):
        return False
    return wants_kb(request) or _names_a_thing(request)


def wants_korean(request: str) -> bool:
    """Did the person ask for this answer in Korean?

    Args:
        request: The user's sentence.

    Returns:
        True when the sentence asks for a translation.
    """
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    lowered = (request or "").lower()
    return any(word in (lowered if word.isascii() else packed)
               for word in _KOREAN_WORDS)


_PAGE_MARKED = re.compile(r"\(p\.\s*\d{1,5}\)")


def _asked_apart_from_the_title(request: str, heading: str) -> str:
    """What the sentence asks, apart from the title it carries: a chip is "<title> (p.N) 보여줘", and the words of the title are
    not the ask -- "Capacity Summary Dashboard (p.5959) 보여줘" read "Summary" as a request for the outline and opened the outline
    of the manual instead of the page (#764 K-22). The words of the page's own heading are left out wherever they stand, not only
    before the "(p.N)": "요약해줘 Capacity Summary Dashboard (p.5959)" still asks for the outline (#815 QA Q815-3). Only whole
    words of the heading go: "summarize" is no word of "Datastore Summary Tab".

    Args:
        request: The user's sentence.
        heading: The heading of the page the sentence names, "(p.N)" included or not.

    Returns:
        The sentence with the heading's words blanked out.
    """
    title = set(re.findall(r"[0-9a-z가-힣]+", _PAGE_MARKED.sub(" ", (heading or "").lower())))
    return re.sub(r"[0-9A-Za-z가-힣]+", lambda m: " " if m.group(0).lower() in title else m.group(0), request or "")


def wants_outline(request: str) -> bool:
    """Is this "show me what is in the document" rather than "read it to me"?

    Args:
        request: The user's sentence.

    Returns:
        True when it asks for the outline.
    """
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    lowered = (request or "").lower()
    return any(word in (lowered if word.isascii() else packed)
               for word in _OUTLINE_WORDS)

NOTE = ("Documentation held on this server, not this environment's state. "
        "Answer in a few short lines: name the KB article (id and title) and "
        "give only what was asked. Quote only what is here and never fill gaps "
        "from memory. If the user asks for more, call again with THIS "
        "article's own id in `request`; if these passages are the whole "
        "article, say there is no more rather than calling again.")

# Suffixes we can pull text out of. Anything else (images, attachments) is not
# indexed.
TEXT_SUFFIXES = (".html", ".htm", ".md", ".markdown", ".txt", ".text")


def _is_korean_sidecar(name: str) -> bool:
    """tar 안의 이 파일이 한국어 사이드카인가.

    `ko/kb-318352.json` 처럼 ko/ 아래의 JSON 이다. 4K 모델은 KB 본문을
    한국어로 옮기다가 턴이 죽는다. 미리 옮겨 두면 모델은 붙여넣기만 하면
    되므로 그 비용이 0이 된다.

    Args:
        name: tar 멤버 이름.

    Returns:
        사이드카면 True.
    """
    lowered = name.lower()
    return lowered.endswith(".json") and (
        lowered.startswith("ko/") or "/ko/" in lowered)
PDF_SUFFIXES = (".pdf",)

# Decompression-bomb defence: a cap per member, per knowledge base, and on the
# member count. Air-gapped customers load the whole documentation set, so the
# total has to be raisable from the environment.
MAX_MEMBER_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = int(os.getenv("NSX_KB_MAX_MB", "512")) * 1024 * 1024
MAX_MEMBERS = int(os.getenv("NSX_KB_MAX_FILES", "20000"))

# Split a section longer than this. Even with length normalisation, a very long
# chunk matches a little of every question and muddies the ranking.
MAX_SECTION_CHARS = 1_800

# Chrome that every article carries. Indexing it answers nothing and only blurs
# the ranking.
BOILERPLATE_HEADINGS = {"Products", "Feedback", "Attachments", "Subscribe",
                        # A product/version list is not an answer. It is short,
                        # so length normalisation favours it, and left in it
                        # wins first place over the section that does answer.
                        "Environment"}

# Lines that come from the page chrome. They stick to the top of the body and
# pollute the (intro) section.
NOISE_LINES = ("Cookie Settings", "Powered by", "thumb_up", "thumb_down",
               "Show More", "Show Less")
# Whole lines that are page chrome: the search box, the feedback widget.
# Matched as whole lines -- "search" inside an instruction stays.
NOISE_EXACT = {"search", "cancel", "-->", "search -->", "yes", "no",
               "was this article helpful?", "helpful?"}

# The articles are English and the questions arrive in Korean. spec_index's
# dictionary is tuned to API vocabulary and carries no failure or procedure
# words; this fills that gap. Without it, "인증서가 만료됐을 때 어떻게 교체해?"
# matches on the single token vCenter.
KB_TERMS = {
    "업그레이드": "upgrade upgrading", "업데이트": "update patch",
    "올려": "upgrade update", "올리": "upgrade update", "올린": "upgrade update",
    "패치": "patch", "설치": "install installation", "배포": "deploy deployment",
    # "NSX Edge 노드 재배포" opened "Deploy an NSX Edge Cluster" on 배포 alone; the page is "Redeploy an NSX Edge Node" (#632).
    "재배포": "redeploy redeployment",
    # "Windows VM 에 VMware Tools 수동 설치 절차" ranked the silent-install
    # page over "Manually Install VMware Tools on Windows" (2026-10-16).
    "수동": "manual manually", "자동": "automatic automatically silent",
    # Physical-layer manuals (Lenovo, NVIDIA vGPU, Arista; 2026-10-16).
    # expand_kb_terms matches the sentence as typed, so spaced and packed
    # spellings are both listed.
    "전원 공급": "power supply", "전원공급": "power supply",
    "파워 서플라이": "power supply", "파워서플라이": "power supply", "psu": "power supply",
    "팬": "fan fans", "시스템 팬": "system fan", "시스템팬": "system fan", "메모리 모듈": "memory module", "메모리모듈": "memory module", "dimm": "memory module",
    "드라이브": "drive drives", "라이저": "riser", "보드": "board",
    "시스템 보드": "system board", "시스템보드": "system board",
    "케이블": "cable cabling", "레일": "rail rails",
    "분해": "disassemble disassembly removal", "조립": "assemble assembly install",
    "탈거": "remove removal", "장착": "install installation", "꽂": "install insert",
    "이벤트 코드": "event code", "이벤트코드": "event code",
    "경고 코드": "event code", "경고코드": "event code",
    "진단": "diagnostic diagnostics troubleshooting", "표시등": "led leds",
    "깜박": "blinking flashing", "주황": "amber", "노란": "amber yellow",
    "온도": "temperature thermal", "과열": "overheat thermal temperature",
    "전압": "voltage", "시리얼": "serial number",
    "그래픽": "graphics gpu display",
    "프로파일": "profile profiles type",
    "포트 채널": "port-channel lag lacp", "포트채널": "port-channel lag lacp",
    "업링크": "uplink uplinks", "트랜시버": "transceiver optics sfp qsfp",
    "이웃": "neighbor neighbour lldp",
    # Both spellings: expand_kb_terms sees the sentence as typed, phrases_in
    # sees it with the spaces removed (a two-word expansion is also a title
    # phrase: "Power on and power off problems").
    "안 켜": "power on", "안켜": "power on", "켜지지 않": "power on", "켜지지않": "power on",
    "부팅이 안": "power on", "부팅이안": "power on", "부팅 안": "power on", "부팅안": "power on",
    "부팅되지 않": "power on", "부팅되지않": "power on",
    "고장": "failure failed problem", "소음": "noise fan", "냉각": "cooling thermal fan",
    "오류가 나": "error problem", "오류가 발생": "error problem", "에러가 나": "error problem",
    "메모리": "memory", "모니터": "monitor video", "디스플레이": "display video", "키보드": "keyboard",
    "이더넷": "ethernet network", "네트워크 카드": "ethernet adapter", "광모듈": "transceiver optics",
    "사양": "specifications specification spec", "스펙": "specifications spec",
    "어댑터": "adapter card", "프로세서": "processor cpu", "매니저": "manager",
    "콘솔": "console serial", "관리 포트": "management port", "관리포트": "management port",
    "로그 경로": "log file location", "로그 파일": "log file", "로그 위치": "log file location",
    "경로": "path location", "위치": "location",
    # The manual says "vSphere Kubernetes Service", people say VKS/TKr.
    "vks": "vsphere kubernetes service", "tkr": "kubernetes release tkr",
    "어디서": "location where", "어디에": "location where", "어디 있": "location where", "어디있": "location where",
    "접지": "ground grounding", "랙 마운트": "rack mount", "랙마운트": "rack mount", "랙에 설치": "rack mount",
    "마이그레이션": "migration migrate", "순서": "sequence order",
    "절차": "procedure process", "단계": "step stage",
    "사전점검": "precheck prerequisite", "점검": "check validation",
    "요구사항": "requirement requirements prerequisite", "요건": "requirement requirements",
    # "Right-sizing 권장 사항을 문서로" opened a transport-node page: the
    # manual says rightsizing/rightsize, and 권장 사항 is a recommendation
    # (159 demo, 2026-10-20). Operations' capacity words.
    # "Content ID mismatch 해결 방법" went to the content-library KB 426373:
    # the articles say CID/parentCID (KB 368913, 345254; issue #24).
    "content id": "cid parentcid", "contentid": "cid parentcid",
    # "디스크 통합 방법" opened a vSAN disk-metrics page (QA on #27): the
    # articles say consolidate / consolidation.
    "디스크 통합": "consolidate consolidation snapshot disks", "디스크통합": "consolidate consolidation snapshot disks",
    "스냅샷 통합": "consolidate consolidation snapshot", "스냅샷통합": "consolidate consolidation snapshot",
    # "통합 필요 알람 어떻게 해결해?" is the Consolidation Needed alarm (QA2 on #27).
    "통합 필요": "consolidation needed", "통합필요": "consolidation needed",
    "콘텐츠 id": "cid parentcid", "컨텐츠 id": "cid parentcid",
    "right-sizing": "rightsizing rightsize", "right sizing": "rightsizing rightsize",
    "right-size": "rightsizing rightsize", "라이트사이징": "rightsizing rightsize",
    "라이트 사이징": "rightsizing rightsize", "사이징": "sizing rightsizing",
    "권장 사항": "recommendation recommendations", "권장사항": "recommendation recommendations",
    "권고": "recommendation recommendations",
    "회수": "reclaim reclaimable reclamation", "과다 할당": "oversized", "과대": "oversized",
    "과소": "undersized", "자원 할당": "resource allocation", "리소스 할당": "resource allocation",
    # "전면 패널 LED", "후면 포트": headings say Front-operator-panel, Front Indicators, Rear (2026-10-19).
    # "앞면·뒷면" are the same sides in everyday words (#511: "Arista 7050 앞면 LED 의미").
    "전면": "front", "후면": "rear", "앞면": "front", "뒷면": "rear", "패널": "panel", "조작 패널": "operator panel", "조작패널": "operator panel",
    "호환": "compatibility compatible interoperability",
    "인증서": "certificate certificates ssl", "서명": "signature signing",
    # A Korean verbal noun is one word for both English forms, and the
    # manual titles its pages with the gerund ("Replacing NSX
    # Certificates") while KB articles use the imperative ("Replace
    # Expired Certificates"). Expanding to only one of them loses half
    # the corpus.
    "알고리즘": "algorithm", "만료": "expired expiration expiry",
    "교체": "replace replacement replacing", "갱신": "renew renewal renewing",
    "라이선스": "license licensing licenses", "할당": "assign assignment",
    "등록": "register registration", "해제": "unregister remove",
    "백업": "backup backups", "복구": "restore recovery restored restoring",
    "스냅샷": "snapshot snapshots", "데이터스토어": "datastore",
    "스토리지": "storage", "디스크": "disk", "공간": "space capacity",
    "부족": "full insufficient low", "가득": "full exhausted capacity",
    "꽉": "full exhausted capacity", "차면": "full",
    "실패": "fail failed failure fails", "오류": "error", "에러": "error",
    "문제": "issue problem", "이슈": "issue issues",
    "알려진": "known", "증상": "symptom symptoms", "원인": "cause",
    "해결": "resolution resolve fix workaround",
    # 조치 is "what to do about it", not the word "action": with "action" added, "세그먼트 삭제 실패 조치" opened the
    # NSX Actions page "Troubleshooting Failed Delete Unused Snapshots Action Status" (#328).
    "조치": "workaround",
    "우회": "workaround", "트러블": "troubleshoot troubleshooting",
    "느려": "slow performance", "지연": "latency delay",
    "연결": "connection connect connectivity", "끊": "disconnect disconnected",
    "시간초과": "timeout", "타임아웃": "timeout",
    "권한": "permission privilege", "계정": "account", "암호": "password",
    "인증": "authentication authenticate", "도메인": "domain",
    "서비스": "service services", "재시작": "restart", "기동": "start startup",
    # hostd and vpxa are the ESXi management agents (KB 320280): "hostd 재시작
    # 방법" opened "Start a Workload Domain" (157, 2026-10-26).
    "hostd": "management agents", "vpxa": "management agents",
    "로그": "log logs", "디버그": "debug",
    "오래": "long old aged", "며칠": "days", "얼마나": "how long how much",
    "기간": "period duration retention", "보관": "retention keep retain",
    "유지": "keep retain maintain", "언제": "when",
    "호스트": "host esxi", "클러스터": "cluster", "가상머신": "virtual machine vm",
    "하드웨어": "hardware", "펌웨어": "firmware", "버전": "version",
    "빌드": "build", "네트워크": "network networking", "포트": "port",
    # "VMware Tools 버전 매핑표" found no page: the product titles it "Build numbers and versions" (KB 86165), which
    # "빌드 번호 매핑표" reached through "build" and "번호" but "버전 매핑표" did not. Only with Tools in front: a bare
    # 버전 매핑표 would pull this page into "하드웨어 버전 매핑표" (A's note on #405).
    "tools 버전 매핑표": "build numbers versions", "tools 버전매핑표": "build numbers versions",
    # "MTU 권장값" found no page: the manual's page is "Guidance to Set Maximum Transmission Unit" (#396).
    # The vSphere pages that change it are titled with jumbo frames, not MTU (#415: "MTU 값 변경 절차" kept opening the NSX
    # guidance page because only that title said "Maximum Transmission Unit"). 점보 alone had no English side at all.
    "점보 프레임": "jumbo frames", "점보프레임": "jumbo frames",
    # The vSphere 9.0 Availability and Resource Management pages' own names for these settings. Without them "DRS 자동화 수준
    # 설정 방법" had only "drs" and "configure" to search with. Whole names, not the single words: "하트비트" alone is also a
    # BFD and an NSX Edge matter, "우선순위" a firewall rule's.
    "자동화 수준": "automation level", "자동화수준": "automation level",
    "하트비트 데이터스토어": "heartbeat datastores", "하트비트데이터스토어": "heartbeat datastores",
    "재시작 우선순위": "restart priority", "재시작 우선 순위": "restart priority",
    "격리 응답": "isolation response", "마이그레이션 임계값": "migration threshold",
    "메모리 티어링": "memory tiering", "메모리 계층화": "memory tiering",
    "반선호도 규칙": "anti affinity rule",
    "fault tolerance 요구 사항": "requirements", "fault tolerance 켜": "turn on",
    # #520: "알림 정의 best practice" searched "알림" as notification and nothing as definition, and its first hit was a
    # vCenter snapshot "best practice" KB; the page is "Alert Definition Best Practices" (p.4639). The subject is said in
    # the docs' own words. "모범 사례" itself is not mapped: as "best practices" it outranked the subject ("vSAN 암호화
    # 모범사례" took a Python client page over p.3023 Design Considerations for vSAN Data-At-Rest Encryption).
    "알림 정의": "alert definition definitions", "알림정의": "alert definition definitions",
    "경보 정의": "alert definition definitions", "경보정의": "alert definition definitions",
    # Only after a definition word: "Alert Definition Best Practices" is the one best-practice page an alert sentence
    # means, and the bare phrase is not mapped (above).
    "정의 모범 사례": "definition best practices", "정의 모범사례": "definition best practices",
    "정의 베스트 프랙티스": "definition best practices", "정의 베스트프랙티스": "definition best practices",
    "정의모범사례": "definition best practices",
    # An alert's best practice without the word 정의 is the same page ("알람 모범 사례 보여줘" took a Python client page).
    "알림 모범 사례": "alert definition best practices", "알림모범사례": "alert definition best practices",
    "알림 베스트 프랙티스": "alert definition best practices", "알림베스트프랙티스": "alert definition best practices",
    "알람 모범 사례": "alert definition best practices", "알람모범사례": "alert definition best practices",
    "알람 베스트 프랙티스": "alert definition best practices", "알람베스트프랙티스": "alert definition best practices",
    "경보 모범 사례": "alert definition best practices", "경보모범사례": "alert definition best practices",
    "경보 베스트 프랙티스": "alert definition best practices", "경보베스트프랙티스": "alert definition best practices",
    # The password one only as the whole phrase: "비밀번호 관리" alone moved "NSX Compute Manager 가 VCF 비밀번호 관리에서
    # Disconnected 로 나오는 원인" off its page (p.4185 Remediate Passwords) to the management options.
    "비밀번호 관리 모범 사례": "password management recommendations", "비밀번호 관리 모범사례": "password management recommendations",
    "비밀번호 관리 best practice": "password management recommendations",
    "패스워드 관리 모범 사례": "password management recommendations", "패스워드 관리 best practice": "password management recommendations",
    "mtu 권장값": "maximum transmission unit guidance recommended", "mtu 권장 값": "maximum transmission unit guidance recommended",
    "방화벽": "firewall", "인벤토리": "inventory", "전원": "power",
    # (#463) The vDefend pages say "distributed firewall"; "DFW 규칙 추가하는 법" matched nothing on "dfw".
    "dfw": "distributed firewall", "분산 방화벽": "distributed firewall", "분산방화벽": "distributed firewall",
    # A's review of #466: "제외 목록" was a manual hint with no English, so "분산 방화벽 제외 목록 설정" missed the
    # bundle's "Manage a Firewall Exclusion List" and took KB 380439 (Edge VMs under DFW after an upgrade).
    "제외 목록": "exclusion list", "제외목록": "exclusion list",
    # VCF 9.1 documentation vocabulary -- the product docs use these words
    # in their headings, and a question that names the concept in Korean
    # matched nothing but "vcenter" before.
    "워크로드도메인": "workload domain", "워크로드": "workload",
    "관리도메인": "management domain",
    "활성화": "enable activate activation enabling activating",
    "비활성화": "disable deactivate disabling",
    "커미셔닝": "commission commissioning", "커미션": "commission commissioning",
    "디커미션": "decommission decommissioning", "다시시작": "restart start startup",
    "기동순서": "startup start sequence", "종료순서": "shutdown sequence",
    "생성": "create creating creation", "만드": "create creating",
    "추가": "add adding expand",
    "구성": "configure configuration configuring setup",
    "설정": "configure configuration settings set up setup",
    "모드": "mode", "소프트웨어": "software", "디포": "depot",
    "다운로드": "download", "바이너리": "binaries binary", "프록시": "proxy",
    "삭제": "delete remove decommission",
    "제거": "remove removal decommission undeploy", "강제": "force forced", "강제로": "force forced",
    "확장": "expand expansion scale add",
    "축소": "shrink remove", "비밀번호": "password passwords",
    "패스워드": "password passwords", "순환": "rotate rotation rotating",
    "로테이션": "rotate rotation", "만료전": "expiring",
    "사전": "pre prerequisite", "프리체크": "precheck",
    "모니터링": "monitor monitoring", "알람": "alarm alarms alert",
    "경보": "alarm alert alerts", "알림": "notification alert",
    "스트레치": "stretch stretched", "페일오버": "failover",
    "가용성": "availability ha", "복제": "replication replicate",
    "재해복구": "disaster recovery", "종료": "shutdown shutting stop",
    "중지": "stop", "시작": "start starting startup", "부팅": "boot startup power-on",
    "배치": "placement deploy", "템플릿": "template",
    "네트워크풀": "network pool", "풀": "pool",
    "라우팅": "routing route", "스위치": "switch", "분산스위치": "distributed switch vds", "분산 스위치": "distributed switch vds",
    "포트그룹": "port group portgroup", "세그먼트": "segment",
    # "MTU 값 변경 절차나 방법 알려줘" 가 "찾지 못했습니다" 였다(159 11-10): "변경" 이 change modify 로 풀려 호스트 이름 변경 문서가 1위가 되고, MTU 낱말이 없어
    # 주제 확인에 거두어졌다. MTU 를 바꾸라는 해결 절차(KB 373460·318797 의 Resolution)는 묶음에 있다 — MTU 쪽 낱말을 함께 준다.
    "mtu 값 변경": "mtu maximum transmission unit vmkernel virtual switch jumbo frames", "mtu 변경": "mtu maximum transmission unit vmkernel virtual switch jumbo frames", "mtu 값 수정": "mtu maximum transmission unit vmkernel virtual switch jumbo frames", "mtu 수정": "mtu maximum transmission unit vmkernel virtual switch jumbo frames", "mtu 설정": "mtu maximum transmission unit vmkernel virtual switch jumbo frames", "mtu 값 설정": "mtu maximum transmission unit vmkernel virtual switch jumbo frames",
    # "T1 게이트웨이 생성" asks for the page titled "Create a Tier-1 Gateway" (#463): T0/T1 are the Tier-0/Tier-1 words.
    "t0 게이트웨이": "tier 0", "t1 게이트웨이": "tier 1", "t0게이트웨이": "tier 0", "t1게이트웨이": "tier 1",
    "티어": "tier", "게이트웨이": "gateway", "부하분산": "load balancer balancing",
    "로드밸런서": "load balancer", "엣지": "edge", "에지": "edge",
    # #463: NSX names typed in Korean passed through with no English gloss. "트랜스포트 존 설정 절차" was read only through the
    # "포트" inside "트랜스포트" (port) and went to Syslog setup, "BGP 네이버 설정 방법" kept one BGP word and went to VCF Operations,
    # and "IP 풀 설정 절차" went to the overlay configuration. A two-word gloss also serves as a title phrase (phrases_in):
    # "transport zone" is in the title "Create Transport Zones".
    "트랜스포트 존": "transport zone", "트랜스포트존": "transport zone",
    "트랜스포트 존 설정": "transport zone create creating", "트랜스포트존 설정": "transport zone create creating",
    "트랜스포트": "transport",
    "트랜스포트 노드": "transport node", "트랜스포트노드": "transport node",
    "엣지 노드": "edge node", "엣지노드": "edge node", "에지 노드": "edge node",
    "네이버": "neighbor neighbors", "ip 풀": "ip address pool", "ip풀": "ip address pool",
    # "세그먼트 만드는 방법": the manual's main page is "Create an NSX Segment"; "Creating a Child Segment" matched one more inflection of
    # "create" and came first.
    "세그먼트 만드": "segment create nsx", "세그먼트 만들": "segment create nsx", "세그먼트 생성": "segment create nsx", "세그먼트생성": "segment create nsx",
    # "엣지 노드 사양 요건": the manual calls an edge node's specification "NSX Edge VM System Requirements" (also used as a title phrase).
    "엣지 노드 사양": "edge vm system requirements", "엣지노드 사양": "edge vm system requirements", "엣지노드사양": "edge vm system requirements", "엣지 사양": "edge vm system requirements",
    # The same page when it is written 에지/Edge or "요구 사양" (#487 QA P3: "에지 노드 사양 알려줘" went to p.3851).
    "에지 노드 사양": "edge vm system requirements", "에지노드 사양": "edge vm system requirements", "에지노드사양": "edge vm system requirements",
    "에지 사양": "edge vm system requirements", "edge 노드 사양": "edge vm system requirements", "edge노드 사양": "edge vm system requirements",
    "엣지 노드 요구 사양": "edge vm system requirements", "에지 노드 요구 사양": "edge vm system requirements", "edge 노드 요구 사양": "edge vm system requirements",
    "세그먼트 추가": "segment create nsx",
    # 증상 문장 (2026-10-12, NSX KB 2차: "터널이 안 떠", "계정이 잠겼어")
    # Keys match the sentence as typed, so a two-word term is listed both
    # with and without its space ("지식 베이스" / "지식베이스").
    "지식베이스": "knowledge base", "지식 베이스": "knowledge base",
    "데이터소스": "data source", "데이터 소스": "data source", "패스스루": "passthrough",
    # "DL VM" is how the KB titles abbreviate it (KB 426373), so the term
    # carries both spellings (2026-10-13, VMware Tools / PAIF referenced KBs).
    "딥러닝": "deep learning dl", "모델엔드포인트": "model endpoint", "모델 엔드포인트": "model endpoint",
    "콘텐츠라이브러리": "content library libraries", "콘텐츠 라이브러리": "content library libraries",
    # VMware Tools release notes sections (2026-10-13): the section names
    # are the English headings, so the Korean question has to reach them.
    "새로운기능": "what new", "새로운 기능": "what new", "새기능": "what new",
    "신기능": "what new", "드라이버": "driver drivers", "윈도우": "windows",
    "바뀐것": "what new", "바뀐 것": "what new", "바뀐점": "what new", "바뀐 점": "what new",
    "변경사항": "what new", "변경 사항": "what new", "달라진": "what new",
    "지원종료": "end support", "지원 종료": "end support",
    "지원중단": "end support deprecated", "지원 중단": "end support deprecated",
    "호환성": "compatibility", "상호운용": "interoperability",
    "상호 운용": "interoperability",
    "컨텐츠라이브러리": "content library libraries", "컨텐츠 라이브러리": "content library libraries",
    "릴리스노트": "release notes", "릴리스 노트": "release notes",
    "릴리즈노트": "release notes", "릴리즈 노트": "release notes",
    "해결된문제": "resolved issues fixed", "해결된 문제": "resolved issues fixed",
    "터널": "tunnel tunnels", "안떠": "not come up down", "안 떠": "not come up down",
    "안뜨": "not come up down",
    "안올라": "not come up down", "잠겼": "locked lockout", "잠김": "locked lockout",
    "잠겨": "locked lockout", "끊겨": "drop drops down", "끊김": "drop drops down",
    # Showcase F3 rehearsal (159, 2026-10-22): "SSO 계정 잠금 해제 방법" opened a licence page; the
    # articles say "unlock" (KB 326186). Not "로그인 실패" -> "failed login attempts": tried, and it
    # sent "SSO 로그인 실패 해결 방법" to a DFW IPFIX page -- the gateway sends that follow-up to the
    # KB the logs answer named instead.
    "잠금해제": "unlock", "잠금 해제": "unlock",
    "전송노드": "transport node", "오버레이": "overlay",
    "스토리지정책": "storage policy", "정책": "policy policies",
    "용량": "capacity", "성능": "performance",
    "라이프사이클": "lifecycle", "수명주기": "lifecycle",
    "이미지": "image", "번들": "bundle bundles",
    "오프라인": "offline", "에어갭": "air gap airgap offline",
    "저장소": "depot repository",
    "감사": "audit", "로그인": "login sign in", "싱글사인온": "single sign on sso",
    "아이덴티티": "identity", "브로커": "broker", "토큰": "token",
    "테넌트": "tenant", "조직": "organization org", "프로젝트": "project",
    "네임스페이스": "namespace", "슈퍼바이저": "supervisor",
    "쿠버네티스": "kubernetes", "컨테이너": "container",
    "자동화": "automation", "오케스트레이터": "orchestrator",
    "플릿": "fleet", "인스턴스": "instance", "어플라이언스": "appliance",
    "장애": "failure outage fault", "장애조치": "failover",
    "지원": "support supported", "제한": "limit limitation limits",
    "최대": "maximum", "최소": "minimum",
    "차이": "difference compare", "비교": "compare comparison",
    "개념": "overview concept about", "개요": "overview introduction",
    "아키텍처": "architecture", "설계": "design",
    "검증": "validate validation verify", "확인": "verify check view",
    "보기": "view", "조회": "view get list",
    # Design questions on NSX: "엣지 클러스터를 워크로드 도메인별로 분리해야
    # 해, 공유해도 돼?" wants the Edge Cluster Detailed Design page.
    "분리": "dedicated separate", "공유": "shared share sharing",
    "엣지클러스터": "edge cluster", "edge클러스터": "edge cluster",
    "에지클러스터": "edge cluster", "모델": "model", "패턴": "pattern",
    "외부연결": "external connectivity", "외부": "external",
    "트랜짓": "transit", "vpc": "vpc virtual private cloud",
    # vSAN policy words (2026-10-07): "FTT=2 RAID-6로 바꾸는 절차" tied
    # three pages at the threshold; the policy pages say "failures to
    # tolerate" and "erasure coding" where the question says FTT and RAID-6.
    "변경": "change modify", "바꾸": "change modify", "바꿀": "change modify",
    "ftt": "ftt failures tolerate", "raid-6": "raid-6 erasure coding",
    "raid-5": "raid-5 erasure coding", "raid-1": "raid-1 mirroring",
    "미러링": "mirroring", "이레이저": "erasure coding",
    # vSAN data reduction (#320). "중복제거" is not "복제" + "제거" and "데이터 축소" is not "축소" (shrink):
    # without these keys the sentence asked for the pages that remove a host or clone a VM (159 11-05, #301/#320).
    # The English side is spec_index.KO_TERMS' (#303), measured there against the loaded KB.
    "중복제거": "deduplication dedup", "중복 제거": "deduplication dedup",
    "데이터 축소": "efficiency reduction", "데이터축소": "efficiency reduction",
    # (#328) Words the glossary lacked. "폴트 도메인" (vSAN fault domain) had no key, so the sentence was read as
    # "domain" plus its trouble words and opened a backup-key article; a bare "Tools" is the manual's VMware Tools
    # (with "VMware" in front it already was), not vCenter's upgrade pages that fail.
    "폴트 도메인": "fault domain", "폴트도메인": "fault domain",
    "장애 도메인": "fault domain", "장애도메인": "fault domain",
    "tools": "vmware tools",
    # (#395, B's "VM 파일 잠금 걸린 호스트 찾는 방법") 파일 잠금 -> file lock: the page is "Investigating Virtual Machine file locks
    # on ESXi Host(s)" (KB 314365), 5th of the pages; lock / locks / locked are 0.94% / 0.54% / 0.49% of the sections. Only the
    # file's lock: a bare 잠금 is also an account lockout (계정 잠금 임계값), lockdown mode (잠금 모드) and 잠금 해제 (unlock), and
    # a key for it moved 25 of the 49 sentences that say it.
    "파일 잠금": "file lock locks locked", "파일잠금": "file lock locks locked",
    # (#395/#397, B's 119 document questions, 2026-11-09) Words the glossary lacked, each measured against the loaded
    # vCenter index with the docs tooling scripts/ko_glossary.py propose (share of sections; the rarest word that names the
    # thing, none above the 5% line): 분실/잊어버 -> KB 323617/321369 (was an Edge-cluster page / a roadmap refusal),
    # 관리 에이전트 -> KB 320280 (was "Start vSAN and the ESX Hosts"), 카운터 -> KB 341594 and 슈퍼 메트릭 내보내기 ->
    # "Exporting and Importing a Super Metric" (both were "찾지 못했습니다"), 지우 -> KB 388665. Not "reset" for 분실,
    # "dropped" for 카운터 or "stale/hung" for 지우: a sentence word is not the article's answer word (#301).
    "분실": "lost forgotten forgot", "잊어버": "lost forgotten forgot",
    "관리 에이전트": "management agents hostd vpxa", "관리에이전트": "management agents hostd vpxa",
    "카운터": "counter counters", "내보내기": "export exporting", "가져오기": "import importing",
    "패킷 캡처": "packet capture pktcap", "패킷캡처": "packet capture pktcap",
    "슈퍼 메트릭": "super metric", "슈퍼메트릭": "super metric",
    "매핑": "mapping", "지우": "clear",
    # (#395, B's 11-10 case) "VCF 보안취약점 패치 방법 알려줘" opened "About VCF Automation Applications": the only word that
    # reached the index was VCF (47% of the sections). 취약점 is vulnerability / VMSA (the advisory id the KBs are named by),
    # 0.15% / 0.10% of the sections; "security" (8.4%) and "advisory" (0.05%, the same pages) are left out.
    "취약점": "vulnerability vulnerabilities vmsa",
    # (#395, B's 11-11 cases) Action words the glossary lacked, measured against the loaded vCenter index (share of sections,
    # kb._postings): 응답 없는 VM -> unresponsive 0.38% and 강제로 끄 -> powering 0.75% / poweroff 0.06% open KB 308457
    # "Powering off an unresponsive virtual machine" (was the STS signing-certificate page); 재시작된 -> restarted 0.48% opens
    # KB 316525 "Determining which VMs were restarted during HA failover" (was an NSX Edge HA page); 지원 번들 -> gathering
    # 0.17% / gather 0.35% opens KB 408731 "Gathering support bundle for Private AI Services" (was "Import a CA Trust Bundle");
    # 다시 생성 -> regenerate 0.31% opens KB 318767 (was a custom web certificate page); 대역폭 -> bandwidth 1.65%; 가상 디스크
    # -> vmdk 0.67%. Left out on purpose, measured: "power off" (power 7.9%), "support" (14.8%), "virtual" (22.8%); 늘리 ->
    # increase sent "VM 메모리/CPU/VMDK 늘리는 방법" to the vCenter appliance disk KB 316602; 찾는 방법 -> identify sent
    # "VM IP 주소 찾는 방법" and "고아 VM 찾는 방법", which found nothing before, to an uplink article; 옮기 -> migrate moved
    # datastore and maintenance-mode questions to "Migrate Content Library Images". Those cases stay with the ranking (#395).
    # 응답 없는 VM only: a host "not responding" is not the VM article, and "응답 없는 호스트 목록" went to it.
    "응답 없는 vm": "unresponsive", "응답없는 vm": "unresponsive", "응답 없는 가상": "unresponsive",
    "강제로 끄": "powering poweroff", "강제 종료": "powering poweroff", "강제종료": "powering poweroff",
    # 재시작된 VM only (A's review of #554): on every sentence it sent "재시작된 서비스 확인" from KB 344633 (stop, start or
    # restart vCenter services) to "Restart Clusters in a Workload Domain".
    "재시작된 vm": "restarted", "재시작된 가상": "restarted",
    "지원 번들": "gathering gather", "지원번들": "gathering gather",
    "다시 생성": "regenerate regenerating", "재생성": "regenerate regenerating",
    "대역폭": "bandwidth", "가상 디스크": "vmdk", "가상디스크": "vmdk",
    # (#530 F8) "리소스 풀 생성 방법" searched "pool" alone and opened p.3226 Create an IP Pool for Tunnel Endpoint IP Addresses;
    # the vSphere page is p.8862 Creating and Configuring Resource Pools.
    "리소스 풀": "resource pool pools", "리소스풀": "resource pool pools",
    # (#691 QA F691-2, #655 K-44) "만들어"/"만들기" are 만+들, and the glossary has "만드" only: "리소스 풀은 어떻게 만들어?" and
    # "리소스 풀 만들기 절차" searched no create word of their own and opened p.3226 Create an IP Pool for Tunnel Endpoint IP
    # Addresses. Keyed with the noun, as "세그먼트 만들" is: a bare "만들" -> create, measured on NSX, sent "인증서 서명 요청
    # 만들기" from p.3753 (the CSR page) to p.3754 Self-Signed and "스냅샷 만들기" from the hand-over to vCenter to p.8811.
    "리소스 풀 만들": "create creating", "리소스풀 만들": "create creating",
    "리소스 풀은 어떻게 만들": "create creating", "리소스풀은 어떻게 만들": "create creating",
    # (#653) The pages say "Witness Host": "감시 호스트 교체 방법" opened KB 322249 / p.3851 over p.2923 Replace the Witness Host.
    "감시 호스트": "witness host", "감시호스트": "witness host",
    # (#653) VDS upgrades only: p.2620 is titled "Upgrade vSphere Distributed Switch Versions" and never says VDS. On every
    # sentence with "vds", measured: "VDS 생성 방법" left KB 312645 (Create New NVDS/VDS) for p.2687 Create a New Workload
    # Domain, and the MTU / rollback / status sentences moved to pages no nearer.
    "vds 업그레이드": "distributed switch", "vds 버전": "distributed switch",
    # (#1170 Q-5) The index does not stem and the article says "flaps" (KB 322408 "... troubleshooting BGP session flaps ..."):
    # "BGP 세션이 계속 flap 해" opened p.3098, what a changed ASN does to a session. Given with BGP only (_held_back_terms).
    "flap": "flaps flapping", "플랩": "flap flaps flapping", "플래핑": "flap flaps flapping",
    # (#1170 Q-5) 암호화 alone is every encryption page, vSAN's first: a VM's is "Encrypt an Existing Virtual Machine or Disk".
    # Keyed with the VM, so "vSAN 암호화" and "VM 스토리지 정책 암호화" keep their pages, and given only to a sentence that is nothing
    # but how a VM is encrypted or decrypted (vm_encryption_asked).
    "vm 암호화": "encrypt encrypted virtual machine", "vm을 암호화": "encrypt encrypted virtual machine",
    "vm 을 암호화": "encrypt encrypted virtual machine", "vm를 암호화": "encrypt encrypted virtual machine",
    "가상 머신 암호화": "encrypt encrypted virtual machine", "가상머신 암호화": "encrypt encrypted virtual machine",
    "가상 머신을 암호화": "encrypt encrypted virtual machine", "가상머신을 암호화": "encrypt encrypted virtual machine",
    # N-VDS is NSX's own switch, not a vSphere Distributed Switch: these longer keys keep the two above off it (_LETTERS_INSIDE).
    # They add no word of their own -- "nvds" added here sent "NVDS 업그레이드 방법" (nothing found) to KB 312645.
    "n-vds 업그레이드": "", "nvds 업그레이드": "", "n-vds 버전": "", "nvds 버전": "",
}
# The manual says a gateway is "added" ("Add an NSX Tier-1 Gateway"), not "created", so "add" is given only to sentences that create a
# T0/T1 gateway. Given to every "게이트웨이 생성", "트랜짓 게이트웨이 생성 방법" and "VPC 게이트웨이 만드는 방법" went to the IPSec VPN session
# pages (p.3340, p.3335); given to every "생성", "게이트웨이 삭제 방법" went to adding a VPN service (#460, #463 QA).
for _tier in ("t0", "t1", "tier0", "tier1", "tier-0", "tier-1", "tier 0", "tier 1", "티어0", "티어1", "티어 0", "티어 1"):
    for _head in ("", " "):
        for _gap in ("", " "):
            for _verb in ("생성", "만드", "만들", "추가"):
                KB_TERMS[f"{_tier}{_head}게이트웨이{_gap}{_verb}"] = "gateway create creating creation add adding"
_KB_TERMS_BY_LENGTH = tuple(sorted(KB_TERMS, key=len, reverse=True))
# Terms given only to a sentence that asks how to do something (#487 admin re-QA, P2-1). "BGP 네이버 설정 방법" needs the
# manual's "neighbor" to reach Configure BGP; "BGP 네이버 다운됐어" / "다운 조치" / "안 올라와" are about the peers of this
# environment, and with "neighbor neighbors" added they left the bgp_neighbors table for p.3444, a configuration page --
# "BGP 네이버 다운 원인" lost KB 434080 to p.3098 the same way.
_HOW_TO_TERMS = frozenset({"네이버"})
# The edge-node size words name the requirements page; a sentence that changes the size is not asking for them (P3-1:
# "엣지 노드 사양 변경 방법" lost p.3859 Redeploy an NSX Edge Node, which changes the form factor, to p.3262).
_EDGE_SPEC_TERMS = frozenset(k for k, v in KB_TERMS.items() if v == "edge vm system requirements")
_SIZE_CHANGED = re.compile(r"사양\s*(?:을|를)?\s*(?:변경|바꾸|바꿔|늘리|늘려|줄이|줄여|업그레이드|올리|올려|키우|키워)")
# The Tier-0/1 "add" words are for creating one; a creation that failed is a problem to fix (P3-2: "T0 게이트웨이 생성이
# 안 돼" opened "Add an Existing Tier-1 Gateway to a Specific Edge Cluster" instead of "Create a Tier-0 Gateway").
_GATEWAY_ADD_TERMS = frozenset(k for k, v in KB_TERMS.items() if v == "gateway create creating creation add adding")


# The words that ask for a page about redeploying: the glossary term "재배포 → redeploy" is given only to a sentence that has one of them.
# A list of the words that must NOT get it (실패·안 돼 ...) lets every other word of the same meaning through (오류·에러·문제·이유), as
# 637R-1 found for the tails of 재배포; so the list is of what asks for a page, and cause or symptom wording is left out of it (#667 QA R667R-1).
_REDEPLOY_DOC_ASK = re.compile(
    r"방법|절차|순서|하는\s*법|하려|가이드|문서|매뉴얼|명령어|어떻게|어떡|요구\s*사항|api|"
    r"how|guide|manual|steps?|procedure|command", re.I)


# What 재배포 is said of, for it to ask for a page (#637 independent QA, R637-G1). As a document word at the end of ANY sentence,
# and "redeploy" on any sentence, the sentences about something else lost main's answer to whichever page says Deploy or Redeploy
# in its title: "Tier-0 재배포" (NSX: the Tier-0 table) opened p.2539 Redeploy VCF Identity Broker, "인증서 재배포" a Supervisor
# page, "OVA 재배포 방법" p.3943 Troubleshoot OVA over p.6686 Deploy the OVA, "웹 서버 VM 재배포" a Supervisor page over the VM
# table. So the list is of the things measured to have such a page: #632's Edge and transport nodes (p.3859), an NSX Manager node
# (p.3926) and a virtual machine written out (p.8388). Any other sentence is read as on main.
#
# Said of, not said anywhere (#637 independent QA 2, R637-G2): searched in the whole sentence, the list took a word that is a place
# or a modifier ("Edge 클러스터에 있는 Tier-0 재배포"), another product's manager node ("SDDC 매니저 노드"), letters inside a name
# ("ks-edge01") and "가상 머신" written apart, and those opened Deploy pages again. So the target is the object of 재배포: the noun
# phrase right before it (with 을/를/의), a word of its own (see below), the manager node NSX's, a transport node an Edge's. Korean
# only, and no list of what may not come before: an English branch that took the word anywhere, and a host's transport node kept
# out by the words before it ("ESXi 호스트의 transport node" passed), were the same fault once more (#695 review, R637-G3) -- English
# and a bare transport node read as on main.
_REDEPLOY_OBJECT = re.compile(
    # An Edge by the word, its node, VM or cluster ("Edge VM 재배포 절차", "엣지 클러스터 재배포 방법" have their pages too); an
    # Edge by its name (edge-01, edge-node-01), and a name that only holds the letters (ks-edge01, edge01) when it says 노드.
    r"(?:(?<![a-z0-9-])(?:edge|엣지|에지)(?![a-z0-9])(?:-[\w-]*\d[\w-]*)?"
    r"(?:\s*(?:노드|nodes?|vms?|클러스터|clusters?|transport\s*nodes?|트랜스포트\s*노드|전송\s*노드))?"
    r"|(?<![a-z0-9])[\w-]*edge[\w-]*\d[\w-]*\s*(?:노드|nodes?)"
    r"|nsx\s*(?:manager|매니저)\s*(?:노드|nodes?)"
    r"|가상머신)"
    r"\s*(?:들)?\s*(?:을|를|의)?\s*$", re.I)


# A gateway's edge is the gateway ("T0 게이트웨이 엣지 재배포" kept main's Tier-0 table only this way), and a redeploy refused --
# "재배포 없이 복구하는 방법", "재배포 하지 않고 해결" -- asks for anything but the redeploy page (R637-G2 neighbours).
_REDEPLOY_OF_A_GATEWAY = re.compile(r"(?:게이트웨이|gateway|(?<![a-z0-9])(?:t[01]|tier-?[01]))\s*(?:의\s*)?$", re.I)
_REDEPLOY_REFUSED = re.compile(r"^\s*(?:을|를)?\s*(?:없이|하지\s*않|안\s*하고|말고|대신)")


def redeploy_target(text: str) -> bool:
    """Whether some 재배포 in the sentence is said of an Edge (node), a transport node, an NSX Manager node or a virtual machine
    (see _REDEPLOY_OBJECT): the words right before it are one of them, not a gateway's, and the redeploy is not refused."""
    text = text or ""
    for m in re.finditer("재배포", text):
        before = _REDEPLOY_OBJECT.search(text[:m.start()])
        if before and not _REDEPLOY_OF_A_GATEWAY.search(text[:before.start()]) \
                and not _REDEPLOY_REFUSED.search(text[m.end():]):
            return True
    return False


# The page for an Edge node that is redeployed, failed to redeploy or is asked about before it is (#667 review R667-1·3, #655 K-30).
# The glossary term "재배포 -> redeploy" is held back from cause, symptom and permission sentences (_held_back_terms: with it NSX opened
# KB 435668, delete and recreate the Edge cluster for a TEP VLAN change), and without it the search kept main's wrong pages: vCenter
# "edge-01 재배포 실패했어?" p.3071 An Attempt to Create a Virtual Machine Fails, "Edge 노드 재배포해도 돼?" p.1386 Edge Core Service
# Design, NSX "엣지 재배포 매뉴얼"/"edge-01 재배포해야 돼?" KB 435668. p.3859 is the page those questions need: its prerequisites
# (Configuration State = Success), when a node can be redeployed (node_deployment_state MPA Disconnected) and error 78006.
# Searched by the page's own title as host_connection_hint does -- not a new glossary word, which every 재배포 sentence would get.
EDGE_REDEPLOY_HINT = "Redeploy an NSX Edge Node"
_EDGE_WORD = re.compile(r"edge|엣지|에지", re.I)
_EDGE_GROUP = re.compile(r"클러스터|cluster", re.I)


def edge_redeploy_hint(text: str) -> str:
    """EDGE_REDEPLOY_HINT when a document question's 재배포 is said of one Edge node (not its cluster, a gateway's edge, or a redeploy
    refused -- the same reading as redeploy_target), else ""."""
    text = text or ""
    if "재배포" not in text or not wants_kb(text):
        return ""
    for m in re.finditer("재배포", text):
        before = _REDEPLOY_OBJECT.search(text[:m.start()])
        if (before and _EDGE_WORD.search(before.group(0)) and not _EDGE_GROUP.search(before.group(0))
                and not _REDEPLOY_OF_A_GATEWAY.search(text[:before.start()])
                and not _REDEPLOY_REFUSED.search(text[m.end():])):
            return EDGE_REDEPLOY_HINT
    return ""


# (#768 G-02, #830) "vCenter 로그 번들 어디서 받아?" opened KB 326327 (suspending a VM), "… 다운로드는 어디서 해?" the VCF Operations
# support bundle page: the bundles carry no page on a vCenter support bundle, and p.8928 "Export Diagnostic Data" is an ESXi
# host's. The operations memo's vCenter log section says the three places (vSphere Client Export System Logs, VAMI Create
# Support Bundle, vc-support) in a section of its own, and this whole sentence -- vCenter (or VCSA) + a log / support /
# diagnostic bundle + where / how it is got -- opens that section as its page reference does ("<title> (p.1) 보여줘"), and
# only where that memo is loaded (the NSX bundle has none). #831 review R831-1: added to the search as a hint, the title
# chose the right section but the excerpt was its vpxd.log row -- the three places came only with "나머지 보여줘".
SUPPORT_BUNDLE_HINT = "vCenter 지원 번들 받는 곳"
_SUPPORT_BUNDLE = re.compile(
    # The verb's ending is a few syllables and the sentence ends there (#831 review R831-3: "받아서분석해" was two clauses).
    # A past ending asks who got one and when, which the logs answer (#831 review R831b P2-1: "어떻게 수집됐어?").
    r"^\s*(?:vcenter(?:\s*server)?(?:\s*appliance)?|vcsa)(?:\s*서버)?(?:\s*의)?\s*"
    r"(?:(?:로그|지원|진단)\s*번들|(?:support|log|diagnostic)\s*bundles?)"
    r"(?:\s*(?:은|는|을|를))?\s*"
    r"(?:(?:(?:다운로드|내려받기)(?:는|를)?\s*)?어디(?:서|에서)\s*(?:받|다운로드|내려받|구하|구해|만들|생성)(?![가-힣]{0,3}[았었였됐했셨졌])[가-힣]{0,4}(?![가-힣])"
    r"|(?:다운로드는|다운로드를)\s*어디(?:서|에서)\s*(?:해|하)[가-힣]{0,3}(?![가-힣])"
    r"|(?:받는|내려받는|다운로드\s*받는|다운로드하는|수집하는|수집|생성하는|생성|만드는)\s*(?:방법|법|절차)(?:이|은|는)?"
    r"|어떻게\s*(?:받|다운로드|내려받|수집|생성|만들)(?![가-힣]{0,3}[았었였됐했셨졌])[가-힣]{0,4}(?![가-힣]))"
    r"(?:\s*(?:좀|알려\s*줘|알려\s*주세요|알려줄래|뭐야|이야|인가요|있어|돼|되나요|해|해야\s*해|해야\s*돼))*\s*[?.!~？]*\s*$", re.I)


def support_bundle_hint(text: str) -> str:
    """SUPPORT_BUNDLE_HINT (the memo section's title) when the whole sentence asks where / how a vCenter support (log) bundle is
    got, else ""."""
    return SUPPORT_BUNDLE_HINT if _SUPPORT_BUNDLE.search(text or "") else ""


# Review R804-3: with the hint the page was right, but a failure sentence ("edge-01 재배포 실패했어?", "Edge 노드 재배포 실패 원인")
# opened it on one line of the API payload sample -- `"is_overridden": false, "failure_domain_id": "4fc1..."` -- because "실패" is
# searched as fail/failure and the only "failure" on p.3859 is that JSON key. What the page says to someone whose redeploy failed is
# what must hold before it can run: node_deployment_state MPA Disconnected, error 78006, Configuration State = Success. For this hint
# only, the chunk and the lines that say those lead, and a payload line never does.
_EDGE_REDEPLOY_CHECK = re.compile(r"node_deployment_state|78006|Configuration State|MPA Connectivity", re.I)
_PAYLOAD_LINE = re.compile(r'^[\s{}\[\],]*"[A-Za-z_]+"\s*:')
# A word that says something failed, not a field's name (#764 K-66, review R804b-2): "fail" alone also matched "failure domain"
# and "failure_domain_id", so "Edge 노드 재배포 failure domain 설정" and "엣지 재배포 시 failure_domain_id 값" -- questions
# about that very field -- were opened on the check lines with the payload line scored out. "failover", "fail-over" and
# "fail-safe" are no failure either (review R810-6).
_FAILED_WORD = re.compile(r"실패|(?<![A-Za-z_])fail(?:ed|s|ing|ures?)?(?![A-Za-z_-])(?![\s_-]*domains?)", re.I)


def edge_redeploy_failed(request: str) -> bool:
    """Does this search carry EDGE_REDEPLOY_HINT (see KnowledgeBase.answer) for a sentence that says the redeploy failed?"""
    return EDGE_REDEPLOY_HINT in (request or "") and bool(_FAILED_WORD.search((request or "").replace(EDGE_REDEPLOY_HINT, " ")))


# A vCLS VM that is redeployed or made again is "recreated" (#764 K-48, admin decision 11-27: "vCLS 에서는 재배포와 재생성 모두
# recreate 로"). Neither word has a meaning of its own there: 재배포 has no spec_index key, so its 배포 gave deploy create, and
# KB_TERMS' 배포 deploy deployment; 재생성 gave regenerate (KB_TERMS) and create from 생성 in both glossaries. KB 376425 "Missing
# vCLS VMs in Cluster" -- the page that says how the agent VMs get recreated -- never says deploy, so "vCLS VM 재배포" ranked it 43rd
# under KB 336094 (WCP fails after a certificate change; "to deploy vCLS VMs" is in its Cause), which _misses_subject then
# dropped: "찾지 못했습니다". The words are taken out of the
# sentence before both glossaries read it and "recreate" is searched instead; a sentence without a vCLS word is not touched (the
# OVA, Supervisor, vCenter appliance and Edge 재배포 pages need deploy / redeploy, and 인증서·토큰 재생성 need regenerate).
# The short name only, as _PART_HINT reads it. The full name was measured and left out: "vSphere Cluster Services VM 재배포 방법"
# then opened p.3008 Recreate a Disk Group in vSAN Cluster (main: p.2624, wrong too) -- KB 376425 says "vCLS", and the words
# cluster and services outweigh it.
_VCLS_REMADE = re.compile("재배포|재생성")
VCLS_REMADE_TERMS = ("recreate",)
# The one shape read (R821, review of #821): a how-to that redeploys or remakes the vCLS VMs, and nothing else. Wider
# reads went wrong on the loaded KB, each where main had said "찾지 못했습니다":
# - "vcls"/"VCLS" was one token (only "vCLS" split into v + cls), found in two pages only, so with recreate the search
#   opened KB 377891 (vpxd.cfg edit, "Recreate corrupt/empty vpxd.cfg") for "VCLS VM 재배포 방법" (R821-1; K-73 fixed the tokens);
# - "재생성 방지/막는/중지/않게" lost the asking word (no glossary entry) and opened KB 376425, which says how the VMs get
#   created -- the opposite of what was asked (R821-2); impact, interval and difference questions went there too (R821-3);
# - a bare "vCLS 재배포" put KB 377891's Resolution first in kb.answer (R821-4), and "재배포 안 됨" moved off KB 336094 (R821-5).
# The spelling of the name does not matter since #764 K-73 (spec_index.tokenize splits "vcls"/"VCLS" into v + cls as it does "vCLS", so
# the first bullet is gone) -- the shape is read with re.I. "vCLS" must end there: "vCLSVM 재배포 방법" opened p.3008 Recreate a Disk
# Group in vSAN Cluster (R821b-1).
_VCLS_REMADE_ASK = re.compile(
    r"vCLS(?![A-Za-z0-9])(?:\s*\(vSphere Cluster Services?\))?\s*(?:에이전트\s*)?(?:VM|가상\s*머신)?\s*(?:을|를|이|가)?\s*"
    r"(?:재배포|재생성)\s*(?:하는\s*)?"
    r"(?:방법|절차|하려면|어떻게\s*(?:해요|해|하나요|하나|하면\s*돼|해야\s*(?:해|돼)))"
    r"(?:\s*(?:좀|알려줘|알려\s*주세요|알려주세요|보여줘))*\s*[?.!]*", re.I)


def vcls_remade(text: str) -> bool:
    """Is the sentence only "how do I redeploy / remake the vCLS VMs" (see _VCLS_REMADE_ASK)?"""
    return bool(text and _VCLS_REMADE_ASK.fullmatch(text.strip()))


# "스토리지 경로 끊김" opened KB 313416 -- where the files of a CNS volume lie; "Path" is an example's file path there -- ahead
# of the page on all paths down (158, 12-28). These sentences alone, and that page alone: the ranking stays as it is.
_STORAGE_PATH_CUT = re.compile(r"\s*스토리지\s*경로\s*(?:가|이)?\s*(?:끊김|끊어짐|끊겼어요?|끊겼습니다|끊어졌어요?|끊어졌습니다|단절)\s*[?？.!]*\s*")
_NOT_A_PATH_CUT = "kb-313416"


# Sentences whose right page is in the bundles and was read, and that opened another one (#1195). Reweighing the words for them
# broke their neighbours twice (#682, #808), so the ranking is left alone: the whole sentence has to be one of these, and only
# then is its page put first. A sentence with one more word in it ("BGP 피어 설정 방법 말고 삭제 방법") has the ranking as it is.
_HOW_TAIL = (r"\s*(?:하는\s*)?(?:방법|법|절차)\s*(?:을|를|은|이)?\s*(?:좀\s*)?"
             r"(?:알려\s*줘(?:요)?|알려\s*주세요|보여\s*줘(?:요)?|뭐야|뭐예요)?\s*[?？.!]*\s*")
_ERROR_TAIL = (r"[.\"'”’]*\s*(?:오류|에러|메시지)?\s*(?:(?:해결|조치)\s*(?:방법|법)|원인)?\s*"
               r"(?:알려\s*줘(?:요)?|알려\s*주세요|뭐야)?\s*[?？.!]*\s*")
_LOCAL_MANAGER = r"(?:nsx\s*)?(?:로컬\s*매니저|local\s*manager)"
_GLOBAL_MANAGER = r"(?:nsx\s*)?(?:글로벌\s*매니저|global\s*manager)"
_BGP_NEIGHBOR_ASKED = re.compile(r"\s*(?:nsx\s*)?bgp\s*(?:피어|이웃|네이버)\s*(?:를|을)?\s*(?:설정|구성|추가)" + _HOW_TAIL, re.I)
_BGP_PAGE = "vcf91-configure-bgp"
# Where that page says how a neighbor is added. Its step 7 is at the end of a chunk that opens on Graceful Restart, and the chunk was read from
# its top: the answer had no word of adding one.
_BGP_NEIGHBOR_STEP = "You must save the global BGP configuration before you can configure BGP neighbors."
# (the whole sentence, the article, the heading its answer is under -- "" lets the answer choose the section)
_PAGE_OF_SENTENCE: Tuple[Tuple["re.Pattern[str]", str, str], ...] = (
    # "gateway" in English opened the PowerShell SDK book (p.9220); the same sentence with "게이트웨이" opens this page.
    (re.compile(r"\s*(?:nsx\s*)?(?:t-?1|tier\s*-?\s*1)\s*(?:gateway|게이트웨이)\s*(?:를|을)?\s*(?:생성|추가|만드는|만들기)" + _HOW_TAIL, re.I),
     "vcf91-add-an-nsx-tier-1-gateway", ""),
    # The page's word is "neighbor", so "피어" left the sentence with "set up" alone (p.5312, p.4989, p.2712).
    (_BGP_NEIGHBOR_ASKED, _BGP_PAGE, ""),
    # The figure (2 Mbps per 1000 components) is in this table; p.2923 has the witness VM's CPU and disks.
    (re.compile(r"\s*(?:vsan\s*)?(?:감시\s*호스트|witness\s*(?:호스트|host))\s*(?:네트워크\s*)?(?:대역폭\s*(?:요구\s*사항|요건)|bandwidth\s*requirements?)"
                r"\s*(?:은|는|이|을)?\s*(?:알려\s*줘(?:요)?|알려\s*주세요|뭐야)?\s*[?？.!]*\s*", re.I),
     "vcf91-understanding-vsan-networking", "Bandwidth and Latency Requirements"),
    # A Local Manager is registered as a location of the Global Manager; "등록" alone opened the license server (p.2650).
    (re.compile(r"\s*(?:" + _GLOBAL_MANAGER + r"\s*에\s*)?" + _LOCAL_MANAGER + r"\s*(?:를|을)?\s*(?:등록|추가)" + _HOW_TAIL, re.I),
     "vcf91-enable-nsx-federation-in-the-first-vcf-instance", "Add the First Instance Location"),
    (re.compile(r"\s*how\s+(?:to|do\s+i)\s+(?:register|add)\s+(?:an?\s+|the\s+)?" + _LOCAL_MANAGER
                + r"(?:\s+(?:to|with|in)\s+(?:an?\s+|the\s+)?" + _GLOBAL_MANAGER + r")?\s*[?.!]*\s*", re.I),
     "vcf91-enable-nsx-federation-in-the-first-vcf-instance", "Add the First Instance Location"),
    # This article is titled with the partition; KB 318931 is about /storage/seat.
    (re.compile(r"\s*/storage/log\s*(?:파티션|디스크)?\s*(?:이|가)?\s*(?:사용률\s*)?(?:100\s*%|(?:가득|꽉)\s*찼을\s*때|full)\s*(?:해결|조치)\s*방법"
                r"\s*(?:알려\s*줘(?:요)?|알려\s*주세요)?\s*[?？.!]*\s*", re.I),
     "kb-313077", ""),
)
# The file is a word, or as vSphere writes it: "[ds01] web/web 1.vmdk", "<unspecified filename>". Spaces nowhere else.
_FILE_LOCKED = re.compile(r"[\s\"'“‘]*unable\s+to\s+access\s+(?:an?\s+|the\s+)?file(?:\s+(?:\[[^\]\r\n]{1,80}\]\s*[^\r\n]{1,200}?\.[a-z0-9]{2,5}"
                          r"|<[^>\r\n]{1,80}>|\S+))?\s+since\s+it\s+is\s+locked" + _ERROR_TAIL, re.I)
_FILE_LOCKED_PAGE = "kb-313833"         # quotes the message among its symptoms; NSX's own folder does not have it
# The words every vSphere task failure starts with. What failed comes after them, and without it no page is the page: the
# articles that opened (KB 390121 a VIB download, KB 374806 a vLCM scan) are each about one failure the person did not name.
_NAMES_NO_FAILURE = re.compile(r"[\s\"'“‘]*a\s+general\s+system\s+error\s+occurred" + _ERROR_TAIL, re.I)
_NAMES_NO_FAILURE_SAID = ("이 문구는 여러 작업 실패의 공통 앞부분입니다. 뒤에 이어지는 오류 문구나 실패한 작업 이름을 함께 넣어 "
                          "다시 질문해 주세요.")


def page_of_sentence(text: str) -> Tuple[str, str]:
    """(article, heading) of the page `text` is known to be answered by (_PAGE_OF_SENTENCE), or ("", "")."""
    if _FILE_LOCKED.fullmatch(text or ""):
        return _FILE_LOCKED_PAGE, ""
    return next(((kb_id, heading) for sentence, kb_id, heading in _PAGE_OF_SENTENCE if sentence.fullmatch(text or "")), ("", ""))


def _step_at(section: "Section", request: str) -> int:
    """Where in `section` the step `request` asks for starts (_BGP_NEIGHBOR_STEP), or -1."""
    if section.kb_id != _BGP_PAGE or not _BGP_NEIGHBOR_ASKED.fullmatch(request or ""):
        return -1
    return section.text.find(_BGP_NEIGHBOR_STEP)


def _without_vcls_remade(text: str, said: Optional[str] = None) -> str:
    """`text` with its 재배포·재생성 taken out when the sentence as said (`said`, default `text`) is the vCLS how-to of
    vcls_remade, else as it is. The decision reads the sentence as typed: the shape is matched without regard
    to case since #825 (the tokenizer now splits vcls/VCLS like vCLS), and some callers pass a lower-cased copy."""
    return _VCLS_REMADE.sub(" ", text) if vcls_remade(text if said is None else said) else text


_VM_ENCRYPT_TERMS = frozenset(k for k, v in KB_TERMS.items() if v == "encrypt encrypted virtual machine")
# The whole sentence. "VM 암호화 오류 key provider 연결 안 됨 해결 방법" has the words too, and with the terms it left KB 313228 (the KMS
# connection) for a migration article (#1170 QA D-4): an error, a key or a policy beside them is what the sentence is about.
_VM_ENCRYPT_ASKED = re.compile(
    r"^\s*(?:vms?|가상\s*머신)\s*(?:을|를|의)?\s*암호화(?:\s*(?:를|을)?\s*(?:설정|적용|해제)?\s*(?:하는|하기|시키는)?\s*(?:방법|법|절차)(?:이|은|는|을|를)?"
    r"|하려면\s*어떻게\s*(?:해|하면\s*돼)(?:요|야\s*해|야\s*돼)?)" + r"(?:\s*(?:좀|알려\s*줘|알려\s*주세요|보여\s*줘|뭐야|이야|있어))*\s*[?.!~？]*\s*$", re.I)


# The steps pages of the two questions. Searched for, "VM 암호화 방법" opened p.8833 (how encryption protects a datacenter) and the same
# words with "알려줘" p.8846 (#1185 review P3): one question, one page, opened by its title as HOST_START_PAGE is.
VM_ENCRYPT_PAGE, VM_DECRYPT_PAGE = "Encrypt an Existing Virtual Machine or Disk", "Decrypt an Encrypted Virtual Machine or Disk"


def vm_encryption_asked(text: str) -> bool:
    """The whole sentence asks how a VM is encrypted or decrypted ("VM 암호화 방법 알려줘", "VM 암호화 해제 방법")."""
    return bool(_VM_ENCRYPT_ASKED.search(text or ""))


def _held_back_terms(text: str) -> frozenset:
    """The glossary terms this sentence does not get, though its words contain them (see the three sets above)."""
    held = set()
    if not asks_procedure(text):
        held |= _HOW_TO_TERMS
    if _SIZE_CHANGED.search(text or ""):
        held |= _EDGE_SPEC_TERMS
    if _gateway_trouble(text):
        held |= _GATEWAY_ADD_TERMS
    # Held back only where neither 재배포 itself (redeploy_asked) nor another word of the sentence (wants_kb) asks for a page: the
    # state questions of 637R2-1 ("어제 재배포한 엣지"). Held back on redeploy_asked alone, the document questions that ask with
    # another word ("Edge 노드 재배포 오류", "… 재배포 가이드", "… 재배포는 어떻게 해?", "재배포를 하는 방법") lost the term too and
    # went back to main's "Deploy an NSX Edge Cluster" (admin fix to #637 R2). wants_kb runs only on a sentence that has 재배포.
    # And only where the other word asks for a page about redeploying (_REDEPLOY_DOC_ASK). A cause or a symptom ("재배포 실패 원인",
    # "재배포 오류 이유", "재배포가 안 돼") is not that: with the term NSX opened KB 435668 -- delete and recreate the Edge cluster for a
    # TEP VLAN change, a worse wrong page than main's (#667 review R667-1, R667R-1). Those keep main's answer until the ranking finds p.3859.
    # And never on a sentence about something else (redeploy_target, R637-G1·G2).
    if "재배포" in (text or "") and (not redeploy_target(text) or (
            not redeploy_asked(text) and not (wants_kb(text) and _REDEPLOY_DOC_ASK.search(text)))):
        held.add("재배포")
    if "bgp" not in (text or "").lower():
        # A port, a MAC or a tunnel that flaps is not the BGP article's (#1170 Q-5): with the term NSX opened it for all three.
        held |= {"flap", "플랩", "플래핑"}
    if not vm_encryption_asked(text):
        held |= _VM_ENCRYPT_TERMS
    return frozenset(held)


def redeploy_asked(text: str) -> bool:
    """Whether 재배포 in the sentence asks for the document (the end of the sentence, or a how-to tail: _REDEPLOY_NOT_ASKED).
    Not asked, the glossary does not read it as "redeploy" either (#637 admin re-QA, 637R2-1): "어제 재배포한 엣지" scored 29.3
    without the term and 42.7 with it, over the floor for a clear document match, and opened KB 435668 where main said no_match."""
    return "재배포" in _REDEPLOY_NOT_ASKED.sub("|", re.sub(r"\s+", "", (text or "").lower()))


def _gateway_trouble(text: str) -> bool:
    return bool(_PROBLEM_NAMED.search(text or "")) or _told_trouble(text or "")
# (#442, admin QA) 취약점 reaches the index as vulnerability + vmsa. That is right where the KB holds advisory articles (a title
# with a VMSA id: vCenter's bundle has KB 377430). Where it holds none (the NSX bundle), "NSX 취약점 패치 방법" is not answered by
# the VMSA-free pages that merely say "vulnerabilities" -- vDefend's "Distributed Virtual Patching" took the first place where the
# honest answer was "찾지 못했습니다". The glossary words are then left out; the words the person typed are not.
_ADVISORY_TITLE = re.compile(r"VMSA-\d{4}-\d{4}", re.I)
_ADVISORY_TERMS = frozenset({"vulnerability", "vulnerabilities", "vmsa"})
# A word that contains a shorter glossary word and means its opposite. The shorter word does not fire
# where it only sits inside the longer one: 비활성화 (disable) is not also 활성화 (enable), 디커미션
# (decommission) is not also 커미션 (commission). Listed one by one on purpose -- the other 64 pairs of a
# key inside a longer key (로그인/로그, 재시작/시작 ...) add tokens that help, and nothing here measures them.
_REVERSED_BY = {"활성화": ("비활성화",), "커미션": ("디커미션",)}
# A word whose letters merely sit inside another, unrelated word, so the shorter one does not fire there: 위치
# (location) is not in 스위치 (switch), 플릿 (fleet) not in 템플릿 (template), 해제
# (unregister, remove) not in 잠금 해제 (unlock), 복제/제거 not in 중복제거 (deduplication), 축소 (shrink) not in
# 데이터 축소 (#320: "분산 스위치 MTU 설정 방법" opened Configure Global Gateway Settings, "중복제거를 disable 하는
# 방법" the page that removes a host). Listed one by one after measuring each pair against the loaded vCenter KB
# (23,299 sections) and the NSX KB (test_kb_letters_inside.py). Left out on purpose: the pairs where the short word
# is the same word in a longer form (끊/끊김, 네트워크/네트워크 카드, 부팅/부팅이 안, 설치/랙에 설치 ...) -- dropping it
# loses the very word the documents use ("서버 부팅이 안 돼요" found nothing); and the pairs where the ranking moved
# both ways or not at all (로그/로그인, 시작/재시작, 장애·조치/장애조치, 모니터/모니터링, 점검/사전점검, 해결·문제/해결된
# 문제, 인증/인증서, 보드/키보드): better on one KB, worse on the other. No guard over every pair is made.
# Added (#463): 포트/트랜스포트 ("트랜스포트 존 설정 절차" asked for a port and found Syslog), 설정/트랜스포트 존 설정 (the six
# words 설정 adds -- configure, settings, set, up, setup -- outweighed the two that name the subject). Measured on both KBs: the
# 661-sentence survey and the kb-line baselines move only on the sentences this PR names.
_LETTERS_INSIDE = {
    "위치": ("스위치",), "플릿": ("템플릿",), "해제": ("잠금 해제", "잠금해제"),
    "복제": ("중복제거",), "제거": ("중복제거", "중복 제거"), "축소": ("데이터 축소", "데이터축소"),
    "종료": ("지원 종료", "지원종료", "강제 종료", "강제종료"), "포트": ("트랜스포트",),
    # (#395) A forced power-off is not "force" (Force provisioning in the storage policies) nor a shutdown of the guest:
    # with those added, "응답 없는 VM 강제로 끄는 방법" ranked the vSAN default storage policy page.
    "강제": ("강제로 끄", "강제 종료", "강제종료"), "강제로": ("강제로 끄",),
    "설정": ("트랜스포트 존 설정", "트랜스포트존 설정"),
    # (#653) N-VDS is NSX's own switch, not a vSphere Distributed Switch.
    "vds 업그레이드": ("n-vds 업그레이드", "nvds 업그레이드"), "vds 버전": ("n-vds 버전", "nvds 버전"),
}

# Old VMware KB numbers and the Broadcom numbers the same articles carry now.
# The VMware Tools release notes still cite the old ones ("see KB 2004018"),
# so a question with either number opens whichever file is loaded. The grab
# script saves a legacy article under the number it was asked for, so both
# directions are needed (2026-10-13).
KB_ALIASES = {
    "2004018": "313876",    # Installing and upgrading VMware Tools on existing hosts (productLocker)
    "2015161": "344481",    # Understanding guest operating system support levels
    "2073803": "313456",    # VMware support for open-vm-tools
    "90203": "313371",      # VMware Tools compatibility with guest operating systems
}
_KB_ALIASES_BACK = {new: old for old, new in KB_ALIASES.items()}


# BM25 shape. B is the length normalisation: with the product manual split
# into sections of very uneven length, 0.75 let every short stub outrank the
# page that answers.
BM25_K1, BM25_B = 1.2, 0.75

# Re-ranking knobs, tuned with scripts/kb-eval.py against labelled questions.
RERANK = {"overlap": 0.15, "action": 1.35, "sentence": 1.0, "toc": 0.6,
          "other_manual": 0.75, "version_hit": 1.5, "version_miss": 0.7, "sidecar": 1.05,
          "event_id": 3.0,
          "rare_df": 0.02, "missing": 1.0, "subject": 0.0, "code": 0.5, "reference_for_steps": 0.6, "error_for_steps": 0.6,
          "short": 0.6, "procedure_for_why": 0.5, "why_floor": 1.5, "cause_for_why": 1.4, "trouble_kb": 1.15, "exact_heading": 1.4,
          "phrase": 0.5, "off_product": 0.35, "object": 1.0,
          "together": 0.3, "telling_df": 0.15, "cli_page": 0.6,
          "title_only": 0.15, "other_component": 0.5, "restore_for_backup": 0.6,
          "service_title": 2.0, "other_scope": 0.6, "notes_for_where": 0.8}

# "왜", "이유": a question about the reason for something. A procedure is not
# an answer to it -- "VMware Tools 를 왜 올려야 해?" was answered with a
# PowerCLI script for upgrading VM hardware.
_WHY_WORDS = ("왜", "이유", "목적", "무슨소용", "why", "reason", "purpose",
              "benefit", "what for")


# A sentence that describes something going wrong: it wants the article that
# fixes it, and those answer under "Resolution" -- a heading that can never
# repeat the question's words, so the word-overlap boost leaves it behind.
_PROBLEM_WORDS = ("안돼", "안됨", "안된다", "안올라", "못올라", "실패", "오류",
                  "에러", "꽉차", "가득차", "터졌", "멈춰", "죽었", "느려",
                  "막혔", "빠졌", "깨졌", "fails", "failed", "failure",
                  "error", "cannot", "stuck", "hangs", "crash")


def describes_a_problem(request: str) -> bool:
    """Is the sentence about something that is broken right now?

    Args:
        request: The user's sentence.

    Returns:
        True when it names a fault rather than asking how something works.
    """
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    lowered = (request or "").lower()
    return any(word in (lowered if word.isascii() else packed)
               for word in _PROBLEM_WORDS)


def asks_why(request: str) -> bool:
    """Does this question ask for a reason rather than a procedure?

    Args:
        request: The user's sentence.

    Returns:
        True when it asks why, not how.
    """
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    lowered = (request or "").lower()
    return any(word in (packed if not word.isascii() else lowered)
               for word in _WHY_WORDS)


# A heading that gives instructions: an imperative ("Upgrade Virtual Machine
# Hardware"), a gerund ("Installing VMware Tools"), or steps by name.
_INSTRUCTION_HEAD = re.compile(
    r"^\s*(?:how\s+to\b|steps?\b|procedure\b|\w+ing\b|"
    r"upgrade|update|install|deploy|create|add|remove|delete|configure|"
    r"rotate|restore|replace|enable|activate|disable|expand|migrate|"
    r"download|renew|set\s+up|perform|run|use)\b", re.I)
# Two or more numbered steps: the passage is a procedure.
_STEP_LINE = re.compile(r"(?m)^\s*\d{1,2}\.\s")


def is_procedure(section: "Section") -> bool:
    """Is this passage instructions rather than explanation?

    Args:
        section: The passage.

    Returns:
        True when its heading gives an instruction or its body is steps.
    """
    return bool(_INSTRUCTION_HEAD.match(section.heading or "")
                or len(_STEP_LINE.findall(section.text)) >= 2
                or codeness(section.text) > 1.5)


# Symbols per 100 characters above which a passage is a code sample, not
# prose: "objectSet = [{'_typeName': 'ObjectSpec', ...}]" answered "what do
# I do when a datastore is full" because it says datastore.
_CODE_SYMBOLS = re.compile(r"[{}\[\]=<>;|\\$_]|'\w+'|\"\w+\"|\(\)")
CODE_SYMBOLS_PER_100 = 3.0


# 내용을 알리기만 하고 담지는 않는 문장. 질문 낱말을 그대로 되풀이해서
# 점수가 높게 나오지만, 읽어도 아무 것도 알 수 없다 -- "알려진 이슈"를
# 물었더니 "The following known issues impact ..." 한 줄과 절 이름만
# 나왔다.
_POINTS_FORWARD = re.compile(
    r"^(?:the following\b|this (?:document|section|chapter|topic|article)\b"
    r"|following (?:is|are)\b|listed below\b|below (?:is|are)\b"
    r"|for more information\b|refer to\b|see also\b)"
    r"|contains the following|describes the following|are as follows\s*[:.]?\s*$",
    re.I)


def codeness(text: str) -> float:
    """Code symbols per 100 characters; prose sits near 0, samples above 3."""
    if not text:
        return 0.0
    return 100.0 * len(_CODE_SYMBOLS.findall(text)) / len(text)


# What console output looks like: file paths, log file names, kernel and cpu
# prefixes, clock times, sectors, hex. A passage built out of these is a
# literal the reader has to match against their own screen.
_LITERAL_MARKS = re.compile(
    r"/[\w.\-]+/[\w.\-/]+"                     # /vmfs/volumes/...
    r"|\b[\w.\-]+\.(?:log|vmdk|vmx|vswp|conf|sh|py|json|ya?ml)\b"
    r"|\bkernel:|\bcpu\d+:|\bdev\s+sd[a-z]\b|\bsector\s+\d+"
    r"|\d{2}:\d{2}:\d{2}|YYYY-MM-DD|\b0x[0-9a-f]{4,}|###",
    re.I)


# The line under a markdown table's header: "| --- | --- |".
_TABLE_RULE = re.compile(r"(?m)^\|(?:\s*---\s*\|)+\s*$")


def is_literal_output(text: str) -> bool:
    """Is this passage console output rather than prose?

    Translating it is worse than useless: the reader needs the string as it
    appears on their screen, and asking a 4K model to render a vmkernel log
    line in Korean killed the turn -- a 507-character answer, the shortest
    of the article, while the prose pages around it went through.

    Args:
        text: The passage.

    Returns:
        True when the passage is chiefly log lines, paths or code.
    """
    if not text:
        return False
    # Our own table markup is not the page's punctuation: a shutdown-order
    # table came out as "code" once it was laid out with pipes, and the
    # answer stopped being translated.
    text = _TABLE_RULE.sub(" ", text).replace("|", " ")
    marks = len(_LITERAL_MARKS.findall(text))
    return (marks >= 2 or (marks == 1 and len(text) < 300)
            or codeness(text) > CODE_SYMBOLS_PER_100)

def fence_bare_literal(text: str) -> str:
    """Put a console passage that carries no fence of its own inside one.

    A long backtrace is cut over several pages; the first page got its
    fence when the block was shaped, the next ones start mid-block with
    none. On 157 (KB 403904, 2026-10-21) the second "나머지 보여줘" page
    came out as a paragraph whose first line the model set in bold.
    A passage with markdown structure (a bold line, a bullet, a table row,
    a heading) is left alone -- it is not a bare dump.

    Args:
        text: An excerpt already judged mostly literal.

    Returns:
        The excerpt inside ``` when it had no fence and no structure.
    """
    body = (text or "").strip("\n")
    if not body.strip() or "```" in body:
        return text
    if any(line.lstrip().startswith(("**", "- ", "* ", "|", "#", "1."))
           for line in body.splitlines() if line.strip()):
        return text
    return "```\n" + body + "\n```"


# A log line's own timestamp. KB pages often run a whole vmkernel.log excerpt
# into one paragraph; inside a fence it then reads as one wall of text.
# A stamp with nothing after it on the line is the tail of a record the page
# cut; it stays on the line before rather than standing alone (157, 2026-10-21).
_LOG_STAMP = re.compile(r" (?=\[(?:YYYY-MM-DD|\d{4}-\d{2}-\d{2})T[^\]\n]{0,40}\][^\n])")


def split_log_lines(text: str) -> str:
    """Start each timestamped log record on its own line, inside fences only.

    The space before "[YYYY-MM-DDTHH:MM:SS]" becomes a newline, so the
    length does not change (the page was already measured).

    Args:
        text: An excerpt.

    Returns:
        The excerpt with fenced log records one per line.
    """
    if "```" not in (text or ""):
        return text
    parts = text.split("```")
    # Odd-numbered parts are inside a fence.
    for i in range(1, len(parts), 2):
        parts[i] = _LOG_STAMP.sub("\n", parts[i])
    return "```".join(parts)


def is_mostly_literal(text: str) -> bool:
    """Is this passage console output as a whole, not a procedure with commands?

    `is_literal_output` answers for a 4K answer that is pasted or translated
    whole: two paths anywhere and the passage is left in English. On the 16K
    deployment the model keeps commands and paths in English line by line
    anyway, so a procedure -- ten steps, three fenced commands -- should be
    translated, and only a passage that IS the log (an error dump, a listing)
    pasted. Measured on KB 313077 (15 lines, 8 with paths: a procedure) and
    KB 410291 (one paragraph of vmdk paths: a dump).

    Args:
        text: The shaped passage.

    Returns:
        True when most of its lines are log lines, paths or fenced code, or
        when it is a single block that `is_literal_output` calls literal.
    """
    if not text:
        return False
    lines = [line for line in text.splitlines() if line.strip()]
    literal = 0
    fenced = False
    counted = 0
    for line in lines:
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        counted += 1
        if fenced or _LITERAL_MARKS.search(line):
            literal += 1
    if counted <= 2:
        return is_literal_output(text)
    return literal >= 0.6 * counted or codeness(text) > CODE_SYMBOLS_PER_100


# overlap: a heading that repeats the question's words is about the question.
# Measured on the 58 labelled cases in scripts/kb-eval.py: 0.15 lifts top-1
# from 16 to 19 on the demo list and 20 to 22 on the original set. It was
# 0.0 until 09-09, when the corpus was the KB articles alone; the manual's
# titled pages are what it rewards.

# The verbs a heading is built around. When the question carries one, the
# page whose heading carries it too is the page to open.
_ACTION_WORDS = frozenset((
    "replace", "replacing", "replacement", "upgrade", "upgrading", "update",
    "install", "installation", "deploy", "deployment", "create", "creating",
    "add", "adding", "remove", "removal", "delete", "configure", "configuring",
    "configuration", "rotate", "rotation", "restore", "backup", "enable",
    "activate", "disable", "expand", "stretch", "migrate", "migration",
    "monitor", "troubleshoot", "troubleshooting", "download", "renew",
    "set", "setup",
    "requirements", "requirement", "prerequisites", "prerequisite",
))


# The product names that scope a question. "How to renew NSX certificate
# automatically?" matched "How to renew an IOFilter Certificate" almost word
# for word -- an article that never says NSX.
# vCenter and ESXi are deliberately absent: nearly every page in this corpus
# is about vSphere, so requiring the word decides nothing and it demoted a
# right answer -- "Transfer Licenses After You Upgrade VCF Operations" never
# says vCenter, and it is the page for "vCenter 가 라이선스 서버에 연결이 안 돼".
_PRODUCTS = ("nsx", "vsan", "sddc manager", "supervisor", "hcx", "avi",
             "tanzu", "vcf operations", "vcf automation", "vcf installer",
             "workload domain",
             # The ESXi agents: "호스트의 hostd 서비스 상태를 확인하는 방법" opened
             # "Check the Realized State of an IPSec VPN Session" on "상태 확인"
             # alone, a page that never says hostd (157, 2026-10-26).
             "hostd", "vpxa")


# The three components a VCF backup page is about. A page headed for one of them answers a question about
# another only by accident: "nsx 매니저 백업을 하려면 어떻게 해?" opened "Configure a Backup Schedule for
# vCenter" and "Backup SDDC Manager Credential Store" -- sections of the one document whose TITLE names all
# three (File-Based Backups for SDDC Manager, NSX Manager and vCenter) -- over the NSX pages (#449).
_COMPONENT_WORDS = (("nsx", re.compile(r"(?<![a-z])nsx", re.I)),
                    ("vcenter", re.compile(r"(?<![a-z])(?:vcenter|vsphere)", re.I)),
                    ("sddc manager", re.compile(r"(?<![a-z])sddc\s*manager", re.I)))


def components_named(text: str) -> set:
    """Which of NSX, vCenter and SDDC Manager the text names (lower-case; vSphere counts as vCenter)."""
    return {name for name, word in _COMPONENT_WORDS if word.search(text or "")}


_BACKUP_WORD = re.compile(r"백업|back\s*-?up", re.I)
_RESTORE_WORD = re.compile(r"복원|복구|롤백|되돌|restor|recover|roll\s*-?back", re.I)
_HOW_TO_DO_IT = re.compile(r"어떻게|방법|하려면|하는\s*법|설정|구성|켜|절차|순서|how|set\s*up|configure|enable|schedule", re.I)
_ABOUT_A_BACKUP_DONE = re.compile(r"여부|상태|현황|확인|기록|이력|성공|최근|마지막|언제|시각|status|history|last", re.I)


def asks_to_back_up(request: str) -> bool:
    """How a backup is set up or run is asked -- not a restore, a failure, or how the backups stand.

    The pages that answer say configure, start, schedule; the KB word `백업` alone is only `backup backups`,
    so p.4262's sections about the other components out-scored "Configure Backups" (p.3820). A sentence about
    the state of backups already made ("백업 상태", "마지막 백업 시각") is left as it was."""
    text = request or ""
    return (bool(_BACKUP_WORD.search(text)) and bool(_HOW_TO_DO_IT.search(text))
            and not _RESTORE_WORD.search(text) and not _ABOUT_A_BACKUP_DONE.search(text)
            and not describes_a_problem(text))


# Words that carry no subject of their own. "From the CLI" is three words
# and one of them means anything: it matched the title "Manage Services from
# the CLI" and opened an HCX page in the middle of an NSX one.
_STOPWORDS = frozenset((
    "the", "a", "an", "of", "to", "from", "for", "in", "on", "at", "by",
    "and", "or", "with", "as", "is", "are", "be", "this", "that", "these",
    "your", "you", "it", "its", "into", "using", "use", "when", "if", "all",
))


# The words that ask for a page and say nothing of which one: "show the rest of p.68", "p.68 나머지 보여줘", "p.68 요약해줘".
_PAGE_ASK_WORDS = frozenset("show rest summarize summary open 나머지 보여줘 보여 요약해줘 요약 알려줘 전체".split())


def _shares_words(section: "Section", quote: str) -> bool:
    """이 절이 인용문과 낱말을 하나라도 공유하는가?

    인용문을 담은 절을 못 찾았을 때, 그래도 답해도 되는지 가르는 기준.
    절대 점수는 코퍼스 크기에 따라 달라져서 쓸 수 없다. 낱말이 하나도
    겹치지 않으면 주제가 다른 문서다 -- 스토리지 재검색을 물었는데
    라이선스 문서를 답하던 경우가 그랬다(겹치는 낱말 0개).

    Args:
        section: 후보 절.
        quote: 사용자가 그대로 물어 온 문장.

    Returns:
        제목과 본문 앞부분에서 인용문의 내용어가 하나라도 보이면 True.
    """
    asked = content_words(quote)
    if not asked:
        return False
    text = (section.title or "") + " " + ((section.english or section.text)[:800])
    return bool(asked & content_words(text))


def content_words(request: str) -> set:
    """The words of a sentence that name something.

    Args:
        request: The user's sentence.

    Returns:
        Its tokens with the stopwords and single letters removed.
    """
    return {w for w in tokenize(request) if len(w) > 1 and w not in _STOPWORDS}


# What is left of "KB 322249 보여줘" or "그 문서 알려줘" once the article number and the asking words are taken away.
_ASKING_WORDS = re.compile(r"\bkb[- ]?\d*\b|\d+|보여\s*줘|보여\s*줄래|알려\s*줘|알려\s*줄래|해\s*줘|찾아\s*줘|관련|문서|내용|자세히|전체|요약|"
                           r"다시|에\s*대해|대해|그|이|저|것|좀|\bkb\b|\bshow\b|\bopen\b|\bme\b|\bthe\b|\barticle\b|\bdocument\b",
                           re.I)


# #653 (159, 2026-11-15): "vCenter 재배포", "재배포", "재배포 어떻게 해?" name nothing that is redeployed. The search gave them
# "redeploy deploy": the first page whose title says "Deploy" -- "Deploy a Supervisor with VPC Networking" (p.6913) -- was the
# answer, as if the person had asked for it. A page is chosen by what the sentence is about, and this one is about nothing but
# the action, so the answer asks what (NSX Edge 노드, vCLS VM ...) instead of opening whichever page says "deploy" most.
# Only the sentence's own words decide: any word left over once the action, the asking words, a product name and the particles
# are taken out ("Edge 노드", "vCLS", "이력", "실패 원인") is a subject, and the sentence goes on as before.
_REDEPLOY_WORD = re.compile(r"재\s*배포|다시\s*배포")
_REDEPLOY_ASKING = re.compile(
    r"해결|어떻게|어떡|하는\s*(?:법|방법|절차|순서)|하려면|하려|방법|절차|순서|알려\s*줘|알려\s*주세요|알려|보여\s*줘|보여\s*주세요|보여|설명|"
    r"해\s*줘|해\s*주세요|해야\s*(?:돼|되나요?|하나요?)?|하나요|할까|하면|해|돼|되나요|되나|뭐야|무엇|어떤|왜|언제|"
    # Words that name a kind of page or a symptom, not a thing that is redeployed (admin review R667-2, #661 661-2): with "Deploy" back in
    # the search terms (#667) "재배포 오류" / "재배포 가이드" / "재배포 에러 코드" opened p.6913 again, "재배포가 안 돼" KB 435668.
    r"오류|에러\s*코드|에러|가이드|문서|매뉴얼|실패|원인|이유|문제|증상|안\s*(?:돼|되|됨)|"
    r"how|do|to|can|i|we|you|please|show|me|tell|steps?|procedure|guide", re.I)
_REDEPLOY_PRODUCT = re.compile(
    r"vcenter|vcsa|nsx|esxi?|vsphere|vsan|vcf|vmware|브이센터|브이스피어|호스트|서버|매니저|manager|vm", re.I)
_REDEPLOY_PARTICLE = re.compile(r"[은는이가을를의도에로과와]")
# The search words of the action and of asking for a page (what expand_korean_kb / expand_kb_terms give 재배포, 방법, 절차, 순서, 알려 ...),
# and the halves tokenize() leaves of a product name ("vCenter" -> v, center).
_REDEPLOY_SEARCH_ACTION = frozenset((
    "redeploy", "redeployment", "deploy", "deployment", "deploying", "create", "get", "procedure", "process", "sequence", "order",
    "steps", "step", "how", "method", "guide", "document", "documentation", "manual", "center", "sphere", "esx"))
REDEPLOY_ASK = "무엇을 재배포하는지 알려 주세요 — '재배포' 만으로는 문서 한 쪽을 고를 수 없습니다."
# A product the sentence did name is not asked for again (admin QA 661-1, "NSX Manager 재배포 절차" → "무엇을 재배포하는지"): the
# ask says what the person said and asks which part of it. The search is not run for these: without the ask, "호스트 재배포" opened
# p.3859 Redeploy an NSX Edge Node, "VM 재배포" the Supervisor page, "vCenter 재배포" the VCF Identity Broker page.
REDEPLOY_ASK_OF = "'{named}' 의 무엇을 재배포하는지 알려 주세요 — 대상이 정해져야 문서 한 쪽을 고를 수 있습니다."
REDEPLOY_ASK_CHIPS = ["NSX Edge 노드 재배포 방법"]


def redeploy_named_product(request: str) -> str:
    """The product words a redeploy sentence says, as typed ("NSX Manager", "vCenter", "호스트"), or "" when it says none.

    Args:
        request: The person's sentence.

    Returns:
        The distinct product words in the order they were typed, joined by a space.
    """
    found: List[str] = []
    for match in _REDEPLOY_PRODUCT.finditer(request or ""):
        word = match.group(0)
        if word.lower() not in (w.lower() for w in found):
            found.append(word)
    return " ".join(found)


def redeploy_without_object(request: str) -> bool:
    """Whether a sentence asks to redeploy and says nothing about what ("vCenter 재배포", "재배포 어떻게 해?").

    Args:
        request: The person's sentence.

    Returns:
        True when "재배포" is there and every other word is an asking word, a product name or a particle.
    """
    text = (request or "").lower()
    if not _REDEPLOY_WORD.search(text):
        return False
    rest = _REDEPLOY_WORD.sub(" ", text)
    rest = _REDEPLOY_ASKING.sub(" ", rest)
    rest = _REDEPLOY_PRODUCT.sub(" ", rest)
    rest = re.sub(r"[^0-9a-z가-힣]+", "", rest)
    if not _REDEPLOY_PARTICLE.sub("", rest):
        return True
    # The same question in another ending ("재배포 어떻게 해요", "…하는 건가요?", "…방법이 궁금합니다", "…하는 법 좀 알려줘", "재배포 관련
    # 문서") is left over by the list above, and each opened a page that only says Deploy (#661 QA 661-A, #655 K-41). What decides is
    # what the search would look for: a document question whose search words, once the action, the asking words and a product are
    # taken out, are none is about nothing. A word the glossary maps ("실패 원인" -> fail cause) or an English name ("vCLS") is a
    # subject and the sentence goes on; a state sentence ("재배포 이력", wants_kb false) is not read here at all.
    if not wants_kb(request):
        return False
    terms = tokenize(text) + expand_korean_kb(text) + expand_kb_terms(text)
    return not [t for t in terms if len(t) > 1 and t not in _STOPWORDS and t not in _REDEPLOY_SEARCH_ACTION
                and not _REDEPLOY_PRODUCT.fullmatch(t)]


def is_topicless(sentence: str) -> bool:
    """Whether a sentence only asks for an article, naming no subject ("KB 322249 보여줘", "그 문서 알려줘").

    Args:
        sentence: The person's sentence.

    Returns:
        True when nothing but an article number and asking words is left; False for "" (unknown) and for any sentence
        with a subject word in it.
    """
    if not (sentence or "").strip():
        return False
    return not re.search(r"[A-Za-z가-힣]", _ASKING_WORDS.sub(" ", sentence))
# ESXi host or vCenter: two products that share almost every word. "ESXi 인증서 만료된다는데 교체 방법 알려줘"
# opened KB 322249, the vCenter certificate script, because "인증서 교체 만료" outweighed the one word that said which
# machine (#433). A sentence that names ESXi and never names vCenter is about the host, so an article whose title is
# about vCenter and never says ESXi or host ranks lower -- unless its section does: KB 385107 is the vCert script for
# vCenter and its "ESXi certificate operations" section is the answer. Title and heading decide, not the body: nearly
# every body says both.
# A Korean particle sits right against the word ("ESXi의", "ESXi호스트", "SSL을"), and Python's \b counts Hangul as a word
# character, so these use letter look-arounds instead of \b (admin QA of #440).
_ASKS_ESXI = re.compile(r"(?<![A-Za-z])esxi(?![A-Za-z])", re.I)
_ASKS_CERT = re.compile(r"인증서|certificate|(?<![A-Za-z])certs?(?![A-Za-z])|(?<![A-Za-z])ssl(?![A-Za-z])|thumbprint|지문", re.I)
_ASKS_VCENTER = re.compile(r"vcenter|vcsa|(?<![A-Za-z])vc(?![A-Za-z])|nsx|브이센터", re.I)
# The VCSA's own certificate tools are vCenter articles even when the title never says vCenter: KB 318946 "Using vSphere
# Certificate Manager to Replace SSL Certificate" opened for "ESXi 인증서 교체 방법" (admin QA of #440).
_TITLE_VCENTER = re.compile(r"vcenter|vcsa|\bvc\b|certificate[ -]manager|fixcerts|\bvcert\b", re.I)
_TITLE_HOST = re.compile(r"\besxi?\b|\besx\d|\bhosts?\b|호스트", re.I)


def asks_esxi_only(request: str) -> bool:
    """Whether the sentence is about the ESXi host's certificate and not about vCenter.

    Only certificates so far: the rule moved 142 of 1,763 sentences that name an ESXi host when it applied to
    every ESXi sentence, and a host name (esx08) is not the word ESXi.

    Args:
        request: The user's sentence.

    Returns:
        True when it says ESXi and a certificate word, and none of vCenter, VCSA, VCF, SDDC Manager or NSX.
    """
    text = request or ""
    return (bool(_ASKS_ESXI.search(text)) and bool(_ASKS_CERT.search(text))
            and not _ASKS_VCENTER.search(text))


def title_is_vcenter_only(title: str) -> bool:
    """Whether an article's title and section heading are about vCenter and never say ESXi or host.

    Args:
        title: The article title and the section heading, joined.

    Returns:
        True for "Replace certificates on vCenter server using the Fixcerts script".
    """
    return bool(_TITLE_VCENTER.search(title or "")) and not _TITLE_HOST.search(title or "")


def products_in(request: str) -> List[str]:
    """The products this question is about.

    Args:
        request: The user's sentence.

    Returns:
        The product names it mentions, lower-case.
    """
    lowered = (request or "").lower()
    return [name for name in _PRODUCTS if name in lowered]


# "vCenter 7.0 에서 8.0 으로 업그레이드하는 방법" names two releases: the path from one to the other. The page titled for
# that path ("Upgrade vCenter Server 7.0 to 8.0", KB 372863) was 6th behind a page about one upgrade ERROR on 8.0 (KB 313460),
# because the version pair counted for nothing (a short version never did, see `versions` in search()). Only a title that OPENS
# with the move ("Upgrade ... 7.0 to 8.0") gets it: the error pages that mention both releases ("Pre-Check error: ... 7.0 to
# 8.0") carry the pair too and outranked the procedure when every title with the pair was lifted.
_MOVE_TITLE = re.compile(r"^\s*(?:upgrad(?:e|ing)|migrat(?:e|ing)|updat(?:e|ing))\b", re.I)
_SHORT_VERSION = re.compile(r"(?<![\d.])(\d{1,2}\.\d{1,2})(?![\d.])")


def version_pair(request: str) -> List[str]:
    """The two releases a sentence moves between.

    Args:
        request: The user's sentence.

    Returns:
        Its short versions ("7.0", "8.0") in order when it names exactly two different ones, else [].
    """
    found = []
    for version in _SHORT_VERSION.findall(request or ""):
        if version not in found:
            found.append(version)
    return found if len(found) == 2 else []


def title_has_versions(title: str, versions: List[str]) -> bool:
    """Whether an article is titled for the move between these short versions.

    Args:
        title: The article title.
        versions: Short versions such as "7.0".

    Returns:
        True when the title opens with upgrade / migrate / update and carries all of them as whole versions
        ("8.0" is not in "8.0.3").
    """
    carried = set(_SHORT_VERSION.findall(title or ""))
    return bool(versions) and bool(_MOVE_TITLE.search(title or "")) and all(v in carried for v in versions)

RERANK["version_pair"] = 1.5        # x for a title that opens with the move between the two releases the sentence names


_CLI_WORDS = re.compile(r"powercli|cmdlet|\bapi\b|rest|curl|스크립트|script|자동화|명령", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


_STEPS_WORDS = ("순서", "절차", "단계", "스텝", "steps", "step by step", "procedure",
                "how do i", "how to")


def asks_steps(request: str) -> bool:
    """Does the sentence ask for the steps, in order?"""
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    text = (request or "").lower()
    return any((w in packed) if not w.isascii() else (w in text) for w in _STEPS_WORDS)


# (#459) "vCenter 업그레이드 절차 알려줘" opened VCF 9.1 p.8477 "Upgrading a vCenter Instance" -- a page of the REST API
# book (Table 1906 User Operations) -- and left the procedure chapter p.2581 "Upgrading vCenter and NSX Manager"
# at the bottom: the API page's title is the sentence. A developer book answers a question that asked for the API;
# a question that asks how to do the task wants the chapter with the steps, so the book's pages go down a little
# (the same weight as `cli_page`, which does this for the PowerCLI/API pages the heading names).
_PROCEDURE_ASKED = ("방법", "는법", "려면")
_API_BOOK_WORDS = frozenset({"api", "apis", "sdk", "sdks", "powercli", "programming", "rest"})
_API_ASKED = re.compile(r"powercli|cmdlet|\bapis?\b|\bsdks?\b|\brest\b|http|curl|json|endpoint|스크립트|script|자동화|"
                        r"프로그래|개발|(?<!에러)(?<!오류)(?<!상태)(?<!error)(?<!status)(?<!에러 )(?<!오류 )(?<!상태 )(?<!error )(?<!status )코드|"
                        r"(?<!서비스)(?<!서비스 )호출|python|java|명령", re.I)


def asks_procedure(request: str) -> bool:
    """Does the sentence ask how to do something -- the steps, the way, the order?

    Args:
        request: The user's sentence.

    Returns:
        True for the steps words (`asks_steps`) and for "방법", "하는 법", "하려면" (the endings 방법, 는법, 려면). Not "어떻게": "어떻게 돼?" asks what is, not how to.
    """
    if asks_steps(request):
        return True
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    return any(word in packed for word in _PROCEDURE_ASKED)


# (#655 K-07, #536 2-2) "vCenter 버전 올리기", "vCenter 버전 업그레이드 절차": the version is the thing raised, and the documents
# say that with the verb alone ("Upgrading vCenter and NSX Manager"). As a query word "version" (the glossary gives it twice)
# picked the one failure article that says it in its title -- KB 318864 'Error: "Source vCenter Server has unsupported version
# of host profile" while upgrading vCenter' -- and it held: as a subject noun the article said two of the sentence's nouns and
# the chapter one, so the how-to rule that takes failure articles down (`is_error_article`) let it stay first. Without the
# word the sentence is "vCenter 업그레이드 절차", which #460 answers with p.2581. And "버전 올리기" asks how, as "올리는 방법"
# does. Not a version number between ("ESXi 버전을 9.1 로 올리기" names the release, K7D), and not "올려줘" (do it).
_VERSION_RAISED = re.compile(r"버전\s*(?:을|를)?\s*(?:올리기|올리는|올리려|올릴|업그레이드|업데이트)")
# (#682 R682-3) A part that carries a version of its own: "분산 스위치 버전", "VM 하드웨어 버전", "VMFS 버전", "디스크 포맷 버전",
# "Tools 버전". There the version is the thing upgraded and the documents title it so ("Upgrade vSphere Distributed Switch
# Versions", "virtual hardware version", "On-Disk Format Versions"): without the word "분산 스위치 버전 올리기" lost p.2620 to KB
# 324546 and "vDS 버전 업그레이드 방법" went to a vCenter precheck failure. The word right before 버전, its particle 의 off.
_VERSIONED_PART = re.compile(r"(?:하드웨어|hw|hardware|스위치|switch|v?ds|dvs|dvswitch|vdswitch|vmfs\d*|포맷|format|형식|tools|vmtools"
                             r"|툴스?|vms?|머신|파일\s*시스템|filesystem|데이터스토어|datastore|디스크|disk|프로토콜|protocol"
                             r"|펌웨어|firmware|드라이버|driver|스키마|schema|api|오브젝트|개체|object|vmx)", re.I)
# (#682 R682r2-4) Korean writes the part and what it belongs to as one word as often as two: "분산스위치 버전 올리기",
# "가상하드웨어 버전", "가상머신 버전". Read as a product's version, "분산스위치" had its version taken out of the search. The
# Korean part names match at the end of the word; the English ones stay whole words ("pods" is not "ds", "rapi" is no "api").
_VERSIONED_PART_END = re.compile(r"(?:하드웨어|스위치|포맷|형식|툴스?|머신|파일시스템|데이터스토어|디스크|프로토콜|펌웨어|드라이버|스키마"
                                 r"|오브젝트|개체)$")
# (#682 R682r2-3) An end of support: "ESXi 7.0 지원 종료 후 버전 업그레이드 방법" asks where to go once 7.0 ends, and with the
# version taken out the words of the end of support picked KB 88698 (a Mac hardware discontinuation) over main's KB 316004.
# Those sentences are #655 K-06's (PR #679), which lists the end-of-support articles; here they are searched as on main.
_SUPPORT_ENDED = re.compile(r"지원\s*(?:이\s*)?(?:종료|만료|끝)|단종|(?<![a-z])(?:eo[gt]?s|eol|eoa)(?![a-z])"
                            r"|end\s+of\s+(?:general\s+|technical\s+)?(?:support|life|availability)", re.I)


# The word before 버전 that names a product whose version these rules raise (a release number or update counts as one).
# A host name ("esx08", "esxi-02") is an ESXi's version.
_VERSIONED_PRODUCT = re.compile(r"vcenter|esxi?|esxi?[-_]?\d[\w\-]*|vsphere|nsx(?:-t)?|edge|매니저|manager|호스트|hosts?|\d+(?:\.\d+)*|u\d+",
                                re.I)


# The parts whose upgrade pages say "Versions" in the title (see part_version_terms) and the switch's names the index does
# not have: "vDS" is tokenised "v" "ds", so "vDS 버전 업그레이드 방법" never searched for the switch.
_PLURAL_TITLED_PART = re.compile(r"(?:스위치|포맷|형식)$|^(?:switch|v?ds|dvs|dvswitch|vdswitch|format)$", re.I)
_SWITCH_PART = re.compile(r"스위치$|^(?:switch|v?ds|dvs|dvswitch|vdswitch)$", re.I)


def _raised_versions(request: str) -> Tuple[bool, str]:
    """(a product's version raised, the part whose own version is raised or "") -- see version_raised and
    part_version_raised."""
    text = request or ""
    product, part = False, ""
    if _SUPPORT_ENDED.search(text):
        return False, ""
    for match in _VERSION_RAISED.finditer(text):
        before = re.findall(r"[0-9A-Za-z가-힣][\w\-가-힣]*", text[:match.start()])
        word = re.sub(r"의$", "", before[-1]) if before else ""
        if word and (_VERSIONED_PART.fullmatch(word) or _VERSIONED_PART_END.search(word)):
            part = part or word
        elif _VERSIONED_PRODUCT.fullmatch(word):
            # Only the products whose upgrade pages these are (#682 review R682r3-1): as "anything not a part", the version
            # was also taken out of "VCF Operations 버전 업그레이드 방법" and it opened Operations for Networks' pages over
            # main's p.2540; Avi, Photon OS, VCSA and vROps went to unrelated pages.
            product = True
    return product, part


def version_raised(request: str) -> bool:
    """Does the sentence ask how to raise a product's version ("vCenter 버전 올리기", "버전 업그레이드 절차")?

    Not a part's own version ("분산 스위치 버전 올리기", "하드웨어 버전 업그레이드"): see _VERSIONED_PART. Not an end of
    support either ("ESXi 7.0 지원 종료 후 버전 업그레이드"): see _SUPPORT_ENDED."""
    return _raised_versions(request)[0]


def part_version_raised(request: str) -> bool:
    """Does the sentence ask how to raise a part's own version ("분산 스위치의 버전 업그레이드", "디스크 포맷 버전 업그레이드")?"""
    return bool(_raised_versions(request)[1])


def part_version_terms(request: str) -> List[str]:
    """The documents' words for raising a part's own version: "versions" for the switch and the disk format, the switch's
    name for its abbreviations; empty for any other sentence.

    (#682 R682r2-4) The pages are titled in the plural -- "Upgrade vSphere Distributed Switch Versions", "Upgrade vSAN On-Disk
    Format Versions" -- and the index does not stem: with "version" alone "분산 스위치의 버전 업그레이드" and "분산스위치 버전
    올리기" went to KB 324546 (known issues of one DVS 6.5 upgrade), whose title says "upgrading" and "version". Not for the
    other parts: given to "VM 하드웨어 버전 업그레이드 방법" it opened p.8725, a Python client example."""
    part = _raised_versions(request)[1]
    if not part or not _PLURAL_TITLED_PART.search(part):
        return []
    words = ["versions"]
    if _SWITCH_PART.search(part) and not part.startswith(("스위치", "switch")):
        words += ["distributed", "switch"]
    return words


def is_api_book(kb_id: str) -> bool:
    """Is this document one of the manual's developer books (REST API, SDKs, PowerCLI, programming guides)?

    Args:
        kb_id: A section's document id, e.g. "vcf91-introduction-to-the-vmware-cloud-foundation-rest-api".

    Returns:
        True when a word of the id names a developer book. KB articles ("kb-...") never count.
    """
    if kb_id.startswith("kb-"):
        return False
    return bool(set(re.split(r"[-_]", kb_id.lower())) & _API_BOOK_WORDS)


# The sentences the glossary gives "add" to: T0·T1 게이트웨이 생성·만드·만들·추가 (KB_TERMS).
_GATEWAY_ADDED = re.compile(r"(?<![a-z0-9])(?:t|tier[\s-]?|티어\s*)[01]\s*게이트웨이\s*(?:생성|만드|만들|추가)", re.I)
_FEDERATED = re.compile(r"global\s*manager|federat|글로벌\s*매니저|페더레이션", re.I)
# (#530 F8) The same for VCF Automation's pages: "콘텐츠 라이브러리 만드는 방법" opened p.7269 Create an Organization Content
# Library in VCF Automation (84.0) over p.7155 Create a Content Library (83.3). A how-to that never names Automation or
# what only Automation has (organization, project, tenant, blueprint, catalog) is about vSphere's own page.
_AUTOMATION_PAGE = re.compile(r"\bin\s+VCF\s+Automation\b", re.I)
_AUTOMATION_ASKED = re.compile(r"automation|vcfa|오토메이션|조직|organi[sz]ation|(?<![a-z])org(?![a-z])|프로젝트|project|테넌트|tenant"
                               r"|블루프린트|blueprint|클라우드\s*템플릿|cloud\s*template|카탈로그|catalog|vm\s*apps|all\s*apps", re.I)
# The Supervisor's own copies ("… for Stand-Alone VMs in the Supervisor Environment"): the NSX bundle opened that one.
_SUPERVISOR_PAGE = re.compile(r"\bin\s+the\s+Supervisor\b|Supervisor\s+Environment|for\s+Stand-Alone\s+VMs", re.I)
_SCOPED_PAGE = re.compile(_AUTOMATION_PAGE.pattern + "|" + _SUPERVISOR_PAGE.pattern, re.I)
_PAGE_MARK = re.compile(r"\s*\(p\.\d+\)\s*$")


def _heading_words(heading: str) -> set:
    """A page heading's words without its page mark and the small words ("Create a …" / "Create an …")."""
    return {w for w in tokenize(_PAGE_MARK.sub("", heading or "")) if len(w) > 2 and w not in ("the", "and", "for")}
_SUPERVISOR_ASKED = re.compile(r"supervisor|슈퍼바이저|(?<![a-z])vks(?![a-z])|tkg|네임\s*스페이스|namespace|쿠버네티스|kubernetes"
                               r"|stand-?alone|독립\s*(?:형\s*)?vm", re.I)
# The sentence side says Federation in more ways than the page side needs (#487 admin re-QA, P2-2): "Standby GM 설정 방법",
# "Location 추가 방법" and "Local Manager 등록 방법" are Global Manager tasks, and with the Federation pages lowered they
# lost p.2773 / p.2771 / p.3525 to local pages (or to "찾지 못했습니다"). Only the sentence: "location" alone is in many
# page titles that are not Federation's ("Location of Log Files"), so a location counts when it is added or removed.
_FEDERATED_ASKED = re.compile(_FEDERATED.pattern + r"|(?<![a-z0-9])gm(?![a-z0-9])|local\s*manager|로컬\s*매니저|(?<![a-z])rtep"
                              r"|cross[\s-]*instance|(?:(?<![a-z])locations?|로케이션)\s*(?:을|를)?\s*"
                              r"(?:추가|등록|삭제|제거|생성|만들|만드|연결|add|remove|delete)|(?:add|remove|delete)\s+(?:an?\s+)?locations?", re.I)


# (#460 admin QA, first pass) With the API page lowered, "vCenter 업그레이드 절차 알려줘" opened KB 318864 -- "Error: Source
# vCenter Server has unsupported version of host profile while upgrading vCenter", a fix for one 6.7-era failure -- above
# the chapter p.2581 the sentence asks for. An article titled for a failure answers "it failed", not "how do I"; a how-to
# with no trouble told takes it down the same little. Titles only: a KB's section headings ("Issue/Introduction",
# "Resolution") are the same in every article.
# "error" anywhere in the title, not only at its head: most error articles are titled with the message in quotes first
# -- "An error occurred while consolidating disks" when deleting ... (KB 343510) took "디스크 통합 방법" from the how-to
# "Consolidating snapshots in the vSphere UI" (KB 344708) once the "...fails..." article above it was lowered. Of the
# 457 articles in the two bundles this reads 190 as failure articles (162 with the head-only rule).
_ERROR_TITLE = re.compile(r"\berrors?\b|\b(?:fails?|failed|failing|failure|unable to|cannot|can not|could not|"
                          r"unsupported|not supported)\b", re.I)
# A sentence that names a problem at all keeps the error articles where they were: "ESXi 호스트 접속 시 인증서 오류 해결
# 방법" and "스토리지 연결 끊김 해결 방법" are not told as trouble by `_told_trouble` (#394's narrower reading), and moving
# their KB answers was not the point (kb-line K25, K29 moved in the first try).
_PROBLEM_NAMED = re.compile(r"오류|에러|실패|장애|문제|끊김|끊겨|끊어|안\s*(?:돼|되|됨|될)|못\s*(?:해|하|함)|중단|멈춰|막혀|만료|해결|조치|복구|"
                            r"error|fail|issue|problem|broken|not responding|"
                            # (#460 admin QA, third pass) the everyday forms of "does not work": 안 켜져·안 열려·안 올라와·안 떠,
                            # 막혔·막힘, 멈췄·멈춤, 응답 없, 불가, 꽉 찼, 죽었, 퍼플 스크린, hang·down·stuck
                            r"(?<![가-힣])안\s*(?:켜|열|올라|뜨|떠|나와|나옴|들어|붙|보여|보임|잡혀|잡힘|먹|풀|맞|움직|작동|동작|시작)|"
                            r"못\s*(?:켜|열|쓰|써|붙|들어|올라|찾)|막혔|막힘|막힌|멈췄|멈춤|응답\s*(?:이\s*)?없|무응답|"
                            # (fourth pass) 불가 only where something cannot be done ("접속 불가", "불가능해"), not the setting "변경 불가".
                            # (fifth pass) Turned round: a list of verbs that may come before 불가 missed "켜기 불가", "업그레이드 불가" and
                            # the failure KB went down for "VM 전원 켜기 불가 방법" (KB 312675 -> a VCF Automation page). 불가 is a trouble
                            # unless a setting word follows it ("변경 불가 설정", "롤백 불가 여부", "vMotion 불가 조건"); 불가피 is not.
                            r"불가(?![능피])(?!\s*(?:설정|항목|조건|여부|목록|옵션|속성|값|필드))|불가능(?:해|하|함|한\s*(?:경우|상황))|"
                            r"꽉\s*(?:찼|참|차)|가득\s*(?:찼|참)|죽었|죽어|죽음|퍼플\s*스크린|purple\s*screen|psod|\bhang\b|\bhung\b|\bstuck\b|"
                            # a thing that is down, not "shut down 절차", "scale down", "power down", "down time"
                            r"(?<!shut )(?<!shut-)(?<!scale )(?<!power )(?<!power-)(?<!step )(?<!drop )(?<!break )(?<!roll )(?<!shutdown )\bdown\b(?!\s*-?\s*(?:time|시간))|"
                            # (sixth pass) the Korean form of a thing that is down: "다운됐을 때", "다운된 VM"
                            # (#530 F13, F15) not "셧다운된 호스트" (a host that was shut down, asked how to start) or "스케일 다운";
                            # and the other forms of being down: 다운되면 · 다운되는 경우 · 다운될 때 · 다운되어 있을 때 · 다운 시
                            r"(?<!셧)(?<!셧\s)(?<!스케일)(?<!스케일\s)다운\s*(?:됐|되었|돼|됨|된|되면|되는|될|되어|시(?![작키켜]))|"
                            # (fourth pass) "켜지지 않을 때", "진행되지 않는 경우": 지 않 + the form that says it is a trouble; "사용하지 않는 VM" is not
                            # (sixth pass) ...but "응답하지·동작하지·작동하지·부팅하지 않을 때" are (a system that does not work, not a choice not to), and "끄지 않아도 되는" is not
                            # (#530 F13) "재부팅하지 않을 경우" is a choice not to reboot, not a host that does not boot
                            # (#571 admin QA) ...unless the thing is the subject: "VM 이 재시작하지 않을 때" is a VM that does not come back
                            r"(?:(?<!하)|(?<=응답하)|(?<=동작하)|(?<=작동하)|(?<=시작하)(?<!재시작하)|(?<=기동하)"
                            r"|(?<=부팅하)(?<!재부팅하)|(?<=[이가]\s재부팅하)|(?<=[이가]재부팅하)|(?<=[이가]\s재시작하)|(?<=[이가]재시작하))"
                            r"지\s*않(?:을\s*(?:때|경우)|는\s*(?:경우|상황|문제)|아(?![도야])|았|음|으면|는다)",
                            re.I)


# (#460 admin QA, third pass) An article that says "error" in a title written as a guide is not a report of one failure: "Understanding
# SCSI Target NMP Errors and Conditions" (KB 338435), "Troubleshooting and understanding physical NIC ... error counters" (KB 341594),
# "Remediate SSH Host Key Mismatch Errors ..." (KB 316028), "LDAP Error Code 49 : Reset Machine Account Password ..." (KB 316608) are the
# page that tells how, so a procedure question keeps them.
_GUIDE_TITLE = re.compile(r"^\W*(?:understanding|troubleshooting|remediat\w*|resolv\w*|diagnos\w*|repair\w*|recover\w*)\b"
                          r"|[:\-\u2013]\s*(?:reset|fix|resolve|repair|recover|remediate)\b", re.I)


def is_error_article(kb_id: str, title: str) -> bool:
    """Is this a KB article written for one failure (its title names an error, a failure, "unable to", "unsupported")?

    Args:
        kb_id: The section's document id; only KB articles ("kb-...") count.
        title: The document's title.

    Returns:
        True for a KB article whose title tells a failure.
    """
    return kb_id.startswith("kb-") and bool(_ERROR_TITLE.search(title or "")) and not _GUIDE_TITLE.search(title or "")


def typed_words(request: str) -> frozenset:
    """The Latin words the person typed that name the subject: "vcenter", "vtpm", "nic", "machine" (three letters or more,
    not the stop words, not the action words)."""
    return frozenset(w for w in re.findall(r"[a-z0-9]+", (request or "").lower())
                     if len(w) >= 3 and w not in _STOPWORDS and w not in _ACTION_WORDS)


def names_typed(typed, title: str, heading: str = "") -> bool:
    """Does the section's title (with its heading) say every word the person typed? True when none was typed.

    Args:
        typed: `typed_words` of the sentence.
        title: The document's title.
        heading: The section's heading.

    Returns:
        Whether every typed word is among the title's words. This is what lets a page take another down for a procedure
        question (#460 admin QA, second pass): "Change or Reset the root account password in vCenter Appliance" does not
        say "machine", so it does not take KB 316608 ("... Reset Machine Account Password ...") down for "vCenter machine
        account password 리셋 방법"; "Update a VM Class Using Data Center CLI" says no "vcenter", so the failure KB 316436
        stays for "vCenter 이름 변경 방법"; no page is titled "vtpm", so KB 387992 stays for "vTPM 추가 방법".
    """
    words = set(re.findall(r"[a-z0-9]+", f"{title or ''} {heading or ''}".lower()))
    return all(w in words for w in typed)


# (#460 admin QA, third pass) Product names and the words a Korean verb brings with it say nothing about WHICH subject a sentence
# is about: "vCenter 머신 어카운트 패스워드 리셋하려면?" shares only "vcenter" with nearly every manual page ("vCenter Puppet
# configuration cloud template" took the first place from KB 316608), and "바꾸려면" is "change modify" for any page that
# changes anything. A page is about the subject when its title says the sentence's OWN nouns.
_PRODUCT_WORDS = frozenset((
    "v", "center", "vcenter", "sphere", "vsphere", "vm", "vms", "server", "servers", "esxi", "esx", "host", "hosts", "vcf",
    "nsx", "vsan", "cloud", "foundation", "vmware", "client", "appliance", "manager", "sddc", "virtual",
))
_FILLER_WORDS = frozenset((
    "change", "modify", "get", "status", "verify", "view", "take", "taking", "procedure", "process", "creation",
    "power", "poweron", "start", "step", "steps", "guide", "method", "show", "list", "use", "using", "new", "all",
    # "절차 요약해줘" asks for the procedure in short: the summary is how it is told, not what it is about
    "summary", "summaries", "summarize", "summarise", "overview",
))


def _subject_stems(words) -> frozenset:
    kept = {w for w in words if len(w) >= 3 and not w.isdigit() and w not in _ACTION_WORDS and w not in _STOPWORDS
            and w not in _PRODUCT_WORDS and w not in _FILLER_WORDS}
    stems = {w[:5] for w in kept}
    return frozenset(s for s in stems if not any(t != s and s.startswith(t) for t in stems))


def subject_groups(request: str) -> tuple:
    """The sentence's own subject nouns, one group per noun: the Latin words it typed, and the English the glossaries give for
    each Korean term it used (one term gives "certificate ssl authentication" -- one noun, not three).

    Args:
        request: The user's sentence.

    Returns:
        Groups of word stems (five letters, shorter words whole); a noun is said by a title that has any stem of its group.
        Action, stop, product and filler words are not nouns. Empty when the sentence names nothing but the product
        ("vCenter 업그레이드 절차").
    """
    # The same words as expand_kb_terms: "regenerate" from a vCLS 재생성 is not a noun the page has to say (VCLS_REMADE_TERMS).
    lowered = _without_vcls_remade((request or "").lower(), request or "")
    lists: List[List[str]] = [[w] for w in typed_words(request)]
    held = _held_back_terms(request)
    for term in _KB_TERMS_BY_LENGTH:
        if term in held:
            continue
        haystack = lowered
        for longer in _REVERSED_BY.get(term, ()) + _LETTERS_INSIDE.get(term, ()):
            haystack = haystack.replace(longer, " ")
        if term in haystack:
            lists.append(KB_TERMS[term].split())
    spans: List[Tuple[int, int]] = []
    for key in _GLOSSARY_KEYS:
        start = 0
        while True:
            idx = lowered.find(key, start)
            if idx < 0:
                break
            span = (idx, idx + len(key))
            if not any(a <= span[0] and span[1] <= b for a, b in spans):
                spans.append(span)
                lists.append(_GLOSSARY[key].split())
            start = idx + 1
    groups = []
    raised = _subject_stems(["version"]) if version_raised(request) else None
    for words in lists:
        stems = _subject_stems(words)
        # The version raised is the move, not a noun the page must say (see version_raised): as the one noun of "vCenter 버전
        # 올리기" it kept "Upgrading vCenter and NSX Manager" from counting as a plain page.
        if stems and stems not in groups and stems != raised:
            groups.append(stems)
    return tuple(groups)


def _noun_count(groups, title: str, heading: str = "") -> int:
    """How many of the sentence's subject nouns the page's name says."""
    words = set(re.findall(r"[a-z0-9]+", f"{title or ''} {heading or ''}".lower()))
    return sum(1 for g in groups if any(w.startswith(t) or w.endswith(t) for t in g for w in words))


def names_subject(groups, typed, title: str, heading: str = "", article: bool = False) -> bool:
    """Does the page's title say what the person typed in Latin letters, apart from the product?

    Args:
        groups: `subject_groups` of the sentence.
        typed: `typed_words` of the sentence.
        title: The document's title.
        heading: The section's heading.
        article: Whether the page is a KB article. Its title is its own, so the product the sentence typed counts there: "How to
            Upgrade the vSphere Kubernetes Service (VKS) Version" is not about the vCenter of "vCenter 업그레이드 호환성 확인 방법".

    Returns:
        Whether every typed word that is not a product name is among the title's words. When the sentence names nothing but
        the product ("vCenter 업그레이드 절차": no groups) the product is the subject and counts. "Change or Reset the root
        account password in vCenter Appliance" says two of the three nouns of "machine account password" but not "machine".
    """
    if not groups and not typed:
        # (#460 admin QA, fifth pass) Nothing to say: "VM 전원 켜기 불가 방법" has no typed word ("VM" is too short) and no subject
        # noun, and names_typed(empty) made every page of every book "plain" -- a VCF Automation page took the failure KB down.
        return False
    if not groups:
        return names_typed(typed, title, heading)
    return names_typed(frozenset(typed) if article else frozenset(typed) - _PRODUCT_WORDS, title, heading)


def page_name(kb_id: str, title: str, heading: str) -> str:
    """What a page is called: a manual page's title is the book's slug, so its heading is its name; an article's title is, and
    not the sections under it ("Configure EVC mode on the Cluster:" in KB 318962, the article that says to turn EVC off, made it
    say more of "EVC 모드 켜는 방법" than KB 324552, #460 admin QA fourth pass)."""
    return (title or "") if kb_id.startswith("kb-") else (heading or "")


def names_whole_subject(groups, title: str, heading: str = "") -> bool:
    """Does the title say every subject noun and little besides? A developer-book page like that is the page asked for
    ("Creating a Tag" under "태그 만드는 방법": one noun, which `titled_for_subject`'s three words cannot reach)."""
    if not groups or _noun_count(groups, title, heading) < len(groups):
        return False
    words = set(re.findall(r"[a-z0-9]+", re.sub(r"\(p\.\s*\d+\)", " ", f"{title or ''} {heading or ''}").lower()))
    stems = {t for g in groups for t in g}
    others = {w for w in words if not any(w.startswith(t) or w.endswith(t) for t in stems)} \
        - _ACTION_WORDS - _STOPWORDS - _PRODUCT_WORDS
    return len(others) <= 2


def titled_for_subject(title: str, wanted) -> bool:
    """True when the section's title says three or more of the sentence's subject words and not much besides.

    A section of an API book is lowered for a procedure question (`is_api_book`) because its tables answer "what does
    this call take", not "how do I". That is wrong for a section titled for the very thing asked: "Create a Tier-1
    Gateway" under "T1 게이트웨이 생성 방법" is the right topic in the wrong book, and lowering it hands the first place to
    "Create a Transit Gateway in VCF Automation" (#460 QA, #463). "Table 1906 User Operations" under "vCenter 업그레이드
    절차" shares none.

    Args:
        title: The section's title.
        wanted: The sentence's query words (its own tokens plus the dictionary's English).

    Returns:
        Whether at least three words of `wanted`, apart from the action and stop words, are in the title, and the title
        has no more than two other words (#463).
    """
    subject = set(wanted) - _ACTION_WORDS - _STOPWORDS
    words = set(tokenize(re.sub(r"\(p\.\s*\d+\)", " ", title or "")))
    # A title that says the subject and then goes on about something else is that something else's page: "Add an Existing
    # Tier-1 Gateway to a Specific Edge Cluster" (PowerCLI) says tier, 1 and gateway too, and with the manual's own
    # "Add an NSX Tier-1 Gateway" in the bundle it took first place (#463). Up to two other words are allowed ("Configuring a
    # vSAN Stretched Cluster or Two-Host Cluster": two, host).
    others = words - subject - _ACTION_WORDS - _STOPWORDS
    return len(subject & words) >= 3 and len(others) <= 2


def asks_guidance(request: str) -> bool:
    """"...해야 해?", "...해도 돼?": a question about what is allowed or
    recommended, which a design page answers and a procedure does not."""
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    return any(word in packed for word in _GUIDANCE)


def object_phrases(request: str) -> List[str]:
    """The multi-word names standing right before an object marker (을/를).

    Korean marks the thing a sentence is about: "엣지 클러스터를 ... 공유해도
    돼?" is about the edge cluster, whatever else it mentions. Only phrases
    (two words or more) count, the same way phrases_in() works.

    Args:
        request: The user's sentence.

    Returns:
        Lower-case English phrases for the noun phrase before each 을/를;
        empty when the sentence has no object marker or the noun has no
        multi-word expansion.
    """
    out: List[str] = []
    for span in re.findall(r"([A-Za-z0-9가-힣 .\-]{2,40}?)\s{0,%d}[을를](?![가-힣])" % BLANK_RUN, request or ""):
        tail = " ".join(span.split()[-3:])
        packed = re.sub(r"[^0-9a-z가-힣]+", "", tail.lower())
        for term, expansion in KB_TERMS.items():
            if " " in expansion and not term.isascii() and term in packed:
                out.append(expansion.lower())
        words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9.\-]*", tail)]
        if len(words) >= 2:
            out.append(" ".join(words[-2:]))
    return out


def phrases_in(request: str) -> List[str]:
    """The multi-word names this sentence uses.

    A bag of words cannot tell "Shut Down the Management Domain" from "Shut
    Down a Workload Domain": both carry every word of the question but one.
    The phrase can.

    Args:
        request: The user's sentence.

    Returns:
        Lower-case phrases of two or three words -- the English ones the
        person typed, plus the multi-word expansions of the Korean terms.
    """
    out: List[str] = []
    # Only words that stand side by side. Joining every English word in the
    # sentence turned "vCenter 업그레이드가 VM 하드웨어..." into the phrase
    # "vcenter vm", which matched an unrelated article titled "...new
    # vCenter VM's...".
    for run in re.findall(r"[A-Za-z][A-Za-z0-9.\- ]*", request or ""):
        words = [w.lower() for w in run.split() if w]
        for size in (3, 2):
            for at in range(len(words) - size + 1):
                out.append(" ".join(words[at:at + size]))
    packed = re.sub(r"[^0-9a-z가-힣]+", "", (request or "").lower())
    # Not behind _REVERSED_BY / _LETTERS_INSIDE, on purpose (#320 QA, #326): those keep a short word from
    # firing inside a longer one for the single TOKENS expand_kb_terms adds. Here the unit is the whole
    # expansion string ("remove removal decommission undeploy" for 제거), which must appear verbatim in a
    # title or heading to count, so a spurious one from "중복제거" matches nothing, and the QA probe of nested
    # keys (#325) found no first place hurt. If an expansion is ever a real heading phrase, guard it here too.
    for term, expansion in KB_TERMS.items():
        if " " in expansion and not term.isascii() and term in packed:
            out.append(expansion.lower())
    return out


# "VCF 재부팅 절차 알려줘" opened KB 323617, the ESXi root password reset (159, 11-10, #450): the API index reads 재부팅 as
# "reset reboot" (a VM's reset operation), and "reset" plus "procedure" is what that article says. In the documents a
# reboot is not a reset. And for the platform as a whole -- VCF, the infrastructure, a domain -- the pages that answer are
# the shutdown and startup ones, not an article that says "reboot".
_REBOOT_WORD = re.compile(r"재부팅|리부팅|재시작|다시\s*시작|(?<![A-Za-z])re-?boot(?![A-Za-z])|(?<![A-Za-z])restart(?![A-Za-z])", re.I)
_RESET_WORD = re.compile(r"리셋|초기화|재설정|(?<![A-Za-z])reset(?![A-Za-z])|비밀번호|패스워드|password", re.I)
_PLATFORM_WORD = re.compile(r"(?<![A-Za-z])vcf(?![A-Za-z])|인프라|전체|클라우드\s*파운데이션|cloud\s*foundation", re.I)
_REBOOT_OF_A_PART = re.compile(r"호스트|(?<![A-Za-z])hosts?(?![A-Za-z])|esxi?(?![A-Za-z])|(?<![A-Za-z])esx\d|(?<![A-Za-z])vms?(?![A-Za-z])|가상\s*머신"
                               r"|vcenter|(?<![A-Za-z])vc(?![A-Za-z])|nsx|엣지|edge|서비스|service|에이전트|agent|어플라이언스|appliance"
                               r"|스위치|switch|클러스터|cluster|매니저|manager|vsan|데이터스토어|datastore|서버|server", re.I)


def reboots_the_platform(text: str) -> bool:
    """A reboot (restart) of VCF, the infrastructure or a domain as a whole -- no host, VM, service or manager named."""
    text = text or ""
    return bool(_REBOOT_WORD.search(text) and _PLATFORM_WORD.search(text) and not _REBOOT_OF_A_PART.search(text)
                and not _RESET_WORD.search(text))


def expand_korean_kb(text: str) -> List[str]:
    """expand_korean for the documents: a reboot is not the API's reset unless a reset is asked for."""
    out = expand_korean(_without_vcls_remade(text))
    if _REBOOT_WORD.search(text or "") and not _RESET_WORD.search(text or ""):
        out = [t for t in out if t != "reset"]
    return out


def expand_kb_terms(text: str) -> List[str]:
    """Map Korean troubleshooting words to the English the articles use.

    Args:
        text: The user's sentence. Matched as substrings, longest first, so
            attached particles ("인증서가", "업그레이드하는") still hit.

    Returns:
        English tokens for every matched term; empty when nothing matches.
    """
    lowered = (text or "").lower()
    if _meaning_of_an_alert(text):
        # "<서비스 이름> 상태 경보는 무슨 뜻이야": the alert and state words are the wrapper, the service is the
        # subject. Expanded to "status alarm" they picked the article TITLED "... status alarm" (KB 316579,
        # IPMI) over the service's own articles (#434).
        lowered = _ALERT_WRAPPER.sub(" ", lowered)
    remade = vcls_remade(text)
    lowered = _without_vcls_remade(lowered, text or "")
    out: List[str] = []
    # How a backup is set up or run: the pages say configure, start, schedule (#449).
    if asks_to_back_up(text):
        out.extend(("configure", "start", "schedule"))
    held = _held_back_terms(text)
    for term in _KB_TERMS_BY_LENGTH:
        if term in held:
            continue
        haystack = lowered
        # "비활성화" (disable) holds "활성화" (enable) as a substring. Matched blindly, a question about
        # turning something OFF also asked for the pages about turning it ON, and those won on the
        # title (159 11-05, #301 side issue: "중복제거를 비활성화 하는 방법" ranked Enable Global
        # Deduplication above Disable Deduplication). The longer word has used up those characters.
        for longer in _REVERSED_BY.get(term, ()) + _LETTERS_INSIDE.get(term, ()):
            haystack = haystack.replace(longer, " ")
        if term in haystack:
            out.extend(KB_TERMS[term].split())
    if remade:
        out.extend(VCLS_REMADE_TERMS)
    if reboots_the_platform(text):
        out.extend(("shutdown", "shutting", "startup", "starting"))
    out.extend(impact_terms(text))
    if version_raised(text) and "upgrading" not in out:
        # The chapter is "Upgrading vCenter and NSX Manager"; 올리 gives only upgrade update (see version_raised).
        out.append("upgrading")
    out.extend(t for t in part_version_terms(text) if t not in out)
    return out

# "너가 가지고 있는 Broadcom KB 의 문서 리스트", "어떤 문서를 가지고 있어?":
# a question about the documents themselves, not about one of them. The
# model refused it without a tool call on 159 (demo, 2026-10-20); the
# server answers with what is loaded, by family, and how to ask.
_DOC_INVENTORY = re.compile(
    r"(?:문서|kb|매뉴얼|자료|지식\s*베이스|knowledge\s*base|documents?|manuals?|articles?)"
    r"[^\n]{0,16}?(?:목록|리스트|list|종류|범위|몇\s*(?:개|편|건)|how\s+many|what\s+kind)"
    r"|(?:어떤|무슨|어느|what|which)\s*(?:\w+\s+){0,2}(?:문서|kb|매뉴얼|자료|documents?|manuals?|articles?)"
    r"|(?:가지고|갖고|들고|보유|보유한|보유하고)[^\n]{0,8}(?:문서|kb|매뉴얼|자료)"
    r"|(?:문서|kb|매뉴얼|자료)[^\n]{0,8}(?:가지고|갖고|들고|보유)",
    re.I)


def asks_document_inventory(text: str) -> bool:
    """Is this a question about which documents are held, not about one?"""
    return bool(_DOC_INVENTORY.search((text or "").strip()))


_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)\b.*?</\1>", re.I | re.S)
_HEADING_HTML = re.compile(r"<h[1-4][^>]*>(.*?)</h[1-4]>", re.I | re.S)
_TITLE_HTML = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
# 다른 KB 로 가는 링크. href 에 문서 번호가 들어 있어 추측 없이 가려낼 수
# 있다. 태그를 걷어내면 번호가 사라지므로, 걷어내기 전에 표식으로 바꿔 둔다.
# 표식은 색인이 끝난 뒤 `_resolve_links` 가 없앤다 -- 갖고 있는 문서면 KB
# 번호를 붙여 되물을 수 있게 하고, 없으면 없다고 밝힌다.
_KB_LINK = re.compile(
    r'<a\b[^>]*href="[^"]*?/article/(\d+)[^"]*"[^>]*>(.*?)</a>', re.I | re.S)
_LINK_OPEN, _LINK_MID, _LINK_CLOSE = "\x00", "\x01", "\x02"
_LINK_MARK = re.compile(r"\x00(\d+)\x01(.*?)\x02", re.S)
# 갖고 있지 않은 문서라고 화면에 밝히는 말. 눌러도 안 나온다는 것을 미리
# 알려 주면 막다른 길이 되지 않는다.
NOT_HELD = "(미보유)"
# What the reader sees instead (2026-10-22): "(미보유)" meant nothing to the showcase audience and
# the model rewrote it as "(미보요)". The href always carries the number, so the article's own
# Broadcom page is named -- it opens, which a marker never did. The index still reads NOT_HELD
# (`_index_text`), so search scores and the routing baseline do not move.
BROADCOM_KB_URL = "https://knowledge.broadcom.com/external/article/{n}"
_NOT_HELD_LINK = re.compile(r"\(" + re.escape(BROADCOM_KB_URL.format(n="")) + r"\d+\)")


def _index_text(text: str) -> str:
    """The text as the index has always read it: a Broadcom link counts as NOT_HELD."""
    return _NOT_HELD_LINK.sub(NOT_HELD, text) if "knowledge.broadcom.com" in text else text


_SECTION_LINE = re.compile(r"^##\s+(.*)$")
_BLANK = re.compile(r"\n{3,}")
_SENTENCE = re.compile(r"(?<=[.!?。])\s+|\n")

# Signals that the answer lives in a document: why / how / procedure /
# recommended / error code.
_DOC_WORDS = (
    "왜", "어떻게", "어떡", "방법", "절차", "순서", "권장", "권고", "가이드",
    # "LED 가 주황색이면 무슨 뜻이야?", "7050SX2-72Q 전원 사양": meaning and
    # specifications live in a manual (2026-10-16).
    "무슨 뜻", "무슨뜻", "의미", "사양", "스펙", "specification",
    # Korean entries are matched with spaces removed: packed spellings.
    "로그경로", "로그파일", "로그위치", "로그는어디", "로그어디", "log file", "log path",
    "문서", "kb", "지원되", "지원하", "요구사항", "요건", "호환", "제한사항",
    "베스트", "모범", "원인", "해결", "조치", "트러블", "설정하", "설치",
    # Documentation verbs. They only decide the route once the live words
    # and the weak ones above have had their say, so "DRS 설정 보여줘" still
    # goes to the inventory.
    "교체", "갱신", "복원", "순환",
    # "NSX Edge 노드 재배포" -- a task named as a noun, like 교체·갱신 -- read the whole sentence as a transport node's
    # name and answered "그 이름의 노드는 없습니다" (159, #632).
    "재배포", "redeploy",
    "업그레이드", "마이그레이션", "하려면", "려면", "하는법", "why", "how",
    "guide", "procedure",
    "recommend", "best practice", "supported", "requirement", "compatib",
    "troubleshoot", "resolve", "workaround", "documentation",
    # Sentences that state a symptom. "라이선스 서버에 연결이 안 돼" carries no
    # question word, but the answer is in a document. In live checking every one of
    # these leaked to the API path.
    "안돼", "안됨", "안된다", "안올라", "못올라", "실패", "오류", "에러",
    "안떠", "안뜨", "안뜸", "끊겨", "끊김", "잠겼", "잠겨", "잠김", "먹통",
    "degraded", "locked", "lockout",
    # Release notes and what changed in a version are documentation.
    "릴리스노트", "릴리즈노트", "release note", "바뀐것", "바뀐점", "변경사항",
    "새기능", "what's new", "whatsnew", "해결된문제", "fixed issue", "resolved issue",
    "알려진이슈", "알려진문제", "knownissue", "fails", "failed", "failure",
    "cannot", "unable", "does not work", "not working", "error",
)
# 재배포 and redeploy are matched as substrings like every word above, and that was too wide for these two (#637 admin QA,
# 637-2/637-3): "edge-node-01 재배포 됐어?", "엣지 노드 재배포 중이야?", "재배포 진행 중인 엣지", "edge-01 재배포 이력" ask
# whether it happened, and main answered them from the node (by name, or the Edge table); "vm-redeploy 어디 있어?" is a
# VM's name. Rung 12 reads the sentence with these taken out, so they fall where they fell before 재배포 was a document
# word. A list of the tails that say "done" was tried first (#644) and missed the next ones ("재배포됨?", "재배포 결과",
# "재배포 성공했어?", "재배포 끝?" -- 637R-1), so it is the other way round: 재배포 asks a document only when it ends the
# sentence ("NSX Edge 노드 재배포") or a how-to tail follows it (방법·절차·하는·하려·해줘·해주·순서·어떻게); anything else
# after it is a question about this one's state, left to the rungs below as before. Matched on the packed sentence (no
# blanks), one alternation and no repeat. 상태 is not a tail: it is a live word, and rung 9 has already taken it.
_REDEPLOY_NOT_ASKED = re.compile(r"재배포(?![?.!~]*$|방법|절차|하는(?:법|방법|절차|순서)|하려|해줘|해주|순서|어떻게)")
# A name's part: a letter, digit, "_" or "-" right against it ("vm-redeploy", "edge-redeploy-01", "redeployed").
_REDEPLOY_IN_A_NAME = re.compile(r"(?<=[a-z0-9_-])redeploy|redeploy(?=[a-z0-9_])")
# Signals that the question is about this environment right now. When one is
# present the answer is the API, not a document.
# Words that name this environment's rows. Nothing outranks these.
_LIVE_WORDS = (
    "목록", "리스트", "몇", "개수", "대수", "현재", "지금", "상태",
    "얼마", "여유", "켜져", "꺼진", "list all", "how many", "count", "current",
    "vm들", "vm이", "vm은", "vm을", "별로", "갯수",
)
# Weaker: they usually mean rows ("Tools 미설치 VM들의 게스트 OS 보여줘"), but
# they are just "show me", so a word that can only mean a document -- 목차,
# 개요 -- outranks them. "VCF 종료 절차 목차 보여줘" went to the inventory on
# the strength of its "보여".
_WEAK_LIVE_WORDS = (
    "보여", "조회", "필요한", "되어있", "돼있", "되어 있", "돼 있", "show me",
)
# A table of contents is a thing only a document has.
# "...해도 돼?" / "...해야 해?" ask for guidance, which only a document gives,
# even when the sentence also says "별로" ("워크로드 도메인별로 분리해야 해").
# "문서 보여줘", "매뉴얼에서 찾아줘": the person asked for a document, and
# the live word in "보여줘" must not turn that into an inventory question
# -- "Troubleshooting vSphere Supervisor 문서 보여줘" went to the VKS
# redirect instead of the page of that title (2026-10-19).
# A build/version mapping table (KB 86165) is a thing only a document has too (#394) -- matched on the packed
# sentence, so the three spellings; a bare 매핑표 is not here ("VM 과 포트그룹 매핑표" is this environment's, A on #405).
_DOCUMENT_ONLY = ("목차", "개요", "outline", "table of contents", "문서", "매뉴얼", "설명서",
                  "번호매핑표", "빌드매핑표", "버전매핑표")
# "ESX 9.0 에서 지원 안 되는 CPU 목록" (#394): what the product no longer supports is the product's list (KB 428874),
# not this environment's -- 목록 in it took rung 9 and the host summary answered. Not when the sentence names a kind
# of object this environment has ("Tools 지원 안 되는 VM 목록", "지원 안 되는 하드웨어 버전의 VM 목록", "미지원 상태인
# VM 몇 대야": the VM's tools_status / hardware version are rows here, A's review of #405). A version number cannot
# be the guard: _CONCEPT reads the sentence without product nouns, where "ESX 9.0" is already gone.
_UNSUPPORTED_DOC = re.compile(r"지원\s*(?:안\s*(?:되|돼)|되지\s*않|불가)|미지원|deprecated", re.I)
_ENV_OBJECT_KIND = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|호스트|(?<![a-z])hosts?(?![a-z])|데이터\s*스토어|datastore"
                              r"|클러스터|cluster|스냅샷|snapshot|포트\s*그룹|port\s*group", re.I)


# "L40S vGPU 프로파일 종류" (#394): the profile types a GPU model offers are NVIDIA's page ("Q-Series Types for L40S"),
# and 종류·프로파일 are inventory words, so a VM table answered. Only with a card model in the sentence (a bare "vGPU
# 프로파일 종류" may be this environment's), no object of this environment, no name, nothing said about now.
_GPU_PROFILE_KINDS = re.compile(r"(?<![a-z0-9])(?:l40s?|a(?:10|16|30|40|100)|h(?:100|200)|t4)(?![a-z0-9])"
                                r"[^?]{0,24}?프로\s*파일\s*(?:의\s*)?(?:종류|유형|타입)", re.I)


def asks_gpu_profile_kinds(request: str) -> bool:
    """Does the sentence ask which vGPU profile types a card offers, with nothing of this environment in it?"""
    text = request or ""
    found = _GPU_PROFILE_KINDS.search(text)
    # "ks-vro 의 L40S 프로파일 종류": something's own profile ("의" right before the card) is this environment's.
    if not found or re.search(r"의\s*$", text[:found.start()]):
        return False
    return bool(not _ENV_OBJECT_KIND.search(text) and not _FACT_NOW.search(text) and not _names_a_thing(text))


def asks_unsupported_list(request: str) -> bool:
    """Does the sentence ask what the product does not support, with no object of this environment in it?

    A name counts as an object ("esx08 에서 지원 안 되는 장치" is this host's, not a document: the documents had
    nothing and the answer was a dead end, A's note on #405)."""
    text = request or ""
    return bool(_UNSUPPORTED_DOC.search(text) and not _ENV_OBJECT_KIND.search(text) and not _names_a_thing(text))
_GUIDANCE = ("해도돼", "해도되", "야해", "야하나", "야되", "야돼", "야할까",
             "할수있어", "할수있나", "가능해", "가능한가", "괜찮", "되나요", "돼요")
# "GPU 상태 확인하는 방법" is a how-to even with the live word "상태" in it
# (2026-10-16). Route-only: a how-to wants the procedure page, so this is
# not _GUIDANCE (which demotes procedures).
# "해결 방법" is a how-to too: the model reworded the incident chip to "ESXi 호스트가
# 응답 없음(Not Responding) 상태일 때 해결 방법", and with "상태" counted as live and
# nothing else firing, the remedy came back as the host list -- fifteen times in a
# row, the model retrying the same call (159, 2026-10-26 23:45). The original chip
# only reached the KB by luck ("상태야, 해결" packs to "…야해…", a _GUIDANCE word).
# "재시작 명령어" asks how, as "재시작 방법" does (200-question run, 2026-10-29).
_HOWTO = ("하는방법", "하는법", "확인방법", "보는방법", "해결방법", "조치방법", "명령어", "커맨드")
# A request for steps: the whole-article answer leads with a procedure, not the background.
_ASKS_STEPS = re.compile(r"방법|절차|how\s+to|steps|procedure", re.I)
# "서버 전원이 안 켜져": a symptom is a document question even though 전원
# is a live word -- the server cannot press the button, the manual says
# what to check (Lenovo "Power on and power off problems", 2026-10-19).
# "vCenter root 비밀번호 잊어버렸어" (#393): a lost password is told as a symptom, and the live word 비밀번호
# alone sent it to the credentials table. 잊어버·분실 (#393, #396); "잊었" is not added here (A).
_SYMPTOM = ("안켜", "켜지지않", "부팅이안", "부팅안", "안꺼", "꺼지지않", "잊어버", "분실")
# "TRUSTED_ROOTS 인증서 만료 alarm 이 떠", "NSX password expired 경고가 계속 떠" (#393, rung 5'): an alert told by
# the name the product gave it, and said to be showing. That is a document question -- what it means, what to
# do -- and with no rung to say so it fell to live and the roadmap gate sent it to another product's table.
# Three signs at once, so "알람이 떴어" or "VSAN 알람 떴어" stay live: a name (an UPPER_CASE_TOKEN with an
# underscore, or one of a closed list of alert phrases), the word alert/alarm, and a verb that says it is
# showing. A word for a record or a state keeps the sentence live ("TRUSTED_ROOTS 알람 몇 건", "... 현황").
_ALERT_NAME = re.compile(r"(?<![A-Za-z0-9_])(?-i:[A-Z][A-Z0-9]*_[A-Z0-9_]+)(?![A-Za-z0-9_])"
                         r"|(?<![a-z])(?:password\s+expired|certificate\s+(?:status|expir\w*)|license\s+expir\w*"
                         r"|not\s+responding|lost\s+connection|connection\s+lost)(?![a-z])", re.I)
_ALERT_WORD = re.compile(r"알람|알림|경고|경보|alarm|alert", re.I)
_ALERT_SHOWS = re.compile(r"(?<!어)떠|떴|뜨|뜬|뜹|나와|나옴|나옵|올라와|발생|계속")
_ALERT_RECORD = re.compile(r"목록|현황|몇\s*(?:건|개)|이력|지난|최근|어제|오늘|보여|조회|상태|\blist\b|history|count"
                           # "TRUSTED_ROOTS 알람 현재 떠 있어?" asks the state now, not what the alert means (#403 QA M1)
                           r"|지금|현재|있어\s*[?？]|있나|있는지", re.I)
# "Recent Tasks 에 멈춘 작업 지우는 법", "CBT 가 뭐야?", "ESXi NTP 시간이 안 맞아" (#394, #396): the three shapes below
# came back as live rows or "답하는 방법을 모르는 질문" with the article loaded. "하는법/하는방법" are in _HOWTO
# (a closed list with a ledger); "...는 법/방법" after any other verb (지우는, 찾는, 켜는 ...) had no word.
_HOWTO_VERB = re.compile(r"(?<!읽)(?:는|은)\s*(?:법|방법)(?![가-힣])")
# An English term and "what is it": "CBT 가 뭐야?". Korean nouns are left out on purpose ("상태가 뭐야" is a live
# question); an object of this environment (esx08) is a live question too.
_TERM_WHAT = re.compile(r"(?<![가-힣A-Za-z0-9])[A-Za-z][A-Za-z0-9\-/]{1,24}\s*(?:이|가|은|는)?\s*"
                        r"(?:뭐야|뭔가요|뭐예요|뭐에요|뭐지|무엇이야|무엇인가요)\s*[?.!]*\s*$")
# Four ways of asking a document that no rung knew (#510, 159 11-11): what a thing's trouble does to another ("라이선스 서버가
# 다운되면 vCenter 에 무슨 영향이 있어?"), where to get it ("VCF 9.0 다운로드 어디서 받아?"), where it is kept ("다운로드 링크"),
# and what a label means ("Arista 7050 상태 LED 의미"). Each of the first two came back as "무엇의 목록인지 알려 주세요" or as an
# API call to the load balancers (the deployed vcenter.yaml has 1,354 operations, so "no API found" is rare and the words
# of the sentence find some operation) -- a fallback after the API search cannot reach them. The tone itself is the signal,
# read before the live words, with the guards of rung 5'': a word for rows (목록·몇 대·이력 ...), now (지금·현재), a name, and
# a kind of object of this environment (VM·호스트·데이터스토어 ...: "영향 받는 VM" is the VMs now). "상태" does not count against
# "의미/뜻" ("상태 LED 의미" is the label's, not the state), but a state asked as it is ("버전이 어떻게 돼") does.
# (#764 K-11, #827 review R827-1/2/4) Only the license server: any other subject before "다운 영향" took the wrong
# manual in one copy or the other (세그먼트·T0·ESXi·SDDC Manager·PSC·NTP 서버·NSX Edge, "셧 다운"). The whole sentence.
_DOWN_IMPACT_SAID = (r"^\s*(?:라이선스\s*서버|license\s*server)\s*다운\s*영향(?:\s*(?:은|이|도|좀|알려\s*줘|알려\s*주세요|"
                     r"알려줄래|설명해\s*줘|뭐야|뭔가요|있어|있나요|궁금해|[?.!~]))*\s*$")
_DOC_TONE_EFFECT = re.compile(r"(?:무슨|어떤)\s*영향|영향(?:이|은|을|도)?\s*(?:있|없|미치|받|가)|영향\s*(?:보여|알려|설명)"
                              # (#764 K-11) The same asked as a noun phrase, the whole sentence: "라이선스 서버 다운 영향"
                              # (#822 QA F1: "T0 다운 영향 받는 세그먼트" is the segments now). The English "down impact"
                              # is left to main: it fetched the license-server KB for "vCenter down impact" (F4).
                              r"|" + _DOWN_IMPACT_SAID, re.I)
# "어디서" and "어디에서" are the same word, and "다운로드는 어디서 해?" asks the same thing as "어디서 다운로드해?" (#515 admin QA F6).
_DOC_TONE_WHERE = re.compile(r"어디(?:서|에서)\s*(?:받|다운|내려|구할|구해|얻)|다운로드\w{0,2}\s*어디(?:서|에서)\s*(?:해|하)"
                             r"|(?:받는|내려받는|다운로드(?:\s*받는)?)\s*(?:곳|위치|링크|경로|주소)")
# The English "download link/url" (#764 K-11) is left to main: "VCF 9 download URL" and "ESXi 9.0 download url" opened
# unrelated pages (#827 review R827-2), as "where can I see …" took live tables (#822 QA F1·F3·F5).
# (#764 K-59) Whether the NIC counters can be reset at all -- the manuals', not this environment's table:
# "NIC 카운터 리셋 돼?". The "known issue" / "(most) common … issues" readings are left to main (#822 QA F3·F5: they opened
# KB 440630 for "most common storage path issues?" over the live path table, KB 324546 for "NIC 드롭 known issue 있어?").
_DOC_TONE_KNOWN = re.compile(
    # (#827 review R827-3) The NIC counters only, asked whether it can be done -- not whether it was done ("되었나요"),
    # not the bare "카운터" (p.8909), not vmnic stats (KB 318898): the whole sentence.
    r"^\s*NIC\s*(?:카운터|counters?)\s*(?:를\s*|가\s*)?(?:리셋|초기화)\s*(?:이\s*|가\s*)?(?:돼|가능(?:해|한가요|할까)?)\s*[?.!~]*\s*$", re.I)
_DOC_TONE_MEANS = re.compile(r"(?:의미|뜻)(?:이|가|은|는)?\s*(?:뭐|뭔|무엇|알려|설명)|(?:무슨|뭔|어떤)\s*(?:의미|뜻)(?:이야|이에요|인가요?|이지|이죠|인지|예요|야)?\s*[?.!~]*\s*$|(?:의미|뜻)\s*[?.!~]*\s*$")
# Three guards (#515 admin QA, deployed vcenter.yaml): the tone alone took this environment's questions to unrelated pages.
#   - "영향" is a document question only when it asks what WOULD happen ("다운되면", "끊기면", "재부팅 시", "들어가는 경우"):
#     "이번 장애 영향 알려줘", "이 문제 영향이 있어?" ask about now and went to KB 344928 / KB 345227; "어떤 세그먼트가 영향
#     받아?" asks which rows (the T1 -> segment table was replaced by "Add Segments for the Cross-Instance Tier-0").
#   - "백업 받는 곳/경로" is where backups are written ("백업(을) 받다" = take a backup), not a download: "vCenter 백업 받는 곳
#     어디로 설정돼 있어?" lost the backup job API to p.4262 File-Based Backups ★★★.
#   - "<object> 상태 … 의미/뜻" is that object's state ("세그먼트 상태 의미" -> "NSX Edge bridge state is down", "클러스터 상태
#     노란색 뜻" -> Arista p.30); a label's state ("상태 LED 의미", "상태 표시등 의미") is not an object's.
_TONE_IF = re.compile(r"(?:[가-힣]면|\s시|(?<![가-힣])시\b|때|경우|도중)\s*[^?]{0,40}영향|" + _DOWN_IMPACT_SAID, re.I)
_TONE_WHICH = re.compile(r"(?:어떤|어느|무슨)\s*[가-힣A-Za-z0-9]+\s*(?:이|가)\s*영향")
# (#515 admin QA, second pass) The objects in English too ("Cluster 상태 의미" -> NSX Manager cluster page, "host 상태 의미" ->
# "Unable to Reach Transport Node") and NSX's own (BGP 이웃, 로드밸런서, 업링크, IP 풀: "BGP 이웃 상태 의미" lost the peer table to
# "Metrics for NSX-T Edge Node"); and a pointed-at object with words between ("그 호스트 연결 상태 의미가 뭐야" after esx08's table,
# "이 VM 전원 상태 의미" after sc-mig01's page) is still that object's state.
_TONE_OBJECT = (r"(?:세그먼트|게이트웨이|(?<![a-z])t[01](?![a-z0-9])|엣지|edge|트랜스포트|transport|노드|(?<![a-z])nodes?(?![a-z])|라이선스|license"
                r"|(?<![a-z])vms?(?![a-z])|가상\s*머신|호스트|데이터\s*스토어|클러스터|tools|(?<![a-z])ha(?![a-z])"
                r"|(?<![a-z])hosts?(?![a-z])|(?<![a-z])clusters?(?![a-z])|datastore\w*|bgp|이웃|neighbou?rs?|로드\s*밸런서|load\s*balancer"
                r"|(?<![a-z])lb(?![a-z])|ip\s*풀|ip\s*pool|업링크|uplink"
                # The words an operator uses for the same rows (#515 admin re-QA, R515-2): "BGP 피어 상태 의미" -- the peer
                # table itself says "BGP 피어" -- lost it to p.3955, "VDS 상태 의미" to an NSX page, "스냅샷 상태 의미" to KB
                # 344708. Not tunnels, TEPs, VPN sessions, disks or certificates: "VPN 세션 상태 down 의미" is p.3394, the
                # right page, and NSX has no table to take it.
                r"|피어|(?<![a-z])peers?(?![a-z])|bgp\s*(?:세션|sessions?)|포트\s*그룹|port\s*groups?"
                r"|분산\s*스위치|(?<![a-z])[vd]vs(?![a-z])|vds|스냅샷|snapshots?)")
_TONE_STATE_OF = re.compile(_TONE_OBJECT + r"\s*(?:의\s*)?상태", re.I)
_TONE_POINTED_STATE = re.compile(r"(?:^|\s)(?:이|그|저)\s+" + _TONE_OBJECT + r"[^?]{0,12}상태", re.I)
# "받다" is also "receive": "NTP 시간은 어디서 받아?", "T0 는 경로를 어디서 받아?", "세그먼트는 IP 를 어디에서 받아?" ask where this
# environment's setting comes from (they went to "Troubleshooting NTP on ESX", "Key Concepts of Stateful Services" ★★★ ...).
# One more noun after the setting is the same question (R515-2's sibling, R515-1): "vCenter 는 NTP 서버를 어디서 받아?" went to KB
# 377682 (a vCenter Stage error), "DNS 서버는 어디서 받아?" to Location of Log Files.
_TONE_SOURCE = re.compile(r"(?:시간|ntp|dns|(?<![a-z])ip(?:\s*(?:풀|pools?))?(?![a-z])|주소|경로|라우팅|라우트|routes?|설정\s*값|정보|데이터)"
                          r"(?:\s*(?:서버|servers?|설정|주소|정보|동기화))?\s*(?:을|를|은|는|이|가)?\s*"
                          r"어디(?:서|에서)\s*(?:받|얻)", re.I)
# A VMkernel or physical NIC of a host ("vmk1", "vmnic2") is a name of this environment even though no rung reads it as one: "vmk1 MTU 바꾸면 영향 있어?"
# is a condition, so it passes _TONE_IF, and it lost the VMkernel table ("esx11 vmk1 1500, mismatched") to a Standard Switch procedure (#515 admin QA G3).
_TONE_NIC_NAME = re.compile(r"(?<![A-Za-z0-9])(?:vmk|vmnic|vmhba)\d+", re.I)
_DOC_TONE_ROWS = re.compile(r"목록|현황|몇\s*(?:건|개|대)|이력|지난|최근|어제|오늘|리스트|\blist\b|상위|\btop\b|순위|가장", re.I)


def asks_a_document_tone_510(request: str) -> bool:
    """"무슨 영향이 있어", "어디서 받아", "다운로드 링크", "…의미" -- a document question, with nothing of this environment in it."""
    text = request or ""
    effect, where, means = (_DOC_TONE_EFFECT.search(text), _DOC_TONE_WHERE.search(text), _DOC_TONE_MEANS.search(text))
    known = _DOC_TONE_KNOWN.search(text)
    if not (effect or where or means or known):
        return False
    if (_DOC_TONE_ROWS.search(text) or _FACT_NOW.search(text) or _names_a_thing(text) or _STATE_ASK.search(text)
            or _LIVE_FAULT.search(text) or re.match(r"\s*(?:너|니|네|넌|당신)", text)
            or re.search(r"(?<![A-Za-z0-9])[A-Za-z0-9]+-[A-Za-z0-9]", text)        # "ks-vro": a hyphenated token is a name here
            or _TONE_NIC_NAME.search(text)):
        return False
    if _ALERT_WORD.search(text):        # what an alert means or does is #434's rung (alert_symptom) and Operations', not this one
        return False
    if effect and not where and not means and (not _TONE_IF.search(text) or _TONE_WHICH.search(text)):
        return False
    if where and "백업" in text and not re.search(r"다운로드|내려", text):
        return False
    if where and not re.search(r"다운로드|내려", text) and _TONE_SOURCE.search(text):
        return False
    if means and not effect and not where and (_TONE_STATE_OF.search(text) or _TONE_POINTED_STATE.search(text)):
        return False
    if effect or where or known:
        return not (_ENV_OBJECT_KIND.search(text) or names_live_rows(text))
    return not names_live_rows(text.replace("상태", " "))


# (#655 K-01·K-02, #534 F5·F7) "무슨 영향이 있어" and "다운되면" never reached the index: no glossary key gives them an English
# word, so an impact question was searched with its subject alone and the article that says the subject most won, whatever
# it is about. "VCF Operations 가 다운되면 라이선스에 어떤 영향을 미쳐?" lost KB 443240 -- titled "Impact and Monitoring of VCF
# Operations 9.1 and License Server Downtime", the sentence itself -- to "Add a License to VCF Operations and License Server";
# the title words that tell the two apart (impact, downtime) were the ones the search did not have. Only a question about what
# WOULD happen (the tone rung's reading: an impact word after a condition, `_TONE_IF`): "영향 받는 VM" is this environment's
# rows and "이번 장애 영향" is now. impact is 2.4% of the vCenter sections, downtime 0.6%.
# A thing that goes down or stops (다운되면, 다운 시, 중단되면): the articles call that downtime. Not 다운로드, 셧다운, 스케일 다운.
_GOES_DOWN = re.compile(r"(?<!셧)(?<!셧\s)(?<!스케일)(?<!스케일\s)다운\s*(?:됐|되|돼|된|될|시(?![작키켜]))|중단\s*(?:되|돼|된|될|시)"
                        r"|(?<![a-z])(?:down|outage)(?![a-z])", re.I)


# (#764 K-38, #682 R682r3-2) Broadcom KB articles end with a form line, "Impact/Risks:", whatever they are about; for "HA 를
# 끄면 무슨 영향" (ha and impact) it put KB 318653 -- an isolation address error -- first, where main found nothing. A page
# whose only impact word is that label was not moved up by what it says: the sentence is searched without the words, as on
# main. Measured 11-21: 24 of 23,396 vCenter sections and 8 of 18,791 NSX ones say "impact" (in any form) only there.
_IMPACT_FORM = re.compile(r"impact\s*/\s*risks?\s*:", re.I)


def _impact_only_in_form(section: "Section", impact: Sequence[str]) -> bool:
    """No impact word in `section` but the "Impact/Risks:" label (see _IMPACT_FORM)."""
    body = section.english or section.text or ""
    if not _IMPACT_FORM.search(body):
        return False
    rest = _IMPACT_FORM.sub(" ", f"{section.title} {section.heading} {body}").lower()
    return not set(re.findall(r"[a-z0-9]+", rest)) & set(impact)


def impact_terms(text: str) -> List[str]:
    """The documents' words for an impact question ("다운되면 무슨 영향이 있어?"): impact, downtime when the thing goes down,
    rebooting when it is rebooted; empty for any other sentence.

    rebooting: the index does not stem, and the glossary gives 재부팅 "reboot" only, so "vCenter 재부팅하면 무슨 영향이
    있어?" opened KB 372113 (a /storage/seat failure "following reboot") over KB 378125 "Best practices when rebooting
    vCenter". Only here: given to every 재부팅 sentence it took "VM 재부팅 방법" and "관리 도메인 재부팅 절차" to that vCenter
    article too (measured on the repository's 7,203 test and fixture sentences)."""
    if not (_DOC_TONE_EFFECT.search(text or "") and _TONE_IF.search(text or "")):
        return []
    words = ["impact"]
    if _GOES_DOWN.search(text or ""):
        words.append("downtime")
    if _REBOOT_WORD.search(text or ""):
        words.append("rebooting")
    return words


# A symptom told as it stands, at the end of the sentence: "안 맞아", "너무 높아", "났어", "로 보여", "로 나와".
# Not when the sentence asks for rows or a record (_TALE_LIVE) or names an object of this environment.
# Two of the four are narrower (#403 QA, admin): "너무 높아" with a metric word ("메모리 사용률이 너무 높아",
# "데이터스토어 지연시간이 너무 높아") is a question for Operations -- the KB route sits above the roadmap gate, so a
# True here took it away (H1); "났어" counts only with an English term in the sentence ("BSOD 났어", "Failed to lock
# the file 오류가 났어"), because a bare "오류가 났어" is better answered by the live alarm table (M2).
_TALE_PLAIN = re.compile(r"(?:안\s*맞(?:아|는데|네|아요)|(?:으)?로\s*(?:보여|나와|나옴|떠)(?:요)?)\s*[?.!~]*\s*$")
_TALE_LEVEL = re.compile(r"너무\s*(?:높|낮|많|적|느려|느리)(?:아|네|아요)\s*[?.!~]*\s*$")
_TALE_HAPPENED = re.compile(r"(?:가|이)?\s*났(?:어|네|어요|는데)\s*[?.!~]*\s*$")
# "BGP 세션이 계속 flap 해" (#392, 159 11-10): a session said to be flapping is a symptom, but "flap 해" was none of the
# verbs above, so the NSX ladder let the sentence fall to the live BGP peer table ("4/4 ESTABLISHED, drops 0" -- true, and not
# what the operator asked). Like "났어" it counts only with an English term in the sentence (a bare "연결이 끊겨" is as often
# a question about the hosts that are disconnected now) and, like "너무 높아", not with a metric word or a word for now (지금·현재 ask the
# state, not the cause), and not as a question ("flap 해?" asks whether it does). "떨어져" is left out on purpose: "성능이 떨어져" is Operations's.
_TALE_FLAP = re.compile(r"(?:flap(?:s|ping)?|플랩|플래핑|끊겨|끊기네|끊겼|끊어져|다운\s*(?:돼|됐|되네)|내려가|내려갔)"
                        r"(?:\s*(?:해|해요|하네|하네요|하는데|하고\s*있어|버렸어|버려)|어|어요|네|네요)?\s*[.!~]*\s*$", re.I)
_TALE_METRIC = re.compile(r"사용률|사용율|사용량|usage|지연|latency|%|cpu|메모리|memory|디스크|disk|iops|처리량|대역폭|bandwidth|용량|ready",
                          re.I)
_TALE_LIVE = re.compile(r"목록|현황|몇\s*(?:건|개|대)|이력|지난|최근|어제|오늘|리스트|\blist\b|상위|\btop\b|순위|가장|어떤|어느|조회|보여\s*줘",
                        re.I)
# A question about how a feature behaves -- a difference, a role, a mechanism, "is it supported", "can the
# others use it", "what does it mean" -- is a document question even with live nouns (VM, 호스트) in it:
# "VM 에 CPU Reservation 을 설정하면 예약된 자원을 다른 VM 이 쓸 수 있어?" came back as the VM list and
# "vGPU 와 DirectPath I/O 드라이버 차이" as the GPU hosts (sweep test questions, 2026-11-02). Not when the
# sentence names an object of this environment (_NAMED_THING): "esx09 와 esx10 차이" is a live comparison.
_CONCEPT = re.compile(r"차이(?:점|는|가|를|야|인가|\s|$|\?)|동작\s*(?:방식|원리)|(?<![가-힣])역할|무엇인가|무엇을\s*의미|이란\s|란\s*무엇|어떤\s*기능"
                      r"|(?:지원|호환|제공)\s*(?:되|돼|하|여부|가능)|(?:할|쓸|될|볼|사용할|이용할)\s*수\s*있(?:어|나|는지|을까|습니까)|기능인가|보장하는"
                      # "압축 기능 설명해줘", "데이터 축소 기능에 대해서 설명해줘" (#204, fifth kind): a feature named, then
                      # "explained". Deliberately narrow -- 기능 must sit right before 설명. A bare "설명해" would take
                      # "데이터스토어 사용률 설명해줘", "VM 목록 설명해줘", "지금 걸린 알람 설명해줘" away from the live
                      # route, and the 218-question baseline cannot see it (no such sentence in it): see
                      # tests/test_kb_explain_feature.py.
                      r"|기능(?:에\s*대해서?|을|은|이)?\s*설명", re.I)
# A fact about the product, not a row of this environment (#204 item 4): "계정 잠금 임계값 기본값 알려줘" came back as the
# last 24 hours of failed logins, "ESXi 유지보수 모드 진입 전 점검 항목 알려줘" as "전체 4대 중 0대가 해당합니다" and
# "Tier-0 게이트웨이 당 BGP 피어 최대 개수 알려줘" as "전체 1개입니다" -- the sentence says 알려줘 and nothing in the ladder
# knew 기본값, 점검 항목 or 최대 개수 as a document's. Three narrow shapes, each a thing only a manual lists: the default
# of a setting, the items of a checklist (점검 항목), a configuration maximum. Deliberately NOT here: 종류, 방식, 범위, 임계값 alone,
# 최대 사용률 -- "데이터스토어 종류 알려줘" or "CPU 최대 사용률 높은 호스트" is as likely a question about this environment
# (tests/test_kb_product_fact.py keeps them live and lists the ones left open). Like _CONCEPT it yields to a named object
# (esx11 ...), and to a sentence that says it is about now (_FACT_NOW).
# "MTU 권장값이 얼마야?" (#396): the value the product recommends is the guidance's, like its default.
_PRODUCT_FACT = re.compile(r"기본값\s*(?:(?:이|은|는)\s*)?(?:알려|뭐|무엇|얼마|몇|\?|$)|디폴트\s*(?:값\s*)?(?:(?:이|은|는)\s*)?(?:알려|뭐|무엇|얼마|몇|\?|$)"
                           r"|(?:권장|추천)\s*값\s*(?:(?:이|은|는)\s*)?(?:알려|뭐|무엇|얼마|몇|\?|$)"
                           r"|(?:점검|확인|체크)\s*항목"
                           r"|당\s*최대|최대\s*(?:개수|갯수|지원\s*(?:개수|갯수|수)|허용\s*(?:개수|갯수|수))|configuration\s*maximum", re.I)
_FACT_NOW = re.compile(r"현재|지금|우리|이\s*환경|내\s*환경|현황|결과", re.I)
_NAMED_THING = re.compile(r"(?<![a-z0-9])(?:esx\d+|vm-\d+|[a-z]+\d{2,}|[a-z]+\d*-[a-z0-9]*\d[a-z0-9-]*|[a-z]*\d+-[a-z][a-z0-9-]*|\d+\.\d+\.\d+\.\d+)(?![a-z0-9])", re.I)
# Product words that look like names but are not this environment's objects: "Tier-0 와 Tier-1 차이",
# "RAID1-FTT2", "NSX-T 3.2", "ESXi 8.0 U3", "VLAN 100".
_GENERIC_TOKEN = re.compile(r"(?:tier-?\d+|t\d|raid-?\d+(?:-ftt-?\d+)?|ftt-?\d+|vlan-?\d+|nsx-t|esxi\d*|vsphere\d*|vcf\d*|u\d|update\d|vmxnet\d|rhel\d*|windows\d*|vgpu\d*|layer-?\d|l\d)", re.I)


# A product version ("v25.3.1") reads as the name "v25" to _NAMED_THING: "GPU Operator 를 v25.3.1 버전으로 올리기" went to the live
# host route and answered "'v25.3.1' 이라는 이름의 호스트가 없습니다", while "25.3.1" went to the documents (#764 K-12). Only where
# the sentence talks about versions: "v1.2.3 상태 알려줘", "v9.1-test 정보 알려줘" name a VM, and the suffix is a release tag
# (-rc1, -beta2, -1), not a word like "-test" or "-web" (#819 QA Q819-1).
_VERSION_TOKEN = re.compile(r"(?<![A-Za-z0-9_.-])v\d+(?:\.\d+)+(?:-(?:rc|alpha|beta|b)?\d+)?(?![A-Za-z0-9-])", re.I)
_VERSION_SAID = re.compile(r"버전|version|릴리[스즈]|release|업그레이드|upgrade|올리|올려|패치|patch|업데이트|update", re.I)


def _names_a_thing(text: str) -> bool:
    text = text or ""
    if _VERSION_SAID.search(text):
        text = _VERSION_TOKEN.sub(" ", text)
    return any(not _GENERIC_TOKEN.fullmatch(m.group(0)) for m in _NAMED_THING.finditer(text))


# Rung 5'''' (#520): "알림 정의 모범 사례 보여줘", "비밀번호 관리 best practice" -- a best practice is the documents'
# even with "보여줘" (rung 11) and with an alert or a password word, which the topic gate hands to Operations; Operations
# says it is a document question (#514, #522), so the sentence went round. Not when the sentence holds this environment
# up to the practice ("…모범 사례대로 돼 있어?", "위반", "준수율", "점수" -- Operations' compliance, B's list on #522) or names
# an object ("esx08 알림 best practice"). "그대로 알려줘", "최대로" are no "대로". "권장 구성" only after a definition or
# alert word: bare, it is a Rightsizing size (#523).
_BEST_PRACTICE = re.compile(r"모범\s*사례|베스트\s*프랙티스|(?<![a-z0-9_.-])best\s*practices?(?![a-z0-9_.-])"
                            r"|(?:정의|definitions?)[^?.!\n]{0,12}권장\s*구성"
                            r"|(?:알림|경보|alerts?)\s*(?:의|에\s*대한|에\s*대해서?|에\s*관한)?\s*권장\s*구성", re.I)
_BEST_PRACTICE_LIVE = re.compile(
    r"위반|위배|준수|미충족|미흡|맞지\s*않|따르지\s*않|안\s*지킨|어긋|벗어|부적합|점검해|대비\s*현재|현재\s*설정"
    r"|violation|compliance|compliant|컴플라이언스|규정|점수|score"
    r"|대로|맞아|맞는지|맞나|괜찮|되어\s*있|돼\s*있|됐어|됐는지|되고\s*있|관점에서"
    # Operations' rows picked by the practice: "가장 시급한 개선 항목 best practice 기준으로", "30일 이내 만료 …" (#522).
    r"|가장\s*시급|개선\s*항목|이내\s*만료", re.I)
_BEST_PRACTICE_NOT_LIVE = re.compile(r"그대로\s*(?:알려|보여|정리|설명|요약)|최대로")


# 159, 2026-11-15: "NSX 알람 원인 알려줘" opened KB 345792 (a core-dump alarm this environment does not have). The
# alarm table already answers a cause question -- query.py adds each alarm's own words (`summary`) when the sentence
# says 원인/이유/왜 -- but "원인" is a document word, so the sentence never got there. A sentence that is only "NSX",
# "alarm" and a cause word, with nothing that names an alarm, a node or a document, asks for this environment's alarms.
# "Password Expiration Approaching 원인" still names one: that is the article's.
_NSX_ALARM_CAUSE = re.compile(r"원인|이유|왜|cause|why|reason", re.I)
_NSX_ALARM_CAUSE_FILLER = re.compile(
    r"nsx|알람|alarms?|원인|이유|왜|causes?|why|reasons?|알려줘|알려주세요|알려|말해주세요|말해줘|확인해주세요|확인해줘|정리해주세요|정리해줘|"
    r"보여주세요|보여줘|뭐야|뭐지|뭔가요|인가요|이야|에서|"
    r"발생했어|발생했나요|발생한|발생|했어|했나|생겼어|생긴|열린|현재|지금|좀|들|은|는|이|가|을|를|의|도|do|does|is|are|of|the|"
    r"what|tell|me|show", re.I)


def asks_nsx_alarm_cause(request: str) -> bool:
    """Is this "why are NSX's alarms open", with no alarm, node or document named?

    Args:
        request: The user's sentence.

    Returns:
        True for a sentence made only of NSX, alarm and cause words (and fillers); the live alarm table answers it.
    """
    s = (request or "").lower()
    packed = re.sub(r"[^0-9a-z가-힣]+", "", s)
    if "nsx" not in packed or not re.search(r"알람|alarm", packed) or not _NSX_ALARM_CAUSE.search(packed):
        return False
    return not _NSX_ALARM_CAUSE_FILLER.sub("", packed)


# NSX Edge (re)deploy failures (admin 2026-11-15): "Edge 배포 실패" without its error text opened one unrelated article (KB
# 414456, a VCF Installer image problem) as if it were the answer. The answer is the set of Broadcom KBs for these failures,
# grouped by the symptom the operator sees, and -- when none matches -- a support request to Broadcom. The articles are the
# 47 of addon-nsx-edge-deploy-20261115.tar.gz (kb/nsx); a group lists only the ones loaded, and with none loaded (vCenter's
# bundle, or a site without the add-on) the ordinary search answers as before. A sentence that carries its error text
# ("… OVF certificate validation failed", "Host did not have any virtual network defined") is the search's: it finds the one KB.
# A group is (name, what the operator sees, KB numbers, the words that put it first). R671-4/5 (review of #671): the SDDC
# Manager pre-validation failures (IP conflict, FQDN, DVPG, form factor) and the Bare Metal installs were missing, and
# five articles were in the wrong row. 77 articles, nsx/kb and vcf/kb of the KB archive.
EDGE_DEPLOY_GROUPS = (
    ("OVF·인증서 검증", "OVF certificate validation · 인증서 만료·이름 불일치",
     ("424034", "424036", "434510", "369908", "367853", "378849", "324178", "386659"), r"ovf|인증서|cert|ssl"),
    ("등록 대기·시간 초과·IP", "Registration Pending/Timedout · IP 풀 소진·중복",
     ("450478", "436876", "381511", "405262", "407505", "392119", "317785", "416986"),
     r"등록|regist|시간\s*초과|timed?\s*out|ip\s*(?:풀|pool)|인벤토리|inventory"),
    ("네트워크 매핑·VLAN·NIC", "virtual network defined · VLAN 겹침 · vmnic",
     ("438297", "373935", "449504", "438360", "326331", "319126", "445148"), r"네트워크|network|vlan|nic|vtep|mac"),
    ("호스트·CPU·OVF 전송·자원", "EVC·CPU · resource pool · vmdk · 443 · 시간 초과",
     ("318272", "319072", "445142", "319561", "419339", "324597", "450608", "424589", "373881", "427598"),
     r"evc|cpu|rdseed|자원|resource|vmdk|443|포트|port"),
    ("Bare Metal Edge 설치", "시계 · root 암호 만료 · shim_lock",
     ("381373", "385420", "403030", "449697"), r"bare\s*metal|베어\s*메탈|물리|physical"),
    ("라이선스", "feature is not supported with the current applied license", ("448957",), r"라이[선센]스|licen"),
    ("배포 뒤 Failed 상태", "Failed 상태 · Failure Domain down · 관리 IP 접속 불가",
     ("318293", "432657", "408159", "419114", "319081"), r"상태|state|status|failure\s*domain|refresh"),
    ("삭제·재배포 막힘·정리", "Delete Failed · Undeploy in Progress · 실패 노드 제거",
     ("390376", "448623", "413193", "306448", "411803"), r"삭제|delete|정리|clean|undeploy|재배포|redeploy"),
    ("SDDC Manager 클러스터 — 사전 검증", "IP 충돌 · FQDN · DVPG · Form factor · 업링크",
     ("405309", "406846", "410442", "379606", "377678", "407512", "411726", "413196", "379590", "384023", "448200", "314619",
      "371531", "430413", "432593", "386257", "416833", "327080", "313346", "456669"), r"sddc|클러스터|cluster|vcf|검증|validat\w*|pre-?checks?"),
    ("SDDC Manager 클러스터 — 라우팅·BGP", "Tier-1 생성 · TEP 라우팅 · BGP 검증 · locale-services",
     ("387571", "427718", "444669", "444931", "453657", "454053", "387110", "388351", "397158"),
     r"sddc|bgp|teps?|tier-?[01]?|라우팅|routing"),
)
EDGE_DEPLOY_CHIPS = ("424034", "450478", "438297")
_EDGE_WORD = re.compile(r"(?<![a-z])edges?(?![a-z])|엣지|에지", re.I)
_EDGE_DEPLOY = re.compile(r"배포|설치|(?<![a-z])(?:re)?deploy|(?<![a-z])install", re.I)
# "안 됩니다" is the commonest polite form and "불가" the written one (R671-1).
_EDGE_FAILED = re.compile(r"실패|안\s*(?:돼|되|됨|됩)|불가|오류|에러|문제|(?<![a-z])fail|(?<![a-z])error|(?<![a-z])issue", re.I)
# About this environment is not a request for the articles: a list of KBs answers no "이력" or "있어?" (R671-6). These go on
# to the search as before -- an honest "deploy history is not read here" answer is #656 N-14, not this list. But a time or a log word alone is an operator telling what happened ("오늘 Edge 재배포가
# 실패했어", "Edge 배포 실패 로그 위치"): only with a look-up form -- "이력", "몇 건", "보여줘", "있어?" -- is it a
# question about this environment (R671-9). A load balancer, a firewall rule or a policy "deployed on an Edge" is not an
# Edge being deployed, nor is an upgrade or a patch being installed; an Edge redeploy that failed after an upgrade is.
# "내역" is the same look-up as "이력" (#684 review R684-4). "몇 번·몇 회·횟수" are not: an operator tells what happened
# with them ("Edge 재배포를 몇 번 했는데 계속 실패해", "재시도 횟수 초과로 실패") and lost #671's list (R684r2-1).
# A count asked for itself is a look-up too (#656 N-20, R684r3-3): "몇 번 실패했어?", "몇 번이야", "몇 회?", "횟수 알려줘",
# "… 실패 횟수". Only the asking endings -- the word alone tells what happened ("몇 번 했는데", "몇 번이나 실패해", "몇 번째",
# "몇 번 반복돼", "재시도 횟수 초과"), which R684r2-1 measured as the list's.
# The ending must close the question -- a mark or the sentence's end -- or be "…인지/했는지" asked to be told: "몇 번 했어요
# 그래도 실패합니다", "몇 번 했어도", "몇 번 했는지 모르겠는데" and "재시도 횟수 확인 방법" tell or ask how (#762 review R762-3).
_EDGE_COUNT_END = r"\s*(?=\?|[.!\s]*$)"
# Asked to be told or checked -- "알려줘", "보여줘", "확인해줘", "조회해줘", "궁금해" -- but not the way to check ("확인 방법",
# "확인하는 법"), which the list answers (R762r2-3).
_EDGE_COUNT_TELL = r"(?:알려|보여|(?:확인|조회)\s*(?:좀\s*)?해\s*(?:줘|주|줄래)|궁금)"
_EDGE_COUNT_ASKED = (r"몇\s*(?:번|회)\s*(?:(?:이야|이에요|이었어|였어|인가요?|(?:실패\s*)?(?:했|됐|되었)\s*(?:어|나|니|냐|어요|나요|습니까))"
                     + _EDGE_COUNT_END
                     + r"|(?:인지|이었\s*는지|였\s*는지|(?:실패\s*)?(?:했|됐|되었)\s*는지)\s*(?:좀\s*)?" + _EDGE_COUNT_TELL
                     + r"|(?:실패\s*)?" + _EDGE_COUNT_END + ")"
                     r"|횟수\s*(?:를\s*|좀\s*)?(?:조회|세어|" + _EDGE_COUNT_TELL + ")|횟수" + _EDGE_COUNT_END
                     + r"|횟수\s*(?:는|가)\s*(?:몇|얼마)")
# The look-ups that name the records themselves. A request for documents beside one does not make the sentence a request for
# the articles (#656 N-16, R671-15): "Edge 배포 실패 이력 조회 방법", "이력 왜 안 보여?" asked about the history, and the list
# answered as if it were one.
_EDGE_LOOKUP = re.compile(r"이력|내역|몇\s*건|건수|(?<![a-z])(?:history|how\s+many)(?![a-z])|" + _EDGE_COUNT_ASKED, re.I)
# The weaker look-ups, which a request for documents turns back into the list's: a bare "건" ("지난주 Edge 배포 실패 건" is a
# look-up, "Edge 배포 실패 건 해결 방법" the list, R671-15), and a time with an asking form below.
_EDGE_ONE_CASE = re.compile(r"(?<![가-힣])건(?![가-힣])")
_EDGE_WHEN = re.compile(r"어제|오늘|지난|최근|로그|알람|알림|(?<![a-z])(?:logs?|alarms?|yesterday|today|recent(?:ly)?|last)(?![a-z])",
                        re.I)
# English asks with its word order too (#656 N-20·N-21, R684-6, R684r3-1): a question opened by its auxiliary ("did the edge
# deployment fail yesterday?", "has … failed today?"), and the records as a noun -- the failure word before the Edge
# ("failed edge deployments last week") or a plural record ("edge deployment failures in the last 7 days"). An operator
# telling what happened puts the verb after the noun, in the singular ("Edge deployment failed last night").
_EDGE_ASKS = re.compile(r"보여\s*줘|보여\s*주|있어|있나|있는지|있었|조회|목록|리스트|(?<![a-z])(?:show|list|any)(?![a-z])"
                        r"|^\W*(?:did|has|have|was|were)(?![a-z])"
                        r"|(?<![a-z])fail(?:ed|ing)\s+(?:nsx\s+)?edges?(?![a-z])"
                        r"|(?<![a-z])(?:deployments|redeployments|installations|reinstallations|failures)(?![a-z])", re.I)
_EDGE_OTHER_TASK = re.compile(r"로드\s*밸런서|방화벽|규칙|정책|(?<![a-z])(?:lb|vpn|load\s*balancer|firewall|rules?|polic(?:y|ies))(?![a-z])|"
                              r"(?:업그레이드|패치|(?<![a-z])upgrade|(?<![a-z])patch)\s*(?:를|을)?\s*(?:설치|배포|install|deploy)", re.I)


# A request for documents or a fix ("관련 KB 있어?", "해결 방법 있어?", "any fix?") is the list's, whatever time or
# look-up word is with it: "오늘 Edge 재배포 실패했는데 해결 방법 있어?" lost the list to KB 414456 (R671-13).
# "왜" with a look-up verb asks why the records show as they do, not for a cause: "어제 Edge 배포 실패한 것 왜 있어?",
# "이력 왜 안 보여?" (R671-15).
_EDGE_WANTS_DOCS = re.compile(r"(?<![a-z])(?:kb|fix|fixes|resolution|workaround|solution|cause|docs?|articles?)(?![a-z])|"
                              r"해결|방법|원인|조치|문서|가이드|이유|왜(?!\s*(?:안\s*)?(?:보여|보이|나와|나오|있|없))", re.I)


# Where the records are seen: "이력 조회 방법", "몇 건인지 확인 방법", "… 이력 확인하는 방법", "어디서 봐". The way to see them
# is a question about the history; any other request for documents is the list's.
_EDGE_LOOKUP_HOWTO = re.compile(r"(?:조회|확인|보는|볼\s*수\s*있는|찾는|찾아보는)\s*(?:하는\s*)?(?:방법|법)|어디서|어디에서", re.I)
# A cause, a fix, a removal: the articles answer it whatever record is named -- "이력 관련 KB 있어?", "이력이 계속 남는데 원인이
# 뭐야?", "이력 삭제 방법", "건수 줄이는 방법" (#762 review R762-4; "삭제·정리" is the list's "삭제·재배포 막힘·정리" group).
# "정리" only as a way to clean up ("정리 방법", "정리하는 법"): "이력 정리해줘" asks for the records summed up (R762r2-2).
# "reason" is not here: "edge deploy failure history and reason" was the history on main and lost it (R762r2-6).
_EDGE_WANTS_FIX = re.compile(r"(?<![a-z])(?:kb|fix|fixes|resolution|workaround|solution|cause)(?![a-z])|"
                             r"해결|원인|조치|이유|삭제|정리\s*(?:하는\s*)?(?:방법|법)|줄이|줄여|없애|지우|지워", re.I)


def _edge_looks_up(text: str) -> bool:
    """This environment's records asked for, in the order that decides it: the records named -- unless a cause, a fix or
    another document is asked beside them, the way to see the records aside --, then a request for documents (the list's),
    then the weaker look-ups."""
    if _EDGE_LOOKUP.search(text) and not _EDGE_WANTS_FIX.search(text):
        if not _EDGE_WANTS_DOCS.search(_EDGE_LOOKUP_HOWTO.sub(" ", text)) or _EDGE_LOOKUP_HOWTO.search(text):
            return True
    if _EDGE_WANTS_DOCS.search(text) or _EDGE_WANTS_FIX.search(text):
        return False
    return bool(_EDGE_ONE_CASE.search(text) or (_EDGE_WHEN.search(text) and _EDGE_ASKS.search(text)))


def _edge_not_catalog(text: str) -> bool:
    return bool(_EDGE_OTHER_TASK.search(text)) or _edge_looks_up(text)


# English words that still say only "an Edge deploy failed": any other English word of three letters or more is the
# operator's error text, and the search finds its one KB. The product and object words an operator adds ("VCF 9",
# "vCenter 에서", "OVA", "Bare Metal", "transport node") are not error text (R671-1).
_EDGE_PLAIN = frozenset("nsx nsx-t edge edges node nodes cluster clusters vm sddc manager the and with when during for from new "
                        "vcf vcenter vsphere esx esxi appliance appliances transport ova ovf bare metal bgp tep teps vds uplink uplinks precheck prechecks validation validate routing "
                        "deploy deploys deployed deploying deployment redeploy redeployed redeploying redeployment "
                        "install installed installing installation fail fails failed failing failure error errors issue issues "
                        "not does doesn did why how what cause reason fix troubleshoot troubleshooting help "
                        "any last night yesterday today recent recently still again keeps kb".split())
# The plain words that say what was checked rather than what was deployed. One of them beside the failure is the operator's
# own word ("Edge cluster deployment validation failed", R671-14), two or more in a row right before it are a message cut
# short -- "OVF validation failed", "BGP routing validation failed for edge node" took the list from the one KB that carries
# the message (#656 N-17, R671-16).
_EDGE_DESCRIBES = ("ovf", "bgp", "teps?", "vds", "uplinks?", "prechecks?", "validation", "validate", "routing")
_EDGE_ERROR_RUN = re.compile(r"(?<![A-Za-z])(?:(?:" + "|".join(_EDGE_DESCRIBES) + r")\s+){2,}"
                             r"(?:fail(?:ed|s|ure|ures)?|errors?)(?![A-Za-z])", re.I)
# What an operator pastes between quotes; an apostrophe inside or right after a word ("Couldn't", "edge's") opens none.
_EDGE_QUOTED = re.compile(r"(?<![A-Za-z])[\"“‘'「]([^\"“”‘’'「」\n]{2,120})[\"”’'」](?![A-Za-z])")
# What a title need not repeat for the text to name it: the failure itself and the small words.
_EDGE_TITLE_SKIP = frozenset("fail fails failed failing failure failures error errors the a an and or of to in on for with from by at "
                             "is are was were be not no".split())
_EDGE_ENGLISH_RUN = re.compile(r"[A-Za-z][A-Za-z0-9_'’.\-]*(?:[ \t:,\-]+[A-Za-z][A-Za-z0-9_'’.\-]*)*")


def asks_edge_deploy_failure(request: str) -> bool:
    """An NSX Edge deploy or redeploy that failed, asked without its error text or a KB number."""
    text = request or ""
    if not (_EDGE_WORD.search(text) and _EDGE_DEPLOY.search(text) and _EDGE_FAILED.search(text)):
        return False
    if _BP_POINTS_AT.search(text) or re.search(r"[\"'“”‘’「」]", text) or _edge_not_catalog(text) or _EDGE_ERROR_RUN.search(text):
        return False
    # A word with a digit is an object's name (edge-01, esx08), not error text.
    words = [w.strip("-_.").lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_.-]*", text) if not re.search(r"\d", w)]
    return all(w in _EDGE_PLAIN for w in words if len(w) >= 3)
# vSphere end of general support (#655 K-06): "vSphere 7 지원 종료일" opened KB 88698 (ESXi 7.0 on Apple hardware) at
# three stars -- the bundle had no lifecycle article, and "7.0 support" was in that one's heading. The Broadcom notices
# are in addon-vsphere-eogs-20261116.tar.gz (the KB column below).
#
# GA and end of general support are read off Broadcom's Product Lifecycle page (support.broadcom.com, signed in, on
# VSPHERE_LIFECYCLE_AS_OF: "VMware vSphere ESXi" and "VMware vCenter Server", General Availability and End of Service).
# 9.0's end of general support differs by product there -- vCenter 2027-09-17, ESXi of VCF/VVF 9.0 2027-11-12 -- and the
# cell says both. That page gives no end of technical guidance ("End of Life" is "-" on every vSphere row), so that column is
# the public trackers' (endoflife.date, vmwaremigrationhub.com) and KB 318892 for 6.0, None where they disagree (9.x); a day
# only one of them gives is cut to the month (6.5/6.7, #692 R692-3). The 6.x GA days are endoflife.date's and 6.0's end of general support KB 318892's (R697r2-2). RE-CHECK BEFORE
# PACKAGING: compare every row with the Broadcom page and change VSPHERE_LIFECYCLE_AS_OF in the same commit -- the date is
# printed under the table as the day the rows were true.
VSPHERE_LIFECYCLE_AS_OF = (2026, 11, 16)
# (release, GA, end of general support, end of technical guidance, the notice KBs held for it)
VSPHERE_LIFECYCLE = (
    ("9.1", "2026-05-12", "2028-08-12", None, ()),
    ("9.0", "2025-06-17", "vCenter 2027-09-17 / ESXi 2027-11-12", None, ()),
    ("8.0", "2022-10-11", "2027-10-11", "2029-10-11", ("459135",)),
    ("7.0", "2020-04-02", "2025-10-02", "2027-04-02", ("415405", "326984")),
    ("6.7", "2018-04-17", "2022-10-15", "2023-11", ("326984",)),
    ("6.5", "2016-11-15", "2022-10-15", "2023-11", ("326984",)),
    ("6.0", "2015-03-12", "2020-03-12", "2022-03-12", ("318892",)),
)
# A vSAN release with no vSphere release of its number (#764 K-43, R692-6): "vSAN 6.6 지원 종료일" was answered "vSphere 6.6 의
# 일정은 표에 없습니다" while the bundle's KB 326984 gives it -- "The End of General Support for … vSphere vSAN 6.5, 6.6 and 6.7
# is October 15, 2022". Only that day: the notice says nothing of 6.6's technical guidance. (release, EoGS, the notice KB)
VSAN_ONLY_EOGS = (("6.6", "2022-10-15", "326984"),)
# The chip under one release's row (#659 G-47): a sentence with no release in it, so it is answered with every row.
VSPHERE_EOS_ALL = "vSphere 모든 버전 지원 종료일"
VSPHERE_EOS_ALL_EN = "show the end of support of every vSphere release"
# The note of an end-of-support reason (_not_vsphere_notice). The gateway reads it (handover.EOS_REASON, review R771r2-2): a
# document of the other product's that does not name the part does not replace it.
EOS_REASON_NOTE = ("맞는 KB 없음 -- 적재된 지원 종료 공지로 답하지 않는 질문이라 그 이유를 말함 (end-of-support reason: reply with "
                   "`headline` only, no date or KB content from memory).")
VSPHERE_EOS_MORE = (("지원 종료된 vCenter 의 인증서 갱신", "418917"), ("지원 종료 버전 ESXi 설치 파일 받기", "434399"))
_EOS_PRODUCT = re.compile(r"(?<![a-z])(?:vsphere|esxi?|vcenter|vsan)(?![a-z])|브이스피어", re.I)
_EOS_ASKED = re.compile(r"지원\s*(?:종료|만료|기간|끝|언제)|언제까지\s*지원|일반\s*지원|수명\s*(?:종료|주기)|서포트\s*(?:종료|만료|기간)|"
                        r"(?<![a-z])(?:eos|eogs|eotg|eol)(?![a-z])|end[\s-]+of[\s-]+(?:general[\s-]+)?(?:support|life)|"
                        # The answer's own footnote teaches these (#692 R692-5): asked back with them, they were no_match.
                        # "technical guidance" alone is also a document's name ("vSphere 8 security technical guidance"):
                        # only its end, date or phase, as the Korean needs 종료·기간 (R692r2-1).
                        r"기술\s*안내\s*(?:종료|기간|끝)|end[\s-]+of[\s-]+technical[\s-]+guidance|"
                        r"technical\s+guidance\s+(?:end|ends|ending|date|until|phase|period)|technical\s+guidance\s*(?:언제|까지|종료|기간)|"
                        r"support\s+(?:end|ends|ending|date|lifecycle)", re.I)
# Another product's end of support is not vSphere's (#679 review R679r2-2): "Aria Operations 8 EOGS" was answered with
# vSphere 8.0's date, quoted from KB 459135, and NSX-T 3.2 / VCF 5.2 with the vSphere list. Their lifecycles differ, and
# a quoted date reads as the answer. A vSphere word is required, and a sentence that also names another product (or a
# guest OS) is left to the search, as before.
_EOS_OTHER = re.compile(r"(?<![a-z])(?:nsx(?:-[tv])?|aria|vrops|vrli|vrni|vra|vrealize|tools|vcf|sddc|cloud\s+foundation|"
                        r"hcx|avi|tanzu|tkg|vks|horizon|srm|site\s+recovery|operations|automation|log\s*insight|vxrail|"
                        r"vdefend|windows|linux|ubuntu|rhel|centos|photon|(?:guest\s*)?os)(?![a-z])|게스트|윈도우|리눅스", re.I)
# This environment's hosts or VMs on an old version are rows, not a notice (#655 K-13): "지원 종료된 ESXi 호스트 있어?".
# Once the notice came before this environment's routes (R679r2-1) the object alone is enough -- "지원 종료된 ESXi
# 호스트" has no look-up word and would have lost its host table. "vSphere 7 지원 종료일 보여줘" names no object.
_EOS_OBJECT = re.compile(r"호스트|(?<![a-z])(?:hosts?|vms?)(?![a-z])|가상\s*머신|클러스터|(?<![a-z])clusters?(?![a-z])|노드|서버\s*(?:들|가|는|중)", re.I)
# The notice is now answered before this environment's routes (R679r2-1), so a sentence about this environment must not
# reach it: "이 환경 ESXi 지원 종료됐어?" is the host table, "지원 종료된 vCenter 몇 대야" a count.
_EOS_HERE = re.compile(r"이\s*환경|우리\s*(?:환경|회사|쪽|호스트|vcenter)|현재\s*환경|지금\s*환경|몇\s*(?:대|개)|"
                       r"(?<![a-z])(?:our|this\s+environment|how\s+many)(?![a-z])", re.I)
# A word with letters and then digits is an object's name -- esx08, esx7-01, ks-vcs7 (R679r2-6: esx8 read as 8.0) --
# unless it is a product word with its release (vSphere8.0, ESXi7) or an update (U3).
_EOS_WORD_WITH_DIGIT = re.compile(r"[A-Za-z][A-Za-z0-9._-]*\d[A-Za-z0-9._-]*")
_EOS_RELEASE_WORD = re.compile(r"(?:(?:vsphere|esxi|vcenter|vsan)(?:1\d|[1-9])(?:\.\d+)*)?(?:u\d+[a-z]?)?", re.I)
_EOS_ADDRESS = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
# What reaches its end of support besides a release -- a boot device, a CPU, a driver model, a TLS version, Flash -- or
# how to move off one, what to do while it lasts, a certificate to renew or an installer to download (KB 418917 and
# 434399 are found by their own words), is another question; the search answers it, as before (R679-3, R679r2-5). "지원
# 종료 후 버전 올리기" is what to do after it (#682 K-07 KAA, which the list answered once #679 met #682) -- the act
# after it only: "지원 종료 후 어떻게 돼?"·"EOS 후 영향" ask the state, and stay the table (A review R682A-1). "어떻게 돼?" asks for the state, not a way: only "어떻게 해/올리/바꾸 …" is a how-to.
# A storage protocol, a feature or a device is not a release either (#764 K-37, R679r3-3): tools.py kept "vSphere 8 NFS 3
# 지원 종료" off its early table (_EOS_EARLY_NOT), but the documents path after the routes still answered it, "vSphere 9 에서
# vVols 지원 종료" and "vSAN 지원 종료된 디스크 컨트롤러" with the release table. Not a disk (review R771-2): without the table
# "ESXi 7 디스크 지원 종료" opened KB 88698 (Apple Mac) at three stars -- worse than the table. What these words leave is read
# in _not_vsphere_notice (eos_part): their own document, or "not found" with the reason, or the table again.
_EOS_NOT_A_RELEASE = re.compile(r"sd\s*(?:카드|card)|usb|cpu|프로세서|processor|vmklinux|드라이버|driver|tls|하드웨어|hardware|"
                                r"(?<![a-z])(?:nfs|vvols?|nvme|vgpu|gpu)(?![a-z])|컨트롤러|controller|"
                                r"기능|feature|deprecat|flash|플래시|인증서|certificate|설치\s*파일|(?<![a-z])(?:iso|image)(?![a-z])|이미지|다운로드|download|"
                                r"받기|받을|방법|절차|(?:받는|하는|올리는|바꾸는)\s*법|동안|이후|(?:종료|eos|eogs)\s*(?:후|뒤)(?:에)?\s*버전\s*(?:을|를)?\s*(?:올리|업그레이드|업데이트)|"
                                r"어떻게\s*(?:해|하|바꾸|올리|업그레이드|대응|조치|교체|연장)|how\s+to|업그레이드\s*(?:경로|순서)", re.I)
# The number next to a product word is its release: "ESXi 7", "vSphere 8.0", "ESXi 7.0U3", written apart or together
# ("ESXi7.0"). "esx8" (no "i", nothing between) and "esx7-01" are host names (R679r2-6).
# Next to a product word a release outside the table is read too (#764 K-43, R692-6): "vSphere 5.5 지원 종료일" and "vSphere
# 10 지원 종료" were answered with the table and no word that the release asked is not in it. Only there, and not a count
# ("ESXi 2 대"), see _eos_near; a bare number stays 6~9.
_EOS_VERSION_NEAR = re.compile(r"(?<![a-z0-9_-])(?:(?:vsphere|esxi?|vcenter|vsan|브이스피어)\s+|(?:vsphere|esxi|vcenter|vsan|브이스피어))"
                               r"(1\d|[1-9])(?:\s*\.\s*(\d))?(?:\.\d+)*(?:u\d+[a-z]?)?(?![a-z0-9_-])", re.I)
# Not 일 of 일반 (review R771-5): "vSphere 5.5 일반 지원 종료일" -- the most common Korean form -- read 5.5 as a count.
_EOS_COUNT_AFTER = re.compile(r"\s*(?:개월|달|년|일(?!반)|주|시간|대|개)")
# "6.7U3": the 6 alone, before ".7", is no release (it read 6.0 too, and #764 K-43 bolded that row).
_EOS_VERSION = re.compile(r"(?<![A-Za-z0-9._-])([6-9])(?:\s*\.\s*(\d))?(?:\.\d+)*(?![\dA-Za-z_-])(?!\.\d)"
                          r"(?!\s*(?:개월|달|년|일|주|시간|대|개))")


def _eos_near(text: str) -> List["re.Match[str]"]:
    """The releases next to a product word, in order. One outside 6~9 followed by a count word is a count, not a release:
    "ESXi 2 대" (the 6~9 ones read as before, "ESXi 8 대 지원 종료" stays 8.0)."""
    return [m for m in _EOS_VERSION_NEAR.finditer(text or "")
            if m.group(1) in ("6", "7", "8", "9") or not _EOS_COUNT_AFTER.match(text, m.end())]


def _eos_names_an_object(text: str) -> bool:
    """A host, VM or vCenter of this environment named in the sentence, by its name or its address."""
    if _EOS_ADDRESS.search(text):
        return True
    return any(not _EOS_RELEASE_WORD.fullmatch(w.strip("._-")) for w in _EOS_WORD_WITH_DIGIT.findall(text))


def asks_vsphere_eos(request: str) -> bool:
    """A vSphere / ESXi / vCenter / vSAN release's end of support, asked as a question about the notice -- not about
    this environment, another product, or something else that loses support."""
    text = request or ""
    if not (_EOS_PRODUCT.search(text) and _EOS_ASKED.search(text)):
        return False
    if _EOS_OTHER.search(text) or _BP_POINTS_AT.search(text) or _EOS_NOT_A_RELEASE.search(text):
        return False
    return not (_EOS_HERE.search(text) or _EOS_OBJECT.search(text) or _eos_names_an_object(text))


# A span of releases right after a release ("8 이상", "7 이하", "8 or later"): every row (#702 R702-1). Not "이상 증상"
# or "언제부터" elsewhere in the sentence (R702r2-3).
# A month written as a number ("8월"): never a release asked, whatever eos_versions reads in it.
_EOS_MONTH = re.compile(r"(?<![\d.])\d{1,2}\s*월")
_EOS_SPAN = re.compile(r"(?<![\d.])[6-9](?:\s*\.\s*\d)?(?:\.\d+)*\s*(?:버전\s*)?(?:이상|이하|이전|부터)|"
                       r"(?<![\d.])[6-9](?:\.\d+)*\s+(?:or|and)\s+(?:later|earlier|newer|older|above|below)(?![a-z])", re.I)


def eos_versions(request: str) -> List[str]:
    """Every version the sentence names, in the order said ("vSphere 8 과 7 비교" -> ["8.0", "7.0"]): an answer cut to the
    first one dropped the other from a comparison (#702 R702-1). It also reads the 6~9 of a date or a count ("2026년 8월
    기준" -> 8.0): use it to tell one release from more, never to pick rows (R702r2-1, R702r3-1)."""
    text = request or ""
    found = sorted([*_eos_near(text), *_EOS_VERSION.finditer(text)], key=lambda m: m.start())
    out: List[str] = []
    for m in found:
        version = f"{m.group(1)}.{m.group(2) or '0'}"
        if version not in out:
            out.append(version)
    return out


def eos_version(request: str) -> str:
    """The version the sentence names ("7" -> "7.0", "6.7", "7.0.3" -> "7.0"), the one next to a product word first
    ("지원 종료 6개월 남은 vSphere 8" is 8.0, R679-2), or ""."""
    near = _eos_near(request or "")
    found = near[0] if near else _EOS_VERSION.search(request or "")
    if not found:
        return ""
    major, minor = found.group(1), found.group(2) or "0"
    return f"{major}.{minor}"


# An end of support asked with no product at all (#764 K-36): "지원 종료 공지 있어?" opened KB 428874 (a deprecated CPU list) and
# "지원 종료 KB 목록" the bundle's table of contents. The table needs a product word (R679r2-2 -- another product's sentence was
# answered with vSphere's dates), so such a sentence is asked back which product, not answered with vSphere's rows. Only a
# sentence of asking words: no number (a release, a KB, Arista "EOS 4.22"), no English but these -- not "EOS", Arista's OS
# ("EOS 지원 종료 언제야?" opens its End of Software Support page) --, nothing of this environment, no licence, no upgrade
# ("지원 만료 전에 버전 올리기") and no policy ("지원 종료 정책": the Product Support Notes page).
_EOS_BARE_ENGLISH = frozenset("vmware broadcom kb kbs eogs eotg eol end of support general life technical guidance notice "
                              "notices list date dates".split())
# A server, equipment or a system (review R771-1): "지원 종료된 서버 있어?" is hardware, and main opened KB 428874 "Deprecated
# CPU Systems / Servers in ESX 9.0" for it.
_EOS_BARE_NOT = re.compile(r"라이선스|라이센스|구독|서브스크립션|인증서|계정|비밀번호|토큰|패스워드|올리|업그레이드|업데이트|패치|정책|policy"
                           r"|서버|장비|시스템|(?<![a-z])(?:servers?|systems?|equipment)(?![a-z])", re.I)


def asks_eos_without_product(request: str) -> bool:
    """"지원 종료 공지 있어?", "지원 종료 KB 목록": an end of support asked of no product."""
    text = request or ""
    if not _EOS_ASKED.search(text) or _EOS_PRODUCT.search(text) or _EOS_OTHER.search(text) or re.search(r"\d", text):
        return False
    if _BP_POINTS_AT.search(text) or _EOS_NOT_A_RELEASE.search(text) or _EOS_BARE_NOT.search(text):
        return False
    if _EOS_HERE.search(text) or _EOS_OBJECT.search(text):
        return False
    return all(w in _EOS_BARE_ENGLISH for w in re.findall(r"[a-z]+", text.lower()))


# What loses support besides a release (the device and feature part of _EOS_NOT_A_RELEASE): a release's notice is no answer to it.
_EOS_FEATURE = re.compile(r"sd\s*(?:카드|card)|usb|cpu|프로세서|processor|vmklinux|드라이버|driver|tls|하드웨어|hardware|"
                          r"(?<![a-z])(?:nfs|vvols?|nvme|vgpu|gpu)(?![a-z])|컨트롤러|controller|기능|feature|deprecat|"
                          r"flash|플래시", re.I)


# The parts _EOS_NOT_A_RELEASE took from the release table in #764 (K-37), with the word their own document is titled with.
_EOS_PART = re.compile(r"(?<![a-z])(nfs|vvols?|nvme|v?gpu)(?![a-z])|(컨트롤러|controller)", re.I)


def eos_part(request: str) -> str:
    """The part ("nfs", "vvol", "nvme", "gpu", "controller") of a sentence that would be a release's end of support but for
    it ("vSphere 8 NFS 3 지원 종료"), or ""."""
    text = request or ""
    found = _EOS_PART.search(text)
    if not found or not asks_vsphere_eos(_EOS_PART.sub(" ", text)):
        return ""
    word = (found.group(1) or "controller").lower()
    return "controller" if word == "컨트롤러" else "gpu" if word.endswith("gpu") else "vvol" if word.startswith("vvol") else word


def eos_other_product(request: str) -> str:
    """The other product an end-of-support sentence names with no vSphere word ("VCF 5.2 지원 종료 공지" -> "VCF"), or ""."""
    text = request or ""
    found = _EOS_OTHER.search(text)
    if not found or not _EOS_ASKED.search(text) or _EOS_PRODUCT.search(text):
        return ""
    return found.group(0)


_EDGE_ALARM = re.compile(r"알람|알림|경보|(?<![a-z])(?:alarms?|alerts?)(?![a-z])", re.I)
# Plurals of the deploy words too: "how many edge deployments failed yesterday" read "deployments" as error text (R684r2-2),
# and "redeployments" (R684r3-1). The words are cut at an apostrophe, so "what's" is read as "what" (in _EDGE_PLAIN); "whats"
# is the same word typed without one (R684r3-2).
_EDGE_HISTORY_PLAIN = frozenset("history show list many week weeks days past log logs times count were was there have has "
                                "this our that deployments redeployments installations reinstallations failures whats".split())


def asks_edge_deploy_history(request: str) -> bool:
    """This environment's Edge deploy history ("Edge 배포 실패 이력", "어제 Edge 배포 실패한 것 있어?"), which no tool here
    reads (#656 N-14): the search opened KB 414456 for it, an unrelated article, and the model could not say the history is
    not read. Not a load balancer or a rule "deployed" on an Edge, nor a request for the articles."""
    text = request or ""
    if not (_EDGE_WORD.search(text) and _EDGE_DEPLOY.search(text) and _EDGE_FAILED.search(text)):
        return False
    if _EDGE_OTHER_TASK.search(text) or _BP_POINTS_AT.search(text):
        return False
    # NSX alarms are read here: "어제 Edge 배포 실패 알람 있었어?" is the alarm table's, as it was (#684 review R684-2).
    if _EDGE_ALARM.search(text):
        return False
    # An error text names its own KB and the search finds it ("… OVF certificate validation failed 오류 이력" -> KB 424034):
    # the same test as asks_edge_deploy_failure, with the look-up words an operator adds in English (R684-1).
    # An apostrophe inside an English word ("what's") is not a quote (R684r2-2).
    if re.search(r"[\"“”「」]|(?<![A-Za-z])['‘’]|['‘’](?![A-Za-z])", text) or _EDGE_ERROR_RUN.search(text):
        return False
    words = [w.strip("-_.").lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_.-]*", text) if not re.search(r"\d", w)]
    if not all(w in _EDGE_PLAIN or w in _EDGE_HISTORY_PLAIN for w in words if len(w) >= 3):
        return False
    return _edge_looks_up(text)


def names_edge_deploy_records(request: str) -> bool:
    """The records themselves named ("이력", "내역", "몇 건", "history", a count asked): what may take a node's or a cluster's
    sentence from its table. "최근 배포 실패한 Edge 노드 보여줘" asks for the nodes, and keeps them (#762 review)."""
    return bool(_EDGE_LOOKUP.search(request or ""))


_EDGE_VALUE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?:/\d+)?|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{4,}|"
                         r"(?=[^\s]*[a-z])(?=[^\s]*\d)[a-z0-9][a-z0-9._-]*", re.I)
_EDGE_KIND_WORD = re.compile(r"tier-?\d|t\d|ipv\d|avx\d+", re.I)


def _edge_value(word: str) -> bool:
    """A word of a pasted message that is the operator's own value: an address, a UUID, or letters with digits (vmnic1,
    esx-01, sfo-m01-en01). Not a bare number -- an error code or a port is the message."""
    core = (word or "").strip(".,:;()'\"[]<>")
    # A number that is the kind, not a value: Tier-1 is not Tier-0, IPv6 not IPv4 (#762 review R762r4-3).
    if _EDGE_KIND_WORD.fullmatch(core):
        return False
    return bool(_EDGE_VALUE.fullmatch(core))


def edge_deploy_error_text(request: str) -> str:
    """The error text an Edge deploy-failure sentence carries -- what is quoted, else its longest English run with a word
    outside the plain ones or the descriptors' run (_EDGE_ERROR_RUN) -- or "" when it carries none, or is not one."""
    text = request or ""
    if not (_EDGE_WORD.search(text) and _EDGE_DEPLOY.search(text) and _EDGE_FAILED.search(text)):
        return ""
    if _EDGE_OTHER_TASK.search(text) or _BP_POINTS_AT.search(text) or _EDGE_ALARM.search(text):
        return ""
    quoted = [q.strip() for q in _EDGE_QUOTED.findall(text) if q.strip()]
    if quoted:
        return max(quoted, key=len)
    plain = _EDGE_PLAIN | _EDGE_HISTORY_PLAIN
    for run in sorted((m.group(0) for m in _EDGE_ENGLISH_RUN.finditer(text)), key=len, reverse=True):
        words = [w.strip("-_.").lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_.-]*", run) if not re.search(r"\d", w)]
        if _EDGE_ERROR_RUN.search(run) or any(w not in plain for w in words if len(w) >= 3):
            return run.strip(" :,-")
    return ""


# (#1170 Q-5) "VM 이 재시작하지 않을 때 방법": a VM that does not come up. The articles say it fails to POWER ON (KB 323188), and
# restart / start are the words of the platform's start-up chapter (p.4256 "Start a Workload Domain"). The whole sentence, and
# nothing in it but the VM (a guest OS may stand before it), that it does not start, and the asking: a product before the VM
# ("SDDC Manager VM", "NSX Edge VM") is that chapter's page, and a cause beside it ("vmdk lock") is the article's (#1170 QA D-2).
_VM_NOT_UP = re.compile(
    r"^\s*(?:(?:윈도우즈?|windows|리눅스|linux)\s*)?(?:vms?|가상\s*머신)\s*(?:이|가|은|는|도)?\s*(?:다시\s*)?(?:재시작|재부팅|재기동|시작|기동)\s*(?:이|가)?\s*"
    r"(?:(?:하|되)지\s*(?:를\s*)?않(?:을|는|아요?|습니다|네요?|음)|안\s*(?:될|되는|돼요?|되네요?|됩니다|됨|됐어요?|됐을|하는|해요?))"
    r"(?:\s*(?:때|경우|문제|현상|이유|원인)(?:에는|에|의|이|가|은|는|를|을)?)*(?:\s*(?:해결|조치|대처|대응)(?:하는|할)?)?\s*(?:(?:방법|법|절차|KB|문서)(?:이|은|는|을|를)?)?"
    r"(?:\s*(?:좀|알려\s*줘|알려\s*주세요|찾아\s*줘|보여\s*줘|뭐야|이야|있어|어떻게\s*해(?:요|야\s*해|야\s*돼)?))*\s*[?.!~？]*\s*$", re.I)
_START_WORDS = frozenset({"start", "starting", "startup", "restart", "restarting", "reboot", "rebooting", "begin"})

# (#1170 Q-5) "셧다운된 ESXi 호스트 켜는 방법" opened a false alarm of hosts in standby (KB 322793): the page is "Start the ESX Hosts in a
# Workload Domain" (out-of-band console, power on, one host after another), which says ESX, not ESXi, and shares its other words
# with a hundred host articles. As the support-bundle hint does: the whole sentence, and only where the page is loaded.
HOST_START_PAGE = "Start the ESX Hosts in a Workload Domain"
_HOST_START = re.compile(
    r"^\s*(?:(?:셧\s*다운\s*(?:된|한|시킨)|(?:전원이?\s*)?꺼\s*진|(?:전원을?\s*)?끈|종료\s*(?:된|한)|내려간)\s*)?(?:esxi?\s*)?(?:호스트|서버|hosts?|(?<=esxi)|(?<=esx))"
    r"\s*(?:를|을|의)?\s*(?:다시\s*)?(?:전원\s*(?:을|를)?\s*)?(?:켜(?:는|기)|기동(?:하는)?|시작(?:하는|시키는)?|부팅(?:하는|시키는)?|올리는)\s*(?:방법|법|절차|순서)"
    r"(?:이|은|는|을|를)?(?:\s*(?:좀|알려\s*줘|알려\s*주세요|보여\s*줘|뭐야|이야|있어))*\s*[?.!~？]*\s*$", re.I)


def host_start_asked(text: str) -> bool:
    """The whole sentence asks how a host that is off is started ("셧다운된 ESXi 호스트 켜는 방법"). "서버" alone is a server's
    hardware manual, or a VM: it counts with ESXi, or with the shut-down said."""
    said = _HOST_START.search(text or "")
    return bool(said) and bool(re.search(r"호스트|hosts?|esx", text, re.I))


# (#1170 Q-7) "로그 번들 수집 방법 알려줘" names no product and opened VCF Operations' support bundle page. The memo section says
# vCenter's, an ESXi host's and SDDC Manager's; NSX's and VCF Operations' are a chip each, and the first line says so.
_BUNDLE_UNNAMED = re.compile(
    r"^\s*(?:(?:로그|지원|진단)\s*번들|(?:support|log|diagnostic)\s*bundles?)(?:\s*(?:은|는|을|를))?\s*(?:어디(?:서|에서)\s*(?:받아|구해|만들어)(?:요|야\s*해|야\s*돼)?"
    r"|(?:받는|내려받는|다운로드\s*받는|다운로드하는|수집하는|수집|생성하는|생성|만드는)\s*(?:방법|법|절차)(?:이|은|는)?|어떻게\s*(?:받아|수집해|생성해|만들어)요?)"
    r"(?:\s*(?:좀|알려\s*줘|알려\s*주세요|알려줄래|뭐야|이야|인가요|있어))*\s*[?.!~？]*\s*$", re.I)
BUNDLE_UNNAMED_LEAD = "제품을 말하지 않아 vCenter·ESXi·SDDC Manager 의 방법을 보여 드립니다. NSX 와 VCF Operations 는 아래에서 골라 주세요."
# What each other product is asked by; the chip is the page that opens ("Collect Support Bundles for ... NSX (p.N) 보여줘").
BUNDLE_UNNAMED_OTHERS = ("NSX 로그 번들 수집 방법", "VCF Operations 로그 번들 수집 방법")


# (#1170 Q-5) "게이트웨이 삭제 방법" opened Remove NSX Edge Nodes from an Edge Cluster: no loaded page is TITLED for deleting a gateway or a
# segment. Only titles are looked at, so only that is said (#1170 QA D-1). The objects, and the English their page would be titled with.
_DELETE_ASKED = re.compile(
    r"^\s*(?:nsx\s*(?:의\s*)?)?(?:(?:t|tier|티어)[\s-]*[01]\s*)?(?P<what>게이트웨이|세그먼트|gateways?|segments?)\s*(?:를|을)?\s*"
    r"(?:삭제|제거|지우)(?:하는|는|하기|기)?\s*(?:방법|법|절차)(?:이|은|는|을|를)?(?:\s*(?:좀|알려\s*줘|알려\s*주세요|보여\s*줘|뭐야|이야|있어))*\s*[?.!~？]*\s*$", re.I)


# The one page that says how segments are deleted, under a title about creating: only where a segment has a child or a parent. Its
# steps are cut out of the page -- they stand after the properties, past what a first page shows.
SEGMENT_DELETE_PAGE = "Creating a Child Segment"
_SEGMENT_DELETE_STEPS = re.compile(r"Workflow to delete a child segment:.*?(?=\n\s*API\s*\n|\Z)", re.S)

# The vSphere Web Services API book: its pages on encrypting a VM are Java for a developer, not steps in the vSphere Client.
_VM_API_BOOK = "vcf91-the-vsphere-web-services-api"


def deletion_asked(text: str) -> Tuple[str, str]:
    """(the object as typed, its English name) when the whole sentence asks how a gateway or a segment is deleted, else ("", "")."""
    said = _DELETE_ASKED.search(text or "")
    if not said:
        return "", ""
    what = said.group("what")
    return what, "gateway" if re.match(r"게이트|gate", what, re.I) else "segment"


def asks_best_practice_520(request: str) -> bool:
    """A best-practice question about the product, not this environment checked against one (#520)."""
    s = request or ""
    if not _BEST_PRACTICE.search(s) or _names_a_thing(s):
        return False
    return not _BEST_PRACTICE_LIVE.search(_BEST_PRACTICE_NOT_LIVE.sub(" ", s))



# #520 5: "vSAN 모범 사례" found nothing and "vSAN 모범 사례 보여줘" opened p.3058 Using Esxcli Commands with vSAN, while
# "vSAN best practices" opens p.2895 Best Practices for vSAN Networking. "모범 사례" is not a search word: mapped to
# "best practices" for every sentence it cost 54 of #570's 92 (the words outranked the subject, "vSAN 암호화 모범사례" took a
# Python client page over p.3023). So the words are added only on a second search, and only when the first one has
# nothing to give: it found nothing, or the sentence names no subject beyond the product ("vSAN 모범 사례 보여줘") and
# the page it found is not a best-practices page. The second answer is kept only when it is one.
_BP_ENGLISH = re.compile(r"(?<![a-z0-9_.-])best\s*practices?(?![a-z0-9_.-])", re.I)
_BP_HEADING = re.compile(r"best\s*practices?|recommendations?\s+for", re.I)
_BP_FILLER = re.compile(r"(?:보여|알려|정리해|설명해|요약해|말해|소개해|추천해)\s*(?:줘|주세요|줄래|줄\s*수\s*있어)?"
                        r"|뭐야|뭐\s*있어|있어|있나요|좀|목록|리스트|에\s*대한|에\s*대해서?|관련|의|은|는|이|가|을|를"
                        r"|[?.!~]", re.I)
_BP_PRODUCTS = {"vsan", "nsx", "nsx-t", "vcenter", "esxi", "esx", "vsphere", "vcf", "vmware", "operations", "aria",
                "vks", "sddc", "hcx", "브이샌", "브이센터", "브이스피어"}


# Product names too general to tell one best-practices page from another.
_BP_GENERIC = {"vmware", "vcf", "operations", "aria"}


def best_practice_retry_520(request: str, found_headline: str = "", found: bool = True) -> str:
    """The sentence to search again with "best practices" added, or "" (#520 5)."""
    s = request or ""
    if not asks_best_practice_520(s) or _BP_ENGLISH.search(s):
        return ""
    if found:
        if _BP_HEADING.search(found_headline or ""):
            return ""
        rest = _BP_FILLER.sub(" ", _BEST_PRACTICE.sub(" ", s.lower()))
        words = re.findall(r"[a-z0-9][a-z0-9\-]*|[가-힣]+", rest)
        if not words or any(w not in _BP_PRODUCTS for w in words):
            return ""
    return f"{s.rstrip(' ?.!~')} best practices"


def best_practice_fits_520(request: str, headline: str) -> bool:
    """The second answer is a best-practices page about the product the sentence names ("vCenter 모범 사례" is not
    answered by Best Practices for vSAN Networking)."""
    title = str(headline or "").split(" · ", 1)[-1].lower()
    if not _BP_HEADING.search(title):
        return False
    # "vSphere8" is vSphere: the version stays out of the product word.
    words = {re.sub(r"(?<=[a-z])\d+(?:\.\d+)*$", "", w)
             for w in re.findall(r"[a-z0-9][a-z0-9.\-]*|[가-힣]+", (request or "").lower())}
    named = words & _BP_PRODUCTS
    alias = {"브이샌": "vsan", "브이센터": "vcenter", "브이스피어": "vsphere", "nsx-t": "nsx", "esx": "esx"}
    if not all(alias.get(w, w) in title for w in named - _BP_GENERIC):
        return False
    # What the sentence asks about besides a product must be in the title too. "HA 모범 사례" took p.4639 Alert
    # Definition Best Practices and "DRS 모범 사례" a Supervisor storage page, where both had said "not found": with no
    # product named, any best-practices page passed. A sentence with no subject at all ("모범 사례") is not retried
    # into one either (#601 QA 601-2).
    rest = _BP_FILLER.sub(" ", _BEST_PRACTICE.sub(" ", (request or "").lower()))
    subject = [re.sub(r"(?<=[a-z])\d+(?:\.\d+)*$", "", w) for w in re.findall(r"[a-z0-9][a-z0-9.\-]*|[가-힣]+", rest)]
    subject = [w for w in subject if w not in ("best", "practice", "practices")]
    # "VCF 모범 사례 알려줘" took p.4639 Alert Definition Best Practices and "VMware 모범 사례" a configuration-file
    # page: the general names were excused from the title above and skipped below, so any page passed (#601 re-QA
    # 601-3). A sentence that names nothing else has no subject.
    if not [w for w in subject if w not in _BP_GENERIC and not re.fullmatch(r"[0-9.]+", w)]:
        return False
    title_words = set(re.findall(r"[a-z0-9][a-z0-9\-]*", title))
    for w in subject:
        if w in _BP_PRODUCTS or re.fullmatch(r"[0-9.]+", w):      # a product, or its version ("VCF 9 vSAN 모범 사례")
            continue
        if re.fullmatch(r"[a-z0-9.\-]+", w):
            if w not in title_words:
                return False
            continue
        # A Korean subject is checked through the search dictionary: "스냅샷" is "snapshot", and the title says
        # "snapshots". A word the dictionary does not know cannot be checked, so the first answer stands.
        english = [e for e in list(expand_korean_kb(w)) + list(expand_kb_terms(w)) if len(e) > 2]
        if not any(e in title for e in english):
            return False
    return True

# The answer to a best-practice question starts with what the documents hold (admin, 2026-11-14): "문서의 vSAN 모범 사례는
# 2편입니다: … 그중 p.2895 를 보여 드립니다." Whether the page opened is the right one was a judgement made here, and it
# was wrong three times running (#601 QA 601-2, 601-3, 601-4): a sentence took whichever best-practices page ranked
# first. Said in the first line -- what there is, and which of them this is -- the reader sees it at once, and a
# sentence that names no subject gets the list instead of a page nobody asked for.
_BP_ASKING = re.compile(r"(?:보여|알려|정리해|설명해|요약해|말해|소개해|추천해|찾아)\s*(?:줘|주세요|줄래|줄\s*수\s*있어)?"
                        r"|뭐야|뭐가|뭐\s*있어|있어|있나요|있나|좀|목록|리스트|문서|에\s*대한|에\s*대해서?|관련|[?.!~,]", re.I)
_BP_PARTICLE = re.compile(r"(?:에서|에는|으로|은|는|이|가|을|를|의|도|에|로|쪽|들)$")
_BP_TITLE_WORDS = re.compile(r"\bbest\s*practices?\b(?:\s+(?:for|when|in|of))?", re.I)
_BP_PAGE = re.compile(r"\s*\(p\.(\d+)\)\s*$")
_BP_ALIAS = {"브이샌": "vsan", "브이센터": "vcenter", "브이스피어": "vsphere", "nsx-t": "nsx"}
BP_LIST_MAX = 5
# How to pick from the list: "두 번째 거 보여줘" and "네트워킹" in reply to "어느 것을 볼까요?" went nowhere (614-14).
BP_PICK = "아래에서 골라 쪽 번호나 KB 번호로 물어 주세요(예: 'p.2915 보여줘')."
# Phrases and Korean words the best-practices titles say in English. The search dictionary serves ranking, where a
# loose word costs little; here a word decides "there is such a page" or "there is none", so the title's own words
# are written down ("VM 암호화 모범 사례" said "'VM 암호화' 쪽은 없어" with p.8850 Best Practices for Virtual Machine
# Encryption in the list, "보안 모범 사례" dropped 보안 without a word -- #614 re-QA 614-12, 614-13).
_BP_PHRASES = ((re.compile(r"문제\s*해결|트러블\s*슈팅", re.I), "troubleshooting"),
               (re.compile(r"가상\s*머신|virtual\s+machines?", re.I), "vm"),
               (re.compile(r"콘텐츠\s*라이브러리|컨텐츠\s*라이브러리|content\s+librar(?:y|ies)", re.I), "content-library"))
_BP_KOREAN = {"보안": "security", "메트릭": "metrics", "지표": "metrics", "워크플로": "workflow", "워크플로우": "workflow",
              "암호화": "encryption", "스냅샷": "snapshot", "네트워킹": "networking", "네트워크": "network",
              "스토리지": "storage", "저장소": "storage", "마이그레이션": "migrating", "구성": "configuration",
              "알림": "alert", "경보": "alert", "재부팅": "rebooting", "시간": "time"}
_BP_ENGLISH_ALSO = {"vm": ("virtual machine", "vms"), "content-library": ("content library",)}
_BP_NO_SUBJECT = {"kb", "best", "practice", "practices", "for", "the", "a", "an", "of", "in", "on", "to", "and", "or", "what",
                  "which", "are", "is", "do", "does", "we", "have", "any", "there", "show", "me", "list", "all", "about",
                  "with", "when", "how", "docs", "doc", "document", "documents", "page", "pages", "guide"}
# A sentence that points at a page ("Best Practices for vSAN Networking (p.2895) 보여줘", "KB 344708 보여줘") asks for
# that page: it is one of this answer's own chips, and it said "문서의 for vSAN Networking p 모범 사례는 1편" (614-2).
_BP_POINTS_AT = re.compile(r"\(p\.\d+\)|(?<![a-z0-9])p\.\d+|(?<![a-z0-9])kb\s*\d{4,}", re.I)


# Only the words that say "best practice". `_BEST_PRACTICE` also takes the alert word in front of "권장 구성" (it is
# what makes "권장 구성" a practice there), and stripped with it "알림 권장 구성" lost its subject and answered the whole
# list while "알림 모범 사례" opened p.4639 (#601 re-QA 601R-4).
_BP_SAYING = re.compile(r"모범\s*사례|베스트\s*프랙티스|(?<![a-z0-9_.-])best\s*practices?(?![a-z0-9_.-])|권장\s*구성", re.I)


def _bp_word_520(typed: str) -> str:
    """A typed word as the search word, or "" for a general product name, an English asking word or a version. One
    filter for the subject words and for what is quoted as not found: kept apart, "VCF 모범 사례 몇 개야?" quoted 'VCF'
    as not found over a list of sixteen VCF pages (#647 re-QA 647b-1)."""
    word = re.sub(r"(?<=[a-z])\d+(?:\.\d+)*$", "", typed.lower())
    word = _BP_ALIAS.get(word, word)
    if word in _BP_GENERIC or word in _BP_NO_SUBJECT or re.fullmatch(r"[0-9.]+", word):
        return ""
    return word


def _bp_words_520(request: str) -> List[Tuple[str, str, bool]]:
    """The words of a best-practice sentence besides the asking words, a general product name and a version, as (search
    word, the word as typed, whether a title can be checked for it)."""
    rest = _BP_ASKING.sub(" ", _BP_SAYING.sub(" ", request or ""))
    for phrase, word in _BP_PHRASES:
        rest = phrase.sub(f" {word} ", rest)
    out: List[Tuple[str, str, bool]] = []
    for typed in re.findall(r"[A-Za-z0-9][A-Za-z0-9.\-]*|[가-힣]+", rest):
        if not typed.isascii():
            typed = _BP_PARTICLE.sub("", typed) if len(typed) > 2 and typed not in _BP_KOREAN else typed   # "워크플로"
            if len(typed) < 2:
                continue
        word = _bp_word_520(typed)
        if not word:
            continue
        # "vSAN 모범 사례 몇 개야?" said "vSAN 개야 모범 사례 쪽은 없습니다" over a list holding two vSAN pages: a Korean
        # word the search dictionary does not know cannot be looked for in an English title (#614 QA 614-3). A product
        # name written in Korean is known through the alias above.
        known = word.isascii() or word in _BP_KOREAN \
            or bool([e for e in list(expand_korean_kb(word)) + list(expand_kb_terms(word)) if len(e) > 2])
        if word not in [w for w, _t, _k in out]:
            out.append((word, typed, known))
    return out


def best_practice_subject_520(request: str) -> List[Tuple[str, str]]:
    """What a best-practice sentence is about, as (search word, the word as typed): the product and topic words a title
    can be checked for."""
    return [(word, typed) for word, typed, known in _bp_words_520(request) if known]


def best_practice_unread_520(request: str) -> List[str]:
    """When a best-practice sentence holds a word no title can be checked for, what it says besides the asking words, as
    typed; else nothing. Such a word is still what it asks about: dropped, "점보 프레임 모범 사례" answered the whole list
    where it had opened Enable Jumbo Frames on a vSphere Standard Switch (#601 re-QA 601R-2). A bare particle ("모범
    사례에는") is no word. Quoted as typed, not as the subject words are cut: "오버레이" lost its last syllable as if a
    particle, and "씬" of "씬 프로비저닝" was too short to count."""
    if not [typed for _word, typed, known in _bp_words_520(request) if not known and not _BP_PARTICLE.fullmatch(typed)]:
        return []
    rest = _BP_ASKING.sub(" ", _BP_SAYING.sub(" ", request or ""))
    return [typed for typed in re.findall(r"[A-Za-z0-9][A-Za-z0-9.\-]*|[가-힣]+", rest) if not _BP_PARTICLE.fullmatch(typed)]


def best_practice_named_520(request: str, unread: List[str]) -> List[str]:
    """Of the words left, the ones typed in front of the words that say "best practice". A Korean noun phrase puts what
    it is about first ("승인 제어 모범 사례"); what follows is the asking ("모범 사례 몇 개야?", "모범 사례 궁금해"), and
    quoted as the subject it said "'몇 개야' 모범 사례(Best Practices)는 … 찾지 못했습니다" where #601 gave the list
    (#647 QA 647-1). Decided by where the words stand, and by no word list beyond the one the subject words already
    pass (`_bp_word_520`): the word match is not made finer."""
    said = _BP_SAYING.search(request or "")
    if not unread or not said:
        return list(unread)
    front = _BP_ASKING.sub(" ", (request or "")[:said.start()])
    named = [typed for typed in re.findall(r"[A-Za-z0-9][A-Za-z0-9.\-]*|[가-힣]+", front)
             if not _BP_PARTICLE.fullmatch(typed)]
    # A general product name or a version in front is no subject, as it is none for the subject words: "VCF 모범 사례
    # 몇 개야?" said "'VCF' 모범 사례 … 찾지 못했습니다" over sixteen VCF pages, where #601 gave the list (647b-1). Only
    # whether anything is left is decided here; what is left is still quoted as typed ("VCF 9 승인 제어").
    if not [typed for typed in named if _bp_word_520(typed)]:
        return []
    return named


def best_practice_page_fits_520(subject: List[Tuple[str, str]], text: str) -> bool:
    """Every subject word is in the page's heading (a KB article: its title). A Korean word is looked for by the one
    English word it stands for -- any word of a dictionary expansion was enough before, and "라이브러리" (library,
    content) fitted Best Practices for Migrating Content (#614 re-QA 614-11)."""
    low = (text or "").lower()
    words = set(re.findall(r"[a-z0-9][a-z0-9\-]*", low))

    def has(word: str) -> bool:
        if any(alt in low for alt in _BP_ENGLISH_ALSO.get(word, ())):
            return True
        # A plural or a longer form of the word ("snapshots", "luns"); never the middle of another ("catalog").
        return any(w == word or w == word + "s" or (len(word) >= 4 and w.startswith(word)) for w in words)
    for word, _typed in subject:
        if re.fullmatch(r"[a-z0-9.\-]+", word):
            if not has(word):
                return False
            continue
        english = _BP_KOREAN.get(word) or next(
            (e for e in list(expand_korean_kb(word)) + list(expand_kb_terms(word)) if len(e) > 2), "")
        if not english or not has(english):
            return False
    return bool(subject)


# What the best-practices titles call it ("Best practices when rebooting vCenter", "ESX and ESXi host time keeping best practices"):
# "VCSA restart" and "clock sync" said there was none (#1170 QA D-3). As _BP_KOREAN, only for words of those titles.
_BP_SAME = {"vcsa": "vcenter", "restart": "reboot", "clock": "time", "ntp": "time"}


def _bp_stems(text: str) -> frozenset:
    """The words of an English text without their endings ("encrypted VMs" and "Virtual Machine Encryption" -> encrypt, vm)."""
    out = set()
    for w in re.findall(r"[a-z0-9]+", re.sub(r"virtual\s+machines?", "vm", (text or "").lower())):
        w = "vm" if w == "vms" else re.sub(r"(?<=[a-z]{3})s$", "", re.sub(r"(?<=[a-z]{2})ies$", "y", w)) if not w.endswith("ss") else w
        w = re.sub(r"(?<=[a-z]{3})(?:ing|ion|ed)$", "", w)
        out.add(_BP_SAME.get(w, w))
    return frozenset(out)


def _opened_title_520(out: Any) -> str:
    """The title of the section an answer opened: its headline, or the first passage's section when there is none.
    Only the lean answer carries a headline; read from the headline alone, the second search never ran its checks
    without MCP_LEAN_TOOLS and "vSAN 모범 사례" stayed unanswered there (#601 QA 601-1)."""
    if not isinstance(out, dict):
        return ""
    if out.get("headline"):
        return str(out["headline"])
    rows = out.get("data") or []
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    return str(first.get("section") or first.get("heading") or "")


def _product_fact(request: str) -> bool:
    """A default, a checklist or a configuration maximum asked about as the product has it (#204 item 4)."""
    return bool(_PRODUCT_FACT.search(request or "") and not _FACT_NOW.search(request or "") and not _names_a_thing(request))
# Whether a vSAN storage policy can be used is this cluster's fault domains, not a document:
# with the KB loaded, "RAID6 FTT2 정책 쓸 수 있어?" came back as the vSAN Policies manual page and
# "FTT=2 정책 가능해?"/"RAID5 가능해?" likewise (159, 2026-11-02) -- the live verdict is what
# vsan_fault_domains answers (sweep A). Only the capability question: "폴트 도메인 설정 방법" and
# "RAID-6 으로 바꾸는 절차" keep their document.
_VSAN_POLICY = re.compile(r"raid\s*(?:-\s*)?\d|ftt\s*(?:=\s*)?(?:-\s*)?\d|폴트\s*도메인|fault\s*domain", re.I)
# Only the "does it fit HERE" shape leaves the documents. "RAID-5 와 RAID-6 차이", "RAID-6 권장 구성",
# "FTT=2 요구사항" are product knowledge and stay documents -- a first cut of this guard sent all ten of
# them to the fault-domain table, which is exactly what #182 set out to stop (QA, 2026-11-02).
_POLICY_LIVE = re.compile(r"쓸\s*수\s*있|사용\s*가능|적용\s*가능|가능한가|가능한지|가능해|가능\?|가능$"
                          r"|구성\s*보여|구성\s*알려|현황|영향도|판정|지금|현재|우리", re.I)
_POLICY_DOC = re.compile(r"차이|뭐야|무엇|이란|개념|설명|권장|권고|요구\s*사항|요건|제한\s*사항|베스트|모범"
                         r"|성능|문서|가이드|매뉴얼|방법|절차|how\s+to|steps|procedure|설정하|구성하|적용하"
                         r"|만들|추가|바꾸|변경|전환", re.I)
# Tokens shaped like an error code. Their presence makes it a documentation
# question.
_ERROR_CODE = re.compile(
    r"\b([A-Z]{2,}[-_]?\d{3,}|0x[0-9a-fA-F]{4,}|"
    # Lenovo XCC/UEFI/LXPM event ids: FQXSPPW0002L (letters inside the digits).
    r"FQX[A-Z]{2}[A-Z0-9]{4,}[A-Z]|"
    r"[A-Za-z]+Fault|[A-Za-z]+Exception)\b")
# An error message pasted as it appeared ("The content ID of the parent
# virtual disk does not match the corresponding parent content ID in the
# child") carries no question word, and "disk" read as live inventory: it
# listed VMs (issue #24). These verbs only occur in messages, never in a
# question about the environment.
_ERROR_PHRASE = re.compile(
    r"\b(?:does not match|do not match|has been modified|cannot be (?:created|updated|opened|found|"
    r"deleted|powered|accessed|reached|locked)|could not (?:be )?[a-z]+|failed to [a-z]+|"
    r"unable to [a-z]+|is not (?:reachable|responding|accessible|available|valid)|"
    # "This feature is not supported with the current applied license" (#507): the product's own refusal, pasted.
    r"(?:is|are) not (?:supported|licensed|allowed|permitted|compatible)|not supported (?:with|in|on|for|by|when|because)|"
    r"access denied|permission denied|timed out|out of (?:space|memory|disk))\b", re.I)
# KB numbers are case-insensitive: both "kb 2150152" and "KB2150152" arrive.
_KB_NUMBER = re.compile(r"\bkb[\s#-]*\d{4,}", re.I)
# A manual page as the answers cite it: "VCF 9.1 문서 p.7084 · Monitor Datastore
# Capacity". People paste a "관련" line back to open that page.
_PAGE_REF = re.compile(r"\bp\.\s*(\d{1,5})\b")

# Pages of one manual that sit this close are one chapter's neighbours. A page found by searching a page's TITLE
# ("Shutdown and Startup of VMware Cloud Foundation") may be a different chapter that shares two common words: the
# disaster-recovery task list p.4444 came under the shutdown procedure p.4241 as a "related" offer (#472).
_SAME_CHAPTER_PAGES = 60
# Words that name no topic: the product family and what every page says.
_GENERIC_TOPIC = frozenset(("vmware", "cloud", "foundation", "vcf", "vsphere", "nsx", "esxi", "esx", "server", "vsan"))
# What the sentence asks to DO says nothing about what it is about ("생성" -> create: "Create vSAN Fault Domains" is not the
# next question of "스토리지 정책 생성 방법"). Not `_ACTION_WORDS`: that one holds "backup" and "restore", which are topics.
_DOING_WORDS = frozenset(("create", "creating", "creation", "add", "adding", "set", "setup", "configure", "configuring",
                          "configuration", "enable", "install", "installation", "deploy", "deployment", "delete",
                          "remove", "upgrade", "upgrading", "update", "start", "step", "steps", "procedure", "use", "using"))
# "vpxd.log 는 어디에 있어?", "vmkernel.log 경로": a log FILE asked WHERE --
# the answer is the log-location note, not Logs. "hostd.log 에 오류 있어?"
# stays a Logs question (2026-10-19).
# A filesystem path in a section body: the "where" answer lives here.
_PATH_TOKEN = re.compile(r"(?<![\w:])/(?:var|etc|opt|usr|storage|scratch|vmfs|tmp)/[\w./-]+|[A-Z]:\\[\w\\.-]+")
# "…했더니 잠겼어", "…가 안 돼", "실패해": a report of something gone wrong.
# (#530 F14) "않아도" ("VM 을 재부팅하지 않아도 되는 방법") and "않아야" say what need not or must not be done, no trouble.
_TROUBLE = re.compile(r"잠겼|잠김|실패|안\s*돼|안돼|않아(?![도야])|못\s*해|멈춰|멈췄|끊겨|끊겼|깨졌|사라졌|"
                      r"\b(locked|failed|fails|failing|stuck|hangs?|broken)\b", re.I)
_LOG_FILE = re.compile(
    r"\.log\b[^.\n]{0,15}(어디|경로|위치|path|location|where)"
    r"|\b(where|path|location)\b[^.\n]{0,20}\.log\b", re.I)
# Product manuals split by scripts/pdf-split.py, by file prefix, with the
# label the answers cite ("VCF 9.1 문서 p.2641 · ..."). A new manual is one
# more line here (and a --prefix when splitting). Anything else is a KB.
MANUALS = {
    "vcf91": "VCF 9.1 문서",
    "paif91": "Private AI Foundation 9.1 문서",
    "vmtools125": "VMware Tools 12.5 문서",
    "vmtools124": "VMware Tools 12.4 문서",
    "vmtools123": "VMware Tools 12.3 문서",
    "vmtools120": "VMware Tools 12.0 문서",
    # vSphere 9.0 networking pages the VCF 9.1 set lacks: the VMkernel adapter's and the switches' MTU (#415).
    "vsphere90": "vSphere 9.0 문서",
    # Three whole vSphere 9.0 books (2026-12-24): the VCF 9.1 set has their tasks in the SDK chapters only and none of their
    # concepts ("HA Admission Control 이 뭐야?"). Prefixes of their own, so that MANUAL_HINTS can hold them back without
    # touching the MTU pages above.
    "vsphere90ha": "vSphere 9.0 Availability 문서",
    "vsphere90rm": "vSphere 9.0 Resource Management 문서",
    "vsphere90vm": "vSphere 9.0 Virtual Machine Administration 문서",
    # The vDefend 9.1 firewall chapter (#463): "DFW 규칙 추가하는 법" found nothing in the NSX bundle.
    "vdefend91": "vDefend 9.1 문서",
    # Physical layer (2026-10-16): the lab's Lenovo SR650 V4 hosts, the
    # NVIDIA vGPU 19 (R580) host driver on esx08, the Arista ToR switches.
    "sr650v4": "Lenovo SR650 V4 사용 설명서",
    "sr650v4msg": "Lenovo SR650 V4 이벤트 코드",
    "vgpu19": "NVIDIA vGPU 19 문서",
    "vgpu19rn": "NVIDIA vGPU 19 릴리스 노트",
    "eos422": "Arista EOS 4.22 문서",
    "arista7050": "Arista 7050 하드웨어 문서",
    # Our own reference pages (log locations …), labelled as such.
    "opsnote": "운영 메모",
}


# How the inventory answer groups the families (prefix -> 구분). What is
# not listed here is a product document.
INVENTORY_GROUPS = {
    "kb": "Broadcom KB", "vcf91": "VCF 9.1 매뉴얼",
    "paif91": "제품 문서", "vmtools125": "제품 문서", "vmtools124": "제품 문서",
    "vmtools123": "제품 문서", "vmtools120": "제품 문서", "vsphere90": "제품 문서", "vdefend91": "제품 문서",
    "vsphere90ha": "제품 문서", "vsphere90rm": "제품 문서", "vsphere90vm": "제품 문서",
    "sr650v4": "물리 장비 문서", "sr650v4msg": "물리 장비 문서", "vgpu19": "물리 장비 문서",
    "vgpu19rn": "물리 장비 문서", "eos422": "물리 장비 문서", "arista7050": "물리 장비 문서",
    "opsnote": "운영 메모",
}
_INVENTORY_ORDER = ["Broadcom KB", "VCF 9.1 매뉴얼", "제품 문서", "물리 장비 문서", "운영 메모", "기타"]


# The VCF manual is the default context; the add-on manuals answer when the
# sentence is about their product. Without such a word their pages are
# discounted (RERANK["other_manual"]): "슈퍼바이저 활성화 요구사항" went to
# "Activate Private AI Services 3.0" once the PAIF manual was loaded
# (2026-10-13), while "지식 베이스에 데이터 소스 추가" still clears the
# discount by a wide margin.
MANUAL_HINTS = {
    "paif91": ("private ai", "프라이빗 ai", "paif", "딥러닝", "deep learning",
               "지식 베이스", "지식베이스", "knowledge base", "모델", "model",
               "gpu", "nvidia", "ai 워크로드", "ai workload", "에이전트", "agent",
               "임베딩", "embedding", "추론", "inference", "데이터 소스", "데이터소스",
               "rag", "llm"),
    "vmtools125": ("tools", "툴즈", "툴 ", "open-vm-tools", "open vm tools"),
    "vmtools124": ("tools", "툴즈", "툴 ", "open-vm-tools", "open vm tools"),
    "vmtools123": ("tools", "툴즈", "툴 ", "open-vm-tools", "open vm tools"),
    "vmtools120": ("tools", "툴즈", "툴 ", "open-vm-tools", "open vm tools"),
    # Subjects these books are the source of, and no more: "vm", "snapshot", "cluster" and "drs" alone are not here. With them
    # the short task pages took over questions a KB answers better -- "스냅샷 통합이 안 될 때 방법" left KB 321365 for the
    # menu path of Consolidate Snapshots, "Storage DRS 가 뭐야?" left its FAQ (KB 320864), "vCLS VM 이 없어졌어" left KB 376425
    # and "OVA 재배포 방법" the appliance's own OVA page.
    "vsphere90ha": ("admission control", "어드미션 컨트롤", "허용 제어", " ha ", "vsphere ha", "vcenter ha", "ha 클러스터",
                    "fault tolerance", "하트비트 데이터스토어", "heartbeat datastore", "격리 응답", "isolation response",
                    "재시작 우선", "restart priority"),
    "vsphere90rm": ("자동화 수준", "자동화수준", "automation level", "마이그레이션 임계값", "migration threshold",
                    "선호도", "affinity", "리소스 풀", "리소스풀", "resource pool", "numa",
                    " dpm", "메모리 티어링", "메모리 계층화", "memory tiering"),
    "vsphere90vm": ("ovf", "rdm", "hot add", "핫 애드", "핫애드", "hot plug", "핫 플러그", "vm 호환성", "머신 호환성",
                    "machine compatibility", "vm 디스크 추가", "vm 에 디스크", "vm에 디스크", "하드 디스크 추가",
                    "add a hard disk", "add a disk"),
    # Not "규칙"/"rule" alone: DRS rules, alarm rules and storage-policy rules are other chapters' words.
    "vdefend91": ("dfw", "분산 방화벽", "분산방화벽", "방화벽", "firewall", "vdefend", "보안 정책", "보안정책",
                  "security polic", "제외 목록", "exclusion list", "idfw", "마이크로 세그", "microseg", "micro-seg"),
    "sr650v4": ("lenovo", "레노버", "sr650", "thinksystem", "씽크시스템", "물리 서버", "서버 하드웨어",
                "xcc", "xclarity", "uefi", "bios", "바이오스", "전원 공급", "psu",
                "파워 서플라이", "팬", "fan", "dimm", "메모리 모듈", "라이저", "riser", "드라이브 베이",
                "부품 교체", "시리얼", "serial",
                # The lab's hosts by name, and the physical-symptom phrasings.
                "esx0", "esx1", "서버가", "서버의", "서버 전원", "서버 팬", "서버 메모리", "메모리 오류",
                "memory error", "부팅이 안", "부팅 안", "안 켜", "켜지지", "주황", "amber", "깜박",
                "랙", "rack", "레일", "섀시", "chassis", "베젤", "bezel"),
    "sr650v4msg": ("lenovo", "레노버", "sr650", "thinksystem", "xcc", "xclarity", "uefi", "lxpm",
                   "이벤트 코드", "이벤트 id", "event id", "event code", "fqx", "메시지 코드", "경고 코드"),
    "vgpu19": ("vgpu", "nvidia", "엔비디아", "gpu", "그래픽", "l40s", "a100", "h100",
               "nvidia-smi", "cuda", "패스스루", "passthrough", "mig"),
    "vgpu19rn": ("vgpu", "nvidia", "엔비디아", "gpu", "l40s", "a100", "h100", "nvidia-smi"),
    "eos422": ("arista", "아리스타", "eos", "스위치", "switch", "lldp", "lacp", "mlag", "vlan", "포트 채널",
               "port-channel", "상단 스위치", "tor", "업링크", "uplink", "bgp", "ospf", "인터페이스", "interface"),
    "arista7050": ("arista", "아리스타", "7050", "스위치", "switch", "상단 스위치", "tor", "트랜시버",
                   "transceiver", "sfp", "qsfp", "전원 공급", "psu", "팬", "fan", "led", "랙 설치", "rack"),
    "opsnote": ("로그 경로", "로그 파일", "로그 위치", "로그는 어디", "로그 어디", "log file", "log path",
                "log location", "vmkernel", "hostd", "vpxd", "vpxa", "fdm.log", "vobd", "syslog",
                "지원 번들", "support bundle", "vm-support", "vc-support"),
}


# Add-on manuals whose product word in the sentence makes them THE source:
# a physical-server or switch question never means a VCF page. Boost when
# in context; the generic 25% discount still applies when not.
MANUAL_BOOST = {"sr650v4": 1.6, "sr650v4msg": 1.6, "vgpu19": 1.4, "vgpu19rn": 1.4,
                "eos422": 1.6, "arista7050": 1.6, "opsnote": 1.6}
# A catalogue manual is the answer only when the sentence asks for a code.
# The words that NAME a hardware manual's product, as opposed to the weak
# hints above ("led", "주황", "깜박") that only put it in context. When a
# sentence names one product, the other add-on manuals step back:
# "SR650 전면 패널 LED 가 주황색으로 깜박이면" opened the Arista switch's
# front indicators (2026-10-19).
MANUAL_PRODUCT = {
    "sr650v4": ("lenovo", "레노버", "sr650", "thinksystem", "씽크시스템", "서버", "xcc", "xclarity"),
    "sr650v4msg": ("lenovo", "레노버", "sr650", "thinksystem", "씽크시스템", "서버", "xcc", "xclarity"),
    "arista7050": ("arista", "아리스타", "7050", "스위치", "switch", "tor"),
    "eos422": ("arista", "아리스타", "eos", "스위치", "switch", "tor"),
    # not "gpu": "GPU 어댑터 교체" is the server manual's page.
    "vgpu19": ("nvidia", "엔비디아", "vgpu"),
    "vgpu19rn": ("nvidia", "엔비디아", "vgpu"),
}


def manuals_named(request: str) -> set:
    """The add-on manuals whose product the sentence names."""
    text = (request or "").lower()
    packed = re.sub(r"[^0-9a-z가-힣]+", "", text)
    out = set()
    for prefix, words in MANUAL_PRODUCT.items():
        for word in words:
            if word.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text):
                    out.add(prefix)
                    break
            elif word in packed:
                out.add(prefix)
                break
    return out


MANUAL_ONLY_WHEN = {
    "sr650v4msg": re.compile(r"FQX[A-Z0-9]{6,}|이벤트|event|코드|code|메시지|message|xcc|uefi|lxpm|"
                             r"알림|알람|alert|snmp|경고", re.I),
}
# Pages of a multi-platform manual that belong to another hypervisor.
_OTHER_PLATFORM_TITLE = re.compile(
    r"ubuntu|linux with kvm|red hat|rhel|citrix|xenserver|hyper-v|generic linux|"
    r"microsoft azure|nutanix|proxmox|bare[- ]metal", re.I)
_OTHER_PLATFORM_ASK = re.compile(
    r"ubuntu|우분투|kvm|red ?hat|rhel|레드햇|citrix|시트릭스|xen|hyper-v|하이퍼-?v|azure|"
    r"nutanix|뉴타닉스|proxmox|bare[- ]?metal|베어메탈", re.I)
# prefix -> (title, ask) patterns, or several such pairs in a row.
MANUAL_OFF_PLATFORM = {"vgpu19": (_OTHER_PLATFORM_TITLE, _OTHER_PLATFORM_ASK),
                       "vgpu19rn": (_OTHER_PLATFORM_TITLE, _OTHER_PLATFORM_ASK),
                       # The same for a page about one side feature whose title shares the question's words: "ESXi 방화벽 규칙
                       # 설정 방법" opened the firewall rule for a VM's serial port, "DRS 자동화 수준 설정 방법" the off-hours
                       # schedule of Storage DRS, "데이터스토어 마운트 해제 방법" the page that removes VMs from a datastore.
                       # "Edge HA 구성 방법" is not about vCenter HA.
                       "vsphere90ha": (re.compile(r"vcenter ha|vcenter high availability", re.I),
                                       re.compile(r"vcenter|브이센터|vcha", re.I),
                                       # Its title is little but "HA" and "DRS", so it led every sentence that names the two
                                       # ("HA 와 DRS 같이 쓰는 방법", "… 병행하는 방법") over "Using vSphere HA and DRS Together"
                                       # and p.8878 (#1194 QA). It answers when the rules are asked about.
                                       re.compile(r"ha and drs affinity rules", re.I),
                                       re.compile(r"affinity|선호도|규칙|(?<![a-z])rules?(?![a-z])", re.I),
                                       # Two more that lead on the words of their titles: a placement fault of FT virtual
                                       # machines ("vSphere HA 와 vSphere DRS 를 같이 쓰면 어떻게 돼"), and vSAN's own upgrade.
                                       re.compile(r"not placed or evacuated", re.I),
                                       re.compile(r"배치|대피|옮|이동|마이그|유지\s*보수|place|evacuat|maintenance|migrat", re.I),
                                       re.compile(r"in a cluster using vsan", re.I), re.compile(r"vsan", re.I)),
                       "vsphere90rm": (re.compile(r"storage drs|datastore cluster|\bdpm\b|vcls|cluster services|\bvht\b", re.I),
                                       re.compile(r"storage|스토리지|datastore|데이터스토어|dpm|전원\s*관리|power|vht|"
                                                  r"vcls.*(?:affinity|선호도|규칙|정책|policy)", re.I),
                                       re.compile(r"affinity rules with", re.I),
                                       re.compile(r"affinity|선호도|규칙|(?<![a-z])rules?(?![a-z])", re.I)),
                       "vsphere90vm": (re.compile(r"serial port|gueststore|vsga|remove vms or", re.I),
                                       re.compile(r"serial|시리얼|직렬|guest\s*store|게스트\s*스토어|vsga|그래픽|graphics|"
                                                  r"삭제|제거|remove|delete", re.I))}
# Books whose pages are not counted in the word statistics of the index (KnowledgeBase._index). 434 short pages shift every
# word's idf a little, and with them the order of documents that have nothing to do with the books: "ESXi ramdisk no space
# left on device 해결 방법" went from KB 318352 to KB 316004 (time service) on 0.1 of a point. Left out, every other section
# weighs what it weighed before the books came.
OUTSIDE_STATISTICS = ("vsphere90ha-", "vsphere90rm-", "vsphere90vm-")
# The words that name those products; dropped from the query once a boosted
# manual is in context (see search()).
MANUAL_NAME_WORDS = {"sr650", "v4", "thinksystem", "lenovo", "레노버", "arista", "아리스타",
                     "7050", "7050x", "7050x2", "eos", "vgpu19", "19.0", "r580"}


# A sentence about a virtual machine ("VM 전원이 안 켜져") is not about the physical server, even when it says what a
# server's symptom says ("안 켜"): the weak hints of a hardware manual do not count there. Only a word that NAMES the
# product (MANUAL_PRODUCT: Lenovo, SR650, "서버", Arista, "스위치" ...) keeps the manual in context. "VM 전원이 안 켜져" had
# the Lenovo SR650 "Power on and power off problems" page first, ahead of KB 323188 Failed to Power ON Virtual Machine
# (159, 2026-11-09, #395). A vGPU manual is not here: "VM 에 vGPU 붙이기" is its question.
_HARDWARE_MANUALS = ("sr650v4", "sr650v4msg", "eos422", "arista7050")
_VM_SENTENCE = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|게스트|(?<![a-z])guest(?![a-z])", re.I)


def manual_in_context(prefix: str, request: str) -> bool:
    """Does the sentence name the product this add-on manual is about?
    The VCF manual and KB articles are always in context."""
    hints = MANUAL_HINTS.get(prefix)
    if not hints:
        return True
    if prefix in _HARDWARE_MANUALS and _VM_SENTENCE.search(request or "") and prefix not in manuals_named(request):
        return False
    text = f" {(request or '').lower()} "
    return any(h in text for h in hints)


# #511: "Arista 7050 상태 LED 의미" opened p.30 on its DC power supply table and "Arista 7050 LED 뜻" opened p.37 Appendix C,
# the front panel drawn as a list of labels and port numbers. The meanings are Table A-1 Switch Indicators LED States
# (Front) on p.29 A.1 Front Indicators. What an LED means is its states: the sentence searches state/status too, and the
# section shown is one with an "LED State" table on the side asked (front unless the rear is named; the status LEDs a
# switch is read by are on its front).
_LED_WORD = re.compile(r"(?<![a-z])leds?(?![a-z])|표시등|인디케이터|indicators?", re.I)
_LED_MEANING = re.compile(r"의미|뜻|색|meaning|means?|상태|states?|깜박|깜빡|켜져|켜지|blink|amber|green|호박|주황|초록|빨간|노란", re.I)
_LED_REAR = re.compile(r"뒷면|후면|뒤쪽|rear|back\s*panel|psu|power\s*supply|전원\s*(?:공급|모듈)|팬\s*모듈|fan\s*modules?", re.I)
_LED_STATE_TABLE = re.compile(r"\bLED\s+States?\b|\bLED\s+State\b", re.I)


def asks_led_meaning_511(request: str) -> bool:
    """What an LED or indicator means: its colours and states (#511)."""
    s = request or ""
    return bool(_LED_WORD.search(s) and _LED_MEANING.search(s))


def led_side_511(request: str) -> str:
    """The side asked about: "rear" when the rear (or a rear module) is named, else "front"."""
    return "rear" if _LED_REAR.search(request or "") else "front"


def manual_prefix(kb_id: str) -> str:
    """The manual this document belongs to ("vcf91"), or "" for a KB."""
    for prefix in MANUALS:
        if (kb_id or "").startswith(prefix + "-"):
            return prefix
    return ""


def is_manual(kb_id: str) -> bool:
    """Is this a page of a product manual rather than a KB article?"""
    return bool(manual_prefix(kb_id))
# How an article is addressed, in every shape a person types it. The address
# is not content: the token "kb" in "KB 318352 보여줘" matched the words
# "Refer following kb:" at the END of the article, and that tail came back
# as the whole answer.
_ARTICLE_REF = re.compile(r"\bkb[\s#:_-]*\d{4,}\b|\bkb\b|\b\d{4,9}\b", re.I)
# "전문 보여줘", "전체 내용", "통째로", "full article": the whole article in one answer (NSX_KB_FULL_CHARS, #94 item 5).
_WHOLE_ARTICLE = re.compile(r"전문(?!가)|원문|전부|전체\s*(?:내용|본문|글|문서)?|통째|처음부터\s*끝까지|한\s*번에"
                            r"|(?<![a-z])(?:full|entire|whole)(?![a-z])", re.I)
# "전체 절차 중 2단계만", "전체 중에서 Resolution 부분", "요약", "번역해줘": a part, a digest or a translation, not the
# article pasted whole (QA F4 on #157).
_NOT_WHOLE = re.compile(r"만\b|부분|중에서|\s중\s|요약|정리|번역|summar|translate|only|step\s*\d|\d단계", re.I)
# "보여줘", "알려줘": show me the thing I just named. They say which article,
# not which part of it. Matched as text, not as tokens -- tokenize() is the
# API-spec tokenizer and drops Korean words altogether, so "해결 방법" came
# back as an empty request and the article opened at the top instead of at
# its Resolution.
_SHOW_WORDS = re.compile(
    r"보여주세요|보여줘|보여|알려주세요|알려줘|알려|주세요|해줘|줘|내용|전체|원문|"
    r"문서|기사|좀|please|show|me|the|whole|article|document|kb", re.I)


def _names_rows_weakly(request: str) -> bool:
    """Does the sentence carry a soft "show me rows" word?"""
    text = (request or "").lower()
    packed = re.sub(r"[^0-9a-z가-힣]+", "", text)
    return (any(w in packed for w in _WEAK_LIVE_WORDS if not w.isascii())
            or any(w in text for w in _WEAK_LIVE_WORDS if w.isascii()))


# Product names that contain a live word. "딥러닝 VM 을 배포하는 절차" is a
# manual question about the Private AI Foundation deep learning VM, not a
# request for VM rows; the "vm을" inside it must not count (2026-10-13).
_PRODUCT_NOUNS = ("딥러닝vm", "deeplearningvm", "딥러닝가상머신", "dlvm")


def _without_product_nouns(packed: str) -> str:
    for noun in _PRODUCT_NOUNS:
        packed = packed.replace(noun, "")
    return packed


# "오류 난 거 있어?", "에러 있어?", "장애 발생했어?", "문제 없어?": is there one right now -- live.
# "이 오류는 왜 나?" (a why) and "오류 해결 방법" (a how-to) are not this shape.
# The thing may be named ("오류 난 VM 있어?", #253): a VM is this environment's row, as 거/게/것 are.
_LIVE_FAULT = re.compile(r"(?:오류|에러|장애|문제|이상|알람|경보)\s*(?:(?:가|이|는|도)\s*)?(?:(?:난|발생한|생긴|뜬|있는)\s*)?"
                         r"(?:(?:거|게|것|(?<![a-z])vms?(?![a-z])|가상\s*머신)\s*)?"
                         r"(?:있|없|났|발생했|떴|생겼)", re.I)
# "… 알람이 어떤 데이터스토어에서 발생하지?": where a live alarm is now, not its article (A's L1 on #150) --
# checked ahead of the error-phrase words, where _LIVE_FAULT must not go: "Failed to lock the file 오류가
# 났어" is KB 374141 (A's H1 on #152). Not "어떤 원인/경우/조건/상황/임계값으로 발생", "어떤 KB/문서에 있".
_LIVE_ALARM_WHERE = re.compile(r"(?:알람|알림|경보|alert|alarm)\s*(?:이|가|은|는)?\s*(?:어떤|어느|어디)"
                               r"(?![^.?!\n]{0,12}(?:원인|경우|조건|상황|임계|의미|kb|문서|설명|매뉴얼))"
                               r"[^.?!\n]{0,20}(?:발생|났|떴|뜬|있)", re.I)


# A login / authentication / account word with a failure or lockout word (either order), as a
# record question: "로그인 실패 이력", "계정 잠김 이벤트", "인증 실패 로그". "실패"/"잠김" alone
# ("라이선스 서버 연결 실패") keep their document route.
_LIVE_LOGIN_EVENTS = re.compile(
    r"(?:로그인|login|logon|인증|auth|계정|account)[^.?!\n]{0,20}(?:실패|fail|잠김|잠금|잠겼|lock|거부|denied)"
    r"|(?:실패|fail|잠김|잠금|잠겼|lock)[^.?!\n]{0,12}(?:로그인|login|logon|인증|계정|account)", re.I)


_LOGIN_SYMPTOM = re.compile(r"잠겼(?:어|다|네|습니다|는데|어요)|잠겨\s*(?:있|서|버)|(?:로그인|접속)[^.?!\n]{0,8}(?:안\s*(?:돼|되|됩니다)|못)")
_LOGIN_RECORD = re.compile(r"이력|이벤트|기록|내역|몇\s*(?:건|번|개)|언제|누가|\bip\b|지난|최근|어제|오늘|history|events?|로그(?!인)|\blogs?\b", re.I)
# A sentence that asks for rows of this environment beats the documents even when a document word
# (업그레이드, 설치, 실패, 오류, 호환) is in it -- with the KB loaded on 159 the customer originals
# came back as a manual page or "문서에서 찾지 못했습니다" instead of their table (#185, 2026-11-02).
# The unit tests run with no KB, where the empty answer falls through to the same route, so only a
# loaded KB shows it. A how-to keeps its document: a procedure shares its noun with a sweep
# ("9.1 로 업그레이드하는 순서", "관리 도메인 종료 순서"), so 순서/단계 count as how-to here.
_ASKS_HOW = re.compile(r"방법|절차|순서|단계|how\s+to|steps|procedure|어떻게|하는\s*법|가이드|매뉴얼|문서"
                       r"|설정하|구성하|적용하|바꾸는|변경하는"
                       # A question about what something is or why it happens, or for a release note, is the
                       # document's even with "알려줘" in it (A's review of #189).
                       r"|원인|왜|차이|이란|무엇|뭔지|뭐야|개념|설명|영향|주의|사례|모범|권장|권고|요구\s*사항"
                       r"|제한\s*사항|릴리스|release|노트|\bkb\b"
                       # What to DO about a failure is the document's even with "알려줘" in it (#204 item 2):
                       # "스냅샷 통합 실패 조치 알려줘" came back as the 18 VMs with snapshots, "Tools 업그레이드
                       # 실패 조치 알려줘" as 32 of 188. A status of rows keeps its route: "조치 필요한 알람",
                       # "조치 대상 VM", "해결되지 않은 알람", "미해결 알람", "조치 이력", "조치 현황".
                       # 대응 is not here: the customer originals "취약점 대응을 위한 최신 버전 업그레이드
                       # 검토" ask for rows (#185).
                       r"|(?<!미)(?:조치|해결)(?!\s*(?:[가이]\s*)?"
                       r"(?:필요|대상|완료|됨|된|되지|안|중|여부|이력|현황|내역|결과|목록|건수|상태|기록))"
                       r"|트러블|워크어라운드|workaround"
                       # "VMware Tools 빌드 번호 매핑표" (#394) is a table the product publishes (KB 86165), not this
                       # environment's -- 매핑표 alone sent it to the Tools table. Only a build/version mapping: "VM 과 포트그룹
                       # 매핑표", "VM 디스크 매핑표" are this environment's rows (A's review of #405).
                       r"|(?:빌드|버전|build|version)\s*(?:번호)?\s*매핑\s*표", re.I)
_ASKS_ROWS = re.compile(r"있어|있나|있는지|알려줘|보여줘|조회|목록|리스트|대상|현황|뽑아|해당"
                        r"|몇\s*대|몇\s*개|필요성|검토|문의", re.I)


def sweep_beats_kb(request: str) -> bool:
    """Whether a matching live route should answer instead of the documents.

    Args:
        request: The user's sentence.

    Returns:
        True when the sentence asks for rows of this environment and is not a how-to.
    """
    text = request or ""
    return bool(_ASKS_ROWS.search(text) and not _ASKS_HOW.search(text) and not _product_fact(text)
                and not asks_unsupported_list(text) and not asks_gpu_profile_kinds(text))


# "esx11 연결 문제 해결방법": the words left after a host name are "연결 문제 해결 방법", and the loaded
# KB ranks the KMS connectivity article first -- a host's connection problem is its vCenter connection
# (developer B, 2026-11-02). The gateway adds this subject when it hands a KB how-to over; vcenter adds
# it to its own search too, because a sentence with no name never reaches that handover and came back as
# "Diagnosing the vSphere Client…" / "Network adapter (vmnic) is down" (159, 2026-11-02).
HOST_CONNECTION_HINT = "ESXi 호스트 vCenter 연결 끊김 not responding"
# A site prefix before "esx" ("ks-esx01", "sg-esx-03"): any two to four letters, not one lab's own.
_HOST_NAMED = re.compile(r"^esx|^host|^[a-z]{2,4}-esx|^vmh", re.I)
_HOST_SUBJECT = re.compile(r"호스트|\bhost|esxi?\b|esx\d", re.I)
# Losing the connection, not any word about one: "연결 문제/끊김/안 돼", "응답 없음", "Disconnected". A
# certificate error on connecting, adding a host, or a slow connection is another article (A's review of
# #190: with the hint every one of them came back as KB 344682).
_CONNECTION_WORD = re.compile(r"연결\s*(?:이|은)?\s*(?:끊|안\s*(?:돼|되|됨)|불가|문제|장애|해제|실패)|접속\s*(?:이|은)?\s*(?:안|불가|문제|장애)"
                              r"|응답\s*없|disconnect|not\s*responding", re.I)
# Another kind of connection entirely; these keep their own article.
_OTHER_CONNECTION = re.compile(r"kms|key\s*provider|키\s*공급|스토리지|storage|데이터스토어|datastore|nfs|iscsi|"
                               r"\bvm\b|가상\s*머신|네트워크|network|nic|업링크|uplink|vsan|ssh|클라이언트|client"
                               r"|인증서|certificate|\btls\b|\bssl\b|추가|\badd(?:ing)?\b|느리|느려|slow|지연|latency|성능", re.I)


def host_connection_hint(request: str, name: str = "") -> str:
    """The subject to add to a KB search for a host's connection problem, or "".

    Args:
        request: The user's sentence.
        name: The object the call carries, when it carries one.

    Returns:
        HOST_CONNECTION_HINT when the sentence is about a host losing its vCenter connection.
    """
    text = request or ""
    if not _CONNECTION_WORD.search(text) or _OTHER_CONNECTION.search(text):
        return ""
    if _HOST_NAMED.search(name or "") or _HOST_SUBJECT.search(text):
        return HOST_CONNECTION_HINT
    return ""


def names_live_rows(request: str) -> bool:
    """Does the sentence ask for rows from this environment?

    Args:
        request: The user's sentence.

    Returns:
        True when it carries a word that can only mean live inventory.
    """
    text = (request or "").lower()
    packed = _without_product_nouns(re.sub(r"[^0-9a-z가-힣]+", "", text))
    return (any(word in packed for word in _LIVE_WORDS if not word.isascii())
            or any(word in text for word in _LIVE_WORDS if word.isascii()))


# "vCenter 버전이 어떻게 돼?", "ESXi 버전 어떻게 돼?", "NSX admin 비밀번호 정책이 어떻게 돼?", "폴트 도메인 구성 어떻게
# 돼 있어?" (#204 item 1): a state noun, then "어떻게 돼" -- the question is what a setting IS, which this environment
# answers. 어떻게 sits in _DOC_WORDS and _ASKS_HOW as a how-to word, so each of them went to the documents (KB 318256 for
# the vCenter version) while "vCenter 버전 알려줘" went to the builds. The noun must stand right before it, so "설정하면
# 어떻게 돼?" (a consequence), "구성 방법이 어떻게 돼?" (a procedure) and "어떻게 하면 돼?" (a how-to) are not touched;
# 된/됐 ("어떻게 된 거야": what happened) are left out on purpose. The same shape licence questions already use
# (_LICENSE_STATUS_HOW in tools.py and routes.py). Only the phrase is removed; the noun stays.
_STATE_ASK = re.compile(r"(?P<noun>버전|빌드|상태|현황|설정|구성|정책|값|옵션|모드)(?:은|는|이|가|도)?\s*어떻게\s*"
                        r"(?:돼|되어|되나|되는지|되고)")


def without_state_ask(text: str) -> str:
    """The sentence with "<state noun> 어떻게 돼" reduced to the noun ("버전이 어떻게 돼?" -> "버전 ?")."""
    return _STATE_ASK.sub(lambda m: m.group("noun") + " ", text or "")


def _told_trouble(request: str) -> bool:
    """Something gone wrong, in the words of _TROUBLE or told as a symptom ("BSOD 났어", "unlicensed 로 나와",
    "NTP 시간이 안 맞아"): a KB article is written for it, and the page need not repeat the rare word (#394)."""
    return bool(_TROUBLE.search(request or "")) or _tells_a_symptom(request)


# (#530 section 5, from #460 admin QA) What to do when something is wrong, said with the condition: "VM 이 응답하지 않을 때
# 방법", "VM 이 다운된 경우 방법", "VM 이 hung 상태일 때 방법", "호스트가 다운되어 있을 때 방법". "VM" and "호스트" are live
# words (rung 9), so the VM or host list answered a how-to. A trouble (_PROBLEM_NAMED) and, right after the condition (때 ·
# 경우 · 상황 · 시), a how word; not with a list or record word (_TALE_LIVE) or a name ("esx08 이 다운됐을 때"). And a way
# that needs no downtime, "VM 을 끄지 않아도 되는 업그레이드 방법", is a procedure.
_WHEN_TROUBLE_HOW = re.compile(r"(?:때|경우|상황|(?<![가-힣])시)\s*(?:의|에|에는|엔)?\s*(?:(?:해결|조치|대처|대응|복구|확인)\s*)?"
                               r"(?:방법|어떻게|절차|가이드|하려면|해야)")
_NEED_NOT_HOW = re.compile(r"지\s*않아도\s*되는[^?.!\n]{0,20}(?:방법|절차|어떻게)")


def asks_how_when_trouble_530(request: str) -> bool:
    """A how-to under a trouble ("…하지 않을 때 방법") or a way that needs no downtime, with no name or list word (#530)."""
    s = request or ""
    if _TALE_LIVE.search(s) or _names_a_thing(s):
        return False
    if _NEED_NOT_HOW.search(s):
        return True
    return bool(_PROBLEM_NAMED.search(s) and _WHEN_TROUBLE_HOW.search(s))


def _tells_a_symptom(request: str) -> bool:
    """A symptom told as it stands ("NTP 시간이 안 맞아", "VM 이 orphaned 로 보여", "BSOD 났어") -- see _TALE_PLAIN."""
    text = request or ""
    return bool(_TALE_PLAIN.search(text)
                or (_TALE_LEVEL.search(text) and not _TALE_METRIC.search(text))
                or (_TALE_HAPPENED.search(text) and re.search(r"[A-Za-z]{3,}", text))
                or (_TALE_FLAP.search(text) and re.search(r"[A-Za-z]{3,}", text) and not _TALE_METRIC.search(text)
                     and not _FACT_NOW.search(text)))


# Three more shapes that fell to the live route (#507, 159 11-11): each sentence has no live word and no document word
# the ladder knows, so rung 13 answered with this environment's VM / alarm / vGPU / uplink table, and the model built an
# answer on the table. Only the shape is read here; the same guards as rung 5'' apply (no record word, no name, nothing
# said about now), and a sentence that names rows of this environment ("목록", "몇 대") keeps its live route.
#   - a thing told as gone: "vCLS VM 이 없어졌어", "TPM 항목이 사라졌어". With an English term, like "났어" (a bare "VM 이
#     없어졌어" may ask whether one VM is still there); not as a question ("…없어졌어?" asks whether it is).
#   - a version to be raised: "GPU Operator 버전 올리기", "버전을 9.1 로 올리는 법". The action itself ("올려줘") is left out:
#     this server only reads.
#   - the end of a product's support: "EOS 4.22 지원 종료 언제야?", "ESXi 7.0 EoL". "서비스 종료" is a stopped service, not here.
# (#526 admin QA, second pass) The ending after the gone verb may run on ("…없어졌어 왜 그래?", "…없어졌는데 어떻게 하면 돼?",
# "…없어졌어. 원인이 뭐야?", "…없어졌는데 관련 KB 있어?", "…사라졌는데 복구 방법 알려줘", "…없어졌네요"), and "왜" may come first
# ("vCLS VM 이 왜 없어졌어?"): eleven of these were still the VM table. "…없어졌어?" alone still asks whether it is there.
_TALE_GONE = re.compile(r"(?:(?:없어\s*졌|사라졌|없어짐|사라짐)(?:어|네|네요|어요|는데|는데요|다|음|습니다)?"
                        r"|(?:안|못)\s*보(?:여|이)(?:요|는데|는데요|네|네요)?)"
                        r"(?:\s*[.!~]*|[\s.]*(?:왜|어떻게|어떡|원인|이유|관련|kb|문서|복구|해결|조치)[^\n]{0,30})\s*$", re.I)
_TALE_WHY_GONE = re.compile(r"왜\s*(?:다\s*)?(?:없어\s*졌|사라졌|안\s*보)", re.I)
# Where it was gone from is not what is gone (#526 admin QA, second pass): in "vCLS VM 이 클러스터에서 사라졌어", "ESXi 호스트에서
# vCLS VM 이 사라졌어", "vCLS VM 이 클러스터 업그레이드 후 사라졌어" the cluster and the host are places, and the object-kind guard read
# them as the rows that vanished -- the VM table came back instead of KB 376425 "Missing vCLS VMs in Cluster".
# The English word in front of a thing that is gone is a COMPONENT only when it is one the documents know (#526 admin QA second pass F2, A chose the
# closed-world side): "Resource Pool 이 사라졌어", "Storage Policy 가 사라졌어", "Transport Zone 이 사라졌어", "Tanzu VM 이 없어졌어", "Photon VM 이 사라졌어" were
# the same shape as "vCLS VM 이 없어졌어" and went to unrelated pages, and no list of this environment's English object names ever ends. So the
# default is the live answer (what main did), and the sentence goes to the documents only for a part named here. Add a part when its KB is in the bundle.
# "GPU Operator 가 사라졌어" left the list (#655 K-15, admin decision 11-19): the bundle's one GPU Operator article
# (KB 439984) is not about it, the five such sentences went to the vGPU 19 release notes p.43, and main answered
# with the GPU VMs -- the lookup is the answer until a fitting article is loaded.
_TALE_PART = re.compile(r"(?<![A-Za-z0-9])(?:vcls|v?tpm)(?![A-Za-z0-9])", re.I)
_TALE_PLACE = re.compile(r"[가-힣A-Za-z0-9]+\s*(?:에서는|에선|에서|안에서)(?=\s|$)"
                         r"|[가-힣A-Za-z0-9]+\s+(?:업그레이드|재부팅|재시작|패치|유지보수\s*모드)\s*(?:후|뒤|이후|하고\s*나서)")
# What the English word in front of a thing that is gone says about it (#526 admin QA P2-3): in "vCLS VM 이 없어졌어" the English
# word is a component's name and the KB for it is the answer; in "GPU VM 이 없어졌어", "Windows VM 이 사라졌어" it only says which
# of this environment's VMs, and the sentence asks whether it is still there -- the VM table's question. The same for the
# environment's own kinds of object ("vSAN 데이터스토어", "BGP 이웃", "DFW 규칙", "Critical 알람", "vSphere Client 메뉴").
_TALE_QUALIFIER = re.compile(r"(?<![a-z0-9])(?:gpu|windows|win\d*|linux|ubuntu|centos|rhel|vsan|dvs|vds|bgp|dfw|edge|tier|critical|warning"
                             r"|client|web|test|prod|db)(?![a-z0-9])", re.I)
_TALE_OBJECT_KIND = re.compile(r"호스트|(?<![a-z])hosts?(?![a-z])|데이터\s*스토어|datastore|클러스터|cluster|스냅샷|snapshot|포트\s*그룹|port\s*group"
                               r"|이웃|neighbou?rs?|피어|(?<![a-z])peers?(?![a-z])|세그먼트|segments?|규칙|(?<![가-힣])룰|(?<![a-z])rules?(?![a-z])"
                               r"|알람|알림|경고|alarms?|alerts?|메뉴|menus?|게이트웨이|gateways?|노드|(?<![a-z])nodes?(?![a-z])|업링크|uplinks?"
                               r"|스위치|switch(?:es)?|디스크|disks?|볼륨|volumes?|라이선스|licen[sc]es?", re.I)
# A product's own tail is the product too ("vCenter Server 에서 VM 이 사라졌어" went to KB 411266 while "vCenter 에서 VM 이 사라졌어"
# stayed the VM table; "NSX Manager 에서 …", "VCF Operations 에서 …", "SDDC Manager 에서 …" the same, #526 admin QA second pass).
_GENERIC_PRODUCT = re.compile(r"(?<![A-Za-z])(?:vms?|nsx|esxi?|vcenter|vsphere|vcf|vcsa|vmware|broadcom"
                              r"|server|manager|operations|appliance|sddc)(?![A-Za-z])", re.I)
_VERSION_RAISE = re.compile(r"(?:버전|version)(?:[^?.!\n]|(?<=\d)\.(?=\d)){0,14}?(?:올리(?:기|는|려|면)|올릴|올려야|높이(?:기|는|려)|내리(?:기|는|려)"
                            r"|낮추(?:기|는|려)|바꾸(?:기|는|려)|변경하(?:기|는|려))", re.I)
# NSX's own objects for the guard below: _ENV_OBJECT_KIND holds vCenter's kinds only.
_NSX_OBJECT_KIND = re.compile(r"(?<![a-z])edge\s*(?:노드|nodes?)|엣지\s*노드|transport\s*nodes?|전송\s*노드|트랜스포트\s*노드", re.I)
_END_OF_SUPPORT = re.compile(r"지원\s*종료|수명\s*종료|end[\s-]*of[\s-]*(?:general[\s-]*)?(?:support|life|software\s*support)"
                             r"|(?<![a-z0-9-])eo(?:l|gs)(?![a-z0-9-])", re.I)


# Named for what it decides (#764 K-16); it was asks_a_document_507, after the issue that added it.
def asks_gone_raise_or_end_of_support(request: str) -> bool:
    """A thing told as gone, a version to raise, or an end-of-support date -- sentences a document answers (#507)."""
    text = request or ""
    if (_TALE_LIVE.search(text) or _FACT_NOW.search(text) or _names_a_thing(text)
            or re.match(r"\s*(?:너|니|네|넌|당신)", text)):
        return False
    # "vm이" is a live word ("VM 이 몇 대"), but in "vCLS VM 이 없어졌어" it is only the subject's particle.
    if ((_TALE_GONE.search(text) or _TALE_WHY_GONE.search(text))
            and re.search(r"[A-Za-z]{3,}", _GENERIC_PRODUCT.sub("", text))):
        if re.search(r"(?<![A-Za-z0-9])[A-Za-z0-9]+-[A-Za-z0-9]", text):        # "ks-vro": a hyphenated token is a name here
            return False
        core = _TALE_PLACE.sub(" ", text)
        if not _TALE_PART.search(core):        # a name this list does not know: the live answer, as on main
            return False
        if _TALE_OBJECT_KIND.search(core) or not re.search(r"[A-Za-z]{3,}", _TALE_QUALIFIER.sub("", _GENERIC_PRODUCT.sub("", core))):
            return False
        return not names_live_rows(re.sub(r"(?<![a-z])vms?(?=\s*(?:이|은|을|들))", "", text, flags=re.I))
    # A kind of object this environment has ("ESXi 버전 올려야 하는 호스트", "지원 종료된 ESXi 호스트 있어?", "EoL 된 Edge 노드")
    # asks which of its rows, not how: the same guard as asks_unsupported_list (A's review of #405). Without it these went to
    # KB 343840 (esxcli patching) and KB 323246 (vGPU migration) with ★★☆~★★★ (#526 admin QA).
    if _ENV_OBJECT_KIND.search(text) or _NSX_OBJECT_KIND.search(text):
        return False
    return bool((_VERSION_RAISE.search(text) or _END_OF_SUPPORT.search(text)) and not names_live_rows(text))


# The part a "gone" sentence names, as the search hint its article is found by (#526 admin re-QA, R526-1). The sentence goes to the
# documents rightly, but every word of it ranks: "vCLS VM 이 호스트 재부팅 후 사라졌어" opened KB 369525 (a host TPM attestation alarm)
# ★★★, "ESXi 호스트에서 vCLS VM 이 사라졌어" a host-disconnect KB, "… 복구 방법" p.7412 Backup and Restore Hooks -- the host, the reboot
# and the restore outweighed the one word that says what is gone. Searched with the part's own words, as host_connection_hint does
# for a host's connection. Only vCLS and vTPM: the bundle has no "GPU Operator is gone" article to point at (R526-3).
_PART_HINT = ((re.compile(r"(?<![a-z0-9])vcls(?![a-z0-9])", re.I), "Missing vCLS VMs in Cluster"),
              (re.compile(r"(?<![a-z0-9])v?tpm(?![a-z0-9])", re.I), "virtual Trusted Platform Module vTPM"))


def tale_part_hint(request: str) -> str:
    """The search hint for the part a "gone" sentence names (vCLS, vTPM), or ""."""
    if not asks_gone_raise_or_end_of_support(request):
        return ""
    return next((hint for pattern, hint in _PART_HINT if pattern.search(request or "")), "")


# Turning EVC on or off (#530 F10, from #460 admin QA): "EVC 모드 설정 방법" opened KB 318962's Workaround -- the article
# about a failed vMotion, whose fix is to turn EVC off for a while -- because "설정" searches as configure, and its headings
# say "Configure EVC mode on the Cluster"; KB 324552 ("Enable EVC in vCenter Server ...") was not in the first five. The
# reverse too: "EVC 끄는 방법" opened KB 324552. Which way the sentence turns it is said in the documents' words. A
# question about EVC that turns nothing ("EVC 란?", "EVC 모드 확인") gets no hint.
_EVC = re.compile(r"(?<![a-z])evc(?![a-z])|enhanced\s+vmotion\s+compatibility", re.I)
_EVC_OFF = re.compile(r"끄|꺼|비활성|해제|해지|disabl|turn(?:ing)?\s+off|deactivat", re.I)
_EVC_ON = re.compile(r"켜|활성|설정|구성|적용|enabl|turn(?:ing)?\s+on|configur|activat", re.I)


def evc_hint(request: str) -> str:
    """The search hint for turning EVC on or off, or ""."""
    s = request or ""
    if not _EVC.search(s):
        return ""
    off = _EVC_OFF.search(re.sub(r"활성화", "", s)) or re.search(r"비활성", s)
    if off:
        return "disable Enhanced vMotion Compatibility EVC"
    return "Enable EVC" if _EVC_ON.search(s) else ""


# What an alert MEANS (#434, 159 journal 2026-11-10): "vmware vAPI Endpoint service 상태 경보는 무슨뜻이야?" went to
# Operations' alert table -- the "상태" in the alert's own name is a live word (rung 9), which beat "무슨 뜻" (rung 12),
# and then the roadmap's alerts topic sent the sentence to ops_query. No live word here but the ones that ask for a
# record or a moment: "상태" is left out of this list on purpose, it is the alert's name more often than a state ask.
_ALERT_MEANING = re.compile(r"(?:알람|알림|경고|경보|alarm|alert)[가-힣]{0,2}\s*(?:(?:은|는|이|가)\s*)?"
                            r"(?:무슨\s*(?:뜻|의미)|(?:뜻|의미)\s*(?:(?:이|가|는)\s*)?(?:뭐|뭔|무엇)|뭘\s*의미|무엇을\s*의미)", re.I)
_ALERT_MEANING_LIVE = re.compile(r"목록|현황|몇\s*(?:건|개)|이력|지난|최근|어제|오늘|보여|조회|\blist\b|history|count|지금|현재|있어\s*[?？]|있나|있는지|떠\s*있", re.I)


def alert_symptom(request: str) -> bool:
    """An alert told by its name and said to be showing ("TRUSTED_ROOTS 인증서 만료 alarm 이 떠") -- a document question.
    So is what an alert means, asked of an alert that is not one of this environment's objects (#434).

    Rung 5' of wants_kb, kept as a function of its own so that the gateway's pre_route reads the sentence with the
    same test (a protected import in backends.py, #393): two copies of this rule would drift. Name + alert word +
    a verb that says it is showing, and no word for a record or a state. Or an alert word + "무슨 뜻 / 의미가 뭐",
    no word for a record or a moment, and no object of this environment named ("esx08 상태 경보 무슨 뜻" is that
    host's alert, Operations')."""
    text = request or ""
    if _meaning_of_an_alert(text):
        return True
    return bool(_ALERT_NAME.search(text) and _ALERT_WORD.search(text)
                and _ALERT_SHOWS.search(text) and not _ALERT_RECORD.search(text))


_ALERT_WRAPPER = re.compile(r"상태|경보|알람|알림|경고|서비스")
# The English side of the wrapper: "VMware vAPI Endpoint Service Health 알람 뜻이 뭐야" ranked "Check Overall System Health"
# (VCF API manual) over the service's own article, because Health outweighed the one rare word, vAPI.
_ALERT_WRAPPER_EN = frozenset({"health", "status", "state", "alarm", "alarms", "alert", "alerts", "warning", "warnings",
                               "mean", "means", "meaning"})
# What makes an alert-meaning ask a DOCUMENT question: the subject is a vCenter service (vAPI Endpoint, vpxd, "… 서비스"),
# which Operations has no alert definition for. Operations' own alert names ("NTP Servers are not reachable", "분산 스위치
# 설정 오류", "Host IPMI system event log status") stay Operations': it has the definition and its recommendation
# (`_alert_fix_query`), and a sentence with no alert name of its own ("이 알림 무슨 뜻이야?", "Ops 에 뜬 경고 무슨 뜻이야")
# is about the table it just showed (admin QA of #436).
# Service NAMES only, not the word "service": "Ops 서비스 상태 알림", "Service is down 알림", "Cloud Proxy 서비스 알림",
# "서비스 계정 잠김 알림", "NSX 서비스 상태 경보", "Load Balancer 서비스 상태 알람" are Operations' or NSX's alerts, and with
# the bare word in the list the gateway sent them to vCenter's documents (p.5285 DFW IPFIX at ★★★ for the locked service
# account; admin re-QA of #436, 2026-11-10).
_VCENTER_SERVICE = re.compile(r"vapi|vpxd|vsphere[- ]?ui|vsphere[- ]?client|(?<![a-z])sts(?![a-z])|(?<![a-z])vmon(?![a-z])"
                              r"|(?<![a-z])vmware-[a-z]|vmafd|vmdir|rhttpproxy|envoy|(?<![a-z])eam(?![a-z])|esx agent manager"
                              r"|lookup ?service|content library|(?<![a-z])vlcm(?![a-z])|(?<![a-z])vmca(?![a-z])"
                              r"|trustmanagement|certificatemanagement|(?<![a-z])wcp(?![a-z])", re.I)



def _title_names(words, title):
    """Every word of the service the sentence names is in the title -- as words, or run together the way the
    title writes them ("vAPI" the sentence spells v + API)."""
    have = set(tokenize(title))
    if all(w in have for w in words):
        return True
    return "".join(words) in re.sub(r"[^a-z0-9]", "", title.lower())

def _meaning_of_an_alert(request: str) -> bool:
    """The #434 shape of alert_symptom: an alert word + "무슨 뜻", no record word, no object named, and a vCenter service
    as the subject (#436 QA)."""
    text = request or ""
    return bool(_ALERT_WORD.search(text) and _ALERT_MEANING.search(text) and not _ALERT_MEANING_LIVE.search(text)
                and _VCENTER_SERVICE.search(text) and not _names_a_thing(text))


def _summary_target(headline: str) -> str:
    """What a "… 요약해줘" chip names: the citation ("KB 318352", "VCF 9.1 문서 p.3228") when it identifies the page, the
    citation with the title when it does not. A manual without page numbers (vSphere 9.0 pages, #415) cites only "vSphere 9.0
    문서", and the chip "vSphere 9.0 문서 요약해줘" summarised whatever that phrase searched to (159, 11-10)."""
    if " · " not in (headline or ""):
        return ""
    ref, rest = headline.split(" · ", 1)
    if re.search(r"(?:^KB \d)|(?: p\.\d+$)", ref):
        return ref
    title = rest.split(" · ", 1)[0]
    # The chip has to fit the answer's cap, and the first words of the title still find the page -- most of the time: cut at 48,
    # "Enable Jumbo Frames on a vSphere Distributed Switch" lost "Switch" and the chip opened the Standard Switch page (#482 admin
    # QA, F5). 60 keeps the titles of the manual's neighbouring pages apart, the length `neighbour` already uses.
    return f"{ref} · {_clip_title(title, 60)}"


def wants_kb(request: str) -> bool:
    """Does this question want a document rather than live inventory?

    Deliberately narrow: true only when a document signal is present and a live
    signal is not. If "데이터스토어 여유 공간 보여줘" leaks to the documents, the
    customer gets generalities instead of their own numbers, and that is the
    worst way this feature can fail.

    Args:
        request: The user's sentence, in any language.

    Returns:
        True when the sentence asks how/why/procedure/error-code and carries no
        "what is in my environment right now" signal.
   
    The rungs, in the order they are tried. Each one returns, so **a rung cannot see what a rung
    above it would have decided** -- that is where every mistake in this function has come from:

        1  _KB_NUMBER / _PAGE_REF           -> 문서
        2  _LIVE_ALARM_WHERE (not _HOWTO)   -> live
        2' asks_nsx_alarm_cause (NSX + alarm + cause word, nothing else) -> live
        3  _ERROR_CODE / _LOG_FILE / _ERROR_PHRASE -> 문서
        4  _VSAN_POLICY & _POLICY_LIVE & !_POLICY_DOC -> live      (#184)
        5  _GUIDANCE / _HOWTO / _SYMPTOM    -> 문서
        5'- asks_a_document_tone_510 (무슨 영향 · 어디서 받 · 다운로드 위치 · 의미, & no rows / now / name / object kind) -> 문서  (#510)
        5'+ asks_how_when_trouble_530 (…하지 않을 때·다운된 경우 + 방법/어떻게, …지 않아도 되는 … 방법; no name / list) -> 문서  (#530)
        5' _ALERT_NAME & _ALERT_WORD & _ALERT_SHOWS & !_ALERT_RECORD -> 문서      (#393)
           _ALERT_WORD & _ALERT_MEANING & !_ALERT_MEANING_LIVE & no named object -> 문서  (#434)
        5'' _HOWTO_VERB / _TERM_WHAT / _tells_a_symptom (& !_TALE_LIVE, no named thing) -> 문서  (#394, #396)
        5''' asks_gone_raise_or_end_of_support (gone · version to raise · end of support, & no live word / name / now) -> 문서  (#507)
        5''''asks_best_practice_520 (모범 사례 · best practice, & not held up to this environment, no name) -> 문서  (#520)
        6  _CONCEPT / _PRODUCT_FACT          -> 문서
        7  _LIVE_FAULT                      -> live
        8  _LIVE_LOGIN_EVENTS               -> live                (#183)
        9  names_live_rows / _LIVE_WORDS    -> live
        10 _DOCUMENT_ONLY                   -> 문서
        11 _WEAK_LIVE_WORDS                 -> live
        12 _DOC_WORDS                       -> 문서
        13 (nothing matched)                -> live

    Rung 11 is above rung 12, so a bare "보여줘" beats a document word: 98 of the 103 words in
    _DOC_WORDS lose to it, and only 문서 (rung 10), 하는법 (rung 5, _HOWTO), 지원되/지원하 and best practice (rung 5'''',
    #520) survive.
    So "vCenter 인증서 교체 방법" is KB 322249 while "vCenter 인증서 교체 절차 보여줘" is "무엇의
    목록인지 알려 주세요" -- #204 item 3, with the ledger in tests/test_kb_ladder.py. Rung 5's _HOWTO
    is the only way past it and it is a closed eight-word list, so adding a word to _DOC_WORDS alone
    changes nothing for any sentence that also says 보여/조회.

    A state question (a state noun right before "어떻게 돼": "vCenter 버전이 어떻게 돼?") is read without that phrase
    from rung 5 down, so 어떻게 does not vote for the document (without_state_ask, #204 item 1).

    """
    text = (request or "").lower()
    if _KB_NUMBER.search(request or "") or _PAGE_REF.search(request or ""):
        return True
    # "Datastore is running out of disk space 알람이 어떤 데이터스토어에서 발생하지?": the alert name reads as
    # an error phrase, but where a live alarm is now is this environment's, not the article (A's L1 on #150).
    if _LIVE_ALARM_WHERE.search(request or "") and not any(w in re.sub(r"[^0-9a-z가-힣]+", "", text) for w in _HOWTO):
        return False
    # "NSX 알람 원인 알려줘": the alarm table with each alarm's cause, not the first article that says "alarm" (2026-11-15).
    if asks_nsx_alarm_cause(request):
        return False
    if (_ERROR_CODE.search(request or "") or _LOG_FILE.search(request or "")
            or _ERROR_PHRASE.search(request or "")):
        return True
    # "버전이 어떻게 돼?" asks what a setting is: read it without the "어떻게 돼" (rung 12's 어떻게, and rung 5's
    # _GUIDANCE "되나요" in "어떻게 되나요"). The rungs above this line read the sentence as typed.
    text = without_state_ask(text)
    packed = re.sub(r"[^0-9a-z가-힣]+", "", text)
    # A vSAN policy's feasibility is this cluster's (above): before the guidance and concept words,
    # which both claimed these sentences once the KB was loaded.
    if (_VSAN_POLICY.search(request or "") and _POLICY_LIVE.search(request or "")
            and not _POLICY_DOC.search(request or "")):
        return False
    # "...해야 해?", "...해도 돼?" ask for guidance; only a document has it,
    # even when the sentence also carries a live word ("도메인별로").
    if (any(word in packed for word in _GUIDANCE) or any(word in packed for word in _HOWTO)
            or any(word in packed for word in _SYMPTOM)):
        return True
    # Rung 5': "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" is an alert told by its name, not a request for the alarm list.
    if alert_symptom(request):
        return True
    # Rung 5'+: "VM 이 응답하지 않을 때 방법", "VM 을 끄지 않아도 되는 업그레이드 방법" -- a how-to, though "VM" is a live word (#530).
    if asks_how_when_trouble_530(request):
        return True
    # Rung 5'-: "라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?", "VCF 9.0 다운로드 어디서 받아?", "상태 LED 의미" (#510).
    if asks_a_document_tone_510(request):
        return True
    # Rung 5'': "...지우는 법", "CBT 가 뭐야?", "NTP 시간이 안 맞아" -- shapes of a document question (#394, #396).
    if _HOWTO_VERB.search(request or ""):
        return True
    if _TERM_WHAT.search(request or "") and not _names_a_thing(request):
        return True
    if _tells_a_symptom(request) and not _TALE_LIVE.search(request or "") and not _names_a_thing(request):
        return True
    # Rung 5''': "vCLS VM 이 없어졌어", "GPU Operator 버전 올리기", "EOS 4.22 지원 종료 언제야?" (#507).
    if asks_gone_raise_or_end_of_support(request):
        return True
    # Rung 5'''': "알림 정의 모범 사례 보여줘" -- a best practice, not this environment held up to one (#520).
    if asks_best_practice_520(request):
        return True
    # "너의 역할은?" asks the agent about itself (the instructions answer, no tool): not a concept question.
    if ((_CONCEPT.search(request or "") and not _names_a_thing(request) or _product_fact(request)
         or asks_unsupported_list(request) or asks_gpu_profile_kinds(request))
            and not re.match(r"\s*(?:너|니|네|넌|당신)", request or "")):
        return True
    # "NSX 에 오류 난 거 있어?" is a question about this environment now -- its alarms -- not a
    # document, even though "오류" is a document word below (A's review of #134/#146, 2026-10-30).
    if _LIVE_FAULT.search(request or ""):
        return False
    # "bxadm@sample.local 로그인 실패 이력", "계정 잠김 이벤트", "vCenter 인증 실패 로그": the
    # events vCenter recorded (vim_client login_failures, sweep F 2026-11-02), not the article on
    # lockouts -- "실패" and "잠김" below would have taken it. A how/why stays the document's.
    # A symptom told as it happened ("SSO 계정이 잠겼어", "로그인이 안 돼") with no word for a record stays the
    # document's: the events answer "잠김은 이벤트에 남지 않음" and end there, KB 326186 has the way out
    # (A's M1 on #165). "잠겼어 이력", "잠긴 계정 몇 건" are records.
    if (_LIVE_LOGIN_EVENTS.search(request or "") and not re.search(r"왜|원인|어떻게|방법|해결|조치|절차|해제|풀",
                                                                   request or "")
            and not (_LOGIN_SYMPTOM.search(request or "") and not _LOGIN_RECORD.search(request or ""))):
        return False
    if names_live_rows(request):
        return False
    if any((_starts_a_word(word, text) if word.isascii() else word in packed)
           for word in _DOCUMENT_ONLY):
        return True
    if any(word in packed for word in _WEAK_LIVE_WORDS if not word.isascii()):
        return False
    if any(word in text for word in _WEAK_LIVE_WORDS if word.isascii()):
        return False
    # Rung 12 only: 재배포 not at the end or before a how-to tail, and redeploy inside a name, are no document word (#637, see _REDEPLOY_NOT_ASKED).
    packed = _REDEPLOY_NOT_ASKED.sub("|", packed)
    if not redeploy_target(text):
        # Said of something else, neither word is a document word: the sentence falls where it fell on main (R637-G1).
        packed = packed.replace("재배포", "|")
        text = text.replace("redeploy", "|")
    if any(word in packed for word in _DOC_WORDS if not word.isascii()):
        return True
    text = _REDEPLOY_IN_A_NAME.sub("|", text)
    return any(_starts_a_word(word, text) for word in _DOC_WORDS if word.isascii())


def _starts_a_word(word: str, text: str) -> bool:
    """An English document word counts only where a word starts there: "show" carries "how", and every
    English list question ("show the VM list", "show segments") went to the documents (159, 12-01, after
    #874 let users ask in English). The end stays open so stems ("compatib", "troubleshoot…") still match, and a
    negating prefix is part of the word: "unsupported CPU", "incompatible host", "unresolved issues" are the
    documents' questions (#877 review P1)."""
    return re.search(r"(?<![a-z0-9])(?:un|in|im|non-?)?" + re.escape(word), text) is not None


# Lines that look like a log dump. The "Issue" section of a KB article is often
# half stack trace, and the answer a person wants is not in there.
_LOG_LINE = re.compile(
    r"(=>|com\.vmware\.|java\.|\bat [a-z]+\.[a-z]+\.|"
    r"^\s*[a-zA-Z_]+ = |threadName=|\.log[: ]|<null>)")


def is_log_dump(text: str) -> bool:
    """Is this passage mostly machine output rather than prose?

    Args:
        text: A section body.

    Returns:
        True when enough of its lines look like log or stack-trace output that
        quoting it back would not answer anything.
    """
    # Counting lines does not work. HTML extraction routinely puts a whole
    # stack trace on one line -- a 1,410-character log blob arrived as "one
    # line".
    body = text or ""
    if len(body) < 300:
        return False
    # A table of log files ("| /var/log/hostd.log | 호스트 관리 … |") is a
    # catalogue, not a dump: ".log |" hit the pattern ten times and the
    # ESXi section of the log-location note vanished (2026-10-19).
    body = "\n".join(line for line in body.split("\n") if not line.lstrip().startswith("|"))
    # "vpxd.log: The main vCenter Server log, …" is a catalogue entry, a
    # sentence about a log, not a line from one (KB 312194).
    hits = len(_LOG_LINE.findall(body)) - len(re.findall(r"\.log: [A-Z][a-z]", body))
    # One hit per 300 characters means the log has crowded out the prose. A
    # normal sentence naming one path (see /var/log/.../vpxd.log) does not trip
    # it.
    return hits >= 4 and hits >= len(body) / 300


def _chunk(text: str, size: int) -> List[str]:
    """Split a long passage on paragraph or sentence boundaries.

    Args:
        text: The section body.
        size: Rough maximum characters per piece.

    Returns:
        One or more pieces, each ending at a natural boundary where possible.
    """
    if len(text) <= size:
        return [text]
    # Line breaks survive the split. They are the list items, steps and
    # table rows of the page; joined with spaces, a numbered procedure
    # became one paragraph and the answer was unreadable.
    pieces, current = [], ""
    for line in text.split("\n"):
        # A table row stays whole: split at a sentence inside a cell, the
        # row's tail became a row of its own in the next chunk (Table 47,
        # 2026-10-07). A row that follows a header keeps the header with
        # it when they fit, so a chunk never ends on a header alone.
        parts = [line] if " | " in line else re.split(r"(?<=[.!?。])\s+", line)
        for part in parts:
            if not part.strip():
                continue
            if len(current) + len(part) > size and current.strip():
                pieces.append(current.strip())
                current = ""
            current += part + " "
        current = current.rstrip(" ") + "\n"
    if current.strip():
        pieces.append(current.strip())
    return pieces


# The head of a numbered step on its own line. A page that ends here keeps
# every sub-step with the step it belongs to.
_STEP_START = re.compile(r"(?<=\n)(?=\d{1,2}\.\s)")


# "<vcenter_fqdn>", "<Edge-IP-or-name>", "<path to the CSR file>": the manual
# writes what you fill in inside angle brackets. A markdown renderer reads
# that as an HTML tag and swallows it -- "https://<vcenter_fqdn>/ui" reached
# the reader as "https:///ui", and a line that was only a placeholder came
# out as a bullet holding a single full stop.
_PLACEHOLDER = re.compile(r"<(?![\s<])[^<>\n]{1,60}(?<![\s<])>")


def _mark_placeholders(line: str) -> str:
    """Put backticks around <...> so the reader sees what to fill in."""
    if "`" in line:                       # already marked up
        return line
    return _PLACEHOLDER.sub(lambda m: f"`{m.group(0)}`", line)


def _guard_placeholders(text: str) -> str:
    """_mark_placeholders over a whole passage, leaving fenced code alone.

    The manual pages get it at extraction; KB articles did not, and
    "/var/log/vmware/<Service Name>" reached the reader as
    "/var/log/vmware/" (KB 312194, 2026-10-19).
    """
    if "<" not in (text or ""):
        return text

    def fullwidth(match: "re.Match") -> str:
        # Backticks alone were not enough: the model drops them while
        # translating and the renderer then swallows the "tag" --
        # "https://<VCHostnameOrIPAddress>/vod" reached the screen as
        # "https:///vod". Full-width brackets survive both.
        return "\uff1c" + match.group(0)[1:-1] + "\uff1e"

    out, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append(line)
            continue
        # No backticks here: with two placeholders on one line the model
        # dropped one of the four and the renderer fused the rest into a
        # stray code span. The brackets alone are enough.
        if not fenced:
            line = _PLACEHOLDER.sub(fullwidth, line)
        out.append(line)
    return "\n".join(out)


def _opens_with_a_substep(text: str) -> bool:
    """Does this passage start in the middle of a step's sub-list?"""
    return bool(re.match(r"^\s*[a-z]\)\s", (text or "").lstrip()))


def _drop_lone_header(window: str) -> str:
    """A page must not end on a table header with no row under it (nor on
    the caption above that header): the next page carries both."""
    lines = window.split("\n")
    last = lines[-1] if lines else ""
    # A header is short and has no sentence in it; a long data row whose
    # header is carried from the page before is a page of its own.
    looks_like_header = len(last) < 120 or not re.search(r"[a-z]\. ", last)
    if " | " in last and looks_like_header and (len(lines) < 2 or " | " not in lines[-2]):
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and _TABLE_TITLE.match(lines[-1].strip()):
            lines.pop()
        # Never an empty page: a window that was nothing but that line
        # (a chunk opening on a long row, p.2931) went out blank.
        return "\n".join(lines).rstrip() or window
    return window


def _confidence(top: float, runner_up: float, min_score: float) -> Dict[str, Any]:
    """How surely the search picked the top page.

    high: clearly ahead of the runner-up document (and not near the
        threshold).
    medium: a second document scored almost the same -- the answer is on
        topic, but `related` names a page worth a look.
    low: barely over the threshold; the page may be off.
    Only "보통"/"낮음" are put on the headline; a high match says nothing.

    The lead is the signal, not the score: a short question ("호스트
    커미셔닝은 어떻게 해?") scores 34 against a threshold of 12 and still
    lands on the one right page; the ratio only says the question was
    short (2026-10-07).
    """
    if not top or not min_score:
        return {}
    ratio = top / float(min_score)
    lead = (top - runner_up) / top if top else 0.0
    if ratio >= 2.0 and lead >= 0.15:
        level, label = "high", "높음"
    elif ratio >= 1.5:
        level, label = "medium", "보통"
    else:
        level, label = "low", "낮음"
    return {"level": level, "label": label, "score": round(top, 1),
            "runner_up": round(runner_up, 1), "threshold": float(min_score)}


_MATCH_STARS = {"high": "★★★", "medium": "★★☆", "low": "★☆☆"}


# What the asker took a word back with: "IPSec VPN 검색하지 마", "hostd 말고". The ASCII
# words before it in the same clause are not the subject (159, 2026-10-26: the IPSec VPN
# page answered "hostd 상태 확인 방법 알려줘. IPSec VPN 검색하지 마"). "마운트" is not one.
_NEGATION = re.compile(r"지\s*(?:마(?:세요|라|요)?|말(?:고|아|라|것)?)(?![가-힣])|말고|빼고|제외")
# Trouble beyond _TROUBLE, and a request for a fix, for the subject check only: such a
# sentence is answered by the article written about that trouble, which need not repeat the
# word asked with (KB 417250 "tunnels ... will not come up" answers "TEP 사이 터널이 안 떠";
# KB 324194 answers "트랜스포트 노드가 Unknown ... 해결 방법" from its title). The check is for
# how-to and where questions only. Wide on purpose: a sentence read as trouble is left to the
# ranking as before.
_TROUBLE_MORE = re.compile(r"응답\s*(?:없|이\s*없|하지\s*않|안)|오류|에러|원인|죽었|죽어|다운|부족|느려|느림|가득|"
                           r"(?<![가-힣])안\s*[가-힣]|않(?:아|음|는)|못\s*[가-힣]|"
                           r"해결|조치|고쳐|고치|복구|"
                           r"\b(?:not\s+\w+|unresponsive|crash\w*|down|errors?|psod|fix\w*|resolv\w*|"
                           r"remed\w*|troubleshoot\w*)\b", re.I)
# Glossary phrases that name a THING, so that even a trouble question must find it said: the generic trouble and
# setting words ("오류 해결 설정") outvote one two-word subject in the ranking, and the floor above leaves trouble
# questions alone. A phrase goes in only after a sentence of that kind opened a page that never says it (#328:
# fault domain); the word the glossary adds for a Korean term ("설정" -> configure ... setup) does not belong.
_NAMED_SUBJECTS = ("fault domain",)
_PATH_WORDS = {"var", "etc", "usr", "opt", "tmp", "log", "logs", "scratch", "storage", "run"}
_CLAUSE_SPLIT = re.compile(r"[.!?;,\n]+")
# Four English words in a row: a pasted error message or a quoted title. The page that
# carries it is found by the sentence, not by one word of it, so the subject check stays off.
_PASTED_RUN = re.compile(r"[A-Za-z][\w.\-/]*(?:[ \t:,'\"()\[\]]+[A-Za-z][\w.\-/]*){3,}")


def without_negated(request: str) -> str:
    """The sentence with the words it takes back removed ("IPSec VPN 검색하지 마" -> "")."""
    if not _NEGATION.search(request or ""):
        return request or ""
    kept = []
    for clause in _CLAUSE_SPLIT.split(request):
        marks = list(_NEGATION.finditer(clause))
        kept.append(clause[marks[-1].end():] if marks else clause)
    return " ".join(kept)


def _names_any(rare: set, shown: set) -> bool:
    """Does the shown text say one of the subject words? Loose on purpose (a miss here is the
    safe side): plural ("BGP Neighbors" for "neighbor"), a shared stem for longer words
    ("expiry" / "expiration")."""
    def said(word: str) -> bool:
        if word in shown or singular(word) in shown:
            return True
        stem = word[:5] if len(word) >= 6 else ""
        return any(singular(t) == singular(word) or (stem and t.startswith(stem)) for t in shown)
    return any(said(word) for word in rare)


# An error code in the sentence: letters-and-digits joined by hyphens ending in digits
# ("ESX-ABC-9999", "VMW-1234"), a hex code ("0x80070005"), or the number after "오류 코드"/
# "error code". Not an object name: "esx08", "sc-nfs01", "esx09-datastore-bay8" end in a
# letter-digit run, not in a digit-only part after a hyphen.
# Upper case only: inventory names are lower case ("rainbow-sr01-ds-01" ends in digits too).
_CODE_TOKEN = re.compile(r"(?<![\w.])(?:[A-Z]{2,}(?:-[A-Z0-9]+)*-\d{3,}|0x[0-9A-Fa-f]{3,})(?![\w.-])")
_CODE_AFTER = re.compile(r"(?:오류|에러|error)\s*(?:코드|code)\s*[:#]?\s*(\d{3,})", re.I)


def error_codes(request: str) -> List[str]:
    """The error codes the sentence names, lowercased.

    "ESX-ABC-9999 오류 해결 방법" (A, 157 2026-10-26) opened KB 318642 on the words 오류 and
    해결 alone, and the model summarised that page as the fix for a code no document has. A
    code is the one subject a trouble question cannot do without, so _misses_subject checks
    it even where it leaves other trouble questions to the ranking."""
    text = without_negated(request or "")
    codes = [m.group(0).lower() for m in _CODE_TOKEN.finditer(text)]
    codes += [m.group(1) for m in _CODE_AFTER.finditer(text)]
    # The shapes wants_kb already calls a code ("ABC1234", "0x0000ABCD", Lenovo event ids);
    # not the "...Fault"/"...Exception" words, which are class names many pages share.
    codes += [m.group(1).lower() for m in _ERROR_CODE.finditer(text)
              if not m.group(1).endswith(("Fault", "Exception"))]
    # "ESX-ABC-9999" also yields "ABC-9999" from the second shape: keep the longest.
    seen: List[str] = []
    for code in codes:
        if code not in seen and not any(code != other and code in other for other in codes):
            seen.append(code)
    return seen


# Abbreviations the sentence writes and the documents spell out (see _misses_subject): the words a page has to say for the
# abbreviation to be said. Only the ones whose long form is the one thing the letters ever mean in these manuals.
# VDS only (#822 QA F2): the page's words are checked one by one, not as a phrase, so "vss" -> standard + switch opened a
# distributed-switch page ★★★ for "VSS 업링크 추가 방법"; "DVS" already found KB 324546 on main and its mapping opened a
# temporary-vCenter page for "DVS 포트 차단 해제 방법".
_SPELT_OUT = {"vds": ("distributed", "switch")}


def _spelt_terms(request: str) -> set:
    """The documents' spelling of an English term the sentence writes another way
    ("Right-sizing" -> rightsize, rightsizing), from KB_TERMS' ASCII keys only: the Korean
    keys ("상태" -> status) are question words every page says, not the subject."""
    lowered = (request or "").lower()
    out: set = set()
    for key, expansion in KB_TERMS.items():
        if key.isascii() and not key.isalpha() and key in lowered:
            out.update(t for t in expansion.split() if len(t) >= 4)
    return out


def subject_words(request: str) -> List[str]:
    """The sentence's own technical words (hostd, vpxa, qedentv, ipsec ...), as tokens.

    Korean words never count (tokenize drops them), nor two-letter words, nor what the
    sentence takes back. A word with a digit is an object's name ("esx08", "sc-nfs01"),
    which no document names: "esx08 vMotion 실패 해결 방법" is KB 376473's question all the
    same. A path's directories (/var/log) are not a subject. A pasted English run yields
    none: see _PASTED_RUN."""
    if _PASTED_RUN.search(request or ""):
        return []
    return [t for t in tokenize(without_negated(request))
            if len(t) >= 3 and t.isascii() and t.isalpha() and t not in _PATH_WORDS]


# Short on purpose: it rides on every 16K answer. A longer one that ended
# "then `next`" made Gemma drop the headline, 요약 and the end line (157,
# 2026-10-22) and cost long articles a page or two.
# "a blank line under it": a bold title right over the bold 근거 일치도 line ran into one line
# ("Restart management agents … Host Client: 근거 일치도: ★★☆ 보통", 157, 10-23).
NOTE_PASSAGES = " Each passage under its `title` in bold, a blank line under it; print all {n}, in order, the first too."
NOTE_PASSAGE = " Put the passage's `title` in bold above it, a blank line between."
# NOTE_PASSAGES as it reads in a note, for any count. Built from the sentence so a reworded
# note is still taken out when the page is retitled; a second literal would drift from it.
_NOTE_PASSAGES_RX = re.compile(re.escape(NOTE_PASSAGES).replace(re.escape("{n}"), r"\d+"))


def _without_core_mark(title: str) -> str:
    """A shown title without the " (핵심)" we add to it, so it compares with the page's own."""
    return re.sub(r"\s*\(핵심\)\s*$", "", title).strip()


def _title_stem(title: str) -> str:
    """A shown title without the "..." / "…" of a cut, so a cut title still matches its heading's start."""
    return re.sub(r"\.{2,}$|…$", "", title).rstrip()


def _match_line(confidence: Dict[str, Any]) -> str:
    """The match line shown under a document headline: "**근거 일치도: ★★★
    높음**". Stars so it is seen at a glance; the word so it is read right
    -- it rates the search's pick of the page, not the answer."""
    return f"**근거 일치도: {_MATCH_STARS.get(confidence.get('level'), '')} {confidence.get('label', '')}**"


def _opens_with_a_row(text: str) -> bool:
    """Does the passage start on a table row ("a | b | c")?"""
    first = (text or "").lstrip().split("\n", 1)[0]
    return " | " in first


def _table_header_before(text: str, offset: int) -> str:
    """The header row (with its "Table N:" caption when it sits right
    above) of the table a page was cut inside, from the text before the
    cut; empty when the cut is not inside a table."""
    before = text[:offset].rstrip("\n").split("\n")
    block = []
    while before and " | " in before[-1]:
        block.insert(0, before.pop())
    if not block:
        return ""
    header = block[0]
    while before and not before[-1].strip():
        before.pop()
    if before and _TABLE_TITLE.match(before[-1].strip()):
        return before[-1].strip() + "\n" + header
    return header


def _cut_at_boundary(text: str, room: int) -> str:
    """The first `room` characters of a passage, ending on a line or sentence.

    A cut in the middle of a sentence leaves "VCF 9.1 introduces" hanging
    on one page and "enhancements designed to" opening the next.

    Args:
        text: The passage.
        room: How many characters may stay.

    Returns:
        The passage cut at the last line break or sentence end inside
        `room` when one sits past its midpoint; otherwise at a word. Empty
        when the passage opens with a table row that does not fit in
        `room`: a row is never split, so the caller drops or defers it.
    """
    if len(text) <= room:
        return text
    cut = text[:room]
    # Best of all: stop just before a numbered step, so a step keeps its own
    # sub-steps. A page that began at "c) Click Save." and then jumped to
    # "4. To replace PI certificates" read as if the start had been lost.
    steps = [m.start() for m in _STEP_START.finditer(cut)]
    if steps and steps[-1] > room // 3:
        return cut[:steps[-1]].rstrip()
    # A sentence end -- but "8." at the head of a step is not one; cutting
    # there left the number on one page and the step on the next.
    ends = [m.start() for m in re.finditer(r"\.(?=\s)", cut)
            if not re.search(r"(?:^|\s)\d{1,2}$", cut[:m.start()])]
    at = max([cut.rfind("\n") - 1] + ends) if ends or "\n" in cut else -1
    if at > room // 3:
        return _no_dangling_step(_whole_code(_whole_rows(cut[:at + 1].rstrip(), text), text))
    return _no_dangling_step(_whole_code(_whole_rows(cut.rsplit(" ", 1)[0].rstrip(), text), text))


def _whole_code(cut: str, text: str) -> str:
    """Never end a page inside a <pre> block, nor in the middle of its line.

    The first screen of KB 345254 ended with "cd /vmfs" inside a closed
    fence: the cap fell in the middle of a four-line block and the fence
    made the stump look like the whole command (159, issue #30). A cut
    inside a block moves back to the block's start, so the block goes whole
    to the next page; when the passage OPENS with a block too long for the
    room, the cut stays inside it but on a line boundary. The cut remains a
    prefix of `text`: the next page resumes at its length. Works on both
    shapes the passage has: the raw one (CODE_LINE marks a <pre> line) and
    the laid-out one (``` fences), since the translate cap trims the latter.
    """
    if not cut or (CODE_LINE not in text and "```" not in text):
        return cut
    lines = text.split("\n")
    starts, flags, fenced, pos = [], [], False, 0
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1
        lead = line.lstrip()
        if lead.startswith("```"):
            fenced = not fenced
            flags.append(True)
        else:
            flags.append(fenced or lead.startswith(CODE_LINE))
    end = len(cut)
    i = bisect.bisect_right(starts, end) - 1              # the line the cut ends in
    line_end = starts[i] + len(lines[i])
    if flags[i] and end < line_end and text[end:line_end].strip():
        end = starts[i]                                   # not in the middle of a command line
    boundary = bisect.bisect_right(starts, end) - 1       # first line after the cut
    if end > starts[boundary]:
        boundary += 1
    prev = boundary - 1
    if 0 <= prev < len(lines) and boundary < len(lines) and flags[prev] and flags[boundary]:
        first = prev                                      # inside a block: back to where it starts
        while first > 0 and flags[first - 1]:
            first -= 1
        if first > 0:
            end = starts[first]
    return text[:end].rstrip()


def _rows_of_the_subject(window: str, text: str, request: str, room: int = 0) -> str:
    """Keep the table row of the thing asked about when the excerpt ends inside its table.

    "nsx 매니저 백업을 하려면 어떻게 해?" was answered with Table 1150 (File-Based Backup Jobs) cut after its
    first rows -- SDDC Manager, vCenter, vSphere Distributed Switch -- and the row that is about NSX Manager,
    the last one, never reached the page (#449). When the window ends on a row, the rows that follow in
    the same table whose first cell names a component the sentence names (and that no shown row names) are
    added, as far as a couple of short lines and no more than 120 characters over the room.
    """
    end_of_window = text.find(window[:60]) + len(window) if window else -1
    if end_of_window < len(window) or " | " not in window.rsplit("\n", 1)[-1]:
        return window
    if text[end_of_window:end_of_window + 1] != "\n":
        return window
    asked = components_named(request)
    if not asked:
        return window
    shown = {name for line in window.split("\n") if " | " in line
             for name in components_named(line.split(" | ")[0])}
    if asked & shown:
        return window
    extra = []
    for line in text[end_of_window + 1:].split("\n"):
        if " | " not in line:
            break
        if components_named(line.split(" | ")[0]) & asked and len(line) <= 240:
            extra.append(line)
        if len(extra) >= 2:
            break
    if not extra or (room and len(window) + sum(len(line) + 1 for line in extra) > room + 120):
        return window
    return window + "\n" + "\n".join(extra)


def _whole_rows(cut: str, text: str) -> str:
    """Never end a page inside a table row, or right after its header.

    A sentence end inside a cell ("... vSphere HA. | Workloads with ...")
    looked like a boundary, so the row was split over two pages and the
    table lost a column (Table 47, 2026-10-07). A cut inside a row moves
    back to the row's start; a header left alone at the end goes with it.
    """
    if " | " not in cut:
        return cut
    original = cut
    line_start = cut.rfind("\n") + 1
    line_end = text.find("\n", len(cut))
    whole_line = text[line_start:line_end if line_end >= 0 else len(text)]
    if " | " in whole_line and len(cut) < line_start + len(whole_line.rstrip()):
        if line_start == 0:
            # The passage OPENS with a row too long for the room: there is
            # nothing before it to keep. Say so with an empty cut; the
            # caller leaves the row for the next page. Cutting it here put
            # the row's first cells on one page and, on the next, the rest
            # under a two-column header made of those cells (2026-10-07).
            return ""
        cut = cut[:line_start].rstrip()
    # The last lines of the cut: a table block of one line is a header
    # with no rows under it.
    lines = cut.split("\n")
    block = 0
    while block < len(lines) and " | " in lines[-1 - block]:
        block += 1
    # A header is short and has no sentences in it. A lone DATA row (its
    # header carried from the chunk before) is a page of its own: taking
    # it away fell back to a cut inside the next row, and the page became
    # a "broken table" notice (Table 48, 2026-10-07).
    if block == 1 and (len(lines[-1]) < 120 or not re.search(r"[a-z]\. ", lines[-1])):
        cut = "\n".join(lines[:-1]).rstrip()
        if not cut:
            return ""                    # opens with a header whose rows do not fit
    # A page that would be (nearly) empty is worse than a split row: a
    # two-row table under a 120-character cap has nowhere else to cut.
    if len(cut) < max(60, len(original) // 4):
        return original
    return cut


_LONE_MARKER = re.compile(r"^[\s•\-*■▪]*(\d{1,2}\s*[.)]|[a-z]\s*[.)])[\s•\-*■▪]*$")


# 줄 **끝**에 남은 다음 단계의 표시: "... see Upgrade the vCenter Appliance b."
# PDF 가 다음 항목의 번호를 앞 줄 꼬리에 붙여 놓는다. 그대로 두면 b) 항목이
# 앞 문장의 일부처럼 읽히고, 정작 그 항목은 번호 없이 시작한다.
# 앞이 공백인 홑글자 또는 한두 자리 숫자만 본다 -- "version 8.0." 은 점 앞이
# 숫자라 걸리지 않는다.
_TRAILING_MARKER = re.compile(r"(?<=\S)\s+([a-z][.)])\s*$")


def _join_lone_markers(parts: List[str]) -> List[str]:
    """단계 표시를 제 본문에 붙인다.

    PDF 가 목록 번호를 제자리에 두지 않는 방식이 둘이다.

        번호만 한 줄로:      "1." / "In the VCF Business Services console..."
        앞 줄 꼬리에 붙여서: "... see Upgrade the vCenter Appliance b."

    둘 다 두면 한 항목은 번호 없이 시작하고 다른 항목은 앞 문장에 묻힌다.
    꼬리에 붙은 것을 떼어 낸 뒤, 번호만 남은 줄을 다음 줄에 붙인다.

    Args:
        parts: 한 문단을 줄로 쪼갠 것.

    Returns:
        번호가 제 본문 앞에 붙은 줄 목록. 뒤에 붙일 본문이 없으면 번호는
        그 자리에 그대로 둔다 -- 지우면 내용이 사라진다.
    """
    # 1) 꼬리에 붙은 표시를 제 줄로 떼어 낸다.
    split: List[str] = []
    for part in parts:
        tail = _TRAILING_MARKER.search(part)
        if tail:
            head = part[:tail.start()].rstrip()
            if head:
                split.append(head)
            split.append(tail.group(1).replace(" ", ""))
        else:
            split.append(part)

    # 2) 번호만 남은 줄을 다음 줄 앞에 붙인다.
    out: List[str] = []
    carry = ""
    for part in split:
        match = _LONE_MARKER.fullmatch(part.strip())
        if match and not carry:
            carry = match.group(1).replace(" ", "")
            continue
        if carry:
            stripped = part.strip()
            if stripped:
                part = (stripped
                        if re.match(r"^(?:\d{1,2}|[a-z])\s*[.)]\s", stripped)
                        else f"{carry} {stripped}")
            carry = ""
        out.append(part)
    if carry:
        out.append(carry)          # 붙일 곳이 없으면 그대로 둔다
    return out


def _no_dangling_step(text: str) -> str:
    """페이지가 단계 번호만 남기고 끝나지 않게 한다.

    낱말 경계로 자르다 보면 "... registered with the VCF Business Services 1."
    처럼 번호가 이쪽 페이지 끝에 남는다. 그러면 다음 페이지는 번호 없이
    본문부터 시작하고, 1번 단계가 통째로 사라진 것처럼 보인다(실제로
    "1. In the VCF Business Services console" 이 어느 페이지에도 안 나왔다).

    Args:
        text: 자른 결과.

    Returns:
        끝에 매달린 단계 번호를 뗀 결과.
    """
    # 표시만 남은 마지막 줄부터 뗀다. 하위 단계는 "- b." 처럼 제 줄에 서
    # 있어서, 글머리표를 함께 걷어내야 빈 "-" 가 남지 않는다.
    text = _TAIL_MARKER.sub("", text).rstrip()
    text = re.sub(r"(?:(?<=\s)|^)\d{1,2}\s*[.)]\s*$", "", text).rstrip()
    text = _BARE_BULLET.sub("", text).rstrip()
    return _no_dangling_reference(text)


# 번호나 글자 표시만 남은 마지막 줄("- b.", "- 3)"). `_LONE_MARKER` 와
# 이름이 겹치지 않게 한다 -- 겹쳐서 `_join_lone_markers` 가 죽었다.
_TAIL_MARKER = re.compile(r"(?:^|\n)[-*\s]*(?:\d{1,2}|[a-z])[.)][ \t]*$")

# 내용을 잃고 글머리표만 남은 마지막 줄.
_BARE_BULLET = re.compile(r"(?:^|\n)[-*][ \t]*$")

# 문장을 열기만 하고 끊긴 마지막 줄. 이 낱말들은 홀로 설 수 없다.
_OPENERS = ("for", "the", "to", "if", "when", "while", "after", "before",
            "in", "on", "at", "this", "these", "those", "you", "it", "a",
            "an", "and", "or", "but", "with", "from", "by", "as", "that",
            "note", "important", "caution")
_LONE_OPENER = re.compile(
    r"(?:^|\n)[-*\s]*(?:" + "|".join(_OPENERS) + r")[ \t]*$", re.I)

# 다른 문서를 가리키는 말만 남고 제목이 잘린 줄. "- See" 한 줄이 페이지
# 끝에 떠 있었다 -- 가리키는 대상이 없으니 아무 것도 알려주지 않는다.
_DANGLING_REF = re.compile(
    r"(?:^|\n)[-*\s]*(?:see also|see|refer to|for more information,? see)"
    r"[ \t]*$", re.I)


def _no_dangling_reference(text: str) -> str:
    """가리킬 대상을 잃은 "See" 한 줄을 뗀다.

    긴 참조 제목("See Managing ESX Hosts in VMware Cloud Foundation.")이
    쪽 경계에 걸리면 이쪽에는 "See" 만 남는다. 화면에는 뜻 없는 항목이
    하나 더 생기고, 제목은 다음 쪽 첫 줄로 밀려 문장처럼 읽힌다.

    Args:
        text: 자른 결과.

    Returns:
        끝에 매달린 참조 머리말을 뗀 결과.
    """
    text = _DANGLING_REF.sub("", text).rstrip()
    # "- For" 한 줄로 끝난 쪽이 있었다. 문장을 열기만 한 조각이라 아무
    # 것도 알려주지 않고, 이어지는 말은 다음 쪽 첫 줄에 있다.
    return _LONE_OPENER.sub("", text).rstrip()


def _units(text: str) -> List[Tuple[str, str]]:
    """Sentences of a passage, each with the separator that preceded it.

    Args:
        text: A section body, line breaks included.

    Returns:
        (sentence, separator) pairs in order; joining them gives the text
        back, line breaks where the page had them.
    """
    out: List[Tuple[str, str]] = []
    for index, line in enumerate(text.split("\n")):
        separator = "\n" if index else ""
        if " | " in line:
            # A table row is one unit however many sentences its cells
            # hold: split at "vSphere HA. | Workloads ..." the row lost its
            # last column on one page and opened the next (2026-10-07).
            if line.strip():
                out.append((line, separator))
            continue
        parts = re.split(r"((?<=[.!?。])\s+)", line)
        for at in range(0, len(parts), 2):
            piece = parts[at]
            if piece.strip():
                out.append((piece, separator))
            separator = parts[at + 1] if at + 1 < len(parts) else " "
    return out


# An inline step number: "1. Download", "2. Log in", not "9.1" or "1.0.".
# 단계 번호는 줄 머리나 낱말 사이에 홀로 서 있다. 낱말에 붙은 숫자까지
# 잡으면 본문이 망가진다 -- "such as sfo01. The name ..." 가 "sfo" 와
# "01. The name ..." 으로 쪼개져 없던 단계가 생겼다. 그래서 앞 글자가
# 낱말 문자면(o) 단계로 보지 않는다.
_STEP = re.compile(r"(?<![\w.])(\d{1,2})\.\s+(?=[A-Z가-힣(\"'])")
# A sub-step letter. Lists run past h -- "k) Click Next." is a sub-step of
# the same list -- so the whole alphabet counts. A letter in brackets
# ("(-g)", "(n)") is not one: the letter has to open the word.
_SUBSTEP = re.compile(r"(?:^|(?<=\s))([a-z])\)\s+(?=\S)")
# The same list written with numbers: "1) Validate connectivity. 2) Check
# the NTP server." Only where a step can begin -- the start of the line or
# right after a sentence -- because the manual is full of parentheticals
# that end in a digit: "(typically 2) Management", "(GMT+06:00) Astana".
_STEP_PAREN = re.compile(r"(?:^|(?<=[.!?:] ))(\d{1,2})\)\s+(?=[A-Z가-힣])")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?。])\s+(?=[A-Z가-힣\"(])")
# "#interface port-channel 13 Step 2: Set port-channel to trunk mode." -- the
# PDF prints the caption of the next step on the same line as the command of
# this one. Cut there so the prose does not end up inside the terminal block.
_STEP_CAPTION = re.compile(r"(?<=\S)\s+(?=Step\s+\d+\s*:)")


# The manual captions its tables. What follows is the header row, one cell
# per printed line, which came out as a column of one-word bullets:
# "- Table 1070:  - Task  - From the UI  - From the CLI".
_TABLE_CAPTION = re.compile(r"^Table\s+\d+\s*:?\s*$", re.I)


def _fold_table_rows(lines: List[str]) -> List[str]:
    """Put the cells that follow a table caption back on one line.

    Args:
        lines: The passage's lines.

    Returns:
        The same lines with each caption's cells joined by " | ".
    """
    out: List[str] = []
    at = 0
    while at < len(lines):
        line = lines[at]
        if not _TABLE_CAPTION.match(line.strip()):
            out.append(line)
            at += 1
            continue
        cells = []
        at += 1
        while at < len(lines):
            cell = lines[at].strip()
            # A cell is short and does not end a sentence; anything else is
            # the prose after the table.
            if not cell or len(cell) > 40 or re.search(r"[.!?]$", cell):
                break
            cells.append(cell)
            at += 1
        out.append(line.strip() + (" " + " | ".join(cells) if cells else ""))
    return out


# The programs people actually type in these manuals. Kept as a list so the
# line test and the "several commands on one line" split stay in step.
_COMMAND_WORDS = (
    "python", "python3", "pip", "pip3", "systemctl", "service", "journalctl",
    "hostnamectl", "timedatectl", "localectl", "systemd-analyze",
    "tdnf", "yum", "dnf", "apt", "apt-get", "rpm", "reboot", "shutdown",
    "curl", "wget", "ssh", "scp", "sftp", "rsync", "telnet", "nc", "ping",
    "traceroute", "nslookup", "dig", "netstat", "ss", "ip", "ifconfig",
    "tcpdump", "esxcli", "esxcfg-vmknic", "vim-cmd", "vdf", "vmkfstools",
    "df", "du", "ls", "cd", "cat", "less", "tail", "head", "grep", "sed",
    "awk", "sort", "uniq", "wc", "diff", "find", "chmod", "chown", "mkdir",
    "rmdir", "rm", "mv", "cp", "ln", "touch", "tar", "gzip", "gunzip",
    "unzip", "mount", "umount", "lsof", "ps", "kill", "top", "free",
    "uptime", "date", "echo", "openssl", "keytool", "crontab", "docker",
    "kubectl", "govc", "pwsh", "psql", "su", "sudo", "passwd", "useradd",
    "usermod", "chage", "vecs-cli", "dir-cli", "certool", "lsdoctor",
    "sso-config", "cmsso-util", "service-control", "vdcrepadmin",
    "vami_config_net", "dcli", "jq",
    "mkfs", "mkfs.ext4", "mkfs.xfs", "mkswap", "parted", "fdisk", "sgdisk",
    "blkid", "lsblk", "vgcreate", "lvcreate", "lvextend", "resize2fs",
    "mdadm", "swapon", "sysctl", "iptables", "firewall-cmd", "nft",
    "htpasswd", "httpd", "apachectl", "a2enmod", "nginx", "semanage",
    "setsebool", "update-ca-trust", "chronyd", "ntpd", "ntpq", "chronyc",
    "useradd", "groupadd", "visudo", "sshd", "scp",
)
# How much of the response cap a page may be filled to when reading on into
# the next section. A passage that is long by itself still uses the whole
# cap; this only governs the extra text we volunteer.
FILL_SHARE = 0.85
# A caution in a KB passage, said again when the passage itself is left off the page.
# The Korean sidecar says the same in Korean ("…사용하지 마세요:", "경고:", "참고:"): its warnings
# reach the opening page too (showcase F2 Q3, KB 320280, 10-23).
_WARNING_WORDS = re.compile(r"\b(?:Do not|Don't|NOTE|Note:|WARNING|Warning|Caution|CAUTION|Important)\b"
                            r"|하지\s*마세요|(?:경고|주의|참고|중요)\s*:")
_WARNING_SAID = 360


def _warning_said(shaped: str) -> str:
    """The warnings of a section in its own words, each with what it is conditional on: a sentence that
    ends in ":" carries its list ("Do not use the services.sh restart command ... On ESXi hosts: running
    vSAN, ..."), or it would read as an unconditional ban (QA M1 on 456f4bf). Code lines are left
    out. The first warning keeps its condition by whole items; a later one comes only with some of
    its content ("NOTE: ... may: cause temporary disruptions …"), else not at all."""
    lines, code = [], False
    for raw in (shaped or "").splitlines():
        if raw.strip().startswith("```"):
            code = not code
            continue
        line = re.sub(r"^[-*]\s+", "", raw.strip()).strip("*").strip()
        if line and not code:
            lines.append(line)
    found: List[Tuple[str, List[str]]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not _WARNING_WORDS.search(line) or re.fullmatch(r"(?i)(warning|note|caution|important|경고|주의|참고|중요)\s*:?", line):
            continue
        items: List[str] = []
        if line.endswith(":"):
            while i < len(lines) and not _WARNING_WORDS.search(lines[i]) and len(items) < 4:
                item = re.sub(r"^(?:If you are |If )", "", lines[i])
                item = re.split(r"\s+(?:Only|Then|then)\s", item)[0].rstrip(".")
                item = re.sub(r"\s+(?:is in use|is configured in the environment)$", "", item)
                items.append(item)
                i += 1
            if not items:
                continue
        found.append((line, items))
    said = ""
    for n, (line, items) in enumerate(found):
        room = _WARNING_SAID - (len(said) + 3 if said else 0)
        if n == 0:
            keep = list(items)
            while keep and len(f"{line} {', '.join(keep)}") > room:
                keep.pop()
            if items and not keep:
                return ""                         # a ban without its condition misleads
            part = f"{line} {', '.join(keep)}".strip()
        else:
            tail = ", ".join(items)
            part = f"{line} {tail}".strip()
            if len(part) > room:
                cut = tail[:max(0, room - len(line) - 2)].rsplit(" ", 1)[0].rstrip(",")
                if items and len(cut) < 20:
                    continue                      # its content would not fit: leave it out
                part = f"{line} {cut}…"
        if len(part) <= room:
            said = f"{said} / {part}" if said else part
    return said


def _manual_name(ref: str) -> str:
    """The manual a reference cites: "VCF 9.1 문서 p.4241" and "VCF 9.1 문서" are "VCF 9.1 문서"; an article ("KB 391932") is none."""
    name = _PAGE_REF.sub("", ref or "").strip()
    return "" if not name or name.upper().startswith("KB ") else name


def _clip_title(title: str, limit: int) -> str:
    """제목을 낱말 경계에서 자르고, 잘렸으면 "…" 를 붙인다.

    글자 수로 그냥 자르면 "If STS cert has already e" 처럼 낱말 가운데서
    끊긴다. 화면에서는 글자가 깨진 것처럼 보인다.

    Args:
        title: 문서 제목.
        limit: 최대 글자 수("…" 포함).

    Returns:
        limit 이하의 제목.
    """
    title = (title or "").strip()
    if len(title) <= limit:
        return title
    cut = title[:limit - 1].rstrip()
    # 낱말 경계가 너무 앞이면(한 낱말이 통째로 긴 경우) 그냥 자른다.
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space].rstrip()
    return cut.rstrip(" ,;:-·") + "…"


# A command line: a prompt, or a line that starts with one of those, or an
# absolute path being run. Kept narrow -- prose that merely mentions a
# command ("run the mkdir -p command") does not start with it.
_COMMAND = re.compile(
    r"^\s*[#$]\s*\w"
    r"|^\s*(?:sudo\s+)?(?:" + "|".join(re.escape(word) for word in _COMMAND_WORDS)
    + r"|vicfg-\w+|esxcfg-\w+|Get-\w+|Set-\w+|New-\w+|Add-\w+|Update-\w+"
    r"|Remove-\w+|Connect-\w+|Start-\w+|Stop-\w+)[\s-]"
    r"|^\s*/(?:usr|opt|etc|var|bin|tmp)/\S+\s"
    # A firewall file the reader edits by hand: "-A INPUT -p tcp ...",
    # "*filter", ":INPUT DROP [0:0]", "COMMIT".
    r"|^\s*-[AIDP]\s+\w|^\s*\*(?:filter|nat|mangle)\b"
    r"|^\s*:(?:INPUT|OUTPUT|FORWARD)\s|^\s*COMMIT\s*$")
_COMMAND_WORD = re.compile(
    r"^(?:" + "|".join(re.escape(word) for word in _COMMAND_WORDS)
    + r"|vicfg-\w+|esxcfg-\w+|Get-\w+|Set-\w+|New-\w+|Add-\w+|Update-\w+"
    r"|Remove-\w+|Connect-\w+|Start-\w+|Stop-\w+)$")


def _split_commands(line: str) -> List[str]:
    """One printed line, several commands -- give each its own line.

    The manual runs them together: "systemctl restart systemd-networkd
    systemctl restart systemd-resolved", "tdnf install httpd tar jq
    --assumeyes tdnf update --assumeyes reboot". A word only starts a new
    command when it carries a prompt, repeats the command this line began
    with, or follows a flag -- otherwise "tar" and "jq" in an install list
    would each start one.

    Args:
        line: A line already known to be a command.

    Returns:
        The commands, in order.
    """
    tokens = line.split()
    if not tokens:
        return []
    commands, current = [], [tokens[0]]
    for index, token in enumerate(tokens[1:], start=1):
        before = tokens[index - 1]
        head = current[0].lstrip("#$").strip() if current else ""
        # A path among the next two words: "chown apache /etc/httpd/conf/
        # .htpasswd" is its own command even though "Username" came before.
        near = any(later.startswith("/")
                   for later in tokens[index + 1:index + 3])
        starts = (token.startswith(("#", "$")) and len(token) > 1
                  # The same program again: "systemctl restart a systemctl
                  # restart b", "dir-cli group list ... dir-cli group ...".
                  or token == head and len(head) >= 2
                  # After a flag or a path the command is finished: "mkdir
                  # -p /var/www/html mkfs.ext4 /dev/sdb ... mount -a".
                  or bool(_COMMAND_WORD.match(token))
                  and (before.startswith(("-", "/")) or near))
        # A bare prompt is not a command of its own: "# cp -p a b" is one
        # line, not "#" and "cp -p a b" (KB 324268, 2026-10-06).
        bare_prompt = len(current) == 1 and current[0] in ("#", "$")
        if starts and current and not bare_prompt:
            commands.append(" ".join(current))
            current = []
        current.append(token)
    if current:
        commands.append(" ".join(current))
    return commands


# The PDF prints the sentence that follows a command on the same line:
# "esxcli vsan cluster get Make a note of the Sub-Cluster Member Count".
# A capitalised word followed by a lowercase one opens that sentence.
_PROSE_TAIL = re.compile(r"(?<=\S)\s+(?=[A-Z][a-z]+\s+[a-z])")
# Words a shell command does not contain but an English sentence does. A
# line that starts with "service" or "ls" is prose when it reads like prose.
_PROSE_WORDS = re.compile(
    r"\b(?:the|is|are|was|were|should|would|could|that|which|this|these|"
    r"of|for|with|from|into|about|because|when|while|after|before)\b")


def _cut_prose_tail(line: str):
    """Split a command line into the command and the sentence stuck to it.

    Args:
        line: One printed line that begins with a command.

    Returns:
        (command, prose) -- prose is "" when the whole line is the command.
    """
    parts = _PROSE_TAIL.split(line, 1)
    if len(parts) != 2:
        return line, ""
    # "htpasswd -c /etc/httpd/conf/.htpasswd Username chown apache /etc/..."
    # -- what follows is more commands, not a sentence. A path gives it away.
    if any(word.startswith("/") or "/etc/" in word or "/usr/" in word
           for word in parts[1].split()):
        return line, ""
    return parts[0], parts[1]


_HANGUL = re.compile(r"[가-힣]")


def _is_command(line: str) -> bool:
    """Is this line something the reader would type into a shell?

    Args:
        line: One printed line, already stripped of its bullet.

    Returns:
        True for a prompt, a program people run with its arguments, or an
        absolute path being run. A line that opens with a command word but
        reads like a sentence ("service mesh appliances should be upgraded")
        is prose.
    """
    line = line or ""
    if not _COMMAND.match(line):
        return False
    # 한글이 섞인 줄은 셸에 입력하는 명령이 아니다. 한국어 사이드카에서
    # "vmkfstools 로 VMDK 를 복제합니다" 같은 설명 문장이 명령으로 잡혀
    # 코드블록에 갇혔다.
    if _HANGUL.search(line):
        return False
    head = _cut_prose_tail(line)[0]
    if head.startswith(("#", "$")):
        return True
    # What you fill in often reads like prose ("<path to the CSR file>"); it
    # is an argument, not a sentence.
    bare = _PLACEHOLDER.sub("<>", head).lower()
    # "docker Deploy the Telegraf plugin": the word alone is not a command.
    return len(head.split()) > 1 and not _PROSE_WORDS.search(bare)


# Program code, as opposed to a shell command: Python mostly (the vSAN API
# samples), with enough of JavaScript/PowerShell to catch their listings.
_CODE_STRONG = re.compile(
    r"(?:^|\s)(?:def|class|import|return|elif|except|lambda|yield)\s"
    r"|\bprint\s*\(|\bprint\s+['\"]|\bself\.|\bsys\.exit\(|==|!=|\bNone\b|\bTrue\b|\bFalse\b"
    r"|\)\s*:\s*(?:$|\s)|\bfor\s+\w+\s+in\s+.+:|\bif\s+.+:\s*(?:$|\s)"
    r"|\.append\(|\.split\(|\.strip\(|%\s*\(|\$\w+\s*=\s*|\bfunction\s*\(")
_CODE_WEAK = re.compile(r"\w+\s*=\s*[\w\[\(\'\"]|\w+\(\w*|\[\s*\]|\{\s*\}|\w+\.\w+\(")


def _is_code(line: str) -> bool:
    """Is this line a program listing rather than prose or a command?

    Two strong signals (a keyword, print(, self., ==, a trailing colon
    after a condition) or one strong and two weak ones (assignments,
    calls). Prose with one "=" in it does not qualify, nor anything with
    Hangul in it.
    """
    text = (line or "").strip()
    if not text or _HANGUL.search(text) or len(text) < 12:
        return False
    strong = len(_CODE_STRONG.findall(text))
    weak = len(_CODE_WEAK.findall(text))
    return strong >= 2 or (strong >= 1 and weak >= 2) \
        or (weak >= 3 and not _PROSE_MARK.search(text))


_STATEMENT_START = re.compile(
    r"\s+(?=(?:def |class |if |elif |else:|for |while |with |try:|except\b|"
    r"return\b|print\(|print ['\"]|sys\.exit\(|import |from \w+ import|raise |"
    r"[A-Za-z_][\w\.]*\s*=\s|[A-Za-z_][\w\.]*\()(?!=))")


def _split_statements(line: str) -> List[str]:
    """One flattened listing, one statement per line.

    Breaks before a keyword or an assignment that follows the end of
    something (a ")", "]", ":" or a name) -- where the PDF dropped the line
    break -- but never inside a string or inside brackets, so a "for" in
    a list comprehension or a "with" in a message stays put. Indentation
    is gone for good.
    """
    text = " ".join((line or "").split())
    cuts: List[int] = []
    for found in _STATEMENT_START.finditer(text):
        at = found.start()
        if at == 0 or text[at - 1] not in ")]:" and not text[at - 1].isalnum() \
                and text[at - 1] != "_":
            continue
        # A bare call ("vsanapiutils.WaitForTasks(") starts a statement only
        # after a ")" -- after a name it is that name's argument list.
        if re.match(r"[A-Za-z_][\w\.]*\(", text[found.end():]) \
                and not re.match(r"(?:print|sys\.exit)\(", text[found.end():]) \
                and text[at - 1] != ")":
            continue
        before = text[:at]
        if before.count('"') % 2 or before.count("'") % 2:
            continue
        if before.count("(") != before.count(")") or before.count("[") != before.count("]"):
            continue
        cuts.append((at, found.end()))
    parts: List[str] = []
    last = 0
    for at, end in cuts:
        parts.append(text[last:at].strip())
        last = end
    parts.append(text[last:].strip())
    return [p for p in parts if p]


_PROSE_MARK = re.compile(r"\b(?:the|and|you|your|that|this|is|are|must|should|can|"
                         r"will|which|when|each|any|all|from the|to the|of the)\b")


def _is_codeish(text: str) -> bool:
    """Could this short line be code, given that its neighbour is?
    `totalTasks = []`, `for cluster in clusterRefs:`, `context = None`."""
    text = (text or "").strip()
    if not text or _HANGUL.search(text):
        return False
    if _CODE_STRONG.search(text):
        return not (_PROSE_MARK.search(text) and len(text.split()) >= 8)
    return bool(_CODE_WEAK.search(text)) and not _PROSE_MARK.search(text)


def _code_by_contagion(lines: List[str]) -> List[str]:
    """A code-looking line next to a code block joins it.

    The listing comes out of the PDF one statement per line in places;
    one statement alone has too few signals to be called code on its own,
    but beside a block of it the doubt is gone. Spreads until stable.
    """
    def body_of(line: str) -> str:
        if line[:2] in ("- ", "¶ ", "§ "):
            return line[2:]
        return line[4:] if line.startswith("  - ") else ""

    out = list(lines)
    # Two code-looking lines in a row are a listing even with no block
    # beside them ("context = None" / "if sys.version_info[:3] > (2,7,8):").
    i = 0
    while i < len(out):
        if out[i].startswith("$CMD$ ") or not _is_codeish(body_of(out[i])):
            i += 1
            continue
        j = i
        while j < len(out) and not out[j].startswith("$CMD$ ") \
                and _is_codeish(body_of(out[j])):
            j += 1
        if j - i >= 2:
            for k in range(i, j):
                out[k] = "$CMD$ " + body_of(out[k])
        i = max(j, i + 1)
    changed = True
    while changed:
        changed = False
        for i, line in enumerate(out):
            if line.startswith(("$CMD$ ", "$ROW$ ", "```")):
                continue
            body = body_of(line)
            if not body or not _is_codeish(body):
                continue
            prev_code = i > 0 and out[i - 1].startswith("$CMD$ ")
            next_code = i + 1 < len(out) and out[i + 1].startswith("$CMD$ ")
            if prev_code or next_code:
                out[i] = "$CMD$ " + body
                changed = True
    # Every code line gets the statement split, contagion or not.
    final: List[str] = []
    for line in out:
        if line.startswith("$CMD$ "):
            final.extend("$CMD$ " + piece for piece in _split_statements(line[6:]))
        else:
            final.append(line)
    return final


def _split_off_command(part: str):
    """Cut "run this command: openssl s_client ..." after the colon.

    The article prints the sentence and the command it introduces on one
    line, which left the command inside a prose bullet.

    Args:
        part: One shaped line.

    Returns:
        (prose, command) when the tail after a colon is a command, else None.
    """
    at = 0
    while True:
        found = part.find(": ", at)
        if found < 0:
            return None
        tail = part[found + 2:].strip()
        if _is_command(tail):
            return part[:found + 1].strip(), tail
        at = found + 2


# ---- 16K 화면용 다듬기 -------------------------------------------------
# shape_excerpt 는 줄마다 "- " 를 단다. 4K 모델은 그래야 한 줄씩 옮겨 적었다.
# 16K 창에서는 그 평평한 목록이 읽기 힘들다는 피드백(2026-10-02): "주의:" 가
# 한 줄, 그 내용이 다음 줄, 입력 항목 여섯 개가 문장들과 같은 깊이에 섞였다.
# NSX_KB_SHAPE=rich 면 세 가지만 손본다. 내용은 한 글자도 바꾸지 않는다.
#   1. "- Note:" / "- CAUTION:" 뒤에 붙은 줄을 한 줄로 합치고 라벨을 굵게.
#   2. 라벨 끝에 붙은 "CAUTION:" 을 떼어 제 줄로.
#   3. ":" 로 끝나는 줄 아래의 짧은 항목들(vCenter FQDN, SSO user name)을
#      두 칸 들여 하위 항목으로.
_NOTE_WORDS = r"(?:Note|Notes|Important|Caution|CAUTION|Warning|WARNING|Tip|참고|주의|경고|중요)"
_NOTE_HEAD = re.compile(rf"^- (?P<label>{_NOTE_WORDS}\s*:)\s*$")
_NOTE_INLINE = re.compile(rf"^- (?P<label>{_NOTE_WORDS}\s*:)\s+(?P<rest>\S.*)$")
_GLUED_NOTE = re.compile(rf"^(- .+?\S)\s+({_NOTE_WORDS}\s*:)$")


def _is_label(text: str) -> bool:
    """A field name or option name, not a sentence: short, no full stop."""
    text = text.strip()
    if not text or len(text) > 60 or len(text.split()) > 7:
        return False
    if text.endswith((".", "。", ":", "?", "!", "다")):
        return False
    if re.match(r"^(\d{1,2}|[a-z])[.)]\s", text):
        return False
    return True


def enrich_lines(text: str) -> str:
    """Make a flat "- " list readable without changing a word.

    Args:
        text: The excerpt as shape_excerpt laid it out.

    Returns:
        The same lines, with note labels merged and bolded and field
        names nested under the line that introduces them.
    """
    unglued: List[str] = []
    for line in (text or "").split("\n"):
        glued = _GLUED_NOTE.match(line)
        if glued:
            unglued.extend([glued.group(1), "- " + glued.group(2)])
        else:
            unglued.append(line)
    merged: List[str] = []
    i = 0
    while i < len(unglued):
        line = unglued[i]
        head = _NOTE_HEAD.match(line)
        if head:
            # The text may sit on the next line, or (prose layout) after a
            # blank line as a paragraph. Either way it joins the label.
            j = i + 1
            while j < len(unglued) and not unglued[j].strip():
                j += 1
            if j < len(unglued) and not unglued[j].startswith(("```", "|", "  -")) \
                    and not re.match(r"^\d{1,2}\.\s", unglued[j]):
                label = " ".join(head.group("label").split())
                text = unglued[j][2:] if unglued[j].startswith("- ") else unglued[j]
                merged.append(f"- **{label}** {text.strip()}")
                i = j + 1
                while i < len(unglued) and not unglued[i].strip():
                    i += 1
                continue
        inline = _NOTE_INLINE.match(line)
        if inline:
            label = " ".join(inline.group("label").split())
            merged.append(f"- **{label}** {inline.group('rest').strip()}")
            i += 1
            continue
        merged.append(line)
        i += 1
    out: List[str] = []
    nesting = False
    for line in merged:
        if nesting:
            if line.startswith("- ") and (line.startswith("- **")
                                          or _is_label(line[2:])):
                out.append("  " + line)
                continue
            nesting = False
        out.append(line)
        if (line.startswith("- ") and not line.startswith("- **")
                and line.rstrip().endswith(":")):
            nesting = True
    return "\n".join(out)


# A figure caption on a line of its own ("Figure 475: VCF Management Services Tile in VCF
# Health"): the manuals are text taken from the PDF, so the picture is not there and the bare
# caption read like a broken line (157, 2026-10-26). It says what the figure is and where the
# original page is instead.
_FIGURE_LINE = re.compile(r"^(\s*(?:[-*\u2022]\s+)?)Figure\s+\d+\s*[:.]\s*(.+?)\s*$", re.M)


def figure_notes(text: str, page: str = "") -> str:
    """Caption lines of a manual passage as "(그림: <caption> — p.N)"."""
    if "Figure" not in (text or ""):
        return text
    where = f" — p.{page}" if page else ""

    def note(match: "re.Match") -> str:
        caption = match.group(2).rstrip(". ")
        # The PDF repeats the caption as the image's text: "Structure of … diagnostics
        # Structure of … diagnostics" once the wrapped lines are joined (p.5341).
        words = caption.split()
        half = len(words) // 2
        repeated = bool(half and len(words) % 2 == 0 and words[:half] == words[half:])
        if repeated:
            caption = " ".join(words[:half])
        # A caption the PDF extraction ran into the next sentence ("Zonal datastore A zonal
        # datastore is local to …") cannot be told apart from it: left as written.
        if not repeated and (len(caption) > 90 or "." in match.group(2)):
            return match.group(0)
        return f"{match.group(1)}(그림: {caption}{where})"

    noted = _FIGURE_LINE.sub(note, text)
    # ... or as a line of its own right under the caption.
    return re.sub(r"^(\s*(?:[-*\u2022]\s+)?\(그림: (.+?)(?: — p\.\d+)?\))\n\s*\2\s*$", r"\1", noted, flags=re.M)


# NSX_KB_READABLE=on (admin, 2026-10-26 23:20): the first page of KB 344682 is nine bullets in one
# block. Line breaks and emoji only -- not a word changes: a blank line between top-level items
# (a sub-item stays under its parent, a code fence is left alone) and a mark before a note label.
# One emoji per role (admin, 10-26 23:37): 🚨 중요, ⚠️ 주의/경고, 💡 참고. A document reference at the end
# of a step is a 참고 too, so it takes the same mark and the same bold label (admin, 10-26 23:50: two
# emoji for one label read as two kinds of note).
_READABLE_MARK = (
    (re.compile(r"^(- )\*\*(?:중요|Important)\s*:\*\*"), "🚨"),
    (re.compile(r"^(- )\*\*(?:주의|경고|Caution|CAUTION|Warning|WARNING)\s*:\*\*"), "⚠️"),
    (re.compile(r"^(- )\*\*(?:참고|Note|Notes|Tip)\s*:\*\*"), "💡"),
)
# "… 확인합니다. 참고: ESXi hosts do not respond and is grayed out (https://…/345273)": the reference
# at the end of a step moves to its own line under the step, as written, as "💡 **참고:** …".
_READABLE_REF = re.compile(r"^(- .*?\S)\s+((?:참고|See|Refer to|Reference)\s*:)\s*([^()]*?\(https?://\S+\))\s*$")


def readable_lines(text: str) -> str:
    """The excerpt with a blank line between top-level items and an emoji before note labels."""
    out: List[str] = []
    fenced = False
    previous_item = False
    for line in (text or "").split("\n"):
        if line.startswith("```"):
            fenced = not fenced
            out.append(line)
            previous_item = False
            continue
        if fenced:
            out.append(line)
            continue
        if line.startswith("- "):
            for pattern, mark in _READABLE_MARK:
                found = pattern.match(line)
                if found:
                    line = f"{found.group(1)}{mark} " + line[found.end(1):]
                    break
            if previous_item and out and out[-1].strip():
                out.append("")
            ref = _READABLE_REF.match(line)
            if ref and not any(m in line for _p, m in _READABLE_MARK):
                out.append(ref.group(1))
                out.append(f"  💡 **{ref.group(2)}** {ref.group(3)}")
            else:
                out.append(line)
            previous_item = True
            continue
        out.append(line)
        if line.strip() and not line.startswith("  "):
            previous_item = False
    return "\n".join(out)


def shape_excerpt(text: str, prose: bool = False, as_written: bool = False) -> str:
    """Lay a passage out as markdown lines: one item per line.

    In the field a two-paragraph answer arrived as one block -- "Step 1 ...
    Step 2 ..." run together -- and the person could not read it. The 4K
    model translates what it is given line by line; give it lines.

    Args:
        text: The excerpt, English, line breaks where the page had them.

    Returns:
        Markdown: numbered steps keep their number, sub-steps are indented,
        every other sentence is a "- " item. Table rows keep their " | ".

    `prose=True` (NSX_KB_SHAPE=prose, the 16K layout) follows the page
    instead: a line the page bulleted ("•", "–", "-") stays a bullet, a
    short label (a field name, an option) becomes one, a run of short
    one-sentence lines (a symptom list) becomes one, and everything else
    is a paragraph, sentences kept together. The 4K layout bulleted every
    sentence because that model could only copy one line at a time.

    `as_written=True` (a Korean sidecar) keeps each line whole: whoever wrote
    the sidecar put one item per line, and cutting at ". " split a quoted
    error in two ("User account is locked." / "Please contact your
    administrator.", KB 326186, 2026-10-23).
    """
    out: List[str] = []
    # A non-breaking space is a space on the page and a stray glyph in an
    # answer ("Warnings: \xa0 kernel:").
    # 번호만 있는 줄은 원문에서 제목과 다른 줄에 있다. 줄 단위로 먼저 붙인다.
    for line in _join_lone_markers(
            _fold_table_rows((text or "").replace("\xa0", " ").split("\n"))):
        line = " ".join(line.split())
        # Bullet glyphs the PDF left inside a line: "NSX failure domains •
        # guarantee service availability • affecting multiple Edge nodes".
        # A glyph that opens the line is the line's own bullet and stays.
        line = " ".join(_STRAY_MARKS.sub(" ", line).split())
        # 콘솔 출력에 들어 있는 장식용 구분선: "#### Errors Found ####".
        # 화면에서는 읽을 것이 없는데 자리는 스무 자씩 먹는다. 네 자 이상
        # 같은 문장부호가 이어질 때만 지운다 -- "---" 은 표 구분선이고
        # "#" 하나는 셸 주석이라 건드리면 안 된다.
        line = " ".join(_BANNER.sub(" ", line).split())
        # 같은 로그 레벨이 한 줄에 두 번 나오면 원래 두 줄이었던 것이다:
        # "INFO Verifying ... INFO Verifying ...". 붙여 두면 한 줄이
        # 화면 두 줄을 먹으면서 무슨 말인지도 안 보인다.
        line = _LOG_LEVEL_AGAIN.sub(r"\n\1", line)
        if not line.strip():
            continue
        # "2 . Replace the ..." -- PDF 가 번호와 점 사이를 벌려 놓으면
        # 문장 분리기가 ". " 에서 잘라 "2 ." 만 한 줄로 남긴다. 단계 규칙이
        # 보기 전에 붙여 둔다.
        line = _SPACED_STEP.sub(r"\1. ", line)
        line = _QUOTED_THEN_TITLE.sub("\n", line)
        line = _STEP.sub(lambda m: f"\n{m.group(1)}. ", line)
        line = _STEP_PAREN.sub(lambda m: f"\n{m.group(1)}. ", line)
        line = _SUBSTEP.sub(lambda m: f"\n   {m.group(1)}) ", line)
        line = _STEP_CAPTION.sub("\n", line)
        for part in _join_lone_markers(line.split("\n")):
            glyph = re.match(r"^\s*([•\-*■▪–])(?:\s+|$)", part)
            glyph = glyph.group(1) if glyph else ""
            part = re.sub(r"^\s*[•\-*■▪–](\s+|$)", "", part)  # its own bullet
            # Nothing but markers: "• • •" is how nested bullets come out
            # of the PDF, and a lone "8." is a step number cut from its step.
            # 번호와 점 사이가 벌어진 것도 같다 -- 화면에 "2 ." 한 줄이
            # 그대로 나왔다(PDF 가 번호와 제목을 다른 줄에 뒀다).
            if re.fullmatch(r"[\s•\-*■▪]*(\d{1,2}\s*[.)]|[a-z]\)|[.,;:])?[\s•\-*■▪]*", part):
                continue
            # 메시지 없이 남은 로그 레벨. "ERROR ERROR ..." 를 줄로 가른
            # 뒤에 앞쪽이 이렇게 남는다.
            if re.fullmatch(r"(?:INFO|ERROR|WARN(?:ING)?|DEBUG|FAIL|FATAL)[\s.:]*",
                            part.strip(), re.I):
                continue
            if part.lstrip().startswith(CODE_LINE):
                # From a <pre> block or a code paragraph: into the fence as
                # it is, no splitting, no sentence breaking.
                out.append("$CMD$ " + part.replace(CODE_LINE, "").strip())
                continue
            if re.match(r"^\d{1,2}\.\s", part):       # a numbered step
                out.append(part.rstrip())
                continue
            if re.match(r"^\s+[a-z]\)\s", part):
                # A sub-step has to be a list item of its own. "   a) Locate
                # the appliance" is not markdown, and a lone newline is only
                # a space to a renderer -- a), b), c) came out glued to the
                # sentence above them however the server wrote them.
                out.append("   - " + part.strip())
                continue
            split = None if _is_command(part) else _split_off_command(part)
            if split:
                out.append("- " + split[0])
                part = split[1]
            # A command before a table row: "esxcli ... | grep" has pipes in
            # it and is not a row of cells.
            if " | " in part and not _is_command(part):
                out.append("$ROW$ " + part.strip())
                continue
            if _is_code(part):
                # A program listing the PDF flattened into prose: "msg =
                # 'ERROR...' % cluster.name sys.exit(msg) print(...)". It
                # cannot get its indentation back, but it can be code again:
                # one statement per line, in a fenced block (2026-10-02, the
                # vSAN API sample pages).
                out.extend("$CMD$ " + piece for piece in _split_statements(part))
                continue
            if _is_command(part):
                # One command per line, in a block the reader can copy. The
                # sentence the PDF stuck to the end of it stays prose.
                # (`tail`, not `prose`: that name is the layout flag, and
                # overwriting it here switched the page layout off for the
                # rest of the passage once a command had gone by -- the
                # label markers then leaked to the screen as "§ Cluster
                # Configuration" lines, 2026-10-07.)
                command, tail = _cut_prose_tail(part.strip())
                out.extend("$CMD$ " + piece
                           for piece in _split_commands(command) if piece)
                if not tail:
                    continue
                part = tail
            # 줄 맨 앞의 단계 표시는 문장 끝이 아니다. "a. For 8.x ..." 를
            # 그냥 쪼개면 "a." 한 줄과 본문 한 줄로 갈라진다 -- 화면에서
            # 항목 번호만 덩그러니 남는다. 표시는 떼어 두었다가 첫 조각에
            # 다시 붙인다.
            head = ""
            lead = re.match(r"^((?:\d{1,2}|[a-z])[.)])\s+(?=\S)", part.strip())
            if lead:
                head = lead.group(1) + " "
                part = part.strip()[lead.end():]
            if prose:
                body = part.strip()
                if not re.search(r"[\w가-힣]", body):
                    continue
                # "NSX Manager VIP FQDN CAUTION:" -- the page put the note
                # label on the field's line. Split it off before classing.
                glued = re.match(rf"^(.+?\S)\s+({_NOTE_WORDS}\s*:)$", body)
                tail = ""
                if glued and not re.match(rf"^{_NOTE_WORDS}\s*:$", body):
                    body, tail = glued.group(1), glued.group(2)
                if re.fullmatch(r"\*\*[^*]+\*\*", body) and not glyph and not head:
                    # The page already set this line in bold: a section name
                    # the markdown conversion marked ("**What's New**" in the
                    # Tools release notes). It is a heading wherever it
                    # stands -- a bullet list after it made it a list item,
                    # and _settle_labels bolded it twice (2026-10-13).
                    out.append("¶ " + body)
                elif glyph == "–":
                    out.append("  - " + head + body)
                elif glyph or head:
                    out.append("- " + head + body)
                elif _is_label(body):
                    out.append("§ " + body)      # a label: list item or heading
                else:
                    out.append("¶ " + body)
                if tail:
                    out.append("§ " + tail)
                continue
            if as_written:
                if re.search(r"[\w가-힣]", part):
                    out.append("- " + head + part.strip())
                continue
            for sentence in _SENTENCE_BREAK.split(part.strip()):
                # A chunk can begin on the tail of the sentence before it
                # ("."), which came out as a bullet holding a full stop.
                if re.search(r"[\w가-힣]", sentence):
                    out.append("- " + head + sentence.strip())
                    head = ""
    out = _code_by_contagion(out)
    if prose:
        out = _settle_labels(_merge_note_labels(_list_the_short_runs(out)))
    return _paragraphs(_fence_commands(out))


_NOTE_LABEL = re.compile(rf"^(?:¶|§|-|\s+-) ({_NOTE_WORDS}\s*:)\s*$")


def _merge_note_labels(lines: List[str]) -> List[str]:
    """"Note:" on a line of its own joins the line after it, in bold, and
    takes that line's place: a paragraph when the note is a paragraph, a
    list item when it sits inside a list."""
    out: List[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        found = _NOTE_LABEL.match(line)
        if found and i + 1 < len(lines) and lines[i + 1][:2] in ("¶ ", "§ ", "- ") \
                or (found and i + 1 < len(lines) and lines[i + 1].startswith("  - ")):
            label = " ".join(found.group(1).split())
            nxt = lines[i + 1]
            body = nxt.split(" ", 1)[1] if nxt.strip().startswith(("¶", "§", "-")) else nxt
            marker = "- " if line.startswith(("- ", "§ ")) else (
                "  - " if line.startswith("  ") else "¶ ")
            out.append(f"{marker}**{label}** {body.strip()}")
            i += 2
            continue
        out.append(line)
        i += 1
    return out


def _settle_labels(lines: List[str]) -> List[str]:
    """A label next to other list items is an item; on its own it is a
    sub-heading ("Shutdown Order for the Management Domain") and goes bold."""
    out: List[str] = []
    for i, line in enumerate(lines):
        if not line.startswith("§ "):
            out.append(line)
            continue
        before = lines[i - 1] if i else ""
        after = lines[i + 1] if i + 1 < len(lines) else ""
        listy = lambda l: l.startswith(("- ", "§ ", "  - "))
        if listy(before) or listy(after) or before.rstrip().endswith(":"):
            out.append("- " + line[2:])
        else:
            out.append("¶ **" + line[2:] + "**")
    return out


def _list_the_short_runs(lines: List[str]) -> List[str]:
    """Three or more short one-sentence paragraphs in a row are a list.

    KB articles lose their <li> markers in extraction, so a symptom list
    arrives as separate short lines. Three such lines in a row read as a
    list; a real paragraph is longer or runs several sentences.
    """
    def short(line: str) -> bool:
        body = line[2:] if line.startswith("¶ ") else ""
        if re.fullmatch(r"\*\*[^*]+\*\*", body):
            return False                        # a heading breaks the run
        return bool(body) and len(body) <= 160 and len(_SENTENCE_BREAK.split(body)) == 1
    out = list(lines)
    i = 0
    while i < len(out):
        if short(out[i]):
            j = i
            while j < len(out) and short(out[j]):
                j += 1
            if j - i >= 3:
                for k in range(i, j):
                    out[k] = "- " + out[k][2:]
            i = j
        else:
            i += 1
    return out


def _paragraphs(text: str) -> str:
    """Turn the paragraph markers into paragraphs: a blank line on each
    side, so two paragraphs do not run together in markdown."""
    if "¶ " not in text:
        return text
    out: List[str] = []
    for line in text.split("\n"):
        if line.startswith("¶ "):
            if out and out[-1] != "":
                out.append("")
            out.append(line[2:])
            out.append("")
        else:
            out.append(line)
    while out and out[-1] == "":
        out.pop()
    collapsed: List[str] = []
    for line in out:
        if line == "" and collapsed and collapsed[-1] == "":
            continue
        collapsed.append(line)
    return "\n".join(collapsed)


def _fence_commands(lines: List[str]) -> str:
    """Wrap runs of command lines in a code fence.

    Args:
        lines: The shaped lines, commands marked with a sentinel.

    Returns:
        The passage as markdown, commands inside ``` blocks so they render
        as a terminal and can be copied without the bullet.
    """
    out: List[str] = []
    run: List[str] = []
    rows: List[str] = []
    # After a table the PDF extraction broke, its stray fragments keep
    # coming as odd rows, "- |" bullets and bold scraps until the next real
    # paragraph. Swallow them with the table.
    skipping = 0

    def flush() -> None:
        nonlocal skipping
        if run:
            out.append("```\n" + "\n".join(run) + "\n```")
            run.clear()
        if rows:
            laid = _table(rows)
            rows.clear()
            if skipping:
                skipping -= 1   # more scraps of the same broken table
                return
            if laid.startswith(_BROKEN_TABLE):
                skipping = _BROKEN_TABLE_LINES
            out.append(laid)

    for line in lines:
        if line.startswith("$CMD$ "):
            if rows:
                flush()
            run.append(line[6:])
        elif line.startswith("$ROW$ "):
            if run:
                flush()
            rows.append(_mark_placeholders(line[6:]))
        else:
            flush()
            if skipping:
                plain = line.strip().strip("*").strip()
                fragment = (" | " in plain or plain.startswith("- |")
                            or (len(plain) < 80 and (not plain.endswith((".", ":", "?"))
                                                      or len(plain.split()) < 4)))
                if fragment:
                    skipping -= 1
                    continue
                skipping = 0
            out.append(_mark_placeholders(line))
    flush()
    return _space_blocks(out)


_BROKEN_TABLE = "(표 본문 생략"
_BROKEN_TABLE_LINES = 30


def _table(rows: List[str]) -> str:
    """Lay a run of table rows out as a markdown table.

    The manual's tables are the answer to "in what order do I shut things
    down"; as a column of bullets they were unreadable.

    Args:
        rows: The rows, cells already separated by " | ".

    Returns:
        A markdown table when there is more than one row, otherwise the row
        as a plain item.
    """
    cells = [[cell.strip() for cell in row.split(" | ")] for row in rows]
    width = max(len(row) for row in cells)
    if len(cells) < 2 or width < 2:
        return "\n".join("- " + row for row in rows)
    # A table the PDF extraction broke -- wrapped cells came out as extra
    # rows of one or two fragments ("vCenter or NSX Manager. | management
    # by using VCF size might not have the best") -- cannot be read as a
    # table and cannot be put back together here. Say so instead of
    # printing the fragments (Table 47 of the Edge Cluster Models page,
    # 2026-10-07).
    body = cells[1:]
    header = cells[0]
    ragged = sum(1 for row in body if len(row) != len(header))
    blank_head = sum(1 for cell in header if not cell)
    if ((len(body) >= 2 and ragged / len(body) >= 0.4)
            or (width >= 3 and blank_head)
            or any(len(row) > len(header) for row in body)):
        return ("(표 본문 생략: PDF 추출에서 열이 깨져 읽을 수 없음 -- 원문의 "
                "표를 참조)")
    lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |"
             for row in cells]
    lines.insert(1, "|" + " --- |" * width)
    return "\n".join(lines)



def _kind(block: str) -> str:
    """What kind of markdown block this line is: steps, sub-steps, bullets,
    a terminal block, or plain text."""
    if block.startswith("```"):
        return "code"
    if block.startswith("| "):
        return "table"
    if re.match(r"^\d{1,2}\.\s", block):
        return "step"
    if re.match(r"^\s+-\s", block):
        return "sub"
    if block.startswith("- "):
        return "bullet"
    if block.startswith("¶ "):
        return "para"
    return "text"


def _space_blocks(blocks: List[str]) -> str:
    """Put a blank line between blocks of different kinds.

    Markdown needs it. A numbered list can only interrupt a paragraph when it
    starts at 1, so "2. Start VCF Operations." after a sentence was pulled
    into that sentence and the reader saw one run-on paragraph. A blank line
    between kinds makes every list start a block of its own.

    Args:
        blocks: The shaped lines, terminal blocks already assembled.

    Returns:
        The passage as markdown.
    """
    out: List[str] = []
    previous = ""
    for block in blocks:
        kind = _kind(block)
        if out and kind != previous:
            out.append("")
        out.append(block)
        previous = kind
    return "\n".join(out)


# "더 자세히", "전체 절차": asking for the rest of the previous answer. The
# sentence names no subject of its own.
_MORE = ("더 자세", "자세히", "자세한", "상세", "전체 절차", "전체 내용", "더 알려",
         "더 보여", "full steps", "more detail", "in detail",
         "step by step", "elaborate")
# "계속"/"이어서" only as the whole sentence (the same-named pattern in turn_memory (vCenter) / shape (NSX)): "BGP 세션이 계속 flap 해" is a
# new question, and reading it as "read on" served the previous question's KB page (#392, 159 2026-11-09).
_BARE_CONTINUE = re.compile(
    r"^\s*(?:(?:네|예|응|그럼|그래서|자|좋아)[,\s]*)?"                      # "네 계속", "그럼 계속" (A's review of #400)
    r"(?:계속|이어서)(?:\s*(?:이어서|계속))?"                                # "계속 이어서 보여줘"
    r"(?:\s*(?:해서|해|서))?(?:\s*(?:좀|더))?"
    r"(?:\s*\d+\s*(?:개|건|대|줄|행|페이지|쪽))?"
    r"(?:\s*(?:(?:보여|알려|말해|설명해|읽어)\s*(?:줘|주세요|줄래|볼래)?"
    r"|해\s*(?:줘|주세요|봐|주실래요)|진행(?:\s*해\s*(?:줘|주세요))?|부탁(?:해|해요|드려요|합니다)?))?"   # "계속해줘", "계속 진행해줘", "계속 부탁해"
    r"\s*[.!?~]*\s*$")
# A bare "다음" · "더" · "next" · "more" (#764 K-53): the gateway's _PAGING reads them as "go on" and sends them to the product
# that answered last, which said no_match. Only as the whole sentence -- "것/거/꺼", a particle ("다음은?", "다음요", "더요",
# "다음으로"), a count and a polite ending may follow (review R805-6). This pattern never matches inside a longer sentence
# ("다음으로 큰 데이터스토어", "next hop 이 뭐야"); what such a sentence is read as is left to the older word lists beside it,
# unchanged here (vCenter's _PAGING still takes "다음 …" after a list, as on main -- review R805-2).
_BARE_NEXT = re.compile(
    r"^\s*(?:(?:네|예|응|그럼|그래서|자|좋아)[,\s]*)?"
    r"(?:다음|더|next|more)(?:\s*(?:것|거|꺼|페이지|쪽|page))?(?:은|는|도|요|으로)?(?:\s*\d+\s*(?:개|건|대|줄|행|페이지|쪽))?"
    r"(?:\s*(?:(?:보여|알려)\s*(?:줘|주세요|줄래|볼래)?|줘|주세요|부탁(?:해|해요|드려요|합니다)?|please))?"
    r"\s*[.!?~]*\s*$", re.I)


def asks_for_more(request: str) -> bool:
    """Is this "tell me the rest of what you just showed me"?

    Args:
        request: The user's sentence.

    Returns:
        True when the sentence asks to go deeper without naming a new subject.
    """
    lowered = (request or "").lower()
    if names_live_rows(request):
        # "보안 그룹 상세와 그 그룹을 사용하는 VM 의 갯수도 알려줘" names a
        # subject of this environment; "상세" in it does not mean "read on
        # from the document I was shown" (2026-10-07).
        return False
    if any(word in lowered for word in _MORE):
        return True
    return bool(_BARE_CONTINUE.match(request or "") or _BARE_NEXT.match(request or ""))


# A line that came out of a <pre> block or a code-only paragraph. The shaper
# puts it in a fenced block as it is; the reflow never joins it to another.
# Not \x00-\x02: those are the KB-link marks, and _resolve_links strips any
# of them left over -- it stripped this one too (2026-10-06).
CODE_LINE = "\x04"
_PRE_HTML = re.compile(r"<pre\b[^>]*>(.*?)</pre>", re.I | re.S)
_CODE_PARA_HTML = re.compile(
    r"<(p|li|div)\b[^>]*>\s*(?:<br[^>]*>|&nbsp;|\s)*<code\b[^>]*>"
    r"((?:(?!</code>).)*?)</code>\s*(?:<br[^>]*>|&nbsp;|\s)*</\1>", re.I | re.S)


# Where a listing's line breaks hide while the rest of the page's newlines
# are turned into spaces; put back afterwards.
_CODE_BREAK = "\x03"
_BR = re.compile(r"<br\b[^>]*>", re.I)


def _as_code_lines(inner: str) -> str:
    """The text of a <pre> or code paragraph, one marked line per source line.

    Entities are left as they are: unescaped here, "&lt;alphanumeric
    characters&gt;" would become a tag and be stripped with the real ones.

    Args:
        inner: The element's HTML content.

    Returns:
        The lines, each starting with CODE_LINE and separated by _CODE_BREAK,
        set off by breaks so they form a block of their own.
    """
    # A <br> in a listing is the end of a printed line, as a newline is.
    # Dropped with the other tags it ran "get core-dumps", "Directory: ..."
    # and the file line into one (KB 345792, 2026-11-15).
    text = _TAG.sub("", _BR.sub("\n", inner))
    lines = [line.strip() for line in text.replace("\r", "").split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return " "
    return (_CODE_BREAK * 2 + _CODE_BREAK.join(CODE_LINE + line for line in lines)
            + _CODE_BREAK * 2)


# Cloudflare hides addresses in saved KB pages: <a class="__cf_email__"
# data-cfemail="ce af aa ..">[email&#160;protected]</a>. The reader saw
# "[email protected]" where the article says administrator@vsphere.local
# (KB 326186 on 157, 2026-10-22). The attribute is the address XOR-ed with
# its first byte, so it is decoded back.
_CF_EMAIL = re.compile(r"<(a|span)\b[^>]*?\bdata-cfemail=[\"']([0-9a-fA-F]{4,})[\"'][^>]*>.*?</\1\s*>",
                       re.I | re.S)


def _cf_email(match: "re.Match[str]") -> str:
    data = match.group(2)
    try:
        raw = bytes.fromhex(data if len(data) % 2 == 0 else data[:-1])
        address = "".join(chr(b ^ raw[0]) for b in raw[1:])
    except ValueError:
        return match.group(0)
    if not re.fullmatch(r"[\w.+-]+@[\w.-]+", address):
        return match.group(0)
    return html.escape(address)


def _strip_html(raw: str) -> Tuple[str, str]:
    """Turn an HTML article into a title and a heading-marked plain text.

    Args:
        raw: The document source.

    Returns:
        A (title, text) pair. Headings become lines of the form "## heading"
        so the section splitter can find them without knowing HTML.
    """
    body = _SCRIPT.sub(" ", raw)
    body = _CF_EMAIL.sub(_cf_email, body)
    found = _TITLE_HTML.search(body)
    title = html.unescape(_TAG.sub("", found.group(1))).strip() if found else ""
    # Source newlines are whitespace in HTML. Kept as line breaks they cut
    # a paragraph or a table row wherever the author's editor wrapped it.
    # Listings are taken out first: their newlines are the lines.
    body = _PRE_HTML.sub(lambda m: _as_code_lines(m.group(1)), body)
    body = _CODE_PARA_HTML.sub(lambda m: _as_code_lines(m.group(2)), body)
    body = re.sub(r"\s*\n\s*", " ", body)
    body = body.replace(_CODE_BREAK, "\n")
    # 태그를 걷어내기 전에 KB 링크만 표식으로 남긴다.
    body = _KB_LINK.sub(
        lambda m: (_LINK_OPEN + m.group(1) + _LINK_MID
                   + _TAG.sub("", m.group(2)).strip() + _LINK_CLOSE),
        body)
    body = _HEADING_HTML.sub(lambda m: f"\n\n## {_TAG.sub('', m.group(1))}\n", body)
    # A <pre> block is a listing: one line per printed line, kept as code.
    # Without this its lines were joined into one bullet ("3.7G ./vmware/...
    # 2.5G ./vmware/...", KB 313077) and the reader could not tell the ten
    # files apart. A paragraph that is nothing but a <code> element is a
    # command or a sample line the page set apart ("-----BEGIN CERTIFICATE
    # -----", "# esxcli system syslog config get", KB 324268).
    # Table cells keep a separator. Without one an upgrade-paths table read
    # "Existing deployment type Option A Option B 1 vCenter and ESX only",
    # one run of words nobody could follow.
    body = re.sub(r"<(/td|/th)[^>]*>", " | ", body, flags=re.I)
    body = re.sub(r"<(br|/p|/div|/li|/tr)[^>]*>", "\n", body, flags=re.I)
    text = html.unescape(_TAG.sub(" ", body))
    text = re.sub(r"[ \t]+", " ", text)
    # The +----+----+ border rows of console-drawn tables (KB 322994's
    # certmgr output opened the article on one): dropped, the rows between
    # them stay rows. CODE_LINE/_CODE_BREAK markers are kept -- they are
    # ours (BACKLOG #95, 2026-10-19).
    text = re.sub(r"(?m)^[ \t\x03\x04]*\+[-+=]{3,}\+?[ \t]*$\n?", "", text)
    text = re.sub(r"(?m)^[ \t]*\|?[ \t]*", "", text)   # a row's leading bar
    text = re.sub(r"(?m)[ \t]*\|?[ \t]*$", "", text)   # ... and trailing bar
    kept = [line for line in text.splitlines()
            if not any(noise in line for noise in NOISE_LINES)
            and line.strip().lower() not in NOISE_EXACT]
    return title, _reflow(_BLANK.sub("\n\n", "\n".join(kept)).strip())


def _extract_text(name: str, data: bytes) -> Tuple[str, str]:
    """Extract (title, text) from one KB file, or ("", "") when unsupported.

    Args:
        name: The member name inside the archive; its suffix picks the reader.
        data: The raw bytes of that member.

    Returns:
        A (title, text) pair; an empty text means "skip this file".
    """
    lowered = name.lower()
    if lowered.endswith(PDF_SUFFIXES):
        try:                              # optional dependency; skip if absent
            from pypdf import PdfReader         # type: ignore
        except Exception:                       # noqa: BLE001
            log.info("skipping %s: pypdf is not installed", name)
            return "", ""
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [page.extract_text() or "" for page in reader.pages[:80]]
        except Exception as exc:                # noqa: BLE001
            log.warning("cannot read %s: %s", name, exc)
            return "", ""
        return "", _reflow(_BLANK.sub("\n\n", "\n\n".join(pages)).strip())
    try:
        raw = data.decode("utf-8", "replace")
    except Exception:                           # noqa: BLE001
        return "", ""
    if lowered.endswith((".html", ".htm")):
        return _strip_html(raw)
    # Markdown already marks its sections with '#'. Its first line "# <title>" is the document's title; _add_document keeps it
    # apart from the indexed title (see read_titles).
    first = re.match(r"\s*#(?!#)\s+(.+)", raw)
    title = " ".join(first.group(1).split()) if first else ""
    text = re.sub(r"^#{1,4}\s+", "## ", raw, flags=re.M)
    text = _mark_config_blocks(text).replace(_CODE_BREAK, "\n")
    return title, _reflow(_BLANK.sub("\n\n", text).strip())


# A configuration listing the PDF flattened into prose lines: cloud-init /
# netplan YAML on the Private AI Foundation pages ("#cloud-config",
# "write_files:", "- path: /etc/netplan/50-cloud-init.yaml", "content: |").
# Shaped as prose it came out as bullets with the keys glued together
# (2026-10-13). Three or more such lines in a row, with at least one line
# that can only be a listing, go into a code block as they are. The PDF
# text has lost its indentation; the block is still readable and the keys
# stay on their own lines.
_CONFIG_LINE = re.compile(
    r"^(?:#cloud-config|#!/\S+|-\s+[A-Za-z_][\w.\-]*:\s*.*|[A-Za-z_][\w.\-]*:\s*(?:\S.*)?|"
    r"-\s+\S[^.]*)$")
_CONFIG_ANCHOR = re.compile(
    r"^(?:#cloud-config|#!/\S+|content:\s*\|?|[a-z_][\w\-]*:|-\s+path:\s*\S+|runcmd:|write_files:)\s*$")


def _mark_config_blocks(text: str) -> str:
    lines = text.split("\n")
    is_cfg = [bool(_CONFIG_LINE.match(l.strip())) and not l.startswith("## ")
              and len(l.strip()) < 160 for l in lines]
    # A wrapped comment or a value line between two config lines belongs
    # to the listing ("addresses with commas." under the nameservers line).
    smoothed = list(is_cfg)
    for i in range(1, len(lines) - 1):
        if not is_cfg[i] and lines[i].strip() and is_cfg[i - 1] and (
                is_cfg[i + 1] or (i + 2 < len(lines) and is_cfg[i + 2])):
            smoothed[i] = True
    out: List[str] = []
    i = 0
    while i < len(lines):
        if not smoothed[i]:
            out.append(lines[i])
            i += 1
            continue
        j = i
        while j < len(lines) and smoothed[j]:
            j += 1
        run = [l.strip() for l in lines[i:j] if l.strip()]
        if len(run) >= 3 and any(_CONFIG_ANCHOR.match(l) for l in run):
            out.append(_CODE_BREAK * 2 + _CODE_BREAK.join(CODE_LINE + l for l in run)
                       + _CODE_BREAK * 2)
        else:
            out.extend(lines[i:j])
        i = j
    return "\n".join(out)


# Bumped whenever the extraction, the reflow or the tokenizer changes: it goes into the cache
# fingerprint, so an upgraded server rebuilds its index instead of restoring
# text laid out (or postings tokenized) by the previous build. 16: spec_index.tokenize splits
# "vcls"/"VCLS" like "vCLS" (#825, K-73) -- the fingerprint does not see the tokenizer, and 159
# keeps each product's KB cache directory across updates, so without the bump the page side of the change never shipped.
# 17: the weights are counted without the OUTSIDE_STATISTICS books (#1194); the same files would restore the old weights.
INDEX_FORMAT = 17


# A bullet glyph inside a line -- never the line's own marker.
_STRAY_MARKS = re.compile(r"(?<=\s)(?:[•■▪]\s*)+")


# 닫는 따옴표 바로 뒤에 대문자로 시작하는 말이 오면 원래 다른 줄이었다.
# KB 의 "관련 문서" 목록이 제목끼리 붙어 한 줄로 들어온다:
# '... fails with error "No space left on device" Cloning and converting ...'
# 따옴표 뒤가 소문자면 이어지는 문장이므로 건드리지 않는다.
_QUOTED_THEN_TITLE = re.compile(r'(?<=[\"\u201d])\s+(?=[A-Z][a-z])')


# 번호와 점이 벌어진 단계 표시: "2 . Replace ...". 줄 맨 앞일 때만 본다
# ("vSphere 8 . 0" 같은 판번호를 건드리면 안 된다).
_SPACED_STEP = re.compile(r"^(\d{1,2})\s+\.\s+(?=\S)")


# 장식용 구분선. 콘솔 출력을 그대로 실은 KB 에 자주 나온다
# ("#################### Errors Found ####################").
# 낱말 안에 든 것은 구분선이 아니다 -- Broadcom 은 KB 의 데이터스토어 ID 와
# VM 이름을 "#######" 로 가리는데, 그것을 지우면 경로가
# "/vmfs/volumes/ - - - / / _5.vmdk" 로 나온다(KB 410291, 2026-10-06).
_BANNER = re.compile(r"(?<!\S)(?:([#=*~_])\1{3,})(?!\S)")


# 한 줄에 두 번째로 나온 로그 레벨. 거기서부터 원래 다음 줄이었다.
_LOG_LEVEL_AGAIN = re.compile(
    r"(?<=\S)\s+((?:INFO|ERROR|WARN(?:ING)?|DEBUG|FAIL|FATAL)\b)")


# Bullet glyphs left at the end of a printed line: the PDF puts the markers
# of the list that follows on the line before it.
_TRAILING_MARKS = re.compile(r"(?<=\S)[\s]*(?:[•■▪][\s]*)+$")


# A line that ends on one of these is a sentence that continues on the next
# line ("instance that you" / "registered with ..."). A table cell ends on a
# word that carries its own meaning: "7 days", "Daily", "SDDC Manager".
_HANGS_ON = re.compile(
    r"\b(?:a|an|the|and|or|of|to|in|on|for|with|from|by|at|as|is|are|was|"
    r"were|be|been|that|which|this|these|those|you|your|it|its|must|should|"
    r"can|may|will|would|not|no|if|when|while|after|before|into|than|then|"
    r"their|there|has|have|had|do|does|did|each|any|all|more|most|other)$",
    re.I)


# The PDF runs a word into the product name that follows it: "after you shut
# downVMware Live Site Recovery", "prerequisites for theVCF Automation". Only
# before a name we know, so "vCenter" and "PowerCLI" are left alone.
_GLUED_NAME = re.compile(
    r"([a-z]{3,})(?=(?:VMware|NSX|SDDC|VCF|ESXi|ESX|vCenter|vSphere|vSAN|"
    r"vMotion|Broadcom|Photon|Tanzu|Aria|Apache|NGINX|Linux|Windows|"
    r"Kubernetes|PowerCLI)\b)"
    # And the other way round: "Configured by SDDC Managerduring the
    # bring-up process."
    r"|(Manager|Operations|Automation|Server|Client|Instance|Appliance|"
    r"Foundation|Center|Console|Domain)(?=(?:during|with|from|into|when|"
    r"after|before|and|for|the|that|which|is|are|must|can|to|in|on|of)\b)")


# "Table 1150: File-Based Backup Jobs" -- a caption, with or without a title.
_TABLE_TITLE = re.compile(r"^Table\s+\d+\s*:")


# A line that starts something of its own: a step, a bullet, a heading.
_LINE_START = re.compile(r"^(\d{1,2}\.\s|[a-h]\)\s|[•\-*■▪]\s|##\s|Note:|Option$)")


# 글머리표 하나만 있는 줄(과 그 뒤의 빈 줄). PDF 추출 찌꺼기다.
_LONE_BULLET = re.compile(r"\n(?:[ \t]*[\u2022\u25aa\u25e6\u00b7\u2023\u2219\*][ \t]*\n)+\s*")


# 번호만 있는 줄. PDF 의 두 단짜리 목록에서 번호 열이 먼저 읽히면 이런
# 줄이 줄줄이 나온다.
_BARE_STEP = re.compile(r"^[ \t]*(\d{1,2})[.)][ \t]*$")


def _rejoin_split_steps(text: str) -> str:
    """번호와 본문이 따로 읽힌 절차를 되붙인다.

    PDF 의 번호 매긴 목록이 두 단으로 뽑히면 번호가 먼저 다 나오고 본문이
    뒤따른다::

        1.
        2.
        Select the preferred fault domain.
        Finish the configuration.

    그대로 두면 화면에 "1. 2." 만 뜨고 본문은 한참 뒤에 나온다 -- 무엇을
    하라는 것인지 알 수 없다.

    번호 개수와 본문 줄 수가 **정확히** 같을 때만 짝지어 붙인다(매뉴얼
    1,328편에서 번호 구간 212개 중 80개, 38%). 나머지는 설명 줄이 섞여
    있어 몇 번째가 어느 줄인지 알 수 없으므로, 번호만 떼고 본문은 차례대로
    남긴다. 번호를 잃는 것이 틀린 번호를 붙이는 것보다 낫다.

    Args:
        text: 뽑아낸 본문.

    Returns:
        번호가 제자리를 찾은 본문.
    """
    lines = text.split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        numbers, j = [], i
        while j < len(lines) and _BARE_STEP.match(lines[j]):
            numbers.append(_BARE_STEP.match(lines[j]).group(1))
            j += 1
        run = [int(n) for n in numbers]
        if len(run) < 2 or run != list(range(run[0], run[0] + len(run))):
            out.append(lines[i])
            i += 1
            continue
        skipped = j
        while skipped < len(lines) and not lines[skipped].strip():
            skipped += 1
        block, k = [], skipped
        while (k < len(lines) and lines[k].strip()
               and not _BARE_STEP.match(lines[k])):
            block.append(lines[k])
            k += 1
        if len(block) == len(run):
            out.extend(f"{number}. {line.strip()}"
                       for number, line in zip(numbers, block))
            i = k
        else:
            # 짝을 지을 수 없다. 번호만 버리고 본문은 그대로 둔다.
            i = j
    return "\n".join(out)


# PDF 의 두 단 표. 머리글 두 칸이 이렇게 먼저 나온다.
_TABLE_HEAD = ("option", "setting", "field", "parameter", "column", "property")
# 앞 문장에 붙어 나온 표 머리글. 덩이를 나누기 전에 떼어 놓는다.
_TABLE_START = re.compile(
    r"(?<=\S)\n[ \t]*(" + "|".join(t.capitalize() for t in _TABLE_HEAD)
    + r")[ \t]*\n\s*\n[ \t]*(Description)[ \t]*(?=\n)")

# 표가 끝났다는 신호: 새 단계, 새 절, 글머리표 목록.
_TABLE_ENDS = re.compile(r"^\s*(?:\d{1,2}[.)]|[a-z][.)]|##|[\u2022\u25aa\-*])\s")


def _fold_doc_tables(text: str) -> str:
    """두 단 표를 "이름: 설명" 한 줄씩으로 되붙인다.

    PDF 의 Option/Description 표는 칸이 빈 줄로 나뉜 채 번갈아 나온다::

        Option

        Description

        Import from a vCenter

        Select the vCenter where you created the image.

    그대로 두면 화면에 "- Option", "- Description", "- Import from a
    vCenter" 가 따로 떠서 어느 설명이 어느 항목의 것인지 알 수 없다.
    매뉴얼 1,328편 중 177편(13%), 표 675개가 이 모양이다.

    이름 칸은 짧은 한 줄이고 마침표로 끝나지 않는다. 그 조건을 벗어나면
    표가 끝난 것으로 보고 거기서 멈춘다 -- 짝을 지을 수 없으면 원문 그대로
    두지, 아무 설명이나 갖다 붙이지 않는다.

    Args:
        text: 뽑아낸 본문.

    Returns:
        표가 "- 이름: 설명" 줄로 접힌 본문.
    """
    # 표 머리글이 앞 문장 바로 뒤에 붙어 나오는 경우가 있다. 덩이를 나누기
    # 전에 머리글 앞에 빈 줄을 넣어, 표가 언제나 제 덩이에서 시작하게 한다.
    text = _TABLE_START.sub(r"\n\n\1\n\n\2", text)
    blocks = re.split(r"\n\s*\n", text)
    out: List[str] = []
    i = 0
    while i < len(blocks):
        # 머리글 앞에 빈 줄이 없는 경우가 있다 -- "... click Next.\nOption"
        # 이 한 덩이로 잡힌다. 덩이의 **마지막 줄**로 머리글을 찾고, 앞줄은
        # 그대로 내보낸다.
        lines_here = blocks[i].split("\n")
        head = lines_here[-1].strip().lower()
        if (head in _TABLE_HEAD and i + 1 < len(blocks)
                and blocks[i + 1].strip().lower() == "description"):
            if len(lines_here) > 1:
                out.append("\n".join(lines_here[:-1]))
            j = i + 2
            folded: List[str] = []
            while j + 1 < len(blocks):
                label = blocks[j].strip()
                body = blocks[j + 1].strip()
                # 다음 표의 머리글은 칸이 아니다. 이걸 칸으로 삼으면
                # "- Description: Domain infrastructure only" 처럼 머리글이
                # 이름 자리에 들어간다 -- 화면에 그렇게 나왔다.
                if (label.lower() in _TABLE_HEAD or label.lower() == "description"
                        or body.lower() in _TABLE_HEAD
                        or body.lower() == "description"):
                    break
                if (not label or "\n" in label or len(label) > 60
                        or label.endswith(".") or _TABLE_ENDS.match(label)
                        or not body or _TABLE_ENDS.match(body)):
                    break
                folded.append(f"- {label}: {' '.join(body.split())}")
                j += 2
            if folded:
                out.append("\n".join(folded))
                i = j
                continue
        out.append(blocks[i])
        i += 1
    return "\n\n".join(out)


def _reflow(text: str) -> str:
    """Join the hard-wrapped lines of PDF-derived text back into sentences.

    The product documentation was split out of a PDF, so every printed line
    is a line of text: "registered with the VCF Business" / "Services
    console." Shown one item per line, that reads as two items. A line that
    does not end a sentence continues on the next, unless the next one
    starts a step, a bullet or a heading of its own.

    Args:
        text: Extracted text, line breaks as printed.

    Returns:
        The same text with wrapped sentences on one line each.
    """
    # PDF 에서 뽑은 본문에는 글머리표만 있는 줄이 끼어 있다. 그 줄과 뒤따르는
    # 빈 줄이 문단을 끊어서, 한 문장이 두 항목으로 갈라졌다 -- "See Managing
    # ESX Hosts in VMware Cloud" 와 "Foundation." 이 따로 떴다. 내용이 없는
    # 줄이므로 빈 줄까지 함께 걷어낸다.
    text = _fold_doc_tables(text)
    text = _LONE_BULLET.sub("\n", text)
    text = _rejoin_split_steps(text)
    out: List[str] = []
    for line in text.split("\n"):
        stripped = _GLUED_NAME.sub(lambda m: (m.group(1) or m.group(2)) + " ",
                                   _TRAILING_MARKS.sub("", line.strip()))
        # The PDF prints the bullets of the next list at the end of this
        # line: "For HTTPS, the server must • •" / "support TLSv1.2 ...".
        # With the glyphs gone the sentence can be put back together.
        last = len(out) - 1
        while last >= 0 and not out[last]:
            last -= 1
        joinable = (stripped and last >= 0 and out[last]
                    and not re.search(r"[.:!?。]$", out[last])
                    # A listing line or a command stays on its own line:
                    # "4. Verify valid format of certificate store" must not
                    # swallow the "# openssl verify ..." under it.
                    and not stripped.startswith(CODE_LINE)
                    and not out[last].startswith(CODE_LINE)
                    and not _COMMAND.match(stripped)
                    # 링크 표식으로 끝나는 줄은 그 자체로 한 항목이다.
                    # 표식(제어문자)이 문장부호 자리를 가려서, 링크 목록
                    # 두 줄이 한 줄로 붙어 나왔다.
                    and not out[last].endswith(_LINK_CLOSE)
                    and not out[last].startswith("## ")
                    and not _LINE_START.match(stripped)
                    and " | " not in out[last] and " | " not in stripped
                    # A table caption keeps its own line; joined, it swallowed
                    # the first cell ("Table 1150: ... Jobs Component").
                    and not _TABLE_TITLE.match(out[last])
                    # Two short lines in a row are cells of a table, not a
                    # wrapped sentence: "7 days" + "vCenter" became the false
                    # "7 days vCenter". A wrapped sentence carries on in the
                    # middle of itself -- lowercase, or ending the sentence
                    # ("registered with the VCF Business" / "Services
                    # console.") -- while a cell does neither.
                    and not (not _HANGS_ON.search(out[last])
                             and (len(out[last]) <= 20
                                  or len(out[last]) <= 40 and len(stripped) <= 40
                                  and not re.search(r"[.!?:]$", stripped))))
        # Across a blank line, only when the next line plainly continues the
        # sentence: a lowercase English word.
        if joinable and last != len(out) - 1 and not re.match(r"[a-z]", stripped):
            joinable = False
        if joinable:
            out[last] = out[last] + " " + stripped
            del out[last + 1:]
        else:
            out.append(stripped)
    return "\n".join(out)


# The Korean sidecar's labels too: KB 344682's summary read "Resolution: 중요: 진행하기 전에
# Understanding the difference …" on 157 (10-23); in English "Important :" was skipped.
_SUMMARY_SKIP = re.compile(r"(?:important|note|warning|caution|disclaimer|notice|tip|중요|참고|경고|주의)\s*[:：!-]", re.I)
_SUMMARY_MARKER = re.compile(r"\[Summary of KB \d+ -- full article:[^\]]*\]\s*")


@dataclass
class Section:
    """One indexed passage: a heading and the text under it."""
    kb_id: str
    title: str
    heading: str
    text: str
    source: str
    tokens: List[str] = field(default_factory=list)
    # 한국어로 갈아끼운 절만 채운다: 검색 재순위는 영어 원문을 봐야 한다.
    english: str = ""


# ---------------------------------------------------------------------------------------------------------------------
# Where a component's log is (#764 K-61, admin request 11-23): "hostd 로그 위치", "vmkernel 로그 위치", "vpxa 로그 경로",
# "NSX Manager 로그 어디". The pages are loaded (the operations note's three tables), but the document search does not tie
# a component word to its product: of 33 sentences of this shape about 11 opened the right page ("vmkernel 로그 위치" and
# "ESXi 호스트 로그 위치" got the note 'NSX 로그 위치', "hostd 로그 어디" a miss; #782 review R782r3-2).
# The dictionary is read from the tables of the note itself -- the file names and directories of its rows, the names in
# its parentheses, the component column of the NSX table -- when the question is asked, so a row added to the note
# (envoy, a new daemon) is found with no change here. Only a location question that names a component is answered this
# way; any other sentence -- a product named alone included (the admin's #782 decision: the search, KB 312194 for vCenter) --
# is the search's.
# ---------------------------------------------------------------------------------------------------------------------
_LOG_PLACE_ASKED = re.compile(
    r"(?:로그|log)s?\s*(?:파일\s*)?(?:의\s*)?(?:위치|경로|어디|디렉[터토]리|폴더|저장\s*(?:위치|경로|되))"
    r"|(?:위치|경로|어디)[^.?!]{0,8}로그|\.log\b[^.?!]{0,16}(?:위치|경로|어디)|(?:위치|경로|어디)[^.?!]{0,16}\.log\b"
    r"|where\b[^.?!]{0,40}\blogs?\b|\blogs?\s*(?:files?\s*)?(?:location|path|director(?:y|ies)|folder)"
    r"|\blog\s+files?\b[^.?!]{0,20}\b(?:located|stored|live)", re.I)
# How the note is told apart: its sections are titled "<what> 로그 위치 (p.N)" in a document whose id starts "opsnote".
_LOG_PLACE_SECTION = re.compile(r"로그\s*위치")
_LOG_PLACE_PATH = re.compile(r"/(?:var/log|storage/log|scratch/log|vmfs/volumes)[^\s,|)]*")
# Words a path or a parenthesis holds that name nothing ("logs" in vsphere-ui/logs/, "vmware" in /var/log/vmware/).
# Words a row only mentions (a product, "API") are never a name of that row.
_LOG_PLACE_GENERIC = frozenset("log logs var vmware storage scratch volumes vmfs file files the and for task nsx esxi vcenter vsphere api".split())
# A fault or an event beside the component is that question's own ("NSX Edge 배포 실패 로그 위치" is the deploy article's).
_LOG_PLACE_FAULT = re.compile(r"실패|오류|에러|장애|문제|안\s*(?:돼|되)|불가|가득|부족|찼|(?<![a-z])(?:error|fail(?:ed|ure|s)?|issue|problem|vmotion|psod)(?![a-z])", re.I)


@dataclass
class LogPlaceRow:
    section: str                  # the section's heading as held, "NSX 로그 위치 (p.1)"
    label: str                    # the heading without the page mark
    header: str                   # the table's header line and its rule
    row: str                      # the row as written
    keys: Tuple[str, ...]         # what names the row: file stems, directories, parenthesised names, the component column


@dataclass
class LogPlaceSection:
    kb_id: str
    section: str
    label: str
    text: str
    rows: List[LogPlaceRow]


def asks_log_place(request: str) -> bool:
    """Is the sentence a question about where logs are (a file, a path, a place)? Says nothing about what is named."""
    return bool(_LOG_PLACE_ASKED.search(request or ""))


def _log_place_keys(cells: List[str], component_column: bool) -> Tuple[str, ...]:
    """The words one row of the note's table is known by: the stem of each file and the directories above it (vpxd.log in
    vpxd/ -> vpxd), the whole path, the identifiers in the parentheses (hostd, FDM, STS), and, where the first column is the
    component, its name ("nsx manager")."""
    keys: List[str] = []

    def add(word: str) -> None:
        word = re.sub(r"\.log$", "", word.strip().lower().strip(".,:;()[]"))
        if len(word) >= 3 and word not in _LOG_PLACE_GENERIC and word not in keys:
            keys.append(word)
    text = " | ".join(cells)
    for path in _LOG_PLACE_PATH.findall(text):
        path = path.rstrip(".,;)").rstrip("/")
        add(path)
        parts = [p for p in path.split("/") if p]
        for part in (parts[2:] if len(parts) > 2 else []):
            add(part)
    # A bare file name beside a path in the same cell ("/var/log/shell.log, auth.log"); a description's "vmkernel.log" is no key.
    for cell in cells:
        if _LOG_PLACE_PATH.search(cell):
            for stem in re.findall(r"(?<![\w./-])([A-Za-z][\w-]*)\.log\b", cell):
                add(stem)
    for inside in re.findall(r"\(([^()]*)\)", text):
        for word in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", inside):
            if word.islower() or word.isupper():
                add(word)
    if component_column and cells:
        add(cells[0])
        # "ESXi 트랜스포트 노드": the Korean part alone names it too ("트랜스포트 노드 로그 위치").
        korean = re.sub(r"^[A-Za-z0-9._-]+\s+", "", cells[0].strip())
        if korean != cells[0].strip() and re.search(r"[가-힣]", korean):
            add(korean)
    return tuple(keys)


def parse_log_places(sections: Iterable[Tuple[str, str, str]]) -> List[LogPlaceSection]:
    """The dictionary, from (document id, heading, text) of the held sections: every "로그 위치" section of an operations note
    with its table rows and their keys."""
    out: List[LogPlaceSection] = []
    for kb_id, heading, text in sections:
        if not str(kb_id).startswith("opsnote") or not _LOG_PLACE_SECTION.search(heading or ""):
            continue
        label = re.sub(r"\s*\(p\.\d+\)\s*$", "", heading).strip()
        lines = (text or "").splitlines()
        rows: List[LogPlaceRow] = []
        header = ""
        component_column = False
        for i, line in enumerate(lines):
            if not line.lstrip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if i + 1 < len(lines) and re.fullmatch(r"\s*\|[\s:|-]+\|\s*", lines[i + 1]):
                header = line.strip() + "\n" + lines[i + 1].strip()
                component_column = bool(re.search(r"구성\s*요소|component", cells[0], re.I))
                continue
            if re.fullmatch(r"\s*\|[\s:|-]+\|\s*", line) or not header:
                continue
            rows.append(LogPlaceRow(heading, label, header, line.strip(), _log_place_keys(cells, component_column)))
        out.append(LogPlaceSection(str(kb_id), heading, label, text, rows))
    return out


def _log_place_text(request: str) -> str:
    """The sentence as the keys are looked for in it: lower case, "hostd.log" as "hostd"."""
    return re.sub(r"\.log\b", "", (request or "").lower())


def _log_place_in(key: str, text: str) -> bool:
    """Whole-word presence of a key; a hyphen may be a space ("vsphere ui") and a slash path is matched as written."""
    for form in {key, key.replace("-", " "), key.replace("_", " ")}:
        if re.search(rf"(?<![a-z0-9_/-]){re.escape(form)}(?![a-z0-9_-])", text):
            return True
    return False


def log_places_named(request: str, places: List[LogPlaceSection]) -> Tuple[List[Tuple[LogPlaceSection, List[LogPlaceRow]]], List[str]]:
    """(the rows of the dictionary the sentence names, by section, and the words that named them)."""
    text = _log_place_text(request)
    hit_sections: List[Tuple[LogPlaceSection, List[LogPlaceRow]]] = []
    words: List[str] = []
    for place in places:
        rows = []
        for row in place.rows:
            named = [k for k in row.keys if _log_place_in(k, text)]
            if named:
                rows.append(row)
                for k in named:
                    if not any(k in w or w in k for w in words):
                        words.append(k)
        if rows:
            hit_sections.append((place, rows))
    return hit_sections, words


class MemoryStore:
    """Where the knowledge base keeps its sections and inverted index: this process's memory (#48 R1).

    The read path of KnowledgeBase asks this object through the methods below and never touches the containers,
    so a store that keeps them on disk (#48 R2) can stand in with the same methods. Positions are global and stable
    in load order: section(p - 1) is the section loaded before section(p), as the paging code expects.

    The build path (_read_cache, _build, _index, the Korean sidecars, the link markers) still fills the containers
    through the KnowledgeBase properties `sections`, `_postings` and `_by_id`; scripts, tests and the Ops VKS module
    read them too. The read path makes no full scan: `headings_ending` and `any_text_contains` are the two it
    needed, and a disk store answers them from its file (#48 R2, kb_store.py).
    """

    def __init__(self) -> None:
        self.sections: List[Section] = []
        self.postings_map: Dict[str, Dict[int, float]] = defaultdict(dict)
        self.by_id: Dict[str, List[int]] = defaultdict(list)

    def count(self) -> int:
        """How many sections are held."""
        return len(self.sections)

    def section(self, position: int) -> Section:
        """The section at a position. List indexing, as before: -1 is the last one."""
        return self.sections[position]

    def all_sections(self) -> List[Section]:
        """Every section in load order (a full scan; see the class note)."""
        return self.sections

    def position_of(self, section: Section) -> int:
        """The position of this section object; ValueError when it is not held."""
        return self.sections.index(section)

    def positions(self, doc_id: str) -> List[int]:
        """The positions of a document's sections in order, [] when it is not held. Never adds the id."""
        return self.by_id.get(doc_id) or []

    def has(self, doc_id: str) -> bool:
        """Whether the document is held."""
        return doc_id in self.by_id

    def doc_ids(self) -> Iterable[str]:
        """Every document id, in load order."""
        return self.by_id.keys()

    def postings(self, term: str) -> Dict[int, float]:
        """{position: BM25 weight} of the sections that hold the term, {} when none does."""
        return self.postings_map.get(term, {})

    def df(self, term: str) -> int:
        """How many sections hold the term."""
        return len(self.postings_map.get(term, {}))

    def headings_ending(self, suffix: str) -> List[Tuple[int, Section]]:
        """(position, section) of the sections whose heading ends with `suffix` (a page mark "(p.N)"), in order."""
        return [(p, s) for p, s in enumerate(self.sections) if s.heading.endswith(suffix)]

    def any_text_contains(self, needle: str) -> bool:
        """Whether any section's text or English original holds `needle` (already lower-case)."""
        return any(needle in s.text.lower() or needle in s.english.lower() for s in self.sections)


# One built index per (folder, fingerprint) in this process. The gateway builds
# a copy of this server for every workload domain (FLEET_SDDC_MANAGERS), and
# each copy loaded the same documents again: about 250-300 MB per copy against
# the service's MemoryMax=3G (structure review 2026-10-16). The index is only
# read after load, and what it holds depends on nothing but the folder's files
# (the Korean sidecars come from the same archives), so instances share it.
# Read-only after load: anything that changes these objects later changes every
# fleet copy's answers too.
_SHARED: Dict[Tuple[str, str], Dict[str, Any]] = {}
# 4: the weights are kept whole and each section's index words come back with it (#48). A version-3 cache, written
# rounded, is not read: the first start after the update builds the index again and writes version 4.
# 5: read_titles (#655 K-33); a version-4 cache has none, and would leave the two rules below without them.
_CACHE_VERSION = 5
_SHARED_LOCK = threading.Lock()
_SHARED_FIELDS = ("store", "documents", "archives", "skipped",
                  "pre_translated", "condensed", "bytes_read", "_korean", "_advisory_docs", "read_titles")


class KnowledgeBase:
    """Public Broadcom KB articles, read from tar files on this server.

    Not a registered external service: a directory on this server. It is read once
    at startup, only the index is held in memory, and nothing is unpacked to disk.
    """

    def __init__(self, source: str = "", min_score: float = 12.0,
                 excerpt_chars: int = 450, translate: str = "kb") -> None:
        # 한국어 사이드카: {kb_id: {heading: 한국어 본문}}. 색인이 끝난 뒤
        # 본문을 갈아끼우고, 그 문서는 "이미 한국어" 로 표시한다.
        # {kb id: {section name: Korean text, or a list -- one per chunk}}
        self._korean: Dict[str, Dict[str, Any]] = {}
        self.pre_translated: set = set()
        # 핵심만 추려 실은 문서. 답의 headline 에 "(핵심)" 을 붙인다.
        self.condensed: set = set()
        # {kb id: title} of every member put in as Markdown, read off its first "# " line (#682, #655 K-33). That is most of
        # the bundle, not only the add-on articles the row names: 1,949 members of kb/vcenter and 1,431 of kb/nsx on
        # 2026-11-26 (review R804-4) -- KB articles and manual pages alike. Their indexed
        # title stays "kb-<n>": taken as the title everywhere, the Edge deploy-failure titles (BGP, Tier-1, certificate) and
        # the titles' words in the rerank moved eleven kb-line and route answers, most to worse pages (N04/N05 KB 369034 ->
        # 381511, N30 KB 434080 -> 314619, N31 p.2773 -> p.8458, K19 p.2623 -> p.2583 ...). Only the two rules that ask what an
        # article is about read it: is_error_article and names_subject, which passed over these articles as "kb-<n>".
        self.read_titles: Dict[str, str] = {}
        # True after answer() withheld a page that never names the subject asked (see
        # _misses_subject): the caller then says "not found" rather than routing the sentence
        # to a list ("NSX Edge syslog 서버 위치 설정 방법" became a transport-node count).
        # Read by the NSX query path (query.py: a sentence that also matches a route is a miss,
        # not that list). The vCenter path has no reader on purpose: it answers every document
        # miss that carries no explicit `query` with NOT_FOUND already, withheld or not (#326).
        # The two kb.py copies stay identical, so the flag is set in both.
        self.withheld = False
        """Prepare an empty knowledge base.

        Args:
            source: Directory holding .tar/.tar.gz files (loose text files in
                that directory are read too). Empty disables the feature.
            min_score: A search hit below this score is treated as no hit, so
                an unrelated question falls through to the API path instead of
                being answered from a barely-matching document. BM25 scores,
                so the useful range depends on the corpus -- run
                scripts/kb-check.py and look at the scores of answers you know
                are right before changing it.
            excerpt_chars: How much of a section to quote back. Keep it well
                under the platform's response cap.
        """
        self.source = (source or "").strip()
        self.min_score = float(min_score)
        self.excerpt_chars = int(excerpt_chars)
        self.translate = (translate or "kb").strip().lower()
        self.translate_cap = _scaled_chars(int(os.getenv("NSX_KB_TRANSLATE_CHARS", "650")))
        # "KB 344682 전문 보여줘": the whole article in one answer, up to NSX_KB_FULL_CHARS (issue #94 item 5;
        # 10-27 the first page came and "나머지 보여줘" took four presses). 0 (the default) keeps the paging --
        # the platform cuts a turn near 3 KB on the 4K profile, so this is for the 16K profile, set by the admin.
        self.full_chars = _scaled_chars(int(os.getenv("NSX_KB_FULL_CHARS", "0") or 0))
        self._full_asked = False
        # The match line under a document headline (NSX_KB_MATCH_LABEL=off
        # hides it).
        self.match_label = os.getenv("NSX_KB_MATCH_LABEL", "on").strip().lower() not in ("off", "0", "false", "no")
        # NSX_KB_SHAPE=rich: 16K 화면용 다듬기(enrich_lines). 4K 는 flat.
        self.shape = os.getenv("NSX_KB_SHAPE", "flat").strip().lower()
        self.rich = self.shape in ("rich", "prose")
        # NSX_KB_READABLE=on: blank lines between items and emoji on note labels (readable_lines).
        self.readable = os.getenv("NSX_KB_READABLE", "off").strip().lower() in ("on", "1", "true", "yes")
        # 답 아래 "이어서 물어볼 것" 에 미리 떼어 두는 자리. 기본은 0 --
        # 미리 떼면 문장 경계에서 반올림돼 뗀 것보다 훨씬 많이 잃는다
        # (52자를 뗐더니 본문이 262자에서 92자로 줄었다). 제안은 봉투를
        # 줄여서 생긴 자리에 들어간다. 그래도 자리가 모자라면 제안이 빠진다.
        self.suggest_reserve = _scaled_chars(int(os.getenv("NSX_KB_SUGGEST_CHARS", "0")))
        # The opening page of a document answer, smaller than a continuation page: on 159 (F4 Q1, KB
        # 376473 Resolution, 10-23) gemma 26B at 16K went silent twice after the full 2,000-char page and
        # the rest is one "나머지 보여줘" away. It still reads on into the next section within this cap
        # (fill); what other sections the full page held gets a pointer line (_point_to_dropped).
        # Cut at a step or paragraph boundary. 0 turns it off (the page as before).
        # On by default for the 16K layout (prose, the layout 159 runs) -- the env file there predates
        # this setting -- and off for the 4K layout, whose page is already the cap.
        self.first_page = _scaled_chars(int(os.getenv("NSX_KB_FIRST_PAGE_CHARS", "1500" if self.shape == "prose" else "0")))
        # The cap of the whole answer while answer() builds a shortened opening page: the link and
        # the bold titles follow the profile (16K), not the short page's own cap; the summary
        # waits for the next page (admin decision on #19, 10-23). 0 outside answer().
        self._full_cap = 0
        self._no_summary = False
        # 제안을 통째로 끄는 스위치. 4K 창에서 답이 죽을 때, 꼬리가 원인인지
        # 본문이 원인인지 재빌드 없이 가르기 위한 것이다.
        self.suggest = os.getenv("NSX_KB_SUGGEST", "on").strip().lower() not in (
            "0", "off", "false", "no")
        self.store = MemoryStore()
        # holds_advisories() keeps its answer here; a disk store carries it (#48 R2).
        self._advisory_docs: Optional[bool] = None
        self.archives: List[str] = []
        self.documents: int = 0
        self.skipped: int = 0
        self._loaded = False
        self.bytes_read = 0
        self.load_seconds = 0.0
        self.error = ""

    # The containers live in `self.store` (#48 R1). These properties keep the old names for the build path,
    # scripts, tests and the Ops VKS module; the read path calls the store's methods.
    def _own_store(self) -> MemoryStore:
        """A MemoryStore this instance alone holds, carrying the containers it had: assigning one of them replaces
        the store and never changes a store another instance shares through _SHARED (#583 QA P3-2; before R1 an
        assignment rebound only this instance's attribute). A disk store is read-only: a fresh memory store then."""
        old, new = self.store, MemoryStore()
        if isinstance(old, MemoryStore):
            new.sections, new.postings_map, new.by_id = old.sections, old.postings_map, old.by_id
        self.store = new
        return new

    @property
    def sections(self) -> List[Section]:
        return self.store.sections

    @sections.setter
    def sections(self, value: List[Section]) -> None:
        self._own_store().sections = value

    @property
    def _postings(self) -> Dict[str, Dict[int, float]]:
        return self.store.postings_map

    @_postings.setter
    def _postings(self, value: Dict[str, Dict[int, float]]) -> None:
        self._own_store().postings_map = value

    @property
    def _by_id(self) -> Dict[str, List[int]]:
        return self.store.by_id

    @_by_id.setter
    def _by_id(self, value: Dict[str, List[int]]) -> None:
        self._own_store().by_id = value

    # ------------------------------------------------------------------ load
    # ----------------------------------------------------------------- cache
    def _fingerprint(self) -> str:
        """What the index was built from: every file's name, size and mtime.

        Returns:
            A short string that changes whenever a file in `source` is added,
            removed, or rewritten. Cheap to compute -- it never opens a file.
        """
        # The extraction code is part of what the index was built from. A
        # build that changes how text is laid out has to rebuild, or the fix
        # ships and nothing changes -- the reflow fix did exactly that on the
        # demo server.
        parts = [f"format:{INDEX_FORMAT}"]
        for entry in sorted(os.listdir(self.source)):
            path = os.path.join(self.source, entry)
            # Do not count the cache file itself. Counting it changes the
            # fingerprint as soon as the cache is written, so the next start
            # rebuilds again. It did.
            if entry.startswith("."):
                continue
            if os.path.isfile(path):
                stat = os.stat(path)
                parts.append(f"{entry}:{stat.st_size}:{int(stat.st_mtime)}")
        return "|".join(parts)

    def _cache_path(self) -> str:
        """Where the built index is kept between restarts."""
        return (os.getenv("NSX_KB_CACHE")
                or os.path.join(self.source, ".kb-index.json"))

    def _read_cache(self, fingerprint: str) -> bool:
        """Restore the index from disk when it still matches the files.

        JSON, not pickle. A cache file is something an operator can drop in a
        directory, and unpickling one would be running whatever it contains.

        Args:
            fingerprint: The current `_fingerprint()`; a cache built from
                anything else is ignored.

        Returns:
            True when the index was restored and the archives need not be read.
        """
        path = self._cache_path()
        try:
            with open(path, encoding="utf-8") as handle:
                blob = json.load(handle)
        except (OSError, ValueError):
            return False
        if blob.get("fingerprint") != fingerprint or blob.get("version") != _CACHE_VERSION:
            return False
        try:
            self.sections = [Section(kb_id=row[0], title=row[1], heading=row[2],
                                     text=row[3], source=row[4])
                             for row in blob["sections"]]
            # Positions are stored as JSON numbers. As keys they would come
            # back as strings and restoring would call int() once per token,
            # eating the whole benefit.
            self._postings = defaultdict(dict, {
                token: dict(pairs) for token, pairs in blob["postings"].items()})
            # Each section's index words, as the build left them (#48): every word the build counted for a section
            # has a posting there, so they come back from the postings instead of doubling the file. The build's
            # order is not kept; every reader takes them as a set.
            words: List[List[str]] = [[] for _ in self.sections]
            for token, pairs in self._postings.items():
                for position in pairs:
                    words[position].append(token)
            for section, own in zip(self.sections, words):
                section.tokens = own
            self.documents = int(blob["documents"])
            self._by_id = defaultdict(list)
            for position, section in enumerate(self.sections):
                self._by_id[section.kb_id].append(position)
            self.archives = list(blob.get("archives") or [])
            self.skipped = int(blob.get("skipped") or 0)
            self.pre_translated = set(blob.get("pre_translated") or [])
            self.condensed = set(blob.get("condensed") or [])
            self.read_titles = dict(blob.get("read_titles") or {})
            self.bytes_read = int(blob.get("bytes") or 0)
        except (KeyError, TypeError, ValueError, IndexError):
            self.sections, self._postings = [], defaultdict(dict)
            return False
        log.info("knowledge base: restored %d sections from %s",
                 len(self.sections), path)
        return True

    def _write_cache(self, fingerprint: str) -> None:
        """Save the built index. A read-only directory is not an error."""
        path = self._cache_path()
        blob = {
            "version": _CACHE_VERSION,
            "fingerprint": fingerprint,
            "documents": self.documents,
            "archives": self.archives,
            "skipped": self.skipped,
            "bytes": self.bytes_read,
            # 캐시에서 되살릴 때도 "이미 한국어" 표시가 살아 있어야 한다.
            # 없으면 한국어를 다시 번역하라고 시켜 턴이 죽는다.
            "pre_translated": sorted(self.pre_translated),
            "condensed": sorted(self.condensed),
            "read_titles": dict(sorted(self.read_titles.items())),
            "sections": [[s.kb_id, s.title, s.heading, s.text, s.source]
                         for s in self.sections],
            # The weights as built, not rounded: rounded to 4 places a start from the cache ranked differently from
            # the build that wrote it -- 6 of 660 vCenter answers and 3 of NSX (#48, admin QA on #588). A float
            # goes through JSON exactly (repr round-trips).
            "postings": {token: [[position, weight]
                                 for position, weight in postings.items()]
                         for token, postings in self._postings.items()},
        }
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as handle:
                json.dump(blob, handle, ensure_ascii=False)
            os.replace(path + ".tmp", path)
        except OSError as exc:
            log.info("knowledge base: no cache written (%s)", exc)

    def load(self) -> "KnowledgeBase":
        """Read every archive under `source` and build the index.

        Returns:
            self, so a caller can construct and load in one expression. A
            missing or empty directory is not an error: the knowledge base
            simply stays empty and `available()` reports False.
        """
        started = time.time()
        if not self.source:
            self._loaded = True
            return self
        try:
            return self._load(started)
        except Exception as exc:                       # noqa: BLE001
            # Documents are a side feature. An exception here that stops
            # startup takes the vCenter queries down with it. In the field the
            # service account could not read /opt/kb and the server restarted
            # in a loop. Failing to read the documents and failing to start are
            # accidents of very different size.
            self.error = f"{type(exc).__name__}: {exc}"
            # Its own empty store: emptying a store shared through _SHARED emptied every instance (#583 QA P3-2).
            self.store = MemoryStore()
            self._loaded = True
            self.load_seconds = round(time.time() - started, 2)
            log.error("knowledge base disabled -- %s (%s). The server keeps "
                      "running without it.", self.error, self.source)
            return self

    def _load(self, started: float) -> "KnowledgeBase":
        """The body of load(); every failure in here is caught by load()."""
        if not os.path.isdir(self.source):
            log.warning("NSX_KB_SOURCE %s is not a directory", self.source)
            self._loaded = True
            return self
        if not os.access(self.source, os.R_OK | os.X_OK):
            # A common accident, so the message carries the fix.
            raise PermissionError(
                f"{self.source} is not readable by the service account. "
                f"chown/chmod it, or point NSX_KB_SOURCE somewhere readable")
        # With thousands of articles, unpacking and indexing costs seconds on
        # every start. Air-gapped sites restart the service often when
        # something is wrong, so reuse the previous index whenever the files
        # are unchanged.
        fingerprint = self._fingerprint()
        key = (os.path.realpath(self.source), fingerprint)
        # Held across the build so two copies starting together build once.
        with _SHARED_LOCK:
            shared = _SHARED.get(key)
            if shared is not None:
                for name in _SHARED_FIELDS:
                    setattr(self, name, shared[name])
                self._loaded = True
                self.load_seconds = round(time.time() - started, 2)
                log.info("knowledge base: %d sections shared with an earlier instance (%s)",
                         len(self.sections), self.source)
                return self
            self._build(fingerprint, started)
            if self.sections:
                _SHARED[key] = {name: getattr(self, name) for name in _SHARED_FIELDS}
            return self

    def _strip_summary_markers(self) -> None:
        """Drop the "[Summary of KB 368913 -- full article: …]" marker that
        opens every section of a summary article (addon-snapshot-cid). Left
        in, it was the first "sentence" of Issue/Cause/Resolution, so the
        summary lines showed the marker and an ellipsis (157, 2026-10-20).
        Done after the cache is read so no re-index is needed."""
        for section in self.sections:
            if "[Summary of" in section.text:
                section.text = _SUMMARY_MARKER.sub("", section.text).lstrip()
            if section.english and "[Summary of" in section.english:
                section.english = _SUMMARY_MARKER.sub("", section.english).lstrip()

    def _store_path(self) -> str:
        """Where the disk store is kept, or "" for the in-memory one (NSX_KB_STORE=disk turns it on, #48 R2).

        NSX_KB_STORE_PATH, or beside the JSON cache ("<cache>.store.sqlite"): the cache is where the service may write
        (/var/lib/brcm-mcp on the VM), while the document folder is the deployment's and may be read-only."""
        if os.getenv("NSX_KB_STORE", "memory").strip().lower() != "disk":
            return ""
        return os.getenv("NSX_KB_STORE_PATH") or os.path.splitext(self._cache_path())[0] + ".store.sqlite"

    def _build(self, fingerprint: str, started: float) -> None:
        """Open the disk store when it was written from these files; otherwise load in memory as before and, with the
        disk store on, write it and answer from it (#48 R2). A disk store that cannot be written or opened leaves the
        knowledge base in memory, with one log line."""
        path = self._store_path()
        if path:
            from . import kb_store
            store = kb_store.open_current(path, fingerprint)
            if store is not None:
                self.store = store
                kb_store.apply_side(self, store)
                self._loaded = True
                self.load_seconds = round(time.time() - started, 2)
                log.info("knowledge base: %d sections from the disk store %s", store.count(), path)
                return
        # A build starts on a store of its own: a second load() appended to the store it had, which _SHARED may
        # have given other instances too (41 sections became 83, #583 QA).
        self.store = MemoryStore()
        self._build_memory(fingerprint, started)
        if path and self.store.count():
            from . import kb_store
            try:
                self._advisory_docs = self.holds_advisories()
                written = kb_store.write(self, path, fingerprint)
                store = kb_store.open_current(path, fingerprint)
            except (OSError, sqlite3.Error) as exc:
                log.warning("knowledge base: disk store %s not written (%s); answering from memory", path, exc)
                return
            if store is not None:
                self.store = store
                log.info("knowledge base: disk store %s written (%s)", path, written)

    def _build_memory(self, fingerprint: str, started: float) -> None:
        """Restore the index from the cache file, or read every archive."""
        # 캐시는 영어다. 되살린 뒤 사이드카를 다시 읽어 한국어를 얹는다.
        if self._read_cache(fingerprint):
            self._read_sidecars()
            self._apply_korean()
            self._strip_summary_markers()
            self._loaded = True
            self.load_seconds = round(time.time() - started, 2)
            return

        total = 0
        for entry in sorted(os.listdir(self.source)):
            path = os.path.join(self.source, entry)
            if not os.path.isfile(path) or entry.startswith("."):
                continue
            if entry.lower().endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2")):
                total += self._read_tar(path, total)
                self.archives.append(entry)
            elif entry.lower().endswith(TEXT_SUFFIXES + PDF_SUFFIXES):
                with open(path, "rb") as handle:
                    data = handle.read(MAX_MEMBER_BYTES)
                total += len(data)
                self._add_document(entry, data, entry)
        self.bytes_read = total
        # 색인 전에 링크 표식을 없앤다. 표식이 남은 채 토큰화되면 제어문자가
        # 색인에 들어가고, 화면에도 새어 나간다.
        self._resolve_links()
        self._index()
        self._strip_summary_markers()
        # 캐시에는 **영어 원문**을 저장한다. 한국어로 바꾼 뒤에 저장하면
        # 다음 기동 때 그 한국어로 색인이 만들어져 검색 순위가 달라진다
        # -- 실제로 한 문서가 검색에서 통째로 사라졌다.
        self._write_cache(fingerprint)
        # 사용자가 보는 본문만 한국어로 바꾼다. 색인과 캐시는 영어 그대로.
        self._apply_korean()
        self._loaded = True
        self.load_seconds = round(time.time() - started, 2)
        # With many documents this line explains the startup time. Air-gapped
        # customers load hundreds at once, so a slowdown has to be visible
        # where it happens.
        log.info("knowledge base: %d documents, %d sections, %.1f MB, %.2fs, from %s",
                 self.documents, len(self.sections), total / (1024 * 1024),
                 self.load_seconds, ", ".join(self.archives) or self.source)

    def _read_tar(self, path: str, seen_bytes: int) -> int:
        """Read one archive in memory, skipping anything unsafe or oversized.

        Args:
            path: The archive on disk.
            seen_bytes: Bytes already read from earlier archives, so the total
                budget spans the whole knowledge base.

        Returns:
            How many bytes this archive contributed.
        """
        used = 0
        try:
            with tarfile.open(path, "r:*") as archive:
                for index, member in enumerate(archive):
                    if index >= MAX_MEMBERS or seen_bytes + used > MAX_TOTAL_BYTES:
                        log.warning("%s: stopped early at the size limit", path)
                        break
                    name = member.name
                    # Path escapes and special files are rejected on the name
                    # alone. Reading is memory-only so nothing can be
                    # overwritten, but a strange archive does not get into the
                    # index either.
                    if (not member.isfile() or name.startswith("/")
                            or ".." in name.split("/")):
                        self.skipped += 1
                        continue
                    if member.size > MAX_MEMBER_BYTES:
                        self.skipped += 1
                        continue
                    if _is_korean_sidecar(name):
                        handle = archive.extractfile(member)
                        if handle is not None:
                            data = handle.read(MAX_MEMBER_BYTES)
                            used += len(data)
                            self._add_korean(name, data)
                        continue
                    if not name.lower().endswith(TEXT_SUFFIXES + PDF_SUFFIXES):
                        self.skipped += 1
                        continue
                    handle = archive.extractfile(member)
                    if handle is None:
                        self.skipped += 1
                        continue
                    data = handle.read(MAX_MEMBER_BYTES)
                    used += len(data)
                    self._add_document(name, data, os.path.basename(path))
        except (tarfile.TarError, OSError) as exc:
            log.warning("cannot read %s: %s", path, exc)
        return used

    def _add_korean(self, name: str, data: bytes) -> None:
        """사이드카 하나를 읽어 둔다. 적용은 색인이 다 끝난 뒤에 한다.

        Args:
            name: `ko/kb-318352.json` 같은 멤버 이름.
            data: JSON 바이트. {절 이름: 한국어 본문}. 긴 절은 색인에서
                여러 조각으로 나뉘므로 본문 대신 조각 순서대로 목록을 줄 수
                있다: {"Resolution": ["첫 조각", "둘째 조각"]}.
        """
        stem = os.path.basename(name).rsplit(".", 1)[0].strip()
        try:
            blob = json.loads(data.decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            log.warning("korean sidecar %s is not readable JSON", name)
            return
        if not isinstance(blob, dict):
            return
        # "_condensed": true 는 이 한국어가 원문 전체가 아니라 핵심만
        # 추린 것이라는 표시다. 4K 모델이 긴 한국어를 옮겨 적다가 글자를
        # 틀리므로 짧게 싣는데, 짧게 실었다는 사실은 화면에 밝혀야 한다.
        if blob.get("_condensed"):
            self.condensed.add(stem)
        rows: Dict[str, Any] = {}
        for key, value in blob.items():
            if str(key).startswith("_"):
                continue
            if isinstance(value, str) and value.strip():
                rows[str(key).strip()] = value
            elif (isinstance(value, list) and value
                  and all(isinstance(v, str) and v.strip() for v in value)):
                rows[str(key).strip()] = list(value)
        if rows:
            self._korean.setdefault(stem, {}).update(rows)

    def _read_sidecars(self) -> None:
        """tar 에서 한국어 사이드카만 다시 읽는다.

        캐시로 색인을 되살린 경로에서는 tar 를 훑지 않으므로 사이드카도
        읽히지 않는다. 그 길로 오면 답이 영어로 나간다.
        """
        if not self.source or self._korean:
            return
        paths = []
        if os.path.isdir(self.source):
            paths = [os.path.join(self.source, n)
                     for n in sorted(os.listdir(self.source))]
        elif os.path.isfile(self.source):
            paths = [self.source]
        for path in paths:
            # 디렉터리에 is_tarfile 을 걸면 IsADirectoryError 로 죽는다.
            if not os.path.isfile(path) or not tarfile.is_tarfile(path):
                continue
            try:
                with tarfile.open(path, "r:*") as archive:
                    for member in archive:
                        if not member.isfile() or not _is_korean_sidecar(member.name):
                            continue
                        handle = archive.extractfile(member)
                        if handle is not None:
                            self._add_korean(member.name,
                                             handle.read(MAX_MEMBER_BYTES))
            except (tarfile.TarError, OSError) as exc:
                log.warning("cannot read sidecars from %s: %s", path, exc)

    def _apply_korean(self) -> None:
        """한국어 본문을 절에 갈아끼운다.

        검색 토큰은 영어 그대로 둔다 -- 색인은 영어 낱말로도 걸려야 하고,
        한국어 질문은 이미 `expand_korean` 이 다룬다. 바뀌는 것은 사용자가
        보는 본문뿐이다.

        본문이 이미 한국어인 문서는 `pre_translated` 에 넣어, 모델에게
        "번역해라" 대신 "그대로 붙여넣어라" 라고 말하게 한다.
        """
        if not self._korean:
            return
        swapped = 0
        # A long section is indexed as several chunks under one heading
        # (KB 344682 has three "Resolution" chunks). One string for the
        # heading lands on every chunk, so a page of two chunks showed the
        # same Korean twice. A list gives each chunk its own text, in order;
        # a list that does not match the chunk count leaves that heading in
        # English rather than put text under the wrong chunk (2026-10-23).
        chunks: Dict[Tuple[str, str], int] = defaultdict(int)
        for section in self.sections:
            if section.kb_id in self._korean:
                chunks[(section.kb_id, section.heading or "(intro)")] += 1
        nth: Dict[Tuple[str, str], int] = defaultdict(int)
        mismatched = set()
        for section in self.sections:
            rows = self._korean.get(section.kb_id)
            if not rows:
                continue
            key = (section.kb_id, section.heading or "(intro)")
            korean = rows.get(key[1])
            if not korean:
                continue
            index = nth[key]
            nth[key] += 1
            if isinstance(korean, list):
                if len(korean) != chunks[key]:
                    mismatched.add((key, len(korean), chunks[key]))
                    continue
                korean = korean[index]
            section.english = section.text
            section.text = korean.strip()
            self.pre_translated.add(section.kb_id)
            swapped += 1
        for (kb_id, heading), given, found in sorted(mismatched):
            log.warning("korean sidecar %s: %r has %d chunk(s), the sidecar "
                        "lists %d; left in English", kb_id, heading, found, given)
        if swapped:
            log.info("korean sidecars: %d sections in %d articles served "
                     "in Korean", swapped, len(self.pre_translated))
        else:
            # 조용히 실패하면 서버는 "번역해라" 로 되돌아가고, 4K 창에서는
            # 그 턴이 죽는다. 화면에는 "An error has occurred" 만 뜬다.
            # 파일은 읽혔는데 한 절도 못 바꿨다는 것은 대개 절 이름이
            # 안 맞는 경우다. 무엇과 맞춰야 하는지 로그에 적어 둔다.
            log.warning(
                "korean sidecars: read %d article(s) but matched no section; "
                "check the section names against the document headings "
                "(articles: %s)", len(self._korean),
                ", ".join(sorted(self._korean)[:5]) or "none")

    def _add_document(self, name: str, data: bytes, source: str) -> None:
        """Extract one file's text and split it into indexed sections.

        Args:
            name: Member name; its stem becomes the KB id shown to the user.
            data: Raw bytes.
            source: The archive (or file) this came from, reported with hits.
        """
        title, text = _extract_text(name, data)
        if not text.strip():
            self.skipped += 1
            return
        stem = os.path.basename(name).rsplit(".", 1)[0]
        kb_id = stem.strip()
        if title and name.lower().endswith((".md", ".markdown")):
            self.read_titles[kb_id] = title
            title = ""
        title = title or kb_id
        self.documents += 1
        for heading, body in self._split_sections(text):
            body = body.strip()
            if len(body) < 40:            # a heading alone answers nothing
                continue
            if heading in BOILERPLATE_HEADINGS:
                continue
            # Split long sections. In the field one ESXi build-number table was
            # a single section, and it carried so many words that it won every
            # question.
            for piece in _chunk(body, MAX_SECTION_CHARS):
                self.sections.append(Section(kb_id=kb_id, title=title,
                                             heading=heading, text=piece,
                                             source=source))

    @staticmethod
    def _split_sections(text: str) -> List[Tuple[str, str]]:
        """Split heading-marked text into (heading, body) pairs.

        Args:
            text: Plain text where headings are lines starting with "## ".

        Returns:
            One pair per section, with a leading unheaded part kept under an
            empty heading. A document with no headings comes back as a single
            pair.
        """
        out: List[Tuple[str, str]] = []
        heading = ""
        buffer: List[str] = []

        def flush() -> None:
            # Blank and marker-only lines ("## ", "\xa0") are page chrome
            # that ended up in the excerpt as a run of empty lines and a
            # stray "No". Keep the words, drop the rest.
            body = "\n".join(line.rstrip() for line in buffer)
            body = re.sub(r"[ \t\xa0]+\n", "\n", body)
            body = re.sub(r"\n{2,}", "\n", body)
            body = re.sub(r"(?m)^\s*#+\s*$\n?", "", body).strip()
            if body:
                out.append((heading, body))

        for line in text.splitlines():
            found = _SECTION_LINE.match(line.strip())
            if found and found.group(1).strip():
                if buffer:
                    flush()
                heading = found.group(1).strip()
                buffer = []
            else:
                buffer.append(line)
        if buffer:
            flush()
        return out

    def article_id_in(self, request: str) -> str:
        """The KB id this sentence names, when the article is actually loaded.

        Calling an article by number is not a similarity problem. "KB 440630 내용
        알려줘" asks for that article, and that article is the answer whatever it
        scores. In the field this question scored 11.08 and was cut by the 12.0
        threshold, 0.9 short.

        Args:
            request: The user's sentence.

        Returns:
            The matching kb_id, or "" when the sentence names no loaded article.
        """
        for number in re.findall(r"\d{4,9}", request or ""):
            for alias in (number, KB_ALIASES.get(number), _KB_ALIASES_BACK.get(number)):
                if not alias:
                    continue
                for candidate in (f"kb-{alias}", alias):
                    if self.store.has(candidate):
                        return candidate
        return ""

    @staticmethod
    def _tag_alias(out: Dict[str, Any], request: str, named: str) -> Dict[str, Any]:
        """Say on the headline that the article opened under another number.

        "KB 2004018" opens kb-313876; a headline reading only "KB 313876"
        looks like the wrong article to the person who typed the old number
        (2026-10-13).
        """
        asked = re.findall(r"\d{4,9}", request or "")
        mine = re.sub(r"\D", "", named or "")
        other = next((n for n in asked if n != mine
                      and (KB_ALIASES.get(n) == mine or _KB_ALIASES_BACK.get(n) == mine)),
                     "")
        if other and isinstance(out, dict) and out.get("headline"):
            out["headline"] = f"{out['headline']} (KB {other} 과 같은 문서)"
        return out

    @staticmethod
    def article_number_in(request: str) -> str:
        """The KB number a sentence names ("KB 456648"), loaded or not.

        `article_id_in` answers only for loaded articles; this one says what
        was asked for, so a miss can be handed to the other server.

        Returns:
            The digits, or "" when the sentence names no article.
        """
        found = _KB_NUMBER.search(request or "")
        if not found:
            return ""
        digits = re.search(r"\d{4,}", found.group(0))
        return digits.group(0) if digits else ""

    # Public lookups for other servers that share this knowledge base (the
    # VKS tool in the Operations server read `_by_id` and `sections`
    # directly; BACKLOG #80). The private names stay as they are.
    def has(self, doc_id: str) -> bool:
        """Is a document with this id (KB number or manual page id) loaded?"""
        return self.store.has(doc_id)

    def sections_of(self, doc_id: str) -> List[Section]:
        """The sections of one document, in order; empty when not loaded."""
        return [self.store.section(p) for p in self.store.positions(doc_id)]

    def first_section(self, doc_id: str) -> Optional[Section]:
        """The opening section of one document, or None when not loaded."""
        parts = self.sections_of(doc_id)
        return parts[0] if parts else None

    def another_ref(self, request: str, shown: str, topic: str = "") -> str:
        """The citation of the best article for this sentence other than `shown` ("KB 344633"), or "".

        "관련 kb 찾아줘" after a document answer asks for MORE documents (#434): the follow-up's search finds the
        article just shown first, and showing it again with a lower 근거 일치도 is no answer.

        Args:
            request: The search sentence.
            shown: The kb_id of the article the person has just been shown.
            topic: The person's own sentence behind `request` (which has "해결 방법 troubleshooting" added). When it
                names no topic ("KB 322249 보여줘"), a candidate must be related to the shown article itself;
                "" means unknown and leaves the search as it was.

        Returns:
            The ref `answer()` opens by ("KB 344633", "VCF 9.1 문서 p.2641"), or "" when no other article matches.
        """
        # Related to the article just shown, not only to the sentence: "KB 322249 보여줘" -> "관련 kb 찾아줘" opened KB 323107,
        # an NFS article, because the sentence has no topic and the next search hit was whatever matched "troubleshooting"
        # (admin QA of #437). Wrong "related" is worse than none, so a candidate must also be among the articles the
        # shown article's own title finds.
        # Only for a sentence with no topic of its own: when the person named one, the candidate matched THEIR words.
        near = self.related_ids(shown) if is_topicless(topic) else []
        for section, _score in self.search(without_negated(request) or request, limit=12):
            if section.kb_id != shown and (not near or section.kb_id in near):
                return self._ref(section.kb_id, section.heading)[0]
        return ""

    def related_ids(self, shown: str, limit: int = 10) -> List[str]:
        """The articles nearest to one article, found by its own title: the ones that may be called related.

        Args:
            shown: The kb_id of the article.
            limit: How many articles (not sections) to keep.

        Returns:
            Their kb_ids in rank order, without `shown`; empty when the article is not loaded.
        """
        first = self.first_section(shown)
        if first is None or not first.title:
            return []
        out: List[str] = []
        for section, _score in self.search(first.title, limit=60):
            if section.kb_id != shown and section.kb_id not in out:
                out.append(section.kb_id)
                if len(out) >= limit:
                    break
        return out

    def related_lines(self, shown: str, limit: int = 2) -> List[str]:
        """"KB 344774 · 제목" lines for the articles nearest to `shown`, to offer when none is opened for the person."""
        out: List[str] = []
        for kb_id in self.related_ids(shown, limit):
            first = self.first_section(kb_id)
            if first is None:
                continue
            ref, title = self._ref(kb_id, first.heading)
            # An article is named by its title; a manual page by its section.
            out.append(f"{ref} · {_clip_title((title if manual_prefix(kb_id) else first.title) or first.title, 120)}")
        return out

    def nearest(self, request: str, limit: int = 2) -> List[str]:
        """이 질문에 가장 가까운 문서 이름들, 되물을 수 있는 형태로.

        답이 없을 때 "찾지 못했습니다" 만 내보내면 대화가 끊긴다. 실제로
        Playground 에서 제안을 눌렀다가 그 문구만 보고 막혔다. 여기서 주는
        줄은 KB 번호를 달고 있어 그대로 다시 물으면 문서 질문으로 라우팅된다.

        Args:
            request: 사용자의 문장.
            limit: 몇 개까지 내줄지.

        Returns:
            "KB 318352 · 제목" 꼴의 줄. 검색이 비면 빈 목록.
        """
        seen, out = set(), []
        # Never offer what the sentence took back ("IPSec VPN 검색하지 마").
        for section, _ in self.search(without_negated(request) or request):
            if section.kb_id in seen:
                continue
            seen.add(section.kb_id)
            # 절 이름을 함께 쓴다. 문서(PDF)는 제목 자리에 파일 이름이 들어
            # 있어서, 절 이름 없이는 "VCF 9.1 문서 · vcf91-replacing-nsx-
            # certificates" 처럼 사람이 읽을 수 없는 줄이 나간다. 절 이름을
            # 주면 쪽번호도 함께 붙어 그대로 되물을 수 있다.
            ref, title = self._ref(section.kb_id, section.heading)
            if not title:
                title = section.title
            out.append(f"{ref} · {_clip_title(title, 120)}")
            if len(out) >= limit:
                break
        return out

    def _resolve_links(self) -> None:
        """본문의 다른-KB 링크를 되물을 수 있는 말로 바꾼다.

        원문에는 다른 문서로 가는 링크가 제목만 남긴 채 문장처럼 섞여 있다.
        모델은 그것을 "관련 KB" 제안으로 만들어 내놓는데, 이 코퍼스의 KB
        링크 614개 중 실제로 갖고 있는 문서는 188개(30.6%)뿐이다. 나머지를
        제안하면 눌렀을 때 "찾지 못했습니다" 로 끝난다 -- Playground 에서
        실제로 그렇게 끝났다.

        href 에 문서 번호가 있으므로 추측할 필요가 없다. 갖고 있는 문서면
        번호를 붙여 되물을 수 있게 하고(번호가 있으면 문서 질문으로 라우팅
        된다), 없으면 없다고 밝힌다.
        """
        held = {re.sub(r"\D", "", section.kb_id) for section in self.sections}
        held.discard("")

        def render(match: "re.Match") -> str:
            number, text = match.group(1), match.group(2).strip()
            if not text:
                return ""
            if number in held:
                return f"{text} (KB {number})"
            return f"{text} ({BROADCOM_KB_URL.format(n=number)})"

        for section in self.sections:
            if _LINK_OPEN in section.text:
                section.text = _LINK_MARK.sub(render, section.text)
            # 표식이 짝을 잃은 경우(잘린 본문 등)까지 확실히 지운다.
            if any(mark in section.text
                   for mark in (_LINK_OPEN, _LINK_MID, _LINK_CLOSE)):
                section.text = re.sub(r"[\x00\x01\x02]", "", section.text)

    def _index(self) -> None:
        """Build the inverted index over sections, scored BM25-style.

        Length normalisation is the point of this function. Counting raw frequency
        lets a word-rich section win every question: an ESXi build-number table took
        first place for both "업그레이드 순서" and "Fleet Management Appliance". That
        the table answered neither could only be found by opening it -- a quietly
        wrong answer.
        """
        K1, B = BM25_K1, BM25_B
        frequency: Dict[str, int] = defaultdict(int)
        outside: Dict[str, int] = defaultdict(int)       # the same count over the OUTSIDE_STATISTICS books
        per_section: List[Dict[str, float]] = []
        lengths: List[float] = []
        for position, section in enumerate(self.sections):
            self._by_id[section.kb_id].append(position)
            counts: Dict[str, float] = defaultdict(float)
            body = tokenize(_index_text(section.text))
            for token in body:
                counts[token] += 1.0
            # Title and heading count heavier than the body: the words a person
            # searches for are there.
            for token in tokenize(f"{section.title} {section.heading}"):
                counts[token] += 4.0
            for token in tokenize(section.kb_id):
                counts[token] += 6.0
            section.tokens = list(counts)
            per_section.append(counts)
            lengths.append(float(max(1, len(body))))
            counted = outside if section.kb_id.startswith(OUTSIDE_STATISTICS) else frequency
            for token in counts:
                counted[token] += 1
        own = [length for section, length in zip(self.sections, lengths)
               if not section.kb_id.startswith(OUTSIDE_STATISTICS)] or lengths
        total = max(1, len(own))
        average = sum(own) / total
        for position, counts in enumerate(per_section):
            norm = K1 * (1 - B + B * lengths[position] / average)
            for token, count in counts.items():
                # A word only the books have is counted over every section, books included: its count against `total`, which
                # leaves the books out, went past it in a small folder, and the negative weight lost the page (#1194).
                seen, among = (frequency[token], total) if token in frequency else (outside[token], len(self.sections))
                idf = math.log(1.0 + (among - seen + 0.5) / (seen + 0.5))
                self._postings[token][position] = idf * count * (K1 + 1) / (count + norm)

    # ---------------------------------------------------------------- search
    def available(self) -> bool:
        """True when at least one section was indexed."""
        return bool(self.store.count())

    def holds_advisories(self) -> bool:
        """Does this knowledge base hold an article about one security advisory (a title with a VMSA id)?"""
        if getattr(self, "_advisory_docs", None) is None:
            self._advisory_docs = any(_ADVISORY_TITLE.search(section.title) for section in self.store.all_sections())
        return self._advisory_docs

    def search(self, request: str, limit: int = 3, drop: Tuple[str, ...] = ()) -> List[Tuple[Section, float]]:
        """_ranked, but for a few whole sentences known to open the wrong page (_STORAGE_PATH_CUT, _PAGE_OF_SENTENCE)."""
        asked = request or ""
        if _STORAGE_PATH_CUT.fullmatch(asked):
            return [hit for hit in self._ranked(request, limit + 8, drop) if hit[0].kb_id != _NOT_A_PATH_CUT][:limit]
        kb_id, heading = page_of_sentence(asked)
        return self._page_first(request, limit, drop, kb_id, heading) if kb_id else self._ranked(request, limit, drop)

    def _page_first(self, request: str, limit: int, drop: Tuple[str, ...], kb_id: str, heading: str) -> List[Tuple[Section, float]]:
        """_ranked with one section of `kb_id` ahead of it; _ranked as it is when that article leads already or is not loaded."""
        hits = self._ranked(request, limit, drop)
        if hits and hits[0][0].kb_id == kb_id:
            return hits
        page = next((s for s in (self.store.section(p) for p in self.store.positions(kb_id)) if s.heading.startswith(heading)), None)
        if page is None:
            return hits
        return [(page, hits[0][1] if hits else self.min_score)] + hits[:max(0, limit - 1)]

    def _ranked(self, request: str, limit: int = 3, drop: Tuple[str, ...] = ()) -> List[Tuple[Section, float]]:
        """Rank sections against a question.

        Args:
            request: The user's sentence. Korean terms are expanded to the
                English tokens the documents use, the same way the API index
                does it.
            limit: How many sections to return at most.
            drop: Words the expansion gave that this search leaves out (the impact words, see answer()).

        Returns:
            (Section, score) pairs, best first, with anything below
            `min_score` dropped. The score is a relative ranking number and is
            only comparable within one call.
        """
        if not self.store.count():
            return []
        kb_terms = [t for t in expand_kb_terms(request) if t not in drop]
        if not self.holds_advisories():
            kb_terms = [t for t in kb_terms if t not in _ADVISORY_TERMS]
        terms = tokenize(request) + expand_korean_kb(request) + kb_terms
        if _VM_NOT_UP.search(request or "") and self._holds_power_on_failures():
            terms = [t for t in terms if t not in _START_WORDS] + ["failed", "power", "virtual", "machine"]
        if asks_led_meaning_511(request):
            terms += [t for t in ("state", "status") if t not in terms]     # what an LED means is its states (#511)
        # The product name picks the manual (MANUAL_BOOST); as query words
        # "sr650" and "v4" then only pull the manual's intro page, which
        # names the product in two lines, above the section that answers
        # ("SR650 V4 메모리 오류" -> Chapter 1 instead of Memory problems).
        if any(manual_in_context(prefix, request) for prefix in MANUAL_BOOST):
            terms = [t for t in terms if t not in MANUAL_NAME_WORDS] or terms
        service_words: list = []
        if _meaning_of_an_alert(request):
            terms = [t for t in terms if t not in _ALERT_WRAPPER_EN] or terms
            service_words = [t for t in tokenize(request) if t not in _ALERT_WRAPPER_EN and t not in _STOPWORDS]
            if len(service_words) < 2:
                service_words = []
        # "vCenter 버전 올리기": the version is what is raised, not a subject (see version_raised).
        raised = version_raised(request)
        if raised:
            terms = [t for t in terms if t != "version"] or terms
        if not terms:
            return []
        scores: Dict[int, float] = defaultdict(float)
        for term in terms:
            for position, weight in self.store.postings(term).items():
                scores[position] += weight
        wanted = set(terms)
        # The verb decides which page: "교체" wants a Replace page, not the
        # alarm page that mentions expiry. Action words in the heading
        # count double.
        actions = wanted & _ACTION_WORDS
        # A guidance question ("...해도 돼?", "...해야 해?") is a why-question
        # for ranking: a procedure page is not the answer, the design or
        # model page is.
        guidance = asks_guidance(request)
        why = asks_why(request) or guidance
        phrases = phrases_in(request)
        objects = object_phrases(request)
        products = products_in(request)
        asked_components = components_named(request)
        backing_up = asks_to_back_up(request)
        about_backups = bool(_BACKUP_WORD.search(request or "")) and not _RESTORE_WORD.search(request or "")
        esxi_only = asks_esxi_only(request)
        # Version numbers in the sentence ("12.5.4", "9.1"): a heading that
        # carries one of them is the page asked for; a heading that carries
        # a different version is another release's page ("VMware Tools
        # 12.5.4 에서 해결된 문제" went to the 12.3.5 release notes,
        # 2026-10-13). A heading without any version is left alone.
        # Only full x.y.z releases: "9.1" names the whole VCF generation
        # and stands in half the manual's headings, so it decides nothing.
        pair = version_pair(request)
        versions = set(re.findall(r"\b\d+\.\d+\.\d+\b", request or ""))
        event_ids = {c.upper() for c in re.findall(r"\b(FQX[A-Za-z]{2}[A-Za-z0-9]{4,}[A-Za-z])\b",
                                                   request or "")}
        _version_re = re.compile(r"\b\d+\.\d+\.\d+\b")
        # …except against a full release the question names: "VCF
        # Operations 9.0.2 에서 NSX 업그레이드가 자동으로 취소돼" is not
        # answered by "Upgrading to VCF Operations 9.1" (KB 431174 lost to
        # it by two points, 2026-10-19).
        _short_version_re = re.compile(r"\b\d+\.\d+\b(?!\.\d)")
        named_manuals = manuals_named(request)
        # "VCF 9.0 다운로드 어디서 받아?" (#510): where to get a product is the portal article's ("VCF 9.0 or VVF 9.0 downloads
        # in the Broadcom Support Portal", KB 401497); the release notes of the download TOOL named it by two points.
        where_asked = bool(_DOC_TONE_WHERE.search(request or ""))
        trouble = _told_trouble(request or "") and not asks_steps(request or "")
        # (#459) Asked how to do it, and did not ask for the API: see `is_api_book`.
        procedure_asked = (asks_procedure(request) or raised) and not _API_ASKED.search(request or "")
        gateway_added = bool(_GATEWAY_ADDED.search(request or "")) and not _gateway_trouble(request)
        # A how-to that told no trouble: see `is_error_article`.
        steps_without_trouble = (procedure_asked and not _told_trouble(request or "")
                                 and not _PROBLEM_NAMED.search(request or ""))
        request_lower = re.sub(r"\s+", " ", (request or "").lower())
        asked_lines = {v.rsplit(".", 1)[0] for v in versions}
        # "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" (#1170 Q-5): a name in capitals with an underscore is one thing's own name, and the
        # tokens split it into two common words. The article titled with it is the page; NSX's certificate alarm tied with KB 326288
        # and led. Capitals only: "memory_size_MiB", "power_states" are a call's own parameters.
        # Only the manual's pages step back, and only behind an article titled with the name: with "MACHINE_SSL_CERT 교체 방법" the
        # Resolution of KB 322249 stepped behind a section that writes it, and the answer lost the commands (#1170 QA D-9).
        identifiers = set(re.findall(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?![A-Za-z0-9_])", request or ""))
        # The rare words are the subject: "supervisor", "nsx", "depot". A
        # page that never says the subject is not the page, however well
        # the common words score. (df below 2% of sections counts as rare.)
        total = max(1, self.store.count())
        rare = {t for t in wanted
                if 0 < self.store.df(t) < total * RERANK["rare_df"]}
        floor = self.min_score * (RERANK["why_floor"] if why else 1.0)
        # The words that carry the question: not the ones a quarter of the
        # corpus uses ("cluster", "vcenter").
        telling = {t for t in wanted
                   if 0 < self.store.df(t) < total * RERANK["telling_df"]}
        # A phrase made of common words only ("data from", "the host") names nothing:
        # "Alert Objects are not receiving data from adapter instance 해결방법" opened the
        # vMotion KB titled "...did not receive data from the source host..." on the phrase
        # "data from", over the manual's "Verify that the Adapter Instance is Connected and
        # Collecting Data" (159, 2026-10-27 00:45). A phrase counts when a word in it is telling.
        # …unless the person typed the phrase as a whole name of its own: "터널이 Not Available 일 때"
        # names KB 324194's title (show N5, 10-27), "not receiving data from adapter" does not name "data from".
        typed = {re.sub(r"\s+", " ", run).strip().lower()
                 for run in re.findall(r"[A-Za-z][A-Za-z0-9.\- ]*", request or "") if len(run.split()) >= 2}
        phrases = [ph for ph in phrases if set(ph.split()) & telling or ph in typed]
        candidates = sorted(scores.items(), key=lambda pair: -pair[1])[:limit * 8]
        # The pages titled with the sentence's object are candidates
        # whatever their bag-of-words score: "NSX Edge Cluster Models" was
        # ranked 80th for "Edge 클러스터를 워크로드 도메인별로 분리해야 해,
        # 공유해도 돼?" behind pages that repeat "workload domain".
        if objects:
            chosen = {position for position, _ in candidates}
            extra = 0
            for position, score in sorted(scores.items(), key=lambda pair: -pair[1]):
                if extra >= 40:
                    break
                if position in chosen:
                    continue
                heading = self.store.section(position).heading.lower()
                if any(ph in heading for ph in objects):
                    candidates.append((position, score))
                    extra += 1
        # The articles titled with the service the alarm is about are candidates whatever their bag-of-words
        # score: the web-services manual repeats v / api / endpoint on enough pages to fill the pool (#436).
        if service_words:
            chosen = {position for position, _ in candidates}
            for position, score in scores.items():
                section = self.store.section(position)
                if position not in chosen and section.kb_id.startswith("kb-") and _title_names(service_words, section.title):
                    candidates.append((position, score))
        # (#460 admin QA, second pass) The two procedure rules below (an API book's page, a failure article) take a page
        # down only when a plain page comes first as a result: one that is neither, and whose title says every Latin word the
        # sentence typed (`names_typed`). Without such a page the lowered one is the only page about the subject, and a
        # page that does not name it ("Perform the Upgrade to VCF Operations 9.1" for a vCenter question) is no answer.
        typed = typed_words(request)
        groups = subject_groups(request)
        lowerable: List[Tuple[int, float]] = []
        plain_at: List[int] = []
        cover: Dict[int, int] = {}            # how many of the sentence's subject nouns the page's name says
        reranked: List[Tuple[int, float]] = []
        spared_at: List[int] = []             # developer-book pages kept for their title: see below the loop
        titled_at: List[int] = []             # manual pages titled for the subject
        # (#530 F8) The plain pages among the candidates, by their heading's words: a VCF Automation / Supervisor copy of
        # one of them steps back for a sentence that did not scope to it (below).
        plain_heads = [_heading_words(self.store.section(p).heading) for p, _ in candidates
                       if not _SCOPED_PAGE.search(self.store.section(p).heading)] if procedure_asked else []
        naming = {p for p, _ in candidates for s in (self.store.section(p),)
                  if any(w in (s.title or "") for w in identifiers)} if identifiers else set()
        if not naming:
            identifiers = set()               # no page here is titled with the name: it says nothing about which page is nearer
        for position, score in candidates:
            section = self.store.section(position)
            heading = section.heading.lower()
            head_tokens = set(tokenize(section.heading))
            # What names this passage: the article's title as well as the
            # section heading. A troubleshooting article answers under
            # "Resolution", a heading that can never repeat the question's
            # words, so scoring the heading alone hands every question to
            # the manual's titled pages.
            named_tokens = head_tokens | set(tokenize(section.title))
            if rare:
                present = set(section.tokens)
                missing = len([t for t in rare if t not in present])
                if missing:
                    score *= RERANK["missing"] ** missing
            # A passage that never names the product cannot answer a
            # question about it, however well its words line up.
            if products:
                # 한국어로 바꾼 절은 영어 원문으로 본다. 본문만 바뀌었는데
                # 순위가 달라지면 안 된다 -- 한 문서가 검색에서 사라졌다.
                body = (f"{section.title} {section.heading} "
                        f"{section.english or section.text}").lower()
                if not any(name in body for name in products):
                    score *= RERANK["off_product"]
            if identifiers and position not in naming and not section.kb_id.startswith("kb-"):
                score *= RERANK["other_scope"]
            if esxi_only and title_is_vcenter_only(f"{section.title} {section.heading}"):
                score *= RERANK["other_scope"]
            if versions:
                named = f"{section.title} {section.heading}"
                in_heading = set(_version_re.findall(named))
                if in_heading & versions:
                    score *= RERANK["version_hit"]
                elif in_heading:
                    score *= RERANK["version_miss"]
                else:
                    short = set(_short_version_re.findall(named))
                    if short and not (short & asked_lines):
                        score *= RERANK["version_miss"]
            if pair and title_has_versions(section.title, pair):
                score *= RERANK["version_pair"]
            if where_asked and re.search(r"release notes", f"{section.title} {section.heading}", re.I):
                score *= RERANK["notes_for_where"]
            # A page for another component: see _COMPONENT_WORDS. Only when the sentence names a component
            # and the heading names others and not that one.
            if asked_components:
                heading_components = components_named(section.heading)
                if heading_components and not (heading_components & asked_components):
                    score *= RERANK["other_component"]
            # A restore page is not the answer to "how do I back up": "Restore the First Node in a Failed
            # NSX Manager Cluster from a File-Based Backup" repeats backup in every line.
            if about_backups:
                lead = re.sub(r"^\W+", "", section.heading.lower())
                title = section.title.lower()
                if re.match(r"(restor|recover|redeploy|verify)", lead) or (
                        re.search(r"restor|recover", title) and "back" not in title):
                    score *= RERANK["restore_for_backup"]
            # An add-on manual's page, when the sentence does not name its
            # product: see MANUAL_HINTS.
            prefix = manual_prefix(section.kb_id)
            if prefix and not manual_in_context(prefix, request):
                score *= RERANK["other_manual"]
            elif prefix in MANUAL_PRODUCT and named_manuals and prefix not in named_manuals:
                # Another product was named: this manual is only in context
                # by a weak hint (see MANUAL_PRODUCT).
                score *= RERANK["other_manual"]
            elif prefix in MANUAL_BOOST:
                # A hardware manual named in the sentence ("SR650 V4 에서 GPU
                # 어댑터 교체 절차", "전원 공급 장치 교체") answers it: without
                # this the certificate-replacement KB won on "교체 절차" alone
                # (2026-10-16).
                score *= MANUAL_BOOST[prefix]
            if not prefix and section.kb_id in self._korean:
                # A KB article that ships with a Korean sidecar was chosen for
                # this audience; between two near-equal answers it reads
                # better. 5% -- enough to hold "인증서가 만료됐을 때" on KB
                # 322249 after the hardware manuals shifted the term weights
                # (2026-10-16), not enough to beat a better match.
                score *= RERANK["sidecar"]
            if event_ids and any(code in f"{section.heading}".upper() for code in event_ids):
                # The one section headed by the event id asked for: "XCC
                # 이벤트 FQXSPPW0002L" opened a neighbouring XCC event that
                # merely says "XCC" and "event" more often (2026-10-16).
                score *= RERANK["event_id"]
            if prefix in MANUAL_OFF_PLATFORM:
                # The vGPU guide covers every hypervisor; this lab runs
                # vSphere. A page titled for Ubuntu / KVM / Citrix answers only
                # when the sentence names that platform ("vGPU 매니저 VIB 설치
                # 절차" opened the Ubuntu page, 2026-10-16).
                pairs = MANUAL_OFF_PLATFORM[prefix]
                if any(title_re.search(f"{section.title} {section.heading}") and not ask_re.search(request or "")
                       for title_re, ask_re in zip(pairs[::2], pairs[1::2])):
                    score *= RERANK["off_product"]
            if prefix in MANUAL_ONLY_WHEN and not MANUAL_ONLY_WHEN[prefix].search(request or ""):
                # An event-code catalogue answers "what is FQXSPPW0002L", not
                # "메모리 오류가 나면 어떻게 해" -- that is the troubleshooting
                # chapter, which the dense one-code sections outscored.
                score *= RERANK["other_manual"]
            # The phrase, not just its words: see phrases_in().
            named_text = f"{section.title} {section.heading}".lower()
            if phrases and any(phrase in named_text for phrase in phrases):
                score *= 1.0 + RERANK["phrase"]
            # The thing the sentence is about -- the noun before 을/를 -- is
            # what the page has to be about. "엣지 클러스터를 워크로드
            # 도메인이 공유해도 돼?" names two things; the page titled "NSX
            # Edge Cluster Models" answers it, the workload-domain pages that
            # mention edge clusters in passing do not.
            if objects and any(ph in named_text for ph in objects):
                score *= 1.0 + RERANK["object"]
            # A PowerCLI / API page answers a question that asked for
            # PowerCLI or the API. "새 VPC 를 만들고 외부 연결을 구성하는
            # 순서" wants the console procedure, not the cmdlet reference.
            if ("powercli" in section.title.lower() or " api" in heading
                    or "using api" in heading) and not _CLI_WORDS.search(request or ""):
                score *= RERANK["cli_page"]
            spared = titled_manual = False
            if procedure_asked and is_api_book(section.kb_id):
                if titled_for_subject(section.heading, wanted) or names_whole_subject(groups, "", section.heading):
                    spared = True
                else:
                    lowerable.append((len(reranked), RERANK["reference_for_steps"]))
                    cover[len(reranked)] = _noun_count(groups, page_name(section.kb_id, section.title, section.heading))
            elif steps_without_trouble and is_error_article(section.kb_id, self.read_titles.get(section.kb_id, section.title)):
                lowerable.append((len(reranked), RERANK["error_for_steps"]))
                cover[len(reranked)] = _noun_count(groups, page_name(section.kb_id, section.title, section.heading))
            elif (procedure_asked and names_subject(groups, typed, self.read_titles.get(section.kb_id, section.title), section.heading,
                                                    section.kb_id.startswith("kb-"))
                  and (not groups or _noun_count(groups, page_name(section.kb_id, section.title, section.heading)))):
                # With nouns in the sentence a plain page says at least one of them: a title that says none ("Upgrade vSAN
                # On-Disk Format Versions" for "vCenter 업그레이드 호환성 확인 방법") names only the product, which no page is
                # about by that alone (#460 admin QA, fourth pass).
                plain_at.append(len(reranked))
                cover[len(reranked)] = _noun_count(groups, page_name(section.kb_id, section.title, section.heading))
                titled_manual = titled_for_subject(section.heading, wanted)
            # "게이트웨이 생성" brings "add" with it (the manual says "Add an NSX Tier-1 Gateway"); a page that adds something
            # else -- "Add an L2 VPN Service", "Add the Additional VCF Instance as a Location" -- is not the gateway's (#463).
            if gateway_added and "gateway" not in named_text:
                score *= RERANK["other_scope"]
            # The Federation pages ("Add a Tier-0 Gateway from Global Manager") are for the person who runs Global Manager: a
            # how-to sentence that never says so is about the local Manager (#463). Not for other questions: the limits of
            # NSX Federation are on a Federation page whatever the sentence says.
            if (procedure_asked and _FEDERATED.search(f"{section.title} {section.heading}")
                    and not _FEDERATED_ASKED.search(request or "")):
                score *= RERANK["other_scope"]
            # Only when the plain page is among the candidates: its heading's words are all in this one's ("Create a Content
            # Library" in "Create an Organization Content Library in VCF Automation"). An Automation-only page ("Create a
            # Transit Gateway in VCF Automation") has none and stays: lowered anyway, "트랜짓 게이트웨이 생성 방법" fell to
            # "Create a New Workload Domain".
            if plain_heads and (
                    (_AUTOMATION_PAGE.search(section.heading) and not _AUTOMATION_ASKED.search(request or ""))
                    or (_SUPERVISOR_PAGE.search(section.heading) and not _SUPERVISOR_ASKED.search(request or ""))):
                own = _heading_words(section.heading)
                if any(len(head) >= 3 and head < own for head in plain_heads):
                    score *= RERANK["other_scope"]
            # The question's words in ONE sentence of the passage. "NSX Edge
            # nodes can be shared across workload domains" answers "엣지
            # 클러스터를 워크로드 도메인이 공유해도 돼?" because edge, shared,
            # workload and domain stand together; a page that has them
            # scattered over paragraphs only mentions them. Guidance
            # questions only: on how-to questions this boost pulled pages
            # that merely list the words (kb-eval 35 -> 32).
            if guidance and len(telling) >= 3:
                best = 0
                for sentence in _SENTENCE_SPLIT.split(section.english or section.text):
                    low = sentence.lower()
                    hit = sum(1 for t in telling if t in low)
                    if hit > best:
                        best = hit
                        if best == len(telling):
                            break
                if best >= 3:
                    score *= 1.0 + RERANK["together"] * (best - 2)
            overlap = len(wanted & named_tokens)
            if overlap:
                score *= 1.0 + RERANK["overlap"] * min(overlap, 4)
            # The question IS a heading: "VMware Tools 12.5.4 릴리스 노트"
            # names the release notes' opening section, and every other
            # section of that document ties with it through the document
            # title. The section whose own heading carries every telling
            # word of the question is the one asked for (2026-10-13).
            if len(telling) >= 2 and telling <= head_tokens:
                # ... and of that section, its opening chunk: "12.0.6 알려진
                # 이슈" opened on the last chunk of Known Issues, which
                # happened to repeat "issue" most, instead of the first.
                before = self.store.section(position - 1) if position else None
                first_chunk = (before is None or before.kb_id != section.kb_id
                               or before.heading != section.heading)
                if first_chunk:
                    score *= 1.0 + RERANK["title_only"]
            # The subject words in the heading: "Set Up an Offline Depot"
            # over a proxy page that says "offline" and "depot" in passing.
            named = len(rare & head_tokens)
            if named:
                score *= 1.0 + RERANK["subject"] * min(named, 3)
            if actions and (actions & head_tokens):
                score *= RERANK["action"]
            # A heading that is a whole sentence ("Replacing certificates
            # using the script attached to this article is deprecated") is
            # a paragraph that lost its heading, not a topic.
            if len(head_tokens) > 12:
                score *= RERANK["sentence"]
            # A table of contents, a blank heading or the page chrome answers
            # nothing; it is a list of the sections that do.
            if (not heading.strip() or "table of contents" in heading
                    or heading.startswith("=====")):
                score *= RERANK["toc"]
            # A code sample or a stub of a section is not an answer to a
            # how-do-I question, however many of its words match.
            # 아래 둘도 영어 원문으로 본다. 한국어는 같은 내용이 더 짧아서
            # "짧은 절" 감점에 걸리고, 그래서 한 문서가 검색에서 밀려났다.
            ranked_text = section.english or section.text
            if codeness(ranked_text) > CODE_SYMBOLS_PER_100:
                score *= RERANK["code"]
            if len(ranked_text) < 150:
                score *= RERANK["short"]
            # A procedure is not a reason, and a page that merely mentions
            # the subject is not an explanation of it: a why-question has to
            # clear a higher bar (see `floor` below). The corpus is full of
            # pages that name a thing while explaining nothing about it.
            if why and is_procedure(section):
                score *= RERANK["procedure_for_why"]
            if why and re.match(r"\s*(cause|root cause|원인)\b", section.heading, re.I):
                # A KB article's Cause section IS the reason asked for; a
                # manual overview that mentions the subject is not
                # (2026-10-16: "라이선스가 … 왜 그래" went to "High-Level
                # Licensing Workflow" over KB 443974's Cause once the manual
                # pages were no longer truncated).
                score *= RERANK["cause_for_why"]
            # Something went wrong ("순환했더니 계정이 잠겼어", "…했는데 실패해"):
            # a KB article is written for exactly that, a manual page for
            # doing it right. KB 456648 lost "Using SDDC Manager to Manage
            # Passwords" by 0.3 on 159 (BACKLOG #94, 2026-10-19).
            if trouble and section.kb_id.startswith("kb-"):
                score *= RERANK["trouble_kb"]
            # "vAPI Endpoint 서비스 상태 알람 무슨 의미야": with the alarm words taken off, v, api and endpoint are the
            # whole query, and the web-services API manual says them all over (admin QA of #436). The article that
            # carries every one of them in its TITLE is about this service.
            if service_words and section.kb_id.startswith("kb-") and _title_names(service_words, section.title):
                score *= RERANK["service_title"]
            # The sentence quotes the heading whole ("Troubleshooting vSphere
            # Supervisor 문서 보여줘"): that page, not a KB whose section is
            # headed "Troubleshooting Certmgr" (BACKLOG #95, 2026-10-19).
            if request_lower:
                core = re.sub(r"\s*\(p\.\s*\d+\)\s*$", "", section.heading or "").strip().lower()
                if len(core) >= 12 and core in request_lower:
                    score *= RERANK["exact_heading"]
            # (A steps boost at this level pulled wrong pages for four
            # eval questions; the chunk WITHIN the chosen page is picked in
            # answer() instead, see fit().)
            if spared:
                spared_at.append(len(reranked))
            elif titled_manual:
                titled_at.append(len(reranked))
            reranked.append((position, score))
        if lowerable and plain_at:
            lowered = list(reranked)
            for index, factor in lowerable:
                lowered[index] = (lowered[index][0], lowered[index][1] * factor)
            top = max(range(len(lowered)), key=lambda i: lowered[i][1])
            # ... and it must say at least as much of the subject as the page that was first, the one it takes down: "Remediate
            # Passwords for VMware Cloud Foundation" (one noun of "머신 어카운트 패스워드") does not take down KB 316608 (two).
            first = max(range(len(reranked)), key=lambda i: reranked[i][1])
            if top in plain_at and (first not in cover or cover.get(top, 0) >= cover[first]):
                reranked = lowered
        # A developer-book page titled for the subject was spared for want of a better page (`titled_for_subject`). It goes
        # down when, with it lowered, a manual page titled for the same subject comes first: "Add an NSX Tier-0 Gateway" stood
        # 1.4 points above the PowerCLI chapter's "Create a Tier-0 Gateway" and, reworded ("T0 게이트웨이 만드는 방법"), 0.7 times
        # as high (#463, admin QA). Not when the manual's page stays behind: the vSAN stretched-cluster pages (55.6 against
        # 73.0) leave route-t10's line as it is.
        if spared_at and titled_at:
            lowered = list(reranked)
            for index in spared_at:
                lowered[index] = (lowered[index][0], lowered[index][1] * RERANK["reference_for_steps"])
            if max(range(len(lowered)), key=lambda i: lowered[i][1]) in titled_at:
                reranked = lowered
        reranked.sort(key=lambda pair: -pair[1])
        # One passage per (article, heading): the product docs repeat a
        # heading on several pages, and five copies of one section is not
        # five answers.
        seen = set()
        out: List[Tuple[Section, float]] = []
        for position, score in reranked:
            section = self.store.section(position)
            key = (section.kb_id, re.sub(r"\s*\(p\.\d+\)\s*$", "", section.heading).lower())
            if key in seen:
                continue
            seen.add(key)
            if backing_up:
                # Among the chunks of the page the first one is shown (answer() keeps the search's chunk on a
                # tie): "Configure Backups" (p.3820) has four, all with 7 of the question's words, and the
                # fourth -- an ssh-keyscan sample -- was the one that scored best and opened the answer.
                while position > 0 and self.store.section(position - 1).kb_id == section.kb_id \
                        and self.store.section(position - 1).heading == section.heading:
                    position -= 1
                section = self.store.section(position)
            if score >= floor:
                out.append((section, score))
            if len(out) >= limit:
                break
        return out

    _ANSWER_HEADINGS = ("resolution", "workaround", "steps", "procedure", "fix")
    # How far past the hit a manual's "Procedure" / "Steps" section may be and still be the hit's own (#530 F8).
    _RESOLUTION_REACH = 4
    _BACKGROUND_HEADINGS = ("issue/introduction", "symptoms", "cause", "additional information", "(intro)")

    def _whole_article(self, section: "Section", request: str,
                       max_chars: int) -> List[Dict[str, Any]]:
        """Every section of this article, when the whole thing fits.

        Args:
            section: The section that matched.
            request: The user's sentence (unused except for symmetry).
            max_chars: The response cap; 0 means "do not try".

        Returns:
            One passage per section in document order, or [] when the article
            is too long to send whole.
        """
        if not max_chars:
            return []
        positions = self.store.positions(section.kb_id)
        if not positions or len(positions) > 6:
            return []
        sections = [self.store.section(position) for position in positions]
        # Log-dump sections answer nothing. With them removed a whole article
        # often fits, and then there is no reason to call again for more
        # detail.
        sections = [part for part in sections
                    if part is section or not is_log_dump(part.text)]
        # The unheaded intro of a KB article is its title line; as the
        # first passage it was the whole answer on a 4K deployment.
        sections = [part for part in sections
                    if part.heading.strip() or len(part.text) >= 200] or sections
        if not sections:
            return []
        room = int(max_chars * 0.62)          # the rest is the note and envelope
        if sum(len(part.text) for part in sections) > room:
            return []
        return [{"kb_id": part.kb_id, "title": part.title,
                 "section": part.heading or "(intro)",
                 "excerpt": part.text} for part in sections]

    def _resolution_of(self, section: "Section",
                       request: str) -> List[Dict[str, Any]]:
        """The resolution section of the same article, when the hit was not it.

        Args:
            section: The section that matched the question.
            request: The user's sentence, for choosing what to quote.

        Returns:
            Zero or one extra passage.
        """
        positions = self.store.positions(section.kb_id)
        if not section.kb_id.startswith("kb-"):
            # A manual document is many pages, not one article: its first heading saying "steps" anywhere was another
            # page's -- "resource pool 생성 방법" found p.8862 Creating and Configuring Resource Pools in the vSphere Web
            # Services API book (715 sections) and answered with "objectSet = Starting MO + traversal steps …" of
            # p.8725 Python Client Example for the JSON Protocol, which the answer-headings-first order put in front
            # (#530 F8). Only the hit's own section and the few after it.
            try:
                at = positions.index(self.store.position_of(section))
            except ValueError:
                return []
            positions = positions[at:at + self._RESOLUTION_REACH]
        start = None
        for index, position in enumerate(positions):
            other = self.store.section(position)
            if any(word in (other.heading or "").lower()
                   for word in self._ANSWER_HEADINGS):
                start = index
                break
        if start is None:
            return []
        # Few articles end at the resolution section. KB 318968 continues into
        # "From VC vSphere client UI" and "VCSA CLI - ...", where the actual
        # steps are. Leaving those out makes the model answer that the server
        # holds no detailed steps -- it did, and the steps were sitting in the
        # article.
        out = []
        for position in positions[start:]:
            other = self.store.section(position)
            heading = (other.heading or "").lower()
            if is_log_dump(other.text) or heading in ("feedback", "products"):
                continue
            # A hard character cut here is what left "cp examplevm-000001.vm"
            # inside a closed fence on the first screen (issue #30): cut on
            # a boundary, and never inside a <pre> block.
            out.append({"kb_id": other.kb_id, "title": other.title,
                        "section": other.heading or "(intro)",
                        "excerpt": _cut_at_boundary(other.text, self.excerpt_chars * 2)
                        or other.text[:self.excerpt_chars * 2]})
            if len(out) == 4:
                break
        return out

    def excerpt(self, section: Section, request: str, room: int = 0) -> str:
        """Quote the part of a section that actually answers the question.

        Args:
            section: The matched section.
            request: The user's sentence, used to pick the best window.
            room: Characters to quote; 0 means `excerpt_chars`. answer()
                passes what the response cap leaves, so a bigger cap shows
                more of the page instead of the same 450 characters.

        Returns:
            At most `room` characters, cut on sentence boundaries.
        """
        room = int(room) or self.excerpt_chars
        step = _step_at(section, request)
        if step >= 0:
            text = section.text[step:]
            return _guard_placeholders(text if len(text) <= room else _cut_at_boundary(text, room) or text[:room])
        # Return the whole section when it fits the budget. Cutting from the
        # matched sentence loses the line above it, and that is where the
        # answer sometimes is -- "do not exceed 72 hours" disappeared exactly
        # that way.
        if len(section.text) <= room:
            return _guard_placeholders(section.text)
        terms = set(tokenize(request) + expand_korean_kb(request)
                    + expand_kb_terms(request))
        units = _units(section.text)
        if not units:
            return _guard_placeholders(_cut_at_boundary(section.text, room) or section.text[:room])
        best, best_hits = 0, -1
        # A how-to reads from the top: the steps start there, and the
        # sentence with the most matching words is usually the closing
        # "the license is now added" line.
        howto = bool(re.search(r"어떻게|방법|절차|순서|단계|how|procedure|steps",
                               request or "", re.I))
        # So does a question that names the section: "12.0.6 알려진 이슈"
        # asks for Known Issues from its first line, not from whichever
        # paragraph repeats "issue" most (2026-10-13).
        head_tokens = set(tokenize(section.heading))
        in_head = terms & head_tokens
        in_text = terms & set(section.tokens or tokenize(section.text))
        if len(in_head) >= 2 and len(in_head) >= 0.8 * len(in_head | in_text):
            howto = True
        # "vpxd.log 는 어디에 있어?": the sentence with the path answers,
        # the one that merely names the file ("vpxd.log: The main vCenter
        # Server log…") only describes it (KB 312194, 2026-10-19).
        where = bool(_LOG_FILE.search(request or "")
                     or re.search(r"어디|경로|위치|\b(where|path|location)\b", request or "", re.I))
        redeploy_failed = edge_redeploy_failed(request) and bool(_EDGE_REDEPLOY_CHECK.search(section.text))
        if redeploy_failed:
            # The sentence's words are the page's title (the hint), which reads as "names the section" above: the chunk would open
            # on its first line, whatever that is, and the check lines stayed a "나머지" away.
            howto = False
        if not howto:
            for position, (sentence, _) in enumerate(units):
                hits = len(terms & set(tokenize(sentence)))
                if redeploy_failed:
                    # R804-3: "fail" matched inside the JSON key failure_domain_id (see _EDGE_REDEPLOY_CHECK).
                    if _PAYLOAD_LINE.search(sentence):
                        hits = 0
                    elif _EDGE_REDEPLOY_CHECK.search(sentence):
                        hits += 3
                # 알리기만 하는 문장은 물어본 낱말을 그대로 담고 있어 늘
                # 이긴다. 그 줄로 답을 열면 화면에 아무 내용이 없다.
                if _POINTS_FORWARD.search(sentence.strip()):
                    hits = 0
                elif where and hits and _PATH_TOKEN.search(sentence):
                    hits += 2
                if hits > best_hits:
                    best, best_hits = position, hits
        # Keep a sentence of context around the hit. A single sentence on its
        # own goes out as an answer nobody can read. The window keeps the
        # page's own line breaks: every unit carries the separator that
        # stood before it, so a list stays a list.
        window = ""
        # R804-3: the check line itself opens the excerpt -- under the translation cap the line of context before it
        # ("GET api/v1/transport-nodes/<edgenode>/state a.") was all that fit.
        for position in range(best if redeploy_failed else max(0, best - 1), len(units)):
            sentence, separator = units[position]
            if len(window) + len(sentence) > room and window:
                break
            window += (separator if window else "") + sentence
        # The window stops between units, and a <pre> line is a unit: it
        # could stop halfway through a block. The block goes whole to the
        # next page instead (issue #30).
        opening = section.text.find(window[:60]) if window else -1
        if opening >= 0 and CODE_LINE in window:
            kept = _whole_code(window, section.text[opening:])
            window = kept or window
        window = _rows_of_the_subject(window.strip(), section.text, request, room)
        return _guard_placeholders(_drop_lone_header(window))

    @staticmethod
    def _short_heading(heading: str, room: int = 60) -> str:
        """A heading as a one-line label.

        Some articles carry a whole paragraph where a heading belongs, and
        it ends up as the citation on the answer. The page number is how
        the reader opens it, so that survives the cut.

        Args:
            heading: The heading as the document writes it.
            room: Characters to keep.

        Returns:
            The heading, cut to one line.
        """
        heading = (heading or "").strip()
        if len(heading) <= room:
            return heading
        page = _PAGE_REF.search(heading)
        tail = f" (p.{page.group(1)})" if page else ""
        return heading[:room - 3 - len(tail)].rstrip() + "..." + tail

    def _ref(self, kb_id: str, heading: str) -> Tuple[str, str]:
        """A citation and a clean title for one passage.

        Args:
            kb_id: "kb-440630" or a product-doc slug such as
                "vcf91-license-server-overview".
            heading: The section heading, "(p.2641)" included for docs.

        Returns:
            ("KB 440630", heading) for an article, ("VCF 9.1 문서 p.2641",
            heading-without-page) for the product documentation.
        """
        page = re.search(r"\(p\.(\d+)\)\s*$", heading or "")
        prefix = manual_prefix(kb_id)
        if not page and prefix:
            # The manual's own conversion turns a stray line inside a
            # configuration block into a heading ("init", "Needed only if
            # UMDS downloads are presented"), and the citation then carries
            # no page. Use the section that line sits under.
            above = self._heading_above(kb_id, heading)
            if above:
                heading = above
                page = re.search(r"\(p\.(\d+)\)\s*$", heading)
        clean = re.sub(r"\s*\(p\.\d+\)\s*$", "", heading or "").strip()
        # A title is shown whole: "Rack Fault Tolerant NSX Edge Cluster
        # Model using Multi-Rack Layer 2 vSphere Cluster" was cut to "...
        # Layer 2..." on the headline (2026-10-08). Only a paragraph that
        # stands where a heading belongs (a sentence, or far longer than
        # any title) is cut.
        limit = 70 if re.search(r"[a-z]\. [A-Z]", clean) else 160
        clean = KnowledgeBase._short_heading(clean, limit)
        if prefix:
            ref = MANUALS[prefix] + (f" p.{page.group(1)}" if page else "")
            return ref, clean or kb_id[len(prefix) + 1:].replace("-", " ")
        digits = re.sub(r"\D", "", kb_id)
        return (f"KB {digits}" if digits else kb_id), clean

    def neighbour(self, here: str, section: "Section") -> str:
        """The reference of a page found by searching a page's title, when it can be offered under that page.

        Args:
            here: The page the answer opens, as `_ref` spells it ("VCF 9.1 문서 p.4241").
            section: A section the search by that page's title returned.

        Returns:
            "VCF 9.1 문서 p.4250 · Starting Up VMware Cloud Foundation" for a manual page (the title is what lets
            the reader choose between pages), "vSphere 9.0 문서 · Title" for a manual without page numbers,
            "KB 391932" for an article, or "" for a manual page more than
            `_SAME_CHAPTER_PAGES` pages away from `here`, or the very page `here`.
        """
        other, title = self._ref(section.kb_id, section.heading)
        there, mine = _PAGE_REF.search(other or ""), _PAGE_REF.search(here or "")
        if there and mine and not 0 < abs(int(there.group(1)) - int(mine.group(1))) <= _SAME_CHAPTER_PAGES:
            return ""       # the same page is the offer already made; a far one is another chapter
        # A manual without page numbers has no distance to measure, so the pages of another manual came as its neighbours
        # ("MTU 변경 방법" on a vSphere 9.0 page offered p.2097 of the VCF 9.1 documentation, #482 admin QA): two manuals
        # are the same one or not neighbours. An article stays an offer under any page.
        mine_manual, there_manual = _manual_name(here), _manual_name(other)
        if mine_manual and there_manual and mine_manual != there_manual:
            return ""
        if there and title:
            return f"{other} · {_clip_title(title, 60)}"
        # A manual without page numbers cites only "vSphere 9.0 문서"; a summary of that phrase summarises whatever it
        # searches to (159, 11-10; #458 gave the chip the title) -- keep the title with it, as `_summary_target` does.
        return _summary_target(f"{other} · {title}") or other

    def neighbour_offer(self, other: str, section: "Section", korean: bool) -> str:
        """The question to offer for a page `neighbour` returned: one that opens that page, not its whole document.

        "VCF 9.1 문서 p.4254 · Start VCF Management Services 요약해줘" answered "VCF 9.1 문서 p.4250 · 개요 · 절 23개" -- a page
        reference with "요약해줘" summarizes the document the page sits in (159, 2026-11-11; main the same), so the reader
        offered one page got the chapter's outline. The page's own title with its page number opens that section, as
        the sibling offers already do ("Create vSAN Fault Domains (p.2710) 보여줘"). An article ("KB 391932") or a page
        with no number keeps the summary, which does answer for those.

        Args:
            other: What `neighbour` returned for `section`.
            section: The section that reference was made from.
            korean: Whether the question was asked in Korean.

        Returns:
            "Start VCF Management Services (p.4254) 보여줘" for a manual page, "KB 391932 요약해줘" otherwise.
        """
        page = _PAGE_REF.search(other or "")
        title = self._ref(section.kb_id, section.heading)[1] if page else ""
        if page and title:
            return f"{title} (p.{page.group(1)}) 보여줘" if korean else f"show {title} (p.{page.group(1)})"
        return f"{other} 요약해줘" if korean else f"summarize {other}"

    @staticmethod
    def _topic_words(text: str) -> set:
        """The words of `text` that name a topic: English tokens and what the Korean words expand to, in the singular,
        without the words for what is being done (create, configure ...), the stop words and the product family."""
        words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", text or "")}
        words |= {w.lower() for w in expand_kb_terms(text)}
        words = {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in words}
        return words - _DOING_WORDS - _STOPWORDS - _GENERIC_TOPIC

    def _heading_above(self, kb_id: str, heading: str) -> str:
        """The nearest heading before this one that carries a page number.

        Args:
            kb_id: The document.
            heading: The section's own heading, which has no page number.

        Returns:
            That heading, or "" when the document has none before it.
        """
        positions = self.store.positions(kb_id)
        seen = False
        for position in reversed(positions):
            current = self.store.section(position).heading or ""
            if not seen:
                seen = current == heading
                continue
            if re.search(r"\(p\.\d+\)\s*$", current):
                return current
        return ""

    def _cap_for(self, kb_id: str, max_chars: int, lean: bool,
                 request: str = "", text: str = "",
                 reserve: bool = True) -> int:
        """The response cap for this passage.

        A passage the model translates costs it two to three output tokens
        per word of English; five sentences killed the 4K turn twice while
        the same size pasted as it is went through. So a translated passage
        gets `translate_cap` (NSX_KB_TRANSLATE_CHARS, default 650) when that
        is lower than the cap.

        Args:
            kb_id: The passage's article or page id.
            max_chars: The cap the caller allows.
            lean: Only the lean shape is capped this way.

        Returns:
            The cap to fit the answer into.
        """
        # 번역 상한은 모델이 실제로 번역할 때만이다. 로그·명령처럼 그대로
        # 붙여 넣는 쪽(is_literal_output)은 번역 비용이 안 드는데 상한만
        # 물고 있었다 -- 1,000자짜리 페이지가 650자로 깎이고, 그 안에서
        # 봉투(headline·note·more)가 350자를 먹어 본문이 124자로 나왔다.
        # 판단 기준을 note 쪽과 맞춘다. note 는 **다듬은** 발췌를 보고
        # 번역/붙여넣기를 정하는데, 여기서 원문으로 판단하면 둘이 엇갈린다
        # -- "번역해라" 라고 적어 놓고 상한은 번역 안 하는 쪽으로 줬다.
        if text and is_literal_output(shape_excerpt(text)):
            cap = max_chars
        elif getattr(self, "_full_asked", False):
            cap = max_chars                      # the whole article is pasted, not translated (NSX_KB_FULL_CHARS)
        elif lean and max_chars and self._translated(kb_id, request):
            cap = min(max_chars, self.translate_cap + max(0, len(NOTE_LEAN) - len(_NOTE_BASE)))
        else:
            cap = max_chars
        # 제안 몫은 번역 상한으로 깎인 **뒤에** 뗀다. 앞에서 떼면 min() 에
        # 먹혀 사라진다 -- 1,000에서 80을 떼도 650으로 다시 깎였다.
        if reserve and lean and cap:
            cap = max(300, cap - self.suggest_reserve)
        return cap

    def _translated(self, kb_id: str, request: str = "") -> bool:
        """Is this passage to be translated by the model, or pasted as is?

        Args:
            kb_id: "kb-440630" for an article, "vcf91-..." for a manual page.
            request: The user's sentence. Asking for Korean wins over the
                deployment's default -- and the answer is capped smaller,
                because a translation costs two to three output tokens per
                English word and that is what kills a turn at 4K.

        Returns:
            True when the note should ask for a translation.
        """
        # 이미 한국어로 실려 있으면 옮길 것이 없다. 사용자가 "한국어로"
        # 라고 해도 마찬가지다 -- 모델이 한국어를 한국어로 다시 옮기려다
        # 4K 턴이 죽는다.
        if kb_id in self.pre_translated:
            return False
        if request and wants_korean(request):
            return True
        if self.translate == "all":
            return True
        if self.translate == "none":
            return False
        return not is_manual(kb_id)                     # "kb": articles only

    # The one-line summary of an article under its headline: the first
    # sentence of each of these sections, in this order (issue #13, 2026-10-20).
    _SUMMARY_SECTIONS = (("issue/introduction", "Issue"), ("cause", "Cause"), ("resolution", "Resolution"))
    _SUMMARY_LINE = 110          # per line; two or three lines stay under 350 characters
    _RICH_CAP = 2000             # link and summary only from this cap up (16K profiles)
    KB_URL = BROADCOM_KB_URL.format(n="")      # one address for the summary link and the rendered links

    @staticmethod
    def kb_url(kb_id: str) -> str:
        """The public Broadcom page of an article; "" for a manual or a memo."""
        if manual_prefix(kb_id) or not str(kb_id).lower().startswith("kb"):
            return ""
        digits = re.sub(r"\D", "", kb_id)
        return f"{KnowledgeBase.KB_URL}{digits}" if digits else ""

    def summary_lines(self, kb_id: str) -> List[str]:
        """"Issue: …", "Cause: …", "Resolution: …" -- the first sentence of
        each section the article has; [] when it lacks the Issue section or
        has only one of the three (a how-to like KB 320280)."""
        lines: List[str] = []
        seen = set()
        for position in self.store.positions(kb_id):
            section = self.store.section(position)
            label = dict(self._SUMMARY_SECTIONS).get((section.heading or "").strip().lower())
            if not label or label in seen:
                continue
            # The first sentence that says something. Skipped (QA on #19, 155
            # of 361 summarised KBs): a lead-in that ends in ':' ("Symptoms:",
            # "Error message displayed in the vSphere client:"), a warning
            # ("Important : Before proceeding review…", "Note:"), a stub
            # ("A."), a line of log, code or a placeholder.
            sentence = ""
            for unit, _ in _units(section.text)[:8]:
                text = re.sub(r"\s+", " ", unit.replace(CODE_LINE, "")).strip()
                first = re.split(r"(?<=[.!?。])\s+", text, maxsplit=1)[0].strip() if text else ""
                # 25 is an English sentence's floor; Korean says as much in fewer characters
                # ("아래 문제 해결 단계를 하나씩 확인합니다." = "Validate each troubleshooting step below.").
                floor = 12 if re.search(r"[가-힣]", first) else 25
                if (len(first) < floor or first.endswith(":") or first.startswith("<")
                        or _SUMMARY_SKIP.match(first) or codeness(first) > 2
                        or unit.lstrip().startswith(CODE_LINE)):
                    continue
                sentence = first
                break
            if not sentence:
                continue
            if len(sentence) > self._SUMMARY_LINE:
                sentence = sentence[:self._SUMMARY_LINE - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
            seen.add(label)
            lines.append(f"{label}: {sentence}")
        if "Issue" not in seen or len(lines) < 2:
            return []
        order = [label for _, label in self._SUMMARY_SECTIONS]
        return sorted(lines, key=lambda line: order.index(line.split(":", 1)[0]))

    def _lean(self, out: Dict[str, Any], related: List[Tuple[str, str]] = (),
              asked: str = "", opening: bool = True, cap: int = 0,
              summary_now: bool = False) -> Dict[str, Any]:
        """Reshape a documentation answer for the 4K deployment.

        Args:
            out: The full-shape answer.
            related: (ref, title) pairs of other matching pages, at most two
                are kept -- a runner-up the person can name next time.
            opening: The first page of the answer (not a "나머지" continuation):
                only that page carries the article's `summary`.
            cap: The response cap this answer is fitted to; below 2,000
                (the 4K profile, or unknown) the link and the summary stay
                off -- they cost the passage a sentence it cannot spare.
                A shortened opening page (NSX_KB_FIRST_PAGE_CHARS) of a 16K
                answer still carries the link and the titles; its summary
                goes to the next page.
            summary_now: The page after a shortened opening page: the
                summary the opening page held back comes here.

        Returns:
            The same answer with rows reduced to ref / title / excerpt, a
            `headline` naming the top passage, the one-line note, and
            `related` when there is anything to relate.
        """
        # One row is the excerpt alone: the citation is the headline, and
        # carrying it again in the row cost a sentence of the answer on a
        # 1,000-character cap. Further rows keep their own citation.
        rows = []
        headline = ""
        first_id = ""
        out["_sections"] = [str(row.get("section", "")) for row in out.get("data") or []]
        for row in out.get("data") or []:
            first_id = first_id or row.get("kb_id", "")
            ref, title = self._ref(row.get("kb_id", ""), row.get("section", ""))
            if not title:
                title = row.get("title", "")
            # 사이드카(한국어)는 쓴 사람이 한 줄에 한 항목씩 적었다: flat 그대로.
            korean = row.get("kb_id", first_id or "") in self.pre_translated
            excerpt = row.get("excerpt", "")
            if manual_prefix(row.get("kb_id", "")):
                page = re.search(r"\(p\.\s*(\d+)\)", str(row.get("section", "")))
                excerpt = figure_notes(excerpt, page.group(1) if page else "")
            shaped = shape_excerpt(excerpt,
                                   prose=(self.shape == "prose" and not korean),
                                   as_written=korean)
            if self.rich:
                shaped = enrich_lines(shaped)
            if self.readable:
                shaped = readable_lines(shaped)
            if not headline:
                headline = f"{ref} · {title}"
                rows.append({"excerpt": shaped})
            else:
                rows.append({"ref": ref, "title": title, "excerpt": shaped})
        out["data"] = rows
        first_section = str((out.get("data") and (out.get("_sections") or [""])[0]) or "")
        # 16K profile: by the whole answer's cap, which a shortened opening page is below
        # (159, 10-23: link, summary and titles vanished from every first page at 1,500).
        rich = cap + DOC_NEXT_TURN_ROOM >= self._RICH_CAP or self._full_cap + DOC_NEXT_TURN_ROOM >= self._RICH_CAP
        shortened = bool(opening and self._full_cap and cap and cap < self._full_cap)
        if headline:
            # 원문 전체가 아니라는 것을 제목에서 바로 알 수 있게 한다.
            if first_id in self.condensed:
                headline += " (핵심)"
            # The public page of a Broadcom KB (issue #13) -- a key of its
            # own, not a headline suffix: the routing baseline compares
            # headlines, and the instructions tell the model to print it
            # after the headline.
            url = self.kb_url(first_id) if rich else ""
            if url:
                out["source_url"] = url
            out["headline"] = headline
        # A "해결 방법" answer opens on the Resolution; the person then asked
        # "KB N 요약해줘" to learn what the article is about. The first
        # sentence of Issue, Cause and Resolution rides along instead.
        if (opening and first_section and rich and not self._no_summary
                and any(word in first_section.lower() for word in self._ANSWER_HEADINGS)):
            summary = self.summary_lines(first_id)
            if summary and shortened:
                # Admin decision on #19 (10-23): the short opening page carries the link only,
                # the three lines come on "나머지 보여줘" (answer() marks the page token).
                out["_summary_next"] = True
            elif summary:
                # Blank lines between: a chat joins single newlines into one
                # paragraph (157, 2026-10-20: "Issue: … Resolution: …" ran on).
                out["summary"] = "\n\n".join(summary)
        elif summary_now and first_id:
            summary = self.summary_lines(first_id)
            if summary:
                out["summary"] = "\n\n".join(summary)
        first_text = rows[0]["excerpt"] if rows else ""
        if first_id in self.pre_translated:
            korean = [bool(re.search(r"[가-힣]", r.get("excerpt", "")))
                      for r in rows]
            out["note"] = NOTE_LEAN_KO if all(korean) else NOTE_LEAN_MIXED
        else:
            if not self._translated(first_id, asked):
                out["note"] = NOTE_LEAN_VERBATIM
            elif self.translate == "all":
                # 16K: 콘솔 출력인 절만 그대로, 나머지는 옮긴다. 어느 절인지는
                # 모델이 아니라 서버가 정한다.
                literal = [is_mostly_literal(r.get("excerpt", "")) for r in rows]
                if any(literal):
                    for row, flag in zip(rows, literal):
                        if flag:
                            row["verbatim"] = True
                            row["excerpt"] = split_log_lines(
                                fence_bare_literal(row.get("excerpt", "")))
                    out["note"] = NOTE_LEAN_LITERAL
                else:
                    out["note"] = NOTE_LEAN
            elif not is_literal_output(first_text):
                out["note"] = NOTE_LEAN
            else:
                out["note"] = NOTE_LEAN_VERBATIM
        out.pop("used", None)
        out.pop("_sections", None)
        if out.get("source_url"):
            out["note"] = (str(out.get("note") or "") + " `source_url`: append it to the headline "
                           "line as ' · <url>'.")
        if out.get("summary"):
            # A blank line after the headline: with the link at its end the
            # first summary line ran on in the same paragraph (157, 2026-10-22).
            # The 근거 일치도 line leads it on an opening page only (answer() puts it there).
            out["note"] = (str(out.get("note") or "") + " `summary`: after the headline line put "
                           "a blank line, then its lines, a blank line between them; "
                           + ("the **근거 일치도** line copied unchanged, " if opening else "")
                           + "the Issue:/Cause:/Resolution: labels as given and the sentences "
                           "translated like the excerpt; then a blank line, then the passages.")
        # A short opening page of one passage: its headline names the section already, and the
        # title's note and key cost the 1,500 the link needs (F4 Q1 1,380 -> 1,510, 10-23).
        if rich and not (shortened and len(rows) <= 1):
            self._title_rows(out)
        if related:
            # 지금 읽고 있는 그 문서를 "관련" 으로 다시 가리키면 안 된다.
            # 화면에 "관련: KB 318352" 가 KB 318352 답 아래에 떴다 --
            # 누르면 제자리다.
            here = self._ref(first_id, "")[0] if first_id else ""
            rows = [f"{ref} · {_clip_title(title, 120)}"
                    for ref, title in related
                    if not (here and ref == here)]
            if rows:
                out["related"] = rows[:2]
        self._citation_first(out)
        return out

    @staticmethod
    def _citation_first(out: Dict[str, Any]) -> None:
        """The citation before the passages, the way the answer is written (#432).

        `headline` (and `source_url`, `summary`) sat behind `data` and `note`, and a model that starts
        reading at the passages never reached the KB number and link (159, 11-10: KB 322249 opened on
        "Resolution"). Only the order of the keys changes, in place; keys and values are the same."""
        lead = {k: out.pop(k) for k in ("status", "ok", "source", "headline", "source_url", "summary") if k in out}
        rest = dict(out)
        out.clear()
        out.update(lead)
        out.update(rest)

    @staticmethod
    def _title_rows(out: Dict[str, Any]) -> None:
        """Every passage carries its title, shown bold above it (16K caps).

        157, 2026-10-22: on a page of several passages Gemma dropped the
        untitled first one, left the titled ones in English and skipped
        `next`; and dev-A wants every passage headed alike, the first page
        too. The article number stays on the headline only (no per-row
        `ref`); the note names the order."""
        rows = out.get("data") or []
        if not rows:
            return
        ref, _sep, rest = str(out.get("headline") or "").partition(" · ")
        section = _OUR_LABEL.sub("", rest.split(" · ")[0]).strip()
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            if i == 0 and "title" not in row and section:
                rows[0] = {"title": section, **row}
            elif ref and row.get("ref") == ref:
                row.pop("ref", None)
        note = str(out.get("note") or "")
        out["note"] = (note + (NOTE_PASSAGES.format(n=len(rows)) if len(rows) > 1 else NOTE_PASSAGE)).strip()

    def answer(self, request: str, limit: int = 2, max_chars: int = 0,
               lean: bool = False, must_carry: str = "", near: str = "") -> Optional[Dict[str, Any]]:
        """문서 답 + "이어서 물어볼 것". 모범 사례 문장은 못 찾았을 때 "best practices" 를 더해 한 번 더 (#520 5), 그리고
        답의 첫 줄에 문서에 있는 모범 사례 쪽과 그중 무엇을 여는지를 말한다(관리자 2026-11-14)."""
        args = dict(limit=limit, max_chars=max_chars, lean=lean, must_carry=must_carry, near=near)
        if not must_carry and redeploy_without_object(request):
            asked = fresh(NOT_FOUND)
            named = redeploy_named_product(request)
            asked.update(headline=REDEPLOY_ASK_OF.format(named=named) if named else REDEPLOY_ASK,
                         next=list(REDEPLOY_ASK_CHIPS),
                         note="대상 없는 재배포 질문 -- 무엇을 재배포하는지만 되묻기, 기억으로 절차를 쓰지 말 것 "
                              "(ask what is redeployed; reply with `headline` only, do not write steps from memory).")
            asked["used"] = {"source": "knowledge-base", "matched_by": "no-subject"}
            return asked
        if not must_carry:
            placed = self.log_places(request)
            if placed is not None:
                return placed
        if not must_carry and asks_edge_deploy_failure(request):
            listed = self.edge_deploy_catalog(request, max_chars)
            if listed is not None:
                return listed
        if not must_carry and asks_edge_deploy_history(request):
            said = self.edge_deploy_history(request)
            if said is not None:
                return said
        # An error that names no failure, and a VM's locked file where no article is about one: any page the words find is about
        # something the person did not say ("locked" found the NSX service account's, KB 456648), and it came as ★★★ (#1195 K-50).
        if not must_carry and (_NAMES_NO_FAILURE.fullmatch(request or "")
                               or (_FILE_LOCKED.fullmatch(request or "") and self.first_section(_FILE_LOCKED_PAGE) is None)):
            missed = fresh(NOT_FOUND)
            if _NAMES_NO_FAILURE.fullmatch(request or ""):
                # NOT_FOUND's own sentence first: the gateway reads a document miss by it (handover.document_rank).
                missed["headline"] = f"{NOT_FOUND['headline']} {_NAMES_NO_FAILURE_SAID}"
            missed["_article"] = ""
            return missed
        error_text = "" if must_carry else edge_deploy_error_text(request)
        if error_text and self._edge_deploy_held():
            return self._edge_deploy_error_answer(request, error_text, args)
        if not must_carry and asks_vsphere_eos(request):
            listed = self.vsphere_eos_catalog(request)
            if listed is not None:
                return listed
        if not must_carry and asks_eos_without_product(request):
            asked = self.eos_which_product(request)
            if asked is not None:
                return asked
        # After the Edge deploy-failure catalog and history: those answer the failure sentences of the NSX bundle as a list.
        hint = "" if must_carry else edge_redeploy_hint(request)
        if not hint and not must_carry and support_bundle_hint(request) and self._has_heading(SUPPORT_BUNDLE_HINT):
            log.info("kb search: %r opens the memo section %r", request, SUPPORT_BUNDLE_HINT)
            request = f"{SUPPORT_BUNDLE_HINT} (p.1) 보여줘"
        if not hint and not must_carry and _BUNDLE_UNNAMED.search(request or "") and self._has_heading(SUPPORT_BUNDLE_HINT):
            log.info("kb search: %r names no product; opens the memo section %r", request, SUPPORT_BUNDLE_HINT)
            opened = self._answer_once(f"{SUPPORT_BUNDLE_HINT} (p.1) 보여줘", **args)
            pages = [s.heading.strip() for q in BUNDLE_UNNAMED_OTHERS for s, _score in self.search(q, limit=1) if _BP_PAGE.search(s.heading or "")]
            return self._led_by(opened, BUNDLE_UNNAMED_LEAD, [f"{page} 보여줘" for page in pages], max_chars)
        page = self._page_titled(HOST_START_PAGE) if not hint and not must_carry and host_start_asked(request) else ""
        if page:
            log.info("kb search: %r opens %r", request, page)
            return self._answer_once(f"{page} 보여줘", **args)
        what, english = ("", "") if must_carry else deletion_asked(request)
        if what:
            steps = self._segment_deletion(what, args) if english == "segment" else None
            missed = steps or self._no_deletion_page(request, what, english)
            if missed is not None:
                return missed
        if hint and hint.lower() not in (request or "").lower():
            log.info("kb search: added %r", hint)
            request = f"{request} ({hint})"
        if not asks_best_practice_520(request) or must_carry or _BP_POINTS_AT.search(request or ""):
            page = (self._page_titled(VM_DECRYPT_PAGE if "해제" in request else VM_ENCRYPT_PAGE)
                    if not must_carry and vm_encryption_asked(request) else "")
            out = self._not_vsphere_notice(request, self._answer_once(f"{page} 보여줘" if page else request, **args))
            if not must_carry and vm_encryption_asked(request) and isinstance(out, dict) and out.get("_article") == _VM_API_BOOK:
                opened = _opened_title_520(out).replace(" · ", " ")
                return self._led_by(out, f"{opened} 쪽은 개발자용 API 책(vSphere Web Services API)의 내용입니다 — vSphere Client "
                                         "화면의 절차가 아닙니다.", None, max_chars)
            return out
        pages = self.best_practice_pages_520()
        out = self._answer_once(request, **args)
        found = isinstance(out, dict) and bool(out.get("data"))
        again = best_practice_retry_520(request, _opened_title_520(out) if found else "", found)
        if again:
            alt = self._answer_once(again, **args)
            if isinstance(alt, dict) and alt.get("data") and best_practice_fits_520(request, _opened_title_520(alt)):
                out = alt
            else:
                # Not a best-practices page: the first answer stands, with its own state (withheld, paging) -- asked again.
                out = self._answer_once(request, **args)
        return self._best_practice_lead_520(request, out, pages, args) if pages else out

    @staticmethod
    def _led_by(out: Optional[Dict[str, Any]], lead: str, chips: Optional[Sequence[str]], cap: int) -> Optional[Dict[str, Any]]:
        """`out` with a first line of ours above its headline, when it fits the cap. `chips` replace its next questions; None
        keeps its own."""
        if not isinstance(out, dict) or not out.get("data"):
            return out
        led: Dict[str, Any] = {}
        for key, value in out.items():
            if key == "headline":
                led["lead"] = lead
            if key not in ("lead", "note") and (key != "next" or chips is None):
                led[key] = value
        led.setdefault("lead", lead)
        if chips is not None:
            led["next"] = list(chips)
        led["note"] = ("Line 1: paste `lead` unchanged, then a blank line. " + str(out.get("note") or "")).strip()
        return led if not cap or _wire({k: v for k, v in led.items() if not k.startswith("_")}) <= cap else out

    def _page_titled(self, title: str) -> str:
        """The heading, with its page, of the loaded manual page of this title; "" when there is none."""
        return next((s.heading.strip() for s in self.store.all_sections()
                     if (s.heading or "").startswith(title) and _BP_PAGE.search(s.heading)), "")

    def _segment_deletion(self, what: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The steps that delete a child or a parent segment, said to be for that case, or None when their page is not here."""
        page = self._page_titled(SEGMENT_DELETE_PAGE)
        at = [(p, s) for p, s in enumerate(self.store.all_sections()) if page and (s.heading or "").strip() == page]
        steps = _SEGMENT_DELETE_STEPS.search("\n".join(s.english or s.text for _p, s in at))
        out = self._answer_once(f"{page} 보여줘", **args) if steps else None
        if not isinstance(out, dict) or not out.get("data"):
            return None
        lines = [line.strip().lstrip("•").strip() for line in steps.group(0).split("\n") if line.strip()]
        passage = "\n".join(f"**{line}**" if line.endswith(":") else f"- {line}" for line in lines)
        out = {k: v for k, v in out.items() if k not in ("summary", "more", "_continue")}
        # "나머지 보여줘" reads on behind the steps: with no place kept it said the document had ended.
        read = 0
        for p, s in at:
            if read >= steps.end():
                out.update(more="yes", _continue={"kb_id": s.kb_id, "pos": p, "offset": 0})
                break
            read += len(s.english or s.text) + 1
        out["data"] = [{**out["data"][0], "excerpt": f"**근거 일치도: ★★☆ 보통**\n\n{passage}"}]
        out["note"] = NOTE_LEAN
        # The other article a segment is removed by: one that is stale in vCenter's inventory (NSX's bundle).
        stale = next((s.kb_id for s in self.store.all_sections()
                      if s.kb_id.startswith("kb-") and re.match(r"(?:delet|remov)\w*\s[^:]*\bsegments?\b", s.title or "", re.I)), "")
        chips = (["나머지 보여줘"] if "_continue" in out else []) + [f"{page} 보여줘"] + ([f"KB {stale[3:]} 보여줘"] if stale else [])
        lead = (f"{what} 하나를 지우는 일반 절차는 쪽 제목에서 찾지 못했습니다. 자식·부모 세그먼트를 쓰는 경우의 삭제 순서가 있는 쪽을 "
                "보여 드립니다.")
        # On a small cap the chips give way before the line that says which case the steps are for.
        tries = (self._led_by(out, lead, chips[:n], args.get("max_chars") or 0) for n in range(len(chips), -1, -1))
        return next((led for led in tries if led and led.get("lead")), None)

    def _no_deletion_page(self, request: str, what: str, english: str) -> Optional[Dict[str, Any]]:
        """ "No page is titled for deleting a gateway", with the nearest page called nearest -- or None when a title is. The bodies are
        not read, so nothing is said to be absent from the documents (#1170 QA D-1)."""
        own = re.compile(rf"^(?:how\s+to\s+)?(?:delet|remov)\w*\s+(?:an?\s+|the\s+)?(?:nsx\s+)?(?:tier-?[01]\s+)?{english}s?\b", re.I)
        if any(own.search(s.heading or "") or own.search(s.title or "") for s in self.store.all_sections()):
            return None
        near = [s for s, _score in self.search(request, limit=4)
                if _BP_PAGE.search(s.heading or "") and re.match(r"(?:delet|remov|disconnect)", s.heading or "", re.I) and re.search(rf"(?:tier-?[01]|nsx)[\s\w-]{{0,20}}{english}", s.english or s.text or "", re.I)][:1]
        names = ", ".join(s.heading.strip() for s in near)
        missed = fresh(NOT_FOUND)
        # NOT_FOUND's own sentence first: the gateway reads a document miss by it (handover.document_rank).
        missed["headline"] = (f"{NOT_FOUND['headline']} {what} 삭제 절차는 쪽 제목에서 찾지 못했습니다(본문은 확인하지 않았습니다)."
                              + (f" 가장 가까운 문서는 {names} 이지만 {what} 삭제 절차는 아닙니다." if near else ""))
        if near:
            missed["next"] = [f"{names} 보여줘"]
        missed["used"] = {"source": "knowledge-base", "matched_by": "no-deletion-page"}
        return missed

    def _edge_deploy_held(self) -> List[str]:
        """The Edge deploy-failure articles loaded here, in the table's order (none in vCenter's bundle)."""
        return [f"kb-{i}" for _, _, ids, _ in EDGE_DEPLOY_GROUPS for i in ids if self.store.positions(f"kb-{i}")]

    def _article_carries(self, kb_id: str, phrase: str) -> bool:
        """Does the article hold the phrase as written (case, spacing and the apostrophe's shape aside)? A phrase of one word
        ("'Failed'") names no article: every failure article holds it."""
        def flat(s: str) -> str:
            return " ".join(re.sub(r"[’‘`]", "'", s or "").lower().split())
        wanted = flat(phrase)
        # An error code is one word that names its article ("UNABLE_TO_ISSUE_VMCA_SIGNED_CERTIFICATE" -> KB 446931).
        if not kb_id or (len(wanted.split()) < 2 and not (len(wanted) >= 10 and re.search(r"[_\d]", wanted))):
            return False
        sections = [self.store.section(p) for p in self.store.positions(kb_id)]
        texts = [flat(f"{s.title} {s.heading} {s.text}") for s in sections]
        words = wanted.split()
        if len(words) < 2 or not any(_edge_value(w) for w in words):
            return any(wanted in text for text in texts)
        # The operator's value -- vmnic4, esx-01, 10.0.0.5, a UUID -- stands where the article shows its own ("vmnic2",
        # "vmnicX", "<hostname.fqdn>", "<Edge UUID>") (#762 review R762r2-1). Only there: with any word in its place "Unable to
        # find vmnic2" met "Unable to find transport node" (KB 327080), and with a bare number as a value "Error code: 8327"
        # met "Error code: 600" and "Port 22" met "port 443" (R762r3-1) -- a code or a port is the message itself. Two other
        # words at least.
        # The two are words that say something: "<value> is down" met KB 414456's "… 9.0.x.0.24952111 is downloaded" --
        # "is" counted, and "down" had no word boundary (#762 review R762r4-1).
        if sum(1 for w in words if not _edge_value(w) and w.strip(".,:;()'\"[]") not in _EDGE_TITLE_SKIP) < 2:
            return False

        def shown(word: str) -> str:
            # Where the article shows a value of the same kind: a placeholder ("<Edge UUID>", "{0}"), or a word with the value's own letters
            # ("vmnic4" against "vmnic2", "vmnicX"); an address or a UUID against any word with a digit. Any word with a
            # digit, or any word ending in x ("nsx", "esx"), was too wide (R762r4-3).
            core = word.strip(".,:;()'\"[]<>")
            head = re.match(r"[a-z]+", core)
            if head and re.search(r"[-._]", core):
                # A name in parts (sfo-m01-cl01-vds01, esx-01.corp.local): the article's own is another such name.
                own = r"(?=[^\s<>]*[a-z])(?=[^\s<>]*\d)[a-z0-9]+(?:[-._][a-z0-9]+)+"
            else:
                own = (re.escape(head.group(0)) + r"[-_]?(?:\d[^\s<>]*|[x#n])" if head else r"[^\s<>]*\d[^\s<>]*")
            return r"(?:<[^<>]{1,40}>|\{[^{}\s]{0,20}\}|(?<![a-z0-9])" + own + r")(?![a-z0-9])[.,:;)'\"]*"

        def literal(word: str) -> str:
            core = re.escape(word)
            return (r"(?<![a-z0-9])" if word[:1].isalnum() else "") + core + (r"(?![a-z0-9])" if word[-1:].isalnum() else "")
        pattern = re.compile(r"\s+".join(shown(w) if _edge_value(w) else literal(w) for w in words))
        return any(pattern.search(text) for text in texts)

    def _titled_with(self, kb_id: str, phrase: str) -> bool:
        """Does the article's title name every word of the text but its failure and small words ("OVF validation failed" ->
        ovf, validation in "OVF certificate validation failed …", KB 424034)?"""
        positions = self.store.positions(kb_id)
        if not positions:
            return False
        first = self.store.section(positions[0])
        # A plural is its word ("uplinks" in KB 379590's title, R762r2-1); a word with a digit is a value (vmnic4 against the
        # title's vmnicX) and is not counted.
        def stem(w: str) -> str:
            return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        title = {stem(w) for w in re.findall(r"[a-z0-9]+", f"{first.title} {first.heading}".lower())}
        # The operator's own words around a message ("edge node deployments failed with OVF certificate validation failed")
        # are not the message's: the plain Edge-deploy words are skipped too, the checked-for ones (ovf, bgp, uplink …) kept.
        # A value is left out only where the title shows its placeholder ("vmnic4" against "vmnicX"); elsewhere it is a word
        # the title must have, as a code or a port is: that keeps "Error Code 9999" from KB 445148's title ("code") and
        # "Host 10.0.0.5 not reachable" from KB 397158's (R762r3-1). The words left are not counted (see the return).
        shown = set()
        for raw in (phrase or "").lower().split():
            head = re.match(r"[a-z]+(?=[-_]?\d)", raw.strip(".,:;()'\"[]"))
            if _edge_value(raw) and head and (head.group(0) + "x" in title or head.group(0) + "#" in title):
                shown.update(re.findall(r"[a-z0-9]+", raw))
        words = {stem(w) for w in re.findall(r"[a-z0-9]+", (phrase or "").lower())
                 if w not in _EDGE_TITLE_SKIP and w not in shown
                 and not ((w in _EDGE_PLAIN or w in _EDGE_HISTORY_PLAIN) and not re.fullmatch("|".join(_EDGE_DESCRIBES), w))}
        # No count of the words left: a bare number is now a word the title must have, which is what keeps "Error Code
        # 9999" out, and the count took KB 450608 from "Edge 배포 실패 port 443" (R762r4-2).
        return bool(words) and words <= title

    def _edge_deploy_error_answer(self, request: str, phrase: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """An Edge deploy failure with its error text (#656 N-17·N-21): the search's article when it is one of the Edge
        deploy-failure KBs or holds the text; else the Edge KB that holds the text; else the list.

        "배포 실패" puts KB 414456 (a VCF Installer failure, titled "… Deployment … fails with error") first for any text the
        bundle does not hold word for word: "Edge 배포 실패 이력 'Undeploy in Progress'" opened it, not KB 411803, which quotes
        that state. The list says the KBs by symptom and when to open an SR -- no article opened for a message it does not
        hold."""
        out = self._answer_once(request, **args)
        rows = (out.get("data") or []) if isinstance(out, dict) else []
        opened = (out.get("_article") or (rows[0].get("kb_id", "") if rows and isinstance(rows[0], dict) else "")
                  if isinstance(out, dict) else "")
        held = self._edge_deploy_held()
        # One of the Edge KBs is not enough: "validation failed" put KB 424034 (an OVF certificate) first for "uplink
        # validation failed" and KB 453657 (TEP addresses) for "BGP validation failed" (#762 review R762-1). Its title must
        # name what the text names, or its body hold the text.
        # An error code in the text names its article by itself ("Edge deployment failed with VM_DEPLOYMENT_FAILED" -> KB
        # 327080, whose body does not hold the whole sentence).
        needles = [phrase] + [w for w in re.findall(r"[A-Za-z0-9_]+", phrase) if len(w) >= 10 and "_" in w and w != phrase]

        def carries(kb_id: str) -> bool:
            return any(self._article_carries(kb_id, needle) for needle in needles)
        if opened and (carries(opened) or (opened in held and self._titled_with(opened, phrase))):
            return out
        # An Edge KB that holds the text first, then any KB the search ranks that does ("… 'Create NSX Transport Node
        # Collection' 오류" is quoted in a KB outside the Edge list). Pages are not opened by number this way.
        ranked = list(dict.fromkeys(s.kb_id for s, _ in self.search(request, limit=60)))
        carriers = [kb_id for kb_id in held if carries(kb_id)]
        carriers.sort(key=lambda kb_id: ranked.index(kb_id) if kb_id in ranked else len(ranked))
        carriers += [kb_id for kb_id in ranked if kb_id.startswith("kb-") and kb_id not in held and carries(kb_id)]
        if carriers:
            # Asked again by number, in the person's language: the English text alone gave English chips (R762-5).
            tail = " 오류" if suggest.wants_korean(request) else ""
            again = self._answer_once(f"KB {carriers[0][3:]} {phrase}{tail}", **args)
            if isinstance(again, dict) and again.get("data"):
                return again
        listed = self.edge_deploy_catalog(request, args.get("max_chars", 0))
        return listed if listed is not None else out

    def edge_deploy_history(self, request: str) -> Optional[Dict[str, Any]]:
        """The answer to asks_edge_deploy_history where the Edge deploy-failure articles are loaded (NSX): the history is
        not read here, said plainly, with the questions that are answered. None elsewhere (vCenter's bundle): as before."""
        if not any(self.store.positions(f"kb-{i}") for i in EDGE_DEPLOY_CHIPS):
            return None
        korean = suggest.wants_korean(request)
        if korean:
            # "있습니다" assumed the Edges send their syslog there (R684-8): said as the condition it is.
            head = ("NSX Edge 배포 이력(언제·몇 번 실패했는지)은 이 도구가 읽지 않습니다. 이 환경에서 볼 수 있는 것은 지금의 Edge 노드 "
                    "상태와 NSX 알람이고, Edge 가 syslog 를 VCF Operations for Logs 로 보내도록 설정돼 있다면 그 로그는 거기서 볼 수 "
                    "있습니다. 배포 실패의 원인은 증상별 Broadcom KB 목록으로 찾을 수 있습니다.")
            # "Edge 배포 실패" is the sentence that opens the list ("… KB 목록 보여줘" opened the bundle's table of contents).
            chips = ["엣지 노드 상태 보여줘", "최근 NSX 알람 보여줘", "Edge 배포 실패"]
        else:
            head = ("This tool does not read the NSX Edge deploy history. What it reads here is the Edge nodes' current "
                    "state and the NSX alarms; if the Edges send their syslog to VCF Operations for Logs, their logs are there. "
                    "The causes of a failed deploy are in the Broadcom KBs by symptom.")
            # The route forms: "show edge node status" opened p.3954 and "show recent NSX alarms" p.4284 (R684-3).
            chips = ["edge node status", "recent NSX alarms", "Edge deployment failed"]
        return {"status": 200, "ok": True, "source": "kb", "headline": head, "data": [],
                "note": "이력을 지어내지 말 것 (the history is not read: do not invent one).",
                "used": {"source": "knowledge-base", "matched_by": "edge-deploy-history"},
                "next": chips, "_article": "", "_forget_article": True}

    def edge_deploy_catalog(self, request: str, max_chars: int = 0) -> Optional[Dict[str, Any]]:
        """The answer to asks_edge_deploy_failure: the loaded Edge deploy-failure KBs by symptom, and the support request
        when none matches. None when no article of the list is loaded.

        Under a cap the answer gets smaller in steps that keep it true (R671-2): the symptom texts go first (the group names
        stay), then whole groups -- the ones the sentence does not point at -- and the headline then says how many of how
        many it shows, names what it left out, and sends to Broadcom support only after those too. The groups the
        sentence names ("SDDC Manager", "Bare Metal", "라이선스") come first, so a cap never drops the one asked about."""
        groups = []
        for name, symptoms, ids, cue in EDGE_DEPLOY_GROUPS:
            held = [i for i in ids if self.store.positions(f"kb-{i}")]
            if held:
                # Whole English words: "port" is not in "transport", "tep" not in "step" (R671-12).
                named = re.search(rf"(?<![a-z])(?:{cue})(?![a-z])", request or "", re.I)
                groups.append((name, symptoms, held, bool(named)))
        if not groups:
            return None
        groups.sort(key=lambda g: not g[3])             # stable: the named groups first, the rest in table order
        total = sum(len(g[2]) for g in groups)
        korean = suggest.wants_korean(request)
        chips = [f"KB {i} 요약해줘" if korean else f"summarize KB {i}" for i in EDGE_DEPLOY_CHIPS
                 if self.store.positions(f"kb-{i}")]
        support = "Broadcom 지원(support.broadcom.com)에 SR 을 열어 지원을 받으세요."
        ask = "증상에 맞는 KB 번호로 물으면(예: KB 450478 요약해줘) 그 KB 를 엽니다."

        def build(shown: int, detail: bool) -> Dict[str, Any]:
            rows = [{"증상(Symptom)": f"{g[0]} — {g[1]}" if detail else g[0], "KB 번호": ", ".join(g[2])}
                    for g in groups[:shown]]
            left = groups[shown:]
            if not left:
                head = (f"NSX Edge 배포·재배포 실패에 관한 Broadcom KB {total}편을 증상 {len(groups)}묶음으로 정리했습니다. {ask} "
                        f"아래 증상에 맞는 KB 가 없으면 {support}")
            else:
                kept = sum(len(g[2]) for g in groups[:shown])
                head = (f"NSX Edge 배포·재배포 실패에 관한 Broadcom KB {total}편(증상 {len(groups)}묶음) 중 응답 상한 때문에 "
                        f"{shown}묶음({kept}편)만 실었습니다 — 빠진 묶음: {', '.join(g[0] for g in left)}. {ask} "
                        f"빠진 묶음까지 보고도 맞는 KB 가 없으면 {support}")
            out = {"status": 200, "ok": True, "source": "kb", "headline": head, "data": rows,
                   "note": "KB 번호와 증상만 옮길 것 (list the KBs as given; write no fix from memory).",
                   "used": {"source": "knowledge-base", "matched_by": "edge-deploy-catalog",
                            "groups": f"{shown}/{len(groups)}", "articles": total},
                   "_article": "", "_forget_article": True}
            if not detail:
                out.pop("note")                         # under a cap: the headline already says what the note says
            if chips:
                out["next"] = chips[:3]
            return out

        def fits(out: Dict[str, Any]) -> bool:
            return not max_chars or _wire({k: v for k, v in out.items() if not k.startswith("_")}) <= max_chars

        for detail in (True, False):
            out = build(len(groups), detail)
            if fits(out):
                return out
        for shown in range(len(groups) - 1, 0, -1):
            out = build(shown, False)
            if fits(out):
                return out
        # Not even one group fits: the count and the way on, nothing that could be read as the whole list.
        return {"status": 200, "ok": True, "source": "kb",
                "headline": (f"NSX Edge 배포 실패 KB {total}편 — 응답 상한으로 목록을 싣지 못했습니다. 증상을 더해 다시 묻거나, "
                             "맞는 KB 가 없으면 Broadcom 지원에 SR 을 열어 지원을 받으세요."),
                "data": [], "used": {"matched_by": "edge-deploy-catalog", "groups": f"0/{len(groups)}"},
                "_article": "", "_forget_article": True}
    def vsphere_eos_catalog(self, request: str) -> Optional[Dict[str, Any]]:
        """The answer to asks_vsphere_eos: one table of vSphere's lifecycle (VSPHERE_LIFECYCLE), a row per release with
        its GA, end of general support and end of technical guidance, the release asked in bold, the terms and the
        day the dates were checked in footnotes. None when none of the notices is loaded (NSX's bundle, a site without
        the add-on): those servers answered with the search before this table and still do."""
        if not any(self.store.positions(f"kb-{i}") for row in VSPHERE_LIFECYCLE for i in row[4]):
            return None
        version = eos_version(request)
        korean = suggest.wants_korean(request)
        unsure = "미확인⁴"
        year, month, day = VSPHERE_LIFECYCLE_AS_OF
        releases = [row[0] for row in VSPHERE_LIFECYCLE]
        # One release asked, and only one number that could be a release: that release's row alone (#659 G-47 -- the agent
        # model cut the seven-row table to the one asked anyway, losing the footnotes and leaving the bold as "**").
        # Anything else -- two releases, a span ("8 이상"), a date or count beside the release ("2026년 8월 기준"), a release
        # outside the table -- is the seven rows as before, the first release in bold: reading which of the numbers were
        # releases added rows nobody asked for and dropped the one outside the table (#702 R702-1, R702r2-1·2).
        single = version in releases and len(eos_versions(request)) == 1 and not _EOS_SPAN.search(request or "")
        # Every release asked is in bold, not the first alone (#764 K-43, R692-6: "vSphere 8 과 7 지원 종료일 비교" bolded 8.0
        # only). A month is no release ("2026년 8월 기준" -- eos_versions reads it, R702r2-1), so it is taken out first.
        bold = set(eos_versions(_EOS_MONTH.sub(" ", request or ""))) | {version}
        vsan = next((row for row in VSAN_ONLY_EOGS if row[0] == version and self.store.positions(f"kb-{row[2]}")
                     and re.search(rf"(?<![a-z])vsan\s*{re.escape(version)}(?![\d.])", request or "", re.I)), None)
        lines = ["| 버전 | GA¹ | EoGS² | EoTG³ | 공지 KB |", "|---|---|---|---|---|"]
        asked = None
        for release, ga, eogs, eotg, ids in VSPHERE_LIFECYCLE:
            held = [i for i in ids if self.store.positions(f"kb-{i}")]
            if release == version:
                asked = (release, eogs, eotg, held)
            if single and release != version:
                continue
            # A month only ("2023-11") is as much as two sources agree on: marked like an unknown day.
            cells = [f"vSphere {release}"] + [(d + "⁴" if len(d) == 7 else d) if d else unsure for d in (ga, eogs, eotg)] \
                + [", ".join(held) or "-"]
            # Bold picks the asked row out of others; a row by itself needs none, and bold was what broke (R702-5).
            if release in bold and not single:
                cells = [f"**{c}**" for c in cells]
            lines.append("| " + " | ".join(cells) + " |")
        more = [(what, i) for what, i in VSPHERE_EOS_MORE if self.store.positions(f"kb-{i}")]
        # The as-of line names the source of each column, row exceptions included (R697-1).
        footnotes = [
            "¹ GA(General Availability): 정식 출시일.",
            "² EoGS(End of General Support): 업데이트·패치·보안 수정과 일반 기술 지원이 끝나는 날.",
            "³ EoTG(End of Technical Guidance): EoGS 뒤 셀프 서비스 포털 위주의 안내 기간이 끝나는 날 -- 그 기간에도 새 하드웨어·OS "
            "지원, 보안 패치, 버그 수정은 없음(KB 318892).",
            *(["⁴ 공개 자료끼리 맞지 않아 비워 두거나(미확인) 일자가 맞지 않아 월까지만 적음."] if any("⁴" in line for line in lines) else []),
            f"{year}년 {month}월 {day}일 기준 -- GA·EoGS 는 Broadcom 제품 수명 주기 페이지(9.0 ESXi 는 VCF·VVF 9.0 행, 6.x GA·6.0 EoGS 는 "
            "공개 집계·KB 318892), EoTG 는 그 페이지에 값이 없어 공개 집계(endoflife.date 등)와 "
            "KB 318892 로 적은 일정이며 바뀔 수 있음. EOS·EOL 은 일반 용어이고 Broadcom 은 EoGS·EoTG 로 적는다.",
        ]
        if more:
            footnotes.append("관련: " + " · ".join(f"{what} KB {i}" for what, i in more))
        if asked:
            release, eogs, eotg, held = asked
            said = lambda d: (f"{d}(일자 미확인)" if len(d) == 7 else d) if d else "미확인"
            head = (f"vSphere {release} 의 일반 지원 종료(EoGS)는 {said(eogs)}, 기술 안내 종료(EoTG)는 {said(eotg)}"
                    f"입니다({year}년 {month}월 {day}일 기준)."
                    # The notice states the end of general support, not the technical guidance (R692-4): named apart.
                    + (f" 일반 지원 종료 공지는 KB {held[0]} 입니다." if held else ""))
        elif vsan:
            # The day the notice gives, said as the notice's; the table below is vSphere's and has no row for it.
            head = (f"vSAN {vsan[0]} 의 일반 지원 종료(EoGS)는 {vsan[1]} 입니다 -- KB {vsan[2]} 가 vSAN 6.5·6.6·6.7 과 vSphere 6.5·6.7 "
                    f"을 같은 날로 적습니다. 기술 안내 종료(EoTG)는 그 공지에 없고, 아래 vSphere 표에는 vSAN {vsan[0]} 행이 없습니다"
                    f"({year}년 {month}월 {day}일 기준).")
        elif version:
            # A release outside the table: said, and no other release's row offered as its answer.
            head = (f"vSphere {version} 의 일정은 아래 표에 없습니다 -- 표에 있는 버전들의 일정입니다. 물은 버전은 Broadcom 의 "
                    "제품 수명 주기 페이지에서 확인하세요.")
        else:
            head = f"vSphere 버전별 지원 종료 일정입니다({year}년 {month}월 {day}일 기준)."
        first = asked[3][:1] if asked else [vsan[2]] if vsan else []
        chips = [f"KB {i} 요약해줘" if korean else f"summarize KB {i}" for i in first]
        every = not single
        if single:
            chips.append(VSPHERE_EOS_ALL if korean else VSPHERE_EOS_ALL_EN)
        # A finished reply, printed as written (the gateway sends it as text): the bold row and the footnotes are the
        # point of this answer, and rows would leave the model to draw the table -- and to drop or move either.
        reply = head + "\n\n" + "\n".join(lines) + "\n\n" + "\n".join(footnotes)
        out = {"status": 200, "ok": True, "source": "kb", "headline": head, "reply": reply, "data": [],
               "note": "Print `reply` verbatim -- the table, its bold row and the footnotes as written; no other date.",
               "used": {"source": "knowledge-base", "matched_by": "vsphere-eos", "version": version or "-",
                        # Which rows were shown: the "나머지 보여줘" after it says what is left (R702-4).
                        "rows": "every" if every else "asked",
                        "as_of": "%04d-%02d-%02d" % VSPHERE_LIFECYCLE_AS_OF},
               "_article": ""}
        if chips:
            out["next"] = list(dict.fromkeys(chips))[:3]
        return out

    def _impact_again(self, request: str, found: List[Tuple[Section, float]], limit: int
                      ) -> Tuple[List[Tuple[Section, float]], Tuple[str, ...]]:
        """(the search to answer from, the impact words it left out): `found` again without the impact words when they alone
        put its first page there -- see answer() (#682 R682-4) and _IMPACT_FORM."""
        impact = tuple(impact_terms(request))
        if not (impact and found):
            return found, ()
        top = found[0][0]
        named = set(re.findall(r"[a-z0-9]+", f"{top.title} {top.heading}".lower()))
        groups = subject_groups(request)
        if (named & set(impact) and not (groups and _noun_count(groups, top.title, top.heading))) \
                or _impact_only_in_form(top, impact):
            return self.search(request, limit=limit, drop=impact), impact
        return found, ()

    def _vsphere_notices(self) -> List[str]:
        """The vSphere lifecycle notices this bundle holds (VSPHERE_LIFECYCLE's KB column), as KB numbers."""
        return [i for i in dict.fromkeys(i for row in VSPHERE_LIFECYCLE for i in row[4]) if self.store.positions(f"kb-{i}")]

    def eos_which_product(self, request: str) -> Optional[Dict[str, Any]]:
        """The answer to asks_eos_without_product where the vSphere notices are loaded: which product, and that the dates held
        are vSphere's. None elsewhere (NSX's bundle): the search answers, as before."""
        held = self._vsphere_notices()
        if not held:
            return None
        korean = suggest.wants_korean(request)
        if korean:
            head = ("어느 제품의 지원 종료인지 알려 주세요. 버전별 지원 종료 일정을 답할 수 있는 것은 vSphere(ESXi·vCenter·vSAN)와 VCF 입니다"
                    f"(vSphere 공지 KB {'·'.join(held)}). NSX 4.x·Aria 8.18.x 는 이름을 적으면 답하고, 그 밖의 NSX·Aria 와 VMware Tools 의 일정은 적재돼 있지 않으니 Broadcom 제품 "
                    "수명 주기 페이지에서 확인하세요.")
        else:
            head = ("Which product's end of support? The release dates answered here are VCF's and vSphere's (ESXi, vCenter, vSAN; "
                    f"notices KB {', '.join(held)}). NSX 4.x and Aria 8.18.x are answered by name; the other NSX and Aria releases and VMware Tools are not loaded -- see Broadcom's "
                    "Product Lifecycle page.")
        return {"status": 200, "ok": True, "source": "kb", "headline": head, "reply": head, "data": [],
                "note": "Print `reply` verbatim -- ask which product; no date from memory.",
                "used": {"source": "knowledge-base", "matched_by": "eos-which-product"},
                "next": [VSPHERE_EOS_ALL if korean else VSPHERE_EOS_ALL_EN], "_article": ""}

    def _has_heading(self, heading: str) -> bool:
        """Whether an operations memo section with this heading is loaded (the hint above is useless, and changes the
        search, where it is not)."""
        try:
            return any(heading in (self.store.section(p).heading or "") for kb_id in self.store.doc_ids()
                       if str(kb_id).startswith("opsnote") for p in self.store.positions(kb_id))
        except Exception:                    # the store's shape is the loader's; no memo is the safe reading
            return False

    def log_places(self, request: str) -> Optional[Dict[str, Any]]:
        """The answer to a question about where logs are when it names a component of the operations note's tables ("hostd 로그
        위치", "vmkernel 로그 위치", "vpxa 로그 경로", "NSX Manager 로그 어디") : the rows of that component --
        every product's row when more than one has it -- from the note itself (#764 K-61). None for any other sentence
        (a product named alone included), or where the note is not loaded: the search answers, as before."""
        # A fault beside the component ("NSX Edge 배포 실패 로그 위치") is the question of the page about that fault: not this one.
        if not asks_log_place(request) or _LOG_PLACE_FAULT.search(request):
            return None
        sections = [(kb_id, self.store.section(p).heading, self.store.section(p).text)
                    for kb_id in self.store.doc_ids() if str(kb_id).startswith("opsnote")
                    for p in self.store.positions(kb_id)]
        places = parse_log_places(sections)
        if not places:
            return None
        named, words = log_places_named(request, places)
        korean = suggest.wants_korean(request)
        if named:
            blocks, shown = [], []
            for place, rows in named:
                blocks.append(f"**{place.label}**\n{rows[0].header}\n" + "\n".join(r.row for r in rows))
                shown.append(place)
            names = ", ".join(words)
            if len(named) > 1:
                lead = (f"'{names}' — {len(named)}개 제품의 로그 위치에 있습니다. 제품별 행을 모두 적습니다." if korean else
                        f"'{names}' is in the log locations of {len(named)} products; every product's row is shown.")
            else:
                lead = (f"'{names}' 로그 위치입니다." if korean else f"Where '{names}' logs are.")
        else:
            # A product named alone ("vCenter 로그 위치") is the documents' question, as the admin decided for #782: the
            # search answers it (KB 312194 for vCenter), not this table.
            return None
        source = f"출처: 운영 메모({shown[0].kb_id}) — " + ", ".join(f"'{p.label}'" for p in shown)
        reply = lead + "\n\n" + "\n\n".join(blocks) + "\n\n" + source
        # The chip is the heading as the note holds it ("ESXi 호스트 로그 위치 (p.1) 보여줘"), the form the search's own answers
        # offer: "<label> 전체 보여줘" read as a host list ("호스트 4대를 표시…") and, for NSX, as a counter-question (admin QA of #801).
        chips = [f"{p.section} 보여줘" for p in shown][:3]
        return {"status": 200, "ok": True, "source": "kb", "headline": lead, "reply": reply, "data": [],
                "note": ("운영 메모의 표를 그대로 옮긴 답 -- 표의 행만 쓰고 다른 파일·경로를 기억으로 더하지 말 것 (print `reply` as written: "
                         "the rows are the note's own, add no other file or path from memory)."),
                "used": {"source": "knowledge-base", "matched_by": "log-component", "component": list(words),
                         "products": [p.label for p in shown], "document": shown[0].kb_id},
                "next": chips, "_article": ""}

    def _not_vsphere_notice(self, request: str, out: Any) -> Any:
        """A search answer that opened a vSphere lifecycle notice for another product's end of support is no answer (#764
        K-36·K-37, R679r3-4): "VCF 5.2 지원 종료 공지" opened KB 326984 -- vSphere 6.5/6.7/7.0 dates read as VCF's. It says
        the other product's notice is not loaded instead; any other page it opened stands."""
        if not self._vsphere_notices():
            return out          # NSX's bundle: none of this is said where no notice is loaded
        product = eos_other_product(request)
        # A device or a feature of vSphere losing support (#764 K-37, R679r3-3): once the release table left these
        # sentences, the search opened KB 326984 for "vSAN 지원 종료된 디스크 컨트롤러" -- the vSAN releases' dates.
        feature = not product and bool(_EOS_PRODUCT.search(request or "") and _EOS_ASKED.search(request or "")
                                       and _EOS_FEATURE.search(request or ""))
        part = eos_part(request) if feature else ""
        opened = str((out or {}).get("_article") or "").removeprefix("kb-") if isinstance(out, dict) else ""
        if part and opened not in self._vsphere_notices():
            # Review R771-2: the table is taken away only for the part's own document or "not found" with the reason; any
            # other document the search opens for it is answered with the table, as before #764.
            if isinstance(out, dict) and out.get("data"):
                if part in _opened_title_520(out).lower():
                    return out
                return self.vsphere_eos_catalog(request) or out
        elif not (product or feature) or not isinstance(out, dict) or opened not in self._vsphere_notices():
            return out
        if feature:
            head = ("적재된 KB 에 그 기능·장치의 지원 종료 문서가 없습니다. 적재된 지원 종료 공지는 vSphere 릴리스의 일정이라 "
                    "그 날짜로 답하지 않습니다. Broadcom 호환성 가이드(HCL)나 해당 릴리스의 릴리스 노트에서 확인하세요."
                    if suggest.wants_korean(request) else
                    "No end-of-support document for that device or feature is loaded -- the notices here give vSphere releases' "
                    "dates, not its. See the Broadcom Compatibility Guide or the release notes.")
        elif suggest.wants_korean(request):
            head = (f"적재된 KB 에 {product} 의 지원 종료 공지가 없습니다. 적재된 지원 종료 공지는 vSphere(ESXi·vCenter·vSAN) "
                    f"것뿐이라 그 날짜로 답하지 않습니다. {product} 의 일정은 Broadcom 제품 수명 주기 페이지에서 확인하세요.")
        else:
            head = (f"No {product} end-of-support notice is loaded -- the notices here are vSphere's (ESXi, vCenter, vSAN), and their "
                    f"dates are not {product}'s. See Broadcom's Product Lifecycle page.")
        missed = fresh(NOT_FOUND)
        # NOT_FOUND's own sentence first: the gateway reads a document miss by it (handover.document_rank).
        missed.update(headline=f"{NOT_FOUND['headline'].rstrip('.')} -- {head}", _article="")
        missed["note"] = EOS_REASON_NOTE
        missed["used"] = {"source": "knowledge-base", "matched_by": "eos-other-product"}
        return missed

    def best_practice_pages_520(self) -> List[Dict[str, str]]:
        """The sections and articles titled as best practices, in load order: {"ref": "p.2895" | "KB 344708",
        "name": the heading without its page, "ask": the sentence that opens it, "text": what a subject is matched in}.
        Read from the loaded index, so it follows the bundle; computed once per index size."""
        cached = self.__dict__.get("_bp_pages_520")
        if cached is not None and cached[0] == self.store.count():
            return cached[1]
        pages: List[Dict[str, str]] = []
        seen = set()
        for section in self.store.all_sections():
            heading, title = section.heading or "", section.title or ""
            in_heading = bool(_BP_ENGLISH.search(heading))
            if not in_heading and not _BP_ENGLISH.search(title):
                continue
            page = _BP_PAGE.search(heading)
            number = re.sub(r"\D", "", section.kb_id) if section.kb_id.startswith("kb-") else ""
            if page:
                ref, name = f"p.{page.group(1)}", _BP_PAGE.sub("", heading).strip()
                ask = f"{name} ({ref}) 보여줘"
            elif number:
                ref, name = f"KB {number}", (heading if in_heading else title).strip()
                ask = f"{ref} 보여줘"
            else:
                continue
            if (ref if number else ref + name) in seen:
                continue
            seen.add(ref if number else ref + name)
            pages.append({"ref": ref, "name": name, "ask": ask, "text": name if page else f"{heading} {title}"})
        # The product documents first, by page, then the KB articles by number: the list reads the same on every start.
        pages.sort(key=lambda p: (p["ref"].startswith("KB"), int(re.sub(r"\D", "", p["ref"]) or 0)))
        self.__dict__["_bp_pages_520"] = (self.store.count(), pages)
        return pages

    @staticmethod
    def _bp_opened_520(out: Dict[str, Any], pages: List[Dict[str, str]]) -> Optional[Dict[str, str]]:
        """The best-practices page an answer opened, by its page or article number, else by its heading: a KB article
        opens on a section ("KB 313886 · Issue/Introduction") whose heading does not say the article's title."""
        rows = out.get("data") or []
        first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
        where = f"{out.get('headline') or ''} {first.get('section') or ''}"
        number = re.sub(r"\D", "", str(first.get("kb_id") or "")) if str(first.get("kb_id") or "").startswith("kb-") else ""
        refs = set(re.findall(r"p\.\d+", where)) | {f"KB {n}" for n in re.findall(r"KB (\d+)", where)}
        if number:
            refs.add(f"KB {number}")
        title = _opened_title_520(out).lower()
        return next((p for p in pages if p["ref"] in refs or p["name"].lower() in title), None)

    def _holds_power_on_failures(self) -> bool:
        """Whether an article here is titled for a VM that fails to power on. Without one (the NSX bundle) those words find the API
        books' sample code, and the sentence is searched as it is typed."""
        cached = self.__dict__.get("_power_on_failures")
        if cached is None or cached[0] != self.store.count():
            held = any(s.kb_id.startswith("kb-") and re.search(r"fail\w*\s+to\s+power", s.title or "", re.I) for s in self.store.all_sections())
            cached = self.__dict__["_power_on_failures"] = (self.store.count(), held)
        return cached[1]

    def _opened_stems(self, out: Dict[str, Any]) -> frozenset:
        """The words of what an answer opened, title and body: the whole KB article, or the manual page. Empty when it is not known."""
        article, page = str(out.get("_article") or ""), re.search(r"p\.\d+", _opened_title_520(out))
        return _bp_stems(" ".join(f"{s.title} {s.heading} {s.english or s.text}" for s in map(self.store.section, self.store.positions(article))
                                  if article.startswith("kb-") or (page and f"({page.group(0)})" in (s.heading or ""))) if article else "")

    @staticmethod
    def _bp_labels_520(pages: List[Dict[str, str]]) -> str:
        """ "vSAN Networking (p.2895), Working with vSAN Stretched Clusters (p.2915) 외 3편" -- the words "Best Practices
        for" are what the sentence already says."""
        shown = pages[:BP_LIST_MAX]
        text = ", ".join(f"{' '.join(_BP_TITLE_WORDS.sub(' ', p['name']).split()).strip(' -:') or p['name']} ({p['ref']})"
                         for p in shown)
        return text + (f" 외 {len(pages) - len(shown)}편" if len(pages) > len(shown) else "")

    def _best_practice_lead_520(self, request: str, out: Optional[Dict[str, Any]], pages: List[Dict[str, str]],
                                args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        subject = best_practice_subject_520(request)
        # Words no title can be checked for are still the sentence's subject: such a sentence keeps the search's
        # answer, as before #520, instead of the whole list (601R-2).
        unread = [] if subject else best_practice_unread_520(request)
        said = " ".join(typed for _w, typed in subject) or " ".join(unread)
        fits = [p for p in pages if best_practice_page_fits_520(subject, p["text"])]
        # Two or more English words, the titles' own language: matched without their endings too, "encrypted VMs" is p.8850 Best
        # Practices for Virtual Machine Encryption (#1170 QA D-3).
        latin = [word for word, typed in subject if typed.isascii() and word not in _BP_PRODUCTS]
        stems = _bp_stems(" ".join(latin)) if len(latin) >= 2 and len(latin) == len(subject) else frozenset()
        if stems and not fits:
            fits = [p for p in pages if stems <= _bp_stems(p["text"])]
        found = isinstance(out, dict) and bool(out.get("data"))
        everything = f"문서의 모범 사례(Best Practices)는 {len(pages)}편입니다. " + BP_PICK
        if not subject and not unread:
            # "모범 사례", "VCF 모범 사례 알려줘": no page is opened unasked -- the list is the answer.
            return self._best_practice_list_520(pages, pages, everything, args)
        this = self._bp_opened_520(out, pages) if found else None
        if fits and this not in fits:
            if len(fits) > 1:
                # Several pages say the subject and the search opened none of them: which one is the reader's to pick
                # ("스냅샷 모범 사례" opened the lowest-numbered article, "스냅샷 best practices" another -- 614-6).
                return self._best_practice_list_520(
                    fits, fits, f"문서의 {said} 모범 사례(Best Practices)는 {len(fits)}편입니다. " + BP_PICK, args)
            # The one page whose title says the subject is the answer, whatever ranked first ("vSAN 스트레치 클러스터
            # 모범 사례" opened KB 326849 Steps with p.2915 in the bundle).
            opened = self._answer_once(fits[0]["ask"], **args)
            if isinstance(opened, dict) and opened.get("data"):
                out, found, this = opened, True, fits[0]
        if not found:
            # The search found nothing and no title in the list matched. Said as what was checked, not as a fact about
            # the documents: the title match is by words, and a Korean word the dictionary does not know is not
            # checked at all (601R-1, 601R-2). Only what stands in front of "모범 사례" is quoted: with nothing there the
            # words left are the asking, and the sentence gets #601's whole list as one with no words left does (647-1).
            named = said if subject else " ".join(best_practice_named_520(request, unread))
            if not named:
                return self._best_practice_list_520(pages, pages, everything, args)
            return self._best_practice_list_520(
                pages, pages, f"'{named}' 모범 사례(Best Practices)는 문서 검색과 모범 사례 쪽 제목에서 찾지 못했습니다"
                              f"(not found). 문서의 모범 사례는 {len(pages)}편입니다.", args)
        opened_stems = self._opened_stems(out) if stems and not fits else frozenset()
        if opened_stems and not stems & opened_stems and not any(2 * len(stems & _bp_stems(p["text"])) >= len(stems) for p in pages):
            # "storage path health best practice?" (#1170 Q-5) opened snapshots of SSO nodes as "the closest". Said as not found only
            # when the page opened has none of the words, in its body either, and no best-practices title has half of them: "NTP
            # sync" is KB 318545, whose title says time keeping, and "alerts tuning" has p.4639 (#1170 QA D-3). NOT_FOUND's own
            # sentence first and no rows, so the gateway reads a miss and may ask the other documents (handover.document_rank).
            missed = fresh(NOT_FOUND)
            missed["headline"] = (f"{NOT_FOUND['headline']} '{said}' 모범 사례(Best Practices)는 문서 검색과 모범 사례 쪽 제목에서 찾지 못했습니다"
                                  f"(not found). 문서의 모범 사례는 {len(pages)}편입니다.")
            missed["next"] = ["모범 사례 목록 보여줘"]
            missed["used"] = {"source": "knowledge-base", "matched_by": "no-best-practice-page"}
            return missed
        if this is None or this not in fits:
            # The search's page, whatever it is. No "there is no such page": a title that says the subject in other
            # words, or one word more, failed the word match -- "VM 스냅샷 모범 사례" was told there was none with KB
            # 318825 Best practices for using VMware snapshots in the list (601R-1). Also a best-practices page the
            # subject does not name: "N편입니다" would call it the subject's (614-4).
            leads = [f"질문에 가장 가까운 문서를 보여 드립니다. 모범 사례(Best Practices) 쪽 {len(pages)}편의 목록은 "
                     "'모범 사례 목록 보여줘' 로 볼 수 있습니다.",
                     # No count in the short form: at 2,800 lean it was longer than #601's and three answers lost
                     # their lead to the cap (647-4).
                     "가장 가까운 문서입니다(목록: '모범 사례 목록 보여줘')."]
        else:
            many = len(fits) > 1
            leads = [f"문서의 {said} 모범 사례(Best Practices)는 {len(fits)}편입니다: {self._bp_labels_520(fits)}."
                     + (f" 그중 {this['ref']} 를 보여 드립니다." if many else ""),
                     f"문서의 {said} 모범 사례(Best Practices) {len(fits)}편: "
                     + ", ".join(p["ref"] for p in fits[:BP_LIST_MAX]) + (f" -- 그중 {this['ref']}." if many else "."),
                     f"모범 사례(Best Practices) {len(fits)}편 중 {this['ref']}."]

        def with_lead(lead: str, chips: Optional[List[str]]) -> Dict[str, Any]:
            # A key of its own, ahead of `headline`: the tool layer reads the document reference off the front of
            # `headline` for its "… 요약해줘" chip, and a lead pasted there became that chip (614-1).
            decorated: Dict[str, Any] = {}
            for key, value in out.items():
                if key in ("lead", "note") or (key == "next" and chips is not None):
                    continue
                if key in ("headline", "data") and "lead" not in decorated:
                    decorated["lead"] = lead
                decorated[key] = value
            decorated.setdefault("lead", lead)
            if chips:
                decorated["next"] = chips
            decorated["note"] = ("Line 1: paste `lead` unchanged, then a blank line. " + str(out.get("note") or "")).strip()
            return decorated

        # The passage was sized to the cap before the lead was known, and sizing it smaller moved where "나머지 보여줘"
        # reads on from. So the lead gives way instead: its long form, then page numbers only, then with fewer chips --
        # never the chip that reads on (614-8); an answer with no room at all goes out as it was.
        cap = args.get("max_chars") or 0
        chips = list(out.get("next") or [])
        on = [c for c in chips if c in _CONTINUE_PROMPTS]
        tries = ([(lead, None) for lead in leads]
                 + [(lead, on + [c for c in chips if c not in on][:n]) for lead in leads[1:]
                    for n in range(len(chips) - len(on) - 1, -1, -1)])
        for lead, kept in tries:
            decorated = with_lead(lead, kept)
            if not cap or _wire({k: v for k, v in decorated.items() if not k.startswith("_")}) <= cap:
                return decorated
        return out

    def _best_practice_list_520(self, pages: List[Dict[str, str]], offered: List[Dict[str, str]], head: str,
                                args: Dict[str, Any]) -> Dict[str, Any]:
        """The list of best-practices pages as a document answer -- a headline, then one titled passage -- the shape
        the model copies faithfully (see the related-articles answer)."""
        cap = args.get("max_chars") or 0
        shown, chips = len(pages), [p["ask"] for p in offered[:3]]

        def build() -> Dict[str, Any]:
            lines = [f"- {p['name']} ({p['ref']})" for p in pages[:shown]]
            if shown < len(pages):
                lines.append(f"- 외 {len(pages) - shown}편")       # never cut unsaid
            rows = [{"title": "문서의 모범 사례(Best Practices)", "excerpt": "\n".join(lines)}]
            out = {"status": 200, "ok": True, "source": "kb", "headline": head, "data": rows,
                   "note": ("This answer is COMPLETE. Docs, not this environment. Line 1: paste `headline`; then the list "
                            "under its bold `title`, character for character. Add nothing -- do not write what a page "
                            "says from memory. Do NOT call any tool now: the `next` lines are questions the person may "
                            "ask next."),
                   "used": {"source": "knowledge-base", "matched_by": "best-practice-list", "documents": self.documents}}
            if chips:
                out["next"] = list(chips)
            return out
        out = build()
        # Measured as it goes out: the note and the chips weigh more than the list on a small cap. Entries give way
        # first (the line says how many are left), then the chips.
        while cap and _wire(out) > cap and (shown > 3 or chips):
            if shown > 3:
                shown -= 1
            else:
                chips.pop()
            out = build()
        return out

    def _answer_once(self, request: str, limit: int = 2, max_chars: int = 0,
                     lean: bool = False, must_carry: str = "", near: str = "") -> Optional[Dict[str, Any]]:
        """문서 답 + "이어서 물어볼 것".

        `_answer` 의 출구가 여럿(문서 번호로 연 것, 쪽번호, 요약, 검색)이라
        제안은 여기 한 곳에서 붙인다. 가지마다 붙이면 한 가지를 빠뜨린다 --
        실제로 빠뜨렸다.
        """
        # 답을 상한까지 꽉 채우면 제안이 들어갈 자리가 없다. 몫을 떼는 일은
        # `_cap_for` 가 한다(번역 상한으로 깎인 뒤에 떼야 하므로).
        # NSX_KB_SUGGEST_CHARS=0 이면 이 동작을 끈다.
        body_text = _ARTICLE_REF.sub(" ", request or "")
        whole = bool(self.full_chars and self.article_id_in(request) and _WHOLE_ARTICLE.search(body_text)
                     and not _NOT_WHOLE.search(body_text) and not wants_outline(request))
        if whole:
            # The whole article: one page as large as NSX_KB_FULL_CHARS, no first-page cut, no translation
            # cap (the note says to print it as it is). Past that size the article pages as before.
            max_chars = self.full_chars
        page_cap = max_chars if whole else (min(max_chars, self.first_page) if self.first_page and max_chars else max_chars)
        self._full_cap = max_chars if page_cap != max_chars else 0
        self.withheld = False
        self._full_asked = whole
        self._near = near       # the document being read: which manual a bare "(p.N)" means (`page_ref_in`)
        try:
            out = self._answer(request, limit=limit, max_chars=page_cap,
                               lean=lean, must_carry=must_carry)
            if whole and isinstance(out, dict):
                # One note, not two: the lean note's "translate line by line" contradicted "as it is" (QA F3).
                # Translating 3-4 thousand English characters is what kills the 16K turn, so the article is pasted.
                out["note"] = ("The whole article (전문) as asked: paste `headline`, then every `excerpt` exactly as "
                               "written, in its own language -- nothing summarised, translated or dropped. "
                               "Documentation, not this environment.")
                out["_whole"] = True
                if out.get("more") == "yes":
                    out["note"] += " Longer than NSX_KB_FULL_CHARS: the rest pages with '나머지 보여줘'."
            if isinstance(out, dict) and page_cap != max_chars:
                # What the full page would have carried from other sections and the short one does not
                # ("나머지 보여줘" continues this section only): one line each, so nothing is dropped
                # silently -- KB 320280's "do not use services.sh restart" warnings were (QA M1 on f6cdfa3).
                # Measured without the summary: the opening page holds none, and with it the full
                # page dropped KB 318352's Symptoms, so no pointer said where they were (M1 on #19).
                self._no_summary = True
                try:
                    full = self._answer(request, limit=limit, max_chars=max_chars, lean=lean,
                                        must_carry=must_carry)
                finally:
                    self._no_summary = False
                self._point_to_dropped(out, full, page_cap)
        finally:
            self._full_cap = 0
            self._full_asked = False
        if isinstance(out, dict) and out.pop("_summary_next", None) and isinstance(out.get("_continue"), dict):
            out["_continue"]["summary"] = True
        if isinstance(out, dict):
            cap = self._cap_for(out.get("_article", ""), max_chars, lean,
                                request, reserve=False)
            self._enforce_translate_cap(out, cap)
            # On the 16K layout `next` is measured against the answer's own cap, not the translation
            # cap: it is copied, never translated, and under the translation cap a whole Resolution
            # (KB 326186, 1,989 of 2,000) left no room for the remedy offers (2026-10-22). The 4K
            # layout keeps every line under the translation cap -- there the output itself is tight.
            wide = self.shape == "prose" and cap and max_chars
            self._offer_next(out, request, max(cap, max_chars) if wide else cap)
        return out

    def _point_to_dropped(self, out: Dict[str, Any], full: Any, limit: int = 0) -> None:
        """A line for each section the full page carried that the short opening page does not: a warning
        it holds (Do not / NOTE / WARNING) with its condition, else its name, with the question that
        opens it. Only while the page stays within `limit` (+ a pointer's room)."""
        if not isinstance(full, dict):
            return
        rows = out.get("data") or []
        if not isinstance(rows, list):
            return
        shown = " ".join(re.sub(r"\s+", " ", r.get("excerpt", "")) for r in rows if isinstance(r, dict))
        first = _without_core_mark(str(out.get("headline", "")).split(" · ", 1)[-1])
        number = str(out.get("headline", "")).split(" · ", 1)[0]
        # Sections after the opening one come with "나머지 보여줘" (paging reads forward); only those
        # before it (Issue/Introduction, Symptoms, Cause ...) are never reached that way.
        positions = self.store.positions(out.get("_article", ""))
        order = [(self.store.section(p).heading or "(intro)") for p in positions]

        def place(name: str) -> int:
            # Shown titles may be cut ("... is..."): match a heading by its start.
            stem = _title_stem(name)
            return next((i for i, h in enumerate(order) if h == name or (stem and h.startswith(stem))), -1)
        at = place(first)
        # What "나머지 보여줘" will reach (#19 reads the part before the answer after its end):
        # a name pointer to it says nothing paging does not (L1 on #19, aa9260c's intent).
        page = out.get("_continue") if isinstance(out.get("_continue"), dict) else {}
        reached: set = set()
        if page.get("pos") in positions:
            reached = {p for p in positions if p >= page["pos"]}
            then = page.get("then") if isinstance(page.get("then"), dict) else {}
            if then.get("pos") in positions:
                stop = then.get("until") if isinstance(then.get("until"), int) else None
                reached |= {p for p in positions if p >= then["pos"] and (stop is None or p < stop)}
        added = 0
        for row in full.get("data") or []:
            if not isinstance(row, dict) or not row.get("title") or added >= 2:
                continue
            title = _without_core_mark(str(row["title"]))
            head = re.sub(r"\s+", " ", row.get("excerpt", ""))[:60]
            if title == first or not head or head in shown:
                continue
            stem = _title_stem(title)
            where = place(title)
            if at >= 0 and where > at:
                continue                          # unplaced: point to it
            # A cut title as a short label that still opens the section (QA L1: "... is...").
            label = title if stem == title else " ".join(stem.split()[:5])
            ref = f"{row.get('ref') or number} {label}".strip()
            text = self.store.section(positions[where]).text if where >= 0 else row.get("excerpt", "")
            said = _warning_said(shape_excerpt(text))
            if not said and where >= 0 and positions[where] in reached:
                # A warning line stays: it carries the warning itself onto the page the reader
                # acts on (KB 320280: no services.sh restart on vSAN/LACP/NSX hosts).
                continue
            if said:
                line = f"주의({ref}): {said} — '{ref}' 로 보기"
            else:
                line = f"이 쪽에 안 실은 절: {label} — '{ref}' 로 보기"
            if limit and _wire({k: v for k, v in out.items() if not k.startswith("_")}) + len(line) > limit + 300:
                break
            rows.append({"ref": row.get("ref") or number, "title": title, "excerpt": line})
            added += 1
        if added and self._full_cap + DOC_NEXT_TURN_ROOM >= self._RICH_CAP:
            # Titled and counted again with these lines: the note said "print all 2" over three
            # passages (F2 Q3, 10-23), and a lone untitled first passage now has company.
            note = _NOTE_PASSAGES_RX.sub("", str(out.get("note") or "")).replace(NOTE_PASSAGE, "")
            out["note"] = note
            self._title_rows(out)

    def _enforce_translate_cap(self, out: Dict[str, Any], cap: int) -> None:
        """번역하라고 적어 보내는 답은 반드시 상한 안이어야 한다.

        답을 만드는 길이 여럿이라(문서 번호, 쪽번호, 절 이름, 요약, 검색)
        한 곳만 놓쳐도 그 길로 온 질문에서 턴이 죽는다. 실제로 요약 경로가
        985자를 번역하라고 내보내 죽었다. 그래서 마지막에 한 번 더 본다.

        붙여 넣는 답(note 가 verbatim)은 번역 비용이 없으므로 건드리지
        않는다. 줄일 때는 마지막 발췌를 문장 경계에서 자른다.

        Args:
            out: 다 만들어진 답. 제자리에서 고친다.
            cap: 이 답에 걸리는 진짜 상한.
        """
        # 번역을 시키는 답만 줄인다 -- LITERAL 도 문장은 옮기므로 같은 값.
        if not cap or out.get("note") not in (NOTE_LEAN, NOTE_LEAN_LITERAL):
            return
        rows = out.get("data") or []
        for _ in range(8):
            visible = {k: v for k, v in out.items() if not k.startswith("_")}
            over = _wire(visible) - cap
            if over <= 0 or not rows:
                return
            last = rows[-1]
            excerpt = last.get("excerpt") or ""
            room = len(excerpt) - over - 4
            if room < 120:
                if len(rows) > 1:
                    rows.pop()          # 마지막 한 줄은 통째로 뺀다
                    continue
                room = 120
            cut = _cut_at_boundary(excerpt, room).rstrip()
            if not cut:                 # opens with a row that does not fit
                if len(rows) > 1:
                    rows.pop()
                    continue
                cut = excerpt[:room].rsplit(" ", 1)[0].rstrip()
            if cut == excerpt:
                return                  # 더 줄일 경계가 없다
            last["excerpt"] = cut
            out["more"] = MORE          # 잘랐으니 이어볼 것이 있다

    def _answer(self, request: str, limit: int = 2, max_chars: int = 0,
                lean: bool = False, must_carry: str = "") -> Optional[Dict[str, Any]]:
        """Answer a question from the documents, or None when none fits.

        Args:
            request: The user's sentence.
            limit: How many passages to include.
            max_chars: The platform response cap. When the assembled answer is
                bigger, passages are dropped and then the excerpts trimmed --
                an answer that arrives cut in half is worse than a shorter one.

        Returns:
            A result dict carrying `source: "kb"`, the matched passages with
            their KB id, title, heading and excerpt, and a note telling the
            model to say this came from a document. None when nothing scored
            above `min_score` -- the caller then falls through to the API path.
        """
        # "요약해줘": the map of the document, not the document. Before the
        # other gates -- "KB 318352 요약" names an article, and without this
        # it would open at the top and page from there.
        asked = request
        if _PAGE_MARKED.search(request or ""):
            named = self.page_ref_in(request)
            if named:
                asked = _asked_apart_from_the_title(request, self.store.section(named["pos"]).heading)
        if wants_outline(asked):
            target = (self.article_id_in(request)
                      or (self.page_ref_in(request) or {}).get("kb_id"))
            if not target:
                # Twelve, not one: search() reranks its first limit*8 candidates, and with one the general pages were not
                # among the eight -- "vCenter 업그레이드 절차 요약해줘" mapped the REST API book (p.8313, 205 sections) while the
                # same search with the answer's own limit puts p.2581 first (#530 F11, #460 admin QA).
                # The impact words are weighed as answer() weighs them (#764 K-38, R682r3-2): "SSO 다운되면 무슨 영향인지
                # 요약해줘" mapped KB 443240, the License Server Downtime article answer() leaves.
                found, _ = self._impact_again(request, self.search(request, limit=12), 12)
                target = found[0][0].kb_id if found else ""
            if target:
                # 요약도 모델이 한국어로 옮긴다. 번역 상한을 안 물리면
                # 985자짜리 목차가 나가고 그 번역에서 턴이 죽는다.
                mapped = self.outline(
                    target,
                    max_chars=self._cap_for(target, max_chars, lean, request),
                    lean=lean)
                if mapped is not None:
                    mapped["_article"] = target
                    return mapped

        # A manual page called by its page number is that page.
        page_ref = self.page_ref_in(request)
        if page_ref:
            opened = self.continue_from(page_ref, max_chars=max_chars, lean=lean,
                                        opening=True, request=request)
            if opened is not None:
                if isinstance(opened.get("used"), dict):
                    opened["used"]["matched_by"] = "page number"
                opened["_article"] = page_ref["kb_id"]
                return opened

        # An article called by number is returned whatever it scores.
        named = self.article_id_in(request)
        if named:
            # Read the sentence WITHOUT the article number: see _ARTICLE_REF.
            body = _ARTICLE_REF.sub(" ", request or "")
            # The cap a passage of this article gets. Before this the whole
            # branch ran uncapped: "KB 318352 해결 방법 알려줘" shipped 1,190
            # characters against a 1,000 cap, with no `more` to continue it,
            # and the model died rendering it.
            max_chars = self._cap_for(named, max_chars, lean, request)
            if not self._asks_for_a_part(body):
                # "KB 318352 보여줘" asks for the article, so it opens at the
                # top and pages on -- Issue, Symptoms, Cause, Resolution --
                # instead of whichever section happened to share a word.
                opened = self.continue_from(
                    {"kb_id": named, "pos": self._opening_section(named),
                     "offset": 0},
                    max_chars=max_chars, lean=lean, opening=True,
                    request=request)
                if opened is not None:
                    if isinstance(opened.get("used"), dict):
                        opened["used"]["matched_by"] = "article id"
                    opened["_article"] = named
                    return self._tag_alias(opened, request, named)
            # "KB 318968 해결 방법" asks for the resolution and the steps
            # that follow it. Choosing by word overlap alone returns an
            # Additional Information fragment.
            wants_steps = bool(asks_for_more(request)) or any(
                word in body.lower()
                for word in ("해결", "절차", "방법", "단계", "조치",
                             "resolution", "steps", "fix", "how"))
            # Read on from the Resolution, through the same machinery as
            # every other answer: cut at a sentence, offer `more`, keep a
            # `_continue` so "나머지 보여줘" reaches the steps that follow.
            start = self._answer_section(named) if wants_steps else None
            if start is not None:
                opened = self.continue_from({"kb_id": named, "pos": start,
                                             "offset": 0},
                                            max_chars=max_chars, lean=lean,
                                            opening=True, request=request)
                if opened is not None:
                    if isinstance(opened.get("used"), dict):
                        opened["used"]["matched_by"] = "article id"
                    opened["_article"] = named
                    return self._tag_alias(opened, request, named)
            terms_named = set(tokenize(body) + expand_korean(body)
                              + expand_kb_terms(body))
            # The heading counts double, as it does in search: "원인이 뭐야"
            # expands to "cause", and the word that names the Cause section
            # is its heading -- its body may never say it.
            ranked = sorted(
                self.store.positions(named),
                key=lambda pos: -(len(terms_named & set(tokenize(self.store.section(pos).text)))
                                  + 2 * len(terms_named & set(tokenize(self.store.section(pos).heading)))))
            picked = [self.store.section(pos) for pos in ranked]
            # A section asked for by its name ("KB 320280 Issue/Introduction") opens from its top through
            # the paging, like the Resolution above: whole within the cap, or cut at a boundary with a
            # page to continue. Its excerpt was cut at the excerpt size with nothing to continue --
            # 320280's warnings stopped at "If NSX is configured" (QA M2 on 456f4bf).
            top = picked[0] if picked else None
            if top is not None and terms_named & set(tokenize(top.heading)):
                opened = self.continue_from({"kb_id": named, "pos": ranked[0], "offset": 0},
                                            max_chars=max_chars, lean=lean, opening=True, request=request)
                if opened is not None:
                    if isinstance(opened.get("used"), dict):
                        opened["used"]["matched_by"] = "article id"
                    opened["_article"] = named
                    return self._tag_alias(opened, request, named)
            rows = [{"kb_id": sec.kb_id, "title": sec.title,
                     "section": sec.heading or "(intro)",
                     "excerpt": self.excerpt(sec, body)}
                    for sec in picked[:limit]]
            out = {"status": 200, "ok": True, "source": "kb", "data": rows,
                   "used": {"source": "knowledge-base", "matched_by": "article id",
                            "documents": self.documents},
                   "note": NOTE}
            if lean:
                out = self._lean(out, (), request, cap=max_chars)
            if max_chars:
                while len(out["data"]) > 1 and _wire(out) > max_chars:
                    out["data"].pop()
            return self._tag_alias(out, request, named)

        # The excerpt fills what the cap leaves after the envelope (headline,
        # note, related, more: about 420 characters). A bigger cap shows more
        # of the page; the trim below brings it back if it overshoots.
        # (room_for_excerpt is set after the top hit is known: a passage the
        # model will translate gets a smaller cap, see translate_cap.)
        room_for_excerpt = self.excerpt_chars

        # Two sections from one article narrow the view, so prefer different
        # articles.  Which section within an article is a separate question.
        # Title words sit in every section, so a short intro section could beat
        # the one holding the answer. Rank articles by score, but show the
        # section whose body actually carries the question's words.
        found = self.search(request, limit=max(limit * 6, 12))
        # (#682 R682-4) The impact words (impact_terms) tell an impact article from the others ABOUT THE SAME SUBJECT; they are
        # rare enough that, with nothing else, they pick the one article titled with them: "SSO 다운되면 어떤 영향이 있어?",
        # "vCenter 셧다운하면 무슨 영향이 있어?" and NSX "Edge 노드 다운되면 어떤 영향이 있어?" all opened the License Server
        # Downtime article (KB 443240, p.2645). When the page they put first is titled with them and names none of the
        # sentence's own nouns (subject_groups; product names are not nouns, so "vCenter 셧다운하면" names none), the
        # sentence is searched as it was before they existed. Titled with them: a page they only moved up is kept --
        # "vCenter 업그레이드 시 서비스 중단 영향 있어?" opens the upgrade chapter p.2581, not the REST API book's p.8477.
        found, impact_off = self._impact_again(request, found, max(limit * 6, 12))
        # Kept for the subject floor: the next-ranked page that names the subject.
        self._last_found = found
        terms = set(tokenize(request) + expand_korean_kb(request)
                    + [t for t in expand_kb_terms(request) if t not in impact_off])
        best: Dict[str, Tuple[Section, float, int]] = {}
        order: List[str] = []
        words = {t for t in terms if len(t) >= 3 and not t.isdigit()}
        steps_asked = asks_steps(request)
        asked_codes = {c.upper() for c in re.findall(
            r"\b(FQX[A-Za-z]{2}[A-Za-z0-9]{4,}[A-Za-z]|[A-Z]{2,}[-_]?\d{3,})\b", request or "")}
        # "vpxd.log 는 어디에 있어?": the section that NAMES the file, or
        # that carries a path, is the answer. KB 312194 opened on its
        # Issue/Introduction ("outlines the default locations…") while the
        # Resolution below it had /var/log/vmware and every file (2026-10-19).
        asked_files = {f.lower() for f in re.findall(r"\b[\w-]+\.log\b", request or "")}
        # "12.5.4 에서 해결된 문제": the release notes without a "Resolved
        # Issues" heading say it under What's New ("This release resolves
        # CVE-…"); the "Known Issues from Previous Releases" chunks repeat
        # "issue" most and were shown instead (2026-10-19).
        asks_resolved = bool(re.search(r"해결된|해결 된|resolved|fixed", request or "", re.I))
        asks_where = bool(_LOG_FILE.search(request or "")
                          or re.search(r"어디|경로|위치|\b(where|path|location)\b", request or "", re.I))
        # The product or agent the question names ("hostd 서비스 상태를 확인하는 방법"):
        # the page shown has to name it too. The manual page that won on "ESX Health …
        # the hostd service" opened on its sibling "VCF Management Services Health",
        # which never says hostd, on "service" and "health" (157, 2026-10-26).
        subjects = products_in(request)
        led_meaning = asks_led_meaning_511(request)
        led_side = led_side_511(request)

        def fit(section: Section) -> int:
            """How well a section answers: question words in the body, the
            heading counting double. A near-empty section (a parent heading
            whose text is only its sub-headings) is not worth showing.

            A section served in Korean (sidecar) is scored on its English
            original: its Korean body yields no English tokens, so every
            sidecar section lost to any untranslated sibling -- "스냅샷 만드는
            방법" showed "Consolidating snapshots" over the Korean "Taking a
            snapshot" (2026-10-02)."""
            body = getattr(section, "english", "") or section.text
            score = (len(words & set(tokenize(body)))
                     + 2 * len(words & set(tokenize(section.heading))))
            # The section headed by the code asked for IS the answer: among
            # 488 XCC events the one saying "XCC … event" most often was
            # shown for "XCC 이벤트 FQXSPPW0002L" (2026-10-16).
            if asked_codes and any(code in section.heading.upper() for code in asked_codes):
                score += 50
            if asks_resolved:
                low_head = section.heading.lower()
                if "known issue" in low_head and "resolved" not in low_head:
                    score -= 6
                elif re.search(r"\bresolve[sd]?\b|\bfixed\b", body):
                    score += 3
            if asked_files or asks_where:
                low = body.lower()
                if any(f in low for f in asked_files):
                    score += 10
                if asks_where and _PATH_TOKEN.search(body):
                    score += 6
            if subjects and not any(name in f"{section.heading} {body}".lower() for name in subjects):
                score -= 6
            # Measured on the original too: a condensed Korean sidecar is
            # short by design, not near-empty.
            if len(body.strip()) < 120:
                score -= 4
            if led_meaning:
                # #511: the LED-state table on the side asked, not the labelled drawing or the other side's table.
                if _LED_STATE_TABLE.search(body):
                    score += 3
                low_head = section.heading.lower()
                if led_side in low_head:
                    score += 3
                elif ("rear" if led_side == "front" else "front") in low_head:
                    score -= 1
            if "table of contents" in section.heading.lower():
                score -= 4
            # The unheaded intro of a KB article is its title line and the
            # page chrome; the words are all there, the answer is not.
            if not section.heading.strip() and section.kb_id.startswith("kb-"):
                score -= 5
            return score

        pinned, pinned_heading = page_of_sentence(request)
        for section, score in found:
            if section.kb_id in best:
                continue
            order.append(section.kb_id)
            # The article is ranked by its best-scoring section; the section
            # SHOWN is the one, of all the article's sections, that carries
            # the question's words -- KB 440630's Issue/Introduction says
            # "upgrade sequence" while its short sub-headings outrank it.
            siblings = [self.store.section(p) for p in self.store.positions(section.kb_id)]
            if section.kb_id == pinned:
                # The words weigh the neighbours of the page that answers: "Local Manager" is in the title of the import
                # after it (p.2772), "witness" in that of the traffic page before it (p.2833).
                siblings = [part for part in siblings if part.heading.startswith(pinned_heading)]
            if not siblings:
                siblings = [section]
            shown = max(siblings, key=lambda part: (_step_at(part, request) >= 0, fit(part), part is section))
            # The closing list of related articles ("Additional Information": titles, each
            # carrying the question's words) is where an answer never opens (#465: "VM 파일
            # 잠금 걸린 호스트 찾는 방법" opened KB 314365 on it). The article's best other
            # section leads instead. An article with a Resolution of its own is left alone: the
            # answer goes to that section first anyway. A section of steps under this heading
            # stays.
            if (shown.heading or "").strip().lower() == "additional information" \
                    and not is_procedure(shown) and len(siblings) > 1 \
                    and not any(word in (part.heading or "").lower()
                                for part in siblings for word in self._ANSWER_HEADINGS):
                shown = max((part for part in siblings if part is not shown), key=fit)
            # "...순서를 알려줘": within the chosen page (same heading), the
            # chunk with the numbered steps, not the prerequisites chunk
            # before it -- the VPC page opened on its intro and the steps
            # were a "나머지" away. The heading stays the one the words
            # chose: a steps chunk under another heading is another page.
            if steps_asked and len(_STEP_LINE.findall(shown.text)) < 2:
                for part in siblings:
                    if (part.heading == shown.heading
                            and len(_STEP_LINE.findall(part.text)) >= 2):
                        shown = part
                        break
            # A question that names the section ("12.0.6 알려진 이슈" ->
            # "Known Issues") reads it from its first chunk: the chunk the
            # words chose was the one repeating "issue" most, two chunks
            # in (2026-10-13).
            head_words = words & set(tokenize(shown.heading))
            text_words = words & set(shown.tokens or tokenize(shown.text))
            if len(head_words) >= 2 and len(head_words) >= 0.8 * len(head_words | text_words):
                for part in siblings:
                    if part.heading == shown.heading:
                        shown = part
                        break
            # R804-3: a failed Edge redeploy opens p.3859 on the chunk that says what must hold (see _EDGE_REDEPLOY_CHECK), not
            # on the payload sample whose "failure_domain_id" the word "fail" chose. Same heading only: the page stays the page.
            if edge_redeploy_failed(request) and EDGE_REDEPLOY_HINT.lower() in (shown.heading or "").lower():
                checks = max((part for part in siblings if part.heading == shown.heading),
                             key=lambda part: len(_EDGE_REDEPLOY_CHECK.findall(part.text)))
                if _EDGE_REDEPLOY_CHECK.search(checks.text):
                    shown = checks
            best[section.kb_id] = (shown, score, fit(shown))
        hits = [(best[kb_id][0], best[kb_id][1]) for kb_id in order[:limit]]
        if not hits:
            return None
        # A title quoted from another article: prefer the article that really
        # carries the sentence. The nearest neighbour scored 41 here and was
        # about something else entirely -- a confident answer to a question
        # nobody asked.
        #
        # 다만 "없으면 아무것도 답하지 않는다" 로 두면 막다른 길이 된다.
        # 본문에 적힌 **다른 KB 로 가는 참조 문장**을 그대로 되물으면
        # (예: "Performing a rescan of the storage on an ESXi host")
        # 그 문장을 담은 절이 우리 코퍼스에 없어서 답이 통째로 사라졌다 --
        # 화면에는 "문서에서 해당 내용을 찾지 못했습니다" 만 떴다. 제안까지
        # 해놓고 못 답하는 셈이다. 그래서 담은 절을 더 아래까지 찾아보고,
        # 그래도 없으면 평범한 검색 결과로 답한다. 점수 하한은 `search` 의
        # min_score 하나로 충분하다 -- 여기에 또 다른 절대 점수 문턱을 두면
        # 코퍼스 크기에 따라 값이 달라져 조용히 막다른 길이 돌아온다.
        # 엉뚱한 문서를 고를 위험은 남지만, 머리말이 어느 KB 인지 밝히므로
        # 사용자가 헛짚은 답을 알아볼 수 있다. 아무 답도 없는 것보다 낫다.
        if must_carry and not self._carries(hits[0][0], must_carry):
            carrier = next((kb_id for kb_id in order
                            if self._carries(best[kb_id][0], must_carry)), "")
            if carrier:
                hits = [(best[carrier][0], best[carrier][1])]
            elif not _shares_words(hits[0][0], must_carry):
                # 낱말 하나 겹치지 않는 문서로 답하는 것이 바로 원래의
                # "물어보지도 않은 질문에 자신 있게 답하기" 다. 점수 문턱은
                # 코퍼스 크기를 타지만 이 기준은 타지 않는다.
                return None
        max_chars = self._cap_for(hits[0][0].kb_id, max_chars, lean, request)
        if max_chars and lean:
            room_for_excerpt = max(self.excerpt_chars, max_chars - 420)
        passages = [{
            "kb_id": section.kb_id,
            "title": section.title,
            "section": section.heading or "(intro)",
            "excerpt": self.excerpt(section, request, room_for_excerpt),
        } for section, _ in hits]
        # A hit that is only the symptom section is half an answer. People want
        # the fix, and without it the model calls a second time to find the
        # rest. That second call is where turns die on this platform, over and
        # over. Ship the resolution section of the same article from the start.
        if hits:
            # Short articles go whole. Then a follow-up for more detail finds
            # the model already holding the full text, with no reason to call
            # again. Second calls die often here, and when they do the user
            # sees an error instead of an answer.
            whole = self._whole_article(hits[0][0], request, max_chars)
            # The section the question is about leads, so it is the
            # headline and survives the trim: "NSX Edge 로그는 어디서 봐?"
            # shipped the note whole in document order, the cap cut it to
            # the first passage, and the answer was vCenter's log paths
            # (2026-10-19). Only when the words clearly prefer it.
            if whole and len(whole) > 1:
                siblings = [self.store.section(p) for p in self.store.positions(hits[0][0].kb_id)]
                # Keyed by body, not heading: a KB's three "Resolution"
                # chunks share a heading.
                fits = {(part.heading or "(intro)", part.text[:200]): fit(part) for part in siblings}
                def fit_of(row):
                    return fits.get((row["section"], row["excerpt"][:200]), 0)
                lead = max(range(len(whole)), key=lambda i: fit_of(whole[i]))
                # A how-to ("재시작 방법", "해결 방법") is answered by the steps: background
                # (Issue/Introduction, Cause …) never leads it. "Management Agents 재시작 방법"
                # opened KB 320280 on its Issue warnings and the restart steps fell to page 2
                # (157, 10-23).
                def background(row):
                    return str(row.get("section", "")).strip().lower() in self._BACKGROUND_HEADINGS
                wants_steps = bool(_ASKS_STEPS.search(request or ""))
                if wants_steps and background(whole[lead]):
                    steps = [i for i, row in enumerate(whole) if not background(row)]
                    if steps:
                        lead = max(steps, key=lambda i: fit_of(whole[i]))
                if lead and (fit_of(whole[lead]) > fit_of(whole[0]) + 2
                             or (wants_steps and background(whole[0]) and not background(whole[lead]))):
                    # After the section asked for, the article's other steps before its
                    # background: KB 320280's SSH restart came after the Issue warnings and
                    # fell off the 1,500 opening page in Korean (showcase F2 Q3, 10-23).
                    rest = whole[:lead] + whole[lead + 1:]
                    rest.sort(key=lambda row: str(row.get("section", "")).strip().lower()
                              in self._BACKGROUND_HEADINGS)
                    whole = [whole[lead]] + rest
            passages = whole if whole else (
                passages + self._resolution_of(hits[0][0], request))
            # When the hit was already the resolution section, it would ship
            # twice.
            seen_rows, unique = set(), []
            for row in passages:
                key = (row["kb_id"], row["section"], row["excerpt"][:40])
                if key in seen_rows:
                    continue
                seen_rows.add(key)
                unique.append(row)
            passages = unique
            # The fix first. With a small cap the symptom/background
            # passage was dropped and Resolution led the answer; with a
            # 16K cap both stay, and "Additional Information" became the
            # headline of a how-do-I-fix question (KB 313460, 2026-10-02).
            # Unless the question asks for the cause or the symptoms, the
            # answer-heading passages go to the front, in their order.
            if not whole and len(passages) > 1 and not any(
                    w in (request or "").lower()
                    for w in ("원인", "왜", "증상", "cause", "why", "symptom")):
                def answers(row):
                    return any(word in row["section"].lower()
                               for word in self._ANSWER_HEADINGS)
                passages = ([r for r in passages if answers(r)]
                            + [r for r in passages if not answers(r)])
            # Chunks of ONE section (a long Resolution is cut into several)
            # read in the article's order: KB 313077's third chunk, the
            # known-issue list that repeats "/storage/log full", led the
            # answer and pushed the procedure it follows (SSH -> cd
            # /storage/log -> find | du) off the page (QA on #19).
            if not whole and len(passages) > 1:
                lead_heading = passages[0]["section"]
                chunk_at = {}
                for row in passages:
                    if row["kb_id"] != hits[0][0].kb_id or row["section"] != lead_heading:
                        continue
                    for pos in self.store.positions(row["kb_id"]):
                        section = self.store.section(pos)
                        if (section.heading or "(intro)") == row["section"] \
                                and section.text.find(row["excerpt"][:80]) >= 0:
                            chunk_at[id(row)] = (pos, section.text.find(row["excerpt"][:80]))
                            break
                chunks = [r for r in passages if id(r) in chunk_at]
                if len(chunks) > 1:
                    chunks.sort(key=lambda r: chunk_at[id(r)])
                    slots = iter(chunks)
                    passages = [next(slots) if id(r) in chunk_at else r for r in passages]

            # A section of a KB article reads from its first line. The search
            # can land on the second chunk of a long Resolution (it shares
            # more words with the question), and the whole-article fit can
            # leave out a big middle chunk; the answer then opened at
            # "Correct step 5" and the backup steps before it came pages
            # later (QA2 on #19). The missing earlier chunks go in front of
            # the chunk they precede; the cap trims from the back as usual.
            if passages and str(passages[0].get("kb_id", "")).startswith("kb-"):
                kb_of = passages[0]["kb_id"]
                ids = self.store.positions(kb_of)
                have = {at[0] for at in (self._row_at(r) for r in passages if r.get("kb_id") == kb_of) if at}
                filled: List[Dict[str, Any]] = []
                for row in passages:
                    at = self._row_at(row) if row.get("kb_id") == kb_of else None
                    if at and at[1] == 0 and at[0] in ids:
                        index, before = ids.index(at[0]), []
                        while index > 0 and ids[index - 1] not in have and \
                                (self.store.section(ids[index - 1]).heading or "(intro)") == row.get("section"):
                            index -= 1
                            before.insert(0, ids[index])
                        for p_ in before:
                            have.add(p_)
                            filled.append(dict(row, excerpt=self.store.section(p_).text.strip()))
                    filled.append(row)
                passages = filled

        # Runners-up worth naming: those that scored near the top. A
        # distant second ("NSX DHCP Settings" under an offline-depot
        # answer) is noise with a page number.
        floor = best[order[0]][1] * 0.8 if order else 0.0
        related = [self._ref(kb_id, best[kb_id][0].heading)
                   for kb_id in order[limit:limit + 2]
                   if best[kb_id][1] >= floor] if lean else []
        # How surely the search picked this page: its score against the
        # threshold, and its lead over the runner-up. A ranking signal,
        # not the answer's accuracy -- named that way on the headline
        # ("근거 일치도") so nobody reads it as a probability.
        top_score = best[order[0]][1] if order else 0.0
        runner_up = best[order[1]][1] if len(order) > 1 else 0.0
        confidence = _confidence(top_score, runner_up, self.min_score)

        dropped: List[Dict[str, Any]] = []      # answer passages taken out to fit

        def assemble(rows: List[Dict[str, Any]], final: bool = False) -> Dict[str, Any]:
            out = {
                "status": 200,
                "ok": True,
                "source": "kb",
                "data": [{k: v for k, v in row.items() if k != "_next"}
                         for row in rows],
                "used": {"source": "knowledge-base",
                         "documents": self.documents,
                         "archives": self.archives[:4]},
                "note": NOTE,
            }
            out = self._lean(out, related, request, cap=max_chars) if lean else out
            # Lean answers carry it as the first line of the passage, bold,
            # where the model pastes it under the headline -- a headline
            # suffix "(근거 일치도 보통)" went unnoticed on screen, and a
            # key of its own the model may skip. The dict under `used`
            # cost 110 characters of a 1,000-character cap and pushed the
            # "나머지 보여줘" line out of `next`, so it stays off lean.
            if confidence and lean:
                if self.match_label and out.get("summary"):
                    # With summary lines it leads them: Gemma pasted the
                    # summary and dropped the passage's first line twice
                    # (157, 2026-10-22, KB 326186).
                    out["summary"] = _match_line(confidence) + "\n\n" + out["summary"]
                elif self.match_label and out.get("data") and out["data"][0].get("title"):
                    # Under a bold passage title the bold match line ran into it (157,
                    # 10-23: "… Host Client: 근거 일치도: ★★☆ 보통"), and asked for a blank
                    # line Gemma dropped it. It goes where a summary goes: right under the
                    # headline, the way the note already says.
                    out["summary"] = _match_line(confidence)
                    out["note"] = (str(out.get("note") or "") + " `summary`: after the headline "
                                   "line put a blank line, then the **근거 일치도** line copied "
                                   "unchanged, then a blank line, then the passages.")
                elif self.match_label and out.get("data"):
                    first = out["data"][0]
                    first["excerpt"] = _match_line(confidence) + "\n\n" + first.get("excerpt", "")
            elif confidence:
                out.setdefault("used", {})["match"] = confidence
            if lean:
                self._citation_first(out)           # the summary line above may have just been added
            # A cut passage says so and can be continued. Before this the
            # answer just stopped mid-list, and the person asked whether
            # the rest had been lost.
            page = self._page_before_on_the_same_page(rows, self._page_after(rows, dropped))
            if page and wants_korean(request):
                page["ko"] = True
            out["more"] = MORE if page else NO_MORE
            # The private keys are popped by the caller before the answer
            # ships; measured, they cost the excerpt 150 characters.
            if final:
                if page:
                    out["_continue"] = page
                out["_article"] = rows[0].get("kb_id", "") if rows else ""
            return out

        if max_chars:
            # Dropping from the tail takes the fix away first; that is what
            # happened in the field. Drop symptom and background first and keep
            # Resolution to the end.
            while len(passages) > 1 and _wire(assemble(passages)) > max_chars:
                droppable = [index for index, row in enumerate(passages)
                             if not any(word in row["section"].lower()
                                        for word in self._ANSWER_HEADINGS)]
                # Drop from the end of what is droppable: what follows the
                # resolution section is the actual steps, and the Additional
                # Information at the very end is the least urgent. Dropping
                # from the front would take those steps out first.
                if not droppable:
                    break           # answer passages are cut below, not dropped whole
                # Kept for the next page: KB 403904's backtrace and vmkernel.log
                # chunks and KB 373078's error block went here and no page ever
                # showed them -- more:"no" under "A similar Backtrace is shown
                # below:" (QA2 on #19).
                dropped.append(passages.pop(droppable[-1]))
            # The runners-up shrink before the excerpt does: a shorter
            # title first, then one fewer of them. The excerpt is the
            # answer; "관련" is a pointer.
            if related and _wire(assemble(passages)) > max_chars:
                related = [(ref, _clip_title(title, 60)) for ref, title in related]
            while len(related) > 1 and _wire(assemble(passages)) > max_chars:
                related.pop()
            # Cut by the exact overshoot, not by a fixed fraction: 0.8 steps
            # landed a 450-character excerpt at 119 when the sentence
            # boundary fell early.
            for _ in range(12):
                over = _wire(assemble(passages)) - max_chars
                if over <= 0:
                    break
                # From the back: the passages read in the article's order,
                # so what goes is what comes last, and the next page picks it
                # up (_page_after). Cutting the longest cut KB 313077's
                # procedure, the first passage, to its opening line (QA on #19).
                longest = passages[-1]
                room = len(longest["excerpt"]) - over - 4
                if room < 120 and len(passages) > 1:
                    dropped.append(passages.pop())
                    continue
                if room < 120:
                    room = 120                   # see continue_from()
                cut = _cut_at_boundary(longest["excerpt"], room)
                if not cut or cut == longest["excerpt"]:
                    cut = longest["excerpt"][:room].rsplit(" ", 1)[0]
                if cut == longest["excerpt"]:
                    break
                longest["excerpt"] = cut
            while related and _wire(assemble(passages)) > max_chars:
                related.pop()
            # Still over with every passage at its shortest: the last one
            # goes, and the next page starts where it began (_page_after).
            while len(passages) > 1 and _wire(assemble(passages)) > max_chars:
                dropped.append(passages.pop())
            # Nothing after a cut point in the article ships on this page: KB
            # 345254's first Resolution chunk stopped before the cp/grep
            # backup block and the second chunk (edit -> reload ->
            # consolidate) followed it, so the steps ran out of order and the
            # next pages repeated them (QA2 on #19). They wait for the page
            # that reads on from the cut.
            for index, row in enumerate(passages):
                at = self._row_at(row)
                if not at or not at[2]:
                    continue
                later = [r for r in passages[index + 1:]
                         if r.get("kb_id") == row.get("kb_id") and (self._row_at(r) or (-1,))[0] > at[0]]
                for r in later:
                    passages.remove(r)
                    dropped.append(r)
                break
            self._fill_from_next(passages, assemble, max_chars)
        if not must_carry and self._misses_subject(request, passages):
            # A manual or note is many pages under one name, each its own topic: the page
            # beside the one chosen may be the one that names the subject ("hostd 로그 위치"
            # opened the note's NSX table; its ESXi table names hostd.log). A KB article is one
            # topic, so a sibling naming the word says nothing more than its title did.
            sibling = self._sibling_naming(request, passages)
            if sibling is None:
                # The ranking's next pages: "hostd.log 위치" put KB 318050's Resolution
                # (no hostd on it) ahead of the note page that lists /var/log/hostd.log
                # (A, 10-26). The first lower-ranked page whose section says the
                # subject answers before the floor says nothing does.
                sibling = self._next_naming(request, passages)
            if sibling is not None:
                opened = self.continue_from({"kb_id": self.store.section(sibling).kb_id, "pos": sibling, "offset": 0},
                                            max_chars=max_chars, lean=lean, opening=True, request=request)
                if opened is not None:
                    if isinstance(opened.get("used"), dict):
                        opened["used"]["matched_by"] = "subject word"
                    opened["_article"] = self.store.section(sibling).kb_id
                    return opened
            # No document held is about it: say so (NOT_FOUND) instead of a confident page.
            self.withheld = True
            return None
        return assemble(passages, final=True)

    def _sibling_naming(self, request: str, passages: List[Dict[str, Any]]) -> Optional[int]:
        """The page of the same short (non-KB) document that names the subject most, or None.

        Short only: a note of a few pages is one topic each; a manual of hundreds has a page
        that says any word in passing ("hostd 로그 어디 있어?" would open the API guide's
        "Setting Up SNMP" for its hostd agent line)."""
        kb_id = str((passages[0] if passages else {}).get("kb_id", ""))
        positions = self.store.positions(kb_id)
        if not kb_id or kb_id.startswith("kb-") or len(positions) > 6:
            return None
        rare = self._rare_subject(request)
        best, best_count = None, 0
        for pos in positions:
            section = self.store.section(pos)
            tokens = tokenize(f"{section.text} {section.english}")
            count = sum(1 for t in tokens if _names_any(rare, {t}))
            if count > best_count:
                best, best_count = pos, count
        return best

    def _next_naming(self, request: str, passages: List[Dict[str, Any]]) -> Optional[int]:
        """The first lower-ranked section of the last search that names the subject, or None.

        Names it: a subject word (or its KB_TERMS spelling -- "Right-sizing" is the manual's
        "Rightsize") or a code the sentence carries, in the section's own text."""
        shipped = {(row.get("kb_id", ""), row.get("section", "")) for row in passages}
        codes = error_codes(request)
        spelt = _spelt_terms(request)
        # A file named in the sentence ("hostd.log 위치"): the page has to say the file.
        files = re.findall(r"(?<![\w.])[\w\-]+\.(?:log|conf|cfg|xml|json|vmdk|vmx|sh|py)(?![\w.])",
                           (request or "").lower())
        # A bare subject word is not enough ON ITS OWN: the next page that says "hostd" in passing
        # was KB 317890's qedentv fix -- the very page the floor exists to withhold. But a candidate
        # the ranking itself put WITHIN A HAIR of the withheld top is not "the next page that says it
        # in passing": #312 (159 11-05) withheld "ESA 중복제거 비활성화" entirely because the top was
        # the OSA Disable page (no "ESA" in what shipped) while the ESA Pause page -- the factually
        # right answer -- sat 0.5 points (99.4%) behind it. NOT_FOUND over a 99%-tied page WHOSE OWN
        # HEADING names the subject ("Pause Global Deduplication on vSAN ESA Cluster") is the floor
        # over-firing, so near-ties may match on the rare subject words -- in the HEADING only. The
        # body is not enough even near the top: with body matching, "hostd 서비스 상태 확인" opened
        # KB 344682 (a host-not-responding trouble article that says hostd in passing) -- the exact
        # class the 10-26 decision withholds. A heading that names the word is this code's own signal
        # for what a section is about (RERANK["subject"]). 0.95: the Pause page sits at 0.994.
        rare = self._rare_subject(request) if not (codes or spelt or files) else set()
        # A glossary phrase the floor holds the page to (_NAMED_SUBJECTS): the page that names it in its
        # HEADING, near the top only -- like the rare words, it rescues a near-tie, not any page that says it.
        named = [] if (codes or spelt or files) else [p for p in phrases_in(request) if p in _NAMED_SUBJECTS]
        if not (codes or spelt or files or rare or named):
            return None
        found = getattr(self, "_last_found", None) or []
        top_score = found[0][1] if found else 0.0
        for section, score in found:
            if (section.kb_id, section.heading or "(intro)") in shipped:
                continue
            if (rare or named) and not (codes or spelt or files) and score < top_score * 0.95:
                break                         # rare words rescue near-ties only; the rest stays withheld
            text = f"{section.text} {section.english}"
            lowered = text.lower()
            said = (any(c in lowered for c in codes) if codes
                    else any(f in lowered for f in files) if files
                    else any(t in set(tokenize(text)) for t in spelt) if spelt
                    else any(p in f"{section.title} {section.heading}".lower() for p in named) if named
                    else all(t in set(tokenize(section.heading)) for t in rare))
            if said:
                try:
                    return self.store.position_of(section)
                except ValueError:
                    return None
        return None

    # A first page that is a digest (NSX_KB_FIRST=digest; admin, 2026-10-26 22:27): the related
    # articles, the three that fit best with their titles, why the first is the likeliest, the
    # article's own note, and one chip per article ("KB n 보여줘") that opens it in full. The
    # article's steps on the first page read as one long list; the digest lets the person pick.
    _KB_REF = re.compile(r"(?:knowledge\.broadcom\.com/external/article/|(?<![A-Za-z0-9])KB\s?#?\s?)(\d{5,7})", re.I)
    # A's review of #89 (M1): the source line is "- **참고:** …", so the trailing "**" stayed in the digest
    # ("** 1. …"), and with NSX_KB_READABLE the line starts "- 💡 **참고:**" and was not caught at all.
    _NOTE_LINE = re.compile(r"^\s*(?:[-*•]\s*)?(?:(?:❗|⚠️|💡|🚨)\s*)?(?:\*\*)?(?:참고|Note|NOTE)(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.+)$",
                            re.M)

    def digest(self, request: str, answered: Dict[str, Any], top: int = 3) -> Optional[Dict[str, Any]]:
        """The digest first page for an article answer, or None to keep the answer as it is."""
        kb_id = str(answered.get("_article") or "")
        if not kb_id.startswith("kb-") or not self.store.positions(kb_id):
            return None
        ranked: List[str] = []
        for section, _score in getattr(self, "_last_found", None) or []:
            if section.kb_id.startswith("kb-") and section.kb_id not in ranked:
                ranked.append(section.kb_id)
        if kb_id in ranked:
            ranked.remove(kb_id)
        ranked.insert(0, kb_id)
        titles: Dict[str, str] = {}
        for an_id in ranked:
            positions = self.store.positions(an_id)
            titles[an_id] = self.store.section(positions[0]).title if positions else an_id

        def number(an_id: str) -> str:
            return an_id[3:]

        own_text = " ".join(f"{self.store.section(p).text} {self.store.section(p).english}" for p in self.store.positions(kb_id))
        # The articles this one points at, held here, come before the ranking's runners-up: KB
        # 344682's "Understanding Not Responding vs Disconnected" (337333) is closer to the question
        # than the ranking's third (a vGPU migration article that shares "ESXi host").
        referenced: List[str] = []
        for n in self._KB_REF.findall(own_text):
            if n != number(kb_id) and n not in referenced:
                referenced.append(n)
        held_refs = [f"kb-{n}" for n in referenced if self.store.positions(f"kb-{n}")]
        for an_id in held_refs:
            positions = self.store.positions(an_id)
            titles[an_id] = self.store.section(positions[0]).title if positions else an_id
        picks: List[str] = [kb_id]
        for an_id in held_refs + ranked[1:]:
            if an_id not in picks and len(picks) < top:
                picks.append(an_id)
        listed: List[str] = [number(a) for a in picks]
        for n in [number(a) for a in ranked] + referenced:
            if n not in listed:
                listed.append(n)
        shown = listed[:10]
        words = [t for t in tokenize(request) if len(t) >= 3 and t.isascii()] + \
                [t for t in expand_kb_terms(request) if len(t) >= 4]
        wanted = set(words)
        title_words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9.-]+", titles[kb_id]) if w.lower() in wanted]
        if title_words:
            why = (f"제목 '{titles[kb_id]}' 이(가) 질문의 낱말({', '.join(dict.fromkeys(title_words))})을 담고 "
                   "검색 점수가 가장 높습니다")
        else:
            why = "검색 점수가 가장 높고 해결 절이 질문의 낱말을 가장 많이 말합니다"
        note_line = ""
        for row in answered.get("data") or []:
            found = self._NOTE_LINE.search(str(row.get("excerpt") or ""))
            if found:
                note_line = found.group(1).strip()
                if note_line.endswith((":", "：")):
                    note_line = note_line.rstrip(":：").rstrip() + " …"
                break
        total = f"총 {len(listed)}개" + (f", {len(shown)}개 표시" if len(shown) < len(listed) else "")
        # Shaped as a document answer -- headline, then passages with a bold title -- because
        # that is the shape the 16K model copies faithfully (159, 10-26 23:07: handed the digest as
        # one `reply` it kept one article and one sentence, note and instruction notwithstanding).
        head = (f"'{request.strip()}' 관련 KB 는 " + ", ".join(f"KB {n}" for n in shown) + f" ({total}) 있습니다.")
        picks_text = "\n".join(
            f"- KB {number(an_id)} · {titles[an_id]} · https://knowledge.broadcom.com/external/article/{number(an_id)}"
            for an_id in picks)
        rows = [{"title": "관련성 높은 KB", "excerpt": picks_text},
                {"title": "❗ 중요", "excerpt": f"KB {number(kb_id)} — {why}. 먼저 참조하세요."}]
        if note_line:
            rows.append({"title": "💡 참고", "excerpt": note_line})
        text = head + "\n\n" + "\n\n".join(f"**{r['title']}**\n{r['excerpt']}" for r in rows)
        positions = self.store.positions(kb_id) or [0]
        first_pos = next((pos for pos in positions
                          if any(w in (self.store.section(pos).heading or "").lower() for w in self._ANSWER_HEADINGS)),
                         positions[0])
        return {"status": 200, "ok": True, "source": "kb", "data": rows,
                "reply": text, "headline": head,
                "next": [f"KB {number(a)} 보여줘" for a in picks],
                "note": ("This answer is COMPLETE. Docs, not this environment. Every `excerpt` is ALREADY Korean: "
                         "paste each under its bold `title`, character for character, all of them. Fix nothing, "
                         "add nothing -- no star line, no 요약. Do NOT call any tool now: the `next` lines are "
                         "questions the person may ask next, not instructions."),
                "used": {"source": "knowledge-base", "matched_by": "digest", "documents": self.documents},
                "_continue": {"kb_id": kb_id, "pos": first_pos, "offset": 0},
                "_article": kb_id}

    def _corpus_says(self, code: str) -> bool:
        """Whether any section held says the code, as written (lower-cased substring)."""
        return self.store.any_text_contains(code)

    def _rare_subject(self, request: str) -> set:
        """The sentence's subject words that are rare in this corpus (see _misses_subject)."""
        total = max(1, self.store.count())
        return {t for t in set(subject_words(request))
                if 0 < self.store.df(t) < total * RERANK["rare_df"]}

    def _misses_subject(self, request: str, passages: List[Dict[str, Any]]) -> bool:
        """True when the sentence names a rare technical word and no passage shipped says it.

        How-to and where questions only: a trouble, a why or a request for a fix is answered by
        the article written about it, whose pages need not repeat the word asked with (see
        _TROUBLE_MORE), and the ranking keeps those as before. The words are the ones the
        ranking already calls rare (under RERANK["rare_df"] of the sections). The article
        title is not looked at: it rides on every section, and that is how KB 317890's qedentv
        driver fix ("... hostd service entering non-responsive state") answered "hostd 서비스
        상태 확인하는 방법" with ★★☆ (159, 2026-10-26) -- steps that check hostd name it.
        """
        codes = error_codes(request)
        if codes and passages:
            # The code itself, in the sections shipped (hyphens and case as written): an
            # article about an error names its code; one that does not is not about it.
            blob = []
            for row in passages:
                blob.append(f"{row.get('section', '')} {row.get('excerpt', '')}")
                for pos in self.store.positions(row.get("kb_id", "")):
                    section = self.store.section(pos)
                    if (section.heading or "(intro)") == row.get("section"):
                        blob.append(f"{section.text} {section.english}")
            text = " ".join(blob).lower()
            if any(code in text for code in codes):
                # The page names the code (or event id) asked about: it is the page,
                # whatever other words the sentence has ("XCC 이벤트 FQXSPPW0002L 가 뭐야"
                # opened nothing because "xcc" was not on that page; A, 10-26).
                return False
            # A code the corpus has somewhere is a real one the ranking may still place
            # ("SR650 V4 메모리 오류" is the manual's own model name, not a code; A, 10-26):
            # only a code no document holds anywhere withholds the page.
            if not any(self._corpus_says(code) for code in codes):
                return True
        named = [p for p in phrases_in(request) if p in _NAMED_SUBJECTS]
        if named and passages and not self._pages_say(passages, named):
            # A thing the glossary names (see _NAMED_SUBJECTS): a trouble question is about it too, so
            # the page has to say it. "폴트 도메인 설정 오류 해결" opened the REST API's "Set Up a Newly
            # Deployed vCenter" (#328) -- the trouble words had outvoted the subject.
            return True
        if _told_trouble(request) or _TROUBLE_MORE.search(request) or asks_why(request):
            return False
        rare = self._rare_subject(request)
        if not rare or not passages:
            return False
        # An article whose title already says the sentence (#507): "PAIF 9.1 AI Kubernetes 블루프린트의 GPU Operator 버전 올리기"
        # is KB 439984, "Updating GPU Operator Version in PAIF 9.1 ... Blueprints", but the section the lean page opened on
        # (Resolution) names none of the rare words -- the steps that do are the next sections -- and the page was withheld
        # ("문서에서 찾지 못했습니다") with the article offered under `next`. The title is not read for ONE word (that is
        # KB 317890's hostd, above: the word rides every section); every subject word of a sentence of two or more, in
        # the title of a KB article, is the article being the question's own.
        if self._titled_by(request, passages):
            return False
        shown: set = set()
        for row in passages:
            shown.update(tokenize(f"{row.get('section', '')} {row.get('excerpt', '')}"))
            # The whole section, not the cut on this page: the page after it reads on in the
            # same section (KB 312194's Resolution names vpxd.log past a 4K cut), and a Korean
            # sidecar is judged on its English original too.
            for pos in self.store.positions(row.get("kb_id", "")):
                section = self.store.section(pos)
                if (section.heading or "(intro)") == row.get("section"):
                    shown.update(tokenize(f"{section.text} {section.english}"))
        # The sentence's term in the spelling the documents use (KB_TERMS: "Right-sizing" is
        # the manual's "Rightsize"): said on the page is said.
        if _spelt_terms(request) & shown:
            return False
        # An abbreviation the documents spell out: "VDS 업그레이드 방법" found p.2620 "Upgrade vSphere Distributed Switch Versions"
        # and withheld it, because the page never writes "VDS" (#764 K-39). The words it stands for, all on the page, are the
        # abbreviation said.
        shown |= {word for word in rare if all(_names_any({part}, shown) for part in _SPELT_OUT.get(word, ("\0",)))}
        # A hardware manual the sentence names is about that product on every page: its name words ("arista",
        # "7050") are said by the manual itself. "Arista 7050 상태 표시등 의미" withheld p.29 A.1 Front Indicators,
        # whose LED table never repeats "Arista" (#511). Only for the manual named, and only its own name words.
        named_manuals = manuals_named(request)
        if named_manuals and all(manual_prefix(str(row.get("kb_id", ""))) in named_manuals for row in passages):
            shown |= MANUAL_NAME_WORDS
        if version_raised(request):
            # (#682 R682r2-5) A version raised has had its version taken out of the search (see version_raised): what is left is
            # the thing raised, and a page that says only one of its rare words upgrades something else. NSX "GPU Operator 버전
            # 올리기" -- no NSX document has the GPU Operator -- opened p.2543 "Perform the Upgrade to VCF Operations 9.1"
            # ("operator" and "operations" share a stem); main withheld it. Each word, not any one.
            return not all(_names_any({word}, shown) for word in rare)
        return not _names_any(rare, shown)

    def _titled_by(self, request: str, passages: List[Dict[str, Any]]) -> bool:
        """Does a KB article in the answer carry every subject word of a sentence that has two or more, in its title?

        Only the words this corpus calls rare count (#526 admin QA): with every subject word, a product name or a common
        word ("esxi", "service") made the second word, and "ESXi hostd service 상태 확인 방법" was answered ★★★ with KB
        317890's qedentv driver fix again -- the 10-26 case _misses_subject was written for. Without a loaded corpus (no
        document frequencies) every subject word counts."""
        words = sorted(self._rare_subject(request)) if self.store.count() else subject_words(request)
        if len(words) < 2:
            return False
        for row in passages:
            if str(row.get("kb_id", "")).startswith("kb-"):
                title = set(tokenize(str(row.get("title", ""))))
                if title and all(_names_any({word}, title) for word in words):
                    return True
        return False

    def _pages_say(self, passages: List[Dict[str, Any]], phrases: List[str]) -> bool:
        """Does any shipped section (the whole section, not the cut on this page) say one of the phrases?"""
        blob = []
        for row in passages:
            blob.append(f"{row.get('section', '')} {row.get('excerpt', '')}")
            for pos in self.store.positions(row.get("kb_id", "")):
                section = self.store.section(pos)
                if (section.heading or "(intro)") == row.get("section"):
                    blob.append(f"{section.text} {section.english}")
        text = re.sub(r"\s+", " ", " ".join(blob).lower())
        return any(p in text for p in phrases)

    def _row_at(self, row: Dict[str, Any]) -> Optional[Tuple[int, int, bool]]:
        """(section index, start, cut short?) of a shipped passage, or None."""
        excerpt = _no_dangling_step((row.get("excerpt") or "").strip())
        if not excerpt:
            return None
        for pos in self.store.positions(row.get("kb_id", "")):
            section = self.store.section(pos)
            if (section.heading or "(intro)") != row.get("section"):
                continue
            start = section.text.find(excerpt[:80])
            if start >= 0:
                return pos, start, len(section.text) - (start + len(excerpt)) > 60
        return None

    def _offer_next(self, out: Dict[str, Any], request: str,
                    max_chars: int) -> Dict[str, Any]:
        """다 맞춘 문서 답에 "이어서 물어볼 것" 을 남는 자리만큼 붙인다.

        **발췌보다 뒤다.** 자리가 모자라면 제안을 버리지 발췌를 자르지
        않는다. 그래서 축소 루프 안이 아니라 끝난 뒤에 붙인다.

        지어내지 않는다. 같은 문서에 **실제로 있는 절 이름**과 이어보기,
        요약만 쓴다 -- 절 이름을 그대로 치면 그 절이 열리므로 제안한 질문은
        전부 답이 나온다.

        Args:
            out: 이미 상한에 맞춰진 답. 제자리에서 고친다.
            request: 사용자의 문장. 한국어면 제안도 한국어로 낸다.
            max_chars: 이 답의 글자 상한. 0 이면 상한 없음.

        Returns:
            같은 `out`.
        """
        if not out.get("ok") or not self.suggest:
            return out
        kb_id = out.get("_article") or ""
        shown = {str(row.get("title", "")).lower()
                 for row in (out.get("data") or [])}
        headline = str(out.get("headline") or "")
        if headline:
            shown.add(headline.split(" · ", 1)[-1].lower())
        def bare(name: str) -> str:
            # 절 이름에 우리가 붙이는 꼬리표를 떼고 비교한다. 안 떼면 지금
            # 읽는 절을 자기 자신에게 다시 권한다 -- 화면에 그렇게 나왔다.
            # "(p.3968)" 뿐 아니라 "(핵심)", "(이어서)" 도 떼야 한다. 핵심
            # 라벨을 넣은 뒤 "KB 322249 Resolution" 을 읽으면서 같은 절을
            # 다시 권했다.
            return _OUR_LABEL.sub("", name or "").strip().lower()

        shown = {bare(name) for name in shown}
        # The section "나머지 보여줘" opens next is not offered again by its name: under KB 376425 the chips were
        # "나머지 보여줘" and "KB 376425 Issue/Introduction 보여줘", the same section twice (#552 2-5, #655 K-17).
        cont = out.get("_continue") if isinstance(out.get("_continue"), dict) else {}
        if (out.get("more") == MORE and cont.get("kb_id") == kb_id and not cont.get("offset")
                and isinstance(cont.get("pos"), int)):
            following = self._short_heading((self.store.section(cont["pos"]).heading or "").strip())
            if following:
                shown.add(bare(following))
        siblings = []
        page_of_answer = _PAGE_REF.search(headline.split(" · ", 1)[0])
        here_page = page_of_answer.group(1) if page_of_answer else ""
        # The map of a page lists what is on it: its first step ("Shut Down a Workload Domain") is not "about something
        # else" because the sentence said 종료 and the title says "Shut Down" (#482 admin QA).
        if " · 개요 · " in headline:
            here_page = ""
        for position in self.store.positions(kb_id):
            heading = self._short_heading(
                (self.store.section(position).heading or "").strip())
            if here_page and self._far_from_the_page(position, here_page, request):
                continue
            # "Article ID: 345254" is a summary article's metadata line, not
            # a part to read next (157 offered "KB 345254 Article ID: 345254"
            # under KB 345254, 2026-10-21).
            if (heading and here_page and _PAGE_REF.search(heading)
                    and _PAGE_REF.search(heading).group(1) == here_page and self._topic_words(request)
                    and not (self._topic_words(request) & self._topic_words(_OUR_LABEL.sub("", heading)))):
                # A section of the page being read that is about something else ("Create vSAN Fault Domains" under
                # "스토리지 정책 생성 방법", both on p.2710, #472) is not the next question of this one. Sections of
                # other pages are the manual's own next steps and stay.
                continue
            if (heading and bare(heading) not in shown
                    and re.search(r"[A-Za-z가-힣]", heading)
                    and not re.match(r"(?:article|kb|document|문서)\s*(?:id|번호)\b", heading, re.I)
                    and codeness(heading) <= 2 and len(heading) <= 44):
                shown.add(bare(heading))
                siblings.append(heading)
        # 절 이름만 내보내면 다른 서버가 채 간다 -- "Symptoms" 는 VCF
        # Operations 의 알림 용어이기도 해서, 그걸 누르자 ops 가 증상 1,451개를
        # 내놓았다. 문서 번호를 앞에 붙여 어느 문서의 절인지 분명히 한다.
        ref = headline.split(" · ", 1)[0] if " · " in headline else ""
        if ref:
            # 매뉴얼 절은 이미 제 쪽번호를 달고 있다. 거기 또 붙이면
            # "p.4244 ... (p.4241)" 처럼 번호가 두 개가 된다.
            siblings = [name if _PAGE_REF.search(name) else f"{ref} {name}"
                        for name in siblings]
        korean = suggest.wants_korean(request)
        # As a request, not a bare title: "KB 318352 Symptoms" under the
        # answer read as a related article, and the model listed it under
        # "관련:" (157, 2026-10-22, three answers in a row). The sentence
        # still opens that section ("KB 318352 Symptoms 보여줘").
        siblings = [f"{name} 보여줘" if korean else f"show {name}" for name in siblings]
        is_outline = " · 개요 · " in headline
        picked = suggest.for_document(
            siblings=siblings[:3],
            has_more=out.get("more") == MORE,
            # The map of a document does not offer itself again.
            summary_of="" if is_outline else _summary_target(headline),
            korean=korean)
        picked = suggest.drop_asked(picked, request)
        # The remedies this article points to come before its other section names (2026-10-22):
        # after KB 344682 Resolution the offers were only "Issue/Introduction" and "Cause", while
        # the next step of the showcase -- restarting the management agents -- is KB 320280.
        actions = [line for line in self._remedy_questions(kb_id, out, korean)
                   if line not in picked and not suggest._same_question(line, request)]
        if actions:
            lead = picked[:1] if picked and picked[0] in _CONTINUE_PROMPTS else []
            picked = (lead + actions[:2] + picked[len(lead):])[:4]
        # At least two things to ask next. A one-section page under its own
        # outline offered the section and the outline just asked (2026-10-07):
        # fill up with the summary of a related page -- the search by this
        # page's title finds the pages that share its subject, and a summary
        # by page reference always answers.
        if len(picked) < 2 and kb_id:
            title = ""
            for position in self.store.positions(kb_id)[:1]:
                title = self.store.section(position).title or self.store.section(position).heading or ""
            for section, _score in (self.search(title, limit=8) if title else []):
                if section.kb_id == kb_id:
                    continue
                other_ref = self.neighbour(ref, section)
                if not other_ref:
                    continue
                line = self.neighbour_offer(other_ref, section, korean)
                if line in picked or suggest._same_question(line, request):
                    continue
                picked.append(line)
                if len(picked) >= 2:
                    break
        # 나가는 모양으로 잰다. `_continue` / `_article` 는 호출자가 떼고
        # 보내므로 여기에 세면 없는 무게를 재게 된다(109자였다).
        visible = {k: v for k, v in out.items() if not k.startswith("_")}
        room = (max_chars - _wire(visible)) if max_chars else 10_000
        while picked:
            if _wire({"next": picked}) - 2 <= room:
                out["next"] = picked
                break
            picked = picked[:-1]
        return out

    # Steps a Resolution names, as a question this KB answers. Only offered when asking it opens a
    # held article (this one or one it links): an offer that ends in "찾지 못했습니다" is worse than none.
    _REMEDY_ACTIONS = (
        (re.compile(r"restart(?:ing)?\s+(?:the\s+)?(?:esxi\s+)?management\s+agents", re.I), None,
         "ESXi Management Agents 재시작 방법", "how to restart ESXi management agents"),
        (re.compile(r"\bvmkping\b", re.I), None,
         "vmkping 으로 vMotion 네트워크 MTU 확인 방법", "how to check the vMotion MTU with vmkping"),
        (re.compile(r"vim-cmd\s+vmsvc/reload", re.I), None,
         "vim-cmd vmsvc/reload 로 VM 다시 읽는 방법", "how to reload a VM with vim-cmd vmsvc/reload"),
        (re.compile(r"\bunlock", re.I), re.compile(r"\bsso\b|single sign-on|vsphere\.local", re.I),
         "vCenter SSO 계정 Unlock 방법", "how to unlock a vCenter SSO account"),
    )
    _HELD_REF = re.compile(r"([^.\n;:()]{6,160}?)\s*\(KB (\d{5,7})\)")
    _REF_LEAD = re.compile(r"^.*?\b(?:see|refer(?:\s+to)?|review)\s+(?:kb\s*(?:article)?\s*)?", re.I)

    def _remedy_questions(self, kb_id: str, out: Dict[str, Any], korean: bool) -> List[str]:
        """Questions for the remedies this article's Resolution names, each checked to open a held KB."""
        if not kb_id:
            return []
        number = re.sub(r"\D", "", kb_id)
        positions = self.store.positions(kb_id)
        fixes = [self.store.section(p).text for p in positions
                 if re.search(r"resolution|workaround|해결|조치", self.store.section(p).heading or "", re.I)]
        text = "\n".join(fixes or [self.store.section(p).text for p in positions])
        if not text:
            return []
        refs = [(m.start(), m.group(2), m.group(1)) for m in self._HELD_REF.finditer(text)
                if m.group(2) != number]
        allowed = {kb_id} | {f"kb-{n}" for _at, n, _t in refs}
        # (rank, line, article it must open, the step's pattern when it is a step of this article)
        found: List[Tuple[int, str, str, Optional[re.Pattern]]] = []
        # The named steps first, in the table's order (the step a reader does next), then the
        # linked articles in the order the Resolution names them.
        for rank, (pattern, context, ko, en) in enumerate(self._REMEDY_ACTIONS):
            m = pattern.search(text)
            if m and (context is None or context.search(text)):
                found.append((rank, ko if korean else en, "", pattern))
        for at, n, anchor in refs:
            title = self._REF_LEAD.sub("", anchor.strip()).strip(" ,.-")
            title = re.sub(r"^(?:KB(?=[A-Z])|(?:and|or|also|see also),?\s+)", "", title, flags=re.I)
            if len(title) >= 8:
                found.append((len(self._REMEDY_ACTIONS) + at, f"KB {n} {_clip_title(title, 60)}",
                              f"kb-{n}", None))
        lines: List[str] = []
        opened: set = set()

        def opens(line: str) -> Tuple[str, str]:
            try:
                got = self._answer(line, limit=1, max_chars=0, lean=True) or {}
            except Exception:  # noqa: BLE001 - an offer is optional; the answer must not fail for it
                return "", ""
            # An article opened by its number carries no `_article`; its headline names it.
            ref = re.match(r"KB (\d+)", str(got.get("headline") or ""))
            article = got.get("_article") or (f"kb-{ref.group(1)}" if ref else "")
            body = " ".join(str(r.get("excerpt") or r.get("text") or "") for r in got.get("data") or [])
            return article, body.lower()

        # Ordered by rank, line, article: a pattern does not compare.
        for _at, line, must, step in sorted(found, key=lambda f: f[:3]):
            if len(lines) >= 2:
                break
            article, body = opens(line)
            if step is not None and article not in allowed - {kb_id}:
                # A step of this article: asked with its number, so the question opens this
                # article at that step ("KB 345254 vim-cmd vmsvc/reload ..." -- without the number
                # the sentence opened KB 442290).
                line = f"KB {number} {line}"
                article, body = opens(line)
                if article != kb_id or not step.search(body):
                    continue
            elif not article or article not in allowed or (must and article != must):
                continue
            if article in opened and article != kb_id:
                continue
            opened.add(article)
            lines.append(line)
        return lines

    def _fill_from_next(self, passages: List[Dict[str, Any]], assemble,
                        max_chars: int) -> None:
        """Read on into the next section when the answer leaves the page half
        empty.

        A short section made a three-line answer with "나머지 보여줘" under it,
        and the reader spent a turn on what would have fitted.

        Args:
            passages: The rows about to ship; the fill is appended in place.
            assemble: The page builder, used to measure what is left.
            max_chars: The response cap.
        """
        if not passages:
            return
        last = passages[-1]
        kb_id = last.get("kb_id", "")
        positions = self.store.positions(kb_id)
        shipped = self._shipped_positions(passages, positions)
        excerpt = (last.get("excerpt") or "").strip()
        for pos in positions:
            section = self.store.section(pos)
            if (section.heading or "(intro)") != last.get("section"):
                continue
            start = section.text.find(excerpt[:80]) if excerpt else -1
            # Only when this section is finished: a cut one continues by
            # itself.
            if start < 0 or len(section.text) - (start + len(excerpt)) > 60:
                return
            later = [p for p in positions if p > pos and p not in shipped]
            if not later:
                return
            slack = int(max_chars * FILL_SHARE) - _wire(assemble(passages))
            if slack < 250:
                return
            following = self.store.section(later[0])
            text = following.text.strip()
            cut = _cut_at_boundary(text, int(slack * 0.8)).rstrip()
            # A whole short section is worth having; a sliver of a long one
            # is not.
            if len(cut) < 120 and cut != text:
                return
            lead = len(following.text) - len(following.text.lstrip())
            passages.append({
                "kb_id": kb_id, "title": following.title,
                "section": following.heading or "(intro)", "excerpt": cut,
                "_next": ({} if cut == text else
                          {"kb_id": kb_id, "pos": later[0],
                           "offset": lead + len(cut)})})
            while len(passages) > 1 and _wire(assemble(passages)) > max_chars:
                passages.pop()
            return

    def _shipped_positions(self, rows: List[Dict[str, Any]],
                           positions: List[int]) -> set:
        """The section indexes the rows were cut from.

        By heading alone, every chunk of a long manual page counts as
        shipped once one of them is (they all carry the page title as the
        heading), so the answer stopped at the first chunk's end with
        "문서의 끝입니다" while four chunks remained (p.790, 2026-10-07).
        """
        shipped = set()
        for row in rows:
            excerpt = _no_dangling_step((row.get("excerpt") or "").strip())
            if "_pos" in row:
                shipped.add(row["_pos"])
                continue
            for pos in positions:
                section = self.store.section(pos)
                if (section.heading or "(intro)") != row.get("section"):
                    continue
                if not excerpt or section.text.find(excerpt[:80]) >= 0:
                    shipped.add(pos)
                    break
        return shipped

    _CHROME_HEADING = re.compile(r"^Article ID:\s*\d+$", re.I)

    def _page_chrome(self, position: int) -> bool:
        """A KB article's unheaded title line or an addon's "Article ID: n" note: never a page of its
        own. KB 345254's fourth page came as **Article ID: 345254** and **(intro)** (L2 on #19)."""
        section = self.store.section(position)
        if not str(section.kb_id).startswith("kb-"):
            return False
        heading = (section.heading or "").strip()
        return bool(self._CHROME_HEADING.match(heading)) or (not heading and len(section.text) < 200)

    # How far, in pages, a manual's next step may be from the page answered (#570 admin QA, P2-1).
    _NEAR_PAGES = 10

    def _far_from_the_page(self, position: int, here_page: str, request: str) -> bool:
        """Whether a section of the manual is too far from the page answered to be offered as its next step.

        A manual's id is a chapter, and a chapter can hold a thousand sections: "vcf91-infrastructure-modernization" runs
        from p.805 to past p.1600. The offers were its first headings, so "비밀번호 관리 best practice" (p.1306) offered
        "Infrastructure Modernization (p.805)", and so did p.860, p.1110, p.1284 and p.1332 (#570 admin QA, P2-1). Pages
        within `_NEAR_PAGES` of the answer stay -- the step before or after it. A heading with no page number of its own
        is a part of a page ("Linux/macOS Example:"); once the far pages are gone those came up in their place, so they
        stay only when they share a word of the subject with the sentence.

        Args:
            position: The section to offer.
            here_page: The page number of the answer.
            request: The person's sentence.

        Returns:
            True when the section should not be offered.
        """
        heading = self.store.section(position).heading or ""
        page = _PAGE_REF.search(heading)
        if page:
            return abs(int(page.group(1)) - int(here_page)) > self._NEAR_PAGES
        topic = self._topic_words(request)
        return bool(topic) and not (topic & self._topic_words(self._short_heading(heading.strip())))

    def _page_before_on_the_same_page(self, rows: List[Dict[str, Any]], page: Dict[str, Any]) -> Dict[str, Any]:
        """A manual page opened part-way reads its own beginning first (#570 admin QA, P2-1).

        "비밀번호 관리 best practice" opened the last of the four chunks of p.1306 "Recommendations for VCF Account and Password
        Management" (the one the search ranked first), and "나머지 보여줘" went on to p.1307 "Fleet Configuration Management":
        the reader never saw the first three. The chunks of the same page before the one shown come first, up to it; where
        the answer would have gone next comes after them (`then`). An article does this already (its sections before the
        answer, `_page_after`); a manual's id spans hundreds of pages, so only the page the answer opened is read back.
        """
        if not rows or not page or page.get("then"):
            return page
        kb_id = str(rows[0].get("kb_id") or "")
        if not kb_id or kb_id.startswith("kb-") or page.get("kb_id") not in (None, kb_id):
            return page
        positions = self.store.positions(kb_id)
        shipped = self._shipped_positions(rows[:1], positions)
        if not shipped:
            return page
        at = min(shipped)
        heading = self.store.section(at).heading
        if not heading or page.get("pos") is None or self.store.section(page["pos"]).heading == heading:
            return page                          # the answer still reads on in its own page
        index = positions.index(at)
        start = index
        while start > 0 and self.store.section(positions[start - 1]).heading == heading:
            start -= 1
        if start == index:
            return page                          # it opened at the top of its page
        earlier = {"kb_id": kb_id, "pos": positions[start], "offset": 0, "until": at,
                   "then": {"pos": page["pos"], "offset": page.get("offset", 0)}}
        for key in ("ko", "seen"):
            if key in page:
                earlier[key] = page[key]
        return earlier

    def _page_after(self, rows: List[Dict[str, Any]],
                    dropped: Sequence[Dict[str, Any]] = (),
                    whole_article: bool = True) -> Dict[str, Any]:
        """Where the next page of this answer starts, or {} when it is whole.

        Args:
            rows: The passages shipped, raw (kb_id, section, excerpt).
            dropped: Passages of the same answer that did not fit and were
                taken out whole. The next page starts at the earliest of
                them: KB 313077's procedure (SSH -> cd /storage/log ->
                find | du) was the passage dropped to make room for the
                summary lines, and no "나머지" page ever showed it (QA on
                #19). It is read again from there, in article order.

        Returns:
            {"kb_id", "pos", "offset"}: the section (index into sections) and
            the character offset to continue from; {} when the rows carry
            the rest of the article already.
        """
        if not rows:
            return {}
        # Every passage of the article that was cut short or taken out
        # whole is a place the reader has not finished; the next page
        # starts at the earliest of them, in article order. Before, only
        # the FIRST row was looked at, and a cut or dropped passage behind
        # it was gone for good.
        kb_id = rows[0].get("kb_id", "")
        spots = []
        positions_all = self.store.positions(kb_id)
        shipped_all = self._shipped_positions(rows, positions_all)
        done: set = set()
        pos0: Optional[int] = None               # where the first passage sits
        for row, whole in [(r, False) for r in rows] + [(r, True) for r in dropped]:
            if row.get("kb_id") != kb_id or row.get("_next"):
                continue                     # a filled passage knows its own next
            excerpt = _no_dangling_step((row.get("excerpt") or "").strip())
            for index, pos in enumerate(positions_all):
                section = self.store.section(pos)
                if (section.heading or "(intro)") != row.get("section"):
                    continue
                start = section.text.find(excerpt[:80]) if excerpt else -1
                if start < 0:
                    continue
                if row is rows[0] and not whole:
                    pos0 = pos
                if whole:
                    # Never shown: from the top of its section, not from where
                    # its window began (KB 313460's Additional Information
                    # lost its first four lines at 1,600, QA2 on #19).
                    spots.append((pos, 0))
                elif len(section.text) - (start + len(excerpt)) <= 60:
                    done.add(pos)                # shown to its end
                if not whole and row is not rows[0]:
                    if len(section.text) - (start + len(excerpt)) > 60:
                        spots.append((pos, start + len(excerpt)))
                    elif index + 1 < len(positions_all):
                        # Shown to its end, but the section goes on in the
                        # next chunk: KB 403904's Issue is four chunks, the
                        # answer carried the first ("A similar Backtrace is
                        # shown below:") and the backtrace was never paged
                        # to (QA2 on #19).
                        follow = positions_all[index + 1]
                        if (self.store.section(follow).heading or "(intro)") == row.get("section") \
                                and follow not in shipped_all:
                            spots.append((follow, 0))
                break
        # A KB article's sections that no passage carried: with the summary
        # lines on the page the whole article no longer fit, the answer
        # became Resolution + Additional Information, and KB 318352's
        # Symptoms (seven lines) were on no page, under more:"no" (QA2 on
        # #19). They are read in article order from the earliest; the
        # passages already shown are skipped (`seen`). KB articles only: a
        # manual's id spans hundreds of pages.
        if whole_article and str(kb_id).startswith("kb-") and len(positions_all) <= 40:
            spots += [(p, 0) for p in positions_all
                      if p not in shipped_all and not self._page_chrome(p)]
        # A passage dropped to fit and then read back in whole (the short opening page's fill)
        # is done: KB 318352's Additional Information was the last row of page 1 and the first
        # of page 2 (M2 on #19, 10-23).
        spots = [spot for spot in spots if not (spot[1] == 0 and spot[0] in done)]
        if spots:
            cands = list(spots)
            if rows[-1].get("_next"):
                fill = rows[-1]["_next"]
                if fill.get("kb_id") == kb_id:
                    cands.append((fill.get("pos"), fill.get("offset", 0)))
            # The first passage's own rest, when it was cut. Only that: from
            # its point of view the other rows' sections are unshipped.
            head = self._page_after(rows[:1], whole_article=False)
            if head and head.get("kb_id") == kb_id and (head.get("pos") == pos0
                                                       or head.get("pos") not in shipped_all):
                cands.append((head.get("pos"), head.get("offset", 0)))
            # The answer reads on from where it is first unfinished at or after
            # the passage it opened with; what the article says BEFORE that
            # (Issue, Symptoms, Cause the summary displaced) comes after the
            # end, up to where the answer began. Starting at the earliest
            # spot replayed the opening passage (KB 345254 at 1,600, QA2 on
            # #19).
            forward = sorted(c for c in cands if pos0 is None or c[0] >= pos0)
            earlier = sorted(c for c in cands if pos0 is not None and c[0] < pos0)
            first_spot = forward[0] if forward else earlier[0]
            page = {"kb_id": kb_id, "pos": first_spot[0], "offset": first_spot[1]}
            if forward and earlier:
                page["then"] = {"pos": earlier[0][0], "offset": earlier[0][1], "until": pos0}
            # Reading on passes the passages this page already showed whole;
            # the next pages skip them (KB 403904's Resolution came back on
            # the last page, QA2 on #19).
            seen = sorted(p for p in done if p > first_spot[0] or (forward and earlier and p > earlier[0][0]))
            if seen:
                page["seen"] = seen
            return page
        # The fill step below knows where its own passage stopped.
        if rows[-1].get("_next"):
            return dict(rows[-1]["_next"])
        first = rows[0]
        kb_id = first.get("kb_id", "")
        # 페이지가 "1." 로 끝나면 그 번호는 화면에 안 나온다(번호만 있는
        # 줄은 버린다). 그런데 다음 페이지 시작점은 그 번호 **뒤**로 잡혀,
        # 1번 단계가 어느 쪽에도 안 나오게 된다. 시작점을 번호 앞으로
        # 되돌려 다음 페이지가 "1. ..." 으로 열리게 한다.
        excerpt = _no_dangling_step((first.get("excerpt") or "").strip())
        positions = self.store.positions(kb_id)
        shipped = self._shipped_positions(rows, positions)
        for pos in positions:
            section = self.store.section(pos)
            if (section.heading or "(intro)") != first.get("section"):
                continue
            start = section.text.find(excerpt[:80]) if excerpt else -1
            if start < 0:
                continue
            end = start + len(excerpt)
            if len(section.text) - end > 60:
                return {"kb_id": kb_id, "pos": pos, "offset": end}
            for later in positions:
                if later > pos and later not in shipped:
                    return {"kb_id": kb_id, "pos": later, "offset": 0}
            return {}
        return {}

    @staticmethod
    def _carries(section: "Section", phrase: str) -> bool:
        """Is this passage the one the phrase names?

        Args:
            section: The best hit.
            phrase: The quoted line.

        Returns:
            True when the passage's TITLE or heading holds the phrase, or all
            but one of its words do. The body is not enough: the article we
            were asked for is quoted by name inside its neighbours, and one
            of those neighbours would then answer in its place.
        """
        wanted = " ".join((phrase or "").split()).lower()
        title = " ".join(f"{section.title} {section.heading}".split()).lower()
        if wanted and wanted in title:
            return True
        words = set(tokenize(phrase))
        return bool(words) and len(words - set(tokenize(title))) <= 1

    @staticmethod
    def _asks_for_a_part(body: str) -> bool:
        """Does this sentence name a part of the article, or just the article?

        Args:
            body: The sentence with the article number already removed.

        Returns:
            False for "보여줘" and the like -- once the show-me words are
            gone nothing is left, so the whole article was what was asked
            for. True for "해결 방법", which names its Resolution.
        """
        rest = _SHOW_WORDS.sub(" ", body or "")
        return bool(tokenize(rest) or expand_korean(rest) or expand_kb_terms(rest))

    def outline(self, kb_id: str, max_chars: int = 0,
                lean: bool = False, start: int = 0) -> Optional[Dict[str, Any]]:
        """The document's sections, one line each, as a map to jump from.

        Paging through an article costs a turn per page and the 4K window
        holds two or three, so the map is worth more than the first page:
        the reader sees what is in the document and asks for the part they
        want by name ("KB 318352 해결 방법").

        Nothing here is written by the model or by us -- each line is a
        heading the document carries and the first sentence under it.

        Args:
            kb_id: The article or manual file to outline.
            max_chars: Response cap. The section names survive it: the
                sentences shorten first, then go, and only then are lines
                dropped with a count of what was left out.
            lean: The 4K shape.
            start: 몇 번째 절부터 보여줄지. 목차가 상한에 걸려 잘리면
                나머지를 이어서 볼 수 있어야 한다 -- "... 외 절 14개" 라고
                해놓고 "나머지 보여줘" 에 "문서의 끝입니다" 를 돌려주면
                막다른 길이다. 화면에서 실제로 그렇게 끝났다.

        Returns:
            The outline, or None when the id is not loaded.
        """
        positions = self.store.positions(kb_id)
        if not positions:
            return None
        # A manual page is chunked, so the same heading arrives several
        # times; the map wants each name once.
        seen: List[Tuple[str, str]] = []
        names = set()
        manual = is_manual(kb_id)
        for position in positions:
            section = self.store.section(position)
            heading = (section.heading or "(intro)").strip()
            if heading.lower() in names:
                continue
            # A config file or a firewall rule quoted inside a page becomes
            # a section of its own; in a map it is noise ("init: *filter
            # :INPUT DROP" was listed among the offline depot's contents).
            # Density does not separate them -- some of those blocks are
            # quieter than the prose around them. The structure does: every
            # real section of the manual is headed with its page number,
            # and a caption inside a page is not.
            if manual and not _PAGE_REF.search(heading):
                continue
            if not manual and (codeness(heading) > 2
                               or not re.search(r"[A-Za-z가-힣]", heading)):
                continue
            names.add(heading.lower())
            heading = self._short_heading(heading)
            units = _units(section.text)
            seen.append((heading, units[0][0].strip() if units else ""))
        if not seen:
            return None
        total = len(seen)
        seen = seen[start:] if start else seen
        if not seen:
            return None
        ref, title = self._ref(kb_id, seen[0][0])

        def assemble(rows: List[str], hidden: int, more: str = "") -> Dict[str, Any]:
            body = "\n".join(rows)
            if hidden:
                body += f"\n- ... 외 절 {hidden}개"
            out = {"status": 200, "ok": True, "source": "kb",
                   "data": [{"excerpt": body}],
                   "headline": f"{ref} · 개요 · 절 {total}개",
                   "note": NOTE_OUTLINE,
                   "used": {"source": "knowledge-base", "matched_by": "outline",
                            "article": kb_id}}
            if not lean:
                out["data"] = [{"kb_id": kb_id, "title": title,
                                "section": "(outline)", "excerpt": body}]
                out["note"] = NOTE
            else:
                # The lean shape carries no `used`; see _lean().
                out.pop("used", None)
            if more:
                out["more"] = more
            return out

        # `more` 도 답에 실려 나가므로 넣은 채로 잰다 -- 맞춘 뒤에 붙였더니 이어 본 개요 쪽이 상한을 그만큼 넘었다
        # (#1055 QA P3-1: 2,359 에 맞춘 쪽이 2,367). `_continue` 는 부른 쪽이 떼어 가므로 세지 않는다.
        # `more` goes out with the answer and is measured with it: added after the fit, a continued outline page
        # was that much over its cap. `_continue` is taken off by the caller and is not counted.
        # 40 과 0 사이에 30 을 둔다: 이어 본 개요 쪽(절 23개)이 40자 꼴로 2,367자라 상한 2,353 에 14자 모자랐고, 바로 0 으로
        # 내려가 첫 문장 토막 23개(약 870자)가 통째로 빠졌다(#1060 QA P3-1).
        # A step between 40 and 0: a continued outline page of 23 sections was 14 characters over at 40 and fell straight
        # to the names alone, losing every first sentence.
        for room in (110, 70, 40, 30, 0):
            rows = [f"- {name}: {first[:room].rstrip()}" if room and first
                    else f"- {name}" for name, first in seen]
            out = assemble(rows, 0, NO_MORE if start else "")
            if not max_chars or _wire(out) <= max_chars:
                return out
        # Still too big: keep as many names as fit and say how many are left.
        rows = [f"- {name}" for name, _ in seen]
        while len(rows) > 1 and _wire(assemble(rows, len(seen) - len(rows), MORE)) > max_chars:
            rows.pop()
        out = assemble(rows, len(seen) - len(rows), MORE)
        # 남은 절 이름을 이어서 볼 수 있게 자리를 기억한다.
        out["_continue"] = {"kb_id": kb_id, "outline_from": start + len(rows)}
        return out

    def _answer_section(self, kb_id: str) -> Optional[int]:
        """Where this article answers: its Resolution, or None when it has none.

        Args:
            kb_id: The article.

        Returns:
            The position of the first section headed Resolution, Workaround,
            Steps, Procedure or Fix.
        """
        for position in self.store.positions(kb_id):
            heading = (self.store.section(position).heading or "").lower()
            if any(word in heading for word in self._ANSWER_HEADINGS):
                return position
        return None

    def _opening_section(self, kb_id: str) -> int:
        """Where reading this article starts.

        Args:
            kb_id: The article.

        Returns:
            The position of its first section, skipping an unheaded opening
            section of a KB article -- that is the title line and the page
            chrome, not the article.
        """
        positions = self.store.positions(kb_id) or [0]
        for position in positions:
            section = self.store.section(position)
            if section.heading.strip() or not kb_id.startswith("kb-"):
                return position
        return positions[0]

    @staticmethod
    def _covered(words: set, text: str, fuzzy: bool = False) -> set:
        """The words of a question that this title does not carry.

        Exact tokens are too strict for the way people retype a heading:
        "NSX certificate auto-renewal" shares nothing token-for-token with
        "Automatically Replacing Expiring NSX Certificates" beyond "nsx",
        though a reader would call them the same subject. A plural and a
        prefix of five characters or more count as the same word.

        Loose matching is only safe where the document is already known --
        inside the article being read. Applied to the whole corpus it pulled
        seven inventory sentences ("virtual machine details", "power off
        virtual machines") into the documents, so titles_a_document() asks
        for exact words.

        Args:
            words: The question's content words.
            text: The title and heading to check against.
            fuzzy: Count a plural or a shared prefix as the same word.

        Returns:
            The words that are missing.
        """
        have = set(tokenize(text))
        if not fuzzy:
            return words - have
        stems = {w.rstrip("s") for w in have}
        missing = set()
        for word in words:
            bare = word.rstrip("s")
            if word in have or bare in stems:
                continue
            if len(bare) >= 4 and any(h.startswith(bare) or bare.startswith(h)
                                      for h in stems if len(h) >= 4):
                continue
            missing.add(word)
        return missing

    def names_a_document(self, request: str) -> bool:
        """Does the sentence name a document outright -- by number, by page, or by title?

        The three together are the "strong" half of the decision both products make:

            문서로 간다  <=>  strong or (wants_kb and not (live_route and sweep_beats_kb))

        Every call site wrote the three out by hand. #185 shipped with its nsx half doing nothing
        because that hand-copied formula was never finished, and the vcenter and nsx call sites have
        drifted before. One place to read it from, so they cannot drift again.

        Args:
            request: The user's sentence.

        Returns:
            True when the sentence asks for a particular document rather than a subject.
        """
        return bool(self.article_id_in(request) or self.page_ref_in(request)
                    or self.titles_a_document(request))

    def titles_a_document(self, request: str) -> bool:
        """Is the sentence the title of a document we hold?

        People paste a section name they saw -- "Automatically Replacing
        Expiring NSX Certificates" -- and it carries no question word, so
        the routing read it as inventory and answered with a vCenter TLS
        certificate row. The page with that exact title was sitting here.

        Every word has to be in the title: measured against the 145
        inventory sentences in the demo sets, "all but one" would have
        pulled three of them into the documents and "score above a
        threshold" would have pulled a hundred.

        Args:
            request: The user's sentence.

        Returns:
            True when a document's own title carries the whole sentence.
        """
        # Hangul is dropped by the tokenizer, so a Korean sentence would be
        # judged on its English fragments alone -- "VMware Tools 실행 안 되는
        # VM 보여줘" became {vmware, tools, vm}. This rule is for a title
        # pasted as it is written, and the documents are English.
        if (names_live_rows(request) or _names_rows_weakly(request)
                or re.search(r"[가-힣]", request or "")):
            return False
        # Counted without the stopwords: "From the CLI" has one word of its
        # own, and one word is a fragment, not a title.
        words = content_words(request)
        if len(words) < 3:
            return False
        # Look past the first hit: the section whose heading IS the sentence
        # can sit behind a sibling that scores higher on body text.
        for section, _ in self.search(request, limit=3):
            title = f"{section.title} {section.heading}"
            if self._covered(words, title):
                continue
            # The sentence must BE the title, not a fragment of one. A real
            # match carries two extra words (the page number); "virtual
            # machine details" sat inside a heading with twelve.
            extra = {w for w in content_words(title) - words if not w.isdigit()}
            if len(extra) <= 3:
                return True
        return False

    def section_named(self, kb_id: str, request: str) -> Optional[int]:
        """The section of this document the sentence names, if it names one.

        After an outline the reader types a section name off the map --
        often shortened ("Replacing certificates script" for "Replacing
        certificates using the script attached to this article"). It
        carries no question word, so the routing sent it to the inventory
        and a list of VMs came back.

        Args:
            kb_id: The document answered in the previous turn.
            request: The user's sentence.

        Returns:
            The position of the section, or None when the sentence names no
            section of it clearly enough.
        """
        if not kb_id or names_live_rows(request):
            return None
        words = content_words(request)
        if len(words) < 2:
            return None
        scored = []
        for position in self.store.positions(kb_id):
            heading = self.store.section(position).heading or ""
            scored.append((len(words) - len(self._covered(words, heading, True)),
                           position))
        if not scored:
            return None
        scored.sort(reverse=True)
        best, position = scored[0]
        runner = scored[1][0] if len(scored) > 1 else 0
        # Most of the sentence has to be in that heading, and it has to beat
        # its siblings clearly -- otherwise this is a new question that
        # happens to share a word with the document just read.
        if best >= 2 and best >= len(words) - 1 and best > runner:
            # One word short is the word that tells the pages apart when another document's title carries all of them: the chip
            # "... Enable Jumbo Frames on a vSphere Distributed Switch 요약해줘" under the Standard Switch page read as a section of
            # the Standard Switch page, which lacks "distributed" (#764 K-23). Then it is a page of its own: the search opens it.
            if best == len(words) - 1 and self._another_title_names_all(words, kb_id, request):
                return None
            return position
        return None

    def _another_title_names_all(self, words: set, kb_id: str, request: str) -> bool:
        """Does a document other than `kb_id` carry every one of these words in its title, among the first search hits?"""
        for section, _score in self.search(request, limit=5):
            if section.kb_id != kb_id and not self._covered(words, f"{section.title} {section.heading}", True):
                return True
        return False

    def _step_heading_before(self, kb_id: str, pos: int, offset: int) -> str:
        """The numbered step a page's sub-steps belong to.

        Args:
            kb_id: The document.
            pos: The section the page starts in.
            offset: Where in that section it starts; 0 when it starts at the
                top, in which case the step is at the end of the section
                before it.

        Returns:
            That step's line, or "" when there is none to carry.
        """
        positions = self.store.positions(kb_id)
        earlier = [p for p in positions if p < pos]
        # What the reader has already been shown, nearest first: this
        # section up to the offset, then the sections before it. A chunk can
        # end and begin inside the same list, so keep walking back.
        texts = [self.store.section(pos).text[:offset]] if offset else []
        texts += [self.store.section(p).text for p in reversed(earlier)]
        for text in texts:
            for line in reversed(text.strip().split("\n")):
                line = " ".join(line.split())
                if re.match(r"^\d{1,2}\.\s", line):
                    return line[:120].rstrip()
        return ""

    def within_document(self, kb_id: str, request: str) -> Optional[int]:
        """A fragment of the document being read, looked up inside it.

        "From the CLI" is a cell of a table on the page in front of the
        reader. It names no section and it is not a title, so it fell to the
        inventory and answered with a table of VMs. While a document is
        open, a short fragment whose every word is in it belongs to it.

        Args:
            kb_id: The document answered in the previous turn.
            request: The user's sentence.

        Returns:
            The position of the section that carries the fragment, or None.
        """
        # A fragment is text copied off an English page. A Korean sentence is
        # the person asking something new: "VCF 9.1 에서 vCenter 인증서 교체
        # 방법" keeps only {vcf, center} once Korean is dropped, both of which
        # sit in any VCF document, and it answered from the open one.
        if (not kb_id or names_live_rows(request)
                or re.search(r"[가-힣]", request or "")):
            return None
        words = content_words(request)
        if not words or len(words) > 4 or len((request or "").split()) > 6:
            return None
        found = None
        for position in self.store.positions(kb_id):
            section = self.store.section(position)
            body = f"{section.heading} {section.text}".lower()
            if any(word not in body for word in words):
                continue
            # A section that names it in its heading is the better answer.
            if not (words - content_words(section.heading)):
                return position
            if found is None:
                found = position
        return found

    def quotes_previous(self, request: str, kb_id: str) -> bool:
        """Is this sentence a line copied out of the document just answered?

        People paste a line back to follow it: the answer said "Refer
        following kb: Performing a rescan of the storage on an ESXi host"
        and the next turn was that title. It carries no question word, so
        the routing sent it to the inventory and a list of four hosts came
        back as if it were the answer.

        Args:
            request: The user's sentence.
            kb_id: The article or page answered in the previous turn.

        Returns:
            True when the sentence appears in that document.
        """
        text = " ".join((request or "").split()).lower()
        if not kb_id or len(text.split()) < 3:
            return False
        return any(text in " ".join(self.store.section(p).text.split()).lower()
                   for p in self.store.positions(kb_id))

    def page_ref_in(self, request: str, near: str = "") -> Dict[str, Any]:
        """The manual page this sentence names, as a page to open.

        "VCF 9.1 문서 p.7084 · Monitor Datastore Capacity 보여줘" is a "관련"
        line pasted back. Left to the words, "Datastore ... 보여줘" became a
        datastore list.

        Args:
            request: The user's sentence.
            near: The document being read (the previous answer's). Where the same page number is in several manuals and
                the sentence does not name which, the one being read is meant.

        Returns:
            {"kb_id", "pos", "offset": 0} for the first section printed on
            that page, or {} when the sentence names no loaded page.
        """
        near = near or getattr(self, "_near", "")
        found = _PAGE_REF.search(request or "")
        if not found:
            return {}
        marker = f"(p.{found.group(1)})"
        # Several manuals are loaded and page numbers repeat across them;
        # the label in the pasted line ("VMware Tools 12.5 문서 p.41 · ...")
        # picks the manual. No label: any manual.
        packed = re.sub(r"\s+", "", (request or "").lower())
        wanted = [prefix for prefix, label in MANUALS.items()
                  if re.sub(r"\s+", "", label.lower()) in packed]
        # A printed page holds several sections; the title words in the
        # sentence pick which. "p.7084 · Monitor Datastore Capacity" is not
        # the "Reconcile the First Class Disk Catalog" section on that page.
        # The asking words ("show the rest of p.68") are in some headings and name no section: counted, a page of a manual other
        # than the one being read won on "show" and "rest" alone (#764 K-24). The small words ("the", "of") stay counted: taking
        # them out turned "Private AI Foundation 9.1 문서 p.41 보여줘" to the page of another manual (#815 QA Q815-2).
        words = set(tokenize(request)) - {"vcf", "p", "문서"} - _PAGE_ASK_WORDS
        # The whole title written out outranks the words it shares: "VMware Tools 12.5.4 Release Notes (p.4)" shares as many
        # words with the 12.3 manual's page 4 as with its own, and the first one in the index won (#482 admin QA, F3). Then the
        # document being read, then the first.
        plain = f" {re.sub(r'[^a-z0-9가-힣]+', ' ', (request or '').lower()).strip()} "
        best, best_key = None, (False, -1, False)
        for position, section in self.store.headings_ending(marker):
            if wanted and manual_prefix(section.kb_id) not in wanted:
                continue
            title = re.sub(r"[^a-z0-9가-힣]+", " ", section.heading[:-len(marker)].lower()).strip()
            key = (bool(title) and f" {title} " in plain,
                   len(words & set(tokenize(section.heading))),
                   bool(near) and section.kb_id == near)
            if key > best_key:
                best, best_key = position, key
        if best is None:
            return {}
        return {"kb_id": self.store.section(best).kb_id, "pos": best, "offset": 0}

    def continue_from(self, page: Dict[str, Any], max_chars: int = 0,
                      lean: bool = False, opening: bool = False,
                      request: str = "") -> Optional[Dict[str, Any]]:
        """The next page of a document answer: "나머지 보여줘" after a cut passage.

        Args:
            page: What `_page_after` returned with the previous answer.
            max_chars: Response cap; later sections are dropped first, then
                the current one is cut at a line or sentence.
            lean: The 4K shape.

        Returns:
            The same shape as answer(), reading on from where the previous
            page stopped, with `more` and `_continue` again when there is
            still more. None when the page no longer matches the index.
        """
        # 목차를 이어 보는 경우. 본문 쪽번호가 아니라 절 목록의 자리다.
        if isinstance(page, dict) and page.get("outline_from") is not None:
            # 머리줄에 붙일 "(이어서)" 의 자리를 먼저 뺀다 -- 상한에 맞춘 뒤에 붙여 그만큼 넘었다(#1055 QA P3-1).
            # The room of the "(이어서)" the headline gets comes off first: appended after the fit, it went over the cap.
            suffix = " (이어서)" if lean and not opening else ""
            try:
                mapped = self.outline(page["kb_id"], max_chars=max(1, max_chars - len(suffix)) if max_chars else 0,
                                      lean=lean, start=int(page["outline_from"]))
            except (KeyError, TypeError, ValueError):
                return None
            if mapped is not None:
                mapped["_article"] = page["kb_id"]
                if suffix:
                    mapped["headline"] = mapped.get("headline", "") + suffix
            return mapped
        try:
            kb_id, pos, offset = page["kb_id"], int(page["pos"]), int(page["offset"])
        except (KeyError, TypeError, ValueError):
            return None
        # Asked in Korean, continued in Korean: "나머지 보여줘" says nothing
        # about language, so the page carries it.
        asked = "한국어" if (page.get("ko") or wants_korean(request)) else ""
        asked_cap = max_chars          # 본문을 보고 나서 정한다
        positions = self.store.positions(kb_id)
        if pos not in positions or self.store.section(pos).kb_id != kb_id:
            return None
        try:
            seen = {int(p) for p in (page.get("seen") or [])} - {pos}
        except (TypeError, ValueError):
            seen = set()
        # `until`: this run reads the part of the article before where the
        # answer began, and stops there. `then`: where to go once this run
        # reaches the end (see _page_after).
        until = page.get("until") if isinstance(page.get("until"), int) else None
        then = page.get("then") if isinstance(page.get("then"), dict) else None

        def carry(nxt: Dict[str, Any]) -> Dict[str, Any]:
            later_seen = sorted(p for p in seen if p > nxt["pos"]
                                or (then and p > int(then.get("pos", 0))))
            if later_seen:
                nxt["seen"] = later_seen
            if until is not None:
                nxt["until"] = until
            if then:
                nxt["then"] = then
            return nxt
        rows: List[Dict[str, Any]] = []

        def gather(start: int, start_offset: int, stop: Optional[int], run: int) -> bool:
            """Rows from `start` on, before `stop`; True when the run reached its end."""
            for later in positions[positions.index(start):]:
                if stop is not None and later >= stop:
                    return True          # the answer itself starts here
                if later in seen:
                    continue             # shown whole on the first page
                if self._page_chrome(later):
                    continue             # a title line or an addon's "Article ID: n" note
                section = self.store.section(later)
                base = start_offset if later == start else 0
                text = section.text[base:]
                lead = len(text) - len(text.lstrip())
                text = text.strip()
                if not text:
                    continue
                if len(rows) == 4 and not getattr(self, "_full_asked", False):     # a whole article takes every passage (QA F1)
                    return False
                rows.append({"kb_id": kb_id, "title": section.title,
                             "section": section.heading or "(intro)",
                             "excerpt": text, "_pos": later, "_lead": lead,
                             "_base": base, "_run": run})
            return True

        ended = gather(pos, offset, until, 0)
        # The answer's part ended with room to spare: read on into what the
        # article says before it on the same page. KB 326186's page 2 was one
        # line of Additional Information and Issue + Cause waited for a third
        # page (157, 2026-10-22). Dropped again below when it does not fit.
        back = None
        if ended and then and int(then.get("pos", -1)) in positions and rows:
            back = {"pos": int(then["pos"]), "offset": int(then.get("offset", 0)),
                    "until": then.get("until") if isinstance(then.get("until"), int) else None}
            gather(back["pos"], back["offset"], back["until"], 1)
        if not rows:
            return None
        # 이 페이지에 실릴 본문을 보고 상한을 정한다. 그대로 붙여 넣는
        # 쪽이면 번역 상한을 물리지 않는다.
        max_chars = self._cap_for(kb_id, asked_cap, lean, asked,
                                  rows[0]["excerpt"])
        # A page that opens at "a) Select the certificates ..." has lost the
        # step those sub-steps belong to -- the manual's own chunk ended on
        # the step heading. Carry that line over.
        if _opens_with_a_substep(rows[0]["excerpt"]):
            carried = self._step_heading_before(kb_id, rows[0]["_pos"],
                                                offset if rows[0]["_pos"] == pos else 0)
            if carried:
                rows[0]["_prefix"] = carried
        # A page that opens on a table row has lost the table's header:
        # carry the header (and the caption above it) over.
        elif _opens_with_a_row(rows[0]["excerpt"]):
            start = rows[0]["_pos"]
            at = offset if start == pos else 0
            before = self.store.section(start).text[:at] if at else ""
            # The row opens a chunk: the header sits in a chunk before it --
            # and a long table spans several chunks of nothing but rows, so
            # walk back while the rows reach the start of what is gathered.
            # Stopping at the first chunk back made a data row the header
            # of Table 48 (2026-10-07).
            p = start - 1
            while p >= 0 and start - p <= 6 and self.store.section(p).kb_id == kb_id:
                lines = [ln for ln in before.split("\n") if ln.strip()]
                if lines and any(" | " not in ln for ln in lines):
                    break
                before = self.store.section(p).text + "\n" + before
                p -= 1
            carried = _table_header_before(before, len(before)) if before.strip() else ""
            if carried:
                rows[0]["_prefix"] = carried

        def assemble(shown: List[Dict[str, Any]], more: bool) -> Dict[str, Any]:
            out = {"status": 200, "ok": True, "source": "kb",
                   "data": [dict({k: v for k, v in row.items()
                                  if k not in ("_pos", "_lead", "_prefix", "_base", "_run")},
                                 excerpt=(row["_prefix"] + "\n" + row["excerpt"]
                                          if row.get("_prefix") else row["excerpt"]))
                            for row in shown],
                   "used": {"source": "knowledge-base",
                            "matched_by": "continued", "article": kb_id},
                   "note": NOTE}
            if lean:
                out = self._lean(out, (), asked, opening=opening, cap=max_chars,
                                 summary_now=bool(page.get("summary")) and not opening)
                if not opening:
                    out["headline"] = out.get("headline", "") + " (이어서)"
            # 이어보기 중일 때만 "더 없다" 를 적는다. 절 이름으로 문서를
            # 막 연 첫 쪽(opening)에까지 붙이면 짧은 답마다 "문서의
            # 끝입니다" 라는 군말이 달린다.
            if more:
                out["more"] = MORE
            elif not opening:
                out["more"] = NO_MORE
            return out

        shown = [dict(row) for row in rows]
        if max_chars:
            while len(shown) > 1 and _wire(assemble(shown, True)) > max_chars:
                shown.pop()
            # A section that does not fit whole used to be dropped whole, and
            # the page came back three lines long with "나머지 보여줘" under it.
            # Take as much of it as the page still has room for.
            nxt_row = len(shown)
            if nxt_row < len(rows):
                # Measure the room that is left, not the overflow: laying the
                # passage out adds bullets and fences, so a raw length taken
                # from the overflow reads as too small and the page came back
                # three lines long.
                # Fill to most of the page, not to the brim: on a 4K
                # deployment the turn carries the question, the tool schema
                # and the answer, and a page pinned at the cap every time
                # leaves the model no room.
                slack = int(max_chars * FILL_SHARE) - _wire(assemble(shown, True))
                if slack > 200:
                    piece = dict(rows[nxt_row])
                    piece["excerpt"] = _cut_at_boundary(
                        rows[nxt_row]["excerpt"], int(slack * 0.8)).rstrip()
                    if piece["excerpt"]:
                        shown.append(piece)
            # Trim the last passage until the whole page fits.
            for _ in range(12):
                over = _wire(assemble(shown, True)) - max_chars
                if over <= 0:
                    break
                last = len(shown) - 1
                room = len(shown[last]["excerpt"]) - over - 4
                if room < 120:
                    if last:                     # give the tail back instead
                        shown.pop()
                        continue
                    # A tight cap (a translated answer is given one) left no
                    # room by this arithmetic, and the passage then shipped
                    # WHOLE -- 1,427 characters against a 400 cap. Cut to the
                    # smallest useful passage instead of giving up.
                    room = 120
                cut = _cut_at_boundary(rows[last]["excerpt"], room)
                if not cut and last:         # opens with a row that does not fit
                    shown.pop()
                    continue
                if not cut or len(cut) >= len(shown[last]["excerpt"]):
                    cut = rows[last]["excerpt"][:room].rsplit(" ", 1)[0]
                if cut.rstrip() == shown[last]["excerpt"]:
                    break                        # nothing left to give up
                shown[last]["excerpt"] = cut.rstrip()
        last = len(shown) - 1
        first_whole = shown[last]["excerpt"] == rows[last]["excerpt"]

        def back_page(at: int, at_offset: int) -> Dict[str, Any]:
            # Inside the part before the answer: no `then` after it.
            nxt = {"kb_id": kb_id, "pos": at, "offset": at_offset, "until": back["until"]}
            back_seen = sorted(p for p in seen if p > at)
            if back_seen:
                nxt["seen"] = back_seen
            return nxt
        if not first_whole:
            at_offset = rows[last]["_base"] + rows[last]["_lead"] + len(shown[last]["excerpt"])
            nxt = (back_page(rows[last]["_pos"], at_offset) if rows[last]["_run"]
                   else carry({"kb_id": kb_id, "pos": rows[last]["_pos"], "offset": at_offset}))
        elif len(shown) < len(rows):
            row = rows[len(shown)]
            nxt = (back_page(row["_pos"], row["_base"]) if row["_run"]
                   else carry({"kb_id": kb_id, "pos": row["_pos"], "offset": row["_base"]}))
        elif rows[-1]["_run"]:
            last = rows[-1]["_pos"]
            after = [p for p in positions if p > last and p not in seen
                     and (back["until"] is None or p < back["until"])]
            nxt = back_page(after[0], 0) if after else {}
        else:
            last = rows[-1]["_pos"]
            after = [p for p in positions if p > last and p not in seen
                     and (until is None or p < until)]
            if after:
                nxt = carry({"kb_id": kb_id, "pos": after[0], "offset": 0})
            elif then and int(then.get("pos", -1)) in positions:
                # The end of the answer's part: on to what the article says
                # before it (Issue / Symptoms / Cause).
                nxt = {"kb_id": kb_id, "pos": int(then["pos"]), "offset": int(then.get("offset", 0)),
                       "until": then.get("until")}
                back_seen = sorted(p for p in seen if p > nxt["pos"])
                if back_seen:
                    nxt["seen"] = back_seen
            else:
                nxt = {}
        out = assemble(shown, bool(nxt))
        if nxt:
            if asked:
                nxt["ko"] = True
            out["_continue"] = nxt
        return out

    def article(self, kb_id: str, request: str = "",
                max_chars: int = 0, lean: bool = False) -> Optional[Dict[str, Any]]:
        """The whole article, as much of it as fits.

        "더 자세한 해결 절차 알려줘" asks for the rest of the previous answer. Handing
        back a 450-character excerpt with "ask again if you want more", and then
        having nothing to give, makes the model invent the rest or die. In the field
        it was the latter.

        Args:
            kb_id: The article to read out.
            request: The user's sentence, used only to order the sections.
            max_chars: Response cap; sections are dropped from the end to fit.

        Returns:
            The article's sections in document order, or None when the id is
            not loaded.
        """
        positions = self.store.positions(kb_id)
        if not positions:
            return None
        sections = [self.store.section(position) for position in positions]
        # Resolution and procedure first: that is what "the detailed steps"
        # means.
        wanted = ("resolution", "workaround", "steps", "procedure", "cause",
                  "issue", "symptom")
        def rank(section: Section) -> int:
            heading = (section.heading or "").lower()
            for index, word in enumerate(wanted):
                if word in heading:
                    return index
            return len(wanted)
        sections.sort(key=rank)
        rows = [{"kb_id": section.kb_id, "title": section.title,
                 "section": section.heading or "(intro)",
                 "text": section.text} for section in sections]
        out = {"status": 200, "ok": True, "source": "kb", "data": rows,
               "used": {"source": "knowledge-base", "matched_by": "same article",
                        "article": kb_id},
               "note": ("The rest of the same KB article. Walk the user through "
                        "the steps in order, in their language, and say which "
                        "article this is. Do not add steps that are not here.")}
        if lean:
            for row in out["data"]:
                row["excerpt"] = row.pop("text", "")
            out = self._lean(out, (), request, cap=max_chars)
            for row in out["data"]:
                row["text"] = row.pop("excerpt", "")
            out["note"] = ("The rest of the same document. Paste `headline`, then "
                           + ("the steps in order, translated; add nothing."
                              if self._translated(kb_id) else
                              "the steps EXACTLY as they are, in English; add nothing."))
        if max_chars:
            while len(out["data"]) > 1 and _wire(out) > max_chars:
                out["data"].pop()
            while _wire(out) > max_chars and out["data"]:
                row = out["data"][0]
                if len(row["text"]) <= 400:
                    break
                row["text"] = row["text"][:int(len(row["text"]) * 0.8)]
        return out

    def inventory(self) -> List[Tuple[str, str, int, str]]:
        """Documents held, by family: (구분, label, count, unit).

        Broadcom KB articles first (ids "kb-…", with the Korean sidecars
        counted once), then each manual of MANUALS in table order, then
        whatever else is loaded. Only families with documents are listed.
        A KB article or a note is a whole document (편); a manual is split
        into topics, so its count is sections (절).
        """
        counts: Dict[str, int] = {}
        for kb_id in self.store.doc_ids():
            key = str(kb_id)
            if key.startswith("kb-"):
                family = "kb"
            else:
                family = next((prefix for prefix in MANUALS if key.startswith(prefix + "-")), "other")
            counts[family] = counts.get(family, 0) + 1
        out: List[Tuple[str, str, int, str]] = []
        if counts.get("kb"):
            out.append((INVENTORY_GROUPS["kb"], "KB 문서 (knowledge base articles)", counts["kb"], "편"))
        for prefix, label in MANUALS.items():
            if counts.get(prefix):
                unit = "편" if prefix == "opsnote" else "절"
                if prefix == "opsnote":
                    label = f"{label} (로그 파일 위치)"
                out.append((INVENTORY_GROUPS.get(prefix, "기타"), label, counts[prefix], unit))
        if counts.get("other"):
            out.append(("기타", "기타 문서", counts["other"], "편"))
        out.sort(key=lambda f: _INVENTORY_ORDER.index(f[0]) if f[0] in _INVENTORY_ORDER else 99)
        return out

    def inventory_result(self, examples: Optional[List[str]] = None) -> Dict[str, Any]:
        """The answer to "어떤 문서를 가지고 있어?": families and counts, and
        how to ask for one -- never the title list, which would not fit.

        Args:
            examples: The `next` lines, three questions this server's
                documents answer; the caller knows its product.
        """
        families = self.inventory()
        if not families:
            return {"ok": True, "status": 200, "data": [], "source": "kb",
                    "headline": "적재된 문서가 없습니다.",
                    "used": {"source": "knowledge-base", "matched_by": "inventory"},
                    "note": "Reply with `headline` only."}
        total = sum(n for _, _, n, _ in families)
        by_group: Dict[str, Tuple[int, str]] = {}
        for group, _, n, unit in families:
            by_group[group] = (by_group.get(group, (0, unit))[0] + n, unit)
        summary = ", ".join(f"{g} {n:,}{unit}" for g, (n, unit) in by_group.items())
        headline = (f"이 서버가 가진 문서 {total:,}편 — {summary}. 제목 전체를 나열하지는 않습니다. "
                    "주제·증상·KB 번호로 물어보면 그 문서를 찾아 답합니다.")
        # One row per family, the 구분 written once per group so the table
        # reads as sections.
        rows: List[Dict[str, Any]] = []
        last = ""
        for group, label, n, unit in families:
            rows.append({"구분": group if group != last else "", "문서": label, "수": f"{n:,}{unit}"})
            last = group
        columns = ["구분", "문서", "수"]
        lines = ["| " + " | ".join(columns) + " |", "|---|---|---|"]
        lines += ["| " + " | ".join(str(r[c]) for c in columns) + " |" for r in rows]
        return {
            "ok": True, "status": 200, "source": "kb",
            "headline": headline,
            "data": {"_format": "markdown", "columns": columns,
                     "table": "\n".join(lines),
                     "_note": f"all {len(rows)} rows; paste `table` as-is."},
            "used": {"source": "knowledge-base", "matched_by": "inventory",
                     "archives": self.archives},
            "note": ("The documents held, by family. Reply with `headline` on its own line, "
                     "then paste `table` as-is, then the `next` lines. Do not list titles."),
            "next": list(examples or ["인증서 교체 방법", "VCF 9.1 에서 알려진 이슈가 뭐가 있어?"]),
        }

    def status(self) -> Dict[str, Any]:
        """What was loaded, for nsx_server_info."""
        if not self.source:
            return {"enabled": False}
        if self.error:
            # Silently empty and failed to read are different. Whoever looks at
            # server_info has to see which one it is before they can fix it.
            return {"enabled": True, "source": self.source,
                    "working": False, "error": self.error,
                    "documents": 0, "sections": 0}
        return {
            "enabled": True,
            "source": self.source,
            "archives": self.archives,
            "documents": self.documents,
            "sections": self.store.count(),
            "skipped_files": self.skipped,
            "megabytes": round(self.bytes_read / (1024 * 1024), 1),
            "load_seconds": self.load_seconds,
            "loaded": self._loaded,
        }
