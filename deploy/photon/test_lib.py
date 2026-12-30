"""lib.sh's install steps report failure to an "if !" caller (deploy/photon/lib.sh).

    cd deploy/photon && python3 -m unittest test_lib -v

update.sh runs `if ! (pip_install && check_venv)`. Inside "if !" bash turns
set -e off for every function called there, so a failed pip install used to
run on and pip_install returned ensure_fts5's 0: the deploy went ahead on a
half-installed venv (review 2026-10-16). These run the real lib.sh in bash
against a stub venv whose pip fails where the case says.
"""
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "lib.sh")

# The stub python answers only what pip_install / ensure_fts5 ask. It never
# runs the real interpreter's sysconfig, so no .pth lands in a real site-packages.
FAKE_PYTHON = textwrap.dedent("""\
    #!/usr/bin/env bash
    case "$*" in
      *sys.version_info*) exec python3 -c "$2" ;;      # same minor as python3: no rebuild
      *sysconfig*)        echo "$FAKE_SITE" ;;
      *fts5*)             [[ -z ${FAKE_NO_FTS5:-} ]] ;;
      *sqlite_version*)   echo 3.0 ;;
      *)                  exit 0 ;;
    esac
    """)

# FAKE_PIP_FAIL: "all" fails every install, "editable" only the -e install.
FAKE_PIP = textwrap.dedent("""\
    #!/usr/bin/env bash
    [[ $1 == install ]] || exit 1                       # show / uninstall: nothing there
    case "${FAKE_PIP_FAIL:-}" in
      all) exit 1 ;;
      editable) [[ " $* " == *" -e "* ]] && exit 1 ;;
    esac
    exit 0
    """)


@unittest.skipUnless(shutil.which("bash") and shutil.which("python3"), "needs bash and python3")
class TestPipInstallFailure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        venv_bin = os.path.join(self.tmp, "venv", "bin")
        os.makedirs(venv_bin)
        os.makedirs(os.path.join(self.tmp, "site"))
        for name, body in (("python", FAKE_PYTHON), ("pip", FAKE_PIP)):
            path = os.path.join(venv_bin, name)
            with open(path, "w") as fh:
                fh.write(body)
            os.chmod(path, 0o755)

    def run_lib(self, call, prelude="", **env):
        # The caller update.sh uses, with errexit on as in update.sh.
        script = textwrap.dedent(f"""\
            set -euo pipefail
            source "$LIB"
            VENV=$TMPD/venv WHEELS=$TMPD/no-wheels APP_DIR=$TMPD
            {prelude}
            if ! {call}; then echo "CALLER-SAW-FAILURE"; exit 3; fi
            echo "CALLER-SAW-SUCCESS"
            """)
        full = dict(os.environ, LIB=LIB, TMPD=self.tmp, APP_DIR=self.tmp,
                    FAKE_SITE=os.path.join(self.tmp, "site"))
        full.pop("BRCM_FORCE_PYSQLITE3", None)
        full.update(env)
        return subprocess.run(["bash", "-c", script], env=full, capture_output=True, text=True, timeout=60)

    def test_a_failed_editable_install_fails_pip_install(self):
        # The case of the review: pip upgrade and pysqlite3 fine, the -e install fails.
        r = self.run_lib("pip_install", FAKE_PIP_FAIL="editable", BRCM_FORCE_PYSQLITE3="1")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("CALLER-SAW-FAILURE", r.stdout)

    def test_a_failed_pip_fails_pip_install(self):
        r = self.run_lib("pip_install", FAKE_PIP_FAIL="all")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_no_fts5_returns_to_the_caller_instead_of_exiting(self):
        # update.sh's restore needs control back to restart the old code.
        r = self.run_lib("ensure_fts5", FAKE_NO_FTS5="1")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("CALLER-SAW-FAILURE", r.stdout)
        self.assertIn("FTS5 still unavailable", r.stderr)

    def test_a_good_install_succeeds(self):
        r = self.run_lib("pip_install", BRCM_FORCE_PYSQLITE3="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CALLER-SAW-SUCCESS", r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "site", "zz_brcm_sqlite3_fts5.pth")))


    # Same trap one function further on: update.sh calls `if ! (fix_permissions)`
    # and both update.sh and firstboot run `(sync_kb)` (review 2026-10-16).
    def test_a_failed_chown_fails_fix_permissions(self):
        r = self.run_lib("(fix_permissions)", prelude=(
            'chown() { return 1; }; ensure_traversable() { return 0; }'))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("CALLER-SAW-FAILURE", r.stdout)

    def test_restore_opens_the_files_even_when_pip_fails(self):
        # 158, 2026-12-29: deployed under umask 077, pip died twice, and restore skipped fix_permissions --
        # the service could not read the files the checkout had just written. The real restore and the real
        # fix_permissions, with git, chown and systemctl stubbed.
        text = open(os.path.join(HERE, "update.sh"), encoding="utf-8").read()
        body = text[text.index("restore() {"):]
        body = body[:body.index("\n}\n") + 3]
        for fail in ("all", "editable", ""):
            with self.subTest(pip=fail or "works"):
                code = os.path.join(self.tmp, "backends.py")
                with open(code, "w") as fh:
                    fh.write("x = 1\n")
                os.chmod(code, 0o600)
                r = self.run_lib("restore", FAKE_PIP_FAIL=fail, BRCM_FORCE_PYSQLITE3="1", RESTORE=body, prelude=(
                    'PREV=abc PREV_REF=main SERVICE=brcm-mcp; '
                    'git() { :; }; chown() { :; }; ensure_traversable() { :; }; reload_lib() { :; }; sync_kb() { :; }; '
                    'own_state() { :; }; wait_healthy() { :; }; '
                    'systemctl() { echo "RESTARTED-WITH $(stat -c %a "$TMPD/backends.py")"; }; eval "$RESTORE"'))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("RESTARTED-WITH 640", r.stdout)

    # G-46 (#672): on 159 ledger.db was root 0600 and a cache directory had no owner x,
    # left by root runs (brcm-setup ask); the service could not open them.
    # own_state runs chown through find -execdir, which execs the binary: the stub is a
    # chown on PATH that writes down what it was asked, never a real chown.
    @staticmethod
    def stranger():
        # A user whose same-named group exists and who owns nothing here.
        import grp
        import pwd
        me = os.getuid()
        for name in ("daemon", "bin", "sys", "nobody"):
            try:
                if pwd.getpwnam(name).pw_uid != me and grp.getgrnam(name):
                    return name
            except KeyError:
                continue
        return None

    def fresh(self):
        # A second own_state in one test: the 0600 directory is opened first, or a non-root rmtree leaves it.
        outside = os.path.join(self.tmp, "outside")
        if os.path.isdir(outside):
            os.chmod(outside, 0o700)
        shutil.rmtree(self.tmp, True)
        os.makedirs(os.path.join(self.tmp, "site"))

    def own_state(self, rc=0, extra=None, path_head="", real=False, plain=False):
        user = self.stranger()
        if not user:
            self.skipTest("no user with a same-named group to stand in for the service user")
        state = os.path.join(self.tmp, "state")
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(os.path.join(state, "cache"))
        os.makedirs(outside)
        open(os.path.join(state, "ledger.db"), "w").close()
        open(os.path.join(outside, "kb-file"), "w").close()
        os.chmod(os.path.join(state, "cache"), 0o600)
        os.chmod(outside, 0o600)
        # The Logs cache holds symlinks to KB files: the link is the service's, its target is not.
        os.symlink(outside, os.path.join(state, "link"))
        if extra:
            extra(state)
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        log = os.path.join(self.tmp, "chown.log")
        with open(os.path.join(bindir, "chown"), "w") as fh:
            # real: the stub then runs the real chown (root only), so what is left can be counted as fixed.
            tail = f'exec {shutil.which("chown")} "$@"' if real else f'exit {rc}'
            fh.write(f'#!/usr/bin/env bash\nfor a in "$@"; do echo "$a"; done >> {log}\n{tail}\n')
        os.chmod(os.path.join(bindir, "chown"), 0o755)
        # plain: called as update.sh calls it, bare under set -e, not inside "if !" where set -e is off.
        call, after = ("true", "; own_state; echo AFTER-OWN-STATE") if plain else ("own_state", "")
        r = self.run_lib(call, prelude=f"STATE_DIR=$TMPD/state SERVICE_USER={user}{after}",
                         PATH=path_head + bindir + os.pathsep + os.environ["PATH"])
        asked = open(log).read().split("\n") if os.path.exists(log) else []
        return r, state, outside, user, asked

    def test_files_not_the_service_users_are_given_back(self):
        r, state, outside, user, asked = self.own_state()
        self.assertIn("CALLER-SAW-SUCCESS", r.stdout, r.stderr)
        self.assertIn("-h", asked)
        self.assertIn(f"{user}:{user}", asked)
        # The directory itself, its cache, ledger.db and the link: by name in their own directory (-execdir).
        for name in ("./state", "./cache", "./ledger.db", "./link"):
            self.assertIn(name, asked)
        self.assertIn("4 file(s)", r.stdout + r.stderr)
        self.assertFalse([a for a in asked if a.startswith("/")], asked)
        self.assertNotIn("./kb-file", asked)
        # The directory the owner could not enter is open to it -- to it only; the link's target is untouched.
        self.assertEqual(os.stat(os.path.join(state, "cache")).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(outside).st_mode & 0o777, 0o600)

    @unittest.skipUnless(os.geteuid() == 0, "a real chown to another user needs root")
    def test_what_is_left_decides_the_message(self):
        # Given back for real: no warning. A stub that changes nothing: "still not", with the count (R698r2-3).
        r, state, *_ = self.own_state(real=True)
        self.assertIn("4 file(s) under", r.stdout)
        self.assertIn("given back", r.stdout)
        self.assertNotIn("WARNING", r.stderr)
        self.fresh()
        r, *_ = self.own_state()
        self.assertIn("4 of 4 file(s)", r.stderr)
        self.assertIn("still not", r.stderr)

    def test_a_hard_link_to_a_file_outside_is_left_and_said(self):
        def hard(state):
            target = os.path.join(self.tmp, "elsewhere")
            open(target, "w").close()
            os.link(target, os.path.join(state, "hl"))
        r, _, _, _, asked = self.own_state(extra=hard)
        self.assertNotIn("./hl", asked)
        self.assertIn("hard links", r.stderr)
        self.assertIn("CALLER-SAW-SUCCESS", r.stdout)

    def test_a_relative_or_empty_path_entry_does_not_turn_it_off(self):
        # find -execdir refuses any PATH with "bin" or "::" in it (R698r2-2).
        for head in ("bin:", "::", ".:"):
            with self.subTest(head=head):
                self.fresh()
                r, _, _, _, asked = self.own_state(path_head=head)
                self.assertIn("./ledger.db", asked, r.stderr)

    def test_a_find_ending_non_zero_still_counts(self):
        # pipefail made a find that printed everything and ended 1 (a name gone mid-walk) a count of 0 (R698r2-1).
        def flaky(state):
            bindir = os.path.join(self.tmp, "fbin")
            os.makedirs(bindir)
            real = shutil.which("find")
            with open(os.path.join(bindir, "find"), "w") as fh:
                fh.write(f'#!/usr/bin/env bash\n{real} "$@"\nexit 1\n')
            os.chmod(os.path.join(bindir, "find"), 0o755)
        r, _, _, _, asked = self.own_state(extra=flaky, path_head=os.path.join(self.tmp, "fbin") + os.pathsep,
                                           plain=True)
        # And the deploy goes on past it (set -e would end it on a failed count).
        self.assertIn("AFTER-OWN-STATE", r.stdout, r.stderr)
        self.assertIn("./ledger.db", asked, r.stderr)
        self.assertIn("4 file(s)", r.stdout + r.stderr)

    def test_a_failed_chown_is_said_and_the_deploy_goes_on(self):
        r, *_ = self.own_state(rc=1)
        self.assertIn("CALLER-SAW-SUCCESS", r.stdout, r.stderr)
        self.assertIn("chown failed", r.stderr)

    def test_no_state_directory_is_nothing_to_do(self):
        r = self.run_lib("own_state", prelude="STATE_DIR=$TMPD/none")
        self.assertIn("CALLER-SAW-SUCCESS", r.stdout, r.stderr)
        self.assertEqual(r.stderr.strip(), "")

    def test_every_restart_comes_after_it(self):
        with open(os.path.join(HERE, "update.sh"), encoding="utf-8") as fh:
            update = fh.read()
        # The deploy's restart and the rollback's.
        for restart in ('own_state\n  systemctl restart "$SERVICE" && wait_healthy',
                        'own_state\nsystemctl restart "$SERVICE"\n'):
            self.assertIn(restart, update)
        with open(LIB, encoding="utf-8") as fh:
            self.assertIn('own_state >&2   # before the restart', fh.read())
        with open(os.path.join(HERE, "..", "ova", "guest", "brcm-setup"), encoding="utf-8") as fh:
            setup = fh.read()
        self.assertIn("trap 'own_state >&2' EXIT", setup)
        # brcm-setup's own restarts (kb, token rotate, config): each one right after own_state (R698-3).
        lines = setup.splitlines()
        for i, line in enumerate(lines):
            if 'systemctl restart "$SERVICE"' in line:
                with self.subTest(line=line.strip()):
                    # Before the restart, on its line or the one above, and to stderr (R698r2-4).
                    before = line.split('systemctl restart "$SERVICE"')[0] if "own_state" in line else lines[i - 1]
                    self.assertIn("own_state >&2", before, line)

    def test_the_installed_list_is_kept_outside_the_documents_folder(self):
        # 159, 2026-10-16: a root-only .from-repo inside kb/vcenter made the documents
        # engine fail with PermissionError and switch vCenter's and NSX's documents off.
        kb = os.path.join(self.tmp, "kb", "vcenter")
        os.makedirs(kb)
        with open(os.path.join(kb, "docs.tar"), "w") as fh:
            fh.write("x")
        digest = subprocess.run(["sha256sum", os.path.join(kb, "docs.tar")], capture_output=True,
                                text=True).stdout.split()[0]
        with open(os.path.join(kb, "SHA256SUMS"), "w") as fh:
            fh.write(f"{digest}  docs.tar\n")
        root = os.path.join(self.tmp, "kbroot")
        os.makedirs(os.path.join(root, "vcenter"))
        with open(os.path.join(root, "vcenter", ".from-repo"), "w") as fh:   # an older sync_kb's list
            fh.write("old.tar\n")
        with open(os.path.join(root, "vcenter", "old.tar"), "w") as fh:
            fh.write("y")
        r = self.run_lib("(sync_kb)", prelude=(
            'KB_ROOT=$TMPD/kbroot; install() { mkdir -p "${@: -1}"; }; chown() { :; }; '
            'env_value() { echo set; }; set_env() { :; }'))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(os.listdir(os.path.join(root, "vcenter"))), ["docs.tar"])
        with open(os.path.join(root, ".vcenter.from-repo")) as fh:
            self.assertEqual(fh.read().split(), ["docs.tar"])
        self.assertIn("removed old.tar", r.stdout)

    def test_a_failed_document_copy_fails_sync_kb(self):
        kb = os.path.join(self.tmp, "kb", "vcenter")
        os.makedirs(kb)
        with open(os.path.join(kb, "docs.tar"), "w") as fh:
            fh.write("x")
        digest = subprocess.run(["sha256sum", os.path.join(kb, "docs.tar")], capture_output=True,
                                text=True).stdout.split()[0]
        with open(os.path.join(kb, "SHA256SUMS"), "w") as fh:
            fh.write(f"{digest}  docs.tar\n")
        # mv fails after the checksum passed: before the fix nothing caught it
        # (a failed cp was caught by the checksum die, which proved nothing).
        r = self.run_lib("(sync_kb)", prelude=(
            'KB_ROOT=$TMPD/kbroot; mv() { return 1; }; '
            'install() { mkdir -p "${@: -1}"; }; chown() { :; }'))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("installed docs.tar", r.stdout)


# Stub iptables for open_firewall. FAKE_NO_ICMP: the kernel has no icmp match
# (192.168.201.157). Every call is logged so a reload would show.
FAKE_IPTABLES = textwrap.dedent("""\
    #!/usr/bin/env bash
    echo "iptables $*" >> "$FW_LOG"
    [[ -n ${FAKE_NO_ICMP:-} && " $* " == *" icmp "* ]] && { echo "Extension icmp revision 0 not supported" >&2; exit 1; }
    [[ $1 == -C ]] && exit 1
    exit 0
    """)
FAKE_RESTORE = textwrap.dedent("""\
    #!/usr/bin/env bash
    echo "iptables-restore $*" >> "$FW_LOG"
    body=$(cat)
    [[ -n ${FAKE_NO_ICMP:-} && $body == *"-p icmp"* ]] && exit 2
    [[ -n ${FAKE_RESTORE_FAIL:-} ]] && exit 2
    exit 0
    """)
FAKE_SYSTEMCTL = textwrap.dedent("""\
    #!/usr/bin/env bash
    echo "systemctl $*" >> "$FW_LOG"
    exit 0
    """)
PHOTON_RULES = textwrap.dedent("""\
    *filter
    :INPUT DROP [0:0]
    :FORWARD DROP [0:0]
    :OUTPUT DROP [0:0]
    -A INPUT -i lo -j ACCEPT
    -A INPUT -m state --state RELATED,ESTABLISHED -j ACCEPT
    -A INPUT -p tcp -m tcp --dport 22 -j ACCEPT
    -A OUTPUT -j ACCEPT
    COMMIT
    """)


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestOpenFirewall(unittest.TestCase):
    """open_firewall never reloads the firewall and never saves a ruleset that
    would not load (157 lockout, 2026-10-16)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        for name, body in (("iptables", FAKE_IPTABLES), ("iptables-restore", FAKE_RESTORE),
                           ("systemctl", FAKE_SYSTEMCTL)):
            path = os.path.join(self.bin, name)
            with open(path, "w") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.rules = os.path.join(self.tmp, "ip4save")
        with open(self.rules, "w") as fh:
            fh.write(PHOTON_RULES)
        self.log = os.path.join(self.tmp, "fw.log")

    def run_fw(self, **env):
        full = dict(os.environ, LIB=LIB, PATH=self.bin + os.pathsep + os.environ["PATH"],
                    BRCM_IP4SAVE=self.rules, FW_LOG=self.log, **env)
        r = subprocess.run(["bash", "-c", 'set -euo pipefail; source "$LIB"; open_firewall 8090'],
                           env=full, capture_output=True, text=True, timeout=60)
        with open(self.rules) as fh:
            saved = fh.read()
        calls = open(self.log).read() if os.path.exists(self.log) else ""
        return r, saved, calls

    def test_a_kernel_without_icmp_keeps_ssh_and_saves_only_the_port(self):
        r, saved, calls = self.run_fw(FAKE_NO_ICMP="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("-A INPUT -p tcp -m tcp --dport 8090 -j ACCEPT", saved)
        self.assertNotIn("icmp", saved)
        self.assertIn("-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT", saved)
        self.assertNotIn("systemctl restart", calls)
        self.assertNotIn("iptables -F", calls)
        self.assertIn("iptables -I INPUT -p tcp --dport 8090 -j ACCEPT", calls)

    def test_a_ruleset_that_would_not_load_is_not_saved(self):
        r, saved, calls = self.run_fw(FAKE_RESTORE_FAIL="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(saved, PHOTON_RULES)
        self.assertIn("left as is", r.stderr)
        self.assertNotIn("systemctl restart", calls)

    def test_a_normal_photon_keeps_port_and_ping_and_a_backup(self):
        r, saved, calls = self.run_fw()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--dport 8090 -j ACCEPT", saved)
        self.assertIn("-A INPUT -p icmp -m icmp --icmp-type 8 -j ACCEPT", saved)
        self.assertTrue([f for f in os.listdir(self.tmp) if f.startswith("ip4save.bak-")])
        self.assertNotIn("systemctl restart", calls)


class TestTargetSelection(unittest.TestCase):
    """update.sh's choice of what to check out, run on a throwaway origin and clone.
    After #65 was squash-merged GitHub deleted qa/showcase-rehearsal; the VM still had
    the local branch, checked it out as if it were a commit and served week-old code
    while reporting "ok" (159, 10-24)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        text = open(os.path.join(HERE, "update.sh"), encoding="utf-8").read()
        start = text.index("# --- target selection")
        self.block = text[start:text.index("# --- end target selection", start)]
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null")
        self.env = env
        origin, self.clone = os.path.join(self.tmp, "origin"), os.path.join(self.tmp, "clone")
        for cmd in (["git", "init", "-q", "-b", "main", origin],
                    ["git", "-C", origin, "commit", "-q", "--allow-empty", "-m", "one"],
                    ["git", "-C", origin, "branch", "rehearsal"],
                    ["git", "clone", "-q", origin, self.clone],
                    ["git", "-C", self.clone, "checkout", "-q", "rehearsal"],
                    ["git", "-C", origin, "branch", "-q", "-D", "rehearsal"],
                    ["git", "-C", self.clone, "fetch", "-q", "--prune", "origin"]):
            subprocess.run(cmd, check=True, env=env, capture_output=True)

    def select(self, target):
        script = 'set -euo pipefail\ndie() { echo "DIE: $*"; exit 3; }\nTARGET="$1"\n' + self.block
        return subprocess.run(["bash", "-c", script, "sel", target], cwd=self.clone, env=self.env,
                              capture_output=True, text=True)

    def test_a_branch_gone_from_origin_is_refused_not_deployed(self):
        r = self.select("rehearsal")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("no longer on origin", r.stdout)

    def test_a_branch_on_origin_is_checked_out(self):
        r = self.select("main")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_commit_id_still_checks_out_detached(self):
        sha = subprocess.run(["git", "-C", self.clone, "rev-parse", "HEAD"], env=self.env,
                             capture_output=True, text=True, check=True).stdout.strip()
        r = self.select(sha)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)



GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null")

# Stands in for lib.sh in the copies of the airgap scripts below: the same names,
# but root is not required and everything lives under the test's folder.
FAKE_LIB = textwrap.dedent("""\
    APP_DIR="${APP_DIR:-$FAKE_ROOT/app}"
    DATA_DIR=$FAKE_ROOT/data
    WHEELS=$DATA_DIR/wheels
    SERVICE_USER=$(id -gn)
    say()  { echo "==> $*"; }
    warn() { echo "    WARNING: $*" >&2; }
    die()  { echo "DIE: $*" >&2; exit 3; }
    require_root() { :; }
    """)


def _run(cmd, **kw):
    return subprocess.run(cmd, check=True, env=GIT_ENV, capture_output=True, text=True, **kw)


@unittest.skipUnless(shutil.which("bash") and shutil.which("git") and shutil.which("sha256sum"),
                     "needs bash, git and sha256sum")
class TestUpdateFile(unittest.TestCase):
    """brcm-setup update --file (deploy/airgap/apply-file.sh, 2026-11-30): a release's
    update file is checked, unpacked inside the airgap folder and handed to the
    apply-kit.sh it carries; nothing else is trusted."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        root = os.path.dirname(os.path.dirname(HERE))
        # A copy of apply-file.sh next to the fake lib.sh, as ../photon/lib.sh.
        for rel, text in (("deploy/airgap/apply-file.sh",
                           open(os.path.join(root, "deploy/airgap/apply-file.sh"), encoding="utf-8").read()),
                          ("deploy/photon/lib.sh", FAKE_LIB)):
            path = os.path.join(self.tmp, "tools", rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        self.apply_file = os.path.join(self.tmp, "tools", "deploy/airgap/apply-file.sh")
        self.env = dict(GIT_ENV, FAKE_ROOT=self.tmp)
        self.carry = os.path.join(self.tmp, "carry")
        os.makedirs(self.carry)

    def kit(self, top="brcm-mcp-update-9.9", extra=None, sha=True):
        """A tar whose apply-kit.sh only says how it was called."""
        src = os.path.join(self.tmp, "src")
        shutil.rmtree(src, ignore_errors=True)
        os.makedirs(os.path.join(src, top))
        with open(os.path.join(src, top, "apply-kit.sh"), "w") as f:
            f.write('#!/usr/bin/env bash\necho "APPLY-KIT $(basename "$(dirname "$0")") args=[$*]"\n')
        os.chmod(os.path.join(src, top, "apply-kit.sh"), 0o755)
        with open(os.path.join(src, top, "KIT-INFO"), "w") as f:
            f.write("release: v9.9\n")
        names = [top] + (extra or [])
        tar = os.path.join(self.carry, top + ".tar")
        _run(["tar", "-C", src, "-cf", tar] + names)
        if sha:
            _run(["bash", "-c", f'sha256sum "{os.path.basename(tar)}" > "{os.path.basename(tar)}.sha256"'],
                 cwd=self.carry)
        return tar

    def apply(self, *args):
        return subprocess.run(["bash", self.apply_file] + list(args), env=self.env,
                              capture_output=True, text=True)

    def test_a_renamed_file_is_checked_by_its_own_hash(self):
        # Review P3-2: sha256sum -c checked the file the line names, not the one being applied.
        tar = self.kit()
        renamed = os.path.join(self.carry, "brcm-mcp-update-9.9 (1).tar")
        os.rename(tar, renamed)
        os.rename(tar + ".sha256", renamed + ".sha256")
        r = self.apply(renamed)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("APPLY-KIT", r.stdout)

    def test_a_checked_file_runs_the_apply_kit_it_carries_with_the_given_target(self):
        r = self.apply(self.kit(), "main")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("matches brcm-mcp-update-9.9.tar.sha256", r.stdout)
        self.assertIn("APPLY-KIT brcm-mcp-update-9.9 args=[main]", r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "data/airgap/brcm-mcp-update-9.9/KIT-INFO")))

    def test_a_file_that_does_not_match_its_sha256_is_not_unpacked(self):
        tar = self.kit()
        with open(tar, "ab") as f:
            f.write(b"\0" * 512)
        r = self.apply(tar)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("does not match", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "data/airgap/brcm-mcp-update-9.9")))

    def test_without_a_sha256_it_warns_and_goes_on(self):
        r = self.apply(self.kit(sha=False))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no brcm-mcp-update-9.9.tar.sha256", r.stderr)
        self.assertIn("APPLY-KIT", r.stdout)

    def test_a_path_outside_the_top_folder_is_refused(self):
        os.makedirs(os.path.join(self.tmp, "src"), exist_ok=True)
        with open(os.path.join(self.tmp, "stray"), "w") as f:
            f.write("x")
        tar = self.kit(extra=["../stray"])
        r = self.apply(tar)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("paths outside", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "data/airgap")))

    def test_a_bad_path_near_the_top_of_a_long_listing_is_refused(self):
        # PR #1100 / SC2337: the check piped the listing into 'grep -q'. grep stops at
        # the first hit, and on a listing longer than the pipe buffer printf then dies
        # of SIGPIPE; under pipefail that 141 read as "no hit" and the tar was let in.
        # A short tar (the test above) never shows it, so the bad name sits right
        # after the top folder (line 1 must be it -- TOP is read from there) and
        # 40,000 harmless names follow.
        top = "brcm-mcp-update-9.9"
        # "stray/x" has no "..": only the first check (names outside TOP) can refuse it, so a
        # pipe put back there is caught too (#1100 QA r2 N-1).
        for bad in ("../stray", top + "/../stray", "stray/x"):
            with self.subTest(bad=bad):
                tar = os.path.join(self.carry, top + ".tar")
                with tarfile.open(tar, "w", format=tarfile.GNU_FORMAT) as t:
                    for name in [top + "/apply-kit.sh", bad] + [f"{top}/f/{i:05d}" for i in range(40000)]:
                        t.addfile(tarfile.TarInfo(name))
                r = self.apply(tar)
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("paths outside", r.stderr)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "data/airgap")))

    def test_a_tar_that_is_not_an_update_file_is_refused(self):
        r = self.apply(self.kit(top="something-else"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("not an update file", r.stderr)

    def test_a_missing_file_or_no_argument_is_refused(self):
        self.assertIn("usage", self.apply().stderr)
        self.assertIn("no file", self.apply(os.path.join(self.tmp, "nope.tar")).stderr)

    def test_brcm_setup_hands_update_file_to_apply_file(self):
        text = open(os.path.join(os.path.dirname(os.path.dirname(HERE)), "deploy/ova/guest/brcm-setup"),
                    encoding="utf-8").read()
        self.assertIn('"$APP_DIR/deploy/airgap/apply-file.sh" "$@"', text)


@unittest.skipUnless(shutil.which("bash") and shutil.which("git") and os.geteuid() == 0,
                     "needs bash, git and root (apply-kit.sh gives the kit to root)")
class TestAReleaseKitDeploysItsTag(unittest.TestCase):
    """A release update file names its tag in KIT-TARGET; apply-kit.sh deploys that tag
    (fetched from the bundle) unless a branch is given, and a kit without one deploys main."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        root = os.path.dirname(os.path.dirname(HERE))
        origin, self.app = os.path.join(self.tmp, "origin"), os.path.join(self.tmp, "app")
        _run(["git", "init", "-q", "-b", "main", origin])
        _run(["git", "-C", origin, "commit", "-q", "--allow-empty", "-m", "one"])
        _run(["git", "clone", "-q", origin, self.app])
        # The VM's update.sh: here it only says what it was asked to deploy and whether that resolves.
        stub = os.path.join(self.app, "deploy/photon/update.sh")
        os.makedirs(os.path.dirname(stub))
        with open(stub, "w") as f:
            f.write('#!/usr/bin/env bash\necho "UPDATE [$*] $(git -C "$APP_DIR" rev-parse --verify --quiet "$1^{commit}" >/dev/null && echo resolves)"\n')
        os.chmod(stub, 0o755)
        _run(["git", "-C", origin, "commit", "-q", "--allow-empty", "-m", "two"])
        _run(["git", "-C", origin, "tag", "v9.9"])
        self.kit = os.path.join(self.tmp, "data/airgap/brcm-mcp-update-9.9")
        os.makedirs(os.path.join(self.kit, "wheels"))
        _run(["git", "-C", origin, "bundle", "create", os.path.join(self.kit, "brcm-mcp.bundle"), "--all"])
        shutil.copy(os.path.join(root, "deploy/airgap/apply-kit.sh"), self.kit)
        with open(os.path.join(self.kit, "lib.sh"), "w") as f:
            f.write(FAKE_LIB)
        with open(os.path.join(self.kit, "KIT-INFO"), "w") as f:
            f.write("release: v9.9\n")
        self.env = dict(GIT_ENV, FAKE_ROOT=self.tmp, APP_DIR=self.app)

    def apply(self, *args, target="v9.9"):
        if target:
            with open(os.path.join(self.kit, "KIT-TARGET"), "w") as f:
                f.write(target + "\n")
        elif os.path.exists(os.path.join(self.kit, "KIT-TARGET")):
            os.remove(os.path.join(self.kit, "KIT-TARGET"))
        _run(["bash", "-c", "find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS"],
             cwd=self.kit)
        return subprocess.run(["bash", os.path.join(self.kit, "apply-kit.sh")] + list(args), env=self.env,
                              capture_output=True, text=True)

    def test_the_kits_tag_is_deployed_and_resolves(self):
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("UPDATE [v9.9] resolves", r.stdout)

    def test_a_branch_given_wins_over_the_kits_tag(self):
        r = self.apply("main")
        self.assertIn("UPDATE [main]", r.stdout)

    def test_a_kit_without_a_target_deploys_main_as_before(self):
        r = self.apply(target=None)
        self.assertIn("UPDATE [main]", r.stdout)

    def test_options_go_to_update_sh_and_the_tag_stays_the_target(self):
        # Review P2-2: "--file F --skip-tests" deployed main with --skip-tests read as the branch.
        r = self.apply("--skip-tests")
        self.assertIn("UPDATE [v9.9 --skip-tests] resolves", r.stdout)

    def test_other_options_stop_before_anything_changes(self):
        before = _run(["git", "-C", self.app, "remote", "get-url", "origin"]).stdout
        for opt in ("--help", "--rollback"):
            r = self.apply(opt)
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertNotIn("UPDATE", r.stdout)
        self.assertEqual(_run(["git", "-C", self.app, "remote", "get-url", "origin"]).stdout, before)

    def test_a_file_for_another_python_stops_before_anything_changes(self):
        with open(os.path.join(self.kit, "KIT-PYTHON"), "w") as f:
            f.write("2.7\n")
        before = _run(["git", "-C", self.app, "remote", "get-url", "origin"]).stdout
        r = self.apply()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("Python 2.7", r.stderr)
        self.assertNotIn("UPDATE", r.stdout)
        self.assertEqual(_run(["git", "-C", self.app, "remote", "get-url", "origin"]).stdout, before)

    def test_a_file_for_this_python_goes_on(self):
        ver = subprocess.run(["python3", "-c", 'import sys; print("%d.%d" % sys.version_info[:2])'],
                             capture_output=True, text=True, check=True).stdout.strip()
        with open(os.path.join(self.kit, "KIT-PYTHON"), "w") as f:
            f.write(ver + "\n")
        self.assertIn("UPDATE [v9.9] resolves", self.apply().stdout)

    def test_a_failed_update_puts_origin_and_the_package_source_back(self):
        # Review P3-1: a refused or rolled-back update left an online VM fetching from the file.
        stub = os.path.join(self.app, "deploy/photon/update.sh")
        with open(stub, "w") as f:
            f.write('#!/usr/bin/env bash\necho "UPDATE failing"; exit 1\n')
        before = _run(["git", "-C", self.app, "remote", "get-url", "origin"]).stdout
        r = self.apply()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(_run(["git", "-C", self.app, "remote", "get-url", "origin"]).stdout, before)
        self.assertFalse(os.path.lexists(os.path.join(self.tmp, "data/wheels")))

    def test_a_successful_update_removes_older_kits(self):
        old = os.path.join(self.tmp, "data/airgap/brcm-mcp-update-9.8")
        os.makedirs(old)
        r = self.apply()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.isdir(self.kit))

    def test_a_changed_file_in_the_kit_stops_it(self):
        self.apply()   # writes SHA256SUMS
        with open(os.path.join(self.kit, "KIT-INFO"), "a") as f:
            f.write("tampered\n")
        r = subprocess.run(["bash", os.path.join(self.kit, "apply-kit.sh")], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("UPDATE", r.stdout)


class TestMakeUpdateRefusesWhatWouldBreakOnTheVm(unittest.TestCase):
    """make-update.sh builds wheels for one OS and Python; made elsewhere they install
    on the build PC and fail on the VM, offline, in the middle of an update."""

    def setUp(self):
        self.script = os.path.join(os.path.dirname(os.path.dirname(HERE)), "deploy/airgap/make-update.sh")

    def run_it(self, *args, **env):
        return subprocess.run(["bash", self.script] + list(args), env=dict(os.environ, **env),
                              capture_output=True, text=True)

    def test_a_tag_is_required(self):
        r = self.run_it()
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage", r.stderr)

    def test_it_runs_only_on_photon_5(self):
        try:
            osr = open("/etc/os-release", encoding="utf-8").read()
        except OSError:
            osr = ""
        if 'ID=photon' in osr and 'VERSION_ID=5.0' in osr:
            self.skipTest("this is Photon OS 5")
        r = self.run_it("v0.0-none")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Photon OS 5", r.stderr)

    def test_a_tag_this_clone_does_not_have_is_refused(self):
        # No fetch: these tests run offline inside update.sh (review P3-3).
        r = self.run_it("v0.0-no-such-tag", BRCM_KIT_ANY_OS="1", BRCM_KIT_NO_FETCH="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no tag", r.stderr)



class TestTheOvaImportsInTheVsphereClient(unittest.TestCase):
    """vSphere Client's "Deploy OVF Template" refuses an OVA with compressed disks
    (developer B, 2026-11-30); ovftool --compress makes exactly that kind."""

    def test_no_build_script_compresses_the_disks(self):
        root = os.path.dirname(os.path.dirname(HERE))
        for rel in ("deploy/ova/build-ova.sh", "deploy/runner/build-ova.sh"):
            path = os.path.join(root, rel)
            if not os.path.exists(path):   # the public snapshot carries deploy/ova only
                continue
            with self.subTest(script=rel):
                text = open(path, encoding="utf-8").read()
                self.assertIn("ovftool --shaAlgorithm=SHA256", text, rel)
                # Anywhere outside a comment: a continued line or a variable passes it on too.
                code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
                self.assertFalse([line for line in code if "--compress" in line], rel)


DEPLOY_OVA = os.path.join(HERE, "..", "ova", "deploy-ova.sh")
# OVF Tool 9.1.2: --machineOutput has no NetworkSection. The plain listing goes on long after "Networks:", so a reader
# that leaves early breaks the pipe and this stub fails as the real one did.
FAKE_OVFTOOL = textwrap.dedent("""\
    #!/usr/bin/env bash
    case "$*" in
      *--machineOutput*) [[ -n ${OLD_OVFTOOL:-} ]] && printf '<NetworkSection>\\n<Name>%s</Name>\\n</NetworkSection>\\n' "$OVA_NET"
                         printf 'RESULT\\n+ SUCCESS\\n' ;;
      *--powerOn*)       printf '%s\\n' "$@" > "$DEPLOYED"; echo Completed successfully ;;
      *vi://*/host/)     printf 'Error: Found wrong kind of object. Possible completions are:\\n  cluster01/\\n' ;;
      *vi://*)           printf 'Possible completions are:\\n  dc01/\\n' ;;
      *) printf 'OVF version: 1.0\\nName: brcm\\n\\nNetworks:\\n  Name:        %s\\n  Description: The network\\n\\n' "$OVA_NET"
         for i in $(seq 20000); do echo "  Property $i: some text to fill the pipe" || exit 1; done ;;
    esac
    """)


@unittest.skipUnless(shutil.which("bash") and shutil.which("openssl") and os.path.exists(DEPLOY_OVA), "needs bash, openssl and deploy/ova")
class TestNoProductYet(unittest.TestCase):
    """12-30: a VM deployed with the product fields blank went back to the old version at every update -- its service has nothing to serve."""

    def run_block(self, settings, healthy=False, code="2"):
        with open(os.path.join(HERE, "update.sh"), encoding="utf-8") as fh:
            text = fh.read()
        block = text[text.index("# --- health ("):]
        with tempfile.TemporaryDirectory() as tmp:
            env = os.path.join(tmp, "env")
            with open(env, "w") as fh:
                fh.write(settings)
            stubs = (f'ENV_FILE="$1" NEW=abc1234 VENV={tmp} APP_DIR={tmp}\nmkdir -p {tmp}/bin; printf "#!/bin/sh\\nexit 0\\n" > {tmp}/bin/python; chmod +x {tmp}/bin/python\n'
                     f'wait_healthy() {{ {"true" if healthy else "false"}; }}\nsystemctl() {{ echo {code}; }}\njournalctl() {{ :; }}\nloaded_products() {{ echo p; }}\n'
                     'restore() { echo RESTORED; }\nlog_deploy() { echo "LOGGED $1"; }\n')
            return subprocess.run(["bash", "-c", 'set -euo pipefail\nsource "$LIB"\n' + stubs + block, "_", env], env=dict(os.environ, LIB=LIB), capture_output=True, text=True, timeout=60)

    def test_it_stays_updated(self):
        for settings in ("VC_HOST=\nNSX_HOST=\nOPS_HOST=\nLOGS_HOST=auto\n", "#VC_HOST=vc.lab\nLOGS_HOST=AUTO\n", 'VC_HOST=""\n', ""):
            with self.subTest(settings=settings):
                r = self.run_block(settings)
                self.assertEqual((r.returncode, "LOGGED ok" in r.stdout, "RESTORED" in r.stdout), (0, True, False), r.stdout + r.stderr)
                self.assertIn("brcm-setup infra add", r.stdout)

    def test_any_other_failed_start_goes_back(self):
        # A product that is set up and does not come up, or a gateway that ended some other way.
        cases = [(f"VC_HOST=\nLOGS_HOST=auto\n{key}=x.lab\n", "2") for key in ("VC_HOST", "NSX_HOST", "OPS_HOST", "API_HOST", "AVI_HOST", "NI_HOST", "VDEFEND_HOST", "LOGS_HOST", "LOGS_OPS_HOST")]
        for settings, code in cases + [("VC_HOST=\n", "1"), ("VC_HOST=\n", "")]:
            with self.subTest(settings=settings, code=code):
                r = self.run_block(settings, code=code)
                self.assertEqual((r.returncode, "LOGGED failed-health" in r.stdout, "RESTORED" in r.stdout), (1, True, True), r.stdout + r.stderr)

    def test_one_that_answers_is_served_whatever_the_file_says(self):
        # Logs through its own Operations account, a key with a space before it: the gateway reads more ways than no_product does.
        r = self.run_block(" VC_HOST = vc.lab\n", healthy=True)
        self.assertEqual((r.returncode, "Serving abc1234" in r.stdout, "infra add" in r.stdout), (0, True, False), r.stdout + r.stderr)

    def test_the_keys_are_the_gateways(self):
        with open(os.path.join(HERE, "..", "..", "gateway", "src", "brcm_mcp", "backends.py"), encoding="utf-8") as fh:
            hosts = set(re.findall(r'host_env="(\w+)"', fh.read()))
        with open(LIB, encoding="utf-8") as fh:
            keys = set(re.search(r"no_product\(\) \{.*?for key in ([\w ]+);", fh.read(), re.S)[1].split())
        self.assertEqual(keys, hosts | {"OPS_HOST", "LOGS_OPS_HOST"})


class TestDeployOva(unittest.TestCase):
    """deploy-ova.sh start to end with ovftool, ping, curl and getent stubbed; the products are a TLS server on 127.0.0.1."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bin_ = os.path.join(self.tmp, "bin")
        os.makedirs(bin_)
        for name, body in (("ovftool", FAKE_OVFTOOL), ("ping", "#!/bin/sh\nexit 1\n"), ("getent", "#!/bin/sh\nexit 2\n"),
                           ("curl", "#!/bin/sh\necho '{\"status\":\"ok\"}'\n")):
            path = os.path.join(bin_, name)
            with open(path, "w") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.ova = os.path.join(self.tmp, "x.ova")
        open(self.ova, "w").close()
        self.deployed = os.path.join(self.tmp, "deployed")

    def deploy(self, products="", net="seg-test", stdin=None, **env):
        conf = os.path.join(self.tmp, "deploy.env")
        with open(conf, "w") as fh:
            fh.write("VC_SERVER=vc.lab\nVC_USER=u\nDATACENTER=dc01\nCLUSTER=cluster01\nDATASTORE=ds\nNETWORK=target\n"
                     f"VM_NAME=vm\nFQDN=vm.lab\nIP=192.0.2.9\n{products}")
        full = dict(os.environ, PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"], OVA_NET=net,
                    DEPLOYED=self.deployed, **{"OVA": self.ova, "VC_PASSWORD": "vcpw", "ROOT_PASSWORD": "rootpw-12", **env})
        r = subprocess.run(["bash", DEPLOY_OVA, conf], env=full, capture_output=True, text=True, timeout=120, input=stdin or "")
        return r, r.stdout + r.stderr

    def args(self):
        with open(self.deployed) as fh:
            return fh.read().splitlines()

    def test_the_network_is_read_from_an_ovf_tool_9_and_the_vm_is_deployed(self):
        for net, old in (("seg-test", ""), ("VM Network", ""), ("VM Network", "1")):      # 9.x, 9.x, 4.x
            with self.subTest(net=net, old=old):
                r, text = self.deploy("PRODUCT_VC_HOST=vc9.lab\nPRODUCT_VC_USER=ro\n", net=net, YES="1", OLD_OVFTOOL=old, PRODUCT_VC_PASSWORD="x",
                                      SKIP_LOGIN_CHECK="1")
                self.assertEqual(r.returncode, 0, text)
                self.assertIn("endpoint answers", text)
                self.assertIn(f"--net:{net}=target", self.args())

    def test_with_no_product_it_waits_for_ssh_and_says_what_is_next(self):
        # 12-30: a good VM with the product fields blank ended in five minutes of waiting and a warning.
        with open(os.path.join(self.tmp, "bin", "timeout"), "w") as fh:
            fh.write('#!/bin/sh\nexit "${PORT_22:-0}"\n')
        os.chmod(fh.name, 0o755)
        for env, rc, said, unsaid in (({}, 0, "SSH answers", "[WARN]"), ({"PORT_22": "1"}, 1, "SSH (22) does not answer", "brcm-setup infra add")):
            with self.subTest(env=env):
                r, text = self.deploy(YES="1", WAIT_SECS="5", **env)
                self.assertEqual(r.returncode, rc, text)
                self.assertIn(said, text)
                self.assertNotIn(unsaid, text.replace("[WARN]\033[0m vm.lab is not in DNS", ""))
                self.assertNotIn("endpoint answers", text)
                self.assertEqual("ssh -t root@192.0.2.9 brcm-setup infra add" in text, rc == 0)       # without a terminal it asks nothing and stops
        r, text = self.deploy("SSH_ENABLED=false\n", YES="1", PORT_22="1")
        self.assertEqual(r.returncode, 0, text)
        self.assertIn("on the VM console in vCenter and run: brcm-setup infra add", text)

    def test_no_network_name_says_so_instead_of_ending_without_a_word(self):
        r, text = self.deploy(net="", YES="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot read the network name", text)
        self.assertFalse(os.path.exists(self.deployed))

    def test_a_missing_ova_and_a_missing_answer_are_said(self):
        # QA of #1265: both ended without a word.
        r, text = self.deploy(YES="1", OVA="")
        if not [n for n in os.listdir(os.path.join(HERE, "..", "..")) if n == "dist"]:
            self.assertEqual(r.returncode, 1)
            self.assertIn("no OVA in dist/", text)
        r, text = self.deploy(stdin="")                         # no YES=1 and nobody to answer "Deploy?"
        self.assertEqual(r.returncode, 1)
        self.assertRegex(text, r"stopped at line \d+ \(exit 1\)")
        r, text = self.deploy(stdin="", ROOT_PASSWORD="")       # inside ask(), where the trap does not reach
        self.assertEqual(r.returncode, 1)
        self.assertIn("no answer for", text)
        self.assertFalse(os.path.exists(self.deployed))

    def products(self, nsx=200, ops=200, location=""):
        import http.server
        import ssl
        import threading
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self):
                self.rfile.read(int(self.headers.get("content-length") or 0))
                seen.append((self.command, self.path))
                status = {"/api/v1/node/version": nsx, "/suite-api/api/auth/token/acquire": ops, "/api/session": 201}.get(self.path, 200)
                body = b'{"token": "t"}' if "suite-api" in self.path else b'"t"'
                self.send_response(status)
                if location:
                    self.send_header("location", location)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = do_DELETE = answer

            def log_message(self, *args):
                pass
        cert, key = os.path.join(self.tmp, "c.pem"), os.path.join(self.tmp, "k.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "2",
                        "-subj", "/CN=localhost"], check=True, capture_output=True)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        at = f"127.0.0.1:{server.server_address[1]}"
        conf = "".join(f"PRODUCT_{p}_HOST={at}\nPRODUCT_{p}_USER=acc-{p}\n" for p in ("VC", "NSX", "OPS"))
        pw = {f"PRODUCT_{p}_PASSWORD": f"Secret-{p}-pw" for p in ("VC", "NSX", "OPS")}
        return conf, pw, seen

    def test_accounts_that_work_are_tried_once_each_and_deployed(self):
        conf, pw, seen = self.products()
        r, text = self.deploy(conf, YES="1", **pw)
        self.assertEqual(r.returncode, 0, text)
        self.assertEqual(text.count("logged in"), 3 + 1)          # and the closing line that names brcm-setup check
        self.assertEqual(sorted(seen), [("DELETE", "/api/session"), ("GET", "/api/v1/node/version"), ("POST", "/api/session"),
                                        ("POST", "/suite-api/api/auth/token/acquire"), ("POST", "/suite-api/api/auth/token/release")])
        for value in pw.values():
            self.assertNotIn(value, text)

    def test_a_refused_account_makes_no_vm_unless_the_operator_says_so(self):
        conf, pw, _ = self.products(nsx=403)
        for stdin, env, made in ((None, {"YES": "1"}, False), ("n\n", {}, False), ("\n", {}, False), ("y\ny\n", {}, True),
                                 (None, {"YES": "1", "SKIP_LOGIN_CHECK": "1"}, True)):
            with self.subTest(stdin=stdin, env=env):
                if os.path.exists(self.deployed):
                    os.remove(self.deployed)
                r, text = self.deploy(conf, stdin=stdin, **env, **pw)
                self.assertEqual(os.path.exists(self.deployed), made, text)
                self.assertEqual(r.returncode, 0 if made else 1, text)
                if "SKIP_LOGIN_CHECK" not in env:
                    self.assertIn("NSX", text)
                    self.assertIn("refused acc-NSX (HTTP 403)", text)

    def test_a_redirect_is_not_a_login_and_is_not_followed(self):
        conf, pw, seen = self.products(nsx=302, ops=302, location="/login")
        r, text = self.deploy(conf, YES="1", **pw)
        self.assertEqual(r.returncode, 0, text)
        self.assertEqual(text.count("HTTP 302, could not tell"), 2, text)
        self.assertNotIn("/login", [path for _, path in seen])

    def test_a_product_not_reached_from_here_does_not_stop_the_deployment(self):
        r, text = self.deploy("PRODUCT_NSX_HOST=127.0.0.1:1\nPRODUCT_NSX_USER=a\n", YES="1", PRODUCT_NSX_PASSWORD="Secret-x")
        self.assertEqual(r.returncode, 0, text)
        self.assertIn("could not be reached from here", text)


if __name__ == "__main__":
    unittest.main()


# The deploy's offline tests (lib.sh run_tests): a stub python that records each suite's start and end and
# fails the suite named in FAKE_FAIL, so the lanes are checked without running the real suites.
SUITE_PYTHON = textwrap.dedent("""\
    #!/usr/bin/env bash
    name=$(basename "$(dirname "$PWD")")
    [[ $PWD == */deploy/photon ]] && name=ask
    [[ $PWD == */gateway/tests ]] && name=gateway
    echo "start $name $(date +%s.%N)" >> "$TRACE"
    sleep "${FAKE_SLEEP:-0}"
    echo "end $name $(date +%s.%N)" >> "$TRACE"
    [[ $name != "${FAKE_FAIL:-}" ]]
    """)

SUITES = ["gateway", "vcenter-mcp", "nsx-mcp", "vcf-ops-mcp", "vcf-logs-mcp", "avi-mcp", "ni-mcp", "vdefend-mcp", "ask"]


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestRunTestsLanes(unittest.TestCase):
    """Two lanes when memory allows, one otherwise; every suite runs either way and any failure fails the deploy
    (12-14, #1063: the offline tests were ~26 of a deploy's ~30 minutes on 159)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ["gateway/tests", "deploy/photon"] + [f"servers/{s}/tests" for s in SUITES[1:-1]]:
            os.makedirs(os.path.join(self.tmp, d))
        os.makedirs(os.path.join(self.tmp, "venv", "bin"))
        py = os.path.join(self.tmp, "venv", "bin", "python")
        with open(py, "w") as fh:
            fh.write(SUITE_PYTHON)
        os.chmod(py, 0o755)
        self.trace = os.path.join(self.tmp, "trace")
        # Two CPUs whatever runs this: it runs inside a deploy's own test step, on 1-vCPU boxes too (QA #1066 P1).
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, "nproc"), "w") as fh:
            fh.write("#!/usr/bin/env bash\necho 2\n")
        os.chmod(os.path.join(self.bin, "nproc"), 0o755)

    def run_tests(self, **env):
        script = textwrap.dedent("""\
            set -euo pipefail
            source "$LIB"
            VENV=$TMPD/venv APP_DIR=$TMPD
            if ! run_tests; then echo "CALLER-SAW-FAILURE"; exit 3; fi
            echo "CALLER-SAW-SUCCESS"
            """)
        # The switches the operator may have set for the deploy this runs in are not this test's (QA #1066 P1).
        full = dict(os.environ, LIB=LIB, TMPD=self.tmp, TRACE=self.trace, BRCM_TEST_LOG_DIR=self.tmp,
                    BRCM_TEST_PARALLEL="auto", PATH=self.bin + os.pathsep + os.environ["PATH"])
        full.update(env)
        done = subprocess.run(["bash", "-c", script], env=full, capture_output=True, text=True, timeout=60)
        events = []
        if os.path.exists(self.trace):
            with open(self.trace) as fh:
                lines = fh.read().splitlines()
            for line in lines:
                kind, name, when = line.split()
                events.append((kind, name, float(when)))
            os.remove(self.trace)
        return done, events

    def test_two_lanes_run_every_suite_at_the_same_time(self):
        done, events = self.run_tests(BRCM_TEST_PARALLEL_MIN_MB="0", FAKE_SLEEP="0.3")
        self.assertIn("CALLER-SAW-SUCCESS", done.stdout, done.stderr)
        self.assertIn("two lanes", done.stdout)
        self.assertEqual(sorted(n for k, n, _ in events if k == "end"), sorted(SUITES))
        # Its logs stay in its own folder: this test runs during a real deploy's test step (12-14).
        self.assertEqual(len([f for f in os.listdir(self.tmp) if f.startswith("brcm-test-")]), len(SUITES))
        when = {(k, n): t for k, n, t in events}
        # vCenter and Ops open their lanes and overlap; gateway waits for vCenter in its lane (with the real
        # times, 367 s against Ops' 222 s, the two largest suites never overlap).
        self.assertLess(when[("start", "vcf-ops-mcp")], when[("end", "vcenter-mcp")])
        self.assertGreaterEqual(when[("start", "gateway")], when[("end", "vcenter-mcp")])

    def test_one_lane_when_memory_is_short_or_it_is_turned_off(self):
        one_cpu = os.path.join(self.tmp, "one")
        os.makedirs(one_cpu)
        with open(os.path.join(one_cpu, "nproc"), "w") as fh:
            fh.write("#!/usr/bin/env bash\necho 1\n")
        os.chmod(os.path.join(one_cpu, "nproc"), 0o755)
        for env in ({"BRCM_TEST_PARALLEL_MIN_MB": "99999999"}, {"BRCM_TEST_PARALLEL": "off", "BRCM_TEST_PARALLEL_MIN_MB": "0"},
                    {"BRCM_TEST_PARALLEL_MIN_MB": "0", "PATH": one_cpu + os.pathsep + os.environ["PATH"]}):
            with self.subTest(env=env):
                done, events = self.run_tests(**env)
                self.assertIn("one lane", done.stdout)
                self.assertIn("CALLER-SAW-SUCCESS", done.stdout)
                self.assertEqual([n for k, n, _ in events if k == "start"], SUITES)

    def test_a_failed_suite_fails_the_deploy_and_the_rest_still_run(self):
        for env in ({"BRCM_TEST_PARALLEL_MIN_MB": "0"}, {"BRCM_TEST_PARALLEL": "off"}):
            for fail in ("vcenter-mcp", "gateway", "vcf-ops-mcp", "nsx-mcp", "ask"):
                with self.subTest(env=env, fail=fail):
                    done, events = self.run_tests(FAKE_FAIL=fail, **env)
                    self.assertIn("CALLER-SAW-FAILURE", done.stdout)
                    self.assertIn(f"{fail} tests failed", done.stderr)
                    self.assertEqual(sorted(n for k, n, _ in events if k == "end"), sorted(SUITES))
