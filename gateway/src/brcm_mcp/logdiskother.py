"""Another product's full log partition: the answer stays, one line and two chips are added (#768 G-51).

"VCF Operations 로그 파티션 꽉 찼어", "SDDC Manager /var/log 가 꽉 찼어", "kubelet 로그 파티션 부족 해결 방법" go to the
documents as a full log partition (handover._log_disk), and the documents loaded are vCenter's: the answer is the
vCenter appliance's /storage/log article, or a page that merely names the product. Twice (#760 R760-1, R760r2-1) the
gateway tried to CHANGE that answer on a judgement of whose partition it was -- by the name in front of the storage
word, then by any other product's name in the sentence -- and both times the judgement was wrong for sentences that
were vCenter's own ("vCenter /storage/log 정리 방법 (vrops 수집 끊김)", "vks-vc01 /storage/log …"), whose good answers it
broke. So the judgement here changes nothing the product said (the admin, 2026-11-21 08:44, plans A and C together):

- (A) the question asked, the route, the document opened and the product's chips are as they were. When the sentence
  names another product (a short list, OTHERS), one line is added where the model writes it: "이 문서는 vCenter
  어플라이언스의 로그 파티션 기준입니다. <이름> 의 파티션이면 그 제품 문서를 확인하세요." -- the first sentence only
  when the document shown is vCenter's log partition page -- vCenter's /storage paths, or a log storage word with vCenter
  named (vcenters_partition_page, review R772-1) -- and does not name the product (a page that is the product's own, an
  NSX page, or no page at all, is not called vCenter's).
- (C) no question back that holds the answer up: two chips, "vCenter 로그 디스크 정리 방법" (KB 313077 with kb/vcenter;
  "vCenter 로그 파티션 정리 방법" opened KB 326327, suspending a VM) and "<이름> 로그 파티션 정리 문서 찾아줘". Pressed, the
  second searches the documents by that product's name and shows a page only when it names the product and a log
  storage word and is not vCenter's /storage partition; otherwise "찾지 못했습니다" -- never the vCenter article again
  as if it were the product's (OTHER_DOCS in handover). vCenter keeps the page it found as the document to continue and
  the answer to follow up: right after that answer a rest ("… (이어서)") and a bare "해결 방법" are the gateway's
  "nothing to continue / follow up" (handover.Turn.not_found, review R772-2·3); past it the product reads what the user
  was last shown from the ledger's follow (W-779).
- A fleet copy's answer gets the line and no chip (R705-14, review R772-4); the chips stop at MAX_CHIPS in all, and the
  first is left out when the sentence already asked it (review R772-6).

A wrong judgement ("vCenter /storage/log 정리 방법 (vrops 수집 끊김)") costs one line and two chips. Over the answering
product's cap the chips go first, then the line; the product's answer is never cut. BRCM_LOG_DISK_OTHER=off is main.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

from . import envswitch
from .plain import finished_chips, with_chips
from .vmtopo import wire_len

# (the name said in Korean answers and chips, the name the documents are searched by, how a sentence says it).
# Longest first: "VCF Operations for Logs" holds "VCF Operations". Only names that are surely another product --
# not "Operations" alone, not ESXi or NSX (their partitions are in these documents). Latin names are whole words: a
# host name's piece ("vks-vc01", "supervisor-vc", "esx01.vks.local") is not the product (R760r2-1 ②); a Korean
# particle right behind the name is ("VKS의").
_L, _R = r"(?<![A-Za-z0-9._-])", r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])"
OTHERS: List[Tuple[str, str, "re.Pattern[str]"]] = [
    (name, english, re.compile(pattern, re.I)) for name, english, pattern in (
        ("VCF Operations for Logs", "VCF Operations for Logs",
         _L + r"(?:(?:(?:vcf|aria|vrealize)\s*)?operations\s*for\s*logs|(?:vrealize\s*)?log\s*insight|vrli)" + _R),
        ("VCF Operations", "VCF Operations", _L + r"(?:(?:vcf|aria|vrealize)\s*operations|vrops|vr\s+ops)" + _R),
        ("SDDC Manager", "SDDC Manager", _L + r"sddc\s*manager" + _R),
        ("VCF Automation", "VCF Automation", _L + r"(?:(?:vcf|aria|vrealize)\s*automation|vra)" + _R),
        ("Supervisor", "Supervisor", _L + r"supervisor" + _R + r"|슈퍼바이저"),
        ("VKS", "vSphere Kubernetes Service", _L + r"(?:vks|tkgs?|vsphere\s*kubernetes\s*service)" + _R),
        ("kubelet", "kubelet", _L + r"kubelet" + _R),
        ("컨테이너", "Kubernetes container", _L + r"(?:containers?|containerd)" + _R + r"|컨테이너"),
    )
]

# The first chip: the same question as vCenter's (or NSX's) own, worded so that it opens that partition's article.
OWN_CHIP = {"vcenter_query": "vCenter 로그 디스크 정리 방법", "nsx_query": "NSX Manager /var/log 정리 방법"}
_OTHER_CHIP = "{name} 로그 파티션 정리 문서 찾아줘"
_LINE_VCENTER = "이 문서는 vCenter 어플라이언스의 로그 파티션 기준입니다. "
_LINE = "{name} 의 파티션이면 그 제품 문서를 확인하세요."
# What the documents' tool is asked for the second chip: the product's name in English, the words the KB is written in.
_SEARCH = "{english} log disk full 해결 방법"

# What a page about a log partition says: a log storage word, the bare log directory (not a file in it -- "Troubleshooting
# Supervisor Login Issues" names /var/log/vmware/wcp/wcpsvc.log), the space on a disk; and what happened to it.
_LOG_STORAGE = re.compile(r"(?:log|로그)\s*(?:disk|partition|volume|디스크|파티션|볼륨)|/var/log(?![\w/.-])"
                          r"|(?<![a-z])disk\s+space", re.I)
_LOG_FILLED = re.compile(r"(?<![a-z])full(?![a-z])|exhaust|out\s+of\s+space|free\s+(?:up\s+)?space|clean\s*up|purg|rotat"
                         r"|retention|공간|용량|부족|꽉|정리", re.I)
# vCenter's /storage partitions: the path with vCenter named. The path alone is not vCenter's -- VCF Operations' appliance
# keeps its logs under /storage/log too.
_VCENTER_STORE = re.compile(r"/storage/(?:log|space|archive|core)", re.I)
_VCENTER_NAME = re.compile(r"vcenter|vcsa|vpxd", re.I)


def enabled() -> bool:
    return envswitch.on("BRCM_LOG_DISK_OTHER")


def cap(tool: str) -> int:
    """The answering product's own cap (the answer is its answer): VC_MAX_RESPONSE_CHARS or NSX_MAX_RESPONSE_CHARS."""
    from .incident import _chars
    return _chars("NSX_MAX_RESPONSE_CHARS" if tool == "nsx_query" else "VC_MAX_RESPONSE_CHARS")


def named(request: str) -> Optional[Tuple[str, str]]:
    """(name, english) of the first other product the sentence names, or None."""
    text = request or ""
    # The first said; at the same place the longer name, which OTHERS lists first ("Aria Operations for Logs").
    found = [(m.start(), i, name, english) for i, (name, english, rx) in enumerate(OTHERS) for m in [rx.search(text)] if m]
    if not found:
        return None
    _, _, name, english = min(found)
    return name, english


def _doc_text(payload: Dict[str, Any], whole: bool = True) -> str:
    parts = [str(payload.get("headline") or "")]
    data = payload.get("data")
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict):
            parts.append(str(item.get("title") or ""))
            if whole:
                parts.append(str(item.get("excerpt") or ""))
    if whole:
        parts.append(str(payload.get("reply") or ""))
    return "\n".join(parts)


def _rx_of(name: str) -> "re.Pattern[str]":
    return next(rx for n, _, rx in OTHERS if n == name)


def vcenters_partition_page(payload: Any) -> bool:
    """Whether a document answer is a page about vCenter's own log partition: vCenter's /storage paths, or a log storage word
    with vCenter named -- the second chip's test for "vCenter's", not "vCenter" anywhere in the passage: KB 326216 (a greyed-out
    virtual disk editor) mentions "a fresh backup of the vCenter Server" and was called vCenter's log partition page (R772-1)."""
    if not isinstance(payload, dict) or payload.get("source") != "kb":
        return False
    text = _doc_text(payload)
    # The /storage paths alone too: KB 323922's Resolution names /storage/log and not vCenter. The product's own page (VCF
    # Operations keeps /storage/log as well) is told apart by line_for, which never says it when the product is named.
    return bool(_VCENTER_STORE.search(text)) or bool(_VCENTER_NAME.search(text) and _LOG_STORAGE.search(text))


def line_for(payload: Dict[str, Any], name: str, target: str = "vcenter_query") -> str:
    """The added line: "this is vCenter's partition" only when the page shown is vCenter's log partition page (from vCenter's
    documents, not NSX's) and is not the product's."""
    vcenters = (target == "vcenter_query" and vcenters_partition_page(payload)
                and not _rx_of(name).search(_doc_text(payload)))
    return (_LINE_VCENTER if vcenters else "") + _LINE.format(name=name)


# Chips in all on an answer the line is added to: the gateway's cap for a list it adds to (infrafleet.MAX_CHIPS). The product's
# own are never pushed out; NSX's five plus two made seven (review R772-6).
MAX_CHIPS = 6


def _squeezed(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _with_line(payload: Dict[str, Any], line: str, chips: List[str]) -> Dict[str, Any]:
    out = copy.deepcopy(payload)
    have = [c for c in out.get("next") or [] if isinstance(c, str)] if isinstance(out.get("next"), list) else []
    more = [c for c in chips if c not in have]
    if more:
        out["next"] = have + more
    note = out.get("note")
    block = finished_chips(note)
    if block is not None:
        # The product wrote its chips out as lines the model copies (vCenter's lean server, #236): the line before the
        # list, the chips in it -- `next` alone is not printed there (infraline._into_note, R717-1).
        out["note"] = with_chips(note, block[1] + [c for c in more if c not in block[1]], line if line else "")
    elif isinstance(out.get("reply"), str) and out["reply"].strip():
        # A finished reply: plain.py writes `next` under it.
        out["reply"] = out["reply"].rstrip() + "\n\n" + line
    elif line:
        told = "After everything above, after a blank line, write this line exactly as written: " + line
        out["note"] = f"{note} {told}" if isinstance(note, str) and note.strip() else told
    return out


def added(payload: Any, request: str, target: str, limit: int) -> Optional[Dict[str, Any]]:
    """The documents' answer to a full log partition with the line and chips, or None to leave it as it was."""
    if not enabled() or not isinstance(payload, dict) or payload.get("error") or payload.get("redirect"):
        return None
    who = named(request)
    if who is None:
        return None
    name = who[0]
    line = line_for(payload, name, target)
    if payload.get("target"):
        # A fleet copy's answer (the router set `target`): a chip without the copy's name is the default vCenter's question,
        # and the router names every chip it lets through (R705-14) -- the line only (review R772-4).
        chips: List[str] = []
    else:
        own = OWN_CHIP.get(target)
        if own and _squeezed(own) in _squeezed(request):
            own = None                              # the sentence already asked it (review R772-6)
        chips = [c for c in (own, _OTHER_CHIP.format(name=name)) if c]
        have = len([c for c in payload.get("next") or [] if isinstance(c, str)]) if isinstance(payload.get("next"), list) else 0
        # Room left under MAX_CHIPS: the second chip -- the one the line points at -- is kept first.
        chips = chips[len(chips) - max(0, min(len(chips), MAX_CHIPS - have)):]
    # What is given up for the cap, in order: the chips (the first one first), then the line -- never the product's own answer.
    shapes = [chips] + ([chips[-1:]] if len(chips) > 1 else []) + ([[]] if chips else [])
    for shape in shapes:
        out = _with_line(payload, line, shape)
        if wire_len(out) <= limit:
            return out
    return None


# ------------------------------------------------------------------ the second chip, pressed
_CHIP_SAID = re.compile(r"^\s*(?P<name>.+?)\s*(?:의\s*)?로그\s*파티션\s*정리\s*문서\s*(?:를\s*)?찾아\s*줘\s*[.?!]*\s*$")


def chip_pressed(request: str) -> Optional[Tuple[str, str]]:
    """(name, english) when the sentence is the second chip ("VCF Operations 로그 파티션 정리 문서 찾아줘")."""
    if not enabled():
        return None
    m = _CHIP_SAID.match(request or "")
    if not m:
        return None
    said = m.group("name")
    return next(((name, english) for name, english, rx in OTHERS if rx.fullmatch(said.strip())), None)


def search_question(request: str) -> str:
    who = chip_pressed(request)
    return _SEARCH.format(english=who[1]) if who else request


def is_the_products(payload: Any, name: str) -> bool:
    """Whether the page found is the product's log partition page: it names the product, a log storage word and what
    happened to it, and is not vCenter's /storage partition (KB 313077 came back for "kubelet log disk full")."""
    if not isinstance(payload, dict) or payload.get("source") != "kb" or payload.get("error") or payload.get("redirect"):
        return False
    text = _doc_text(payload)
    return (bool(_rx_of(name).search(text)) and bool(_LOG_STORAGE.search(text)) and bool(_LOG_FILLED.search(text))
            and not (_VCENTER_STORE.search(text) and _VCENTER_NAME.search(text)))


ROUTE = "other product log docs"


def page_name(payload: Any) -> str:
    """How the page set aside is named in the answer: its headline, with the passage's title when it has one ("KB 440685 ·
    Resolution" alone did not say what was set aside, review R772-6)."""
    if not isinstance(payload, dict):
        return ""
    head = re.sub(r"\s+", " ", str(payload.get("headline") or "")).strip()
    data = payload.get("data")
    title = next((str(x.get("title")) for x in data if isinstance(x, dict) and x.get("title")), "") if isinstance(data, list) else ""
    title = re.sub(r"\s+", " ", title).strip()
    return f"{head} — {title}" if title and title not in head else head


def page_head(headline: Any) -> str:
    """A document answer's headline as "document · section": without the continuation mark and without the link vCenter
    folds into it on the wider profiles ("KB 440685 · Cause (이어서) · https://knowledge.broadcom.com/…" -> "KB 440685 ·
    Cause"). 159 runs such a profile: with the link left in, the chip under the held rest read "KB 440685 Cause https://…
    보여줘" (run 48722173226) and a section said by its heading was not found in the headline."""
    text = re.sub(r"\s+", " ", re.sub(r"\(이어서\)", "", str(headline or ""))).strip()
    return " · ".join(part.strip() for part in text.split(" · ") if part.strip() and not re.match(r"https?://", part.strip(), re.I))


def read_of(found: str, last_read: str) -> Tuple[bool, str]:
    """(seen, read) of NotFound for the page `found`, given the headline of the last vCenter document the user was shown:
    (True, "") the same section, (False, that headline) another section of the same document, (False, "") otherwise."""
    found, last_read = page_head(found), page_head(last_read)
    if not found or not last_read or found.split(" · ")[0].strip() != last_read.split(" · ")[0].strip():
        return False, ""
    return (True, "") if found == last_read else (False, last_read)


def before_of(found: str, last_read: str) -> str:
    """NotFound.before: the headline of the document the user was reading when it is another document than `found`."""
    found, last_read = page_head(found), page_head(last_read)
    if not found or not last_read or found.split(" · ")[0].strip() == last_read.split(" · ")[0].strip():
        return ""
    return last_read


# A number set aside right after it ("440685 말고", "440685번은 빼고", "440685 except"): the same words vCenter's _BARE_ARTICLE
# lookahead skips (#1044), so the gateway and vCenter read one sentence the same way.
_SET_ASIDE = (r"(?:번)?\s*(?:은|는|이|가|을|를|도|만)?\s*(?:말고|말구|빼고|빼면|뺀|제외(?:하고|하면|한|하여|해서|해)?|아닌|아니고|아니라|외에|외의|이외"
              r"|except\b|but\s+not\b)")


def without_set_aside(request: str) -> str:
    """The sentence without a document number it sets aside ("440685 말고 나머지 보여줘" -> "나머지 보여줘"): what is left is
    what it asks for. The gate after a chip reads that -- the sentence is a bare "나머지" to vCenter too (#1044 QA P2-1)."""
    # The word may go on ("말고는", "제외하곤", "말고요", "제외시키고"): the lookahead in NotFound.named_in only needs its
    # start, so a leftover "는 나머지" here made asks_for_rest false and both doors stayed shut (#1044 QA r2 P2-1). Its tail
    # is eaten up to a space, but never into "나머지" written right after it ("말고나머지").
    return re.sub(rf"(?<![\w.\-])(?:kb\s*-?\s*)?\d{{3,}}{_SET_ASIDE}(?:(?!나머지)[가-힣])*", " ", request or "",
                  flags=re.I).strip()


class NotFound:
    """The last answer the user got was the second chip's "찾지 못했습니다" (handover.Turn.not_found). `headline` is the page
    the search found and the gateway did not show, "" when it found none.

    Right after that answer a "나머지" continues nothing and a "해결 방법" follows nothing up, of whichever tool it is asked
    (admin decisions of 12-10 and 12-11, G-61 (나)); the record is what lets the gateway say so in its own words and offer
    the way on. It ends with the next answer of anything else -- the gateway's own "nothing to continue" / "no remedy"
    about it does not count, so the rest stays held as often as it is asked, and `again` words those "앞서 …".
    What the user is shown after it is not this record's business: the product reads its memory from what the user was
    last shown (the ledger's follow), so the page the search made vCenter open is not continued or followed up.

    What the user had read before the chip decides the chip offered (QA of #1026, P1):
      * `seen`   -- the very section the search found ("KB 440685 · Resolution" read, found again): "<문서> 나머지 보여줘".
      * `read`   -- another section of that document ("KB 440685 · Cause" read): that section, "KB 440685 Cause 보여줘" --
        or, said by its heading, the section the search found ("KB 440685 Resolution 보여줘", names_section).
      * `before` -- another document ("VCF 9.1 문서 p.529 · VCF Operations"): the way back first, "<읽던 문서> 나머지 보여줘",
        then the page found; a sentence that names that document is not held.
      * none     -- a page never shown: "<문서> 보여줘".
    `ended`: the document the user was reading had been read to its end (vCenter's last page says `more: "no"`). Its rest
    is "문서의 끝입니다", so the chip back to it opens it again instead: "<읽던 문서> 보여줘" (QA of #1032, P3)."""

    __slots__ = ("name", "headline", "seen", "read", "before", "ended", "again", "own")

    def __init__(self, name: str, headline: str, seen: bool = False, read: str = "", before: str = "",
                 ended: bool = False) -> None:
        self.name, self.headline, self.seen, self.read, self.before = name, headline, seen, read, before
        self.ended = bool(ended)
        self.again, self.own = False, False

    def rest_held(self, request: str = "", detail: bool = False) -> Dict[str, Any]:
        """The answer in place of the rest (or, `detail`, of "더 자세히 알려줘") held right after this one."""
        return nothing_to_continue(self, request, detail=detail)

    def solution_held(self) -> Optional[Dict[str, Any]]:
        """The answer in place of a remedy right after this one; None when the remedy is not held (no page was found)."""
        return no_solution(self) if self.headline else None

    def doc(self) -> str:
        return self.headline.split(" · ")[0].strip()

    def names_before(self, request: str) -> bool:
        """Whether the sentence names the document read before the chip by its number ("VCF 9.1 문서 p.529 나머지 보여줘")."""
        nums = re.findall(r"\d{3,}", self.before.split(" · ")[0])
        return any(re.search(rf"(?<!\d){n}(?!\d)(?!{_SET_ASIDE})", request or "", re.I) for n in nums)

    def named_in(self, request: str) -> bool:
        """Whether the sentence names the document the search found by its number ("KB 440685 나머지 보여줘", "440685
        나머지"): the user chose it -- it is vCenter's to answer (review R772r2-2). A number the sentence sets aside
        ("440685 말고 나머지") does not name it: vCenter reads that sentence as a bare "나머지" since #1044, so letting it
        through continued the list from before the chip (#1044 QA P2-1)."""
        nums = re.findall(r"\d{3,}", self.doc())
        return any(re.search(rf"(?<!\d){n}(?!\d)(?!{_SET_ASIDE})", request or "", re.I) for n in nums)

    def chosen_in(self, request: str, doc_from_ledger: bool) -> bool:
        """Whether a rest that names the document the search found is vCenter's to answer. It is where vCenter reads its
        document from the ledger -- that is the section the user read. Where it does not (the follow off, or without the
        group "doc"), vCenter holds the section the search found: a user who read another section of the document would be
        handed the second part of one they were shown nothing of (QA of #1026, P1), so that rest stays held unless the
        sentence says the section they read, which vCenter opens."""
        if not self.named_in(request):
            return False
        return doc_from_ledger or not self.read or bool(names_section(request, self.read))


def no_solution(page: "NotFound") -> Dict[str, Any]:
    """"해결 방법" right after "찾지 못했습니다": no remedy to follow up -- the answer before found nothing."""
    lead = ("직전 답은 {n} 의 로그 파티션 정리 문서를 찾지 못했다는 답이라" if not page.again
            else "앞서 {n} 의 로그 파티션 정리 문서를 찾지 못했다는 답에는").format(n=page.name)
    text = f"{lead} 이어 볼 해결 방법이 없습니다. vCenter 어플라이언스의 로그 파티션이면 아래 질문으로 물어보세요."
    return {"status": "ok", "ok": True, "reply": text, "next": [OWN_CHIP["vcenter_query"]],
            "note": "Print `reply` as is. Do not call another tool for a remedy of that answer.",
            "used": {"route": ROUTE, "returned": "nothing to follow up", "source": "gateway-log-disk-other"}}


def not_found(request: str, asked: str, returned: str, headline: str = "") -> Dict[str, Any]:
    name, english = chip_pressed(request) or (request, request)
    seen = re.sub(r"\s+", " ", headline or "").strip()
    shown = (f" 검색에 걸린 문서({seen[:120]})는 {name} 의 로그 파티션 문서가 아니어서 보여 드리지 않았습니다."
             if seen else "")
    return {"status": "ok", "ok": True,
            "reply": (f"적재된 문서에서 {name} 의 로그 파티션 정리 문서를 찾지 못했습니다.{shown} "
                      f"확인할 곳(Where to check): Broadcom Knowledge Base(knowledge.broadcom.com)에서 "
                      f"\"{english} log disk full\"."),
            "note": "Print `reply` as is. This is the answer: do not call another tool with this sentence -- the page the "
                    "search found is not this product's log partition page, and the vCenter appliance's is not either.",
            "used": {"route": ROUTE, "asked": asked, "returned": returned, "source": "gateway-log-disk-other"}}


def unread(request: str, asked: str, kind: str) -> Dict[str, Any]:
    name = (chip_pressed(request) or (request, ""))[0]
    kind = re.sub(r"[^\w.-]+", "_", kind or "")[:40] or "unknown"
    return {"error": "query_failed", "detail": f"{asked}: {kind}",
            "suggested_reply": (f"문서 도구({asked}) 호출이 실패해 {name} 의 로그 파티션 문서를 확인하지 못했습니다"
                                f"(실패: {kind}). 문서가 없다는 뜻은 아닙니다."),
            "note": "Reply with `suggested_reply` only.",
            "used": {"route": ROUTE, "asked": asked, "returned": f"failed: {kind}", "source": "gateway-log-disk-other"}}


def names_section(request: str, headline: str) -> str:
    """The section of `headline` ("KB 440685 · Resolution" -> "Resolution") when the sentence says it, else ""."""
    section = page_head(headline).split(" · ", 1)[1].strip() if " · " in page_head(headline) else ""
    parts = {section} | {part.strip() for part in section.split("/") if len(part.strip()) > 2}
    said = section and any(re.search(rf"(?<![A-Za-z]){re.escape(part)}(?![A-Za-z])", request or "", re.I) for part in parts if part)
    return section if said else ""


def nothing_to_continue(page: "NotFound", request: str = "", detail: bool = False) -> Dict[str, Any]:
    """"나머지 보여줘" right after "찾지 못했습니다" (asked of any tool, and of vCenter in the words it reads as a rest): nothing
    is continued -- the page the search found was not shown, and what came before the chip is not what was last answered.
    `detail`: the sentence was "더 자세히 알려줘" (asks_only_for_detail) -- the same answer, said for that sentence."""
    seen = re.sub(r"\s+", " ", page.headline or "").strip()[:80]
    shown = f"검색에 걸린 문서({seen})는 {page.name} 의 것이 아니어서 보여 드리지 않았습니다" if seen else ""
    none, rest = (("더 자세히 볼 내용이 없습니다", "더 자세한 내용") if detail else ("이어서 보여줄 내용이 없습니다", "나머지"))
    if not page.again:
        text = (f"{none} — 직전 답은 {page.name} 의 로그 파티션 정리 문서를 찾지 못했다는 답이었"
                + (f"고, {shown}." if shown else "습니다."))
    elif seen and (page.seen or page.read):
        # The user's own document: its rest is not refused for good, the chip below goes on with what they read.
        text = f"{none} — 앞서 {page.name} 의 로그 파티션 정리 문서를 찾을 때 {shown}."
    else:
        # Asked again after the answer that held it: "직전 답" is that answer now (review R772r2-4).
        text = (f"{none} — 앞서 {page.name} 의 로그 파티션 정리 문서를 찾을 때 "
                + (f"검색에 걸린 문서({seen})는 {page.name} 의 것이 아니어서 보여 드리지 않았고, 그 {rest}도 보여 드리지 않습니다."
                   if seen else "보여 드린 문서가 없습니다."))
    out = {"status": "ok", "ok": True, "reply": text,
           "note": "Print `reply` as is. Do not call another tool for " + ("more of that page." if detail else "the rest of that page."),
           "used": {"route": ROUTE, "returned": "nothing to detail" if detail else "nothing to continue",
                    "source": "gateway-log-disk-other"}}
    asked = names_section(request, page.headline) if page.read else ""
    if asked:
        # The user said which section -- the one the search found: that section from its top, not the one they read before
        # ("KB 440685 Resolution 나머지" was offered "KB 440685 Cause 보여줘", QA of #1026 P3).
        out["next"] = [f"{page.doc()} {asked} 보여줘"]
    elif page.read:
        # The section the user read, opened again: what vCenter holds now is the section that was not shown.
        out["next"] = [f"{page.read.replace(' · ', ' ')} 보여줘"]
    elif page.doc():
        # The page itself, if the user wants it: asked by its number it is theirs (NotFound.named_in). The very section the
        # user read is asked for its rest, which is what they would go on with -- unless they had read it to its end.
        out["next"] = [f"{page.doc()} {'나머지 ' if page.seen and not page.ended else ''}보여줘"]
    if page.before:
        # The document they were reading, first: the way back while the rest stays held. Read to its end, its rest is
        # "문서의 끝입니다" -- the chip opens it again (QA of #1032, P3).
        out["next"] = ([f"{page.before.split(' · ')[0].strip()} {'' if page.ended else '나머지 '}보여줘"]
                       + (out.get("next") or []))
    return out


# "더 자세히 알려줘" and nothing else: a sentence that only asks for more of the answer before it. An allow-list -- a lead
# word, a word that only points at that answer ("그거", "방금 거", "그 내용"), the words for "in detail", a noun for what is
# detailed, the asking verb and its ending -- so that a sentence with a subject of its own ("VM 상세 정보 알려줘", "esx08
# 자세히 알려줘", "그 문서 자세히 알려줘", "자세히 말고 요약만") is not read so and goes where it went. "더 설명해줘" is read so
# too; "더 알려줘" and "더 보여줘" are the rest's (asks_for_rest) and held before this is looked at.
_DETAIL_LEAD = r"(?:(?:네|예|응|음|그럼|그래서|자|좋아)[,\s]*)?"
_DETAIL_POINT = (r"(?:(?:그거|그것|이거|이것|방금\s*(?:거|것|그거)|(?:그|위|방금)\s*내용)(?:을|를|은|는|도)?\s*"
                 r"|(?:그건|이건)\s*)?")
_DETAIL_ASK_END = (r"(?:줘|줘요|주세요|줄래|줄래요|주실래요|주시겠어요|주십시오|줄\s*수\s*있(?:어|어요|나요|니|을까|을까요)"
                   r"|주실\s*수\s*있(?:나요|어요|을까요)|봐|봐요)")
_DETAIL_PLEASE = r"부탁(?:해|해요|해줘|해줘요|드려요|드립니다|합니다)?"
_BARE_DETAIL = re.compile(
    rf"^\s*{_DETAIL_LEAD}{_DETAIL_POINT}"
    r"(?:(?:좀|조금|더)\s*)*"
    r"(?:(?:자세히|자세하게|상세히|상세하게|구체적으로|디테일하게)요?"
    r"|(?:자세한|상세한|구체적인|상세|전체)\s*(?:내용|설명|절차|과정|정보)(?:을|를|도|은|는)?)"
    r"(?:\s*(?:좀|더))?"
    rf"(?:\s*(?:(?:알려|설명해|보여|말해|얘기해|풀어)\s*{_DETAIL_ASK_END}?|설명(?:\s*{_DETAIL_PLEASE})?|{_DETAIL_PLEASE}))?"
    r"\s*[.!?~]*\s*$"
    # "more" and a verb that explains, no word for "in detail": "좀 더 설명해줘", "더 얘기해 주세요".
    rf"|^\s*{_DETAIL_LEAD}{_DETAIL_POINT}(?:(?:좀|조금)\s*)?더\s*"
    rf"(?:(?:설명해|말해|얘기해|풀어)\s*{_DETAIL_ASK_END}?|설명\s*{_DETAIL_PLEASE})\s*[.!?~]*\s*$"
    r"|^\s*(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?(?:(?:tell|show|give)\s+me\s+|explain\s+(?:(?:it|that|this)\s+)?)?"
    r"(?:(?:in\s+)?more\s+details?|in\s+(?:more\s+)?detail|go\s+into\s+(?:more\s+)?details?|details?(?=\s*,?\s*please)"
    r"|elaborate(?:\s+on\s+(?:it|that|this))?)"
    r"(?:\s*,?\s*please)?\s*[.!?]*\s*$"
    r"|^\s*(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?tell\s+me\s+more(?:\s+about\s+(?:it|that|this))?"
    r"(?:\s*,?\s*please)?\s*[.!?]*\s*$", re.I)


def asks_only_for_detail(request: str) -> bool:
    """Whether the sentence is a bare "더 자세히 알려줘": more of the answer before it, no subject of its own."""
    return bool(_BARE_DETAIL.match(request or ""))
