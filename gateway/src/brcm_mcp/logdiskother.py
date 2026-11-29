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
  the answer to follow up: until vCenter answers something else, its rest ("… (이어서)") and a bare "해결 방법" are the
  gateway's "nothing to continue / follow up" (handover.Turn.discarded_page, review R772-2·3).
- A fleet copy's answer gets the line and no chip (R705-14, review R772-4); the chips stop at MAX_CHIPS in all, and the
  first is left out when the sentence already asked it (review R772-6).

A wrong judgement ("vCenter /storage/log 정리 방법 (vrops 수집 끊김)") costs one line and two chips. Over the answering
product's cap the chips go first, then the line; the product's answer is never cut. BRCM_LOG_DISK_OTHER=off is main.
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any, Dict, List, Optional, Tuple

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
    return os.getenv("BRCM_LOG_DISK_OTHER", "on").strip().lower() not in ("off", "0", "false", "no")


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


def continues(payload: Any, headline: str) -> bool:
    """Whether `payload` is vCenter's rest of the page `headline` names ("KB 440685 · Resolution (이어서)", "VCF 9.1 문서 p.529
    (이어서)"): the same document's head before " · " and the product's continuation mark."""
    if not isinstance(payload, dict) or not headline:
        return False
    head = str(payload.get("headline") or "")
    doc = headline.split(" · ")[0].strip()
    return bool(doc) and head.startswith(doc) and "(이어서)" in head


class SetAside:
    """The page the second chip's search found and the gateway did not show (handover.Turn.discarded_page).

    vCenter keeps it as the document to continue and as the answer a "해결 방법" follows up. `asked`: vCenter was asked
    something else since, so its follow-up memory is that question's (the "해결 방법" door is closed, review R772r2-1);
    the record itself goes when vCenter answers anything else (handover._discarded_page_kept). `since` counts the user's
    answers after it: "직전 답은 …" is said only while it is 0 (R772r2-4)."""

    __slots__ = ("name", "headline", "since", "asked")

    def __init__(self, name: str, headline: str) -> None:
        self.name, self.headline, self.since, self.asked = name, headline, 0, False

    def doc(self) -> str:
        return self.headline.split(" · ")[0].strip()

    def named_in(self, request: str) -> bool:
        """Whether the sentence names this document by its number ("KB 440685 나머지 보여줘", "440685 나머지"): the user chose
        it -- what they get is what they asked for (review R772r2-2)."""
        nums = re.findall(r"\d{3,}", self.doc())
        return any(re.search(rf"(?<!\d){n}(?!\d)", request or "") for n in nums)


def no_solution(page: "SetAside") -> Dict[str, Any]:
    """"해결 방법" after "찾지 못했습니다" (and nothing else since): no remedy to follow up -- vCenter's memory of that answer is
    the page that was not shown."""
    lead = ("직전 답은 {n} 의 로그 파티션 정리 문서를 찾지 못했다는 답이라" if page.since == 0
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


def nothing_to_continue(page: "SetAside") -> Dict[str, Any]:
    """The rest of the page set aside, which vCenter gave on "나머지 보여줘", "VM 나머지 보여줘", "다음 페이지" … after
    "찾지 못했습니다" (handover._discarded_page_kept): that page was not shown, so neither is its rest."""
    seen = re.sub(r"\s+", " ", page.headline or "").strip()[:80]
    shown = f"검색에 걸린 문서({seen})는 {page.name} 의 것이 아니어서 보여 드리지 않았습니다" if seen else ""
    if page.since == 0:
        text = (f"이어서 보여줄 내용이 없습니다 — 직전 답은 {page.name} 의 로그 파티션 정리 문서를 찾지 못했다는 답이었고"
                + (f", {shown}." if shown else "."))
    else:
        # Other answers came between (Operations, Logs): "직전 답" would be one of them (review R772r2-4).
        text = (f"이어서 보여줄 내용이 없습니다 — 앞서 {page.name} 의 로그 파티션 정리 문서를 찾을 때 "
                + (f"검색에 걸린 문서({seen})는 {page.name} 의 것이 아니어서 보여 드리지 않았고, 그 나머지도 보여 드리지 않습니다."
                   if seen else "보여 드린 문서가 없습니다."))
    out = {"status": "ok", "ok": True, "reply": text,
           "note": "Print `reply` as is. Do not call another tool for the rest of that page.",
           "used": {"route": ROUTE, "returned": "nothing to continue", "source": "gateway-log-disk-other"}}
    if page.doc():
        # The page itself, if the user wants it: asked by its number it is theirs (SetAside.named_in).
        out["next"] = [f"{page.doc()} 보여줘"]
    return out
