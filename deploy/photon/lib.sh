# shellcheck shell=bash disable=SC2034
# Shared by install.sh, update.sh and status.sh. Source it; do not run it.
#
# Layout on the Photon VM. The code runs straight from the git clone (an
# editable install), so "deploy new code" is "check out a commit and restart"
# -- there is no second copy of the source that can drift from the clone.
# Everything that is NOT code (secrets, specs, documents, state) lives
# outside the clone, so git checkout / reset can never touch it.

# The git clone. Preset APP_DIR when this file runs from somewhere else (an
# unpacked air-gap kit carries its own copy).
APP_DIR="${APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
VENV="$APP_DIR/.venv"
CONF_DIR=/etc/brcm-mcp
ENV_FILE=$CONF_DIR/brcm-mcp.env
DATA_DIR=/opt/brcm-mcp-data
SPEC_ROOT=$DATA_DIR/specs
KB_ROOT=$DATA_DIR/kb
WHEELS=$DATA_DIR/wheels          # air-gap kit wheelhouse; absent on connected VMs
DEPLOY_LOG=/var/lib/brcm-mcp-deploy/history.log
SERVICE=brcm-mcp
SERVICE_USER=brcm-mcp
STATE_DIR=/var/lib/brcm-mcp     # the unit's StateDirectory=: the service writes here

say()  { echo "==> $*"; }
warn() { echo "    WARNING: $*" >&2; }
die()  { echo "ERROR: $*" >&2; exit 1; }

require_root() { [[ $EUID -eq 0 ]] || die "run as root"; }

env_value() {  # env_value KEY -> value from the env file, or empty
  [[ -r "$ENV_FILE" ]] || return 0
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -1 | tr -d '"'"'"
}

# A VM deployed with the product fields left blank: the gateway exits 2 at start (nothing to serve) until one is registered.
# Read with the gateway's own exit code (update.sh), never alone: it decides what a failed start means.
no_product() {
  local key v
  for key in VC_HOST NSX_HOST API_HOST OPS_HOST LOGS_HOST LOGS_OPS_HOST AVI_HOST VDEFEND_HOST NI_HOST; do
    v=$(env_value "$key")
    [[ -z ${v//[[:space:]]/} || $key == LOGS_HOST && ${v,,} == auto ]] || return 1
  done
}

port() { local p; p=$(env_value MCP_PORT); echo "${p:-8080}"; }

# Install the four packages from the clone into the venv, editable.
#
# Editable (-e) is the point: the venv imports straight from servers/*/src
# and gateway/src, so a checkout is live after a restart. The products'
# own installers copied the source into the venv and needed
# --force-reinstall, because pip saw the same version number and kept the
# old files ("a fixed source tree quietly keeps running the old code").
#
# Every step that matters ends in "|| return 1". update.sh calls this inside
# "if ! ...", where bash switches set -e off for the whole function: a failed
# pip install then ran on, and the function returned ensure_fts5's 0, so the
# deploy went ahead on a half-installed venv (review 2026-10-16).
pip_install() {
  # A venv belongs to one Python minor version. tdnf update moved Photon 5
  # from 3.11 (the ISO) to 3.14 during the OVA build; a later OS update can
  # move it again and leave the venv pointing at an interpreter whose
  # site-packages it does not have. The install is editable, so rebuilding
  # the venv only re-downloads packages.
  local want have
  want=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])') || return 1
  have=$("$VENV/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
  if [[ -d $VENV && $have != "$want" ]]; then
    warn "venv is for Python ${have:-unknown}, system python3 is $want -- rebuilding $VENV"
    rm -rf "$VENV" || return 1
  fi
  [[ -x "$VENV/bin/python" ]] || python3 -m venv "$VENV" || return 1
  # Air gap: when an air-gap kit put a wheelhouse here, install only from it.
  # Without --no-index pip would try PyPI first and hang on every package;
  # the wheelhouse also carries setuptools/wheel, which an editable install
  # needs for its isolated build environment.
  local -a src=()
  if compgen -G "$WHEELS/*.whl" >/dev/null; then
    src=(--no-index --find-links "$WHEELS")
    echo "    offline: installing from $WHEELS"
  fi
  "$VENV/bin/pip" install -q "${src[@]}" --upgrade pip || return 1
  # fastmcp 4.x is a meta-package whose code lives in fastmcp-slim; a venv
  # that ever held it keeps 4.x files that shadow 2.x (ImportError:
  # IdentityAssertionParams, 2026-10-02). Remove every trace first.
  if "$VENV/bin/pip" show fastmcp-slim >/dev/null 2>&1; then
    warn "removing fastmcp 4.x remnants (fastmcp-slim)"
    "$VENV/bin/pip" uninstall -y fastmcp fastmcp-slim fastmcp-tasks mcp >/dev/null 2>&1 || true
    rm -rf "$VENV"/lib/python3.*/site-packages/fastmcp
  fi
  # [vim] pulls pyvmomi for VC_ENABLE_VIM. 'mcp<2' guards a venv holding 2.x.
  # Only the products this tree holds: the public release ships a subset (scripts/release_public.py PRODUCTS),
  # and an -e on a folder that is not there fails the whole install.
  local prod=() d
  for d in "$APP_DIR/servers/nsx-mcp" "$APP_DIR/servers/vcf-ops-mcp" "$APP_DIR/servers/vcf-logs-mcp" \
           "$APP_DIR/servers/avi-mcp" "$APP_DIR/servers/ni-mcp" "$APP_DIR/servers/vdefend-mcp"; do
    [ -d "$d" ] && prod+=(-e "$d")
  done
  "$VENV/bin/pip" install -q "${src[@]}" \
      -e "$APP_DIR/servers/vcenter-mcp[vim]" \
      "${prod[@]}" \
      -e "$APP_DIR/gateway" \
      'mcp<2' || return 1
  # vsan-mcp was retired into vcenter-mcp/ops (2026-10-15); its editable
  # install points at a folder that is gone, and pip check would name it.
  "$VENV/bin/pip" uninstall -y -q vsan-mcp >/dev/null 2>&1 || true
  # git removes its tracked files but leaves the ignored __pycache__ and
  # egg-info, a folder that looks like a product. Only when git tracks nothing there.
  if [[ -d $APP_DIR/servers/vsan-mcp && -z $(git -C "$APP_DIR" ls-files servers/vsan-mcp) ]]; then
    rm -rf "$APP_DIR/servers/vsan-mcp"
  fi
  ensure_fts5 "${src[@]}" || return 1
}

# The Operations server answers document questions from an SQLite FTS5
# index (API_DOCS_DB). Photon OS 5 builds SQLite with FTS3 only, so there
# the feature -- and 7 of its tests, which stopped the third OVA build --
# fail with "no such module: fts5". Rather than change the product, give
# this venv an SQLite that has FTS5 (pysqlite3-binary bundles one) and make
# `import sqlite3` resolve to it with a .pth line, which Python runs at
# start-up. Only when the system SQLite lacks FTS5, so elsewhere nothing
# changes. BRCM_FORCE_PYSQLITE3=1 takes this path anyway (CI uses it).
#
# Returns 1 instead of die: update.sh's restore runs this too, and an exit
# there would end the script before the old code is restarted.
FTS5_PROBE='import sqlite3; sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")'

venv_sqlite_version() { "$VENV/bin/python" -c 'import sqlite3; print(sqlite3.sqlite_version)'; }

ensure_fts5() {
  local probe=$FTS5_PROBE
  local site pth
  site=$("$VENV/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])') || return 1
  pth="$site/zz_brcm_sqlite3_fts5.pth"
  if [[ ! -f $pth && -z ${BRCM_FORCE_PYSQLITE3:-} ]] && "$VENV/bin/python" -c "$probe" 2>/dev/null; then
    return 0
  fi
  "$VENV/bin/pip" install -q "$@" pysqlite3-binary || return 1
  echo "import sys, pysqlite3, pysqlite3.dbapi2; sys.modules['sqlite3'] = pysqlite3; sys.modules['sqlite3.dbapi2'] = pysqlite3.dbapi2" > "$pth" \
    || return 1
  "$VENV/bin/python" -c "$probe" \
    || { echo "ERROR: SQLite FTS5 still unavailable after installing pysqlite3-binary" >&2; return 1; }
  echo "    system SQLite has no FTS5 -- venv uses pysqlite3 ($(venv_sqlite_version))"
}

check_venv() {
  "$VENV/bin/pip" check >/dev/null || { "$VENV/bin/pip" check; die "dependency conflict in $VENV"; }
  local fv mv
  fv=$("$VENV/bin/pip" show fastmcp 2>/dev/null | awk '/^Version:/{print $2}')
  mv=$("$VENV/bin/pip" show mcp 2>/dev/null | awk '/^Version:/{print $2}')
  [[ $fv == 2.* ]] || die "fastmcp ${fv:-missing} -- these servers need 2.x"
  [[ $mv == 1.* ]] || die "mcp ${mv:-missing} -- fastmcp 2.x needs mcp 1.x"
  # The optional products only when the tree holds them: the public release ships a subset, and 1.0's check
  # died importing ni_mcp (and avi_mcp) that it never installed.
  local mods="brcm_mcp, vcenter_mcp, vcenter_mcp.vsan, nsx_mcp, product_mcp, logs_mcp" opt
  for opt in avi-mcp:avi_mcp ni-mcp:ni_mcp vdefend-mcp:vdefend_mcp; do
    [ -d "$APP_DIR/servers/${opt%%:*}" ] && mods+=", ${opt#*:}"
  done
  "$VENV/bin/python" -W ignore -c "import $mods" \
      || die "the packages do not import (see above)"
  "$VENV/bin/python" -c "$FTS5_PROBE" \
      || die "SQLite in $VENV has no FTS5 (Operations document search needs it)"
  echo "    fastmcp $fv, mcp $mv, sqlite $(venv_sqlite_version) with FTS5, imports ok"
}

# Offline tests: the gateway's plus each product's own suite. About 26 min on 159 by 12-13 (it was ~20 s once) --
# this is what makes a deploy long; scripts/lab159.py waits DEPLOY_TIMEOUT for it.
#
# Two lanes when the machine can hold them (12-14, #1063): measured one at a time, vCenter 367 s / 2.1 GB,
# Ops 222 s / 3.0 GB, gateway 205 s / 4.0 GB, NSX 170 s / 2.1 GB, the rest under a minute and 0.1 GB. The
# lanes pair them so the largest two never overlap (vCenter then gateway | Ops, NSX, the rest): at most
# ~6.1 GB together, ~7 GB if 159's timings put gateway beside Ops. MemAvailable is read once, and the old
# service keeps running beside the tests and may grow to its MemoryMax (3 GB): so below
# BRCM_TEST_PARALLEL_MIN_MB of MemAvailable (default 10240 = 7 GB + 3 GB) it runs them one after another as before. Same suites, same logs, same verdict -- only the order in time changes.
# BRCM_TEST_PARALLEL=off forces one lane.
_test_one() {
  # The log folder is a variable for test_lib.py's lane tests: they run inside this very step (the "ask" suite)
  # next to the real suites, and writing /tmp/brcm-test-*.log there emptied the real logs (found 12-14).
  local logs=${BRCM_TEST_LOG_DIR:-/tmp}
  case $1 in
    gateway)
      ( cd "$APP_DIR/gateway/tests" && "$VENV/bin/python" -W ignore -m unittest -q test_gateway ) \
          >"$logs/brcm-test-gateway.log" 2>&1 || { warn "gateway tests failed: $logs/brcm-test-gateway.log"; return 1; } ;;
    ask)
      # brcm-setup ask / flow (stdlib, a local fake Open WebUI on 127.0.0.1; no
      # network) and lib.sh's own failure handling (bash with a stub pip).
      ( cd "$APP_DIR/deploy/photon" && "$VENV/bin/python" -W ignore -m unittest -q test_ask test_flow test_lib ) \
          >"$logs/brcm-test-ask.log" 2>&1 || { warn "ask tests failed: $logs/brcm-test-ask.log"; return 1; } ;;
    *)
      [ -d "$APP_DIR/servers/$1/tests" ] || return 0      # not in this tree (public release subset)
      ( cd "$APP_DIR/servers/$1/tests" && PYTHONPATH=../src:. "$VENV/bin/python" -W ignore \
          -m unittest discover -q -p "test_*.py" ) >"$logs/brcm-test-$1.log" 2>&1 \
        || { warn "$1 tests failed: $logs/brcm-test-$1.log"; return 1; } ;;
  esac
}

# Every suite of a lane runs even after one fails, as the single loop always did: the log of each is wanted.
_test_lane() {
  local failed=0 s
  for s in "$@"; do _test_one "$s" || failed=1; done
  return $failed
}

run_tests() {
  local failed=0 avail cpus a b
  avail=$(awk '/^MemAvailable:/{print int($2/1024); exit}' /proc/meminfo 2>/dev/null)
  cpus=$(nproc 2>/dev/null || echo 1)
  if [[ ${BRCM_TEST_PARALLEL:-auto} != off && ${cpus:-1} -ge 2 && ${avail:-0} -ge ${BRCM_TEST_PARALLEL_MIN_MB:-10240} ]]; then
    echo "    two lanes (${avail} MB available, $cpus CPUs)"
    _test_lane vcenter-mcp gateway & a=$!
    _test_lane vcf-ops-mcp nsx-mcp vcf-logs-mcp avi-mcp ni-mcp vdefend-mcp ask & b=$!
    wait "$a" || failed=1
    wait "$b" || failed=1
  else
    echo "    one lane (${avail:-?} MB available, ${cpus:-?} CPUs)"
    _test_lane gateway vcenter-mcp nsx-mcp vcf-ops-mcp vcf-logs-mcp avi-mcp ni-mcp vdefend-mcp ask || failed=1
  fi
  return $failed
}

# Wait until /healthz answers. It only answers after every product is built
# (uvicorn binds after the app exists), and building the document indexes
# can take a minute, so the wait is generous.
wait_healthy() {
  local p
  p=$(port)
  for _ in $(seq 1 90); do
    curl -fsS -m 2 "http://127.0.0.1:$p/healthz" >/dev/null 2>&1 && return 0
    systemctl is-failed --quiet "$SERVICE" && return 1
    sleep 2
  done
  return 1
}

# Restart and report; the caller decides whether "not healthy" ends it.
restart_healthy() {
  own_state >&2   # before the restart, not after it (R698-3): the cache is read once, at start
  if systemctl restart "$SERVICE" && wait_healthy; then
    echo "healthy"
  else
    echo "not healthy -- brcm-setup logs"; return 1
  fi
}

new_token() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

loaded_products() {  # the gateway's own startup line since the last start
  journalctl -u "$SERVICE" --since "-10 min" --no-pager -o cat 2>/dev/null \
    | grep -E 'brcm_mcp: products:' | tail -1 | sed 's/.*products: //'
}

# The state directory is the service's, every file in it. A process run as root
# (brcm-setup ask runs the products in-process, the lab probe through it) makes
# its files there as root 0600 and the service then cannot open them: on 159
# (11-16) ledger.db was root 0600 and the Logs pattern cache directory had no
# owner x, so the ledger never opened and the cache could not be read (#672,
# G-46). systemd's StateDirectory= re-owns only when the top directory's owner is
# wrong, so it never saw them. A failure here is said, not fatal: the service
# still answers, with the ledger off and the cache rebuilt.
own_state() {
  [[ -d $STATE_DIR ]] || return 0
  # find -execdir refuses to run at all when PATH holds a relative or empty entry, whatever the
  # command (#698 R698r2-2): only the absolute entries are kept, for this function alone.
  local safe='' p
  while IFS= read -r -d: p; do if [[ $p == /* ]]; then safe+=${safe:+:}$p; fi; done <<<"${PATH-}:"
  local PATH=$safe
  # The service is running while this does: a name it removes mid-walk is not an error, and a find
  # that still ends non-zero must not, through pipefail, turn the count into 0 (R698r2-1).
  local not_ours=( -xdev -ignore_readdir_race \( ! -user "$SERVICE_USER" -o ! -group "$SERVICE_USER" \) )
  _own_state_count() { { find "$STATE_DIR" "${not_ours[@]}" "$@" -print 2>/dev/null || true; } | wc -l; }
  local n shared left
  n=$(_own_state_count \( -type d -o -links 1 \))
  # A second name for a file outside (a hard link) would hand that file over too (R698-2): said, left.
  shared=$(_own_state_count ! -type d -links +1)
  if (( n )); then
    # -execdir, not a path: chown resolves only the last name, inside the directory find is in, so a
    # directory the service renames to a symlink between find and chown cannot lead it outside (R698-1).
    find "$STATE_DIR" "${not_ours[@]}" \( -type d -o -links 1 \) \
      -execdir chown -h "$SERVICE_USER:$SERVICE_USER" {} + 2>/dev/null || true
    # What is left decides the message, not find's exit code (R698r2-3).
    left=$(_own_state_count \( -type d -o -links 1 \))
    if (( left )); then
      echo "    WARNING: $left of $n file(s) under $STATE_DIR are still not $SERVICE_USER's (chown failed)" >&2
    else
      echo "    $n file(s) under $STATE_DIR were not $SERVICE_USER's -- given back"
    fi
  fi
  (( shared )) && echo "    WARNING: $shared file(s) under $STATE_DIR have other names (hard links) -- left as they are" >&2
  { find "$STATE_DIR" -xdev -ignore_readdir_race -type d ! -perm -u=rwx -execdir chmod u+rwx {} + 2>/dev/null; } \
    || echo "    WARNING: some directory under $STATE_DIR is not open to its owner" >&2
  return 0
}

fix_permissions() {
  # The service reads the clone; only root writes it. update.sh calls this as
  # `if ! (fix_permissions)`, where set -e is off: each step returns on its own
  # failure or a failed chown would be reported as success (review 2026-10-16).
  chown -R root:"$SERVICE_USER" "$APP_DIR" || return 1
  chmod -R g+rX,o-rwx "$APP_DIR" || return 1
  ensure_traversable "$APP_DIR" "$DATA_DIR"
}

# The service user must be able to walk down to the clone and the data.
# The deployed Photon VM had /opt at 0750 root:root (the other system dirs
# were 0755), so systemd failed with 203/EXEC "Permission denied" on the
# venv's brcm-mcp although every file below /opt was right. Add o+x
# (traverse, not list) to / or /opt only; anywhere else -- a clone under
# /root, say -- widening a parent would be wrong, so stop and say so.
ensure_traversable() {  # ensure_traversable DIR...
  local target dir
  for target in "$@"; do
    [[ -e $target ]] || continue
    dir=$(dirname "$target")
    while :; do
      if [[ $(stat -c %A "$dir") != *x ]]; then
        case $dir in
          /|/opt)
            local before
            before=$(stat -c %a "$dir")
            chmod o+x "$dir"
            echo "    $dir was $before, which the $SERVICE_USER user cannot pass through -- added o+x" ;;
          *)
            die "the $SERVICE_USER user cannot reach $target: $dir is $(stat -c '%a %U:%G' "$dir").
       Clone the repository under /opt (e.g. /opt/brcm-mcp) instead." ;;
        esac
      fi
      [[ $dir == / ]] && break
      dir=$(dirname "$dir")
    done
  done
}

# Documents the products answer from (builtin KB mode) travel in the clone
# under kb/<product>/, so a new VM -- OVA, air-gap kit or plain clone --
# answers documentation questions from its first start. The demo ran on
# tars that lived only on one server; a fresh VM answered all 80 document
# questions "not found" (2026-10-14).
#
# kb/<product>/SHA256SUMS lists the whole files; a file over GitHub's
# 100 MB limit is stored as <name>.part-00, -01, ... (deploy/kb/add.sh) and
# joined here. Files someone copied into KB_ROOT by hand are left alone;
# only files this function installed before are replaced or removed. That list
# lives next to the folder ($KB_ROOT/.<product>.from-repo), not in it: the
# documents engine opens every file in the folder (tarfile.is_tarfile), and a
# root-only .from-repo inside made it fail with PermissionError and switch the
# vCenter and NSX documents off on 159 (2026-10-16, since 4f530ae).
KB_ENV_vcenter=VC_KB_SOURCE
KB_ENV_nsx=NSX_KB_SOURCE
sync_kb() {
  local prod src dst sums name hash tmp parts
  for prod in vcenter nsx ops logs; do
    src=$APP_DIR/kb/$prod; dst=$KB_ROOT/$prod; sums=$src/SHA256SUMS
    # Called as `(sync_kb)` from update.sh and firstboot, where set -e is off:
    # a failed copy must fail the function, not install half a document set.
    install -d -m 0750 -o root -g "$SERVICE_USER" "$dst" || return 1
    local keep=()
    if [[ -f $sums ]]; then
      while read -r hash name; do
        [[ -n $hash && $hash != \#* ]] || continue
        keep+=("$name")
        if [[ -f $dst/$name ]] && [[ $(sha256sum "$dst/$name" | cut -d' ' -f1) == "$hash" ]]; then
          continue
        fi
        tmp=$dst/.$name.tmp
        if [[ -f $src/$name ]]; then
          cp "$src/$name" "$tmp" || return 1
        else
          parts=("$src/$name".part-*)
          [[ -f ${parts[0]} ]] || die "kb/$prod/SHA256SUMS lists $name, but neither it nor $name.part-* is in the clone"
          cat "${parts[@]}" > "$tmp" || return 1
        fi
        [[ $(sha256sum "$tmp" | cut -d' ' -f1) == "$hash" ]] \
          || { rm -f "$tmp"; die "kb/$prod/$name does not match SHA256SUMS -- incomplete clone or a bad add"; }
        { chown root:"$SERVICE_USER" "$tmp" && chmod 0640 "$tmp" && mv -f "$tmp" "$dst/$name"; } || return 1
        echo "    kb/$prod: installed $name"
      done < "$sums"
    fi
    local listed=$KB_ROOT/.$prod.from-repo
    # The list used to be inside the folder; read it once more, then remove it.
    if [[ -f $dst/.from-repo ]]; then
      [[ -f $listed ]] || cp "$dst/.from-repo" "$listed" || return 1
      rm -f "$dst/.from-repo" || return 1
    fi
    if [[ -f $listed ]]; then               # dropped from the repo since last time
      while read -r name; do
        [[ -n $name ]] || continue
        if [[ ! " ${keep[*]} " == *" $name "* ]] && [[ -f $dst/$name ]]; then
          rm -f "$dst/$name"; echo "    kb/$prod: removed $name"
        fi
      done < "$listed"
    fi
    printf '%s\n' "${keep[@]}" > "$listed" || return 1
    # Point the product at its directory once something is in it, unless
    # the admin set the key to something else on purpose.
    [[ -n $(find "$dst" -maxdepth 1 -type f ! -name '.*' -print -quit) ]] || continue
    # logs reads $KB_ROOT/logs by default (LOGS_PATTERN_SOURCE, LOGS_DOCS_SOURCE).
    [[ $prod == logs ]] && continue
    if [[ $prod == ops ]]; then
      local db; db=$(find "$dst" -maxdepth 1 -type f -name '*.sqlite' -print -quit)
      [[ -n $db && -z $(env_value OPS_DOCS_DB) ]] && { set_env OPS_DOCS_DB "$db"; }
    else
      local key="KB_ENV_$prod"
      [[ -z $(env_value "${!key}") ]] && { set_env "${!key}" "$dst"; }
    fi
  done
  return 0
}

log_deploy() {  # log_deploy RESULT -- one line per deploy, newest last
  install -d -m 0700 "$(dirname "$DEPLOY_LOG")"
  printf '%s %s %s %s\n' "$(date '+%F %T')" "$(git -C "$APP_DIR" rev-parse --short HEAD)" \
    "$(git -C "$APP_DIR" rev-parse --abbrev-ref HEAD)" "$1" >> "$DEPLOY_LOG"
}

# Write the env file from the template with a fresh token, unless it exists.
# install.sh calls this once; the OVA's first boot calls it again after the
# build's copy was deleted, so every deployed VM gets its own token.
create_env_file() {
  install -d -m 0750 -o root -g "$SERVICE_USER" "$CONF_DIR"
  if [[ -f "$ENV_FILE" ]]; then
    echo "    $ENV_FILE already exists -- leaving it alone"
    return 0
  fi
  local token
  token=$(new_token)
  sed -e "s|@TOKEN@|$token|" -e "s|@SPEC_ROOT@|$SPEC_ROOT|" -e "s|@KB_ROOT@|$KB_ROOT|" \
      "$APP_DIR/deploy/photon/brcm-mcp.env.template" > "$ENV_FILE"
  chmod 0640 "$ENV_FILE"; chown root:"$SERVICE_USER" "$ENV_FILE"
  echo "    $ENV_FILE generated with a random MCP_API_TOKEN"
}

set_env() {  # set_env KEY VALUE -- replace the line (commented or not) or append
  local k=$1 v=$2 e
  e=${v//\\/\\\\}; e=${e//&/\\&}; e=${e//|/\\|}
  if grep -qE "^#?${k}=" "$ENV_FILE"; then
    sed -i -E "s|^#?${k}=.*|${k}=${e}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$k" "$v" >> "$ENV_FILE"
  fi
}

quote_env() {  # quote_env VALUE -> a form systemd's EnvironmentFile reads back verbatim
  # Passwords come from people and may hold spaces, '#', quotes or '$'.
  # Single quotes are literal in EnvironmentFile; fall back to double quotes
  # (escaping \ " $ `) only when the value itself has a single quote.
  local v=$1
  if [[ $v != *"'"* ]]; then
    printf "'%s'" "$v"
  else
    v=${v//\\/\\\\}; v=${v//\"/\\\"}; v=${v//\$/\\\$}; v=${v//\`/\\\`}
    printf '"%s"' "$v"
  fi
}

vm_ip() {  # first global IPv4 address, or empty -- never fails
  # 'hostname -I' is not in every hostname build; under set -e and pipefail
  # a failing $(...) in an assignment ends the script.
  ip -4 -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/, "", $4); print $4; exit}' || true
}

# Open the MCP port (and ping) without ever reloading the firewall.
# Photon's INPUT policy is DROP with only lo, ESTABLISHED and 22 allowed
# (SPECS/iptables/ip4save), so without this the port answers on localhost
# only -- and without ICMP the VM looks dead to ping even when it is up.
#
# The live rules are added one by one with -C/-I, and the saved ruleset is
# changed only when `iptables-restore -t` accepts the result. It used to edit
# ip4save and run `systemctl restart iptables`: on 192.168.201.157 the kernel
# has no icmp match ("Extension icmp revision 0 not supported"), so the reload
# failed after the flush and left INPUT with policy DROP and no rule -- SSH
# and the two MCP servers already there went dark until someone used the
# console (2026-10-16). A reload also drops live-only rules other software
# added, which is not ours to do.
open_firewall() {  # open_firewall PORT
  local port=$1 rules=${BRCM_IP4SAVE:-/etc/systemd/scripts/ip4save} ping=yes
  iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null \
    || iptables -I INPUT -p tcp --dport "$port" -j ACCEPT \
    || warn "could not allow TCP/$port now -- allow it by hand"
  if ! iptables -C INPUT -p icmp --icmp-type 8 -j ACCEPT 2>/dev/null \
     && ! iptables -I INPUT -p icmp --icmp-type 8 -j ACCEPT 2>/dev/null; then
    ping=no
    echo "    ICMP echo cannot be allowed on this kernel -- ping stays closed"
  fi
  if [[ ! -f $rules ]]; then
    warn "$rules not found -- not Photon? TCP/$port is open now but not after a reboot"
    return 0
  fi
  local anchor='-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT'
  grep -qxF -- "$anchor" "$rules" || anchor=$(grep -m1 -- '--dport 22 ' "$rules" || true)
  if [[ -z $anchor ]]; then
    warn "no SSH rule in $rules to anchor on -- TCP/$port is open now; add it to $rules by hand to keep it"
    return 0
  fi
  local tmp line want=("-A INPUT -p tcp -m tcp --dport $port -j ACCEPT")
  [[ $ping == yes ]] && want+=("-A INPUT -p icmp -m icmp --icmp-type 8 -j ACCEPT")
  tmp=$(mktemp) || { warn "mktemp failed -- $rules left as is"; return 0; }
  cp "$rules" "$tmp"
  for line in "${want[@]}"; do
    grep -qxF -- "$line" "$tmp" || sed -i "\\|^$(printf '%s' "$anchor" | sed 's/[][\.*^$|]/\\&/g')\$|a $line" "$tmp"
  done
  if cmp -s "$tmp" "$rules"; then
    rm -f "$tmp"; echo "    $rules: TCP/$port already kept"; return 0
  fi
  if ! iptables-restore -t < "$tmp" 2>/dev/null; then
    rm -f "$tmp"
    warn "$rules would not load with TCP/$port added -- left as is (TCP/$port is open until reboot)"
    return 0
  fi
  cp -p "$rules" "$rules.bak-$(date +%Y%m%d%H%M%S)"
  cat "$tmp" > "$rules"; rm -f "$tmp"
  echo "    $rules: TCP/$port kept for reboots (previous copy: $rules.bak-*)"
}
