#!/usr/bin/env bash
# =============================================================================
# cleanup.sh -- last Packer step before export. Removes everything that must
# be unique per deployed VM; brcm-firstboot recreates it from the vApp
# properties on the first boot.
# =============================================================================
set -euxo pipefail

systemctl stop brcm-mcp 2>/dev/null || true

# Per-VM secrets: the env file (holds MCP_API_TOKEN) and the GitHub deploy
# key. Baked into the OVA, every VM would share them.
rm -f /etc/brcm-mcp/brcm-mcp.env /etc/brcm-mcp/.firstboot-done
rm -f /root/.ssh/brcm-mcp /root/.ssh/brcm-mcp.pub
rm -rf /var/lib/brcm-mcp/* /var/lib/brcm-mcp-deploy
rm -f /tmp/brcm-test-*.log

# Build-time static IP -> DHCP default; first boot writes the deployed IP.
find /etc/systemd/network -maxdepth 1 -name '*.network' -delete
printf '[Match]\nName=e*\n\n[Network]\nDHCP=yes\nIPv6AcceptRA=no\n' > /etc/systemd/network/99-dhcp-en.network
chmod 0644 /etc/systemd/network/99-dhcp-en.network
sed -i '/brcm-mcp/d' /etc/hosts

# Machine identity (clones must not share it)
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id
rm -f /etc/ssh/ssh_host_*      # Photon regenerates them on boot (sshd-keygen)

# Close the build password; first boot sets root from the vApp property.
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
passwd -l root

tdnf clean all || true
journalctl --rotate && journalctl --vacuum-time=1s || true
find /var/log -type f -name '*.log' -exec truncate -s 0 {} + || true
rm -rf /tmp/* /var/tmp/* /root/.bash_history /root/.cache
unset HISTFILE

# Zero free space so the thin disk compresses (smaller OVA)
dd if=/dev/zero of=/zero.fill bs=1M status=none || true
rm -f /zero.fill
sync
