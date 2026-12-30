# VCF MCP Server

VMware Cloud Foundation(VCF)과 vSphere 환경을 자연어로 조회하는 **MCP 서버 어플라이언스**입니다.
vCenter, NSX, VCF Operations, VCF Operations for Logs(그리고 선택으로 Avi Load Balancer·VCF Operations for Networks)를 하나의 MCP 엔드포인트로 묶고,
제품 문서와 KB 검색도 함께 제공합니다. 모든 호출은 **읽기 전용**입니다.

- 버전: **1.1.2** (`VERSION` 파일)
- 이 저장소만 있으면 OVA를 직접 만들어 vCenter에 배포할 수 있습니다. KB 묶음(`kb/`)도 함께 들어 있어 따로 받을 것이 없습니다.

```
git clone  ──▶  build-ova.sh (Packer)  ──▶  dist/brcm-mcp-<버전>-<커밋>.ova  ──▶  deploy-ova.sh (ovftool)  ──▶  MCP 엔드포인트
```

## 1.1에서 달라진 점

Avi Load Balancer와 VCF Operations for Networks를 연결할 수 있고, VM 이름으로 로드밸런서를 찾거나 표의 번호로 이어서 물을 수 있습니다.
전체 내용은 [릴리스 노트](docs/RELEASE-NOTES-1.1.md)에 있고, 80초짜리 [소개 영상](docs/VCF-MCP-Server-1.1-intro.mp4)도 있습니다(소리 없음).
설치와 등록에서 고친 것은 [1.1.1 릴리스 노트](docs/RELEASE-NOTES-1.1.1.md)에, 답을 고친 것은 [1.1.2 릴리스 노트](docs/RELEASE-NOTES-1.1.2.md)에 있습니다.
**2027년 1월 1일 이후에는 1.1.2로 만들고 업데이트하십시오.** 1.1과 1.1.1은 그날부터 OVA 빌드와 업데이트가 실패합니다.

## 빠른 시작

준비할 것과 단계별 설명은 [docs/MANUAL.md](docs/MANUAL.md)에 있습니다.
고객에게 건넬 슬라이드 런북(화면 캡처 포함)은 [docs/VCF-MCP-Server-Runbook-v1.0.pptx](docs/VCF-MCP-Server-Runbook-v1.0.pptx)입니다. 명령과 값의 기준은 매뉴얼입니다.
Private AI Services(PAIS) 3.0 자체의 구축은 [docs/PAIS3_0_runbook_v1_0_public.pdf](docs/PAIS3_0_runbook_v1_0_public.pdf)를 보십시오. 화면과 값은 랩 환경의 예시입니다.

```bash
git clone https://github.com/Heungryeol/VCF-MCP-server.git && cd VCF-MCP-server

# 1) OVA 만들기 (빌드용 vCenter 정보 입력)
cp deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl.example deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
vi deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl
read -rs PKR_VAR_vcenter_password && export PKR_VAR_vcenter_password
./deploy/ova/build-ova.sh

# 2) 배포 (배포할 vCenter와 VM 네트워크 정보 입력, 비밀번호는 실행 중에 물어봅니다)
cp deploy/ova/deploy.env.example deploy/ova/deploy.env
vi deploy/ova/deploy.env
./deploy/ova/deploy-ova.sh

# 3) VM에서: 인프라 연결과 MCP 토큰 확인
ssh root@<VM 주소>
brcm-setup status
brcm-setup check
brcm-setup token
```

4) 에이전트 연결: PAIS에 MCP 서버를 등록하고, 에이전트에 `pais/agent-instructions.txt`의 지시문을 넣은 뒤, Open WebUI에 `openwebui/pais_multi_agent_pipe.py`를 Function으로 올립니다. 자세한 내용은 [매뉴얼 6장](docs/MANUAL.md#6-ai-에이전트-연결)을 보십시오.

vSphere Client의 "OVF 템플릿 배포"로 배포해도 됩니다. 배포 화면의 입력 칸(네트워크, root, 제품 접속 정보)을 채우면 첫 부팅 때 적용됩니다.

## 구성

| 경로 | 내용 |
|---|---|
| `gateway/` | 제품 서버를 한 엔드포인트로 묶는 게이트웨이 |
| `servers/` | 제품별 MCP 서버 (vcenter, nsx, vcf-ops, vcf-logs, avi, ni) |
| `kb/` | 적재되는 제품 문서·KB 묶음 |
| `deploy/ova/` | OVA 빌드(Packer)·배포(ovftool)·첫 부팅 설정 |
| `deploy/photon/` | 설치·업데이트 스크립트, 설정 템플릿, `brcm-setup` 이 쓰는 도구 |
| `deploy/airgap/` | 업데이트 파일 만들기·적용(`make-update.sh`, `brcm-setup update --file`) |
| `docs/MANUAL.md` | 매뉴얼 (OVA 만들기 → 배포 → 인프라 연결 → 동작 방식) |
| `docs/RELEASE-NOTES-1.1.md`, `docs/RELEASE-NOTES-1.1.1.md`, `docs/RELEASE-NOTES-1.1.2.md` | 1.1, 1.1.1, 1.1.2 릴리스 노트 |

## 버전

버전은 `1.0`, `1.1`, `1.2` … 순서로 올라가고(고침만 있는 판은 `1.1.1`처럼 끝자리), 버전마다 태그(`v1.0`)가 하나씩 있습니다.
이미 배포한 VM은 `brcm-setup update`로 새 버전을 받습니다(OVA를 다시 만들 필요가 없습니다).

## 주의

- **읽기 전용 계정**을 쓰는 것을 권장합니다. 서버는 조회만 하지만, 권한을 좁혀 두는 편이 안전합니다.
- `kb/`의 문서 본문은 Broadcom의 제품 문서와 KB이며, 권리는 Broadcom에 있습니다.
- 답은 연결된 제품의 API가 돌려준 값과 들어 있는 문서에서만 나옵니다. 운영 환경을 바꾸기 전에는 제품 화면에서 다시 확인하십시오.
