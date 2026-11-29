#!/usr/bin/env bash
# Run install.sh end to end the way the OVA build VM does, on a CI runner.
#
#   sudo ./deploy/photon/ci-install-smoke.sh
#
# Photon-only commands (tdnf, systemctl, iptables) are stubbed and two
# Photon differences are reproduced; everything else is real. Both broke
# the first OVA build inside install.sh while every unit test was green:
#   - python3 is 3.11, which rejects backslashes inside f-string braces
#   - net-tools hostname has no -I and exits 3 (killed install.sh under set -e)
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run as root (sudo)"; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Install from /opt with /opt at 0750 root:root, as on the deployed Photon VM
# (203/EXEC "Permission denied" for the service user there). A checkout
# elsewhere is cloned to /opt first, so the paths match the VM's too.
REPO="$(cd "$HERE/../.." && pwd)"
if [[ $REPO != /opt/* ]]; then
  dest=/opt/brcm-smoke
  rm -rf "$dest"
  git clone -q "$REPO" "$dest"
  cp "$HERE/ci-install-smoke.sh" "$dest/deploy/photon/ci-install-smoke.sh"   # this copy, edits included
  exec "$dest/deploy/photon/ci-install-smoke.sh" "$@"
fi
chmod 0750 /opt
PY=${PY311:-$(command -v python3.11 || true)}   # any Python: the name is historical
[[ -x "$PY" ]] || { echo "python3.11 not found (set PY311)"; exit 1; }

STUBS=$(mktemp -d)
OUT=$(mktemp)
trap 'rm -rf "$STUBS" "$OUT"' EXIT
for c in tdnf systemctl iptables iptables-save; do
  printf '#!/bin/sh\nexit 0\n' > "$STUBS/$c"; chmod +x "$STUBS/$c"
done
# A wrapper, not a symlink: venv records the interpreter it was started as,
# and a link into this temp dir would leave .venv broken once it is removed.
printf '#!/bin/sh\nexec "%s" "$@"\n' "$PY" > "$STUBS/python3"; chmod +x "$STUBS/python3"
REAL_HOSTNAME=$(command -v hostname)
{
  echo '#!/bin/sh'
  echo 'case "$1" in -I|--all-ip-addresses) echo "hostname: invalid option" >&2; exit 3 ;; esac'
  echo "exec $REAL_HOSTNAME \"\$@\""
} > "$STUBS/hostname"
chmod +x "$STUBS/hostname"

# Photon's SQLite lacks FTS5; the runner's has it. Force the Photon path.
PATH="$STUBS:$PATH" BRCM_FORCE_PYSQLITE3=1 "$HERE/install.sh" 2>&1 | tee "$OUT"

# The spec check is informational, so install.sh survives it failing --
# which is how the Python 3.11 error slipped through. Require its output.
grep -Eq '^    ops: [0-9]+ operations$' "$OUT" || { echo "FAIL: spec check printed no Operations count"; exit 1; }
grep -Eq '^    nsx: [0-9]+ operations$' "$OUT" || { echo "FAIL: spec check printed no NSX count"; exit 1; }
"$HERE/../../.venv/bin/python" --version
grep -q '^MCP_API_TOKEN=[0-9a-f]\{64\}$' /etc/brcm-mcp/brcm-mcp.env || { echo "FAIL: env file has no token"; exit 1; }
grep -q 'venv uses pysqlite3' "$OUT" || { echo "FAIL: FTS5 shim was not installed"; exit 1; }
"$HERE/../../.venv/bin/python" -c 'import sqlite3, pysqlite3; assert sqlite3 is pysqlite3' \
  || { echo "FAIL: import sqlite3 does not resolve to pysqlite3"; exit 1; }
# The suites the OVA build runs, on this venv (the third build died here). CI turns them off on a pull request
# (BRCM_SMOKE_TESTS=off) because its test job runs the same suites; a push to main and a run by hand keep them.
if [ "${BRCM_SMOKE_TESTS:-on}" = off ]; then
  echo "offline tests: skipped here (BRCM_SMOKE_TESTS=off -- the test job runs them)"
else
  ( source "$HERE/lib.sh" && run_tests ) || { tail -n 40 /tmp/brcm-test-*.log; echo "FAIL: offline tests"; exit 1; }
fi
# What systemd does: run ExecStart as the service user.
# --env-file reads it like systemd's EnvironmentFile (group-readable by design).
setpriv --reuid=brcm-mcp --regid=brcm-mcp --init-groups \
  env BRCM_BACKENDS=nsx,ops "$HERE/../../.venv/bin/brcm-mcp" --env-file /etc/brcm-mcp/brcm-mcp.env \
      --check --log-level ERROR >/dev/null \
  || { ls -ld /opt "$REPO" "$REPO/.venv/bin/brcm-mcp"; echo "FAIL: the brcm-mcp user cannot run the gateway"; exit 1; }
echo "install smoke test passed"
