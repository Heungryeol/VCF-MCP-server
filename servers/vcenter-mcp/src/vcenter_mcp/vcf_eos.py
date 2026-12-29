"""The end of support of VMware Cloud Foundation: "VCF 9 지원 종료일".

It opened whichever page had the words (KB 428874, "VCF SDKs, APIs, and CLIs"), or said that no notice is loaded. Two sources are held:
5.2.x, and NSX 4.x and Aria 8.18.x beside it, is Broadcom's KB 456708; of 9.x as a whole Broadcom's VCF blog of 2025-07-16 (BLOG) gives an ESTIMATE, and no document of the
archive gives a date (searched 2026-12-24). An operator who reads that estimate as "fine until 2031" is wrong: a minor release is
supported for about 27 months, the last one for 45. So the first line says both that it is an estimate and that 9.0 and 9.1 end before
it, and a question about a minor release is never answered with it. ESXi 9.0's and 9.1's days (kb.VSPHERE_LIFECYCLE) are given as ESXi's:
the sources differ on VCF 9.0's own. No other release has a date here, and none is made up.

An allow-list (docs/KOREAN-PHRASING-CHECKLIST.md): VCF, a release, the words of an end of support and of asking, nothing else. "VCF 9 NSX
지원 종료일", "VCF Operations 9 지원 종료일" and "VCF 9 와 ESXi 9 …" keep the answer they had.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import suggest
from .kb import VSPHERE_EOS_ALL, VSPHERE_EOS_ALL_EN, VSPHERE_LIFECYCLE

NINE_ESTIMATE = "2031-06-17"
FIVE_TWO = "2027-10-11"                                   # KB 456708's one day for its 2027 rows
KB_TABLE = "Broadcom KB 456708(2026-10-15 갱신)"
BLOG = ("Broadcom VCF 블로그 2025-07-16 \"VMware Cloud Foundation 9 Ushers In New Support Model and Release Cadence\" "
        "https://blogs.vmware.com/cloud-foundation/2025/07/16/vmware-cloud-foundation-9-ushers-in-new-support-model-and-release-cadence/")
_VCF = re.compile(r"(?<![a-z])(?:vmware\s+)?(?:vcf|cloud\s+foundation)(?!\s*(?:operations|automation|ops|installer|fleet|identity|usage))(?![a-z])", re.I)
_RELEASE = re.compile(r"(?<![\d.a-z])v?(\d{1,2})(?:\.(\d{1,2}|x))?(?:\.(?:\d{1,2}|x))*(?!\s*(?:년|월|일|대|개|건|시))(?![\d.])", re.I)
_END = re.compile(r"(?:일반\s*)?지원\s*(?:이|은|을|의)?\s*(?:종료|만료|끝나는|끝나|끝)(?:\s*(?:일자|날짜|시점|일정|일|날|공지|기한))*|지원\s*(?:기간|기한)|언제까지\s*지원(?:돼|되|됩|해|하)?\S{0,4}|언제까지\s*(?:써도|사용해도|쓸\s*수|사용할\s*수|쓰면|사용하면)\s*(?:돼|되나|되나요|되는지|됩니까|될까요?|있어|있나요?|있는지|있습니까)(?:요)?|일반\s*지원|수명\s*(?:종료|주기)(?:\s*일)?|서포트\s*(?:종료|만료|기간)일?"
                  r"|(?<![a-z])(?:eos|eogs|eol)(?![a-z])|end[\s-]+of[\s-]+(?:general[\s-]+)?(?:support|service|life)(?:\s+date)?|support\s+(?:ends?|end\s+date|lifecycle)|(?<=\s)support\s+end", re.I)
_ASKING = re.compile(r"(?:언제|언제야|언제까지|언제까지야|언제인지|언제지|언제예요|언제인가요|날짜|일자|일정|알려|알려줘|알려주세요|보여|보여줘|보여주세요|확인|확인해줘|말해줘|줘|주세요|좀|뭐야|야|이야|인가요|인지|이지|지|요|까지|까지야|있어|비교|비교해줘"
                     r"|버전|버전별|릴리스|전체|모든|제품|은|는|이|가|을|를|의|도|과|와|이랑|랑|및|그리고|돼|되나|되나요|되는지|됩니까|해"
                     r"|when|does|is|the|what|of|for|date|dates|show|me|tell|and|all|every|versions?|releases?|please|until|supported|it|end|ends)", re.I)


def _read(request: str, product: "re.Pattern[str]") -> Optional[List[str]]:
    text = request or ""
    if len(text) > 120 or not product.search(text) or not _END.search(text):
        return None
    rest = _END.sub(" ", product.sub(" ", text))
    said = [f"{m.group(1)}.{m.group(2).lower()}" if m.group(2) else m.group(1) for m in _RELEASE.finditer(rest)]
    words = re.findall(r"[가-힣]+|[a-z]+|[^\s가-힣a-z?!.,~'\"()/·]", _RELEASE.sub(" ", rest), re.I)
    if not all(_ASKING.fullmatch(w) for w in words) or any(int(r.split(".")[0]) not in range(2, 10) for r in said):
        return None
    return list(dict.fromkeys(said))


def releases(request: str) -> Optional[List[str]]:
    """The releases a sentence asks VCF's end of support of ("9", "5.2"), [] when it names none, None when it is no such sentence."""
    return _read(request, _VCF)


# The other products of KB 456708's table this server is asked of, 2027-10-11 there: (what it is called, the row's release, the words). Any
# other release of them has no source here and keeps the answer it had.
_ALSO_THERE = (
    ("VMware Aria Operations for Logs", "8.18.x", r"(?:vmware\s+)?aria\s+operations\s+for\s+logs|vrealize\s+log\s+insight|(?<![a-z])vrli"),
    ("VMware Aria Automation", "8.18.x", r"(?:vmware\s+)?aria\s+automation|vrealize\s+automation|(?<![a-z])vra"),
    ("VMware Aria Operations", "8.18.x", r"(?:vmware\s+)?aria\s+operations(?!\s+for)|vrealize\s+operations|(?<![a-z])vrops"),
    ("VMware Aria Operations·Aria Automation·Aria Operations for Logs", "8.18.x", r"(?:vmware\s+)?aria(?:\s+suite)?(?!\s+(?:operations|automation|suite))"),
    ("VMware NSX", "4.x", r"(?:vmware\s+)?(?<![a-z])nsx(?!-?[tv])"),
)


def _same_table(request: str, korean: bool) -> List[str]:
    """The lines for "NSX 4.2 지원 종료일", "Aria Operations 8.18 EOS"; [] for a release that is no row of the KB."""
    for label, row, words in _ALSO_THERE:
        asked = _read(request, re.compile(rf"(?:{words})(?![a-z-])", re.I))
        if asked is None:
            continue
        major, minor = row.split(".")[:2]
        if not all(r.partition(".")[0] == major and (minor == "x" or r.partition(".")[2] in ("", "x", minor)) for r in asked):
            return []                                      # "NSX 3.2 와 4.2": half of it has no source
        others = not asked or minor != "x" and any(r.partition(".")[2] in ("", "x") for r in asked)
        if korean:
            return [f"{label} {row} 의 지원 종료(End of Service)는 {FIVE_TWO} 입니다. 출처: {KB_TABLE}."] + (["다른 릴리스의 날짜는 그 표에 없어 적지 않았습니다."] if others else [])
        return [f"{label.replace('·', ', ')} {row} reaches End of Service on {FIVE_TWO}. Source: Broadcom KB 456708 (updated 2026-10-15)."] + (
            ["That table has no other release of it."] if others else [])
    return []


def asks(request: str) -> bool:
    """Whether `answer` has one. The gateway sends such a sentence here from any tool (backends.vcenter_dates_the_end)."""
    return answer(request) is not None


def _esxi() -> Dict[str, str]:
    """{"9.0": ESXi's own day, "9.1": …} off the vSphere table, whose 9.0 cell has vCenter's day beside it."""
    out = {}
    for release, _ga, eogs, _eotg, _ids in VSPHERE_LIFECYCLE:
        found = re.search(r"ESXi\s+(\d{4}-\d\d-\d\d)|^(\d{4}-\d\d-\d\d)$", eogs)
        if release.startswith("9.") and found:
            out[release] = found.group(1) or found.group(2)
    return out


def _the_major(korean: bool) -> List[str]:
    of = ", ".join(f"ESXi {r}{' 의 날짜' if korean else ''} {day}" for r, day in sorted(_esxi().items()))
    if korean:
        return [f"VCF 9.x 전체의 지원 종료(End of Service)는 {NINE_ESTIMATE} 로 예상됩니다(확정일이 아닌 예상). 지금 쓰는 마이너 버전(9.0·9.1)의 지원은 그보다 먼저 끝납니다.",
                "마이너 버전의 지원은 처음 것들이 약 27개월, 마지막 마이너가 45개월입니다.",
                f"참고: {of} — ESXi 의 날짜이고 VCF 9.0·9.1 자체의 날짜가 아닙니다.", f"출처: {BLOG}"]
    return [f"VCF 9.x as a whole is estimated to reach End of Service on {NINE_ESTIMATE} (an estimate, not a set date). The minor releases in use, 9.0 and 9.1, end before that.",
            "A minor release is supported for about 27 months at first, the last one for 45.",
            f"For reference: {of} -- ESXi's own days, not VCF 9.0's or 9.1's.", f"Source: {BLOG.replace('블로그', 'blog')}"]


def _a_minor(release: str, korean: bool) -> List[str]:
    minor = ".".join(release.split(".")[:2])
    day = _esxi().get(minor, "")
    if korean:
        return [f"VCF {minor} 자체의 지원 종료일은 확인된 근거가 없어 답하지 않습니다." + (f" ESXi {minor} 의 날짜는 {day} 입니다." if day else ""),
                "VCF 9.x 전체의 예상 종료일은 이보다 뒤이므로 이 버전의 날짜로 쓰지 마세요. Broadcom 제품 수명 주기 페이지에서 확인하세요."]
    return [f"No confirmed source held here gives VCF {minor}'s own end of support." + (f" ESXi {minor}'s day is {day}." if day else ""),
            "The estimate for VCF 9.x as a whole is later and is not this release's. See Broadcom's Product Lifecycle page."]


def answer(request: str) -> Optional[Dict[str, Any]]:
    asked = releases(request)
    korean = suggest.wants_korean(request)
    lines: List[str] = [] if asked is not None else _same_table(request, korean)
    if asked is None:
        return _said(lines, "kb-456708", korean) if lines else None
    unknown: List[str] = []
    done = set()
    for release in asked or ["9", "5"]:
        major, _, minor = release.partition(".")
        whole = minor in ("", "x")
        kind = "9.x" if major == "9" and whole else f"9.{minor}" if major == "9" else "5.2.x" if major == "5" and (whole or minor == "2") else ""
        if not kind:
            unknown.append(release)
        elif kind not in done:
            done.add(kind)
            if kind == "9.x":
                lines += _the_major(korean)
            elif major == "9":
                lines += _a_minor(release, korean)
            else:
                lines.append(f"VCF 5.2.x 의 지원 종료(End of Service)는 {FIVE_TWO} 입니다. 출처: {KB_TABLE}." if korean else
                             f"VCF 5.2.x reaches End of Service on {FIVE_TWO}. Source: Broadcom KB 456708 (updated 2026-10-15).")
                if whole:
                    lines.append("5.0·5.1 의 날짜는 근거 문서를 찾지 못해 적지 않았습니다." if korean else "No document held here dates 5.0 or 5.1.")
    if unknown:
        names = ", ".join(f"VCF {r}" for r in unknown)
        lines.append(f"{names} 의 지원 종료일은 근거 문서가 없어 답하지 않습니다. Broadcom 제품 수명 주기 페이지에서 확인하세요." if korean else
                     f"No document held here gives the end of support of {names}. See Broadcom's Product Lifecycle page.")
    return _said(lines, ",".join(sorted(done)) or "-", korean)


def _said(lines: List[str], rows: str, korean: bool) -> Dict[str, Any]:
    reply = "\n".join(lines)
    return {"status": 200, "ok": True, "source": "kb", "headline": lines[0], "reply": reply, "data": [],
            "note": "Print `reply` verbatim: say `예상`/estimate where it does, every date with whose it is, no other date from memory.",
            "used": {"source": "knowledge-base", "matched_by": "vcf-eos", "rows": rows},
            "next": [VSPHERE_EOS_ALL if korean else VSPHERE_EOS_ALL_EN]}
