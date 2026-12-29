"""Words of a log question that narrow what is asked, and were dropped without a word (12-28, round 4): a severity ("경고 로그만"), a word the lines must hold
said without quotes ("timeout 포함된 로그"), a program ("sshd 로그"), and a name with no digit in it ("kube-system 로그 오류").

Sentence readers only, no store and no Operations: what can be applied is handed to the reads service.py already has, what cannot is said not to be.
"""
from __future__ import annotations

import re
from typing import Callable, Tuple

from .timewin import _host_like

# --- a severity ---------------------------------------------------------
# The store has no severity field that is known to be filled, so it is only said. The word right before "로그", as a level: "심각한 오류 로그" is a way of
# speaking and "경고 알림" is Operations'.
_SEVERITY = re.compile(r"(?<![a-z가-힣_.-])(?P<w>critical|warning|warn|fatal|info|debug|notice|크리티컬|심각|긴급|치명|경고)\s*(?:수준|레벨|등급|level)?\s*(?:이상)?\s*(?:의)?\s*"
                       r"(?:로그|logs?(?![a-z])|줄(?![가-힣]))", re.I)
_LEVEL = re.compile(r"(?<![a-z가-힣_.-])(?P<w>critical|warning|warn|fatal|info|debug|notice|크리티컬|심각|긴급|치명|경고)\s*(?:수준|레벨|등급|level)(?![가-힣]*\s*(?:설정|변경|바꾸|정의))", re.I)


def severity(request: str) -> str:
    """The severity the lines are asked by, or ""."""
    m = _SEVERITY.search(request or "") or _LEVEL.search(request or "")
    return m["w"] if m else ""


# --- a word the lines must hold ------------------------------------------
_LATIN = r"[A-Za-z][A-Za-z0-9_-]*"
_HOLDS = re.compile(rf"(?<![A-Za-z0-9_.'\"“‘`/-])(?P<run>{_LATIN}(?:\s+{_LATIN}){{0,4}})\s*(?:이?라는\s*(?:말|단어|문구|문자열)\s*)?(?:이|가|을|를)?\s*"
                    r"(?:포함된|포함한|포함하는|포함되어\s*있는|들어간|들어\s*있는|담긴|적힌)\s*(?:(?:에러|오류)\s*)?(?:로그|줄|메시지)")
_NOT_HELD = re.compile(r"말고|빼고|빼줘|뺀|제외|이외|아닌|않|(?<![가-힣])안\s*(?:들어|포함|담|적)|['\"“”‘’`「『]")
# Words that are the answer's own ("error" is what the analysis reads), or whose lines are asked, not what a line holds.
_NO_PHRASE = frozenset("error errors err fail failed failure log logs syslog host hosts vm vms esx esxi server servers cluster vcenter vcsa nsx edge sddc vsan vsphere vcf avi hcx "
                       "operations ops manager supervisor vks k8s kubernetes pod pods ip id and or".split())


def held_word(request: str, known: Callable[[str], bool]) -> Tuple[str, str]:
    """(the one Latin word the lines are asked by, ""), or ("", the words) where they are several, which may be a phrase or not; ("", "") where none is said.
    `known`: a word read as a topic, a driver or a state already."""
    text = request or ""
    found = list(_HOLDS.finditer(text))
    if len(found) != 1 or _NOT_HELD.search(text):
        return "", ""
    words = [w for w in found[0]["run"].split() if not _host_like(w.lower()) and not _HYPHENED.fullmatch(w)]          # "kube-system timeout 포함된": bare_name's
    left = [w for w in words if w.lower() not in _NO_PHRASE and not known(w)]
    if len(words) == len(left) == 1 and len(left[0]) >= 3:
        return left[0], ""
    return "", " ".join(left)


# --- a program -----------------------------------------------------------
# Programs that print their own name in each line they write, and that no topic of service.TOPICS holds. Not in TOPICS: the gateway asks topic_terms of pattern
# titles.
PROGRAMS = ("vpxd", "sshd", "rhttpproxy", "vmdird", "vmafdd", "vmcad", "vsanmgmtd", "vmauthd", "snmpd", "sfcbd", "lwsmd")
_PROGRAM = re.compile(r"(?<![A-Za-z0-9_.'\"/-])(" + "|".join(PROGRAMS) + r")(?![A-Za-z0-9_'\"/-])", re.I)


def programs(request: str) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(w.lower() for w in _PROGRAM.findall(request or "")))


# --- a name with no digit ------------------------------------------------
_HYPHENED = re.compile(r"(?<![A-Za-z0-9_.@'\"“‘`/:=-])([a-z]+(?:-[a-z]+)+)(?![A-Za-z0-9_'\"/:=-]|\.[A-Za-z0-9])", re.I)
_NAME_NOT = re.compile(r"말고|빼고|빼줘|뺀|제외|이외|아닌|아니|(?<![가-힣])외(?=[에의\s])|(?<![a-z])(?:except|excluding|without|other\s+than|not)(?![a-z])", re.I)
# Words with a hyphen that are no name. Operations is asked for the exact name anyway: this only saves the call.
_WORDS = frozenset("""cross-site cross-host cross-cluster cross-vcenter real-time near-real-time log-in log-on log-out sign-in sign-on sign-out single-sign-on time-out time-sync
fail-over fail-back fail-safe power-on power-off hot-add hot-plug hot-remove read-only read-write write-back e-mail up-time down-time re-sync end-to-end point-to-point in-guest
out-of-memory out-of-space out-of-sync non-critical high-availability built-in plug-in add-on check-in check-out follow-up start-up shut-down link-up link-down up-link down-link
port-channel port-group all-paths-down multi-path run-time back-up roll-back auto-start auto-deploy self-signed kernel-panic storage-vmotion bare-metal on-prem pre-check post-check
last-minute step-by-step one-time long-term short-term top-level low-level by-host by-hour per-host per-hour""".split())


def bare_name(request: str, known: Callable[[str], bool]) -> str:
    """The one hyphened word with no digit that may be an object's name ("kube-system"), or "". Whether it is one is Operations' to say."""
    text = request or ""
    if len(text) > 300 or _NAME_NOT.search(text):
        return ""
    found = list(dict.fromkeys(w.lower() for w in _HYPHENED.findall(text)))
    if len(found) != 1 or found[0] in _WORDS or not 4 <= len(found[0]) <= 63 or known(found[0]) or all(w in _NO_PHRASE for w in found[0].split("-")):
        return ""
    return found[0]
