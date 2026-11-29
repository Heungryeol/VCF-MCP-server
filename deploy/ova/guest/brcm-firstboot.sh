#!/usr/bin/env bash
# =============================================================================
# brcm-firstboot -- applies the vApp properties entered at OVA deployment, once.
#   hostname, network (static or DHCP), DNS, NTP, root password, SSH,
#   product hosts and accounts, a fresh MCP token, a GitHub deploy key.
# Writes /etc/brcm-mcp/.firstboot-done and never runs again.
# Adapted from an earlier appliance's first-boot script (same OVF-environment parsing).
#
# FB_ROOT prefixes every file path; only the tests set it.
# =============================================================================
set -uo pipefail
R="${FB_ROOT:-}"
APP=/opt/brcm-mcp
# shellcheck source=../../photon/lib.sh
source "${R}${APP}/deploy/photon/lib.sh"
CONF_DIR="${R}${CONF_DIR}"; ENV_FILE="${R}${ENV_FILE}"
STATE="${CONF_DIR}"
log() { echo "[brcm-firstboot] $*"; }

OVF_ENV="$(vmtoolsd --cmd 'info-get guestinfo.ovfEnv' 2>/dev/null || true)"

prop() {  # prop <key> -> OVF property value, XML entities restored
  local v
  v="$(printf '%s' "${OVF_ENV}" | tr '\n' ' ' | grep -o "oe:key=\"$1\" oe:value=\"[^\"]*\"" | head -1 \
      | sed -E 's/.*oe:value="([^"]*)"/\1/')"
  v="${v//&lt;/<}"; v="${v//&gt;/>}"; v="${v//&quot;/\"}"; v="${v//&apos;/\'}"; v="${v//&amp;/\&}"
  printf '%s' "${v}"
}

HOSTNAME_FQDN="$(prop guestinfo.hostname)"
IPADDR="$(prop guestinfo.ipaddress)"
PREFIX="$(prop guestinfo.netprefix)"
GATEWAY="$(prop guestinfo.gateway)"
DNS="$(prop guestinfo.dns)"
DOMAIN="$(prop guestinfo.domain)"
NTP="$(prop guestinfo.ntp)"
ROOT_PW="$(prop guestinfo.root_password)"
SSH_ENABLED="$(prop guestinfo.ssh_enabled)"

[[ -n "${OVF_ENV}" ]] || log "no OVF environment (deployed without vApp options) -- DHCP and defaults"

# ---------- hostname ----------
if [[ -n "${HOSTNAME_FQDN}" ]]; then
  hostnamectl set-hostname "${HOSTNAME_FQDN}"
  sed -i "/# brcm-firstboot$/d" "${R}/etc/hosts"
  echo "${IPADDR:-127.0.1.1} ${HOSTNAME_FQDN} ${HOSTNAME_FQDN%%.*} # brcm-firstboot" >> "${R}/etc/hosts"
  log "hostname: ${HOSTNAME_FQDN}"
fi

# ---------- network (systemd-networkd) ----------
IFACE=""
for n in "${R}"/sys/class/net/eth* "${R}"/sys/class/net/en*; do [[ -e "$n" ]] && { IFACE="${n##*/}"; break; }; done
if [[ -n "${IPADDR}" && -n "${IFACE}" ]]; then
  {
    echo "[Match]"; echo "Name=${IFACE}"; echo
    echo "[Network]"; echo "Address=${IPADDR}/${PREFIX:-24}"
    [[ -n "${GATEWAY}" ]] && echo "Gateway=${GATEWAY}"
    for d in ${DNS//,/ }; do echo "DNS=${d}"; done
    [[ -n "${DOMAIN}" ]] && echo "Domains=${DOMAIN}"
    echo "IPv6AcceptRA=no"
  } > "${R}/etc/systemd/network/10-brcm-static.network"
  chmod 0644 "${R}/etc/systemd/network/10-brcm-static.network"
  log "static IP: ${IPADDR}/${PREFIX:-24} gw=${GATEWAY} dns=${DNS} (${IFACE})"
else
  log "network: DHCP"
fi

# ---------- NTP ----------
if [[ -n "${NTP}" ]]; then
  sed -i '/^#\?NTP=/d' "${R}/etc/systemd/timesyncd.conf"
  sed -i "/^\[Time\]/a NTP=${NTP//,/ }" "${R}/etc/systemd/timesyncd.conf"
  systemctl enable systemd-timesyncd >/dev/null 2>&1 || true
  log "NTP: ${NTP}"
fi

# ---------- root password / SSH ----------
if [[ -n "${ROOT_PW}" ]]; then
  echo "root:${ROOT_PW}" | chpasswd && chage -d "$(date +%Y-%m-%d)" root && log "root password set"
else
  tmp_pw="$(openssl rand -base64 12 | tr -d '/+=')"
  echo "root:${tmp_pw}" | chpasswd && chage -d 0 root
  # stdout goes to journal+console (brcm-firstboot.service), and the journal
  # keeps it on disk for anyone who can read it. Write the password to the
  # console device only. Fall back to stdout only when there is no console to
  # write to: without the password nobody could log in at all.
  banner="$(printf '%s\n' "============================================================" \
    " root temporary password: ${tmp_pw}   (change at first login)" \
    "============================================================")"
  if [[ -z "${R}" ]] && { printf '%s\n' "${banner}" > /dev/console; } 2>/dev/null; then
    log "root temporary password shown on the VM console (not logged)"
  else
    printf '%s\n' "${banner}"
  fi
  unset banner tmp_pw
fi
if [[ "${SSH_ENABLED,,}" == "true" ]]; then
  sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' "${R}/etc/ssh/sshd_config"
  systemctl enable sshd >/dev/null 2>&1
  log "SSH on (root password login)"
else
  sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/' "${R}/etc/ssh/sshd_config"
  systemctl disable sshd >/dev/null 2>&1 || true
  log "SSH off (console only). Turn on with: brcm-setup ssh on"
fi

# ---------- brcm-mcp settings: a fresh token, then the products ----------
create_env_file
# The build's env file was deleted with its token; point the products at the
# documents baked into the image again. (Tests run with FB_ROOT and no image.)
# A subshell: sync_kb dies on a bundle that does not match its hash, and that
# exit ended first boot here -- no product accounts, no deploy key, no
# .firstboot-done. Documents can be installed later (brcm-setup kb).
if [[ -z "${R}" ]]; then
  (sync_kb) || log "WARNING: documents (kb/) did not install -- run: brcm-setup kb"
fi
configured=()
for pair in "vc:VC" "nsx:NSX" "ops:OPS"; do
  p=${pair%%:*}; E=${pair##*:}
  host="$(prop "guestinfo.${p}_host")"
  [[ -n "${host}" ]] || continue
  set_env "${E}_HOST" "${host}"
  set_env "${E}_USER" "$(prop "guestinfo.${p}_user")"
  set_env "${E}_PASSWORD" "$(quote_env "$(prop "guestinfo.${p}_password")")"
  configured+=("${p}")
done
log "products configured: ${configured[*]:-none (edit ${ENV_FILE}, then systemctl restart brcm-mcp)}"

# ---------- GitHub deploy key, unique to this VM ----------
# update.sh fetches over SSH with this key. It is read-only once registered
# in GitHub (Settings -> Deploy keys), and not tied to anyone's account.
KEY="${R}/root/.ssh/brcm-mcp"
if [[ ! -f "${KEY}" ]]; then
  install -d -m 0700 "${R}/root/.ssh"
  if ! ssh-keygen -q -t ed25519 -N "" -C "brcm-mcp@${HOSTNAME_FQDN:-$(hostname)}" -f "${KEY}"; then
    log "WARNING: could not create the GitHub deploy key -- run: ssh-keygen -t ed25519 -N '' -f /root/.ssh/brcm-mcp"
  fi
  grep -q 'IdentityFile ~/.ssh/brcm-mcp' "${R}/root/.ssh/config" 2>/dev/null || \
    printf 'Host github.com\n  IdentityFile ~/.ssh/brcm-mcp\n  IdentitiesOnly yes\n' >> "${R}/root/.ssh/config"
  chmod 0600 "${R}/root/.ssh/config"
  [[ -f "${KEY}" ]] && log "GitHub deploy key created -- show it with: brcm-setup deploy-key"
fi

touch "${STATE}/.firstboot-done"
log "done. MCP endpoint: http://${IPADDR:-<dhcp-ip>}:$(port)/mcp  token: brcm-setup token"
