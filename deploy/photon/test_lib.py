"""lib.sh's install steps report failure to an "if !" caller (deploy/photon/lib.sh).

    cd deploy/photon && python3 -m unittest test_lib -v

update.sh runs `if ! (pip_install && check_venv)`. Inside "if !" bash turns
set -e off for every function called there, so a failed pip install used to
run on and pip_install returned ensure_fts5's 0: the deploy went ahead on a
half-installed venv (review 2026-10-16). These run the real lib.sh in bash
against a stub venv whose pip fails where the case says.
"""
import os
import shutil
import subprocess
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

if __name__ == "__main__":
    unittest.main()
