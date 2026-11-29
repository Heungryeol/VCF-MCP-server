#!/usr/bin/env bash
# =============================================================================
# apply-kit.sh -- [air-gapped brcm-mcp VM] update from a kit made by make-kit.sh.
# A copy of this script travels inside every kit; run that copy:
#
#   sha256sum -c brcm-mcp-airgap-<...>.tar.sha256
#   tar -C /opt/brcm-mcp-data/airgap -xf brcm-mcp-airgap-<...>.tar
#   /opt/brcm-mcp-data/airgap/brcm-mcp-airgap-<...>/apply-kit.sh [branch]
#
# Running the kit's copy (with the kit's lib.sh) is what lets a VM installed
# from an older OVA -- one that has never heard of air-gap kits -- update.
# Nothing new happens after that: the kit becomes "origin" (git fetches from
# a bundle file like from a server), its wheels the only package source, and
# the VM's ordinary update.sh runs: same tests, health check and rollback.
# =============================================================================
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ -f "$KIT/brcm-mcp.bundle" ]] || {
  echo "Run the apply-kit.sh inside an unpacked kit (it sits next to brcm-mcp.bundle)." >&2; exit 1; }
export APP_DIR="${APP_DIR:-/opt/brcm-mcp}"
# shellcheck source=../photon/lib.sh
source "$KIT/lib.sh"
require_root
BRANCH=${1:-main}
git -C "$APP_DIR" rev-parse --git-dir >/dev/null 2>&1 || die "$APP_DIR is not the brcm-mcp clone (set APP_DIR)"

say "Checking the kit"
( cd "$KIT" && sha256sum --quiet -c SHA256SUMS ) || die "files in the kit do not match their checksums -- carry it again"
sed 's/^/    /' "$KIT/KIT-INFO"

# Both settings point at the kit; going back online later is:
#   git -C /opt/brcm-mcp remote set-url origin https://github.com/Heungryeol/VCF-MCP-server.git
#   rm /opt/brcm-mcp-data/wheels
ln -sfn "$KIT/wheels" "$WHEELS"
git -C "$APP_DIR" remote set-url origin "$KIT/brcm-mcp.bundle"
chown -R root:"$SERVICE_USER" "$KIT"; chmod -R g+rX,o-rwx "$KIT"

# The VM's update.sh may predate the wheelhouse support in lib.sh. pip reads
# these variables whatever version of our scripts calls it, so it can never
# reach for PyPI here.
export PIP_NO_INDEX=1 PIP_FIND_LINKS="$KIT/wheels"

say "Running update.sh $BRANCH (from the kit)"
exec "$APP_DIR/deploy/photon/update.sh" "$BRANCH"
