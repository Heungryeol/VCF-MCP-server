#!/usr/bin/env bash
# =============================================================================
# make-kit.sh -- [connected brcm-mcp VM, e.g. the test VM] pack everything an
# air-gapped brcm-mcp VM needs to update: the git history and the Python wheels.
#
#   /opt/brcm-mcp/deploy/airgap/make-kit.sh     # -> /root/brcm-mcp-airgap-<date>-<sha>.tar
#
# Run it on a VM that already runs the code you want to ship (update.sh
# there first): the wheelhouse is taken from that VM's working venv, so it
# is exactly the set of packages that passed the tests -- same OS, same
# Python, same CPU as the air-gapped VM, which matters for compiled wheels.
# =============================================================================
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../photon/lib.sh"
require_root
[[ -x "$VENV/bin/pip" ]] || die "no venv at $VENV -- run this on an installed brcm-mcp VM"

SHA=$(git -C "$APP_DIR" rev-parse --short HEAD)
NAME="brcm-mcp-airgap-$(date +%Y%m%d)-$SHA"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/$NAME/wheels"

say "Git history (every branch and tag on GitHub)"
# A mirror has every branch as refs/heads/*, which is what update.sh looks
# for after 'git fetch' from the bundle. The VM's own clone only has the
# branch it is on.
git clone -q --mirror "$(git -C "$APP_DIR" remote get-url origin)" "$WORK/mirror.git"
git -C "$WORK/mirror.git" bundle create "$WORK/$NAME/brcm-mcp.bundle" --all 2>/dev/null
git bundle list-heads "$WORK/$NAME/brcm-mcp.bundle" | sed 's/^/      /' | head -20

say "Python wheels (from this VM's tested venv)"
"$VENV/bin/pip" freeze --exclude-editable > "$WORK/$NAME/requirements.txt"
# pip/setuptools/wheel: pip_install upgrades pip, and an editable install
# builds in an isolated environment that needs setuptools and wheel.
"$VENV/bin/pip" download -q --only-binary=:all: -d "$WORK/$NAME/wheels" \
    -r "$WORK/$NAME/requirements.txt" pip 'setuptools>=68' wheel
echo "    $(ls "$WORK/$NAME/wheels" | wc -l) wheels"

# The apply script and its library travel with the kit, so a VM whose code
# predates air-gap kits can still apply one.
install -m 0755 "$APP_DIR/deploy/airgap/apply-kit.sh" "$WORK/$NAME/apply-kit.sh"
install -m 0644 "$APP_DIR/deploy/photon/lib.sh" "$WORK/$NAME/lib.sh"

git -C "$APP_DIR" log -1 --format='built from: %H (%s)' > "$WORK/$NAME/KIT-INFO"
date '+made: %F %T' >> "$WORK/$NAME/KIT-INFO"
( cd "$WORK/$NAME" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )

OUT="/root/$NAME.tar"
tar -C "$WORK" -cf "$OUT" "$NAME"
sha256sum "$OUT" > "$OUT.sha256"
say "Kit ready: $OUT ($(du -h "$OUT" | cut -f1))"
cat <<EOF
    Carry ${NAME}.tar and ${NAME}.tar.sha256 to the air-gapped VM's /root, then there:
      cd /root && sha256sum -c ${NAME}.tar.sha256
      install -d /opt/brcm-mcp-data/airgap && tar -C /opt/brcm-mcp-data/airgap -xf ${NAME}.tar
      /opt/brcm-mcp-data/airgap/${NAME}/apply-kit.sh [branch]
EOF
