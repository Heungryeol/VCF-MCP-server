# VCF MCP Server 매뉴얼 (v1.1.2)

1. [개요](#1-개요)
2. [준비](#2-준비)
3. [OVA 만들기](#3-ova-만들기)
4. [OVA 배포](#4-ova-배포)
5. [인프라 연결](#5-인프라-연결)
6. [AI 에이전트 연결](#6-ai-에이전트-연결)
7. [운영](#7-운영)
8. [동작 방식](#8-동작-방식)
9. [문제 해결](#9-문제-해결)
10. [알려진 제한 사항](#10-알려진-제한-사항)

---

## 1. 개요

> **한 줄 요약** — AI 에이전트가 "VM 목록 보여줘", "NSX 알람 원인 알려줘" 같은 질문에 답할 수 있도록, 에이전트와 VMware 제품 사이를 이어 주는 **통역사 VM**입니다.

VCF MCP Server는 Photon OS 5 기반의 VM 한 대로 동작합니다. VM 안에서 MCP 서버가 `http://<VM>:8080/mcp` 주소로 실행되고,
AI 에이전트(예: VMware Private AI Services의 에이전트)는 이 주소를 MCP 도구로 등록해 사용합니다.

- 연결할 수 있는 제품: vCenter, NSX, VCF Operations, VCF Operations for Logs
- 지원 환경: VCF 9.x, VCF 5.x, vSphere 8.0, vSphere 7.0 (여러 인프라를 함께 등록할 수 있습니다)
- 모든 호출은 읽기 전용입니다. 설정을 바꾸는 API는 호출하지 않습니다.
- 제품 문서와 KB 묶음(`kb/`)이 VM에 들어 있어서, "어떻게 해?" 같은 질문에는 문서를 찾아 답합니다.

### 먼저 알아 둘 기계 세 가지

이 매뉴얼에는 이름이 비슷한 기계 세 가지가 나옵니다. **가장 많이 헷갈리는 부분**이니 처음에 정리하고 가겠습니다.

| 이름 | 무엇인가 | 누가 만드나 | 언제까지 쓰나 |
|---|---|---|---|
| **작업 PC** | 빌드 명령을 실행하는 리눅스 VM(또는 PC) | 사람이 직접(2장) | 계속 둡니다. 새 버전 OVA를 만들 때 다시 씁니다 |
| **빌드 VM** (`brcm-mcp-photon5-build`) | OVA를 굽기 위해 잠깐 띄우는 VM | Packer가 자동으로(3장) | 빌드가 성공하면 직접 지웁니다(실패하면 Packer가 지우고, `ON_ERROR=abort`면 남습니다) |
| **어플라이언스 VM** | 고객 환경에서 실제로 MCP 서버가 도는 VM | OVA를 배포하면 생김(4장) | 운영하는 동안 계속 |

비유하자면 **작업 PC는 주방**, **Packer는 오븐**, **빌드 VM은 오븐에 들어간 반죽**, **OVA는 포장한 빵**, **어플라이언스 VM은 고객 식탁에 올린 빵**입니다. 주방과 오븐은 우리 쪽(테스트 환경)에만 있고, 고객에게는 포장한 빵(OVA 파일)만 가져갑니다.

## 2. 준비

> **이 장에서 할 일** — 작업 PC를 만들고, 빌드에 필요한 도구와 파일을 준비합니다. 이 장만 끝내면 3장은 설정 파일 하나를 채우고 명령 한 줄을 실행하면 됩니다.

### 전체 흐름

OVA는 **테스트(빌드) 환경**에서 한 번 만들고, 만들어진 **OVA 파일만** 고객 환경으로 가져가 설치합니다. 고객 환경에는 빌드 도구도, 인터넷도 필요하지 않습니다.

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

| 단계 | 장소 | 할 일 | 참고 |
|---|---|---|---|
| ① 준비 | 테스트 환경 | 작업 PC에 도구를 설치하고, Photon OS 5.0 ISO를 받아 **빌드용** vCenter의 데이터스토어에 올립니다 | 2장 |
| ① 빌드 | 테스트 환경 | `build-ova.sh`를 한 번 실행합니다. VM 생성, 패키지 설치, 시험은 Packer가 알아서 합니다. VM을 손으로 만들거나 패키지를 직접 설치할 필요가 없습니다. 끝나면 빌드 VM을 지웁니다 | 3장 |
| ② 반출 | 테스트 → 고객 | `dist/`의 `.ova`와 `.sha256` 두 파일을 옮기고, 고객 환경에서 체크섬을 확인합니다 | 3·4장 |
| ③ 설치 | 고객 환경 | 고객 vCenter에서 "OVF 템플릿 배포"를 실행합니다. 작업 PC에서 고객 vCenter에 접속할 수 있다면 `deploy-ova.sh`를 써도 됩니다 | 4장 |
| ③ 연결·등록 | 고객 환경 | 제품 연결을 확인하거나 추가하고, AI 에이전트에 MCP 주소를 등록합니다 | 5·6장 |

빌드용 vCenter는 고객 vCenter가 아니어도 됩니다. 테스트 랩의 vCenter를 쓰면 됩니다. 한 번 만든 OVA는 여러 고객에 그대로 설치할 수 있습니다.

### 테스트(빌드) 환경

**작업 PC**: 빌드를 실행할 리눅스 한 대가 필요합니다.

| 필요한 것 | 설명 |
|---|---|
| `git`, `python3` | |
| `packer` 1.10 이상 | vSphere 플러그인은 `build-ova.sh`가 `packer init`으로 받습니다 |
| `ovftool` | Broadcom 지원 포털에서 받습니다(아래 "미리 받아 둘 파일" 참고) |
| 인터넷 | `packer init`이 vSphere 플러그인을 받을 때 필요합니다 |
| `xorriso` | 무인 설치용 ISO를 만들 때 씁니다 |

**미리 받아 둘 파일**

| 파일 | 받는 곳 |
|---|---|
| Photon OS 5.0 ISO (x86_64) | [Downloading Photon OS](https://github.com/vmware/photon/wiki/Downloading-Photon-OS)의 **5.0 GA** 항목. 빌드용 vCenter에 올릴 것은 **Full ISO**(약 4.4GB)이고, 작업 PC를 만들 때는 Full ISO나 Minimal ISO(약 540MB) 중 아무것이나 써도 됩니다 |
| OVF Tool (Linux) | [OVF Tool 다운로드 페이지](https://developer.broadcom.com/tools/open-virtualization-format-ovf-tool/latest)에서 **OVF Tool for Linux (Zip)** 를 받습니다. 9.1.2의 파일 이름은 `VMware-ovftool-9.1.2-<빌드>-lin.x86_64.zip`입니다. 로그인을 요구하면 Broadcom 계정으로 로그인합니다. 전에 받아 둔 `.bundle` 파일도 쓸 수 있으며, 아래 4)에 두 형식의 설치 방법이 모두 있습니다 |

#### 작업 PC를 Photon OS 5.0 VM으로 만들기

작업 PC는 처음에 한 번 직접 만드는 VM입니다. 3장에서 Packer가 만드는 **빌드 VM**(`brcm-mcp-photon5-build`)과는 다른 VM입니다. 빌드 VM은 빌드가 성공하면 남아 있으므로 직접 지워야 하고, 실패하면 Packer가 지웁니다.

| 항목 | 값 |
|---|---|
| OS | Photon OS 5.0, x86_64, **Minimal** 설치(빌드용 vCenter에 올리는 Full ISO로 부팅해 Minimal을 골라도 됩니다) |
| vCPU / 메모리 / 디스크 | 2 / 4GB / 40GB |
| 네트워크 | 고정 IP 1개. 인터넷(Photon 저장소, HashiCorp, GitHub), 빌드용 vCenter와 ESXi의 443 포트, 빌드 VM의 22 포트로 나갈 수 있어야 합니다. OVA를 내보낼 때 ESXi 호스트 이름으로 접속하므로, DNS에서 vCenter와 ESXi 호스트 이름을 찾을 수 있어야 합니다 |

**VM 만들기와 Photon 설치**

1. 빌드용 vCenter에서 새 VM을 만듭니다.
   - 게스트 OS: **Linux → VMware Photon OS (64-bit)**
   - vCPU·메모리·디스크: 위 표의 값
   - 네트워크: 인터넷과 vCenter에 닿는 포트 그룹
   - CD/DVD: Photon 5.0 ISO를 연결하고 "전원을 켤 때 연결"을 선택
2. 전원을 켜고 콘솔에서 설치 화면을 따라 진행합니다. 화살표 키로 고르고 Enter를 누르며, 다음 화면으로 갈 때는 `<Next>`를 고릅니다.

   | 화면 | 선택 |
   |---|---|
   | 부트 메뉴 | **Install** |
   | 라이선스(EULA) | **Accept** |
   | 디스크·파티션 | 표시된 디스크를 그대로 사용(자동 파티션) |
   | Select Installation | **Photon Minimal** |
   | Select Linux kernel to install | **Generic**. 작업 PC는 어떤 커널을 써도 상관없습니다. 다만 **VMware hypervisor optimized는 고르지 마십시오.** Photon Minimal과 함께 고르면 설치 도중 `Exception: … Attempting to install more than one linux flavor` 오류로 멈춥니다(실제 설치에서 확인). 이미 멈췄다면 셸에서 `reboot`를 입력하고 처음부터 다시 설치합니다 |
   | 네트워크 | **Configure network manually**를 골라 고정 IP, 넷마스크, 게이트웨이, DNS를 입력합니다. DHCP를 쓰는 네트워크라면 DHCP를 골라도 됩니다 |
   | Hostname | 예: `mcp-workpc` |
   | Root password | 이 VM의 root 비밀번호를 두 번 입력합니다. 너무 단순한 비밀번호는 받아들여지지 않습니다 |
   | 확인 | **Yes**를 고르면 설치가 시작됩니다. 끝나면 Enter를 눌러 재부팅합니다 |

3. 재부팅할 때 vSphere가 "CD-ROM door is locked … disconnect anyway?" 같은 질문을 띄우면 **Yes**를 고릅니다. 다음 부팅 때 설치 화면이 다시 뜨지 않도록, VM 설정에서 CD/DVD의 ISO 연결이 해제됐는지 확인합니다.

설치가 끝나면 콘솔에서 root로 로그인한 뒤 아래 명령을 순서대로 실행합니다.

```bash
# 1) OS 패키지 설치 (Photon 5 저장소)
tdnf -y install git python3 xorriso tar procps-ng curl open-vm-tools
tdnf -y update openssh openssh-server openssh-clients   # 위 설치가 OpenSSL을 올리므로 SSH 서버도 함께 올립니다
sshd -t && systemctl restart sshd                       # 빠뜨리면 새 SSH 접속과 scp가 모두 끊깁니다
systemctl enable --now vmtoolsd   # vCenter에서 이 VM의 IP가 보이도록
install -d -m 0755 /usr/local/bin /etc/profile.d   # Minimal 설치에는 없을 수 있습니다
echo "$PATH" | tr ':' '\n' | grep -qx /usr/local/bin || echo 'export PATH=/usr/local/bin:$PATH' > /etc/profile.d/local-bin.sh
export PATH=/usr/local/bin:$PATH

# 2) zip 압축을 푸는 함수 — Photon 5 저장소에는 unzip이 없습니다.
#    python3로 풀되, 실행 권한과 심볼릭 링크를 그대로 유지합니다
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

# 3) packer 설치 — HashiCorp 배포본
PACKER_VER=1.14.3
cd /tmp
curl -fLO https://releases.hashicorp.com/packer/${PACKER_VER}/packer_${PACKER_VER}_linux_amd64.zip
curl -fLO https://releases.hashicorp.com/packer/${PACKER_VER}/packer_${PACKER_VER}_SHA256SUMS
grep "_linux_amd64.zip" packer_${PACKER_VER}_SHA256SUMS | sha256sum -c -   # "OK"가 나와야 합니다
unzip_keep packer_${PACKER_VER}_linux_amd64.zip /tmp/packer-${PACKER_VER}
install -m 0755 /tmp/packer-${PACKER_VER}/packer /usr/local/bin/packer
packer version

# 4) ovftool 설치 — 미리 받아 둔 OVF Tool 파일 하나를 작업 PC의 /tmp에 넣습니다(넣는 방법은 아래 참고).
#    파일 이름은 받은 그대로 적습니다.
#    .zip 파일이면(지금 받을 수 있는 형식): 압축을 풀고 링크를 만듭니다
unzip_keep /tmp/VMware-ovftool-<버전>-lin.x86_64.zip /opt
chmod 0755 /opt/ovftool/ovftool /opt/ovftool/ovftool.bin
ln -sf /opt/ovftool/ovftool /usr/local/bin/ovftool
#    .bundle 파일이면: 위 세 줄 대신 설치 프로그램을 실행합니다. /usr/bin/ovftool로 설치됩니다
#      sh /tmp/VMware-ovftool-<버전>-lin.x86_64.bundle --eulas-agreed --required --console
ovftool --version

# 5) 확인 — 다섯 줄 모두 경로가 나와야 합니다
for c in packer ovftool python3 xorriso git; do command -v "$c" || echo "없음: $c"; done
```

- **ovftool 파일을 작업 PC에 넣는 방법**: 새로 설치한 Photon은 root의 SSH 로그인을 막아 둡니다. 잠깐 허용해서 `scp`로 파일을 넣은 뒤 다시 막습니다.
  ```bash
  sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config && systemctl restart sshd   # 허용
  # (다른 PC에서) scp VMware-ovftool-<버전>-lin.x86_64.zip root@<작업 PC IP>:/tmp/
  sed -i 's/^PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && systemctl restart sshd      # 다시 막기
  ```
- `scp`나 새 SSH 접속이 `Connection reset`으로 끊기고 `journalctl -u sshd`에 `OpenSSL version mismatch`가 보이면, 위 1)의 `openssh` 업데이트 두 줄을 실행합니다. **열려 있는 SSH 창은 그때까지 닫지 마십시오.**
- `tdnf`가 저장소에 접속하지 못하면 `/etc/yum.repos.d/`의 `baseurl`과 프록시 설정을 확인합니다.
- `.bundle` 설치가 끝나지 않거나 `ovftool --version`이 라이브러리를 찾지 못한다고 하면, 메시지에 나온 패키지나 라이브러리를 `tdnf`로 설치한 뒤 다시 실행합니다.
- root 비밀번호가 만료됐다며 변경을 요구하면, 새 비밀번호로 바꾸고 계속 진행합니다.
- `packer`의 vSphere 플러그인은 따로 설치하지 않아도 됩니다. `build-ova.sh`가 `packer init`으로 받습니다.

> **✔ 체크포인트** — 위 5)의 확인 명령에서 다섯 줄 모두 경로가 나왔다면 작업 PC 준비는 끝입니다. "없음:"이 하나라도 보이면 그 도구의 설치 단계로 돌아가십시오.

**빌드용 vCenter** (빌드 VM을 잠시 띄우는 곳 — 테스트 랩의 vCenter)

- 데이터스토어에 **Photon OS 5.0 Full ISO**(x86_64)를 올려 둡니다. 받는 곳은 위 "미리 받아 둘 파일"에 있습니다.
- 작업 PC에서 이 vCenter와 ESXi 호스트의 443 포트에 접속할 수 있어야 합니다(Packer와 ovftool이 사용).
- 빌드 VM이 쓸 **고정 IP 하나**가 필요하고, 그 네트워크에서 **Photon 패키지 저장소, PyPI, GitHub로 나갈 수 있어야** 합니다. 빌드 중에 OS 패키지, 파이썬 패키지, vSphere API 스펙을 받습니다.
- 작업 PC에서 빌드 VM으로 SSH(22) 접속이 가능해야 합니다.

### 고객 환경

**고객 vCenter**: OVA를 배포할 곳입니다. "OVF 템플릿 배포" 권한이 있는 계정이면 됩니다.

**어플라이언스 VM**: vCPU 2, 메모리 4GB, 디스크 40GB, 고정 IP 1개가 필요합니다.
VM에서 각 제품(vCenter, NSX, Operations, VCF라면 SDDC Manager)의 443 포트로 나갈 수 있어야 하고, 에이전트에서 VM의 8080 포트로 들어올 수 있어야 합니다. `brcm-setup update`로 새 버전을 받으려면 VM에서 GitHub와 PyPI로도 나갈 수 있어야 합니다.

**제품 계정**: 제품마다 읽기 전용 계정을 쓰는 것을 권장합니다.

> 고객 환경에는 인터넷이 전혀 없어도 됩니다. 테스트 환경에서 만든 OVA 파일만 옮기면 됩니다. 이미 실행 중인 VM의 코드를 새 버전으로 올릴 때는 `deploy/airgap/`의 키트를 씁니다(7장 참고).

## 3. OVA 만들기

> **이 장에서 할 일** — 작업 PC에서 명령 한 줄로 OVA 파일을 만듭니다. VM 생성, OS 설치, 시험은 전부 Packer가 자동으로 합니다. 사람이 할 일은 **설정 파일 하나 채우기**와 **명령 실행**뿐입니다.

```bash
git clone https://github.com/Heungryeol/VCF-MCP-server.git
cd VCF-MCP-server
cp deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl.example deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
vi deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
```

파일에 채울 값은 다음과 같습니다.

| 항목 | 설명 |
|---|---|
| `vcenter_server`, `vcenter_username` | 빌드 VM을 띄울 vCenter |
| `datacenter`, `cluster`, `datastore`, `network` | 빌드 VM을 둘 위치 |
| `iso_path` | 올려 둔 Photon 5 ISO의 경로. 형식: `[데이터스토어] 폴더/파일.iso` |
| `build_ip`, `build_prefix`, `build_gateway`, `build_dns` | 빌드하는 동안만 쓰는 고정 주소 |
| `build_password` | 빌드 VM의 임시 root 비밀번호(OVA에서는 잠깁니다) |

빌드를 실행합니다.

```bash
read -rs PKR_VAR_vcenter_password && export PKR_VAR_vcenter_password   # 입력한 비밀번호가 화면에 보이지 않습니다
./deploy/ova/build-ova.sh
```

빌드는 다음 순서로 진행됩니다.

1. 지금 체크아웃된 커밋을 git bundle로 묶습니다. 커밋하지 않은 수정 사항이 있으면 멈춥니다.
2. Packer가 Photon 5 VM을 무인 설치하고, 코드를 `/opt/brcm-mcp`에 clone한 뒤 `install.sh`를 실행합니다.
3. VM 안에서 **오프라인 시험**(게이트웨이, 제품 서버 네 개, 설치 도구)을 돌리고 서비스가 제대로 뜨는지 확인합니다. 하나라도 실패하면 OVA를 만들지 않습니다.
4. 배포 화면에 나올 입력 칸(vApp 속성)을 추가해 `dist/brcm-mcp-<버전>-<커밋>.ova`(예: `brcm-mcp-1.1.2-1a2b3c4.ova`)와 `.sha256` 파일을 만듭니다.

**시간과 화면 — 멈춘 것처럼 보여도 정상입니다**

전체 빌드는 vCPU 2개 빌드 VM 기준으로 **약 40~45분** 걸립니다(실제 빌드 한 번에서 42분, 그중 시험 단계가 20분 넘게 출력 없이 진행). 아래 장면들은 모두 정상이니 Ctrl+C를 누르지 마십시오. 누르면 Packer가 빌드 VM을 지워 원인도 볼 수 없게 됩니다.

| 화면 | 무슨 일인가 |
|---|---|
| 마지막 줄이 `+ bash -c 'source /opt/brcm-mcp/deploy/photon/lib.sh && run_tests'`에서 20분 넘게 그대로 | 3번의 오프라인 시험이 도는 중입니다. 결과를 화면이 아니라 빌드 VM의 `/tmp/brcm-test-*.log`에 쓰기 때문에 출력이 없습니다 |
| 시험이 끝난 뒤 빌드 VM으로 새 SSH 접속이 `Connection refused` | 마지막 정리·종료 단계입니다. `cleanup.sh`가 SSH 호스트 키를 지우고 root 로그인을 막고, 이어서 Packer가 VM을 끕니다. 배포된 VM은 첫 부팅 때 키를 새로 만듭니다 |
| `dd: error writing '/zero.fill': No space left on device` | OVA를 작게 만들려고 빈 공간을 0으로 채우는 단계입니다. 디스크가 꽉 차면 멈추도록 만든 것이고, 바로 다음 줄의 `+ true`가 이 오류를 넘깁니다 |
| `vApp 속성 N개 추가` 줄의 한글이 깨져 보임 | 화면(VM 콘솔이나 SSH 터미널)이 한글을 표시하지 못해서입니다. 결과에는 영향이 없습니다 |
| `Writing OVA package … Disk progress: N%` | 마지막으로 OVA 파일을 묶는 중입니다. 몇 분 걸립니다 |

시험이 진행 중인지 보고 싶다면, 빌드 VM의 콘솔(vCenter의 Launch Web Console)에서 root와 `build_password`로 로그인한 뒤 `ls -la /tmp/brcm-test-*.log`를 실행합니다. 로그 파일이 gateway → vcenter-mcp → nsx-mcp → vcf-ops-mcp → vcf-logs-mcp → ask 순서로 하나씩 늘어나면 진행 중입니다. **작업 PC에서 실행하면 아무것도 나오지 않습니다.**

빌드가 성공하면 빌드용 vCenter에 남은 **빌드 VM(`brcm-mcp-photon5-build`)을 지웁니다.** 빌드 IP를 계속 차지하고 있기 때문입니다.

고객에게 가져갈 파일은 `dist/`의 두 개뿐입니다: `brcm-mcp-<버전>-<커밋>.ova`와 `brcm-mcp-<버전>-<커밋>.ova.sha256`.

> **✔ 체크포인트** — `dist/` 폴더에 `.ova`와 `.ova.sha256` 두 파일이 생겼다면 성공입니다.

빌드가 실패한 원인을 VM 안에서 직접 보고 싶다면 `ON_ERROR=abort ./deploy/ova/build-ova.sh`로 실행합니다. 실패해도 빌드 VM이 지워지지 않고 남습니다.

## 4. OVA 배포

> **이 장에서 할 일** — 3장에서 만든 OVA를 고객 vCenter에 올려 **어플라이언스 VM**을 만듭니다. 파일이 온전한지 확인 → 배포 → 동작 확인, 이 세 단계입니다.

고객 환경에서 진행합니다. 먼저 옮겨 온 파일이 손상되지 않았는지 확인합니다. 두 값이 같아야 합니다.

```bash
sha256sum brcm-mcp-<버전>-<커밋>.ova      # 지금 계산한 값
cat brcm-mcp-<버전>-<커밋>.ova.sha256     # 빌드할 때 기록한 값(뒤에 붙은 경로는 무시)
```

고객 현장에서는 보통 방법 B(vSphere Client)를 씁니다. 방법 A는 작업 PC에서 고객 vCenter에 접속할 수 있을 때 씁니다.

### 방법 A — 스크립트(ovftool)

```bash
cp deploy/ova/deploy.env.example deploy/ova/deploy.env
vi deploy/ova/deploy.env        # 배포할 vCenter, VM 이름과 IP, 연결할 제품 주소
./deploy/ova/deploy-ova.sh      # 비밀번호(vCenter, VM root, 각 제품)는 실행 중에 물어봅니다
```

배포하기 전에 연결할 제품(vCenter, NSX, Operations)에 한 번씩 로그인해 봅니다. 계정이 거절되면 어느 제품인지 알려 주고, 그대로 배포할지 묻습니다(기본값은 중단). 작업 PC에서 제품에 접속할 수 없는 환경이면 확인하지 못했다고만 알리고 계속합니다. `YES=1`로 묻지 않고 실행할 때는 거절되면 멈추며, `SKIP_LOGIN_CHECK=1`을 주면 확인을 건너뜁니다. 끝나면 MCP 주소와 다음 할 일이 출력됩니다. 출력에 나오는 `brcm-setup deploy-key`는 비공개 저장소에서 받을 때만 필요하므로 건너뜁니다.

### 방법 B — vSphere Client

"OVF 템플릿 배포"에서 옮겨 온 OVA 파일을 고르고 입력 칸을 채웁니다.

> **v0.9.2까지(포함)의 코드로 만든 OVA라면** — 그 OVA는 디스크가 압축돼 있어서 vSphere Client가 "compressed disks … not supported for OVF import" 오류로 받지 않습니다. 그 뒤 버전은 처음부터 압축하지 않습니다. 고객 현장으로 옮기기 **전에** 작업 PC에서 압축을 푼 사본을 만들고, `-vc.ova`와 그 `.sha256` 두 파일을 가져가십시오. 위의 체크섬 확인도 이 새 파일로 합니다.
> ```bash
> ovftool --shaAlgorithm=SHA256 dist/<원래 이름>.ova dist/<원래 이름>-vc.ova
> sha256sum dist/<원래 이름>-vc.ova > dist/<원래 이름>-vc.ova.sha256
> ```

| 묶음 | 입력 칸 |
|---|---|
| 1. 네트워크 | 호스트 이름(FQDN), IP 주소(비우면 DHCP), 접두사 길이, 게이트웨이, DNS, 검색 도메인, NTP |
| 2. 계정 | root 비밀번호(8자 이상), SSH 허용 여부 |
| 3. vCenter | 주소, 계정, 비밀번호 — 주소를 비우면 vCenter 도구를 띄우지 않습니다 |
| 4. NSX | 주소, 계정, 비밀번호 |
| 5. VCF Operations | 주소, 계정, 비밀번호 |

입력한 값은 첫 부팅 때 적용되고, MCP 토큰은 VM마다 새로 만들어집니다. **이 화면은 제품 계정이 맞는지 확인하지 않습니다.** 아래 "배포 확인"의 `brcm-setup check`로 꼭 확인하십시오.
제품 칸을 비워 둔 채 배포하고, 나중에 5장의 `brcm-setup infra add`로 연결해도 됩니다.

### 배포 확인

```bash
ssh root@<VM 주소>
brcm-setup status      # 실행 중인 서비스와 연결된 제품
brcm-setup check       # 제품마다 로그인 — 모두 "ok, logged in"이어야 합니다
curl http://<VM 주소>:8080/healthz
```

> **✔ 체크포인트** — `curl`에 응답이 오고 `brcm-setup check`의 제품이 모두 `ok`면 됩니다. `curl`의 응답은 서버가 켜졌다는 뜻일 뿐, 제품 로그인까지 확인한 것은 아닙니다. NSX가 `HTTP 403`이면 비밀번호가 틀렸거나 계정이 잠긴 것이니, `brcm-setup config`에서 `NSX_PASSWORD`를 고칩니다. 응답이 없으면 9장 "문제 해결"을 보십시오.

## 5. 인프라 연결

> **이 장에서 할 일** — 어플라이언스 VM에 "어떤 vCenter·NSX·Operations를 조회할지"를 알려 줍니다. 4장의 배포 화면에서 제품 정보를 이미 넣었다면 **연결 확인**만 하면 됩니다.

### `infra add`가 필요한가?

먼저 이것부터 판단합니다. **VCF 인프라가 하나뿐이고, 4장 배포 화면에서 vCenter·NSX·VCF Operations 칸을 모두 채웠다면 `brcm-setup infra add`는 하지 않아도 됩니다.** 바로 아래 "연결 확인"으로 넘어가십시오.

- 첫 부팅 때 그 칸의 값이 설정 파일(`/etc/brcm-mcp/brcm-mcp.env`)에 그대로 들어가 세 제품이 바로 연결됩니다.
- Operations 주소가 들어 있으면 이 인프라를 VCF로 판단합니다. VVF(vSphere+vSAN+Operations, SDDC Manager 없음)나 Operations만 따로 쓰는 vSphere 환경이라면 `brcm-setup config`에서 `BRCM_PRIMARY_PLATFORM=legacy`를 적어 VCF로 잘못 판단하지 않게 합니다.
- VCF Operations for Logs는 기본값(`LOGS_HOST=auto`)에서 Operations에 물어 주소를 찾습니다. Operations에 로그 관리가 연결돼 있어야 하며, 찾았는지는 `brcm-setup check`로 확인합니다.
- 이때 게이트웨이 로그에 `BRCM_PRIMARY_PLATFORM is not set … register it with brcm-setup infra` 경고가 한 번 남을 수 있습니다. 위 경우에는 무시해도 됩니다.
- 배포 화면의 vCenter 칸에는 IP보다 **FQDN**을 넣으십시오. 나중에 `infra add`로 그 VCF의 SDDC Manager를 입력할 때, IP로 넣은 vCenter는 같은 인프라로 알아보지 못합니다. 그러면 그 SDDC Manager가 "추가 VCF"로 따로 등록되고 관리자급 SDDC Manager 계정이 저장되며, 같은 VCF가 인프라 두 개로 보일 수 있습니다.

필요한 경우와 할 일은 다음과 같습니다.

| 상황 | 할 일 |
|---|---|
| 배포 화면에서 제품 칸을 비워 두었음 | `brcm-setup infra add` |
| `brcm-setup check`에서 로그인이 실패해 주소나 계정을 고쳐야 함 | `brcm-setup config`로 설정 파일의 `VC_*`·`NSX_*`·`OPS_*` 값을 직접 고칩니다. 세 칸을 모두 채워 등록된 인프라라면 `infra add`로는 주소나 계정이 바뀌지 않습니다 |
| 다른 인프라를 더 붙이려 함(레거시 vSphere 7/8 vCenter, 또 다른 VCF) | `brcm-setup infra add` |
| Avi Load Balancer 를 연결하려 함 | `brcm-setup infra add` 에서 5번(Controller 주소·계정·비밀번호를 묻고, 저장하기 전에 로그인을 시험합니다) |
| VCF Operations for Networks 를 연결하려 함 | `brcm-setup infra add` 에서 6번(플랫폼 주소·계정·비밀번호·LOCAL/LDAP 를 묻고, 저장하기 전에 로그인을 시험합니다) |

**워크로드 도메인**: 배포 화면으로 연결한 VCF는 입력한 vCenter·NSX(보통 관리 도메인)만 조회합니다. 이 상태에서 같은 VCF의 SDDC Manager를 `infra add`로 입력해도 워크로드 도메인은 추가되지 않습니다(그 SDDC Manager 이름이 기록될 뿐입니다). 10장 "알려진 제한 사항"을 참고하십시오.

### 등록

```bash
brcm-setup infra add            # 종류를 고른 뒤 주소와 계정을 입력합니다(비밀번호는 화면에 보이지 않음)
brcm-setup infra add --dry-run  # 실제로 바꾸지 않고, 무엇이 바뀌는지만 보기
brcm-setup infra list           # 등록된 인프라와 주소, 계정 설정 여부(값은 보이지 않음)
brcm-setup infra remove <이름>
```

고를 수 있는 종류: `1` VCF 9.x · `2` VCF 5.x · `3` vSphere 8.0 · `4` vSphere 7.0

- **로그인 시험**: 저장하기 전에 Operations, vCenter, NSX에 한 번씩 로그인해 보고, 거절되면 저장하지 않습니다(대화형이면 그래도 저장할지 묻습니다). VCF 9.x에서는 SSO 계정 하나로 vCenter와 NSX에 로그인하는데, NSX가 그 계정을 받지 않으면 NSX 계정을 따로 묻습니다. 제품이 꺼져 있어 확인할 수 없을 때는 경고만 하고 저장합니다. `--no-verify`를 주면 시험하지 않습니다.
- **VCF**: SDDC Manager의 주소와 계정을 입력하면, 그 인스턴스의 관리 도메인 vCenter와 NSX를 찾아 줍니다. 찾지 못하면 직접 물어봅니다. 첫 번째 VCF의 SDDC Manager 계정은 이렇게 찾을 때 한 번만 쓰고 저장하지 않습니다. Operations까지 함께 등록하면 알림, 지표, 로그 도구도 쓸 수 있습니다.
- **vSphere(레거시 vCenter)**: vCenter만 연결합니다. 이 인프라에 대한 질문에는 vCenter 도구만 답합니다(NSX, Operations, Logs 없음).
- 인프라를 둘 이상 등록하면, 답의 첫 줄에 어느 인프라의 값인지 표시됩니다. 질문에 인프라 이름을 붙이면 그 인프라를 조회합니다(예: "<이름> 호스트 목록 보여줘").

### 연결 확인

```bash
brcm-setup check         # 설정된 계정으로 vCenter / NSX / Operations에 로그인해 봅니다
brcm-setup fleet-probe   # VCF: SDDC Manager가 알려 준 도메인과 찾은 계정(비밀번호는 가림)
brcm-setup selftest      # 에이전트와 같은 방식으로 MCP 세션을 열어 토큰과 도구 목록을 확인
brcm-setup ask vcenter_query "호스트 목록 보여줘"   # 도구를 직접 호출해 답을 확인
```

설정 파일을 직접 고치려면 `brcm-setup config`를 실행합니다(저장하면 서비스가 다시 시작됩니다).
VCF Operations for Logs는 기본값(`LOGS_HOST=auto`)에서 Operations 계정으로 자동으로 찾습니다.

> **✔ 체크포인트** — `brcm-setup check`에서 연결한 제품이 모두 로그인에 성공하고, `brcm-setup ask vcenter_query "호스트 목록 보여줘"`에 호스트 표가 나오면 서버 쪽 준비는 끝났습니다. 이제 남은 일은 AI 에이전트에 이 서버를 알려 주는 것뿐입니다.

## 6. AI 에이전트 연결

> **이 장에서 할 일** — 순서가 중요합니다. **① 주소·토큰 확인(6.1) → ② PAIS에 서버 등록(6.2) → ③ 에이전트 만들기(6.3) → ④ 시험(6.4)**. PAIS 연동만 확인하려면 6.4까지 하면 됩니다. 사용자가 채팅 화면(Open WebUI)에서 쓰려면 6.5까지 합니다.

연결을 마친 MCP 서버를 VCF의 **Private AI Services(PAIS)** 에이전트에 붙이고, 사용자는 **Open WebUI**에서 그 에이전트와 대화합니다.
Open WebUI pipe(6.5)는 두 구성을 지원합니다: **PAIS 앞에 Authentik이 있는 구성**(토큰을 Authentik의 OAuth2 password grant로 받음, 기본)과 **PAIS 3.0 built-in 계정 구성**(PAIS에서 발급한 API 토큰을 그대로 씀, `AUTH_MODE=api_token`).
에이전트에 넣을 지시문과 Open WebUI에 올릴 pipe 코드는 이 저장소에 들어 있습니다.

| 파일 | 쓰는 곳 |
|---|---|
| `pais/agent-instructions.txt` | PAIS 에이전트의 **Instructions** 칸(파일 내용 전체, 약 20,000자). Avi 와 Operations for Networks 를 모두 연결하지 않은 설치 |
| `pais/agent-instructions-avi.txt` | 위와 같은 칸(약 20,000자). Avi Load Balancer 를 연결하고(`AVI_HOST` 를 설정해 `avi_query` 가 있는 곳) Operations for Networks 는 없는 설치 |
| `pais/agent-instructions-ni.txt` | 위와 같은 칸(약 21,000자). VCF Operations for Networks 를 연결한 설치(`NI_HOST` 를 설정해 `ni_query` 가 있는 곳)이고 Avi 는 없을 때 |
| `pais/agent-instructions-avi-ni.txt` | 위와 같은 칸(약 21,000자). Avi 와 VCF Operations for Networks 를 함께 연결한 설치 |
| `pais/agent-description.txt` | PAIS 에이전트의 **Description** 칸 |
| `openwebui/pais_multi_agent_pipe.py` | Open WebUI의 **Function**(pipe). PAIS 에이전트를 Open WebUI 모델 목록에 보여 줍니다 |
| `openwebui/update_function.py` | 이미 올린 pipe 코드를 새 버전으로 바꿀 때 사용(선택) |

### 6.1 MCP 주소와 토큰 확인 (VM에서)

```bash
brcm-setup selftest  # 에이전트와 같은 방식으로 MCP 세션을 엽니다. 도구 목록이 나와야 합니다
brcm-setup token     # PAIS에 넣을 헤더 한 줄을 보여 줍니다: "Authorization: Apikey <토큰>"
```

| 항목 | 값 |
|---|---|
| URL | `http://<VM 주소>:8080/mcp` |
| 전송 방식 | Streamable HTTP |
| 헤더 | 이름은 `Authorization`, 값은 `brcm-setup token` 출력에서 콜론(`:`) 뒤의 내용 전체(보통 `Apikey <토큰>`) |

PAIS가 실행되는 곳(Supervisor 네임스페이스)에서 VM의 8080 포트로 접속할 수 있어야 합니다.

### 6.2 PAIS에 MCP 서버 등록

1. VCF Automation에 로그인해 조직을 고른 뒤 **Build & Deploy** → 네임스페이스 → **Services** → **Private AI**로 들어갑니다(Private AI Services 화면).
2. 왼쪽 메뉴에서 **MCP** → **MCP Servers**를 열고, 오른쪽 위의 **ADD SERVER**를 누릅니다.

   ![MCP Servers 화면 — 오른쪽 위 ADD SERVER](images/pais-mcp-servers.png)

3. **Add MCP Server** 창에 값을 넣고 **ADD**를 누릅니다.

   ![Add MCP Server 창](images/pais-add-mcp-server.png)

   | 칸 | 값 |
   |---|---|
   | Name | 예: `vcf-mcp` |
   | URL | `http://<VM 주소>:8080/mcp` |
   | Transport | `Streamable HTTP` |
   | TLS verification mode | URL이 `http://`이면 TLS를 쓰지 않으므로 기본값(Full Verification)을 그대로 둡니다. MCP 서버는 기본으로 `http`만 엽니다. 리버스 프록시 등을 두어 `https://`로 노출하면서 사설 CA를 쓴다면, None(insecure)을 고르거나 PAIS가 그 CA를 신뢰하도록 설정합니다 |
   | Description | 자유롭게 입력(비워도 됨) |
   | Headers | **ADD HEADER**를 누르고 이름에 `Authorization`, 값에 `brcm-setup token` 출력의 콜론 뒤 내용 전체(보통 `Apikey <토큰>`)를 넣습니다 |

   토큰 헤더는 **반드시 넣어야 합니다.** OVA는 설치할 때 토큰을 만들어 켜 두기 때문에(`MCP_API_TOKEN`), 헤더 없이 등록하면 서버가 401을 돌려주고 도구 목록이 나오지 않습니다.

4. 도구 목록이 나오면 **APPROVE ALL TOOLS**를 누릅니다. 네 제품(vCenter, NSX, Operations, Logs)을 모두 연결한 기본 설정에서는 도구 10개가 보입니다: `vcenter_query` · `vcenter_server_info` · `nsx_query` · `nsx_server_info` · `ops_query` · `ops_top_n` · `ops_get_metric` · `logs_query` · `logs_incident` · `logs_correlate`. Avi(`brcm-setup infra add` 5)와 Operations for Networks(6)를 연결했다면 `avi_query` · `ni_query` 가 더해져 12개입니다(1.1 부터 포함). 목록은 한 쪽에 10개씩 나오므로 11번째부터는 다음 쪽에 있습니다. 연결된 제품의 도구만 보이므로, vSphere만 등록했다면 `vcenter_*` 두 개만 나옵니다. 지금 어떤 도구가 있는지는 `brcm-setup selftest`로 확인할 수 있습니다.

- 새 버전으로 업데이트했거나 Avi·Operations for Networks를 새로 연결해 도구가 **늘었다면**(`brcm-setup selftest`의 도구 목록에 새 이름이 생겼다면), 서버를 지울 필요 없이 다음 세 단계면 됩니다. PAIS는 저장해 둔 도구 목록을 쓰므로 그대로 두면 새 도구가 에이전트에 가지 않습니다 — 에이전트가 Avi·NI 질문을 다른 도구로 보내는 것이 그 증상입니다.
  1. **MCP Servers**에서 그 서버를 열고 **REFRESH SERVER DETAILS**를 누른 뒤 화면을 새로 고칩니다. 도구 수가 늘어 있어야 합니다.
  2. 새로 나타난 도구는 **Not approved**입니다(목록의 다음 쪽에 있을 수 있습니다). 그 도구의 스위치만 켭니다 — 기존 도구는 그대로 둡니다.
  3. 에이전트 편집 화면의 **Tools** → **Add tools**에서 새 도구를 골라(MCP Server 열이 이 서버인지 확인) **ADD**하고 저장합니다. 도구 수가 맞는지 다시 열어 봅니다.
  4. Avi나 Operations for Networks를 새로 연결했다면 에이전트의 **Instructions**도 그 구성의 판으로 바꿉니다(6.1 표의 `pais/agent-instructions-avi.txt`·`-ni.txt`·`-avi-ni.txt`). 도구만 붙이고 지시문이 기본 판이면 모델이 새 도구를 언제 쓸지 모릅니다.
- 도구의 **이름이 바뀌거나 빠졌다면**, 또는 토큰을 바꿨거나(`brcm-setup token rotate` — PAIS에서는 등록한 헤더를 수정할 수 없습니다) 주소가 바뀌었다면, 서버를 지우고 다시 등록한 뒤 **APPROVE ALL TOOLS**를 누르고 에이전트에도 도구를 다시 붙입니다. 에이전트 편집 화면의 **Tools**에서 이전 도구를 빼고, **Add tools**로 새로 승인한 도구를 고른 뒤 저장합니다(6.3의 3단계). 이 작업을 하지 않으면 에이전트가 지워진 서버의 도구를 계속 가리킵니다.

### 6.3 PAIS 에이전트 만들기

1. **Agent Builder** → **Create Agent**를 누릅니다.
2. 값을 넣습니다.

   | 항목 | 값 |
   |---|---|
   | Name | 예: `vcf-ops-agent` |
   | Description | `pais/agent-description.txt`의 내용 |
   | Model Endpoint | **도구 호출(tool calling)을 지원하는** 모델 |
   | Instructions | 켜고, `pais/agent-instructions.txt`(Avi·Operations for Networks 를 연결했으면 6.1 표에서 그 구성의 파일)의 내용을 **줄이지 말고 전체** 붙여 넣습니다 |
   | Knowledge base | 붙이지 않습니다. 문서와 KB 검색은 MCP 서버가 합니다 |
   | Session | **Use session은 Off**로 둡니다. 이어 보기("나머지 보여줘")는 서버가 기억합니다. 켜 두면 대화가 길어질수록 응답이 무거워집니다 |
   | Chat history max length | **비워 두지 말고 `8192`를 넣습니다.** 이 칸을 비워 두면 에이전트를 저장할 수 없고, Session을 Off로 둬도 값이 필요합니다. 이전 대화 길이의 상한이며 단위는 글자 수(characters)입니다 — 칸 아래에 기본값이 "1500 characters" 로 표시됩니다. `8192`는 아래 "시험한 구성"에서 문제없이 쓴 값입니다. 실제로 이전 대화를 보내고 줄이는 것은 Open WebUI pipe입니다(6.5의 대화 이력 Valve) |

3. **Tools** → **Add tools**에서 6.2에서 승인한 도구를 모두 고르고 **Create**를 누릅니다.

지시문은 **컨텍스트 16K 이상**인 모델에 맞춰 작성했습니다. 지시문만으로도 4K를 넘고 4K용 지시문은 따로 없으므로, 4K 모델은 지원하지 않습니다.

| 시험한 구성 | 값 |
|---|---|
| 모델 | `gemma-4-26b-a4b-gptq` |
| 서빙 | vLLM 0.30.0 — `--max-model-len 17408 --gpu-memory-utilization 0.85 --max-num-seqs 16 --enable-prefix-caching --enable-auto-tool-choice --tool-call-parser gemma4 --reasoning-parser gemma4 --language-model-only` |
| PAIS 모델 설정 | 응답 토큰 상한(`max_tokens`)을 **1,500 이상**으로. 너무 작으면 표가 있는 답이 중간에 잘립니다 |
| 서버 답 크기 | `brcm-setup profile 16k`(OVA 기본값과 같음) |
| PAIS 에이전트 설정 | Chat history max length `8192`, Use session Off |

다른 모델도 도구 호출을 지원하고 컨텍스트가 16K 이상이면 쓸 수 있습니다. 다만 위 구성 외에는 시험하지 않았습니다.

### 6.4 Playground에서 확인

Agent Builder의 **Playground**에서 새 세션을 열고 아래처럼 물어봅니다.

| 질문 | 호출돼야 하는 도구 | 정상 결과 |
|---|---|---|
| `VM 목록 보여줘` → `나머지 보여줘` | `vcenter_query` 두 번 | 표, 이어지는 표 |
| `NSX 알람 보여줘` | `nsx_query` | NSX 알람 표 |
| `지난 일주일 동안 CPU 사용률이 가장 높았던 VM 5개` | `ops_query` 또는 `ops_top_n` | Operations의 값 |
| `NSX 인증서 교체는 어떻게 해?` | `nsx_query` | 문서를 찾아 답함 |

도구를 호출하지 않고 말로만 답한다면, 모델이 도구 호출을 지원하지 않거나 에이전트의 Tools에 도구가 붙어 있지 않은 것입니다.
게이트웨이가 받은 호출은 VM에서 `brcm-setup calls`로 볼 수 있습니다.

### 6.5 Open WebUI에 pipe 올리기

pipe는 PAIS의 OpenAI 호환 API로 에이전트 목록을 읽어 Open WebUI의 모델로 보여 주고, 사용자의 질문을 해당 에이전트로 전달합니다.
PAIS 토큰은 기본으로 **Authentik의 OAuth2 password grant**로 받습니다(PAIS 앞에 Authentik이 있는 구성). PAIS 3.0을 built-in 계정(Authentik 없음)으로 세웠다면 3번 표 아래의 **API 토큰 모드**를 씁니다. 다른 IdP를 쓴다면 토큰을 받는 부분(`_fetch_token`)을 그 IdP에 맞게 고쳐야 합니다.

1. Open WebUI에 관리자로 로그인해 **관리자 패널 → Functions → +** (새 Function)을 엽니다.
2. 이름을 정하고(예: `PAIS Multi Agent Pipe`), 코드 칸을 `openwebui/pais_multi_agent_pipe.py`의 내용으로 바꾼 뒤 **저장**하고 **활성화**합니다.
3. Function의 **Valves**(톱니바퀴 아이콘)에 접속 정보를 넣습니다.

   | Valve | 값 |
   |---|---|
   | `PAIS_API_BASE_URL` | `https://<PAIS 주소>/api/v1/compatibility/openai/v1` |
   | `AUTHENTIK_TOKEN_URL` | `https://<Authentik 주소>/application/o/token/` |
   | `OIDC_CLIENT_ID` | PAIS용 Authentik 애플리케이션(OAuth2 provider)의 Client ID |
   | `OIDC_CLIENT_SECRET` | Confidential 클라이언트일 때만 입력합니다. Public 클라이언트라면 비워 둡니다 |
   | `OIDC_USERNAME` | PAIS 접근 그룹(예: `pais-users`)에 속한 Authentik **서비스 계정**의 이름 |
   | `OIDC_PASSWORD` | 그 계정의 **App Password(앱 비밀번호) 토큰**. Authentik 관리 화면의 Directory → Tokens and App passwords에서 그 사용자의 App password를 만들어 넣습니다. 로그인 비밀번호를 넣으면 토큰 발급이 실패합니다 |
   | `VERIFY_SSL` | Open WebUI가 사설 CA를 신뢰하도록 설정하기 전까지는 `false`, 운영 환경에서는 `true`. `true`로 쓰려면 Open WebUI 컨테이너에 CA 묶음을 넣고 `SSL_CERT_FILE`로 지정합니다 |

   나머지 Valve(대화 이력 정리, 힌트, 칩)는 기본값을 그대로 둡니다.
   응답 토큰 상한(`FORWARD_FALLBACK`, 기본 `max_tokens=8192`)도 그대로 둡니다. 앞 대화가 있거나 질문이 길면 pipe가 그 길이만큼 자동으로 줄여(3072까지) 보냅니다. `FORWARD_DEFAULTS`나 채팅의 Controls에 직접 넣은 값은 줄이지 않습니다.

   **API 토큰 모드(PAIS 3.0 built-in 계정, Authentik 없음)** — 위 표의 Authentik·OIDC 칸은 비워 두고 다음만 넣습니다.

   | Valve | 값 |
   |---|---|
   | `PAIS_API_BASE_URL` | `https://<PAIS 주소>/api/v1/compatibility/openai/v1` |
   | `AUTH_MODE` | `api_token` (비워 두면 Authentik 구성. 그 밖의 값은 모델 목록에 "AUTH_MODE 값 … 을 알 수 없습니다" 오류로 보입니다) |
   | `PAIS_API_TOKEN` | PAIS에 로컬 계정으로 로그인해 **사용자 메뉴 → API Tokens**에서 발급한 토큰. 파이프 전용 로컬 계정을 따로 두는 것을 권합니다(그 계정을 지우면 파이프가 멈춥니다). 앞뒤 공백은 지워지고, 줄바꿈 같은 문자가 섞여 들어가면 요청하기 전에 "허용되지 않는 문자" 오류로 알립니다 |
   | `VERIFY_SSL` | 위와 같음 |

   - PAIS를 UI로 활성화하면서 로컬 계정을 넣었다면 API 토큰이 꺼진 채로 만들어집니다. Broadcom 활성화 문서(*Activate Private AI Services 3.0 in an Organization Namespace by Using the UI*)의 활성화 뒤 단계대로 kubectl로 PAISConfiguration을 편집해 `spec.auth.providers`의 `staticCredentials`에 `apiTokens`(`expirationDefault: 720h`, `expirationMax: 8760h`)를 넣어 켠 뒤 발급합니다. PAIS 릴리스 노트에도 같은 내용이 알려진 문제로 적혀 있습니다.
   - 이 토큰은 자동으로 갱신되지 않습니다(위 설정의 기본 만료 720h = 30일). 만료되거나 PAIS에서 폐기되면 모델 목록과 모든 질문에 "PAIS API 토큰이 만료되었거나 폐기되었습니다"가 보이므로, 만료 전에 새로 발급해 `PAIS_API_TOKEN`을 바꿉니다.
   - Broadcom VCF 9.1 설계 가이드는 PAIS의 로컬 인증을 운영용으로 권하지 않습니다(PAIF-PL-RCMD-PAIS-010). VCF Automation이 있는 구성에서는 VCF Automation을 PAIS 인증 제공자로 쓰는 것을 권합니다(PAIF-PL-RCMD-PAIS-008).
4. 모델 목록에 PAIS 에이전트 이름(6.3에서 정한 Name)이 보이면 연결된 것입니다. 목록에 오류 문구가 보인다면 그 문구가 원인입니다(토큰 발급 실패, 주소 오류 등).
5. **관리자 패널 → 설정 → 인터페이스**에서 다음을 설정합니다.
   - **후속 질문 생성**(Follow Up Generation)을 켭니다. 답 끝의 "이어서 물어볼 만한 것"이 질문 칩으로 표시됩니다.
   - **작업 모델**(Task Model)의 외부(External) 칸은 비워 두거나 이 pipe의 모델로 지정합니다. 다른 모델을 고르면 칩과 제목이 pipe를 거치지 않습니다.
   - 칩이 보이려면 사용자마다 **설정 → 인터페이스 → Follow-Up Auto-Generation**(기본값: 켬)이 켜져 있어야 합니다.
   - 제대로 설정됐다면 Open WebUI 로그에 `pais pipe: Open WebUI task follow_up_generation answered locally`가 찍힙니다.
6. 새 채팅에서 6.4의 질문을 물어 같은 답이 나오는지 확인합니다.

- **코드를 새 버전으로 바꾼 뒤에는 Valves를 다시 확인합니다.** 코드를 저장하면 Valves가 빈 기본값으로 돌아갈 수 있습니다. `invalid_client` 오류가 나면 이 경우입니다.
- 코드만 바꿀 때는 스크립트를 쓸 수 있습니다: `OPENWEBUI_URL=https://<open webui> OPENWEBUI_KEY=<관리자 API 키> OPENWEBUI_FUNCTION_ID=<Function ID> python3 openwebui/update_function.py`(사설 CA라면 `--insecure`를 붙입니다). Function ID는 Functions 화면의 주소나, 모델 ID의 앞부분(`<Function ID>.<에이전트 ID>`)에서 확인할 수 있습니다.
- MCP 서버를 다시 배포하는 동안(1분쯤)에는 질문에 "MCP 서버에 연결하지 못해 값을 읽지 못했습니다"라고 답하거나, 답 아래에 `All connection attempts failed`가 연결 실패 때도 나오는 문구라는 한 줄이 붙을 수 있습니다. 이때는 값이 0건이라는 뜻이 아니므로 잠시 뒤 다시 물어봅니다. 모델이 이 문구를 옮기지 않고 "정보가 없습니다"처럼 쓴 답은 pipe가 가리지 못합니다.
- pipe는 Open WebUI 0.10(Authentik 구성)과 0.14.3(API 토큰 모드)에서 시험했습니다. Function에는 `httpx`가 필요한데, Open WebUI 이미지에 기본으로 들어 있습니다.

### 6.6 다른 MCP 클라이언트

PAIS가 아닌 MCP 클라이언트도 6.1의 URL과 헤더로 연결할 수 있습니다. 도구 이름은 제품마다 접두어가 다릅니다: `vcenter_*`, `nsx_*`, `ops_*`, `logs_*`.
대부분의 질문은 `vcenter_query`, `nsx_query`, `ops_query`, `logs_query`에 **사용자의 문장을 그대로** 넘기면 됩니다. 이 규칙은 지시문(`pais/agent-instructions.txt`)에 들어 있으므로, 다른 클라이언트에서도 시스템 프롬프트로 쓰면 됩니다.

## 7. 운영

| 명령 | 하는 일 |
|---|---|
| `brcm-setup status` | 서비스 상태, 버전(커밋), 연결된 제품 |
| `brcm-setup update` | 이 저장소의 새 버전을 받아 시험한 뒤 다시 시작합니다. 특정 버전을 받으려면 `brcm-setup update v1.1.2`처럼 태그 이름을 붙입니다 |
| `brcm-setup update --file <파일>` | 인터넷 없이 **업데이트 파일** 하나로 새 버전을 적용합니다(아래 7.1) |
| `brcm-setup rollback` | 직전에 정상 동작하던 버전으로 되돌립니다 |
| `brcm-setup kb` | `kb/`와 `/opt/brcm-mcp-data/kb/`에 넣은 묶음을 다시 읽어 들입니다 |
| `brcm-setup calls` | 최근 10분 동안 게이트웨이가 받은 도구 호출 |
| `brcm-setup logs` · `restart` | 서비스 로그 보기 · 다시 시작 |
| `brcm-setup ssh on\|off` | root SSH 허용 / 차단 |

- 새 버전은 한 달 주기로 나옵니다. 이미 배포한 VM은 **OVA를 다시 만들지 않고** `brcm-setup update`로 업데이트합니다.
- VM 안의 파일을 직접 고치지 마십시오. 수정된 파일이 있으면 `update`가 거부합니다.
- 인터넷이 없는 VM은 릴리스의 **업데이트 파일**로 업데이트합니다(7.1).
- 운영 환경에서는 `*_VERIFY_SSL=true`로 바꾸고 CA 묶음을 설정하십시오(템플릿의 기본값은 랩용인 `false`입니다).

### 7.1 업데이트 파일로 업데이트 (인터넷 없이)

릴리스마다 파일이 두 종류 올라옵니다.

| 파일 | 쓰는 곳 |
|---|---|
| 소스(저장소 그대로) · 매뉴얼 · 런북 | **처음 구축**: 테스트 환경에서 OVA 를 만듭니다(3장) |
| `brcm-mcp-update-<버전>.tar` · `.tar.sha256` | **업데이트**: 이미 배포한 VM 에 새 버전을 적용합니다 |

업데이트 파일에는 그 버전의 코드(git 묶음)와 필요한 파이썬 패키지가 모두 들어 있어, VM 에 인터넷이 없어도 됩니다.
적용 순서는 `brcm-setup update`와 같습니다: 패키지 설치 → 오프라인 시험 → 재시작 → 상태 확인. 어디서든 실패하면 이전 버전으로 자동으로 돌아가고, 나중에 `brcm-setup rollback`으로 되돌릴 수도 있습니다.

1. 두 파일(`.tar`와 `.tar.sha256`)을 **같은 폴더**에 함께 VM 으로 옮깁니다(예: `/root`).
2. VM 에서 실행합니다.
   ```bash
   brcm-setup update --file /root/brcm-mcp-update-1.1.2.tar
   ```
   `.sha256`과 맞지 않으면 아무것도 바꾸지 않고 멈춥니다(파일을 다시 옮기십시오). 끝나면 `brcm-setup status`의 커밋이 새 버전입니다.

**v1.0 으로 배포한 VM 의 첫 업데이트**는 `--file` 옵션이 아직 없으므로 한 번만 아래처럼 합니다. 파일 안의 적용 스크립트가 같은 일을 합니다.
```bash
cd /root && sha256sum -c brcm-mcp-update-1.1.2.tar.sha256
install -d /opt/brcm-mcp-data/airgap && tar -C /opt/brcm-mcp-data/airgap -xf brcm-mcp-update-1.1.2.tar
/opt/brcm-mcp-data/airgap/brcm-mcp-update-1.1.2/apply-kit.sh
```

- 업데이트에 성공하면 그 VM 은 그 뒤로도 파일로 업데이트합니다(코드도 패키지도 파일 안의 묶음에서 받습니다). 업데이트가 거부되거나 실패해 되돌아가면 원래 받던 곳으로 되돌려 놓습니다. 성공하면 예전 업데이트 파일의 폴더는 지웁니다. 다시 인터넷으로 받으려면:
  `git -C /opt/brcm-mcp remote set-url origin https://github.com/Heungryeol/VCF-MCP-server.git && rm /opt/brcm-mcp-data/wheels`
- 업데이트 파일은 OVA 를 만드는 작업 PC(Photon OS 5)에서 만듭니다: 저장소 폴더에서 `./deploy/airgap/make-update.sh v1.1.2` → `dist/brcm-mcp-update-1.1.2.tar`(약 50MB). 릴리스에 이미 올라온 파일을 쓰면 직접 만들 필요는 없습니다.
  - 패키지는 Python 버전마다 다르므로, 작업 PC 의 `python3 -V` 와 VM 의 `python3 -V` 가 같은 버전(예: 3.14)이어야 합니다. OVA 는 빌드 때 `tdnf update` 로 Python 을 올리므로 작업 PC 도 `tdnf -y update` 를 해 둡니다. 다르면 적용은 아무것도 바꾸기 전에 멈추고 두 버전을 알려 줍니다. Photon OS 5 가 아닌 곳에서는 만들기를 거부합니다.
- 시험을 건너뛰려면 `brcm-setup update --file <파일> --skip-tests` 처럼 뒤에 붙입니다(대상은 그대로 파일의 버전입니다).
- 새 버전에서 도구가 늘었으면(`brcm-setup selftest`의 도구 목록), PAIS에서 서버의 **REFRESH SERVER DETAILS** → 새 도구 승인 → 에이전트에 추가를 합니다. 도구 이름이 바뀌거나 빠졌으면 서버를 지우고 다시 등록합니다(6.2).

## 8. 동작 방식

```
사용자 ──▶ AI 에이전트(LLM) ──MCP──▶ 게이트웨이 :8080/mcp
                                         ├─ vcenter_*  ──▶ vCenter API · 문서/KB
                                         ├─ nsx_*      ──▶ NSX Policy API · 문서/KB
                                         ├─ ops_*      ──▶ VCF Operations API (알림·지표·용량)
                                         └─ logs_*     ──▶ VCF Operations for Logs
```

1. **질문 하나에 호출 하나.** 모델은 사용자의 문장을 `*_query` 도구에 그대로 넘깁니다. 어떤 API를 부를지는 모델이 아니라 서버가 문장을 읽고 정합니다. 작은 모델로도 쓸 수 있게 하려는 것입니다.
2. **게이트웨이의 전달.** 모델이 다른 제품의 도구를 골라도(예: 알림 질문을 vCenter 도구로 보내도) 게이트웨이가 맞는 제품으로 넘겨 답합니다. 여러 제품의 값을 합쳐야 하는 질문(주요 이슈 정리, 원인 분석, 인프라 현황)은 게이트웨이가 여러 제품을 동시에 호출해 하나의 답으로 만듭니다.
3. **모르는 것을 아는 척하지 않습니다.** 읽지 못한 값은 "확인 못 함"과 그 이유로 답합니다. 0건과 읽지 못한 것을 구분합니다.
4. **답 크기 제한.** 답은 모델의 컨텍스트에 맞는 크기(기본값: vCenter·NSX·Logs 약 2,000자, Operations 약 1,500자) 안에서 만들고, 넘치는 부분은 "나머지 보여줘"로 이어서 봅니다.
5. **문서 검색.** `kb/`의 묶음을 시작할 때 메모리 색인으로 읽어 들입니다. 방법·절차나 오류 문장에 관한 질문은 이 색인에서 해당 쪽을 찾아 출처(문서 이름과 쪽, KB 번호)와 함께 답합니다. 한국어 질문은 용어 사전으로 영어 낱말을 더해 검색합니다.
6. **읽기 전용.** 제품 API는 조회만 호출합니다(`*_READ_ONLY=true`).
7. **한 제품의 문제가 전체를 멈추지 않습니다.** 설정이 틀렸거나 접속되지 않는 제품은 로그를 남기고 빠지며, 나머지 제품은 계속 동작합니다.

답 아래의 "이어서 물어볼 만한 것"은 그 답 다음에 실제로 답할 수 있는 질문들입니다.

## 9. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| 빌드가 패키지 설치 단계에서 멈춤 | 빌드 VM의 네트워크에서 Photon 패키지 저장소로 나갈 수 있는지 확인합니다. `ON_ERROR=abort`로 VM을 남겨 두고 확인할 수 있습니다 |
| 배포 후 8080 포트가 응답하지 않음 | `brcm-setup status`, `journalctl -u brcm-mcp -n 80` |
| SSH도 접속되지 않음 | vCenter 콘솔에서 `ip -4 addr`, `journalctl -u brcm-firstboot --no-pager \| tail -30`을 실행해 입력한 IP와 게이트웨이를 확인합니다 |
| 제품 도구가 보이지 않음 | 그 제품의 주소가 비어 있거나 로그인에 실패한 것입니다. `brcm-setup check`로 확인합니다 |
| 로그 도구가 403을 돌려줌 | `brcm-setup logs-probe` |
| 에이전트가 401을 받음 | `brcm-setup token`의 헤더 값(`Apikey` 포함)을 그대로 넣었는지 확인합니다 |
| 답이 중간에 잘림 | `brcm-setup profile`로 모델의 컨텍스트에 맞는 크기를 고릅니다 |

## 10. 알려진 제한 사항

이 버전(v1.1.2)에서 알고 있지만 아직 고치지 않은 동작입니다. 질문을 바꿔서 피할 수 있는 항목은 그 방법을 함께 적었고, 피할 방법이 없는 항목도 있습니다. 다음 버전부터 줄여 나갈 예정입니다.

### 문서·KB 검색

- 들어 있는 문서는 VCF 9.1 기준으로 골라 넣은 묶음입니다. 묶음에 없는 주제(예: NSX 로드밸런서의 리다이렉션이나 오류 페이지)를 물으면 "찾지 못했습니다"라고 답하거나 비슷한 다른 쪽을 엽니다. 모델이 일반론으로 빈 곳을 채울 수 있으니, 답의 출처(문서 이름과 쪽, KB 번호)를 꼭 확인하십시오.
- 영향, 위치, 다운로드를 묻는 일부 질문("… 바꾸면 어떤 영향이 있어?", "… 어디서 받아?")은 관련은 있지만 질문과 다른 쪽(만드는 절차, 다른 제품의 KB)을 열 수 있습니다. 일치도(★)가 높게 나와도 내용이 맞지 않을 수 있습니다. 예를 들어 ESXi 지원 번들을 물었는데 vCenter 지원 번들 메모가 열릴 수 있습니다.
- vCLS VM을 다시 만들거나 다시 배포하는 방법을 물으면, 특수한 경우(모든 데이터스토어가 차단된 경우)를 다룬 KB 한 편으로 답합니다. 일반 절차(Retreat Mode를 껐다 켜기)는 나오지 않습니다.
- 영어 오류 메시지를 붙여 넣었을 때 흔한 낱말만 들어 있으면, 관련 없는 KB(다른 제품 포함)가 열릴 수 있습니다. 오류 메시지 전체와 제품 이름을 함께 넣으면 더 잘 찾습니다.
- 조건이 붙은 방법 질문("… 리소스 풀 메모리 예약 권장", "감시 호스트 대역폭 요구사항")은 조건이 빠진 일반적인 쪽이나 다른 주제의 쪽이 1위로 나올 수 있습니다.
- 알림 설정 방법이나 NSX 등록 방법을 물으면, 이름이 비슷한 다른 기능의 쪽이 열릴 수 있습니다. 예: "how to configure alert rules" → Compliance Benchmarks, "VCF Operations 알림 정의 설정 방법" → Health and Diagnostics 설정, "SDDC Manager 알림 설정 방법" → 백업 설정, "<호스트> 알림 설정 방법" → 서버 하드웨어 설명서, NSX "로컬 매니저 등록 방법" → VCF Operations 등록. 답에 나온 문서 제목이 물어본 기능과 같은지 확인하십시오.
- 문서 답 아래에 나오는 쪽 칩 중에는 관련이 적은 쪽이 섞여 있을 수 있습니다.
- vSphere 수명 주기 표에서 9.0·9.1의 기술 안내 종료일(EoTG)은 Broadcom 공식 표에 없고 공개 자료마다 달라서 "미확인"으로 표시됩니다.

### vCenter·NSX 조회

- **IDS/IPS 의 이벤트·알람과 방화벽 규칙의 적중 횟수(히트 카운트)는 읽지 않습니다.** "IDS 이벤트 있어?"나 "app 정책에서 안 쓰는 규칙 있어?"에는 읽지 않는다고 답하고, NSX 알람 가운데 IDS/IPS 의 것과 비활성화된 규칙만 보여 줍니다. 묻는 말에 따라 규칙 전체가 나올 수도 있으니, 이 답을 보고 규칙을 지우지 말고 NSX Manager 화면에서 적중 횟수를 확인하십시오.
- 목록의 다음 쪽은 "나머지 보여줘"나 "다음 20개"로 물어 주십시오. vCenter는 목록을 보여 준 바로 뒤에 "다음 …"으로 시작하는 질문("다음 알람", "다음 버전", "다음 단계", "next hop …")을 받으면 앞 목록의 다음 쪽으로 이해할 수 있습니다. 새 질문은 "다음" 없이 물어 주십시오.
- vCenter의 알람, 스냅샷, 포트 그룹 표는 이어 보기를 지원하지 않습니다. 표가 잘렸다면 색, 종류, 이름으로 범위를 좁혀 다시 물어 주십시오. 호스트 버전 표는 "나머지 보여줘"로 다음 쪽을 볼 수 있습니다.
- 문서를 보여 준 바로 뒤에 조회 질문을 하면 앞 문서를 이어 읽는 것으로 이해할 수 있습니다. 대상(VM, 호스트)을 분명히 밝혀 다시 물어 주십시오.
- 번호 없이 vmk, vmnic, 업링크를 묻는 질문이나, "T0"와 "Tier-0"처럼 같은 뜻을 다르게 쓴 질문은 조회로 갈 때도 있고 문서로 갈 때도 있습니다. "Tier-0 게이트웨이가 다운되면 어떤 영향이 있어?"에는 영향이 아니라 Tier-0 목록 표로 답합니다. 이 표를 "영향 없음"으로 읽지 마십시오. 이 문장으로는 영향이나 HA 문서가 열리지 않으니, "Tier-0 HA 모드 변경 방법"처럼 물어 주십시오.
- NSX의 Edge 노드 "사양"만 물으면 노드 상태 표로 답합니다. 필요한 사양은 "엣지 노드 사양 요건 알려줘"로 물어 주십시오.
- VM 업타임 표의 순서는 질문에서 요청한 정렬을 따릅니다. 첫 쪽 첫 줄의 VM 이름 뒤 괄호 안에 "— 표는 요청한 정렬 순서"라고 적혀 있으면, 그 VM은 표에서 켜져 있는 VM 중 첫 행입니다. 이 표시가 없으면 첫 줄의 VM은 목록 전체를 기준으로 고른 것(가장 오래 켜진 VM이나 가장 최근에 켜진 VM, 재부팅 질문이면 게스트 OS 가동 시간이 가장 짧은 VM)이라 표의 첫 행과 다를 수 있습니다. 답의 첫 줄과 표의 첫 행이 같은 VM인지 확인하십시오. 이 표시는 답 길이에 따라 첫 질문에서도, 같은 대화의 두 번째 질문부터도 빠질 수 있습니다. 순서를 바꾸려면 "최근 켜진 VM 순으로 보여줘" 또는 "오래 켜진 VM 순으로 보여줘"로 물어 주십시오. "적은 순", "최신순", "켜진 시각 순"은 방향으로 이해하지 못합니다("짧은 순", "최근"은 이해합니다).
- GPU가 없는 VM은 "GPU 없는 VM", "esx08 의 GPU 없는 VM"처럼 물어 주십시오. 리소스 풀이나 게스트 OS를 함께 말하면("dev 리소스 풀의 GPU 없는 VM", "GPU 없는 Windows VM") GPU가 있는 VM이 나옵니다.
- "지원 종료된 ESXi 호스트 있어?"는 일반 지원 종료(EoGS) 날짜로만 판단합니다(기술 안내 종료(EoTG)는 보지 않습니다). "호스트가 있어?", "보여주세요"처럼 조사나 어미를 바꾸면 지원 종료로 거르지 않은 호스트 목록이 나오니, 이 문장 그대로 물어 주십시오.
- 클러스터 이름으로 VMkernel 표를 좁히는 것은 "<클러스터> vmk MTU 보여줘" 같은 짧은 형식에서만 됩니다. "ESXi 호스트"나 "모든 호스트"를 붙이면 전체 호스트의 표가 나옵니다. 데이터센터가 달라도 이름이 같은 클러스터 두 개는 한 표로 합쳐집니다.
- "Tools 레벨 낮은 VM"은 업그레이드가 필요한 VM의 표입니다. "… VM 목록"만 쓰거나 "VMTools …"처럼 쓰면 업그레이드 필요 여부로 거르지 않은 목록이 나오니, "Tools 업그레이드 필요한 VM"으로 물어 주십시오.
- NSX에서 "<노드 이름> 터널 상태"를 물으면, 그 이름(숫자나 점이 들어간 이름)에 맞는 트랜스포트 노드가 하나일 때는 그 노드의 행으로 답하고, 여럿이면 어느 노드인지 되묻습니다. 선택지는 최대 4개이며, 그 밖의 노드는 "<표시 이름> 터널 상태"로 직접 물어 주십시오. 다음 경우에는 노드 행 대신 문서나 안내로 답합니다: 표시 이름이 같은 노드가 둘인 경우, 표시 이름의 첫 점 앞에 공백이나 괄호가 있는 경우("esx01 (maint)"), 한 이름에 맞는 노드가 여럿이고 그중 표시 이름에 공백이나 괄호가 있는 경우. 이때는 "BFD 터널 상태 보여줘" 표를 보십시오. 이상이 있는 노드는 모두 나오고, 표에 없는 노드는 터널이 모두 UP인 노드로 셉니다.
- `brcm-setup profile 4k`(상한 1,000자)나 상한을 1,200자 이하로 잡은 환경에서는 터널과 DFW 답의 "나머지 보여줘" 칩이 빠지거나, 첫 쪽이 상한을 넘을 수 있습니다. 16k 프로필과 기본값(2,000자·1,500자)에서는 생기지 않습니다.
- NSX 단독 에이전트에서는 VM이 실행 중인 호스트처럼 vCenter가 가진 정보를 묻는 칩에 "vCenter가 가진 정보"라고만 답합니다. 게이트웨이를 거치면 vCenter가 답합니다.

### VCF Operations

- 객체가 아주 많은 환경(이름 조회 결과가 200행 초과)에서는 짧은 이름이 정확히 하나에 맞아도 "하나로 정하지 못했습니다"라며 되물을 수 있습니다. FQDN으로 물어 주십시오.
- 성능 저하(느려짐) 답은 달라진 지표가 많으면(상한 1,500자에서 12개 이상, 1,000자에서는 3~8개부터) 상한보다 길어질 수 있고, 1,000자에서는 칩이 모두 빠질 수 있습니다.
- 기간 해석: 시작 날짜에 달을 쓰지 않은 범위("20일부터 25일까지"), 거꾸로 쓴 범위, 아직 오지 않은 날짜는 다른 기간으로 해석될 수 있습니다. 답의 첫 줄에 나온 기간을 확인하십시오.
- 히트맵은 CPU 사용률 평균과 메모리 사용률 평균만 그립니다. "CPU/메모리 히트맵", "CPU 메모리 히트맵"처럼 두 지표를 함께 말하면 따로 알리지 않고 메모리 하나만 그립니다. "CPU 메모리 말고 디스크 히트맵", "메모리 말고 CPU 히트맵"처럼 메모리라는 낱말이 들어가면 무엇을 제외하든 메모리 격자를 그립니다. "CPU 온도 히트맵", "CPU 최대 히트맵"도 사용률 평균 격자를 그립니다. 답의 첫 줄에 나온 지표 이름을 확인하고, 지표는 하나씩 물어 주십시오.
- "vSAN 클러스터는 정상인데 …"처럼 vSAN을 제쳐 둔 한국어 문장에도 vSAN 상태로 답할 수 있습니다. 'vSAN is fine'처럼 영어로 쓰면 바르게 이해합니다.
- VKS 노드·파드 수를 물었을 때 상한이 1,500자 이하이고 진행 중인 알림이 있으면 짧은 형태로 답합니다. 이때 Kubernetes 통합 계정 이름과 확인할 곳은 칩을 눌러야 보입니다.
- VKS가 아닌 Kubernetes 통합 계정의 노드 이름이 VKS 클러스터 이름으로 시작하면, 그 클러스터의 값으로 셀 수 있습니다.
- "<이름> 호스트 모범 사례", "<이름> 클러스터 권장 사항"처럼 객체 이름과 종류를 함께 쓴 모범 사례 질문에는 "답하는 방법을 모르는 질문"이라고 답합니다. 이름 없이 "호스트 모범 사례"로 물으면 문서 안내로 답합니다("권장 사항"이 아니라 "모범 사례"라고 써야 합니다). 한 자리 숫자로 된 이름(예: 제품 버전처럼 보이는 이름)은 이 규칙에 해당하지 않아 목록이 나올 수 있습니다.
- 일부 안내문(note)은 영어로만 나옵니다.

### Operations for Logs

- 이름을 지정한 파드나 네임스페이스는 hostname으로 찾기 때문에 0줄이 나올 수 있습니다. 파드처럼 생긴 VM 이름(예: harbor-core-1, VKS 노드 VM)도 0줄이 나올 수 있습니다. 0줄이라고 해서 그 대상에 로그가 없다는 뜻은 아닙니다.
- 단독으로 설치한 Harbor 레지스트리 VM의 로그는 읽지 않습니다.
- 로그 위치나 문서를 묻는 질문은 Logs 답 아래의 "… 문서에서 찾아줘" 칩을 한 번 더 눌러야 문서가 열리는 경우가 있습니다.

### 게이트웨이

- 배포 화면(OVA)이나 `brcm-setup infra add`로 연결한 첫 번째 VCF는 입력한 vCenter·NSX(보통 관리 도메인)만 조회합니다. 같은 VCF의 워크로드 도메인 vCenter·NSX는 조회하지 않습니다.
- 여러 제품을 합치는 답(주요 이슈 정리, 원인 분석, 인프라 현황)은 크기 제한 때문에 칩이나 로그 표의 범위 표시(분석한 줄 수)가 빠질 수 있습니다.
- 도메인이 여럿인 환경에서 다른 도메인의 답 아래에 나오는 이름 없는 칩(VM, 데이터스토어, 호스트 목록)은 기본 도메인을 조회합니다. 도메인 이름을 붙여 물어 주십시오.
- 읽기 전용 계정으로 vCenter의 Supervisor 목록을 읽을 때 403이 나면, Operations가 VKS 객체를 찾지 못했을 때 덧붙이는 "vCenter의 Supervisor 수" 한 줄이 빠지고 Operations의 답만 나갑니다(로그에만 기록됩니다).
- SDDC Manager나 도메인이 여럿인 큰 환경에서의 일부 동작(도메인별 Supervisor 확인, 짧은 이름이 같은 사이트의 구분)은 도메인이 하나인 랩에서만 시험했습니다.
- vCenter가 응답하지 않으면, Logs에 로그 위치를 묻는 질문의 답이 최대 5초(`BRCM_LOGS_WHERE_TIMEOUT`) 늦어집니다.
- 모델이 제품의 답을 그대로 옮기지 않고 다시 쓸 수 있습니다(표의 행이나 굵은 글씨가 빠지는 등). 인프라나 호스트 이름을 한 글자 틀리게 옮기기도 합니다. 등록된 인프라 이름과 한 글자만 다른 경우는 게이트웨이가 바로잡고 첫 줄에 그 사실을 적습니다. 숫자와 날짜는 제품의 답이 기준입니다.
