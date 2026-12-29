#!/usr/bin/env bash
# =============================================================================
# apply-file.sh -- [brcm-mcp VM] update from one file: a release update file
# (make-update.sh) or an air-gap kit (make-kit.sh). What 'brcm-setup update
# --file' runs:
#
#   brcm-setup update --file /root/brcm-mcp-update-1.1.tar [branch or tag]
#
# 1. checks the file against <file>.sha256 when that file is next to it
# 2. unpacks it under /opt/brcm-mcp-data/airgap/ (refusing paths that leave it)
# 3. runs the apply-kit.sh inside it -- the kit's own copy, with the kit's
#    lib.sh -- which runs the ordinary update.sh: tests, health check, rollback.
# =============================================================================
set -euo pipefail
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../photon/lib.sh"
require_root

FILE=${1:-}
[[ -n $FILE && $FILE != -* ]] || die "usage: brcm-setup update --file <brcm-mcp-update-<version>.tar> [branch or tag]"
shift
[[ -f $FILE ]] || die "no file $FILE"
FILE=$(readlink -f "$FILE")
AIRGAP=$DATA_DIR/airgap

say "Checking $(basename "$FILE")"
if [[ -f "$FILE.sha256" ]]; then
  # Compare this file's own hash with the line's, whatever name the line gives:
  # 'sha256sum -c' would check the file the line names (review P3-2), which after
  # a rename is another file or none.
  want=$(awk 'NR==1{print $1}' "$FILE.sha256")
  have=$(sha256sum "$FILE" | awk '{print $1}')
  [[ -n $want && $want == "$have" ]] \
    || die "$(basename "$FILE") does not match $(basename "$FILE").sha256 -- carry both files again"
  echo "    matches $(basename "$FILE").sha256"
else
  warn "no $(basename "$FILE").sha256 next to the file -- only the checksums inside it are checked"
fi

# One top folder, no absolute paths, no '..': a damaged or foreign tar must not
# write outside the airgap folder (tar strips a leading / but not '..').
LIST=$(tar -tf "$FILE") || die "$(basename "$FILE") is not a tar file"
TOP=$(printf '%s\n' "$LIST" | sed -n '1s#/.*##p')
[[ $TOP =~ ^brcm-mcp-(update|airgap)-[A-Za-z0-9._-]+$ ]] \
  || die "$(basename "$FILE") is not an update file (its top folder is '${TOP:-?}')"
# Here-strings, not pipes: under pipefail, grep -q exiting at the first hit can
# leave printf with SIGPIPE on a long listing, and the 141 made the check pass (SC2337).
if grep -qvE "^$TOP(/|$)" <<<"$LIST" || grep -qE '(^|/)\.\.(/|$)' <<<"$LIST"; then
  die "$(basename "$FILE") has paths outside '$TOP' -- not unpacking it"
fi

install -d -m 0750 "$AIRGAP"
# Unpack beside, then swap: a folder left by an earlier try of the same file is
# replaced so its files cannot mix with this one's, and a failed unpack (disk
# full) leaves the folder that origin may point at in place (review P3-1).
NEW="$AIRGAP/.incoming-$$"
rm -rf "$NEW"; mkdir -m 0750 "$NEW"
tar -C "$NEW" --no-same-owner -xf "$FILE" || { rm -rf "$NEW"; die "could not unpack $(basename "$FILE") (disk space?)"; }
rm -rf "${AIRGAP:?}/$TOP"
mv "$NEW/$TOP" "$AIRGAP/$TOP"
rmdir "$NEW"
[[ -x "$AIRGAP/$TOP/apply-kit.sh" ]] || die "$(basename "$FILE") has no apply-kit.sh"
[[ -s "$AIRGAP/$TOP/KIT-INFO" ]] && sed 's/^/    /' "$AIRGAP/$TOP/KIT-INFO"

exec "$AIRGAP/$TOP/apply-kit.sh" "$@"
