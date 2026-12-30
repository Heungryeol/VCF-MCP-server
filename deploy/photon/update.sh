#!/usr/bin/env bash
# Deploy a branch or commit from GitHub onto this VM -- the everyday command.
#
#   ./deploy/photon/update.sh                  # latest main
#   ./deploy/photon/update.sh feature/logs     # try a branch (no copy of the repo needed)
#   ./deploy/photon/update.sh --rollback       # back to the previous good deploy
#   ./deploy/photon/update.sh main --skip-tests
#
# What it does, in order, and where it stops:
#   1. refuses if someone edited files here by hand (commit them or stash them)
#   2. fetches and checks out the target            -> nothing restarted yet
#   3. reinstalls dependencies, checks fastmcp 2.x  -> on failure: back to the old commit
#   4. runs the offline tests (~20 s)               -> on failure: back to the old commit
#   5. restarts, waits for /healthz, opens an MCP session -> on failure: back to the old commit, restarted
# Every deploy is one line in /var/lib/brcm-mcp-deploy/history.log.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_root

TARGET=main
SKIP_TESTS=0
ROLLBACK=0
for arg in "$@"; do
  case "$arg" in
    --skip-tests) SKIP_TESTS=1 ;;
    --rollback)   ROLLBACK=1 ;;
    -h|--help)    sed -n '2,17p' "$0"; exit 0 ;;
    -*)           die "unknown option $arg" ;;
    *)            TARGET=$arg ;;
  esac
done

cd "$APP_DIR"
git config --global --add safe.directory "$APP_DIR" 2>/dev/null || true

# Hand edits on the server would be thrown away by the checkout below, and
# they are invisible to everyone else. Make them a commit on a branch instead.
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  git status --short --untracked-files=no
  die "uncommitted changes in $APP_DIR (above). Commit and push them on a branch,
       or 'git stash', then run this again."
fi

PREV=$(git rev-parse HEAD)
PREV_REF=$(git rev-parse --abbrev-ref HEAD)
# Set when an older update.sh handed over to this one after its checkout:
# keep the commit to restore and the target it already chose.
if [[ -n ${BRCM_UPDATE_PREV:-} ]]; then
  PREV=$BRCM_UPDATE_PREV PREV_REF=$BRCM_UPDATE_PREV_REF TARGET=$BRCM_UPDATE_TARGET ROLLBACK=0
fi

if (( ROLLBACK )); then
  [[ -r "$DEPLOY_LOG" ]] || die "no deploy history yet"
  # The newest 'ok' line that is not the commit running now.
  TARGET=$(awk -v cur="$(git rev-parse --short HEAD)" '$5=="ok" && $3!=cur {c=$3} END{print c}' "$DEPLOY_LOG")
  [[ -n "$TARGET" ]] || die "no earlier successful deploy in $DEPLOY_LOG"
  say "Rolling back to $TARGET"
fi

say "Fetching from GitHub"
git fetch --prune --quiet origin

# lib.sh was read before the checkout, so its install and test steps belong to
# the commit that was running. A branch that adds a product (vsan_mcp,
# 2026-10-15) was then installed without it and failed its own tests. Read
# the checked-out commit's lib.sh before using any of its steps.
reload_lib() {
  # shellcheck source=lib.sh
  source "$APP_DIR/deploy/photon/lib.sh"
}

# Whatever fails on the way back, the service must still be restarted: a VM
# left stopped (or running the code that just failed) is worse than one
# restarted on a partly restored install. So every step only warns, and the
# lib.sh steps run in subshells, where their die ends the subshell, not this
# script (review 2026-10-16: ensure_fts5's die skipped the restart).
restore() {  # put the previous commit back and restart it
  warn "restoring $PREV_REF ($(git rev-parse --short "$PREV" || echo "$PREV"))"
  if [[ $PREV_REF == HEAD ]]; then
    git checkout --quiet "$PREV" || warn "git checkout $PREV failed"
  else
    { git checkout --quiet "$PREV_REF" && git reset --quiet --hard "$PREV"; } \
      || warn "git checkout $PREV_REF / reset to $PREV failed"
  fi
  reload_lib || warn "lib.sh of the previous version did not load"
  (pip_install) || warn "dependencies of the previous version did not install -- restarting anyway"
  # Also after a failed install: under umask 077 (a hardened SSH login, the lab probe) the checkouts above
  # wrote every changed file for root only, and the service then died on "Permission denied" until someone
  # logged in -- with a venv that still worked (158, 2026-12-29).
  (fix_permissions) || warn "permissions of the previous version were not fixed"
  (sync_kb) || warn "documents of the previous version did not install"
  own_state
  systemctl restart "$SERVICE" && wait_healthy && say "previous version is serving again" \
    || warn "the previous version did not come back either -- see: journalctl -u $SERVICE -n 100"
}

# --- target selection (test_lib.TestTargetSelection runs this block) ---
if git show-ref --verify --quiet "refs/remotes/origin/$TARGET"; then
  # A branch: track origin exactly. -B moves a stale local branch to match.
  git checkout --quiet -B "$TARGET" "origin/$TARGET"
elif git show-ref --verify --quiet "refs/heads/$TARGET"; then
  # A branch this VM checked out before but origin no longer has (deleted on merge):
  # checking out the local copy served stale code while reporting success (159,
  # qa/showcase-rehearsal after #65, 10-24). Say so instead of deploying it.
  die "branch '$TARGET' is no longer on origin (deleted after its merge?) -- deploy main or another branch"
else
  # A tag or commit id (what --rollback passes): detached checkout.
  git checkout --quiet "$TARGET" 2>/dev/null || die "'$TARGET' is not a branch, tag or commit on origin"
fi
# --- end target selection ---
# bash keeps reading the update.sh it started with; a checkout that changes
# this script would otherwise run the old steps on the new code. Hand over
# once to the checked-out script (it skips this once BRCM_UPDATE_PREV is set).
# Only to a script that reads BRCM_UPDATE_*: an older one (a --rollback
# target, an older branch) would recount PREV from the new HEAD, so its
# restore and its --rollback search would aim at the wrong commit. Those
# keep running here with the checked-out lib.sh, as before the hand-over.
# A new update.sh that does not even parse would die before its own restore
# (review 2026-10-15): check it first and keep going here if it fails.
if [[ -z ${BRCM_UPDATE_PREV:-} ]] && ! git diff --quiet "$PREV" HEAD -- deploy/photon/update.sh \
   && grep -q 'BRCM_UPDATE_PREV' "$APP_DIR/deploy/photon/update.sh" \
   && bash -n "$APP_DIR/deploy/photon/update.sh"; then
  say "update.sh changed in this commit -- continuing with the new one"
  BRCM_UPDATE_PREV=$PREV BRCM_UPDATE_PREV_REF=$PREV_REF BRCM_UPDATE_TARGET=$TARGET \
    exec "$APP_DIR/deploy/photon/update.sh" "$@"
fi
# Under set -e a lib.sh that fails while loading would exit here, before
# restore, leaving the new commit checked out (review 2026-10-15).
# Try it in a separate bash with errexit first: inside "if ! ( ... )" bash
# turns set -e off, so a failing line in the middle went unnoticed (review
# 2026-10-15). Then source it here for real.
if ! bash -euo pipefail -c 'source "$1"' _ "$APP_DIR/deploy/photon/lib.sh"; then
  log_deploy "failed-install"; restore; exit 1
fi
reload_lib
NEW=$(git rev-parse --short HEAD)
say "Checked out $(git rev-parse --abbrev-ref HEAD) @ $NEW  (was $(git rev-parse --short "$PREV"))"
# Display only: with more than 20 commits head closes the pipe, git dies of
# SIGPIPE and, under pipefail, set -e ended the deploy right after the
# checkout -- nothing installed, tested or restarted (lab, 2026-10-15).
{ git --no-pager log --oneline "$PREV..HEAD" 2>/dev/null | head -20 | sed 's/^/      /'; } || true

say "Dependencies"
# A subshell: check_venv (and anything else in lib.sh) dies on a bad venv, and
# a die here would end the script on the new commit without restore. The
# functions return non-zero themselves, since "if !" turns set -e off.
if ! (pip_install && check_venv); then
  log_deploy "failed-install"; restore; exit 1
fi
# ensure_traversable dies on a clone the service user cannot reach; that too
# must end in restore, not in an exit on the new commit.
if ! (fix_permissions); then
  log_deploy "failed-install"; restore; exit 1
fi
# Settings added after this VM's env file was written. Only a key that is not
# in the file at all (not even commented out) is appended; nothing is changed.
if [[ -f $ENV_FILE ]] && ! grep -qE '^#?LOGS_HOST=' "$ENV_FILE"; then
  echo "LOGS_HOST=auto" >> "$ENV_FILE"
  say "Added LOGS_HOST=auto to $ENV_FILE (VCF Operations for Logs; empty it to turn logs_* off)"
fi
# vcenter_query's vSAN pre-check (on with VC_HOST) leaves a task in vCenter; show
# the switch to an operator who never saw it (commented out: behaviour unchanged).
if [[ -f $ENV_FILE ]] && ! grep -qE '^#?VSAN_ALLOW_PRECHECK=' "$ENV_FILE"; then
  printf '%s\n' "" "# vSAN (vcenter_query): the maintenance-mode pre-check runs vCenter's Data Migration" \
    "# Pre-check (a task in vCenter, nothing changed). false = read stored results only." \
    "#VSAN_ALLOW_PRECHECK=true" >> "$ENV_FILE"
  say "Added a commented VSAN_ALLOW_PRECHECK line to $ENV_FILE (vSAN pre-check switch)"
fi

say "Documents (kb/)"
# sync_kb dies on a bundle that does not match its hash; run it in a subshell
# so that ends in the same restore as a failed install, not half-deployed.
if ! (sync_kb); then
  log_deploy "failed-kb"; restore; exit 1
fi

if (( SKIP_TESTS )); then
  warn "tests skipped"
else
  say "Offline tests"
  if ! run_tests; then
    log_deploy "failed-tests"; restore; exit 1
  fi
  echo "    all passed"
fi

say "Restarting $SERVICE"
# The offline tests and any brcm-setup run since the last deploy ran as root (G-46).
own_state
systemctl restart "$SERVICE"
# /healthz answers before the token check and the MCP app, so also open an
# MCP session the way Private AI Services does.
# --- health (test_lib.TestNoProductYet runs this block) ---
if wait_healthy && "$VENV/bin/python" "$APP_DIR/deploy/photon/selftest.py" --env "$ENV_FILE"; then
  log_deploy ok
  say "Serving $NEW -- products: $(loaded_products || echo '?')"
# A VM deployed with the product fields blank: its gateway exits 2 with nothing to serve, and every update of it went back
# to the old version (1.1.1 on a new VM, 12-30). Decided after the start, so a gateway that does come up is never passed over.
elif no_product && [[ $(systemctl show -p ExecMainStatus --value "$SERVICE" 2>/dev/null) == 2 ]]; then
  log_deploy ok
  say "Updated to $NEW. No product is registered yet, so the service has nothing to serve -- register one: brcm-setup infra add"
else
  journalctl -u "$SERVICE" -n 40 --no-pager -o cat || true
  log_deploy "failed-health"
  restore
  exit 1
fi
