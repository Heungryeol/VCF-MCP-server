#!/usr/bin/env bash
# One screen: what is running, from which commit, which products, how to reach it.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

P=$(port)
IP=$(vm_ip)
echo "service   : $(systemctl is-active "$SERVICE" 2>/dev/null)  (systemctl status $SERVICE)"
echo "code      : $(git -C "$APP_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null) @ $(git -C "$APP_DIR" log -1 --format='%h %s (%cr)' 2>/dev/null)"
echo "products  : $(loaded_products || true)"
if curl -fsS -m 3 "http://127.0.0.1:$P/healthz" >/dev/null 2>&1; then
  echo "health    : ok  http://127.0.0.1:$P/healthz"
else
  echo "health    : NOT ANSWERING -- journalctl -u $SERVICE -n 80"
fi
if [[ -x "$VENV/bin/python" && -r "$ENV_FILE" ]]; then
  echo "mcp       : $("$VENV/bin/python" "$APP_DIR/deploy/photon/selftest.py" --env "$ENV_FILE" --timeout 15 2>&1 | sed 's/^selftest: //')"
fi
echo "endpoint  : http://${IP:-<ip>}:$P$(env_value MCP_PATH || true)"
echo "token     : grep MCP_API_TOKEN $ENV_FILE"
if [[ -r $DEPLOY_LOG ]]; then
  echo "deploys   :"; tail -5 "$DEPLOY_LOG" | sed 's/^/  /'
fi
skipped=$(journalctl -u "$SERVICE" --since "-10 min" --no-pager -o cat 2>/dev/null \
          | grep -E 'brcm_mcp.*(skipped|not loaded|failed to load)' | tail -5)
[[ -n $skipped ]] && { echo "notes     :"; echo "$skipped" | sed 's/^/  /'; }
exit 0
