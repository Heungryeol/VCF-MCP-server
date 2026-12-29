"""Answer in the language the user asked in (admin decision 2026-12-01, roadmap #654).

The rule: English in -> English out; Korean, or Korean mixed with English, in -> Korean out.

Why the gateway marks it and does not leave it to the instructions alone: every product sends a
finished answer as Korean text that the instructions say to print EXACTLY (plain.py). A model told
both "answer in English" and "print this verbatim" has to pick one, and the verbatim rule is the
older, louder one. So an English question's finished answer reaches the model with one line on top
that says what to do with it -- translate the prose, keep every name, number, unit and table row.

What decides the language is the `request` argument the model sends, not the conversation: the
gateway sees nothing else (159, 11-30: no chat id, no user message header). The instructions ask
the model to send the user's words untranslated, which is what it already does for names and
error text.

What is NOT translated here:
- The follow-up questions (`next`) and their heading stay Korean. They are sentences the products route; an English
  rewording of each would be a new routing surface, and the products' English coverage is not the
  same as their Korean one. Instead (phase 2, admin 12-01): a Korean chip of an English answer, pressed, is answered
  in English (`offer` / `answer_language`), and the line says to keep those lines as written -- the model translated
  them on 159, and an English chip is a sentence the products may not route.
- The products' own text. This module adds one line and swaps one heading; it never edits a reply. The gateway's
  own lines are another matter: the infrastructure line (infraline.py) is written in the answer's language,
  read from `current()` -- 159 showed it left in Korean in an English answer.

BRCM_ANSWER_LANGUAGE=ko turns it off (every answer as before); the default "auto" follows the request.
"""
from __future__ import annotations

import contextvars
import os
import re
import time

# Hangul syllables, Jamo and compatibility Jamo: one of them anywhere means Korean -- a mixed
# sentence ("esx08 CPU 사용률 trend") is answered in Korean by the rule.
_HANGUL = re.compile(r"[가-힣ᄀ-ᇿ㄰-㆏]")
# A Latin word of two letters or more: "esx08", "VM", "show". A sentence of names, numbers and
# punctuation only ("10.0.1.5", "#852") says nothing about the language -> Korean, the default.
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
# Words that are names, not English: a request made only of these ("esx08 cpu", "ks-mgmt-cl01 VM")
# is a Korean user's shorthand as often as an English one, so it keeps the default.
_NAME_LIKE = re.compile(r"^[A-Za-z]*\d[\w.\-]*$|^[\w.\-]*\d[A-Za-z]*$|^[\w]+[\-_.][\w.\-]+$")
_SHORTHAND = {"vm", "vms", "cpu", "mem", "ram", "nsx", "esx", "esxi", "vsan", "vcf", "kb", "ip", "dns",
              "ntp", "mtu", "vds", "vmk", "nic", "lb", "vip", "se", "t0", "t1", "ops", "id", "os", "gpu",
              "vcenter", "vks", "pod", "pods", "avi", "hcx", "sddc"}

# Sentences that carry no language of their own and follow the turn before (review on #874):
# - a bare continuation -- the instructions send "show the rest"/"more" as request="나머지 보여줘", so
#   the gateway never sees the English words;
# - a pasted error text with no question around it ("Host is not responding", "Cannot complete login
#   ...") -- Korean operators paste English errors as often as English ones do, so it is not a vote.
_CONTINUATION = re.compile(r"^\s*(나머지|더|계속|다음)(\s*(것|거|도|좀|다|전부))?\s*(보여\s*줘|보여\s*주세요|줘|요)?[.!?\s]*$")
_ERRORISH = re.compile(r"\b(error|errors|failed|failure|fail|cannot|can't|unable|not responding|denied|exception|"
                       r"timeout|timed out|psod|invalid|incorrect|insufficient|partition|refused|mismatch|not match)\b", re.I)
# Question words only: "is", "can", "not" appear inside error texts ("Host is not responding").
_ASKING = re.compile(r"\b(what|why|how|show|list|which|when|where|who|tell|explain|"
                     r"please|help|check|find|give|any|fix|resolve|solve|meaning|mean)\b|\?", re.I)
# A verb or a function word makes two words a sentence ("delete this vm", "alarms on esx08").
_SENTENCE = re.compile(r"\b(the|this|that|these|my|all|every|on|of|for|in|with|to|from|by|at|"
                       r"summarize|summarise|delete|remove|restart|reboot|compare|count|display|get|view|open|"
                       r"describe|create|add|update|upgrade|stop|start|enable|disable)\b", re.I)
_TIMEISH = re.compile(r"\b(last|since|ago|yesterday|tonight|night|today|hour|hours|minute|minutes|after|before|"
                      r"morning|week|root cause|again|keeps?)\b", re.I)
FOLLOW_SECONDS = 1800          # as long as the ledger's last product (handover.LAST_PRODUCT_TTL)
_last = {"lang": "ko", "at": 0.0}
# The chips the last English answer offered (normalized): pressed, they are Korean sentences of an English user.
_offered = {"chips": frozenset(), "at": 0.0}
# The language of the call being answered, for the gateway's own lines inside it (plain.py sets it before the call).
_current: contextvars.ContextVar = contextvars.ContextVar("brcm_answer_language", default="ko")

ENGLISH_MARK = "[ANSWER IN ENGLISH]"
# Short on purpose: it rides on top of an answer the product already fitted to the response cap. The
# full rule (what to translate, what to keep) is in the agent instructions; the line only switches it on.
ENGLISH_LINE = (ENGLISH_MARK + " Reply in English: translate the Korean prose; keep names, numbers, rows, "
                "``` blocks and the follow-up lines (Korean) as written.")


def enabled() -> bool:
    return os.getenv("BRCM_ANSWER_LANGUAGE", "auto").strip().lower() not in ("ko", "off", "korean", "0", "false")


def _english_words(text: str):
    words = [w for w in re.split(r"[\s,;:!?()\"'`]+", text) if w]
    return [w for w in words if _LATIN_WORD.search(w) and not _NAME_LIKE.match(w)
            and w.lower().strip(".") not in _SHORTHAND]


def asked_in(text: str) -> str:
    """"en" or "ko" for the sentence the model sent. Korean unless the sentence is English words."""
    if not isinstance(text, str) or _HANGUL.search(text):
        return "ko"
    return "en" if _english_words(text) else "ko"


def follows_last(text: str) -> bool:
    """A sentence whose language is the turn before's: a bare continuation, an error text pasted alone, or
    a fragment of product words with no question ("DRS", "SDDC Manager", "esx08 memory", "VM snapshot"):
    a Korean operator types those as often as an English one (review P3-a on #874)."""
    if not isinstance(text, str):
        return False
    if _CONTINUATION.match(text):
        return True
    if _HANGUL.search(text):
        return False
    if _pasted_error(text):
        return True
    if _ASKING.search(text):
        return False
    return len(_english_words(text)) <= 2 and not _SENTENCE.search(text)


def _pasted_error(text: str) -> bool:
    """An error text copied out of a product, not a sentence written around it (review round 2 on #874): it
    starts with a capital, reads like a message (a full stop, a colon or "=", or four words or more), names no
    object and no time ("errors on esx08 in the last hour", "backup job failed last night" are an English user's
    symptoms), and asks nothing. Its own "Please check the logs" tail does not make it a question."""
    t = text.strip()
    if not t or not t[0].isupper() or "?" in t or not _ERRORISH.search(t):
        return False
    words = t.split()
    if any(_NAME_LIKE.match(w.strip(".,;:")) for w in words) or _TIMEISH.search(t):
        return False
    return t.endswith(".") or ":" in t or "=" in t or len(words) >= 4


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).strip(" .?!").lower()


def offer(chips) -> None:
    """Remember the chips an English answer offered: one of them sent back is that user pressing it."""
    _offered.update(chips=frozenset(_norm(c) for c in chips or () if isinstance(c, str) and c.strip()),
                    at=time.monotonic())


def pressed_chip(text: str) -> bool:
    """`text` is a chip the last English answer offered, within the follow window."""
    return (bool(_offered["chips"]) and time.monotonic() - _offered["at"] <= FOLLOW_SECONDS
            and _norm(text) in _offered["chips"])


def current() -> str:
    """The language of the answer being built ("en"/"ko"), for the gateway's own sentences in it."""
    return _current.get()


def set_current(lang: str):
    return _current.set(lang)


def answer_language(text: str) -> str:
    """The language to answer `text` in, remembering it for the sentences that follow the turn before.
    One memory for the process, like the ledger: the gateway has no conversation id (159, 11-30)."""
    now = time.monotonic()
    if pressed_chip(text):
        # A Korean chip under an English answer: the Hangul in it is ours, not the user's (phase 2).
        lang = "en"
    elif follows_last(text):
        lang = _last["lang"] if now - _last["at"] <= FOLLOW_SECONDS else "ko"
    else:
        lang = asked_in(text)
    _last.update(lang=lang, at=now)
    return lang


def for_english(text: str) -> str:
    """A finished answer as an English question gets it: the instruction line on top, nothing else changed.
    The follow-up heading stays Korean: the Open WebUI pipe finds the chips by that heading
    (pais_multi_agent_pipe._HEAD) and the chips themselves are Korean in phase 1 (review P1 on #874).
    Idempotent -- a text that already carries the mark is returned as is."""
    if text.startswith(ENGLISH_MARK):
        return text
    return ENGLISH_LINE + "\n\n" + text
