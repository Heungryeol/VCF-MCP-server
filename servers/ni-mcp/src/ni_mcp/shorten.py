"""The table of problems, short enough to be read and copied.

159 (12-24): 104 open problems were 20 rows of "NSXTLogicalPortOperationalStatusDownEvent | 12475:801:8000000000000005858", alike but for
nineteen digits, and in the chat the question ended without an answer each time while short tables came through. So the codes that are
known are put in words (the code itself once, under the table), an id without a name is its kind and its last four digits, and rows
that are one thing said many times are one row with their number.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

LIST_ROWS = 15
_ALIKE = 3                                                 # two rows are still read faster as two
_NAMED = 3                                                 # of the objects of one row
_WIDE = 90

EVENT_WORDS = (
    (re.compile(r"LogicalPortOperationalStatusDown"), "논리 포트 운영 상태 다운"), (re.compile(r"LogicalPortAdminStatusDown"), "논리 포트 관리 상태 다운"),
    (re.compile(r"LogicalPort\w*StatusDown"), "논리 포트 다운"), (re.compile(r"TransportNode\w*StatusDown"), "전송 노드 다운"), (re.compile(r"^NSXTSystemEvent$"), "NSX 시스템 이벤트"),
    (re.compile(r"BGPNeighbor\w*Down"), "BGP 이웃 다운"), (re.compile(r"MTUMismatch"), "MTU 불일치"), (re.compile(r"Certificate\w*Expired"), "인증서 만료"))
_KINDS = {"virtualmachine": "VM", "host": "호스트", "cluster": "클러스터", "logicalport": "논리 포트", "nsxtlogicalport": "논리 포트", "logicalswitch": "세그먼트", "nsxtlogicalswitch": "세그먼트",
          "logicalrouter": "논리 라우터", "nsxtlogicalrouter": "논리 라우터", "nsxtmanager": "NSX Manager", "nsxttransportnode": "전송 노드", "nsxtedgenode": "엣지 노드"}
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_ID = re.compile(rf"\d+:\d+:-?\d+|{_UUID}", re.I)


def object_name(name: str) -> str:
    """NSX names a VM's port "web-01/web-01.vmx@<uuid>", on 159 also without the first part: the VM is what an operator knows it by, and
    asks about. Only there: the id behind any other name ("seg-<uuid>") is what tells five segments apart."""
    m = re.match(rf"^(?:(?P<folder>[^/]+)/)?(?P<file>[^/]+)\.vmx(?:@{_UUID})?$", name, re.I)
    return (m.group("folder") or m.group("file")) if m else name


def event_in_words(code: str) -> str:
    """Words for the event codes that are common; one that is not known stays the code."""
    return next((words for rx, words in EVENT_WORDS if rx.search(code)), code) if re.fullmatch(r"\w+", code) else code


def unnamed(objects: str) -> bool:
    return any(_ID.fullmatch(o.strip()) for o in objects.split(","))


def _objects(rows: List[Dict[str, Any]]) -> str:
    seen: Dict[str, str] = {}
    for r in rows:
        for o in (x.strip() for x in r["object"].split(",")):
            kind = str((r.get("kinds") or {}).get(o) or "")
            seen.setdefault(o, (_KINDS.get(kind.lower(), kind) or "대상") if _ID.fullmatch(o) else "")
    out, last = [], None
    for o, kind in list(seen.items())[:_NAMED]:
        # A name is shown whole, for the next question to say it: when long, fewer of them.
        if out and not kind and len(", ".join(out)) + len(o) > _WIDE:
            break
        # "논리 포트 …5858, …0303": the kind once.
        out.append(o if not kind else (f"{kind} " if kind != last else "") + f"…{o[-4:]}")
        last = kind
    more = len(seen) - len(out)
    return ", ".join(out) + (f" 외 {more}" if more > 0 else "")


def _times(rows: List[Dict[str, Any]]) -> str:
    known = sorted((r for r in rows if r.get("epoch")), key=lambda r: r["epoch"])
    if not known or known[0]["time"] == known[-1]["time"]:
        return rows[0]["time"]
    first, last = known[0]["time"], known[-1]["time"]
    if known[-1]["epoch"] - known[0]["epoch"] >= 365 * 86400 and all(r.get("year") for r in (known[0], known[-1])):
        return f"{known[0]['year']}-{first.rsplit(' ', 1)[0]}~{known[-1]['year']}-{last}"
    day, clock, *_zone = first.split(" ")
    return f"{clock if last.startswith(day + ' ') else day + ' ' + clock}~{last}"


def table_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows as shown, in their order: alike by object (one thing that keeps happening), then by time (one thing on many objects)."""
    def merged(items: List[List[Dict[str, Any]]], key: Any) -> List[List[Dict[str, Any]]]:
        groups: Dict[Any, List[List[Dict[str, Any]]]] = {}
        for item in items:
            groups.setdefault(key(item), []).append(item)
        done, out = set(), []
        for item in items:
            k = key(item)
            if len(groups[k]) < _ALIKE:
                out.append(item)
            elif k not in done:
                done.add(k)
                out.append([r for one in groups[k] for r in one])
        return out
    def same(r: Dict[str, Any]) -> Any:
        return r["name"], r["severity"], r["status"]
    items = merged([[r] for r in rows], lambda g: (*same(g[0]), g[0]["object"]) if g[0]["object"] != "-" else id(g))
    items = merged(items, lambda g: (*same(g[0]), _times(g)))
    return [dict(g[0], time=_times(g), object=_objects(g), code=g[0]["name"], count=len(g),
                 name=event_in_words(g[0]["name"]) + (f" — {len(g)}건" if len(g) > 1 else "")) for g in items]


def codes(rows: List[Dict[str, Any]]) -> str:
    """The codes behind the words in the table, once each."""
    said: Dict[str, List[str]] = {}
    for r in rows:
        words = event_in_words(r["code"])
        if words != r["code"] and r["code"] not in said.setdefault(words, []):
            said[words].append(r["code"])
    return "문제 코드: " + ", ".join(f"{words} = {'·'.join(codes)}" for words, codes in said.items()) if said else ""
