#!/usr/bin/env bash
# =============================================================================
# apply-kit.sh -- [air-gapped brcm-mcp VM] update from a kit made by make-kit.sh.
# A copy of this script travels inside every kit; run that copy:
#
#   sha256sum -c brcm-mcp-airgap-<...>.tar.sha256
#   tar -C /opt/brcm-mcp-data/airgap -xf brcm-mcp-airgap-<...>.tar
#   /opt/brcm-mcp-data/airgap/brcm-mcp-airgap-<...>/apply-kit.sh [branch]
#
# A release update file (make-update.sh, brcm-mcp-update-<version>.tar) is the
# same kit with KIT-TARGET naming its tag; that tag is what it deploys unless
# a branch is given. From v1.1 on, 'brcm-setup update --file <tar>' does the
# three steps above (apply-file.sh).
#
# Running the kit's copy (with the kit's lib.sh) is what lets a VM installed
# from an older OVA -- one that has never heard of air-gap kits -- update.
# Nothing new happens after that: the kit becomes "origin" (git fetches from
# a bundle file like from a server), its wheels the only package source, and
# the VM's ordinary update.sh runs: same tests, health check and rollback.
# If that update does not succeed, origin and the package source go back.
# =============================================================================
set -euo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ -f "$KIT/brcm-mcp.bundle" ]] || {
  echo "Run the apply-kit.sh inside an unpacked kit (it sits next to brcm-mcp.bundle)." >&2; exit 1; }
export APP_DIR="${APP_DIR:-/opt/brcm-mcp}"
# shellcheck source=../photon/lib.sh
source "$KIT/lib.sh"
require_root
# A release update file names the tag it was made for; a kit from make-kit.sh
# has no KIT-TARGET and deploys main, as before. Options (--skip-tests) go to
# update.sh as they are; the first other word is the branch or tag (review
# P2-2: "--file F --skip-tests" read --skip-tests as the branch and deployed main).
DEFAULT_TARGET=main
[[ -s "$KIT/KIT-TARGET" ]] && DEFAULT_TARGET=$(head -1 "$KIT/KIT-TARGET")
BRANCH="" OPTS=()
for arg in "$@"; do
  case "$arg" in
    # Only --skip-tests: --help or --rollback would exit 0 from update.sh without
    # deploying, after origin had moved and older kits were removed (QA 2, P3).
    --skip-tests) OPTS+=("$arg") ;;
    -*) die "only --skip-tests can go with an update file (got '$arg'); rollback is 'brcm-setup rollback'" ;;
    *)  [[ -z $BRANCH ]] || die "one branch or tag only (got '$BRANCH' and '$arg')"; BRANCH=$arg ;;
  esac
done
BRANCH=${BRANCH:-$DEFAULT_TARGET}
git -C "$APP_DIR" rev-parse --git-dir >/dev/null 2>&1 || die "$APP_DIR is not the brcm-mcp clone (set APP_DIR)"

say "Checking the kit"
( cd "$KIT" && sha256sum --quiet -c SHA256SUMS ) || die "files in the kit do not match their checksums -- carry it again"
sed 's/^/    /' "$KIT/KIT-INFO"

# The wheels are compiled for one Python minor, and the VM's venv is rebuilt on
# the system python3 (lib.sh pip_install). A file made on a build PC still on the
# ISO's Python would fail mid-install offline (review P2-1); stop before changing
# anything. KIT-PYTHON is absent in make-kit.sh kits, made on the VM itself.
if [[ -s "$KIT/KIT-PYTHON" ]]; then
  want=$(head -1 "$KIT/KIT-PYTHON")
  have=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo unknown)
  [[ $want == "$have" ]] || die "this file's packages are for Python $want, this VM has Python $have -- make the file on a build PC with Python $have (docs/MANUAL.md 7.1)"
fi

# Both settings point at the kit for the update. Going back online later is:
#   git -C /opt/brcm-mcp remote set-url origin https://github.com/Heungryeol/VCF-MCP-server.git
#   rm /opt/brcm-mcp-data/wheels
# If the update does not succeed they are put back as they were (review P3-1:
# a refused or rolled-back update left an online VM fetching from the file).
PREV_ORIGIN=$(git -C "$APP_DIR" remote get-url origin 2>/dev/null || true)
PREV_WHEELS=""
if [[ -L $WHEELS ]]; then PREV_WHEELS=$(readlink "$WHEELS"); fi
HAD_WHEELS_DIR=0
if [[ -d $WHEELS && ! -L $WHEELS ]]; then HAD_WHEELS_DIR=1; fi
put_back() {
  [[ -n $PREV_ORIGIN ]] && git -C "$APP_DIR" remote set-url origin "$PREV_ORIGIN"
  if [[ -n $PREV_WHEELS ]]; then ln -sfn "$PREV_WHEELS" "$WHEELS"
  elif (( ! HAD_WHEELS_DIR )); then rm -f "$WHEELS"; fi
  warn "origin and the package source are back as they were (${PREV_ORIGIN:-none})"
}
(( HAD_WHEELS_DIR )) && die "$WHEELS is a folder, not a link to a kit -- move it away first"
ln -sfn "$KIT/wheels" "$WHEELS"
git -C "$APP_DIR" remote set-url origin "$KIT/brcm-mcp.bundle"
chown -R root:"$SERVICE_USER" "$KIT"; chmod -R g+rX,o-rwx "$KIT"

# The VM's update.sh may predate the wheelhouse support in lib.sh. pip reads
# these variables whatever version of our scripts calls it, so it can never
# reach for PyPI here.
export PIP_NO_INDEX=1 PIP_FIND_LINKS="$KIT/wheels"

# update.sh fetches branches; a tag comes along only when git follows it from
# a fetched branch. Fetch the tags outright so a release tag always resolves.
if ! git -C "$APP_DIR" fetch --quiet --force --tags origin; then
  put_back; die "could not read the kit's git bundle"
fi

say "Running update.sh $BRANCH ${OPTS[*]} (from the kit)"
if "$APP_DIR/deploy/photon/update.sh" "$BRANCH" "${OPTS[@]}"; then
  # Older kits are no longer origin or the package source; each holds a full
  # bundle and its wheels. Keep only this one.
  parent=$(dirname "$KIT")
  if [[ $(basename "$parent") == airgap ]]; then
    for old in "$parent"/brcm-mcp-update-* "$parent"/brcm-mcp-airgap-*; do
      if [[ -d $old && $old != "$KIT" ]]; then
        rm -rf "$old" && echo "    removed the older kit $(basename "$old")"
      fi
    done
  fi
  exit 0
else
  rc=$?
  put_back
  exit "$rc"
fi
