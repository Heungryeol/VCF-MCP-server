#!/usr/bin/env python3
"""Packer 가 내보낸 OVF 에 vApp 속성(ProductSection)을 추가합니다.

vCenter 에서 OVA 를 배포할 때 아래 값을 입력받고, VM 안에서는
`vmtoolsd --cmd 'info-get guestinfo.ovfEnv'` 로 읽어 brcm-firstboot 가 적용합니다.

  add_ovf_properties.py <file.ovf> <version>
"""
from __future__ import annotations

import hashlib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

OVF_NS = "http://schemas.dmtf.org/ovf/envelope/1"

# (카테고리, key, type, 기본값, 레이블, 설명, password, qualifiers)
PROPERTIES = [
    ('1. 네트워크', 'guestinfo.hostname', 'string', 'brcm-mcp.example.lab', '호스트 이름 (FQDN)', 'DNS 에 등록할 이름', False, 'MinLen(1)'),
    ('1. 네트워크', 'guestinfo.ipaddress', 'string', '', 'IP 주소', '비워 두면 DHCP. Private AI Services 에 등록할 주소이므로 고정 IP 권장', False, None),
    ('1. 네트워크', 'guestinfo.netprefix', 'string', '24', '넷마스크 접두사 길이', '예: 24', False, None),
    ('1. 네트워크', 'guestinfo.gateway', 'string', '', '기본 게이트웨이', '', False, None),
    ('1. 네트워크', 'guestinfo.dns', 'string', '', 'DNS 서버', '쉼표로 구분 (예: 10.0.0.10,10.0.0.11)', False, None),
    ('1. 네트워크', 'guestinfo.domain', 'string', '', 'DNS 검색 도메인', '예: example.lab', False, None),
    ('1. 네트워크', 'guestinfo.ntp', 'string', '', 'NTP 서버', '쉼표로 구분', False, None),
    ('2. 계정', 'guestinfo.root_password', 'string', '', 'root 비밀번호', 'VM 콘솔/SSH 관리용 (8자 이상)', True, 'MinLen(8)'),
    ('2. 계정', 'guestinfo.ssh_enabled', 'boolean', 'True', 'SSH 허용', 'root 비밀번호로 SSH 접속 허용. 끄면 콘솔에서만 관리', False, None),
    ('3. vCenter', 'guestinfo.vc_host', 'string', '', 'vCenter 주소', 'FQDN 또는 IP. 비우면 vcenter_* 도구를 띄우지 않음', False, None),
    ('3. vCenter', 'guestinfo.vc_user', 'string', '', 'vCenter 계정', '읽기 전용 계정 권장', False, None),
    ('3. vCenter', 'guestinfo.vc_password', 'string', '', 'vCenter 비밀번호', '', True, None),
    ('4. NSX', 'guestinfo.nsx_host', 'string', '', 'NSX Manager 주소', 'FQDN 또는 VIP. 비우면 nsx_* 도구를 띄우지 않음', False, None),
    ('4. NSX', 'guestinfo.nsx_user', 'string', '', 'NSX 계정', '', False, None),
    ('4. NSX', 'guestinfo.nsx_password', 'string', '', 'NSX 비밀번호', '', True, None),
    ('5. VCF Operations', 'guestinfo.ops_host', 'string', '', 'VCF Operations 주소', 'FQDN 또는 IP. 비우면 ops_* 도구를 띄우지 않음', False, None),
    ('5. VCF Operations', 'guestinfo.ops_user', 'string', '', 'Operations 계정', '', False, None),
    ('5. VCF Operations', 'guestinfo.ops_password', 'string', '', 'Operations 비밀번호', '', True, None),
]


def build_product_section(version: str) -> str:
    """ovf: 접두사를 쓰는 ProductSection XML 문자열 (원본 OVF 서식은 그대로 둠)."""
    out = ['  <ovf:ProductSection ovf:required="false">',
           "    <ovf:Info>BRCM MCP 게이트웨이 설정</ovf:Info>",
           "    <ovf:Product>BRCM MCP gateway (vCenter, NSX, VCF Operations)</ovf:Product>",
           "    <ovf:Vendor>Internal</ovf:Vendor>",
           f"    <ovf:Version>{escape(version)}</ovf:Version>",
           f"    <ovf:FullVersion>{escape(version)}</ovf:FullVersion>"]
    current = None
    for cat, key, typ, default, label, desc, password, qual in PROPERTIES:
        if cat != current:
            out.append(f"    <ovf:Category>{escape(cat)}</ovf:Category>")
            current = cat
        attrs = (f'ovf:key="{key}" ovf:type="{typ}" ovf:userConfigurable="true" '
                 f'ovf:value={quoteattr(default)}')
        if password:
            attrs += ' ovf:password="true"'
        if qual:
            attrs += f" ovf:qualifiers={quoteattr(qual)}"
        out.append(f"    <ovf:Property {attrs}>")
        out.append(f"      <ovf:Label>{escape(label)}</ovf:Label>")
        out.append(f"      <ovf:Description>{escape(desc)}</ovf:Description>")
        out.append("    </ovf:Property>")
    out.append("  </ovf:ProductSection>")
    return "\n".join(out)


def main() -> None:
    ovf_path, version = Path(sys.argv[1]), sys.argv[2]
    text = ovf_path.read_text(encoding="utf-8")

    # 기존 ProductSection 제거 (재실행 대비)
    text = re.sub(r"\s*<(?:ovf:)?ProductSection\b.*?</(?:ovf:)?ProductSection>", "", text, flags=re.S)

    # Envelope 에 ovf 접두사 선언 보장
    env = re.search(r"<(?:ovf:)?Envelope\b[^>]*>", text)
    if env is None:
        sys.exit("Envelope 를 찾을 수 없습니다.")
    if f'xmlns:ovf="{OVF_NS}"' not in env.group(0):
        text = text[:env.end() - 1] + f' xmlns:ovf="{OVF_NS}"' + text[env.end() - 1:]

    # OVF 환경을 guestinfo 로 전달 (VM 안에서 VMware Tools 로 읽음)
    hw = re.search(r"<((?:ovf:)?VirtualHardwareSection)\b([^>]*)>", text)
    if hw is None:
        sys.exit("VirtualHardwareSection 을 찾을 수 없습니다.")
    if "transport=" not in hw.group(2):
        tag = hw.group(0)[:-1] + ' ovf:transport="com.vmware.guestInfo">'
        text = text[:hw.start()] + tag + text[hw.end():]
    close = re.search(r"</(?:ovf:)?VirtualHardwareSection>", text)
    text = text[:close.end()] + "\n" + build_product_section(version) + text[close.end():]
    ovf_path.write_text(text, encoding="utf-8")

    # 매니페스트(.mf) 갱신
    mf = ovf_path.with_suffix(".mf")
    if mf.exists():
        data = ovf_path.read_bytes()
        lines = []
        for line in mf.read_text().splitlines():
            if f"({ovf_path.name})" in line:
                algo = line.split("(")[0].strip()
                h = hashlib.new(algo.lower().replace("-", ""), data).hexdigest()
                line = f"{algo}({ovf_path.name})= {h}"
            lines.append(line)
        mf.write_text("\n".join(lines) + "\n")
    ET.fromstring(text.encode("utf-8"))  # 결과가 올바른 XML 인지 확인
    print(f"vApp 속성 {len(PROPERTIES)}개 추가: {ovf_path}")


if __name__ == "__main__":
    main()
