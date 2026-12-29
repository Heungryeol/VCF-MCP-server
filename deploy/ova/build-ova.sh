#!/usr/bin/env bash
# =============================================================================
# build-ova.sh -- [bastion] git bundle -> Packer builds Photon OS 5 VM -> OVA
#
# Needs: packer (1.10+), ovftool, python3, xorriso, git
#        deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl  (copy the .example)
#        export PKR_VAR_vcenter_password='...'
#
#   ./deploy/ova/build-ova.sh
#   ON_ERROR=abort ./deploy/ova/build-ova.sh   # keep the build VM if it fails
#
# The OVA carries the commit checked out here, as a git clone. Build an OVA
# rarely (new Photon base, new first-boot logic); ship code with update.sh.
# Result: dist/brcm-mcp-<version>.ova (+ .sha256)
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/../.."
VARS="deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl"

for c in packer ovftool python3 xorriso git; do
  command -v "$c" >/dev/null || { echo "'$c' is required."; exit 1; }
done
[[ -f "${VARS}" ]] || { echo "${VARS} missing -- copy ${VARS}.example and fill it in."; exit 1; }
[[ -n "${PKR_VAR_vcenter_password:-}" ]] || grep -q '^vcenter_password' "${VARS}" \
  || { echo "vCenter password: export PKR_VAR_vcenter_password='...'"; exit 1; }
if pgrep -x apt-mirror >/dev/null; then
  echo "apt-mirror is syncing on this machine; build after it finishes."; exit 1
fi

# The bundle holds commits only. Building with uncommitted edits would give
# an OVA whose code matches no commit -- impossible to reproduce or update.
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  git status --short --untracked-files=no
  echo "Uncommitted changes (above). Commit them first."; exit 1
fi
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
SHA="$(git rev-parse --short HEAD)"
git fetch -q origin || true
grep -q . < <(git branch -r --contains HEAD 2>/dev/null) \
  || echo "WARNING: ${SHA} is not on GitHub yet -- push it, or update.sh on the VM cannot find it later."

APPVER="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' gateway/src/brcm_mcp/__init__.py)"
# A public snapshot (scripts/release_public.py) carries its version in a VERSION file at the root:
# the OVA built from "v1.0" is named 1.0-<sha>, not after the package's internal 0.1.0.
[[ -f VERSION ]] && APPVER="$(head -1 VERSION | tr -cd '0-9.')"
VERSION="${VERSION:-${APPVER:-0.0.0}-${SHA}}"
mkdir -p dist
BUNDLE="dist/brcm-mcp-src.bundle"
git bundle create "${BUNDLE}" HEAD "${BRANCH}" 2>/dev/null
echo "Source: ${BRANCH} @ ${SHA}  ->  ${BUNDLE}"

VM_NAME="$(awk -F'"' '/^vm_name/ {print $2}' "${VARS}")"; VM_NAME="${VM_NAME:-brcm-mcp-photon5-build}"
rm -rf deploy/ova/output
packer init deploy/ova/packer
# ON_ERROR=abort keeps a failed build VM running (root / build_password at
# build_ip) so the failing step can be rerun by hand instead of waiting for a
# whole new build; delete the VM afterwards. Default: Packer removes it.
packer build -force -on-error="${ON_ERROR:-cleanup}" \
  -var-file="${VARS}" -var "source_bundle=$(pwd)/${BUNDLE}" deploy/ova/packer

OVF_DIR="deploy/ova/output/ovf/${VM_NAME}"
[[ -d "${OVF_DIR}" ]] || OVF_DIR="deploy/ova/output/ovf"
OVF="$(find "${OVF_DIR}" -maxdepth 1 -name '*.ovf' | head -1)"
[[ -n "${OVF}" ]] || { echo "Exported OVF not found."; exit 1; }

python3 deploy/ova/add_ovf_properties.py "${OVF}" "${VERSION}"

OVA="dist/brcm-mcp-${VERSION}.ova"
rm -f "${OVA}"
# No --compress: vSphere Client's "Deploy OVF Template" refuses an OVA whose disks are
# gzip-compressed ("compressed disks are not supported for OVF import", developer B, 11-30).
# The exported VMDK is already streamOptimized, so the OVA stays small without it.
ovftool --shaAlgorithm=SHA256 "${OVF}" "${OVA}"
sha256sum "${OVA}" > "${OVA}.sha256"
echo "OVA ready: ${OVA} ($(du -h "${OVA}" | cut -f1))"
echo "The build VM '${VM_NAME}' is still in vCenter and holds the build IP -- delete it before deploying."
