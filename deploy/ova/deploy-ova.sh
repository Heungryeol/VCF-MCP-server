#!/usr/bin/env bash
# =============================================================================
# deploy-ova.sh -- [bastion] deploy the brcm-mcp OVA to vCenter with ovftool,
# then wait until the MCP endpoint answers. Adapted from an earlier appliance's deploy-ova.sh.
#
#   cp deploy/ova/deploy.env.example deploy/ova/deploy.env && vi deploy/ova/deploy.env
#   ./deploy/ova/deploy-ova.sh                 # newest dist/brcm-mcp-*.ova
#   OVA=dist/brcm-mcp-0.1.0-abc123.ova ./deploy/ova/deploy-ova.sh
# =============================================================================
set -euo pipefail
# set -e ends a script without a word, and a read at the end of its input does too: say where. The command itself is not
# printed, it may hold a password.
rc=0
trap 'rc=$?; echo "[FAIL] $(basename "$0") stopped at line ${LINENO} (exit ${rc}) -- an answer was missing, or the message is above" >&2' ERR
cd "$(dirname "$0")/../.."

CONF="${1:-deploy/ova/deploy.env}"
[[ -f "${CONF}" ]] || { echo "${CONF} missing -- copy deploy/ova/deploy.env.example and fill it in."; exit 1; }
# shellcheck disable=SC1090
source "${CONF}"

OVA="${OVA:-$(ls -t dist/brcm-mcp-*.ova 2>/dev/null | head -1 || true)}"
: "${VC_SERVER:?}" "${VC_USER:?}" "${DATACENTER:?}" "${CLUSTER:?}" "${DATASTORE:?}" "${NETWORK:?}"
: "${VM_NAME:?}" "${FQDN:?}"

log()  { echo -e "\033[1;34m[INFO]\033[0m $*"; }
ok()   { echo -e "\033[1;32m[ OK ]\033[0m $*"; }
warn() { echo -e "\033[1;33m[WARN]\033[0m $*"; }
die()  { echo -e "\033[1;31m[FAIL]\033[0m $*"; exit 1; }

command -v ovftool >/dev/null || die "ovftool is required"
[[ -n "${OVA}" && -f "${OVA}" ]] || die "no OVA in dist/ -- run ./deploy/ova/build-ova.sh first"
if [[ -f "${OVA}.sha256" ]]; then
  log "checking ${OVA} ($(du -h "${OVA}" | cut -f1))"
  [[ "$(awk '{print $1}' "${OVA}.sha256")" == "$(sha256sum "${OVA}" | awk '{print $1}')" ]] \
    && ok "checksum matches" || die "checksum mismatch (${OVA}.sha256)"
fi

# ---------- pre-checks ----------
if [[ -n "${IP:-}" ]] && ping -c 2 -W 1 "${IP}" >/dev/null 2>&1; then
  die "${IP} already answers (the build VM is still there, or another machine has it)."
fi
if command -v getent >/dev/null; then
  r="$(getent hosts "${FQDN}" 2>/dev/null | awk '{print $1}' | head -1 || true)"
  if [[ -z "$r" ]]; then warn "${FQDN} is not in DNS; add an A record for ${IP:-?} after deploying"
  elif [[ -n "${IP:-}" && "$r" != "${IP}" ]]; then warn "DNS ${FQDN} -> ${r} (differs from IP ${IP})"
  else ok "DNS ${FQDN} -> ${r}"; fi
fi

# ---------- passwords ----------
ask() {  # ask VAR "prompt" min_len
  local __v="$1" p1 p2
  if [[ -n "${!__v:-}" ]]; then return; fi
  while true; do
    read -rsp "$2: " p1 || die "no answer for $2"; echo
    [[ ${#p1} -ge $3 ]] || { echo "  at least $3 characters"; continue; }
    [[ $3 -eq 0 && -z $p1 ]] && break
    read -rsp "  again: " p2 || die "no answer for $2"; echo
    [[ "$p1" == "$p2" ]] && break || echo "  they differ"
  done
  printf -v "$__v" '%s' "$p1"
}
if [[ -z "${VC_PASSWORD:-}" ]]; then read -rsp "vCenter password for the deployment (${VC_USER}): " VC_PASSWORD; echo; fi
ask ROOT_PASSWORD "VM root password" 8
[[ -n "${PRODUCT_VC_HOST:-}"  ]] && ask PRODUCT_VC_PASSWORD  "vCenter ${PRODUCT_VC_HOST} password (${PRODUCT_VC_USER:-})" 1
[[ -n "${PRODUCT_NSX_HOST:-}" ]] && ask PRODUCT_NSX_PASSWORD "NSX ${PRODUCT_NSX_HOST} password (${PRODUCT_NSX_USER:-})" 1
[[ -n "${PRODUCT_OPS_HOST:-}" ]] && ask PRODUCT_OPS_PASSWORD "Operations ${PRODUCT_OPS_HOST} password (${PRODUCT_OPS_USER:-})" 1

# ---------- the products' accounts, before a VM is made with them ----------
# First boot only writes them down: a wrong NSX password came up as "endpoint answers" and showed at the first question
# (12-29). One attempt each -- NSX locks an account after a few. Not reached from here is only said.
if [[ -n "${PRODUCT_VC_HOST:-}${PRODUCT_NSX_HOST:-}${PRODUCT_OPS_HOST:-}" && "${SKIP_LOGIN_CHECK:-0}" != 1 ]]; then
  log "checking the product accounts (certificates are not verified here)"
  rc=0
  VC_H="${PRODUCT_VC_HOST:-}" VC_U="${PRODUCT_VC_USER:-}" VC_P="${PRODUCT_VC_PASSWORD:-}" \
  NSX_H="${PRODUCT_NSX_HOST:-}" NSX_U="${PRODUCT_NSX_USER:-}" NSX_P="${PRODUCT_NSX_PASSWORD:-}" \
  OPS_H="${PRODUCT_OPS_HOST:-}" OPS_U="${PRODUCT_OPS_USER:-}" OPS_P="${PRODUCT_OPS_PASSWORD:-}" \
    python3 deploy/ova/check_logins.py || rc=$?
  if (( rc == 3 )); then
    [[ "${YES:-0}" == 1 ]] && die "a product refused its account (above) -- nothing deployed. SKIP_LOGIN_CHECK=1 deploys anyway"
    read -rp "Deploy with that account anyway? [y/N] " a
    [[ "${a,,}" == y ]] || die "nothing deployed -- check the password (or whether the account is locked) and run this again"
  fi
fi

urlenc() { python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$1"; }
TARGET="vi://$(urlenc "${VC_USER}"):$(urlenc "${VC_PASSWORD}")@${VC_SERVER}/${DATACENTER}/host/${CLUSTER}/"
[[ -n "${RESOURCE_POOL:-}" ]] && TARGET="${TARGET}Resources/${RESOURCE_POOL}/"
SHOW_TARGET="vi://${VC_USER}@${VC_SERVER}/${DATACENTER}/host/${CLUSTER}/${RESOURCE_POOL:+Resources/${RESOURCE_POOL}/}"

# ---------- vCenter login, datacenter, cluster ----------
CRED="$(urlenc "${VC_USER}"):$(urlenc "${VC_PASSWORD}")"
probe() { ovftool --noSSLVerify "vi://${CRED}@${VC_SERVER}/$1" </dev/null 2>&1 || true; }
completions() { awk '/Possible completions/{f=1; sub(/.*are:/,"")} f' | tr -s ' \t' '\n' | sed 's#/$##' | grep -v '^$' || true; }
log "checking ${DATACENTER} / ${CLUSTER}"
out="$(probe "${DATACENTER}/host/")"
grep -qiE 'login|password|aborted|incorrect user' <<<"${out}" && die "vCenter login failed (${VC_USER})"
grep -q 'Locator does not refer' <<<"${out}" && die "no datacenter '${DATACENTER}'. Found: $(probe "" | completions | paste -sd' ')"
found="$(completions <<<"${out}")"
[[ -n "${found}" ]] || die "${VC_SERVER} listed no cluster in ${DATACENTER}: it did not answer, or ${VC_USER} sees none"
grep -qxF "${CLUSTER}" <<<"${found}" || die "no cluster '${CLUSTER}' in ${DATACENTER}. Found: $(paste -sd' ' <<<"${found}") -> fix CLUSTER in ${CONF}"
ok "cluster ${CLUSTER}"

SRC_NET="$(ovftool --machineOutput "${OVA}" 2>/dev/null | awk '/<NetworkSection>/,/<\/NetworkSection>/' \
           | sed -n 's/.*<Name>\(.*\)<\/Name>.*/\1/p' | sed -n 1p || true)"
# OVF Tool 9.x answers --machineOutput without the NetworkSection. Read to the end: an awk that exits at the first name
# breaks ovftool's pipe, and under pipefail the script ended here without a word (v1.1 with OVF Tool 9.1.2, 12-29).
[[ -n "${SRC_NET}" ]] || SRC_NET="$(ovftool "${OVA}" 2>/dev/null \
  | awk '/^Networks:/{f=1;next} f&&/^ *Name:/{sub(/^ *Name: */,""); sub(/ *$/,""); print; f=0}' || true)"
[[ -n "${SRC_NET}" ]] || die "cannot read the network name inside ${OVA} (ovftool ${OVA})"

b() { [[ "${1,,}" == true || "${1,,}" == yes || "$1" == 1 ]] && echo True || echo False; }
PROPS=(
  "--prop:guestinfo.hostname=${FQDN}"
  "--prop:guestinfo.ipaddress=${IP:-}"
  "--prop:guestinfo.netprefix=${PREFIX:-24}"
  "--prop:guestinfo.gateway=${GATEWAY:-}"
  "--prop:guestinfo.dns=${DNS:-}"
  "--prop:guestinfo.domain=${DOMAIN:-}"
  "--prop:guestinfo.ntp=${NTP:-}"
  "--prop:guestinfo.root_password=${ROOT_PASSWORD}"
  "--prop:guestinfo.ssh_enabled=$(b "${SSH_ENABLED:-true}")"
  "--prop:guestinfo.vc_host=${PRODUCT_VC_HOST:-}"
  "--prop:guestinfo.vc_user=${PRODUCT_VC_USER:-}"
  "--prop:guestinfo.vc_password=${PRODUCT_VC_PASSWORD:-}"
  "--prop:guestinfo.nsx_host=${PRODUCT_NSX_HOST:-}"
  "--prop:guestinfo.nsx_user=${PRODUCT_NSX_USER:-}"
  "--prop:guestinfo.nsx_password=${PRODUCT_NSX_PASSWORD:-}"
  "--prop:guestinfo.ops_host=${PRODUCT_OPS_HOST:-}"
  "--prop:guestinfo.ops_user=${PRODUCT_OPS_USER:-}"
  "--prop:guestinfo.ops_password=${PRODUCT_OPS_PASSWORD:-}"
)

log "target  : ${SHOW_TARGET}"
log "VM      : ${VM_NAME}  (${DATASTORE}, network '${SRC_NET}' -> '${NETWORK}')  OVA ${OVA##*/}"
log "address : ${IP:-DHCP}  ${FQDN}  SSH=$(b "${SSH_ENABLED:-true}")"
log "products: vCenter=${PRODUCT_VC_HOST:--}  NSX=${PRODUCT_NSX_HOST:--}  Operations=${PRODUCT_OPS_HOST:--}"
if [[ "${YES:-0}" != 1 ]]; then read -rp "Deploy? [y/N] " a; [[ "${a,,}" == y ]] || exit 0; fi

ovftool \
  --acceptAllEulas --noSSLVerify --allowExtraConfig \
  --name="${VM_NAME}" \
  --datastore="${DATASTORE}" \
  --diskMode=thin \
  --net:"${SRC_NET}=${NETWORK}" \
  ${VM_FOLDER:+--vmFolder="${VM_FOLDER}"} \
  "${PROPS[@]}" \
  --powerOn \
  "${OVA}" "${TARGET}"
ok "deployed and powered on: ${VM_NAME}"

# ---------- wait for the endpoint ----------
HOST="${IP:-${FQDN}}"
WAIT_SECS="${WAIT_SECS:-300}"
port_open() { timeout 3 bash -c "</dev/tcp/${HOST}/$1" 2>/dev/null; }
# With no product there is nothing to serve and /healthz never answers: five minutes went by and a warning came up on a good VM.
if [[ -z "${PRODUCT_VC_HOST:-}${PRODUCT_NSX_HOST:-}${PRODUCT_OPS_HOST:-}" ]]; then
  log "no product was given: the MCP service starts when one is registered"
  if [[ "$(b "${SSH_ENABLED:-true}")" == True ]]; then
    log "waiting for SSH (up to ${WAIT_SECS}s): ${HOST}"
    for _ in $(seq 1 $(( WAIT_SECS / 5 ))); do
      if port_open 22; then ok "SSH answers"; break; fi
      sleep 5
    done
    port_open 22 || { warn "SSH (22) does not answer at ${HOST}: open the VM console in vCenter, then: ip -4 addr; journalctl -u brcm-firstboot --no-pager | tail -30"; exit 1; }
  fi
  if [[ "$(b "${SSH_ENABLED:-true}")" == True ]]; then echo "  Next: ssh -t root@${HOST} brcm-setup infra add"
  else echo "  Next: SSH is off -- log in as root on the VM console in vCenter and run: brcm-setup infra add"; fi
  exit 0
fi
log "waiting for first boot and the gateway (up to ${WAIT_SECS}s): http://${HOST}:8080/healthz"
for _ in $(seq 1 $(( WAIT_SECS / 5 ))); do
  if grep -q '"ok"' < <(curl -s --noproxy '*' --max-time 3 "http://${HOST}:8080/healthz" 2>/dev/null); then
    ok "endpoint answers"
    cat <<EOF

  MCP endpoint : http://${HOST}:8080/mcp
  Token        : ssh root@${HOST} brcm-setup token
  Accounts     : ssh root@${HOST} brcm-setup check   -> every product should say "ok, logged in"
  Private repo : ssh root@${HOST} brcm-setup deploy-key   -> only when updates come from a private repository
  Status       : ssh root@${HOST} brcm-setup status
EOF
    exit 0
  fi
  sleep 5
done
# Say which half failed. Photon drops ping unless the image allows it, so
# probe the ports instead: SSH answering means network and first boot worked.
if port_open 22; then
  warn "no MCP answer in ${WAIT_SECS}s, but SSH (22) answers: the network is up, the service is not."
  warn "  ssh root@${HOST} brcm-setup status        # then: journalctl -u brcm-mcp -n 80"
elif port_open 8080; then
  warn "TCP/8080 is open but /healthz did not answer in time -- it may still be starting: curl http://${HOST}:8080/healthz"
else
  warn "neither SSH (22) nor MCP (8080) answers at ${HOST} after ${WAIT_SECS}s."
  warn "  Open the VM console in vCenter: is it at a login prompt? Then as root:"
  warn "  ip -4 addr; journalctl -u brcm-firstboot --no-pager | tail -30"
fi
exit 1
