"""Why the RED object of the answer just before is RED, asked without its name (#1144).

The infrastructure overview ends in Operations' "상태 주의(not GREEN)" list, and "red 는 왜그런거야?" right after it reached no product's route,
or vCenter's deployment size, and the model made up a cause. The sentence is asked again with the name the user saw when the list has one
object of that colour, and answered with the names there are when it has several.

Only right after that answer; what it said is read from the text the user got, so nothing here knows more than the user does. The sentence is
an allow-list over the whole of it: one word that is not known here leaves it to the route it had. The main-issues summary's first object is
issuesfirst.py's.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import backends, envswitch

ASK_SOURCE = "gateway-colour-ask"
# How long after an answer a sentence may be about it: on 159 every chat is one conversation, and another person's answer of yesterday was
# gone on from (QA of #1144). As long as the lifecycle table's follow-up (handover.EOS_OTHERS_TTL).
SECONDS = 15 * 60
NAMES = 4                       # names a question back lists


def enabled() -> bool:
    """BRCM_NOT_GREEN=off: these sentences go where they went."""
    return envswitch.on("BRCM_NOT_GREEN")


# ---- the answer before ------------------------------------------------------------------------------------------------

@dataclass
class Shown:
    """The not-GREEN list of an answer the user got."""
    colours: List[Tuple[str, str]] = field(default_factory=list)    # (colour, object as written), worst first
    folded: bool = False                            # the list ended in "외 N개"


_STATUS = re.compile(r"상태 주의\(not GREEN\)(?::\s*(?P<run>[^\n]+)|\n(?P<list>(?P<in>[ \t]*)- [^\n]+(?:\n(?P=in)- [^\n]+)*))")
_IN_RUN = re.compile(r"^(?P<name>.+?) -- (?P<colour>RED|ORANGE|YELLOW)$")
_IN_LIST = re.compile(r"^- (?P<colour>RED|ORANGE|YELLOW): (?P<name>.+)$")


def read(payload: Any) -> Optional[Shown]:
    """The answer's list of objects that are not GREEN, None when it has none."""
    text = str(payload.get("reply") or "") if isinstance(payload, dict) and not payload.get("error") else ""
    status = _STATUS.search(text)
    if not status:
        return None
    shown = Shown()
    for item in (status.group("run") or "").split("; ") if status.group("run") else status.group("list").splitlines():
        # The paragraph goes on after its last item ("… -- RED. 읽은 객체 중 GREEN 25개."), which may be "외 3개" too.
        item = re.sub(r"(?<=RED|LOW)\.(?:\s.*)?$|(?<=ORANGE)\.(?:\s.*)?$", "", item.strip())
        more = re.search(r"(?:^- | )외 [\d,]+개\b.*$", item)
        if more:
            shown.folded, item = True, item[:more.start()]
        found = _IN_RUN.match(item) or _IN_LIST.match(item)
        if found:
            shown.colours.append((found.group("colour"), found.group("name").strip()))
    return shown if shown.colours else None


# ---- the sentence -----------------------------------------------------------------------------------------------------

_COLOUR = r"(?P<{0}>red|레드|빨간\s*(?:색|거|것|건|게|불)|빨강|orange|오렌지|주황(?:색)?|yellow|옐로우?|노란\s*(?:색|거|것|건|게|불)|노랑)"
_STATE = r"(?:\s*(?:상태|색|로\s*(?:표시(?:된|돼|되)|나오(?:는|고)|뜨(?:는|고)|나온|뜬)|인|이)(?:\s*(?:거|것|건|게))?)?"
_ASKS_COLOUR = re.compile(
    r"(?:그럼|그러면|근데|그런데)?\s*(?:(?:저|그|이)\s*)?(?:"
    + _COLOUR.format("a") + _STATE + r"\s*(?:은|는|이|가)?\s*(?:왜\s*(?:그런\s*(?:거|것|건)?(?:야|예요|가요|지|데)?|그래(?:요)?|그렇지|이래|뜬|떠|나와|나온|생긴|이런\s*거)"
      r"\s*(?:야|예요|거야|거예요|건가요|거지)?|(?:원인|이유)(?:은|는|이|가)?\s*(?:뭐야|뭐예요|뭔가요|무엇(?:인가요|이야|입니까)|뭐지|뭐|알려\s*줘|설명해\s*줘|알려\s*주세요)?)"
    + r"|왜\s*" + _COLOUR.format("b") + r"\s*(?:상태|색)?\s*(?:야|이야|예요|인가요|인\s*거야|이지|지|로\s*(?:나와|떠|표시돼))?"
    # The shortest: "red 는 왜?", "빨간 건 왜?" (159 12-24, #1199). Not "빨간 불은 왜?", a lamp's.
    + r"|(?P<d>red|레드|빨간\s*(?:색|거|것|건|게)|빨강|orange|오렌지|주황(?:색)?|yellow|옐로우?|노란\s*(?:색|거|것|건|게)|노랑)\s*(?:은|는|이|가)?\s*왜"
    + r"|why\s+(?:is\s+(?:it|that|this)\s+)?" + _COLOUR.format("c")
    + r")\s*[?.!~]*", re.I)
_A_COLOUR = re.compile(_COLOUR.format("a"), re.I)
_COLOUR_OF = (("RED", r"red|레드|빨"), ("ORANGE", r"orange|오렌지|주황"), ("YELLOW", r"yellow|옐로|노란|노랑"))


def _colour_asked(request: str) -> str:
    found = _ASKS_COLOUR.fullmatch(request)
    said = next((g for g in found.groupdict().values() if g), "") if found else ""
    return next((name for name, rx in _COLOUR_OF if said and re.match(rx, said, re.I)), "")


# ---- what is asked instead --------------------------------------------------------------------------------------------

@dataclass
class Again:
    """The sentence asked of Operations in the user's place, or the question back (`ask`)."""
    request: str = ""
    said: str = ""                                  # for the flow log
    ask: Optional[Dict[str, Any]] = None


def _bare(written: str) -> str:
    """The name without the kind Operations writes before it."""
    return next((written[len(kind) + 1:] for kind in backends.ops_kind_words() if written.startswith(kind + " ")), written).strip()


def follow(request: str, name: str, shown: Optional[Shown]) -> Optional[Again]:
    """What to ask in place of `request`, right after the answer `shown` was read from; None leaves it as it is.

    Args:
        request: The sentence, its question number taken off.
        name: The name the model passed beside it: with one the sentence is about that. The colour, or the sentence itself, is no name.
        shown: read() of the last answer the user got.
    """
    text = re.sub(r"^\s*(?:\d{1,2}\s*[.)]|[①-⑳])\s*", "", request or "")          # "3) red 는 왜 그래?"
    text, name = " ".join(text.split()), " ".join((name or "").split())
    if name.lower() == text.lower() or _A_COLOUR.fullmatch(name):
        name = ""
    colour = _colour_asked(text) if shown is not None and enabled() and not name else ""
    of = [n for c, n in shown.colours if c == colour] if colour else []
    if not of:
        return None                     # none of that colour was shown: not for this module to deny it
    # Worst first: what was folded is of this colour only when nothing milder was shown after it.
    unsure = shown.folded and shown.colours[-1][0] == colour
    names = [_bare(n) for n in of]
    # Quoted, every one: Operations reads a bare word as a name only when it is shaped like one, and "vsanDatastore" is not (QA of #1198).
    asked = [f"'{n}' 이 왜 {colour} 상태야?" for n in names]
    if len(of) == 1 and not unsure:
        return Again(asked[0], f"the one {colour} object {names[0]}")
    more = " 직전 답이 줄인 대상 중에 더 있을 수 있습니다." if unsure else ""
    text = (f"직전 답에서 {colour} 로 보인 대상은 {', '.join(of[:NAMES])}" + (f" 외 {len(of) - NAMES}개" if len(of) > NAMES else "")
            + f"입니다.{more} 어느 것의 원인을 볼까요?")
    return Again(said="asked back", ask={
        "status": "ok", "ok": True, "reply": text, "next": asked[:NAMES],
        "note": "Print `reply` as is and stop; `next` are the sentences that answer it. Add no cause of your own.",
        "used": {"source": ASK_SOURCE, "view": "question"}})
