# VCF MCP Server 매뉴얼 (v0.9.1)

1. [무엇인가](#1-무엇인가)
2. [준비물](#2-준비물)
3. [OVA 빌드](#3-ova-빌드)
4. [OVA 임포트](#4-ova-임포트)
5. [인프라 연결](#5-인프라-연결)
6. [AI 에이전트에 등록](#6-ai-에이전트에-등록)
7. [운영](#7-운영)
8. [동작 원리](#8-동작-원리)
9. [문제 해결](#9-문제-해결)

---

## 1. 무엇인가

Photon OS 5 기반의 VM 한 대입니다. 안에서 MCP 서버 하나가 `http://<VM>:8080/mcp` 로 뜨고,
AI 에이전트(예: VMware Private AI Services 의 에이전트)가 이 주소를 MCP 도구로 등록해 씁니다.

- 연결 대상: vCenter, NSX, VCF Operations, VCF Operations for Logs
- 지원 환경: VCF 9.x · VCF 5.x · vSphere 8.0 · vSphere 7.0 (여러 인프라를 함께 등록 가능)
- 모든 호출은 읽기 전용입니다. 설정을 바꾸는 API 는 부르지 않습니다.
- 제품 문서·KB 묶음(`kb/`)이 VM 안에 적재돼 "어떻게 해?" 류 질문에 문서로 답합니다.

## 2. 준비물

### 딜리버리 흐름 한눈에

OVA 는 **테스트(빌드) 환경**에서 한 번 만들고, 그 **OVA 파일만** 고객 환경으로 가져가 설치합니다. 고객 환경에는 빌드 도구도 인터넷도 필요 없습니다.

```mermaid
flowchart LR
  subgraph T["① 테스트(빌드) 환경 — 인터넷 필요"]
    A["작업 PC (리눅스)<br/>git · packer · ovftool · xorriso"]
    I["Photon OS 5.0 ISO<br/>(받아서 데이터스토어에 올림)"]
    B["빌드용 vCenter"]
    C["빌드 VM<br/>brcm-mcp-photon5-build"]
    D["dist/brcm-mcp-버전-커밋.ova<br/>+ .sha256"]
    A -- "build-ova.sh 한 번" --> B
    I --> B
    B -- "Packer 자동: 무인 설치 → 코드·패키지 설치 → 오프라인 시험" --> C
    C -- "OVA 로 내보냄" --> D
  end
  D -- "② OVA 파일 반출<br/>(USB·파일 전송, sha256 확인)" --> E
  subgraph K["③ 고객 환경 — 인터넷 없어도 됨"]
    E["고객 vCenter<br/>OVF 템플릿 배포"]
    F["어플라이언스 VM<br/>첫 부팅: 네트워크·계정·제품 연결"]
    G["AI 에이전트에 MCP 등록"]
    E --> F --> G
  end
```

| 단계 | 어디서 | 하는 일 | 장 |
|---|---|---|---|
| ① 준비 | 테스트 환경 | 작업 PC 에 도구 설치, Photon OS 5.0 ISO 를 받아 **빌드용** vCenter 의 데이터스토어에 올림 | 2장 |
| ① 빌드 | 테스트 환경 | `build-ova.sh` 한 번. VM 만들기·패키지 설치·시험은 Packer 가 자동으로 합니다(손으로 VM 을 만들거나 패키지를 설치하지 않습니다). 끝나면 빌드 VM 을 지웁니다 | 3장 |
| ② 반출 | 테스트 → 고객 | `dist/` 의 `.ova` 와 `.sha256` 두 파일을 옮기고, 고객 쪽에서 체크섬을 확인 | 3·4장 |
| ③ 설치 | 고객 환경 | 고객 vCenter 에 "OVF 템플릿 배포"(작업 PC 가 고객 vCenter 에 닿으면 `deploy-ova.sh` 도 가능) | 4장 |
| ③ 연결·등록 | 고객 환경 | 제품 연결 확인·추가, AI 에이전트에 MCP 주소 등록 | 5·6장 |

빌드용 vCenter 는 고객 vCenter 가 아니어도 됩니다(테스트 랩의 vCenter 를 씁니다). 같은 OVA 하나로 여러 고객에 설치할 수 있습니다.

### 테스트(빌드) 환경

**작업 PC**: 빌드를 실행할 리눅스 한 대

| 필요한 것 | 비고 |
|---|---|
| `git`, `python3` | |
| `packer` 1.10 이상 | vSphere 플러그인은 `build-ova.sh` 가 `packer init` 으로 받습니다 |
| `ovftool` | Broadcom 지원 포털에서 받습니다(아래 "미리 받아 둘 것") |
| 인터넷 | `packer init` 이 vSphere 플러그인을 받습니다 |
| `xorriso` | 무인 설치 ISO 를 만드는 데 씁니다 |

**미리 받아 둘 것**

| 파일 | 받는 곳 |
|---|---|
| Photon OS 5.0 ISO(x86_64) | [Downloading Photon OS](https://github.com/vmware/photon/wiki/Downloading-Photon-OS) 의 **5.0 GA** 항목. 빌드용 vCenter 에 올릴 것은 **Full ISO**(약 4.4GB), 작업 PC 를 만들 때는 Full 또는 Minimal ISO(약 540MB) |
| OVF Tool(Linux) | Broadcom 지원 포털: ① [support.broadcom.com](https://support.broadcom.com) 접속 → ② Broadcom 계정으로 로그인 → ③ **My Downloads** → ④ 검색창에 **OVF Tool** → ⑤ Linux x86_64 판 다운로드. 판에 따라 `VMware-ovftool-<버전>-lin.x86_64.bundle` 또는 `.zip` 입니다 — 아래 4) 에 두 꼴의 설치가 다 있습니다 |

#### 작업 PC 를 Photon OS 5.0 VM 으로 만들 때

작업 PC 는 손으로 한 번 만드는 VM 입니다. **빌드 VM**(`brcm-mcp-photon5-build`)과는 다릅니다. 빌드 VM 은 3장에서 Packer 가 만듭니다. 빌드가 성공하면 빌드 VM 은 남으니 직접 지웁니다. 실패하면 Packer 가 지웁니다.

| 항목 | 값 |
|---|---|
| OS | Photon OS 5.0, x86_64, **Minimal** 설치(빌드용 vCenter 에 올릴 ISO 와 같은 것) |
| vCPU / 메모리 / 디스크 | 2 / 4GB / 40GB |
| 네트워크 | 고정 IP 1개. 인터넷(Photon 저장소·HashiCorp·GitHub)과 빌드용 vCenter·ESXi 의 443, 빌드 VM 의 22 로 나갈 수 있어야 합니다. DNS 로 vCenter·ESXi 호스트 이름을 풀 수 있어야 합니다(내보내기가 ESXi 이름으로 갑니다) |

**VM 만들기와 Photon 설치 화면**

1. 빌드용 vCenter 에서 새 VM 을 만듭니다: 게스트 OS 는 **Linux → VMware Photon OS (64-bit)**, 위 표의 vCPU·메모리·디스크, 네트워크는 인터넷과 vCenter 에 닿는 포트그룹, CD/DVD 에 Photon 5.0 ISO 를 연결(전원 켤 때 연결)합니다.
2. 전원을 켜고 콘솔에서 설치 화면을 따라갑니다(화살표로 고르고 Enter, 다음은 `<Next>`).

   | 화면 | 고를 것 |
   |---|---|
   | 부트 메뉴 | **Install** |
   | 라이선스(EULA) | **Accept** |
   | 디스크·파티션 | 표시된 디스크 하나 그대로(자동 파티션) |
   | Select Installation | **Photon Minimal** |
   | Select Linux kernel to install | **Generic** — 빌드 PC 가 하는 일에는 커널 종류가 상관없습니다. 다만 **VMware hypervisor optimized 는 고르지 마세요**: Photon Minimal 과 함께 고르면 설치 중 `Exception: … Attempting to install more than one linux flavor` 로 멈춥니다(실제 설치에서 겪음). 멈췄으면 쉘에서 `reboot` 하고 처음부터 다시 설치합니다 |
   | 네트워크 | **Configure network manually** 로 고정 IP·넷마스크·게이트웨이·DNS 를 넣습니다(DHCP 를 쓰는 네트워크면 DHCP 를 골라도 됩니다) |
   | Hostname | 예: `mcp-workpc` |
   | Root password | 두 번 입력합니다(이 VM 의 root 비밀번호). 너무 단순한 비밀번호는 설치 프로그램이 받지 않습니다 |
   | 확인 | **Yes** 로 설치 시작 → 끝나면 Enter 로 재부팅 |

3. 재부팅할 때 vSphere 가 "CD-ROM door is locked … disconnect anyway?" 같은 VM 질문을 띄우면 **Yes** 를 고릅니다. 그 뒤 VM 설정에서 CD/DVD 의 ISO 연결이 끊겼는지 확인합니다(다음 부팅에 다시 설치 화면이 뜨지 않게).

설치가 끝나면 콘솔에서 root 로 로그인해 아래 명령을 차례로 실행합니다.

```bash
# 1) OS 패키지 (Photon 5 저장소)
tdnf -y install git python3 xorriso tar procps-ng curl open-vm-tools
systemctl enable --now vmtoolsd   # vCenter 에 IP 가 보이게
install -d -m 0755 /usr/local/bin /etc/profile.d   # Minimal 에는 없을 수 있습니다
echo "$PATH" | tr ':' '\n' | grep -qx /usr/local/bin || echo 'export PATH=/usr/local/bin:$PATH' > /etc/profile.d/local-bin.sh
export PATH=/usr/local/bin:$PATH

# 2) zip 을 푸는 함수 — Photon 5 저장소에는 unzip 이 없습니다.
#    python3 로 풀되 실행 권한과 심볼릭 링크를 그대로 살립니다
unzip_keep() {   # unzip_keep <zip 파일> <풀 폴더>
python3 - "$1" "$2" <<'PY'
import os, stat, sys, zipfile
src, dst = sys.argv[1], os.path.abspath(sys.argv[2])
with zipfile.ZipFile(src) as z:
    for i in z.infolist():
        path = os.path.abspath(os.path.join(dst, i.filename))
        if not path.startswith(dst + os.sep) \
                or not os.path.realpath(os.path.dirname(path)).startswith(os.path.realpath(dst)):
            sys.exit("unsafe path in zip: " + i.filename)
        mode = i.external_attr >> 16
        if i.is_dir():
            os.makedirs(path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.lexists(path):
            os.remove(path)
        if stat.S_ISLNK(mode):
            target = z.read(i).decode()
            if os.path.isabs(target) or ".." in target.split("/"):
                sys.exit("unsafe link in zip: " + i.filename)
            os.symlink(target, path)
            continue
        with z.open(i) as r, open(path, "wb") as w:
            w.write(r.read())
        if stat.S_IMODE(mode):
            os.chmod(path, stat.S_IMODE(mode))
PY
}

# 3) packer — HashiCorp 배포본
PACKER_VER=1.14.3
cd /tmp
curl -fLO https://releases.hashicorp.com/packer/${PACKER_VER}/packer_${PACKER_VER}_linux_amd64.zip
curl -fLO https://releases.hashicorp.com/packer/${PACKER_VER}/packer_${PACKER_VER}_SHA256SUMS
grep "_linux_amd64.zip" packer_${PACKER_VER}_SHA256SUMS | sha256sum -c -   # "OK" 가 나와야 합니다
unzip_keep packer_${PACKER_VER}_linux_amd64.zip /tmp/packer-${PACKER_VER}
install -m 0755 /tmp/packer-${PACKER_VER}/packer /usr/local/bin/packer
packer version

# 4) ovftool — "미리 받아 둘 것" 의 OVF Tool 파일을 작업 PC 의 /tmp 에 하나만 둡니다(넣는 방법은 아래).
#    파일 이름은 받은 그대로 적습니다.
#    .bundle 이면(보통): 설치 프로그램을 실행합니다 — /usr/bin/ovftool 로 설치됩니다
sh /tmp/VMware-ovftool-<버전>-lin.x86_64.bundle --eulas-agreed --required --console
#    .zip 이면: 풀어서 링크를 겁니다
#      unzip_keep /tmp/VMware-ovftool-<버전>-lin.x86_64.zip /opt
#      chmod 0755 /opt/ovftool/ovftool /opt/ovftool/ovftool.bin
#      ln -sf /opt/ovftool/ovftool /usr/local/bin/ovftool
ovftool --version

# 5) 확인 — 다섯 줄 모두 경로가 나와야 합니다
for c in packer ovftool python3 xorriso git; do command -v "$c" || echo "없음: $c"; done
```

- **ovftool 파일 넣기**: 새로 설치한 Photon 은 root 의 SSH 로그인을 받지 않습니다. 잠깐 열어 `scp` 로 넣고 다시 닫습니다.
  ```bash
  sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config && systemctl restart sshd   # 열기
  # (다른 PC 에서) scp VMware-ovftool-<버전>-lin.x86_64.bundle root@<작업 PC IP>:/tmp/
  sed -i 's/^PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && systemctl restart sshd      # 닫기
  ```
- `tdnf` 가 저장소에 닿지 못하면 `/etc/yum.repos.d/` 의 `baseurl` 과 프록시 설정을 확인합니다.
- `.bundle` 설치가 끝나지 않거나 `ovftool --version` 이 라이브러리를 찾지 못한다고 하면, 메시지에 나온 패키지·라이브러리를 `tdnf` 로 설치한 뒤 다시 실행합니다.
- root 비밀번호가 만료됐다며 바꾸라고 하면 새 비밀번호로 바꾼 뒤 이어 갑니다.
- `packer` 의 vSphere 플러그인은 따로 설치하지 않습니다. `build-ova.sh` 가 `packer init` 으로 받습니다.

**빌드용 vCenter**(빌드 VM 을 잠깐 띄우는 곳 — 테스트 랩의 vCenter)

- 데이터스토어에 **Photon OS 5.0 Full ISO**(x86_64)를 올려 둡니다(받는 곳은 위 "미리 받아 둘 것").
- 작업 PC 에서 이 vCenter 와 ESXi 호스트의 443 으로 닿아야 합니다(Packer·ovftool 이 씁니다).
- 빌드 VM 이 쓸 **고정 IP 하나**와, 그 네트워크에서 **Photon 패키지 저장소·PyPI·GitHub 로 나가는 길**(빌드 중 OS 패키지, 파이썬 패키지, vSphere API 스펙을 받습니다).
- 작업 PC 에서 빌드 VM 으로 SSH(22) 가 닿아야 합니다.

### 고객 환경

**고객 vCenter**: OVA 를 배포할 곳. "OVF 템플릿 배포" 권한이 있는 계정이면 됩니다.

**어플라이언스 VM**: vCPU 2, 메모리 4GB, 디스크 40GB, 고정 IP 1개.
VM 에서 각 제품(vCenter·NSX·Operations, VCF 면 SDDC Manager)의 443 포트로 나갈 수 있어야 하고, 에이전트에서 VM 의 8080 으로 들어올 수 있어야 합니다. `brcm-setup update` 로 새 버전을 받으려면 VM 에서 GitHub·PyPI 로도 나갈 수 있어야 합니다.

**제품 계정**: 제품마다 읽기 전용 계정을 권합니다.

> 고객 환경에 인터넷이 전혀 없어도 됩니다 — 테스트 환경에서 빌드한 OVA 파일만 옮기면 됩니다. 이미 떠 있는 VM 의 코드를 올릴 때는 `deploy/airgap/` 의 키트를 씁니다(7장).

## 3. OVA 빌드

```bash
git clone https://github.com/Heungryeol/VCF-MCP-server.git
cd VCF-MCP-server
cp deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl.example deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
vi deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
```

채울 값:

| 항목 | 뜻 |
|---|---|
| `vcenter_server`, `vcenter_username` | 빌드 VM 을 띄울 vCenter |
| `datacenter`, `cluster`, `datastore`, `network` | 빌드 VM 이 놓일 곳 |
| `iso_path` | 올려 둔 Photon 5 ISO: `[데이터스토어] 폴더/파일.iso` |
| `build_ip`, `build_prefix`, `build_gateway`, `build_dns` | 빌드 동안만 쓰는 고정 주소 |
| `build_password` | 빌드 VM 의 임시 root 비밀번호(OVA 에서는 잠깁니다) |

빌드:

```bash
read -rs PKR_VAR_vcenter_password && export PKR_VAR_vcenter_password   # 화면에 보이지 않게 입력
./deploy/ova/build-ova.sh
```

일어나는 일:

1. 지금 체크아웃된 커밋을 git bundle 로 묶습니다(커밋되지 않은 수정이 있으면 멈춥니다).
2. Packer 가 Photon 5 VM 을 무인 설치하고, 코드를 `/opt/brcm-mcp` 에 clone 한 뒤 `install.sh` 를 돌립니다.
3. VM 안에서 **오프라인 시험**(게이트웨이, 네 제품 서버, 설치 도구)과 서비스 기동 확인이 돕니다. 하나라도 실패하면 OVA 가 만들어지지 않습니다.
4. 배포 화면의 입력 칸(vApp 속성)을 더해 `dist/brcm-mcp-<버전>-<커밋>.ova`(예: `brcm-mcp-0.9.1-1a2b3c4.ova`)와 `.sha256` 을 만듭니다.

끝나면 빌드용 vCenter 에 남은 **빌드 VM(`brcm-mcp-photon5-build`)을 지웁니다**(빌드 IP 를 쥐고 있습니다).

고객에게 가져갈 것은 `dist/` 의 두 파일뿐입니다: `brcm-mcp-<버전>-<커밋>.ova` 와 `brcm-mcp-<버전>-<커밋>.ova.sha256`.
실패 원인을 VM 안에서 보고 싶으면 `ON_ERROR=abort ./deploy/ova/build-ova.sh` 로 빌드 VM 을 남깁니다.

## 4. OVA 임포트

고객 환경에서 합니다. 먼저 옮겨 온 파일이 온전한지 확인합니다 — 두 값이 같아야 합니다.

```bash
sha256sum brcm-mcp-<버전>-<커밋>.ova      # 계산한 값
cat brcm-mcp-<버전>-<커밋>.ova.sha256     # 빌드 때 적은 값(뒤의 경로는 무시)
```

고객 현장에서는 보통 방법 B(vSphere Client)를 씁니다. 방법 A 는 작업 PC 가 고객 vCenter 에 닿을 때 씁니다.

### 방법 A — 스크립트(ovftool)

```bash
cp deploy/ova/deploy.env.example deploy/ova/deploy.env
vi deploy/ova/deploy.env        # 배포할 vCenter, VM 이름·IP, 연결할 제품 주소
./deploy/ova/deploy-ova.sh      # 비밀번호(vCenter, VM root, 각 제품)는 실행 중에 묻습니다
```

끝나면 MCP 주소와 다음에 할 일을 출력합니다. 출력에 나오는 `brcm-setup deploy-key` 는 비공개 저장소에서 받을 때만 필요하므로 건너뜁니다.

### 방법 B — vSphere Client

"OVF 템플릿 배포" 에서 옮겨 온 OVA 를 고르고 입력 칸을 채웁니다.

| 묶음 | 입력 칸 |
|---|---|
| 1. 네트워크 | 호스트 이름(FQDN), IP 주소(비우면 DHCP), 접두사 길이, 게이트웨이, DNS, 검색 도메인, NTP |
| 2. 계정 | root 비밀번호(8자 이상), SSH 허용 |
| 3. vCenter | 주소, 계정, 비밀번호 — 주소를 비우면 vCenter 도구를 띄우지 않음 |
| 4. NSX | 주소, 계정, 비밀번호 |
| 5. VCF Operations | 주소, 계정, 비밀번호 |

첫 부팅 때 이 값이 적용되고, VM 마다 새 MCP 토큰이 만들어집니다.
제품 칸을 비우고 배포한 뒤 5장의 `brcm-setup infra add` 로 연결해도 됩니다.

### 확인

```bash
ssh root@<VM 주소>
brcm-setup status      # 무엇이 떠 있는지, 어느 제품이 연결됐는지
curl http://<VM 주소>:8080/healthz
```

## 5. 인프라 연결

### 등록

```bash
brcm-setup infra add            # 종류를 고르고 주소·계정을 묻습니다(비밀번호는 화면에 보이지 않음)
brcm-setup infra add --dry-run  # 무엇이 바뀌는지만 보기
brcm-setup infra list           # 등록된 인프라와 주소, 계정이 설정됐는지(값은 보이지 않음)
brcm-setup infra remove <이름>
```

고르는 종류: `1` VCF 9.x · `2` VCF 5.x · `3` vSphere 8.0 · `4` vSphere 7.0.

- **VCF**: SDDC Manager 주소·계정을 물어 그 인스턴스의 vCenter·NSX 를 찾습니다(못 찾으면 직접 묻습니다). 첫 VCF 의 SDDC Manager 계정은 찾는 데 한 번만 쓰고 저장하지 않습니다. Operations 를 함께 등록하면 알림·지표·로그 도구가 뜹니다.
- **vSphere(레거시 vCenter)**: vCenter 만 연결합니다. 이 인프라의 질문은 vCenter 도구만 답합니다(NSX·Operations·Logs 없음).
- 인프라가 둘 이상이면 답의 첫 줄이 어느 인프라의 값인지 밝히고, 이름을 붙여 물으면 그 인프라로 갑니다(예: "<이름> 호스트 목록 보여줘").

### 확인

```bash
brcm-setup check         # 설정된 계정으로 vCenter / NSX / Operations 에 로그인
brcm-setup fleet-probe   # VCF: SDDC Manager 가 준 도메인과 찾은 계정(비밀번호는 가림)
brcm-setup selftest      # 에이전트가 여는 것과 같은 MCP 세션(토큰, 도구 목록)
brcm-setup ask vcenter_query "호스트 목록 보여줘"   # 도구를 직접 불러 답 보기
```

설정 파일을 직접 고치려면 `brcm-setup config`(저장하면 서비스가 다시 뜹니다).
VCF Operations for Logs 는 기본값 `LOGS_HOST=auto` 로 Operations 계정을 써서 찾습니다.

## 6. AI 에이전트에 등록

연결을 마친 MCP 서버를 VCF 의 **Private AI Services(PAIS)** 에이전트에 붙이고, 사용자는 **Open WebUI** 에서 그 에이전트와 대화합니다.
Open WebUI pipe(6.5)는 **PAIS 앞에 Authentik 이 있는 구성**을 전제로 합니다(Authentik OAuth2 password grant 로 토큰을 받습니다).
에이전트에 넣을 지시문과 Open WebUI 에 올릴 pipe 코드는 이 저장소에 있습니다.

| 파일 | 쓰는 곳 |
|---|---|
| `pais/agent-instructions.txt` | PAIS 에이전트의 **Instructions** 칸(파일 내용 전체, 약 18,000자) |
| `pais/agent-description.txt` | PAIS 에이전트의 **Description** 칸 |
| `openwebui/pais_multi_agent_pipe.py` | Open WebUI 의 **Function**(pipe) — PAIS 에이전트를 Open WebUI 모델 목록에 보여 줍니다 |
| `openwebui/update_function.py` | 이미 올린 pipe 코드를 새 버전으로 바꿀 때(선택) |

### 6.1 MCP 주소와 토큰 확인 (VM 에서)

```bash
brcm-setup selftest  # 에이전트가 여는 것과 같은 MCP 세션 — 도구 목록이 나와야 합니다
brcm-setup token     # PAIS 에 넣을 헤더 한 줄: "Authorization: Apikey <토큰>"
```

| 항목 | 값 |
|---|---|
| URL | `http://<VM 주소>:8080/mcp` |
| 전송 방식 | Streamable HTTP |
| 헤더 | 이름 `Authorization`, 값은 `brcm-setup token` 출력에서 콜론(`:`) 뒤 전부(보통 `Apikey <토큰>`) |

PAIS 가 돌고 있는 곳(Supervisor 네임스페이스)에서 VM 의 8080 으로 닿아야 합니다.

### 6.2 PAIS 에 MCP 서버 등록

1. VCF Automation 에 로그인해 조직을 고르고 **Build & Deploy** → 네임스페이스 → **Services** → **Private AI** 로 들어갑니다(Private AI Services 화면).
2. 왼쪽 메뉴 **MCP** → **MCP Servers** 에서 오른쪽 위 **ADD SERVER** 를 누릅니다.

   ![MCP Servers 화면 — 오른쪽 위 ADD SERVER](images/pais-mcp-servers.png)

3. **Add MCP Server** 창에 값을 넣고 **ADD** 를 누릅니다.

   ![Add MCP Server 창](images/pais-add-mcp-server.png)

   | 칸 | 값 |
   |---|---|
   | Name | 예: `vcf-mcp` |
   | URL | `http://<VM 주소>:8080/mcp` |
   | Transport | `Streamable HTTP` |
   | TLS verification mode | URL 이 `http://` 이면 TLS 를 쓰지 않으므로 기본값(Full Verification) 그대로 둡니다. MCP 서버는 기본으로 `http` 만 엽니다. 리버스 프록시 등으로 `https://` 로 노출하고 사설 CA 를 쓰면 None(insecure)을 고르거나 PAIS 쪽에 그 CA 를 신뢰시킵니다 |
   | Description | 자유롭게(비워도 됨) |
   | Headers | **ADD HEADER** → 이름 `Authorization`, 값은 `brcm-setup token` 출력의 콜론 뒤 전부(보통 `Apikey <토큰>`) |

   토큰 헤더는 **꼭 넣어야 합니다.** OVA 는 설치 때 토큰을 만들어 켜 두므로(`MCP_API_TOKEN`), 헤더 없이 등록하면 서버가 401 을 돌려주고 도구 목록이 나오지 않습니다.

4. 도구 목록이 나오면 **APPROVE ALL TOOLS** 를 누릅니다. 네 제품(vCenter·NSX·Operations·Logs)이 모두 연결된 기본 설정에서는 도구 10개가 보입니다: `vcenter_query` · `vcenter_server_info` · `nsx_query` · `nsx_server_info` · `ops_query` · `ops_top_n` · `ops_get_metric` · `logs_query` · `logs_incident` · `logs_correlate`. 연결된 제품의 도구만 보입니다(vSphere 만 등록하면 `vcenter_*` 둘). 지금 어떤 도구가 있는지는 `brcm-setup selftest` 가 보여 줍니다.

- PAIS 에서는 등록한 헤더를 고칠 수 없습니다. `brcm-setup token rotate` 로 토큰을 바꾸면 서버를 지우고 다시 등록합니다.
- `brcm-setup update` 로 도구가 늘거나 바뀐 버전을 받았으면(`brcm-setup selftest` 의 도구 목록이 달라졌으면), 서버를 지우고 다시 등록한 뒤 **APPROVE ALL TOOLS** 를 다시 누릅니다(PAIS 는 처음 받은 도구 목록을 기억합니다).
- **서버를 다시 등록했으면 에이전트에도 도구를 다시 붙입니다**: 에이전트 편집 → **Tools** 에서 옛 도구를 빼고 **Add tools** 로 새로 승인된 도구를 고른 뒤 저장합니다(6.3 의 3단계). 하지 않으면 에이전트가 지워진 서버의 도구를 가리킨 채 남습니다.

### 6.3 PAIS 에이전트 만들기

1. **Agent Builder** → **Create Agent**.
2. 값을 넣습니다.

   | 항목 | 값 |
   |---|---|
   | Name | 예: `vcf-ops-agent` |
   | Description | `pais/agent-description.txt` 내용 |
   | Model Endpoint | **도구 호출(tool calling)을 지원하는** 모델 |
   | Instructions | 켜고 `pais/agent-instructions.txt` 내용 **전체**를 붙여 넣습니다(줄이지 않습니다) |
   | Knowledge base | 붙이지 않습니다 — 문서·KB 검색은 MCP 서버가 합니다 |
   | Session | **Use session 은 Off** — 이어 보기("나머지 보여줘")는 서버가 기억합니다. 켜면 대화가 길어질수록 턴이 무거워집니다 |

3. **Tools** → **Add tools** 에서 6.2 에서 승인한 도구를 모두 고르고 **Create** 합니다.

지시문은 **컨텍스트 16K 이상** 모델에 맞춘 것입니다. 이 저장소에는 4K 모델용 지시문이 없으므로 4K 모델은 지원하지 않습니다(지시문만으로 4K 를 넘습니다).

| 시험한 조합 | 값 |
|---|---|
| 모델 | `gemma-4-26b-a4b-gptq` |
| 서빙 | vLLM 0.30.0 — `--max-model-len 16384 --gpu-memory-utilization 0.85 --max-num-seqs 16 --enable-prefix-caching --enable-auto-tool-choice --tool-call-parser gemma4 --reasoning-parser gemma4 --language-model-only` |
| PAIS 모델 설정 | 응답 토큰 상한(`max_tokens`) **1,500 이상** — 작으면 표가 있는 답이 중간에 잘립니다 |
| 서버 답 크기 | `brcm-setup profile 16k`(OVA 기본값과 같음) |

다른 모델도 도구 호출을 지원하고 컨텍스트가 16K 이상이면 쓸 수 있지만, 위 조합 말고는 시험하지 않았습니다.

### 6.4 Playground 에서 확인

Agent Builder 의 **Playground** 에서 새 세션으로 물어봅니다.

| 질문 | 불려야 하는 도구 | 정상 |
|---|---|---|
| `VM 목록 보여줘` → `나머지 보여줘` | `vcenter_query` 두 번 | 표, 이어지는 표 |
| `NSX 알람 보여줘` | `nsx_query` | NSX 알람 표 |
| `지난 일주일 동안 CPU 사용률이 가장 높았던 VM 5개` | `ops_query` 또는 `ops_top_n` | Operations 값 |
| `NSX 인증서 교체는 어떻게 해?` | `nsx_query` | 문서 답 |

도구를 부르지 않고 말로만 답하면 모델이 도구 호출을 지원하지 않거나 Tools 에 도구가 붙지 않은 것입니다.
VM 에서 `brcm-setup calls` 로 게이트웨이가 받은 호출을 볼 수 있습니다.

### 6.5 Open WebUI 에 pipe 올리기

pipe 는 PAIS 의 OpenAI 호환 API 로 에이전트 목록을 읽어 Open WebUI 모델로 보여 주고, 질문을 그 에이전트로 넘깁니다.
PAIS 토큰은 **Authentik 의 OAuth2 password grant** 로 받습니다(PAIS 앞에 Authentik 이 있는 구성). 다른 IdP 를 쓰면 토큰을 받는 부분(`_fetch_token`)을 그 IdP 에 맞게 바꿔야 합니다.

1. Open WebUI 에 관리자로 로그인 → **관리자 패널 → Functions → + (새 Function)**.
2. 이름을 정하고(예: `PAIS Multi Agent Pipe`) 코드 칸을 `openwebui/pais_multi_agent_pipe.py` 내용으로 바꾼 뒤 **저장**하고 **켭니다**.
3. Function 의 **Valves**(톱니바퀴)에 접속 정보를 넣습니다.

   | Valve | 값 |
   |---|---|
   | `PAIS_API_BASE_URL` | `https://<PAIS 주소>/api/v1/compatibility/openai/v1` |
   | `AUTHENTIK_TOKEN_URL` | `https://<Authentik 주소>/application/o/token/` |
   | `OIDC_CLIENT_ID` | PAIS 용 Authentik 애플리케이션(OAuth2 provider)의 Client ID |
   | `OIDC_CLIENT_SECRET` | Confidential 클라이언트일 때만. Public 이면 비웁니다 |
   | `OIDC_USERNAME` | PAIS 접근 그룹(예: `pais-users`)에 든 Authentik **서비스 계정** 이름 |
   | `OIDC_PASSWORD` | 그 계정의 **App Password(앱 비밀번호) 토큰** — Authentik 관리 화면 → Directory → Tokens and App passwords 에서 그 사용자의 App password 로 만듭니다. 로그인 비밀번호를 넣으면 토큰 발급이 실패합니다 |
   | `VERIFY_SSL` | 사설 CA 를 Open WebUI 가 신뢰하기 전까지 `false`, 운영에서는 `true`(Open WebUI 컨테이너에 CA 묶음을 넣고 `SSL_CERT_FILE` 로 가리킵니다) |

   그 밖의 Valve(대화 이력 다듬기·힌트·칩)는 기본값 그대로 둡니다.
4. 모델 목록에 PAIS 에이전트 이름(6.3 에서 정한 Name)이 보이면 연결된 것입니다. 목록에 오류 문구가 보이면 그 문구가 원인입니다(토큰 발급 실패·주소 오류 등).
5. **관리자 패널 → 설정 → 인터페이스** 에서
   - **후속 질문 생성(Follow Up Generation)** 을 켭니다 — 답 끝의 "이어서 물어볼 만한 것" 이 질문 칩으로 보입니다.
   - **작업 모델(Task Model)** 의 외부(External) 칸은 비워 두거나 이 pipe 의 모델로 둡니다. 다른 모델을 고르면 칩·제목이 pipe 를 거치지 않습니다.
   - 사용자마다 **설정 → 인터페이스 → Follow-Up Auto-Generation**(기본 켬)이 켜져 있어야 칩이 보입니다.
   - 제대로 걸렸으면 Open WebUI 로그에 `pais pipe: Open WebUI task follow_up_generation answered locally` 가 찍힙니다.
6. 새 채팅에서 6.4 의 질문을 물어 같은 답이 나오는지 봅니다.

- **코드를 새 버전으로 바꾼 뒤에는 Valves 를 다시 확인합니다.** 코드를 저장하면 Valves 가 빈 기본값으로 돌아갈 수 있습니다(`invalid_client` 오류가 그 증상입니다).
- 코드만 바꾸는 스크립트: `OPENWEBUI_URL=https://<open webui> OPENWEBUI_KEY=<관리자 API 키> OPENWEBUI_FUNCTION_ID=<Function ID> python3 openwebui/update_function.py`(사설 CA 면 `--insecure`). Function ID 는 Functions 화면의 주소나 모델 ID 의 앞부분(`<Function ID>.<에이전트 ID>`)에서 봅니다.
- pipe 는 Open WebUI 0.10 에서 시험했습니다. Function 에는 `httpx` 가 필요합니다(Open WebUI 이미지에 들어 있습니다).

### 6.6 다른 MCP 클라이언트

PAIS 가 아닌 MCP 클라이언트도 6.1 의 URL·헤더로 붙일 수 있습니다. 에이전트에 보이는 도구는 제품마다 접두어가 다릅니다: `vcenter_*`, `nsx_*`, `ops_*`, `logs_*`.
대부분의 질문은 `vcenter_query` · `nsx_query` · `ops_query` · `logs_query` 에 **사용자의 문장을 그대로** 넘기면 됩니다 — 지시문(`pais/agent-instructions.txt`)이 그 규칙을 담고 있으니 다른 클라이언트의 시스템 프롬프트로도 씁니다.

## 7. 운영

| 명령 | 하는 일 |
|---|---|
| `brcm-setup status` | 서비스, 버전(커밋), 연결된 제품, 상태 |
| `brcm-setup update` | 이 저장소의 새 버전을 받아 시험하고 다시 띄움. 특정 버전은 `brcm-setup update v1.1` 처럼 태그 이름으로 |
| `brcm-setup rollback` | 직전에 잘 돌던 버전으로 되돌림 |
| `brcm-setup kb` | `kb/` 와 `/opt/brcm-mcp-data/kb/` 에 넣은 묶음을 다시 적재 |
| `brcm-setup calls` | 최근 10분 동안 게이트웨이가 받은 도구 호출 |
| `brcm-setup logs` · `restart` | 서비스 로그 보기 · 다시 띄우기 |
| `brcm-setup ssh on\|off` | root SSH 허용/차단 |

- 새 버전은 한 달 주기로 올라옵니다. 이미 배포한 VM 은 **OVA 를 다시 만들지 않고** `brcm-setup update` 로 올립니다.
- VM 의 파일을 직접 고치지 마십시오. `update` 가 수정된 작업 트리를 거부합니다.
- 인터넷이 없는 VM: 인터넷이 되는 VM 에서 `deploy/airgap/make-kit.sh` 로 키트를 만들어 옮기고 `apply-kit.sh` 로 적용합니다.
- 운영 환경에서는 `*_VERIFY_SSL=true` 와 CA 묶음을 설정하십시오(템플릿 기본값은 랩용 `false`).

## 8. 동작 원리

```
사용자 ──▶ AI 에이전트(LLM) ──MCP──▶ 게이트웨이 :8080/mcp
                                         ├─ vcenter_*  ──▶ vCenter API · 문서/KB
                                         ├─ nsx_*      ──▶ NSX Policy API · 문서/KB
                                         ├─ ops_*      ──▶ VCF Operations API (알림·지표·용량)
                                         └─ logs_*     ──▶ VCF Operations for Logs
```

1. **한 질문 한 호출.** 모델은 사용자의 문장을 `*_query` 도구에 그대로 넘깁니다. 어느 API 를 부를지는 모델이 아니라 서버가 문장을 읽어 정합니다. 작은 모델도 쓸 수 있게 하기 위해서입니다.
2. **게이트웨이의 넘김.** 모델이 다른 제품의 도구를 골랐더라도(예: 알림 질문을 vCenter 도구로) 게이트웨이가 맞는 제품으로 옮겨 답합니다. 여러 제품의 값을 합치는 질문(주요 이슈 정리, 원인 분석, 인프라 현황)은 게이트웨이가 제품들을 나란히 불러 한 답으로 만듭니다.
3. **모르는 것을 아는 척하지 않습니다.** 읽지 못한 값은 "확인 못 함" 과 이유로 답합니다. 0건과 읽지 못함을 구분합니다.
4. **응답 상한.** 답은 모델의 컨텍스트에 맞춘 크기(기본 vCenter·NSX·Logs 약 2,800자, Operations 약 1,500자) 안에서 만들고, 넘치면 "나머지 보여줘" 로 이어 봅니다.
5. **문서 검색.** `kb/` 의 묶음을 기동 때 메모리 색인으로 적재합니다. "방법·절차·오류 문장" 질문은 이 색인에서 해당 쪽을 찾아 출처(문서 이름·쪽, KB 번호)와 함께 답합니다. 한국어 질문은 용어 사전으로 영어 낱말을 더해 검색합니다.
6. **읽기 전용.** 제품 API 는 조회만 부릅니다(`*_READ_ONLY=true`).
7. **한 제품의 실패가 전체를 멈추지 않습니다.** 설정이 틀리거나 닿지 않는 제품은 로그를 남기고 빠지며 나머지는 뜹니다.

답 아래의 "이어서 물어볼 만한 것" 은 그 답 다음에 실제로 답할 수 있는 질문입니다.

## 9. 문제 해결

| 증상 | 볼 것 |
|---|---|
| 빌드가 패키지 단계에서 멈춤 | 빌드 VM 네트워크에서 Photon 패키지 저장소로 나가는지. `ON_ERROR=abort` 로 VM 을 남겨 확인 |
| 배포 뒤 8080 이 답하지 않음 | `brcm-setup status`, `journalctl -u brcm-mcp -n 80` |
| SSH 도 안 됨 | vCenter 콘솔에서 `ip -4 addr`, `journalctl -u brcm-firstboot --no-pager \| tail -30` (입력한 IP·게이트웨이 확인) |
| 제품 도구가 보이지 않음 | 그 제품의 주소가 비어 있거나 로그인이 실패한 것 — `brcm-setup check` |
| 로그 도구가 403 | `brcm-setup logs-probe` |
| 에이전트가 401 을 받음 | `brcm-setup token` 의 헤더(스킴 포함)를 그대로 넣었는지 |
| 답이 중간에 잘림 | `brcm-setup profile` 로 모델 컨텍스트에 맞는 크기를 고름 |

## 10. 알려진 한계 (v0.9.1)

이 판에서 알고 있지만 고치지 않은 동작입니다. 문장을 바꿔 물으면 닿는 항목은 그 방법을 함께 적었습니다. 우회가 없는 항목도 있습니다. 다음 판에서 줄여 갑니다.

### 문서·KB 검색
- 적재된 문서는 VCF 9.1 기준 큐레이션 묶음입니다. 묶음에 없는 주제(예: NSX 로드밸런서의 리다이렉션·오류 페이지)는 "찾지 못했습니다" 이거나, 비슷한 다른 쪽이 열립니다. 모델이 일반론으로 메울 수 있으니 답의 출처(문서 이름·쪽, KB 번호)를 확인하십시오.
- 영향·위치·다운로드를 묻는 일부 문장("… 바꾸면 어떤 영향", "… 어디서 받아?")은 관련은 있지만 질문과 다른 쪽(만들기 절차, 다른 제품의 KB)을 열 수 있습니다. 일치도(★)가 높게 나와도 내용이 맞지 않을 수 있습니다. 예: ESXi 지원 번들을 물어도 vCenter 지원 번들 메모가 열릴 수 있습니다.
- vCLS VM 재생성·재배포 질문은 특수한 경우(모든 데이터스토어가 차단된 경우)의 KB 한 편으로 답하고, 일반 절차(Retreat Mode 껐다 켜기)는 나오지 않습니다.
- 붙여 넣은 영어 오류문은 흔한 낱말만 있으면 무관한 KB(다른 제품 포함)로 갈 수 있습니다. 오류문 전체와 제품 이름을 함께 넣으면 낫습니다.
- 한정어가 붙은 how-to("… 리소스 풀 메모리 예약 권장", "감시 호스트 대역폭 요구사항")는 한정어가 빠진 일반 쪽이나 다른 주제의 쪽이 1위가 될 수 있습니다.
- 알림 설정 방법·NSX 등록 방법 질문은 이름이 비슷한 다른 기능의 쪽이 열릴 수 있습니다. 예: "how to configure alert rules" → Compliance Benchmarks, "VCF Operations 알림 정의 설정 방법" → Health and Diagnostics 설정, "SDDC Manager 알림 설정 방법" → 백업 설정, "<호스트> 알림 설정 방법" → 서버 하드웨어 설명서, NSX "로컬 매니저 등록 방법" → VCF Operations 등록. 답의 문서 제목이 물은 기능과 같은지 확인하십시오.
- 문서 답 아래의 쪽 칩 가운데 관련이 적은 쪽이 섞일 수 있습니다.
- vSphere 수명 주기 표에서 9.0·9.1 의 기술 안내 종료일은 Broadcom 공식 표에 없고 공개 자료끼리 달라 "미확인" 으로 나옵니다.

### vCenter·NSX 조회
- 목록의 다음 쪽은 "나머지 보여줘"·"다음 20개" 로 물어 주십시오. vCenter 는 목록 답 바로 뒤에 "다음 …" 으로 시작하는 문장("다음 알람"·"다음 버전"·"다음 단계"·"next hop …")을 앞 목록의 다음 쪽으로 읽을 수 있으니, 새 질문은 "다음" 없이 물어 주십시오.
- vCenter 의 알람·스냅샷·포트그룹 표는 이어보기가 없습니다. 잘렸으면 색·종류·이름으로 좁혀 다시 물어 주십시오. 호스트 버전 표는 "나머지 보여줘" 로 다음 쪽을 봅니다.
- 문서 답 바로 뒤의 조회 질문(예: Tools 업그레이드 문서 뒤의 "Tools 버전 올려야 하는 VM")을 앞 문서의 이어 읽기로 받을 수 있습니다. 대상(VM·호스트)을 분명히 해 다시 물어 주십시오.
- 숫자 없는 vmk·vmnic·업링크 문장이나 "T0" 와 "Tier-0" 처럼 같은 뜻의 다른 표기가 조회와 문서로 갈릴 수 있습니다. "Tier-0 게이트웨이가 다운되면 어떤 영향이 있어?" 는 영향이 아니라 Tier-0 목록 표로 답합니다— 그 표를 "영향 없음" 으로 읽지 마십시오. 이 문장으로는 영향·HA 문서가 열리지 않으니 "Tier-0 HA 모드 변경 방법" 처럼 물어 주십시오.
- NSX 의 Edge 노드 "사양" 질문은 노드 상태 표로 답합니다(사양 문서는 별도로 물어 주십시오).
- VM 업타임 표의 순서는 요청에 붙은 정렬을 따릅니다. 첫 쪽 첫 줄에서 VM 뒤 괄호 안에 "— 표는 요청한 정렬 순서" 표기가 있으면 그 VM 이 표의 첫 켜진 VM 입니다. 이 표기가 없으면 첫 줄의 VM 은 목록 전체 기준(가장 오래·가장 최근 켜진 VM, 재부팅 질문이면 게스트 OS 가동이 가장 짧은 VM)이라 표의 첫 행과 다를 수 있으니, 답 첫 줄과 표의 첫 행이 가리키는 VM 을 확인하십시오(표기는 답 길이에 따라 첫 물음에서도, 같은 대화의 두 번째 물음부터도 빠질 수 있습니다). 방향을 바꾸려면 "최근 켜진 VM 순으로 보여줘"·"오래 켜진 VM 순으로 보여줘" 로 물으십시오 — 문장의 "적은 순"·"최신순"·"켜진 시각 순" 은 방향으로 읽지 않습니다("짧은 순"·"최근" 은 읽음).
- "지원 종료된 ESXi 호스트 있어?" 는 일반 지원 종료(EoGS) 날짜로만 판단합니다(기술 지원 종료는 보지 않음). 조사를 붙인 꼴("호스트가 있어?"·"보여주세요")은 지원 종료로 거르지 않은 호스트 목록이 나오니 이 문장 그대로 물어 주십시오.
- 클러스터 이름으로 VMkernel 표를 좁히는 것은 "<클러스터> vmk MTU 보여줘" 같은 짧은 꼴뿐입니다. "ESXi 호스트"·"모든 호스트" 를 붙이면 전체 호스트의 표가 나옵니다. 데이터센터가 달라도 이름이 같은 클러스터 둘은 한 표로 합쳐집니다.
- "Tools 레벨 낮은 VM" 은 업그레이드가 필요한 VM 표입니다. "… VM 목록"(단독)·"VMTools …" 처럼 쓰면 업그레이드 필요로 거르지 않은 목록이 나오니 "Tools 업그레이드 필요한 VM" 으로 물어 주십시오.
- NSX 에서 "<노드 이름> 터널 상태" 는 그 이름(숫자나 점이 든 이름)이 트랜스포트 노드 하나일 때 그 노드의 행으로 답하고, 여럿이면 어느 노드인지 되묻습니다(선택지는 최대 4개 — 그 밖의 노드는 "<표시 이름> 터널 상태" 로 직접 물으십시오). 같은 표시 이름의 노드가 둘이거나, 표시 이름의 첫 점 앞에 공백·괄호가 있거나("esx01 (maint)"), 한 이름에 맞는 노드가 여럿이고 그중 표시 이름에 공백·괄호가 있으면 노드 행 대신 문서·안내로 답합니다 — 그때는 "BFD 터널 상태 보여줘" 표를 보십시오(이상 있는 노드가 모두 나오고, 표에 없는 노드는 터널이 모두 UP 인 노드로 셉니다).
- `brcm-setup profile 4k`(상한 1,000자)나 1,200자 이하로 잡은 환경에서는 터널·DFW 답의 "나머지 보여줘" 칩이 빠지거나 첫 쪽이 상한을 넘을 수 있습니다. 16k 프로필과 기본값(2,800·1,500자)에서는 생기지 않습니다.
- NSX 단독 에이전트에서는 VM 이 도는 호스트 같은 vCenter 정보 칩이 "vCenter 가 가진 정보" 로 끝납니다. 게이트웨이를 거치면 vCenter 가 답합니다.

### VCF Operations
- 객체가 매우 많은 환경(이름 조회 200행 초과)에서는 짧은 이름이 정확히 하나로 맞아도 "하나로 정하지 못했습니다" 로 되물을 수 있습니다. FQDN 으로 물어 주십시오.
- 느려짐 답은 달라진 지표가 많으면(1,500자에서 12개 이상, 1,000자에서는 3~8개부터) 상한보다 길어질 수 있고, 1,000자에서는 칩이 모두 빠질 수 있습니다.
- 기간 읽기: 시작에 달을 적지 않은 날짜 범위("20일부터 25일까지"), 거꾸로 쓴 범위, 아직 오지 않은 날짜는 다른 기간으로 읽힐 수 있습니다. 답 첫 줄의 기간을 확인하십시오.
- 히트맵은 CPU·메모리 사용률 평균만 그립니다. "CPU/메모리 히트맵"·"CPU 메모리 히트맵" 처럼 두 지표를 함께 말하면 말없이 메모리 한쪽만, "CPU 메모리 말고 디스크 히트맵"·"메모리 말고 CPU 히트맵" 처럼 메모리 낱말이 들어가면 무엇을 제쳐 두든 메모리 격자를, "CPU 온도 히트맵"·"CPU 최대 히트맵" 도 사용률 평균 격자를 그립니다. 답 첫 줄의 지표 이름을 확인하고, 지표는 하나씩 물어 주십시오.
- "vSAN 클러스터는 정상인데 …" 처럼 vSAN 을 제쳐 둔 한국어 문장도 vSAN 상태로 답할 수 있습니다. 'vSAN is fine' 처럼 영어로 쓰면 바르게 읽습니다.
- VKS 노드·파드 수 답은 상한 1,500자 이하에서 진행 중 알림이 있으면 짧은 꼴로 나오고, Kubernetes 통합 계정 이름과 확인할 곳은 칩을 눌러야 보입니다.
- VKS 가 아닌 Kubernetes 통합 계정의 노드 이름이 VKS 클러스터 이름으로 시작하면 그 클러스터 값으로 셀 수 있습니다.
- "<이름> 호스트 모범 사례"·"<이름> 클러스터 권장 사항" 처럼 객체 이름과 종류를 함께 쓴 모범 사례 질문은 "답하는 방법을 모르는 질문" 으로 답합니다. 이름 없이 "호스트 모범 사례" 로 물으면 문서 안내로 답합니다("권장 사항" 이 아니라 "모범 사례" 로). 한 자리 숫자 이름(예: 제품 버전처럼 보이는 이름)은 이 규칙 밖이라 목록이 나올 수 있습니다.
- 일부 안내문(note)이 영어로만 나옵니다.

### Operations for Logs
- 이름 있는 파드·네임스페이스는 hostname 으로 찾아 0줄이 될 수 있습니다. 파드처럼 생긴 VM 이름(예: harbor-core-1, VKS 노드 VM)도 0줄이 될 수 있습니다. 0줄은 그 대상에 로그가 없다는 뜻이 아닙니다.
- 단독 Harbor 레지스트리 VM 의 로그는 읽지 않습니다.
- 로그 위치·문서 질문은 Logs 답 아래의 "… 문서에서 찾아줘" 칩을 한 번 더 눌러야 문서가 열리는 경우가 있습니다.

### 게이트웨이
- 여러 제품을 합치는 답(주요 이슈 정리, 원인 분석, 인프라 현황)은 상한 안에서 칩이나 로그 표의 범위가 빠질 수 있습니다.
- 여러 도메인 환경에서 다른 도메인 답 아래의 이름 없는 칩(VM·데이터스토어·호스트 목록)은 기본 도메인을 묻습니다. 도메인 이름을 붙여 물어 주십시오.
- 읽기 전용 계정에서 vCenter 의 Supervisor 목록이 403 이면, Operations 가 VKS 객체를 못 찾았을 때 붙이는 vCenter 의 Supervisor 수 한 줄이 빠지고 Operations 답만 나갑니다(로그에만 남음).
- 여러 SDDC Manager·도메인을 가진 큰 플릿에서의 동작 일부(도메인별 Supervisor 확인, 같은 짧은 이름의 사이트 구분)는 도메인 하나인 랩에서만 시험했습니다.
- vCenter 가 응답하지 않으면 Logs 의 로그 위치 질문 답이 최대 5초(`BRCM_LOGS_WHERE_TIMEOUT`) 늦습니다.
- 모델이 제품의 답을 그대로 옮기지 않고 다시 그릴 수 있습니다(표의 행·굵게가 빠짐). 인프라·호스트 이름을 한 글자 틀리게 옮길 수도 있습니다(한 글자 다른 등록된 인프라 이름은 게이트웨이가 바로잡고 첫 줄에 그렇게 적습니다). 숫자·날짜는 제품 답이 기준입니다.
