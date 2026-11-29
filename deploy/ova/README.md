# OVA 빌드·배포

전체 절차와 준비물은 [docs/MANUAL.md](../../docs/MANUAL.md) 의 2·3·4장에 있습니다.

```
[테스트(빌드) 환경 — 인터넷 필요]
  작업 PC: build-ova.sh
     └─ packer ─▶ 빌드용 vCenter: 빌드 VM (Photon 5 ISO 무인 설치 → 코드·패키지 설치 → 오프라인 시험)
                     └─ OVA 내보내기 ─▶ 작업 PC: dist/brcm-mcp-<버전>-<커밋>.ova + .sha256

        ── OVA 파일 반출 (USB·파일 전송, sha256 확인) ──▶

[고객 환경 — 인터넷 없어도 됨]
  고객 vCenter: OVF 템플릿 배포 (또는 작업 PC 가 닿으면 deploy-ova.sh ── ovftool)
     └─ 새 VM 첫 부팅: IP, root, 제품 접속 정보, 토큰  ─▶  AI 에이전트에 MCP 등록
                       brcm-setup update ◀── 이 저장소 (인터넷이 닿을 때)
```

딜리버리 흐름(테스트 환경에서 빌드 → OVA 파일 반출 → 고객 환경에서 설치)은 매뉴얼 2장의 그림과 표에 있습니다.

OVA 안의 코드는 복사본이 아니라 이 저장소의 git clone 입니다. 배포한 VM 은 `brcm-setup update` 로
새 버전을 받으므로, OVA 는 처음 한 번만 빌드하면 됩니다.

| 파일 | 역할 |
|---|---|
| `build-ova.sh` | git bundle → Packer → 배포 화면 입력 칸 추가 → OVA |
| `deploy-ova.sh` + `deploy.env` | ovftool 배포, 기동 확인 |
| `add_ovf_properties.py` | 배포 화면의 입력 칸(네트워크, root, vCenter/NSX/Operations 접속 정보) |
| `packer/` | Photon 5 무인 설치, `provision.sh`(clone + `install.sh` + 시험), `cleanup.sh` |
| `guest/brcm-firstboot.sh` | 첫 부팅에 입력값 적용, VM 마다 새 토큰 |
| `guest/brcm-setup` | VM 관리 명령(status, token, infra, update, rollback …) |

`deploy.env` 와 `packer/brcm-mcp.auto.pkrvars.hcl` 은 git 에 올라가지 않습니다.
