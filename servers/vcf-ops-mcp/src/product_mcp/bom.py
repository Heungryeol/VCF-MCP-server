"""VCF BOM(Bill of Materials) 대조 -- "우리 vcf 버전 호환성 안맞는거 있어?" (2026-11-10 B).

Operations API 에는 상호운용성 매트릭스가 없어 이 서버는 호환성을 직접 판정할 수 없다. 대신 Broadcom 이 릴리스마다 내는
BOM("The components in the BOM are interoperable and compatible", VCF 9.1 Release Notes)에 설치된 빌드가 있는지를 본다 --
그것이 Broadcom 이 보증하는 호환성의 뜻이다. 버전 표(tools._vcf_versions_query)가 읽는 네 구성 요소(VCF/SDDC Manager,
vCenter, NSX, ESX)만 대조한다. 표에 없는 빌드는 "틀렸다" 가 아니라 "BOM 밖 -- 9.1.x 패치 빌드일 수 있음" 이다(패치 릴리스는
BOM 뒤에 따로 나오고 상호운용성에 영향을 주지 않는다고 문서가 말한다). 펌웨어·서드파티·Interop Matrix 의 개별 제한은 판정 밖.

The Operations API has no interoperability matrix, so the server cannot judge compatibility itself. It checks the installed
builds against Broadcom's per-release BOM instead ("interoperable and compatible" by the release notes' own words) for
the four components the version table reads. A build absent from the table is "outside the BOM -- possibly a 9.1.x patch
build", never "wrong". Firmware, third parties and the Interop Matrix's own limits stay unjudged.

표의 출처 / Sources (관리자 QA #439: 다음 릴리스 때 맞추기 쉽게 그대로 적어 둔다):
- 9.1.1: https://techdocs.broadcom.com/us/en/vmware-cis/vcf/vcf-9-0-and-later/9-1/release-notes/
  vmware-cloud-foundation-9-1-1-0-release-notes/vmware-cloud-foundation-9-1-1-0-bill-of-material.html
  ("Last Updated November 9, 2026"; 2026-11-10 B 가 읽음). 그 페이지의 50여 행 중 이 표의 여섯 구성 요소만 옮겼다
  (vSAN File Services 9.1.1.0200 25846901 같은 뒤따른 패치 빌드는 "BOM 표에 없음 -- 패치 빌드일 수 있음" 으로 나온다).
  KB 묶음의 같은 문서(vcf91-bill-of-materials-9-1-1, p.566)는 크롤 때 39줄에서 잘려 SDDC Manager·ESX 두 행만 있다.
- 9.1.0: KB 묶음 vcf91-bill-of-materials-9-1-0 (p.501, "VMware Cloud Foundation 9.1 | 12 MAY 2026").
- 9.1.1.x 패치 릴리스 표(…/patch-releases-9-1-1-x.html)는 아직 안 옮겼다 -- 옮기면 "패치 빌드" 판정이 정확해진다.
새 릴리스는 여기에 한 줄 더한다 -- 코드가 아니라 자료다.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

# release -> component -> build / 릴리스 -> 구성 요소 -> 빌드
BOM: Dict[str, Dict[str, str]] = {
    "9.1.1": {"sddc": "25713928", "esx": "25714478", "vcenter": "25712839", "nsx": "25691509",
              "ops": "25679751", "automation": "25714559"},
    "9.1.0": {"sddc": "25371088", "esx": "25370933", "vcenter": "25370922", "nsx": "25318225",
              "ops": "25346025", "automation": "25370929"},
}
SOURCE = "Broadcom VCF 9.1.x Release Notes, 9.1.1 표 2026-11-09 판"
LABEL = {"sddc": "VCF(SDDC Manager)", "vcenter": "vCenter", "nsx": "NSX", "esx": "ESXi"}

_RELEASE = re.compile(r"(\d+\.\d+\.\d+)")
_BUILD = re.compile(r"(\d{7,9})(?!\d)")


def parse(version: str) -> Tuple[str, str]:
    """"9.1.1.0.25713928" / "9.1.1-25714478" -> ("9.1.1", "25713928"). 못 읽으면 빈 문자열.
    Release (three numbers) and build (7-9 digits) out of an Operations version string; "" when absent."""
    text = str(version or "")
    rel = _RELEASE.search(text)
    builds = _BUILD.findall(text)
    return (rel.group(1) if rel else ""), (builds[-1] if builds else "")


def release_of(build: str) -> Optional[str]:
    """이 빌드가 어느 릴리스 BOM 에 있는가(어느 구성 요소든). / Which release's BOM holds this build, for any component."""
    for rel, table in BOM.items():
        if build in table.values():
            return rel
    return None


def judge(release: str, component: str, version: str) -> Tuple[str, str]:
    """(상태, 짧은 설명). 상태: match / other_release / unknown / unread.
    (status, short text). Statuses: match, other_release (a build from another release's BOM), unknown, unread."""
    label = LABEL.get(component, component)
    rel, build = parse(version)
    if not build:
        return "unread", f"{label} 빌드 못 읽음"
    if BOM.get(release, {}).get(component) == build:
        return "match", f"{label} 일치"
    other = release_of(build)
    if other:
        return "other_release", f"{label} {version} 는 {other} BOM 빌드(같은 계열 다른 유지보수 릴리스)"
    return "unknown", f"{label} {version} 는 BOM 표에 없음({rel or '?'}.x 패치 빌드일 수 있음)"


def verdict(instance: str, vcf_version: str,
            domains: Sequence[Tuple[str, str, str, Sequence[str]]]) -> Tuple[str, str, Dict[str, str]]:
    """인스턴스 하나의 대조 줄. domains = [(도메인 이름, vCenter 버전, NSX 버전, [ESXi 버전…])].
    돌려주는 것: (첫 줄 문장, 짧은 꼴(상한에 몰릴 때), {구성요소: 상태}). 릴리스 BOM 이 없으면 ("", "", {}) -- 호출하는 쪽이
    "판정 안 함" 줄을 쓴다. 도메인의 vCenter·NSX·ESXi 빌드를 하나도 못 읽었으면 "판정 못 함" -- 도메인 조회가 실패한 표
    (`- | -`)에 "1/1 모두 BOM 빌드 -- 검증된 조합" 이 나갔다(관리자 QA #439 1번: 159 사고와 같은 꼴). 못 읽은 것은 "다른 것"
    이 아니라 "읽지 못함" 으로 따로 센다(QA 4번).
    One instance's comparison line, its short form (for a tight cap) and the per-component states; ("", "", {}) when
    the release has no BOM table. With no domain build read at all the line is "not judged" -- a failed domain read
    produced "1/1 all BOM builds, validated set" (admin QA on #439, item 1). Unread builds are counted apart (item 4)."""
    release, vcf_build = parse(vcf_version)
    if release not in BOM:
        return "", "", {}
    states: Dict[str, str] = {}
    problems: List[str] = []
    unread: List[str] = []
    brief: List[str] = []          # 짧은 꼴에 들어갈 "어느 구성 요소가 왜" / which component and why, for the short form

    def take(key: str, st: str, text: str, comp: str, ver: str, where: str = "") -> None:
        states[key] = st
        tag = (f"{where} " if where else "") + LABEL.get(comp, comp)
        if st == "unread":
            unread.append(text)
            brief.append(f"{tag} 못 읽음")
        elif st == "other_release":
            problems.append(text)
            brief.append(f"{tag} {release_of(parse(ver)[1])} BOM")
        elif st != "match":
            problems.append(text)
            brief.append(f"{tag} 표 밖")
    st, text = judge(release, "sddc", vcf_version)
    take("sddc", st, text, "sddc", vcf_version)
    for dname, vc, nsx, esxis in domains:
        for comp, ver in (("vcenter", vc), ("nsx", nsx)):
            st, text = judge(release, comp, ver)
            take(f"{dname}/{comp}", st, f"{dname}: {text}", comp, ver, dname)
        if not esxis:
            take(f"{dname}/esx", "unread", f"{dname}: ESXi 빌드 못 읽음(호스트 0대)", "esx", "", dname)
        for ver in sorted(set(esxis)):
            st, text = judge(release, "esx", ver)
            take(f"{dname}/esx/{ver}", st, f"{dname}: {text} ({list(esxis).count(ver)}대)", "esx", ver, dname)
    src = f"VCF {release} BOM(Bill of Materials) 대조 -- 출처 {SOURCE}"
    judged = [k for k, s in states.items() if "/" in k and s != "unread"]
    if not judged:
        line = (f"{src}: 판정 못 함(not judged) -- 도메인의 vCenter·NSX·ESXi 빌드를 하나도 읽지 못함"
                + (f" ({'; '.join(unread)})" if unread else "") + ". 설치된 버전은 아래 표(읽은 만큼).")
        return line, f"VCF {release} BOM 대조: 판정 못 함(not judged, 읽은 도메인 빌드 0개).", states
    checked = len(states)
    ok = sum(1 for s in states.values() if s == "match")
    tail = " 펌웨어·서드파티·Interop Matrix 의 개별 제한은 판정 안 함(not checked)."
    if not problems and not unread:
        body = (f"{instance} 의 VCF·vCenter·NSX·ESXi {ok}/{checked}개 모두 BOM 빌드 -- Broadcom 이 함께 검증한 조합"
                f"(interoperable).")
        short = f"VCF {release} BOM 대조: {ok}/{checked}개 모두 BOM 빌드(검증된 조합)."
    else:
        parts = []
        if problems:
            parts.append(f"다른 것 {len(problems)}개 -- " + "; ".join(problems))
        if unread:
            parts.append(f"읽지 못함 {len(unread)}개(판정 밖, not read) -- " + "; ".join(unread))
        body = f"{instance} 에서 {ok}/{checked}개 일치, " + "; ".join(parts) + "."
        short = (f"VCF {release} BOM 대조: {ok}/{checked}개 일치, 다른 것 {len(problems)}, 읽지 못함 {len(unread)}"
                 f" ({'; '.join(brief)}).")
    return f"{src}: {body}{tail}", short, states
