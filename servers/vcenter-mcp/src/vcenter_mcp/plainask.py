"""Three sentences said another way than the routes know them (#953 K-59 ③, C-13, K-76).

- "esx08 상태 괜찮아?" matched nothing, or with the documents loaded whatever article says 상태; "esx08 상태 보여줘" has the answer.
- "AD 10.0.0.2 VM 상태" lost its address and listed all 188 VMs.
- "호스트 목록 말고 데이터스토어 목록" gave the hosts, the list it did not want.

Each is an allow-list of the **whole** sentence (docs/KOREAN-PHRASING-CHECKLIST.md): one word outside it and the sentence goes on as it
was. #922 failed three reviews by reading a declined clause from a list of words; only "X 목록 말고 Y 목록" is read here.
"""
from __future__ import annotations

import re
from typing import Tuple

_KINDS = (
    ("호스트", r"(?:esxi?\s*)?호스트|esxi?|hosts?"),
    ("데이터스토어", r"데이터\s*스토어|datastores?"),
    ("클러스터", r"클러스터|clusters?"),
    ("VM", r"vms?|가상\s*머신"),
    ("네트워크", r"네트워크|networks?"),
    ("포트그룹", r"(?:분산\s*)?포트\s*그룹|port\s*groups?"),
    ("데이터센터", r"데이터\s*센터|datacenters?"),
)
_WITH_A_STATE = {"호스트", "데이터스토어", "클러스터", "VM"}
_END = r"\s*[.?!~]*"
_ANY = "|".join(rx for _k, rx in _KINDS)

# Asked now and in the affirmative; "괜찮았어", "정상 아니야", "문제 있어" are other questions.
_FINE = (r"(?:괜찮(?:아요?|나요?|니|지요?|죠|은가요?|은지|습니까|은\s*거(?:야|지|죠|예요|에요)?)"
         r"|정상(?:이야|이에요|인가요?|인지|입니까|이지|이죠|이니|인\s*거(?:야|지|죠)?)?"
         r"|문제\s*없(?:어요?|나요?|니|지요?|죠|는지|습니까|는\s*거(?:야|지|죠)?))")
_LOOK = r"(?:\s*(?:좀\s*)?(?:(?:확인|체크)\s*(?:해\s*(?:줘요?|주세요|봐))?|알려\s*(?:줘요?|주세요)|봐\s*(?:줘요?|주세요)))?"
# A name as objects have them: a digit or a mark in it. What has those too and is no object is a product, a version, a part of a host.
_NAME = r"(?=[a-z0-9_.\-]*[\d_\-])[a-z][a-z0-9_.\-]*[a-z0-9]"
# One way to read each letter: a "_" or a "u" that both ended a part and began one doubled the time with every part ("esxi1_1_1_…a").
_NO_NAME = re.compile(r"(?:nsx-?[tv]?|vcf|vvf|vsphere|vcenter|vcsa|esxi?|vsan|vmware|hcx|avi|drs|ha|tools|kb|hw|vmx|raid|tls|smb|nfs|http|ipv?|sha|cve|python)[-_]?v?\d*(?:[.\-_u]\d\w*(?:[.\-]\d\w*)*)?"
                      r"|(?:vmnic|vmk|vmhba|naa|eui|mpx|nic|port|vlan|tier|sr)[-_.]?[\da-f]+(?:[.:\-]\w+)*|[tl]\d|[a-z]+-(?:in|on|off|up|down|t|v|only|to-[a-z]+)", re.I)
_HOST_BY_NUMBER = re.compile(r"esxi?-?\d{1,3}", re.I)


def is_no_name(word: str) -> bool:
    """Whether a word shaped like a name is a product, a release or a part of a host ("vSphere-8", "vmnic0")."""
    return bool(_NO_NAME.fullmatch(word)) and not (_HOST_BY_NUMBER.fullmatch(word) and bool(re.search(r"\d{2}", word)))


def fine_as_state(request: str, name: str = "") -> str:
    """"<이름 | 종류> [상태] 괜찮아?" as "<…> 상태 보여줘", or "". `name` is what the model sent beside it: another object than the sentence's
    and the sentence keeps its way."""
    m = re.fullmatch(rf"(?P<what>{_NAME}|{_ANY})\s*(?:은|는|이|가)?\s*(?:상태\s*(?:은|는|이|가)?\s*)?{_FINE}{_LOOK}{_END}", (request or "").strip(), re.I)
    if not m:
        return ""
    what, sent = m.group("what"), (name or "").strip()
    kind = next((k for k, rx in _KINDS if re.fullmatch(rx, what, re.I)), "")
    if kind:
        return f"{kind} 상태 보여줘" if kind in _WITH_A_STATE and not sent else ""
    # "esx08" is a host and "esx-8.0" or "esxi8" is a release: two digits, or a zero in front.
    if _NO_NAME.fullmatch(what) and not (_HOST_BY_NUMBER.fullmatch(what) and re.search(r"\d{2}", what)):
        return ""
    return f"{what} 상태 보여줘" if not sent or sent.lower() == what.lower() else ""


def list_instead(request: str) -> str:
    """"X 목록 말고 Y 목록 [보여줘]" as "Y 목록 보여줘", or "". Two different kinds: "VM 목록 빼고 VM 목록" says nothing."""
    a_list = r"\s*(?:목록|리스트)"
    m = re.fullmatch(rf"(?P<not>{_ANY}){a_list}\s*(?:말고|빼고|대신에?)\s*(?P<but>{_ANY}){a_list}(?:\s*(?:을|를|만))?(?:\s*(?:좀\s*)?(?:보여|알려)\s*(?:줘요?|주세요))?{_END}",
                     (request or "").strip(), re.I)
    if not m:
        return ""
    left, wanted = (next(k for k, rx in _KINDS if re.fullmatch(rx, m.group(g), re.I)) for g in ("not", "but"))
    return f"{wanted} 목록 보여줘" if left != wanted else ""


# What a machine does, before its address: "AD 10.0.0.2 VM 상태". Which of them can be a VM is not judged -- the address alone is looked for and the
# answer says so. A place ("호스트 10.0.0.21 VM") or vCenter's own address is not among them: those may ask for the VMs there.
_ROLE = r"(?:ad|vip|dc|ldap|dns|ntp|dhcp|db|web|was|lb|proxy|bastion|도메인\s*컨트롤러|로드\s*밸런서|프록시|가상\s*ip)"


def role_before_address(request: str) -> Tuple[str, str]:
    """(the role word, the sentence without it), or ("", the sentence)."""
    text = (request or "").strip()
    m = re.match(rf"(?P<role>{_ROLE})\s+(?=(?:\d{{1,3}}\.){{3}}\d{{1,3}}\s*(?:vms?(?![a-z])|가상\s*머신))", text, re.I)
    return (m.group("role"), text[m.end():]) if m else ("", text)


def role_note(role: str) -> str:
    return f"'{role}' 은(는) 조건으로 쓰지 않고 주소로만 찾았습니다." if role else ""
