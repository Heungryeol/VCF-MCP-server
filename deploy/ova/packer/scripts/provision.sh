#!/usr/bin/env bash
# =============================================================================
# provision.sh -- runs inside the Photon OS 5 build VM as root (Packer).
#   OS update, the repository as a git clone at /opt/brcm-mcp, install.sh,
#   first-boot service, brcm-setup, then tests and a real start of the service.
# =============================================================================
set -euxo pipefail

APP=/opt/brcm-mcp
BUNDLE=/tmp/brcm-mcp-src.bundle
GIT_REMOTE="${GIT_REMOTE:-https://github.com/Heungryeol/VCF-MCP-server.git}"

# ---------- OS packages ----------
# install.sh installs python3/git with tdnf, so the repository has to be
# reachable; fail here with a clear message rather than halfway through.
timeout 120 tdnf -q makecache || { echo "Photon package repository unreachable"; exit 1; }
tdnf -y update
tdnf -y install git openssh-clients
systemctl enable vmtoolsd
# What the deployed VM cannot work without (an earlier appliance checked the same way).
# vmtoolsd above all: first boot reads every vApp property through it, so
# without it the VM comes up on DHCP with a random root password.
for c in vmtoolsd iptables sshd ssh-keygen openssl curl git python3 hostnamectl chpasswd; do
  command -v "$c" >/dev/null || { echo "required command missing: $c"; exit 1; }
done

# ---------- kernel hardening (an earlier appliance's set, minus ip_forward: no docker here) ----------
cat > /etc/sysctl.d/90-brcm-mcp.conf <<'EOF'
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.all.send_redirects = 0
net.ipv4.conf.all.rp_filter = 1
net.ipv4.tcp_syncookies = 1
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
fs.protected_hardlinks = 1
fs.protected_symlinks = 1
vm.swappiness = 10
EOF

# ---------- code: a real git clone, not a copy ----------
# The bundle carries the commits the build machine had, so the VM boots on
# exactly what was built. The remote then points at GitHub, where update.sh
# fetches from once the VM's deploy key is registered.
git clone "${BUNDLE}" "${APP}"
git -C "${APP}" remote set-url origin "${GIT_REMOTE}"
rm -f "${BUNDLE}"
install -d -m 0700 /root/.ssh
ssh-keyscan -t ed25519,rsa github.com >> /root/.ssh/known_hosts 2>/dev/null || true

# ---------- the same installer a hand install uses ----------
"${APP}/deploy/photon/install.sh"

# (install.sh fetches the vSphere specs; they are not in the repository.)

# ---------- first boot + admin tool ----------
# Photon minimal has no /usr/local/sbin (an earlier appliance's installer created it too;
# leaving that line out stopped the second OVA build here).
install -d -m 0755 /usr/local/sbin /etc/profile.d
install -m 0750 "${APP}/deploy/ova/guest/brcm-firstboot.sh" /usr/local/sbin/brcm-firstboot
install -m 0644 "${APP}/deploy/ova/guest/brcm-firstboot.service" /etc/systemd/system/brcm-firstboot.service
# A link, not a copy: brcm-setup changes arrive with update.sh like any other code.
ln -sf "${APP}/deploy/ova/guest/brcm-setup" /usr/local/sbin/brcm-setup
echo 'case ":$PATH:" in *:/usr/local/sbin:*) ;; *) PATH="/usr/local/sbin:$PATH" ;; esac' > /etc/profile.d/brcm-mcp.sh
systemctl daemon-reload
systemctl enable brcm-firstboot.service

# ---------- prove the image works offline before it becomes an OVA ----------
bash -c "source ${APP}/deploy/photon/lib.sh && run_tests" || { cat /tmp/brcm-test-*.log | tail -60; exit 1; }

# ---------- and the service itself, under systemd, as a deployed VM runs it ----------
# an earlier appliance ran its app container before exporting; the unit tests above never
# start the unit, so its sandbox, permissions and env file were untested until
# the first deployment. Placeholder hosts make every product load (nothing is
# contacted at start-up); cleanup.sh deletes this env file afterwards.
(
  set -e
  source "${APP}/deploy/photon/lib.sh"
  for E in VC NSX OPS; do
    set_env "${E}_HOST" "${E,,}.build.invalid"
    set_env "${E}_USER" build
    set_env "${E}_PASSWORD" "'build'"
  done
  systemctl start "${SERVICE}"
  if ! wait_healthy || ! "${VENV}/bin/python" "${APP}/deploy/photon/selftest.py" --env "${ENV_FILE}" --min-tools 7; then
    systemctl --no-pager status "${SERVICE}" || true
    journalctl -u "${SERVICE}" -n 80 --no-pager -o cat || true
    exit 1
  fi
  systemctl stop "${SERVICE}"
)
grep -q -- '--dport 8080 -j ACCEPT' /etc/systemd/scripts/ip4save || { echo "TCP/8080 missing from ip4save"; exit 1; }

cat > /etc/issue <<'EOF'
BRCM MCP gateway (Photon OS 5) - \n
  MCP endpoint : http://<this-ip>:8080/mcp
  Admin        : log in as root and run 'brcm-setup' (help: brcm-setup help)

EOF
cp /etc/issue /etc/issue.net
