"""Three questions for the manuals whose tables had nothing of them (#1195).

"multipath 구성 단계 알려줘" was the guests' table, "GPU Operator v25.3.1 로 올려도 돼?" the VMs with a vGPU, "license server down impact on vCenter" the hosts. Each
only as the whole sentence: the English "down impact" of anything else fetched the license server's article (#822 QA F4), and "esx08 9.1 로 올려도 돼?" is
of a host here. Not in kb.py, which is one file with NSX's: there "BGP 설정 단계" left its table for an article on vCenter.
"""
from __future__ import annotations

import re

# The three as they were asked and no wider: "HA 구성 단계", "VLAN 설정 단계", "NSX 9.1 로 올려도 돼?" read by the same shape opened articles of something else
# at three stars, where the documents had been said not to have it (QA of bbd0a300).
_STEPS_OF = re.compile(r"\s*(?:(?:스토리지|storage|iscsi|nvme)\s+)?(?:multipath(?:ing)?|멀티\s*패스)\s*(?:구성|설정)\s*단계(?:는|를|가|도|별로)?(?:\s*(?:어떻게\s*(?:돼요?|되나요)|뭐야|뭔가요))?"
                       r"(?:\s*(?:좀\s*)?(?:(?:알려|보여)\s*(?:줘요?|주세요|줄래요?)|설명\s*(?:해\s*(?:줘요?|주세요))?))?\s*[?.!~]*", re.I)
_RAISE_TO = re.compile(r"\s*(?:nvidia\s+)?gpu\s*operator\s*(?:을|를|은|는)?\s*(?:버전\s*)?v?\d+(?:\.\d+){1,3}[a-z]?\s*(?:버전\s*)?(?:으)?로\s*(?:올려도|높여도|가도)\s*(?:돼요?|되나요?|될까요?|되는지|괜찮[가-힣]*)\s*[?.!~]*", re.I)
_LICENSE_SERVER_DOWN = re.compile(r"\s*(?:what(?:'s|\s+is)\s+(?:the\s+)?)?(?:licen[sc]e\s*server\s*(?:is\s*)?(?:down(?:time)?|outage)\s*(?:impact|effect)s?|(?:the\s+)?(?:impact|effect)s?\s+of\s+(?:a\s+|the\s+)?licen[sc]e\s*server\s*(?:down(?:time)?|outage))"
                                  r"(?:\s+(?:on|to|for)\s+(?:the\s+)?(?:vcenter|esxi?|vcf|vsphere|hosts?))?\s*[?.!]*", re.I)


def asks(request: str) -> bool:
    text = " ".join((request or "").split())               # spaces cost nothing here, whoever calls
    return any(shape.fullmatch(text) for shape in (_LICENSE_SERVER_DOWN, _STEPS_OF, _RAISE_TO))


# The word the manuals have for it. "멀티패스 구성 방법" opened "Configuring Automated Compliance Remediation" and "멀티패스 구성 단계" the single
# sign-on's step 3: they share 구성 with it and nothing else. By its English name the documents say that they do not have it.
_TELL_ME = r"(?:\s*(?:은|는|을|를|이|가))?(?:\s*(?:좀\s*)?(?:(?:알려|보여)\s*(?:줘요?|주세요|줄래요?)|설명\s*(?:해\s*(?:줘요?|주세요))?)|\s*(?:뭐야|뭔가요))?\s*[?.!~]*"
_MULTIPATH_HOW = re.compile(rf"(?P<of>(?:(?:스토리지|storage|iscsi|nvme)\s+)?)멀티\s*패(?:스|싱)\s*(?P<how>(?:구성|설정|정책\s*(?:변경|설정))\s*(?:하는\s*)?(?:단계|방법|절차|순서)){_TELL_ME}", re.I)
# "NIC 드롭 known issue 있어?" was the list of networks, and in Korean KB 324546, of one upgrade of a DVS 6.5. "NIC 드롭 원인" has the article on
# the NICs' errors and drops. Of the NIC's drops alone: "known issue" beside anything else is read as it was (#822 QA F3, F5).
_NIC_DROP_ISSUES = re.compile(r"(?:물리\s*)?(?:v?nics?|vmnics?|네트워크\s*카드)\s*(?:의\s*)?(?:패킷\s*|packet\s*)?(?:드(?:롭|랍)|drops?)\s*(?:에\s*대한\s*|관련\s*)?"
                              rf"(?:known\s*issues?|알려진\s*(?:이슈|문제))(?:\s*(?:이|가)?\s*(?:있(?:어요?|나요?|는지|습니까)|뭐\s*있(?:어요?|나요?)))?{_TELL_ME}", re.I)


def in_the_manuals_words(request: str) -> str:
    """The sentence as the documents are found by, "" for any other."""
    text = " ".join((request or "").split())
    how = _MULTIPATH_HOW.fullmatch(text) if len(text) <= 80 else None
    if how:
        return f"{how.group('of')}multipath {how.group('how')}"
    return "NIC 드롭 원인" if len(text) <= 80 and _NIC_DROP_ISSUES.fullmatch(text) else ""
