"""A registered infrastructure's name with one letter wrong: read as the registered name, and said so.

159, 2026-11-21: the user typed "ks-sddc9-mgr.rainbow.lab 주요 이슈 정리해줘" and the model called ops_query with
"ks-sddd9-mgr.rainbow.lab 주요 이슈 정리해줘" (name the same). The gateway knows infrastructures by their exact names, so
the summary of that infrastructure became Operations' "'ks-sddd9-mgr…' 이름의 객체 0개 — 전체 알림 34건". The name is a
string of letters with no meaning to a small model, which copies it as a person copies a serial number (#768 G-58).

11-21 the gateway asked back instead ("틀린 인프라 이름이 나오면 다시 물어봐"). 159, 11-23 (#790, run 45122862943): the
model misspelt the name again when it copied the chip sentence ("ks-sddg9", "ks-sdd09"), and on the question it got back
it printed that chip sentence as its answer -- the screen showed nothing but a question. So where the question would be
asked, the sentence is asked with the registered name in its place and the answer's first line says how it was read (the
admin's decision, 11-23 15:29 "한글자 틀린 인프라 권고대로 진행"). BRCM_INFRA_TYPO_ASK=on asks back as before.

The set of sentences read this way is exactly the set that was asked back -- the boundary two reviews drew:
- one edit away (a letter changed, dropped, added, or two neighbours swapped) from exactly one registered infrastructure;
- an edit of digits alone is another machine, not a slip: "ks-vcs8" beside a registered "ks-vcs7" is left alone;
- a name the gateway knows as anything else (a vCenter, a fleet domain) is that thing, and a word one edit from two
  known names is nobody's;
- the caller (handover) asks only for a sentence that would pick that infrastructure by name once corrected and picks
  nothing as it stands, and not when a VM of exactly that name exists. When whether it is a VM could not be confirmed
  (the probe failed or timed out) the question is still asked: the name may be right.
"""
from __future__ import annotations

import contextvars
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

from . import askback, envswitch, infra
from .vmtopo import wire_len

# A name short enough that one letter is a sixth of it or more names too many neighbours ("ks-m01" / "ks-w01");
# "ks-vcs7" is the shortest taken.
MIN_LABEL = 7
# What looks like a host name in a sentence: Latin letters, digits, '-', '_' and dots, bounded as infra._label_rx.
_TOKEN = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9][A-Za-z0-9_.-]{4,}[A-Za-z0-9](?![A-Za-z0-9_-])")

def enabled() -> bool:
    """BRCM_INFRA_TYPO=off asks every sentence as it came (main before 2026-11-21)."""
    return envswitch.on("BRCM_INFRA_TYPO")


def ask_back() -> bool:
    """BRCM_INFRA_TYPO_ASK=on asks back instead of reading the registered name (main 11-21 ~ 11-23)."""
    return os.getenv("BRCM_INFRA_TYPO_ASK", "off").strip().lower() in ("on", "1", "true", "yes")


ASK_SOURCE = "gateway-infra-name-ask"
# For a client that reads `note` (the plain layer sends the model `reply` and the chips only).
ASK_NOTE = ("This is a question to the user, not a result: nothing was looked up. Show the reply as written, with the "
            "registered name spelled exactly as it is there, and do not add findings, counts or a verdict.")


@dataclass
class Reading:
    request: str         # the sentence with the registered name in place of the one said
    name: str            # the `name` argument, likewise
    said: str            # the name as it came (the longest form of it)
    label: str           # the registered name a letter away
    infra: Any           # that infrastructure
    forms: Tuple[str, ...] = ()   # every form the slip came in: the FQDN in the sentence, the short name beside it
    # The sentence itself names the infrastructure right and only `name` beside it is off: the user's words chose,
    # and the argument is the model's copy of them. Nothing to ask -- the chip would be the sentence that came, and a
    # model that sends the same `name` with it would be asked again for ever (review R778r3-1).
    beside_only: bool = False
    # Whether a form of the name is a VM of the default vCenter could not be confirmed (the probe failed or timed out):
    # the name may be right, so this one is asked back, never read as the infrastructure (set by the hand-over).
    unconfirmed: bool = False
    # Only the argument is off and the sentence names no infrastructure at all ("알림 보여줘" with a misspelt `name`
    # the model copied from the talk before, 159 11-24 #797): nothing in the sentence says which infrastructure, so
    # the argument is the whole of the choice.
    name_only: bool = False
    # The answer is asked for the whole infrastructure: the sentence names none and `name` is an infrastructure's, so
    # `name` is taken off and Operations answers for the infrastructure, not for the one object of that name (#797: a
    # name that is only the model's copy of the talk before turned "알림 보여줘" into "그 이름의 대상 알람 0건" beside 30).
    # Set by the hand-over for ops_query and a VCF infrastructure; `said` is `label` when the name came right.
    scope: bool = False

    @property
    def right(self) -> bool:
        """The name came as the registered one: nothing was misread, only the scope is said."""
        return self.said.lower() == self.label.lower()


def question(reading: Reading) -> Dict[str, Any]:
    """The answer to a sentence with a misspelt infrastructure name: what is not registered, the registered name one
    letter away, and the question with that name as the one chip. The first sentence says nothing was read -- a small
    model copies the first sentence, and "0개"/"없음" of some other answer is what this replaces."""
    chip = reading.request
    # The name stood beside the sentence, not in it ("주요 이슈 정리해줘" + name): the chip is one sentence to press.
    # Any form of the registered name will do: "ks-sddc9-mgr 주요 이슈 …" beside the FQDN is already the chip (R778r3-2).
    if not infra._found(reading.infra, chip)[0]:
        chip = f"{reading.label} {chip}".strip()
    reply = (f"'{reading.said}' 은 등록된 인프라 이름이 아닙니다. 한 글자 다른 등록된 인프라 '{reading.label}' 를 뜻하셨나요? "
             f"아직 아무것도 조회하지 않았습니다 — 맞으면 아래 질문으로 다시 물어 주세요.")
    return {"status": "ok", "ok": True, "reply": reply, "next": [chip], "note": ASK_NOTE,
            "used": {"source": ASK_SOURCE, "view": "question", "said": reading.said, "registered": reading.label}}


class NameAsked(askback.Asked):
    """question() as the last answer the user got (#957 G-64 (3)); askback.py says what is held after it."""

    __slots__ = ("said", "label")

    def __init__(self, reading: Reading, chip: str, **before: Any) -> None:
        super().__init__(f"'{reading.said}' 이 등록된 인프라 '{reading.label}' 를 뜻하는지", "조회",
                         "맞으면 아래 첫 질문으로 다시 물어 주세요.", [chip], source=ASK_SOURCE, **before)
        self.said, self.label = reading.said, reading.label

    def names_before(self, request: str) -> bool:
        """The question's own chip: it is itself a rest where the name stood beside one ("<이름> 나머지 보여줘"), and
        pressing it is the answer to the question. Any other rest with the registered name in it is held -- vCenter reads
        no name in it and would go on with the list from before the question."""
        return (request or "").strip() in self.chips or self._names_document(request)

    def _payload(self, none: str, returned: str) -> Dict[str, Any]:
        out = super()._payload(none, returned)
        out["used"].update(said=self.said, registered=self.label)
        return out


# The wire the read-as line and its `used` entry take, kept free in the merged answers' own cap (issues.cap, infra.cap)
# while the corrected sentence is answered: those answers fill their cap by a ladder of their own, so the line costs a
# rung of their detail instead of standing past the cap or in its short form (on 159's summary it always would).
_ROOM: "contextvars.ContextVar[int]" = contextvars.ContextVar("infratypo_room", default=0)


def room() -> int:
    """The wire the merged answers leave free for the read-as line (0 outside a read sentence's answer)."""
    return _ROOM.get()


def reserve(reading: Reading):
    """Keep the full line's wire free while `reading`'s sentence is answered; the token for release()."""
    probe = {"reply": "-", "used": {"source": "-"}}
    return _ROOM.set(max(0, wire_len(read_into(probe, reading, limit=10 ** 9)) - wire_len(probe)))


def release(token) -> None:
    _ROOM.reset(token)


def read_line(reading: Reading, short: bool = False) -> str:
    """The line in front of the answer to the sentence read with the registered name."""
    if reading.scope and reading.right:
        return (f"('{reading.label}' 인프라 전체)" if short else
                f"'{reading.label}' 는 등록된 인프라 이름이라 이 인프라의 Operations 전체를 조회했습니다.")
    if short:
        return f"('{reading.said}' → '{reading.label}')"
    return (f"'{reading.said}' 를 등록된 인프라 '{reading.label}' 로 읽었습니다."
            + (" 이 인프라의 Operations 전체를 조회했습니다." if reading.scope else ""))


def _cap(payload: Dict[str, Any], tool: str) -> int:
    """The cap the answer was made under: the summary's, the overview's, or the answering product's own."""
    from . import incident, infraline, issues
    used = payload.get("used") if isinstance(payload.get("used"), dict) else {}
    source = str(used.get("source") or "")
    if source.startswith("gateway-issues"):
        return issues.cap()
    if source.startswith("gateway-infra"):
        return infra.cap()
    return incident._chars(*infraline._CAP_ENV.get((tool or "").split("_", 1)[0], ()))


def read_into(payload: Any, reading: Reading, tool: str = "", limit: Optional[int] = None) -> Any:
    """`payload` with the read-as line first: in the text the model prints (the plain layer sends it `reply` and the
    chips only), before anything else there -- infraline's lead included, so the answer opens with one line saying the
    name was read, not two lines naming infrastructures. The answer itself is never cut for it: when the full line
    does not fit the cap (an answer a product made, which the gateway does not cut; a merged answer at its last rung),
    the short form stands in its place, and the cap may then be passed by that much."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    used = dict(out.get("used")) if isinstance(out.get("used"), dict) else {}
    if not (reading.scope and reading.right):
        used["read_as"] = {"said": reading.said, "registered": reading.label}
    if reading.scope:
        used["scope"] = "infrastructure"
    out["used"] = used
    # Where the plain layer finds the text it prints (plain.plain_text), in its order.
    key = next((k for k in ("reply", "suggested_reply", "fallback_reply")
                if isinstance(out.get(k), str) and out[k].strip() and (k == "reply" or not out.get("redirect"))), "")
    for short in (False, True):
        line = read_line(reading, short)
        got = dict(out)
        if key:
            got[key] = line + "\n" + got[key]
        else:
            # A table the model lays out itself (no finished text): the line is an instruction beside it.
            got["note"] = (f"Write this line first, as written: {line}\n" + str(got.get("note") or "")).rstrip()
        if short or wire_len(got) <= (limit if limit is not None else _cap(payload, tool)):
            return got
    return got


def _one_edit(a: str, b: str) -> Optional[str]:
    """The characters one edit touches when `a` becomes `b` by exactly one edit (substitution, insertion, deletion or
    a swap of two neighbours), else None."""
    if a == b or abs(len(a) - len(b)) > 1:
        return None
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        if a[i + 1:] == b[i + 1:]:
            return a[i] + b[i]
        if i + 1 < len(a) and a[i] == b[i + 1] and a[i + 1] == b[i] and a[i + 2:] == b[i + 2:]:
            return a[i:i + 2]
        return None
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return longer[i] if longer[i + 1:] == shorter[i:] else None


def _slip(said: str, label: str) -> bool:
    """One edit that a copyist makes: not one of digits alone, which tells two machines apart."""
    touched = _one_edit(said, label)
    return touched is not None and not touched.isdigit()


def _other_names(estate: List["infra.Infra"]) -> Set[str]:
    """Every name the gateway knows that is not an infrastructure's own: the vCenters and the fleet's domains."""
    out: Set[str] = set()
    for one in estate:
        for site in one.sites:
            for word in (site.name, site.host, site.domain):
                word = (word or "").strip().lower()
                if word:
                    out.update({word, infra._short(word)})
    try:
        from . import targets
        for target in targets.configured():
            out.update(label.lower() for label in target.domain.labels())
    except Exception:  # noqa: BLE001 - no fleet: the infrastructures' own sites are all there is
        pass
    return out


# "vSphere7", "vcenter-8.0", "VCF9": a kind with its version written as one word. infra.ask reads those as a choice
# of every infrastructure of that kind, and beside a registered "vcenter-7" the word read as that one's slip: two
# infrastructures' answer became one's (review R778-1).
_KIND_VERSION = re.compile(r"(?:%s|esxi?|nsx|vsan)[-_.]?v?\d+(?:[._]\d+)*(?:[-_.]?(?:x|u\d+))?"
                           % "|".join(sorted(infra._KIND_WORDS)))


def _reading_of(said: str, estate: List["infra.Infra"], labels: Dict[str, List[Any]], others: Set[str]):
    """(the infrastructure, its label) `said` is one slip from, or None: known as it stands, nobody's, or two's."""
    if said in labels or said in others or not re.search(r"[a-z]", said) or not re.search(r"[0-9._-]", said):
        return None
    if _KIND_VERSION.fullmatch(said):
        return None
    hits = [(owners[0], label) for label, owners in labels.items()
            if len(label) >= MIN_LABEL and len(owners) == 1 and not infra._is_ip(label) and _slip(said, label)]
    if len({id(owner) for owner, _ in hits}) != 1:
        return None
    # A neighbour of anything else the gateway knows -- another infrastructure by any edit, a vCenter, a domain -- may
    # be what was meant: "ks-vcs8" one digit from "ks-vcs7" is not a slip, but it does make "ks-vcsa" ambiguous.
    owner = hits[0][0]
    for label, owners in labels.items():
        if any(o is not owner for o in owners) and _one_edit(said, label) is not None:
            return None
    if any(_one_edit(said, other) is not None for other in others if other not in infra._labels(owner)):
        return None
    return owner, max((label for _, label in hits), key=len)


def read_as(request: str, name: str = "", estate: Optional[List["infra.Infra"]] = None) -> Optional[Reading]:
    """The sentence and `name` with the one misspelt infrastructure name put right, or None: nothing is misspelt,
    or more than one reading is possible. Reads the configuration only."""
    estate = infra.infras(infra._no_call) if estate is None else estate
    if not estate:
        return None
    labels: Dict[str, List[Any]] = {}
    for one in estate:
        for label in infra._labels(one):
            labels.setdefault(label, []).append(one)
    others = _other_names(estate) - set(labels)
    text, given = request or "", (name or "").strip()
    words = {m.group(0).rstrip(".").lower() for m in _TOKEN.finditer(text)}
    # A name argument is a candidate only when it is one name: "vSphere 7" is a kind and its version, which read as
    # a slip of a registered "vsphere-7" (review R778r2-1).
    if given and _TOKEN.fullmatch(given):
        words.add(given.lower())
    found: Dict[str, Tuple[Any, str]] = {}
    for said in words:
        reading = _reading_of(said, estate, labels, others)
        if reading is not None:
            found[said] = reading
    if not found or len({id(owner) for owner, _ in found.values()}) != 1:
        return None
    owner = next(iter(found.values()))[0]
    # The same slip may come in both forms -- the FQDN in the sentence and the short name beside it (review R778-4):
    # one infrastructure, read once. What the line quotes is the longest, the form the user is likeliest to have typed.
    said = max(found, key=len)
    label = found[said][1]
    # A sentence that also says another infrastructure's name right chose that one, or compares the two.
    if any(infra._found(one, text)[0] for one in estate if one is not owner):
        return None
    fixed = text
    for word, (_, right) in sorted(found.items(), key=lambda kv: -len(kv[0])):
        rx = re.compile(rf"(?<![A-Za-z0-9_.-]){re.escape(word)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9])", re.I)
        fixed = rx.sub(right, fixed)
    in_sentence = {m.group(0).rstrip(".").lower() for m in _TOKEN.finditer(text)}
    beside_only = bool(infra._found(owner, text)[0]) and not (set(found) & in_sentence)
    name_only = (bool(given) and given.lower() in found and not (set(found) & in_sentence)
                 and not infra._found(owner, text)[0])
    return Reading(fixed, found[given.lower()][1] if given.lower() in found else given, said, label, owner,
                   tuple(sorted(found, key=len, reverse=True)), beside_only, name_only=name_only)


def scope_reading(request: str, name: str = "", estate: Optional[List["infra.Infra"]] = None) -> Optional[Reading]:
    """The reading for a sentence that names no infrastructure beside a `name` that IS one, spelt right ("알림 보여줘" +
    "ks-sddc9-mgr.rainbow.lab"): the argument is the whole of the choice, and it picks the infrastructure, not an
    object of Operations of that name. None when `name` is not exactly one registered infrastructure's name or the
    sentence names any infrastructure itself. Reads the configuration only."""
    given = (name or "").strip()
    if not given or not _TOKEN.fullmatch(given):
        return None
    estate = infra.infras(infra._no_call) if estate is None else estate
    owners = [one for one in estate if given.lower() in infra._labels(one)]
    if len(owners) != 1:
        return None
    if any(infra._found(one, request or "")[0] for one in estate):
        return None
    owner = owners[0]
    label = next((lb for lb in (owner.name, infra._short(owner.name)) if lb.lower() == given.lower()), given)
    return Reading(request or "", label, label, label, owner, (given,), name_only=True, scope=True)
