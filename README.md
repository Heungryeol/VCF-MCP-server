# VCF MCP Server

VMware Cloud Foundation(VCF)·vSphere 환경을 자연어로 조회하는 **MCP 서버 어플라이언스**입니다.
vCenter, NSX, VCF Operations, VCF Operations for Logs 를 하나의 MCP 엔드포인트로 묶고,
제품 문서·KB 검색을 함께 제공합니다. 모든 호출은 **읽기 전용**입니다.

- 버전: **0.9.1** (`VERSION` 파일)
- 이 저장소만 있으면 OVA 를 직접 빌드해 vCenter 에 임포트할 수 있습니다. KB 묶음(`kb/`)이 함께 들어 있어 따로 받을 것이 없습니다.

```
git clone  ──▶  build-ova.sh (Packer)  ──▶  dist/brcm-mcp-<버전>-<커밋>.ova  ──▶  deploy-ova.sh (ovftool)  ──▶  MCP 엔드포인트
```

## 빠른 시작

준비물과 각 단계의 설명은 [docs/MANUAL.md](docs/MANUAL.md) 에 있습니다.

```bash
git clone https://github.com/Heungryeol/VCF-MCP-server.git && cd VCF-MCP-server

# 1) OVA 빌드 (빌드용 vCenter 값 입력)
cp deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl.example deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
vi deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
read -rs PKR_VAR_vcenter_password && export PKR_VAR_vcenter_password
./deploy/ova/build-ova.sh

# 2) 임포트 (배포할 vCenter·VM 네트워크 값 입력, 비밀번호는 실행 중에 묻습니다)
cp deploy/ova/deploy.env.example deploy/ova/deploy.env
vi deploy/ova/deploy.env
./deploy/ova/deploy-ova.sh

# 3) VM 에서: 인프라 연결 확인, MCP 토큰 확인
ssh root@<VM 주소>
brcm-setup status
brcm-setup check
brcm-setup token
```

4) 에이전트 연결: PAIS 에 MCP 서버를 등록하고 에이전트에 `pais/agent-instructions.txt` 를 붙인 뒤, Open WebUI 에 `openwebui/pais_multi_agent_pipe.py` 를 Function 으로 올립니다 — [매뉴얼 6장](docs/MANUAL.md#6-ai-에이전트에-등록).

vSphere Client 의 "OVF 템플릿 배포" 로 임포트해도 됩니다. 배포 화면의 입력 칸(네트워크, root, 제품 접속 정보)을 채우면 첫 부팅 때 적용됩니다.

## 구성

| 경로 | 내용 |
|---|---|
| `gateway/` | 네 제품 서버를 한 엔드포인트로 묶는 게이트웨이 |
| `servers/` | 제품별 MCP 서버 (vcenter, nsx, vcf-ops, vcf-logs) |
| `kb/` | 적재되는 제품 문서·KB 묶음 |
| `deploy/ova/` | OVA 빌드(Packer)·배포(ovftool)·첫 부팅 설정 |
| `deploy/photon/` | 설치·업데이트 스크립트, 설정 템플릿, `brcm-setup` 이 쓰는 도구 |
| `deploy/airgap/` | 인터넷이 없는 환경으로 옮기는 키트 |
| `docs/MANUAL.md` | 매뉴얼 (빌드 → 임포트 → 인프라 연결 → 동작 원리) |

## 버전

버전은 `1.0`, `1.1`, `1.2` … 순서로 올라가며 버전마다 태그(`v1.0`)가 하나 있습니다.
이미 배포한 VM 은 `brcm-setup update` 로 새 버전을 받습니다(OVA 를 다시 만들 필요 없음).

## 주의

- 계정은 **읽기 전용 계정**을 쓰기를 권합니다. 서버는 조회만 하지만, 권한을 좁혀 두는 것이 안전합니다.
- `kb/` 의 문서 본문은 Broadcom 의 제품 문서·KB 입니다. 권리는 Broadcom 에 있습니다.
- 답은 연결된 제품의 API 가 준 값과 적재된 문서에서만 나옵니다. 운영 변경 전에는 제품 화면에서 다시 확인하십시오.
