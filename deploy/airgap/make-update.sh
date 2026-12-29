#!/usr/bin/env bash
# =============================================================================
# make-update.sh -- [the OVA build PC: Photon OS 5, internet] make the update
# file of one release, the file a deployed brcm-mcp VM updates from offline.
#
#   ./deploy/airgap/make-update.sh v1.1          # -> dist/brcm-mcp-update-1.1.tar (+ .sha256)
#   ./deploy/airgap/make-update.sh v1.1 --out /root --skip-tests
#
# Run it in a clone of the repository the VMs were built from (the clone the
# OVA was built in will do). It packs an air-gap kit (see apply-kit.sh) for
# that release tag, so a VM applies it with the same tests, health check and
# rollback as any other update:
#
#   brcm-setup update --file brcm-mcp-update-1.1.tar        # VMs from v1.1 on
#
# Why here and not on a brcm-mcp VM (make-kit.sh): a release is made where the
# OVA is made, and nothing there runs brcm-mcp. The wheels are taken from a
# fresh venv of the tag built with the VM's own installer (lib.sh pip_install)
# on the same OS and Python as the VM, which is what matters for compiled
# wheels (pysqlite3-binary, pydantic-core); the offline tests then run on it.
# =============================================================================
set -euo pipefail

TAG=""
OUT=""
SKIP_TESTS=0
while (( $# )); do
  case "$1" in
    --out)        OUT=${2:?--out needs a folder}; shift 2 ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    -h|--help)    sed -n '2,21p' "$0"; exit 0 ;;
    -*)           echo "ERROR: unknown option $1" >&2; exit 2 ;;
    *)            [[ -z $TAG ]] || { echo "ERROR: one tag only" >&2; exit 2; }; TAG=$1; shift ;;
  esac
done
[[ -n $TAG ]] || { echo "usage: make-update.sh <tag, e.g. v1.1> [--out DIR] [--skip-tests]" >&2; exit 2; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT=${OUT:-$REPO/dist}

# Compiled wheels are built for one OS, Python and CPU. A file made elsewhere
# installs on the build machine and then fails on the VM, offline, mid-update.
# BRCM_KIT_ANY_OS=1 is for this script's own tests.
if [[ -z ${BRCM_KIT_ANY_OS:-} ]]; then
  # shellcheck disable=SC1091
  . /etc/os-release 2>/dev/null || true
  [[ ${ID:-} == photon && ${VERSION_ID:-} == 5.0 && $(uname -m) == x86_64 ]] \
    || { echo "ERROR: run this on Photon OS 5 x86_64, the VM's OS (this is ${PRETTY_NAME:-unknown} $(uname -m))" >&2; exit 1; }
fi

# BRCM_KIT_NO_FETCH=1: this script's own tests, which run offline inside update.sh.
if [[ -z ${BRCM_KIT_NO_FETCH:-} ]]; then
  git -C "$REPO" fetch --quiet --tags origin || echo "    WARNING: could not fetch tags from origin -- using the tags this clone has" >&2
fi
COMMIT=$(git -C "$REPO" rev-parse --verify --quiet "refs/tags/$TAG^{commit}") \
  || { echo "ERROR: no tag '$TAG' in this clone (git tag -l shows the ones there)" >&2; exit 1; }
VERSION=${TAG#v}
NAME="brcm-mcp-update-$VERSION"
WORK=$(mktemp -d)
cleanup() {
  git -C "$REPO" worktree remove --force "$WORK/src" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT
KIT="$WORK/$NAME"
mkdir -p "$KIT/wheels"

echo "==> Git history (every branch and tag on origin, $TAG = ${COMMIT:0:7})"
# The same bundle make-kit.sh makes: update.sh fetches from it like from a
# server, so the VM's clone needs no history in common with it.
git clone -q --mirror "$(git -C "$REPO" remote get-url origin)" "$WORK/mirror.git"
git -C "$WORK/mirror.git" rev-parse --verify --quiet "refs/tags/$TAG" >/dev/null \
  || { echo "ERROR: tag '$TAG' is in this clone but not on origin -- push it first" >&2; exit 1; }
[[ $(git -C "$WORK/mirror.git" rev-parse "refs/tags/$TAG^{commit}") == "$COMMIT" ]] \
  || { echo "ERROR: tag '$TAG' points elsewhere on origin than in this clone" >&2; exit 1; }
# Branches and tags only: a GitHub mirror also holds refs/pull/*, which only
# make the file bigger.
git -C "$WORK/mirror.git" bundle create "$KIT/brcm-mcp.bundle" --branches --tags 2>/dev/null

echo "==> Python wheels (a fresh venv of $TAG, installed the way the VM installs)"
git -C "$REPO" worktree add --quiet --detach "$WORK/src" "$COMMIT"
(
  # The tag's own installer: the package set is the one that release installs.
  export APP_DIR="$WORK/src"
  # shellcheck source=../photon/lib.sh
  source "$APP_DIR/deploy/photon/lib.sh"
  # shellcheck disable=SC2034  # read by pip_install: never install from a wheelhouse here
  WHEELS="$WORK/no-wheelhouse"
  pip_install
  check_venv
  if (( SKIP_TESTS )); then
    warn "offline tests skipped"
  else
    echo "==> Offline tests of $TAG on these packages"
    run_tests || die "the offline tests failed (logs: /tmp/brcm-test-*.log) -- no update file made"
  fi
  # The wheels fit this Python minor only; apply-kit.sh compares it with the VM's.
  "$VENV/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' > "$KIT/KIT-PYTHON"
  "$VENV/bin/pip" freeze --exclude-editable > "$KIT/requirements.txt"
  # pip/setuptools/wheel: pip_install upgrades pip, and an editable install
  # builds in an isolated environment that needs setuptools and wheel.
  "$VENV/bin/pip" download -q --only-binary=:all: -d "$KIT/wheels" \
      -r "$KIT/requirements.txt" pip 'setuptools>=68' wheel
)
echo "    $(find "$KIT/wheels" -name '*.whl' | wc -l) wheels"

# The apply script and its library come from the tag, so a VM whose own
# scripts are older (or predate update files) applies it with the release's.
git -C "$REPO" show "$COMMIT:deploy/airgap/apply-kit.sh" > "$KIT/apply-kit.sh"
git -C "$REPO" show "$COMMIT:deploy/photon/lib.sh" > "$KIT/lib.sh"
chmod 0755 "$KIT/apply-kit.sh"; chmod 0644 "$KIT/lib.sh"
echo "$TAG" > "$KIT/KIT-TARGET"
{
  echo "release: $TAG ($COMMIT)"
  git -C "$REPO" log -1 --format='commit: %s' "$COMMIT"
  echo "python: $(cat "$KIT/KIT-PYTHON")"
  date '+made: %F %T'
} > "$KIT/KIT-INFO"
( cd "$KIT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )

mkdir -p "$OUT"
FILE="$OUT/$NAME.tar"
tar -C "$WORK" -cf "$FILE" "$NAME"
# The checksum line names the file without a folder, so 'sha256sum -c' works
# wherever the two files are carried together.
( cd "$OUT" && sha256sum "$NAME.tar" > "$NAME.tar.sha256" )
echo "==> Update file ready: $FILE ($(du -h "$FILE" | cut -f1))"
cat <<EOF
    Attach $NAME.tar and $NAME.tar.sha256 to the $TAG release. On a VM:
      brcm-setup update --file /root/$NAME.tar
    (VMs installed before update files: see docs/MANUAL.md, chapter 7)
EOF
