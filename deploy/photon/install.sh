#!/usr/bin/env bash
# First-time install of brcm-mcp on VMware Photon OS 5.0, as a systemd service.
#
#   git clone https://github.com/Heungryeol/VCF-MCP-server.git /opt/brcm-mcp
#   cd /opt/brcm-mcp && ./deploy/photon/install.sh
#
# Run as root (Photon minimal has no sudo). Safe to run again: it never
# overwrites the env file, the specs or the documents.
# After this, new code goes out with ./deploy/photon/update.sh, not this.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_root

if [[ -r /etc/os-release ]]; then
  . /etc/os-release
  [[ "${ID:-}" == "photon" ]] || warn "this host reports ID=${ID:-unknown}, not photon"
  say "Photon OS ${VERSION_ID:-unknown}, clone at $APP_DIR"
fi
git -C "$APP_DIR" rev-parse --git-dir >/dev/null 2>&1 \
  || die "$APP_DIR is not a git clone -- clone the repository and run this from it"

say "Packages (tdnf)"
tdnf install -y --refresh python3 python3-pip python3-devel git tar curl sudo iptables >/dev/null

say "Service account $SERVICE_USER"
getent group  "$SERVICE_USER" >/dev/null || groupadd --system "$SERVICE_USER"
getent passwd "$SERVICE_USER" >/dev/null || \
  useradd --system --gid "$SERVICE_USER" --home-dir /var/lib/brcm-mcp \
          --shell /sbin/nologin "$SERVICE_USER"

say "Python venv $VENV (editable install from the clone)"
pip_install
check_venv
fix_permissions

say "Data directories under $DATA_DIR (outside git)"
install -d -m 0750 -o root -g "$SERVICE_USER" "$DATA_DIR" "$SPEC_ROOT" "$KB_ROOT"
for d in vcenter nsx ops; do install -d -m 0750 -o root -g "$SERVICE_USER" "$SPEC_ROOT/$d"; done
for d in vcenter nsx;     do install -d -m 0750 -o root -g "$SERVICE_USER" "$KB_ROOT/$d"; done

seed_specs() {  # seed_specs DIR FILE... -- only into an EMPTY directory
  local dir=$1; shift
  if compgen -G "$dir/*" >/dev/null; then
    echo "    $dir already has specs -- leaving them alone"
  else
    cp "$@" "$dir/" && echo "    seeded $dir from the repository"
  fi
}
# Real specs that ship in the repository. The NSX ones are from the
# developers' lab (9.1.1); fetch from your own manager if the version differs
# -- a spec from another release answers 404 with no reason given.
# The synthetic mini-*.yaml test specs are never copied: next to real specs
# their paths shadow the real ones and every query runs against the toy.
seed_specs "$SPEC_ROOT/ops" "$APP_DIR/servers/vcf-ops-mcp/specs/vcf-ops.json"
seed_specs "$SPEC_ROOT/nsx" "$APP_DIR/servers/nsx-mcp/specs/nsx_api.json" \
                            "$APP_DIR/servers/nsx-mcp/specs/nsx_policy_api.json"
# The vSphere specs are not in the repository (they follow the vCenter
# release). Fetch the public set when online; offline, leave a clear note.
if ! compgen -G "$SPEC_ROOT/vcenter/*" >/dev/null; then
  tmp_specs=$(mktemp -d)
  if timeout 300 git clone -q --depth 1 https://github.com/vmware/vcf-api-specs "$tmp_specs/s" 2>/dev/null \
     && cp "$tmp_specs"/s/specifications/vsphere/openapi/automation/*.yaml "$SPEC_ROOT/vcenter/" 2>/dev/null; then
    echo "    fetched $(find "$SPEC_ROOT/vcenter" -name '*.yaml' | wc -l) vSphere spec files from github.com/vmware/vcf-api-specs"
  else
    warn "$SPEC_ROOT/vcenter is empty (no internet?) -- vCenter tools stay off until
             the vSphere OpenAPI specs are copied there (step 2 at the end)"
  fi
  rm -rf "$tmp_specs"
fi
chown -R root:"$SERVICE_USER" "$DATA_DIR"; chmod -R g+rX,o-rwx "$DATA_DIR"

say "Env file $ENV_FILE"
create_env_file

say "Documents (kb/)"
sync_kb

say "systemd unit"
sed "s|@APP_DIR@|$APP_DIR|g; s|@DATA_DIR@|$DATA_DIR|g; s|@CONF_DIR@|$CONF_DIR|g" \
    "$APP_DIR/deploy/photon/brcm-mcp.service" > /etc/systemd/system/brcm-mcp.service
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1

P=$(port)
say "Firewall: allow TCP/$P"
open_firewall "$P"

say "Spec check (no product is contacted)"
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
# Only products that have specs: an empty directory is reported above, not
# as a traceback here. The check is informational and must never stop the
# install. (No backslashes inside f-string braces: Photon 5 ships Python
# 3.11, which rejects them -- this line broke the first OVA build.)
have=()
for d in vcenter nsx ops; do compgen -G "$SPEC_ROOT/$d/*" >/dev/null && have+=("$d"); done
if (( ${#have[@]} )); then
  BRCM_BACKENDS=$(IFS=,; echo "${have[*]}") "$VENV/bin/brcm-mcp" --check --log-level ERROR 2>/dev/null \
    | "$VENV/bin/python" -c 'import json,sys
for k, v in json.load(sys.stdin).items():
    print("    %s: %s operations" % (k, v["operations"]))' \
    || warn "spec check failed -- run: $VENV/bin/brcm-mcp --env-file $ENV_FILE --check"
fi

IP=$(vm_ip)
cat <<EOF

==> Next steps
  1. vi $ENV_FILE        # VC_/NSX_/OPS_ HOST, USER, PASSWORD (leave a product empty to skip it)
  2. vCenter spec:        git clone --depth 1 https://github.com/vmware/vcf-api-specs /tmp/vcf-api-specs
                          cp /tmp/vcf-api-specs/specifications/vsphere/openapi/automation/*.yaml $SPEC_ROOT/vcenter/
                          (or: DEST=$SPEC_ROOT/vcenter VC_HOST=<vcsa> $APP_DIR/servers/vcenter-mcp/scripts/fetch-spec.sh)
  3. start:               systemctl restart $SERVICE && $APP_DIR/deploy/photon/status.sh
  4. Private AI Services: URL    http://${IP:-<this-vm>}:$P/mcp
                          header Authorization: Apikey <token>
                          token  grep MCP_API_TOKEN $ENV_FILE
  New code later:         $APP_DIR/deploy/photon/update.sh [branch]
EOF
