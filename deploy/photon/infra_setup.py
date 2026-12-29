"""brcm-setup infra -- register the VMware infrastructures this gateway answers for.

    brcm-setup infra add                 interactive: pick 1 VCF 9.x / 2 VCF 5.x / 3 vSphere 8.0 / 4 vSphere 7.0
    brcm-setup infra add --dry-run       the keys that would change, no network (secrets as "(설정됨, N자)")
    brcm-setup infra add ... --swap-primary [--ops-host H]   a newer VCF takes the primary's place
    brcm-setup infra add --type 3|4 ... --disable-ops        vSphere primary where Operations is (VVF unsupported)
    brcm-setup infra list                each registered infrastructure, its hosts, which account keys are set
    brcm-setup infra remove <name>       shows the keys it would change, then asks (--yes to skip)
    brcm-setup infra add --type 5        Avi Load Balancer (AVI_*): signs in before anything is written
    brcm-setup infra add --type 6        VCF Operations for Networks (NI_*): the same
    brcm-setup infra remove avi | ni     empties that product's keys (its tools leave at the next restart)

Non-interactive (tests, automation): every answer has a flag. Passwords never do -- a value on the
command line lands in the shell history, `ps` and the audit log. They come from a hidden prompt or
from an environment variable whose NAME is given (--ops-password-env OPS_PW, after `read -rs OPS_PW`).

Why a wizard: the admin (2026-11-17) wants the customer's first registration to be "pick the
product, answer its questions", not a hand-edited env file. Each type maps onto keys the gateway
already reads -- nothing here is read by the gateway that it did not read before, except the
informational keys (BRCM_PRIMARY_VERSION, BRCM_PRIMARY_SDDC, FLEET_LEGACY_<n>_VERSION,
FLEET_SDDC_<n>_VERSION: what the operator chose, kept so a later check can compare it):

  1 VCF 9.x     OPS_*, one read-only SSO account as VC_USER/PASSWORD and NSX_USER/PASSWORD, VC_HOST/
                NSX_HOST of the management domain from SDDC Manager (asked by hand when that fails),
                BRCM_PRIMARY_PLATFORM=vcf, BRCM_PRIMARY_SDDC
  2 VCF 5.x     the same, with VC_HOST/USER/PASSWORD asked; NSX_HOST from SDDC Manager if found
  3/4 vSphere   the first infrastructure: VC_*, BRCM_PRIMARY_PLATFORM=legacy, no OPS/NSX/LOGS;
                afterwards: FLEET_LEGACY_VCENTERS + FLEET_LEGACY_<n>_USER/PASSWORD/VERSION
  a second VCF  appended to FLEET_SDDC_MANAGERS (the fleet finds its domains); Operations stays one.
                The primary VCF is the newest (admin, 2026-11-17): a VCF newer than the primary is
                offered the primary's place -- shown, then asked (--swap-primary). Only VCF and VCF
                change places: the new one takes VC_*/NSX_*/BRCM_PRIMARY_*, the old primary's SDDC
                Manager joins FLEET_SDDC_MANAGERS, and Operations may follow (asked; --ops-host).
                Legacy vCenters never move.

VVF (a vSphere primary with an Operations beside it) is not supported yet (admin, 2026-11-17, review
R706r3): the gateway reads an OPS_HOST beside a vCenter as a VCF. A vSphere registered as the primary
where Operations (or a Logs host) is configured turns those off -- their lines commented out, not
deleted, so the values can come back -- only after it is shown and confirmed (--disable-ops);
otherwise nothing changes.

The primary VCF's SDDC Manager is NOT put in FLEET_SDDC_MANAGERS (review R706, admin 2026-11-17):
everything listed there is signed in to at every start and its /v1/credentials read -- the
admin-grade vCenter and NSX passwords SDDC Manager keeps -- where the admin asked for one read-only
SSO account. Its SDDC account is used once, for discovery, and not stored. The known cost: the
gateway knows only the primary VCF's management domain (R706r2-3). A second VCF has no other way to
its domains' accounts, so it goes in the fleet list.

Which infrastructure is the primary is the gateway's rule: the one VC_HOST names (infra.py). Without
VC_HOST there is none, even beside an Operations: the gateway mounts no vCenter then and builds no
fleet copy, so a legacy or second VCF added there answered nothing (R706r2-2). The wizard never
guesses the primary from the order of a list.

What the wizard does not do (admin, 2026-11-17): move the primary vCenter into a legacy place, or
raise a legacy vCenter to primary when the primary goes. Both meant handing accounts between keys,
and each fix of that re-created R706-4 elsewhere (R706r2-1, R706r2-2). It stops, changes nothing and
says which keys to edit or which commands to run. For the same reason nothing that changes VC_USER/
VC_PASSWORD goes ahead while a legacy vCenter borrows them (set_vc_account).

The SDDC Manager is read with the fleet's own client (brcm_mcp.fleet.SddcManager: token, paging, TLS)
-- only its list calls, never /v1/credentials. Hosts go through the fleet's host rule
(fleet._legacy_host), so a value the wizard accepts is one the gateway reads the same way, and a host
already in the file is only ever shown through that rule: an item the fleet refuses may be a URL with
a password in it.

Secrets: never printed, logged or put in an error -- a failed call's text is masked with every
password the run has seen. The env file is replaced atomically (temp file in the same directory,
then rename) with its owner and mode kept.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    from brcm_mcp import fleet
except ImportError:  # run from a clone without the venv: the gateway's source is next door
    sys.path.insert(0, os.path.join(HERE, "..", "..", "gateway", "src"))
    from brcm_mcp import fleet  # noqa: E402

DEFAULT_ENV = "/etc/brcm-mcp/brcm-mcp.env"
# brcm-setup restarts the service (restart_healthy, which re-owns the state directory first) on this code.
RESTART = 10
INTERRUPTED = 130
TIMEOUT = 15.0                    # one request
DISCOVERY_TIMEOUT = TIMEOUT * 4   # the whole SDDC Manager read: a login and four lists
# A value the dry run cannot know without the network: shown, never written (a dry run writes nothing).
PENDING = "\0pending"
# A change that comments a key's lines out instead of deleting them: the value stays in the file to be
# brought back (VVF not supported, admin 2026-11-17 -- Operations is turned off, not thrown away).
COMMENT = "\0comment"
LIST_KEYS = ("FLEET_SDDC_MANAGERS", "FLEET_LEGACY_VCENTERS")
OPS_KEYS = ("HOST", "USER", "PASSWORD")


@dataclass(frozen=True)
class Kind:
    number: str
    key: str            # what the *_VERSION keys hold
    label: str
    vcf: bool
    vcenter_major: int  # the vCenter release this type ships (VCF 5 pairs with vCenter 8: infra.VCF_GENERATION)
    vcenter_minor: Optional[int]
    sddc_major: Optional[int]


KINDS = (
    Kind("1", "vcf-9", "VCF 9.x", True, 9, None, 9),
    Kind("2", "vcf-5", "VCF 5.x", True, 8, None, 5),
    Kind("3", "vsphere-8.0", "vSphere 8.0", False, 8, 0, None),
    Kind("4", "vsphere-7.0", "vSphere 7.0", False, 7, 0, None),
)
BY_KEY = {k.key: k for k in KINDS}


def kind_of(text: str) -> Optional[Kind]:
    t = (text or "").strip().lower().replace(" ", "")
    for k in KINDS:
        if t in (k.number, k.key, k.label.lower().replace(" ", "")):
            return k
    return None


def is_secret(key: str) -> bool:
    return key.endswith("PASSWORD") or "TOKEN" in key or "SECRET" in key


# Characters that end a line for str.splitlines() or for systemd, or that no env value may hold: the
# file is split on "\n" only, so any of these inside a value would cut it or move the rest elsewhere.
BREAKS = "\r\n\x0b\x0c\x1c\x1d\x1e\x85  \0"


# ---------------------------------------------------------------- env file
def parse_value(raw: str) -> str:
    """One EnvironmentFile value, decoded as systemd does -- the same rules as the gateway's
    server.parse_env_value (copied: importing server loads fastmcp; test_infra_setup compares the two)."""
    value = raw.strip()
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "'":
            end = value.find("'", i + 1)
            if end < 0:
                end = len(value)
            out.append(value[i + 1:end])
            i = end + 1
        elif ch == '"':
            i += 1
            while i < len(value) and value[i] != '"':
                if value[i] == "\\" and i + 1 < len(value):
                    nxt = value[i + 1]
                    out.append(nxt if nxt in '"\\`$' else "\\" + nxt)
                    i += 2
                else:
                    out.append(value[i])
                    i += 1
            i += 1
        elif ch == "\\" and i + 1 < len(value):
            out.append(value[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_PLAIN = re.compile(r"[A-Za-z0-9@._:,/+=%-]*")


def encode(key: str, value: str) -> str:
    """The text after "KEY=". Secrets are always quoted, as lib.sh quote_env does for first boot:
    a password with a space, '#', '$' or a quote must come back verbatim. Other values only when they
    need it (a DOMAIN\\user name has a backslash, which systemd reads as an escape unquoted)."""
    if not is_secret(key) and _PLAIN.fullmatch(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    v = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'"{v}"'


# "VC_HOST = a" and "  VC_USER=b" are definitions too: systemd and the gateway's load_env_file both strip
# the key, so a line this missed stayed beside the one written and one of the two won (review R706-7).
_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_COMMENTED = re.compile(r"^#([A-Z][A-Z0-9_]*)=")


def _key(line: str) -> Optional[str]:
    m = _LINE.match(line)
    return m.group(1) if m else None


class EnvFile:
    """The env file's lines and the changes asked of them. Nothing is written until save()."""

    def __init__(self, path: str):
        self.path = path
        with open(path, encoding="utf-8", newline="") as handle:
            self.text = handle.read()
        self.lines = self._split(self.text)
        self.changes: Dict[str, Optional[str]] = {}     # key -> new value, None = delete the line
        for key in self.keys():
            if is_secret(key):
                remember(self.current(key) or "")
        for line in self.lines:
            # A password the wizard commented out is still one to mask.
            m = _COMMENTED.match(line)
            if m and is_secret(m.group(1)):
                remember(parse_value(line[len(m.group(0)):]))

    @staticmethod
    def _split(text: str) -> List[str]:
        # Not splitlines(): it also breaks on \x0b \x0c \x85  ..., which a quoted password may hold --
        # the second edit then cut it in two (review R706-6). A CRLF file is written back with LF.
        lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
        if lines and lines[-1] == "":
            lines.pop()
        return lines

    def current(self, key: str) -> Optional[str]:
        """The value as written (None = no line). The last line wins, as with systemd."""
        found = None
        for line in self.lines:
            m = _LINE.match(line)
            if m and m.group(1) == key:
                found = parse_value(m.group(2))
        return found

    def get(self, key: str) -> str:
        if key in self.changes:
            value = self.changes[key]
            return "" if value in (None, COMMENT) else value
        return self.current(key) or ""

    def comment_out(self, key: str) -> None:
        if self.current(key) is not None:
            self.changes[key] = COMMENT

    def set(self, key: str, value: str) -> None:
        if self.current(key) == value and self._single(key):
            self.changes.pop(key, None)
        else:
            self.changes[key] = value

    def delete(self, key: str) -> None:
        if self.current(key) is None:
            self.changes.pop(key, None)
        else:
            self.changes[key] = None

    def keys(self) -> List[str]:
        return [k for k in map(_key, self.lines) if k]

    def _single(self, key: str) -> bool:
        return sum(1 for line in self.lines if _key(line) == key) == 1 and \
            next(ln for ln in self.lines if _key(ln) == key).startswith(f"{key}=")

    def render(self) -> str:
        lines = list(self.lines)
        for key, value in self.changes.items():
            if value is None:
                lines = [ln for ln in lines if _key(ln) != key]
                continue
            if value == PENDING:
                raise RuntimeError("a dry-run placeholder cannot be written")
            if value == COMMENT:
                lines = [f"#{ln.lstrip()}" if _key(ln) == key else ln for ln in lines]
                continue
            new = f"{key}={encode(key, value)}"
            own = [i for i, ln in enumerate(lines) if _key(ln) == key]
            if own:
                # One line per key: the gateway's load_env_file keeps the first, systemd the last.
                lines[own[0]] = new
                for i in reversed(own[1:]):
                    del lines[i]
                continue
            commented = [i for i, ln in enumerate(lines) if (_COMMENTED.match(ln) or [None, None])[1] == key]
            if commented:
                lines[commented[0]] = new
                continue
            lines.insert(self._anchor(lines, key), new)
        return "\n".join(lines) + "\n"

    @staticmethod
    def _anchor(lines: List[str], key: str) -> int:
        """Where a key no line names goes: after the last line of its group, so FLEET_LEGACY_3_USER sits
        with the other legacy keys and not at the end of a 300-line file."""
        group = next((g for g in ("FLEET_LEGACY_", "FLEET_SDDC_", "BRCM_PRIMARY_") if key.startswith(g)), None)
        if group:
            hits = [i for i, ln in enumerate(lines)
                    if (_key(ln) or (_COMMENTED.match(ln) or [None, ""])[1] or "").startswith(group)]
            if hits:
                return hits[-1] + 1
        return len(lines)

    def describe(self) -> List[str]:
        """"KEY: old -> new" per change. Secrets as presence and length; hosts only as the fleet reads them."""
        def show(key: str, value: Optional[str], gone: str) -> str:
            if value is None:
                return gone
            if value == PENDING:
                return "(저장할 때 SDDC Manager 에서 읽음)"
            if value == COMMENT:
                return "(주석 처리 -- 줄과 값은 남음)"
            if value == "":
                return "(비어 있음)"
            if is_secret(key):
                return f"(설정됨, {len(value)}자)"
            if key in LIST_KEYS:
                return shown_list(value)
            if key.endswith("_HOST") or key == "BRCM_PRIMARY_SDDC":
                return shown(value)
            return value
        return [f"{key}: {show(key, self.current(key), '(없음)')} -> {show(key, new, '(줄 지움)')}"
                for key, new in sorted(self.changes.items())]

    def save(self) -> None:
        real = os.path.realpath(self.path)
        st = os.stat(real)
        # Others never need the file: the service reads it as root (EnvironmentFile) or by its group.
        mode = stat.S_IMODE(st.st_mode) & ~0o007
        text = self.render()
        fd, tmp = tempfile.mkstemp(prefix=".brcm-mcp.env.", dir=os.path.dirname(real))
        try:
            os.fchmod(fd, 0o600)                  # nobody else may read the half-written copy
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            if (st.st_uid, st.st_gid) != (os.getuid(), os.getgid()):
                os.chown(tmp, st.st_uid, st.st_gid)
            os.chmod(tmp, mode)
            with open(real, encoding="utf-8", newline="") as handle:
                if handle.read() != self.text:
                    raise RuntimeError(f"{real} 이 그 사이 다른 곳에서 바뀌었습니다 -- 아무것도 쓰지 않았습니다. 다시 실행하세요")
            os.replace(tmp, real)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        try:
            dfd = os.open(os.path.dirname(real), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        self.text, self.lines, self.changes = text, self._split(text), {}


# ---------------------------------------------------------------- hosts as the gateway reads them
def host_of(text: str) -> Optional[str]:
    """The fleet's host rule: scheme, port and path off; a login, a space or ';' refuses the whole item."""
    host = fleet._legacy_host(text or "")
    return host or None


NOT_A_HOST = "(호스트 이름이 아님 -- 값은 표시하지 않음)"


def shown(value: str) -> str:
    """A host from the file, for the screen. A value the rule refuses is not shown: it may hold a login."""
    if not (value or "").strip():
        return ""
    return host_of(value) or NOT_A_HOST


def shown_list(raw: str) -> str:
    return ",".join(host_of(x) or (f"(자리 {n}: 호스트 아님)" if x else "") for n, x in enumerate(places(raw), 1))


def same(a: str, b: str) -> bool:
    return bool(a and b) and fleet._same_host(a, b)


def places(raw: str) -> List[str]:
    """The comma places as the fleet counts them: empty places keep their number, trailing ones are none."""
    items = [x.strip() for x in (raw or "").split(",")]
    while items and not items[-1]:
        items.pop()
    return items


def ops(env: EnvFile, half: str) -> str:
    """OPS_<half> as the gateway reads it: API_<half> first (fleet._ops_env, backends.apply_env_aliases)."""
    return env.get(f"API_{half}") or env.get(f"OPS_{half}")


def platform(env: EnvFile) -> str:
    raw = env.get("BRCM_PRIMARY_PLATFORM").strip().lower()
    return "legacy" if raw in ("legacy", "레거시", "vsphere") else "vcf" if raw == "vcf" else ""


def primary_family(env: EnvFile) -> Optional[str]:
    """vcf / legacy / unsure / None -- the infrastructure VC_HOST names, as infra.py decides its family.
    No VC_HOST, no primary: an Operations alone (OVA first boot sets only that) mounts no vCenter, and
    the fleet builds its copies from the mounted one -- taking it for a VCF registered legacy vCenters
    and second VCFs that never answered (R706r2-2). A fleet list is no primary either (R706-3)."""
    if env.get("VC_HOST"):
        return platform(env) or ("vcf" if ops(env, "HOST") else "unsure")
    return None


def mounted_primary(env: EnvFile) -> str:
    """The primary vCenter's host, or Abort: a legacy place or a second VCF is served only through it."""
    vc = host_of(env.get("VC_HOST"))
    if not vc:
        raise Abort("주 vCenter(VC_HOST)가 호스트 이름이 아닙니다(값은 표시하지 않음) -- 게이트웨이가 이 vCenter 를 띄우지 못해 "
                    "레거시·추가 VCF 도 답하지 않습니다. 먼저 brcm-setup config 로 VC_HOST 를 고치세요")
    return vc


@dataclass
class Infra:
    role: str                       # primary / vcf / legacy
    name: str
    kind: str                       # the recorded type's label, or what is known
    hosts: List[Tuple[str, str]]    # (what, host as shown)
    accounts: List[str]             # key names with presence
    place: int = 0                  # the comma place (vcf: FLEET_SDDC_MANAGERS, legacy: FLEET_LEGACY_VCENTERS)
    notes: List[str] = field(default_factory=list)
    host: str = ""                  # the host itself ("" when the item is no host name)


def _label(recorded: str, fallback: str) -> str:
    k = BY_KEY.get(recorded.strip().lower())
    if k:
        return k.label
    if not recorded:
        return fallback
    return f"{fallback} (기록된 종류: {recorded[:20]})" if re.fullmatch(r"[\w.-]{1,40}", recorded) else fallback


def _have(env: EnvFile, *keys: str) -> List[str]:
    return [f"{k} {'있음' if env.get(k).strip() else '없음'}" for k in keys]


def legacy_source(env: EnvFile, place: int, half: str) -> str:
    """The env name a legacy place's USER or PASSWORD comes from, in the fleet's order ("" = none)."""
    return next((k for k in (f"FLEET_LEGACY_{place}_{half}", f"FLEET_LEGACY_{half}", f"VC_{half}")
                 if env.get(k).strip()), "")


def registered(env: EnvFile) -> List[Infra]:
    out: List[Infra] = []
    fam = primary_family(env)
    vc = env.get("VC_HOST")
    own_sddc = host_of(env.get("BRCM_PRIMARY_SDDC")) or ""
    if fam == "vcf":
        ops_host = shown(ops(env, "HOST"))
        name = own_sddc or (f"{ops_host} (Operations)" if host_of(ops(env, "HOST")) else "") or \
            (f"{shown(vc)} (vCenter)" if host_of(vc) else "(이름 없음)")
        hosts = [("SDDC Manager", own_sddc or "(기록 없음)"), ("Operations", ops_host or "(없음)"),
                 ("vCenter", shown(vc) or "(없음)"), ("NSX", shown(env.get("NSX_HOST")) or "(없음 -- NSX 도구 꺼짐)")]
        notes = []
        if env.get("API_HOST"):
            notes.append("API_HOST 가 OPS_HOST 보다 먼저 읽힘")
        out.append(Infra("primary", name, _label(env.get("BRCM_PRIMARY_VERSION"), "VCF (종류 기록 없음)"), hosts,
                         _have(env, "OPS_USER", "OPS_PASSWORD", "VC_USER", "VC_PASSWORD", "NSX_USER", "NSX_PASSWORD"),
                         notes=notes, host=own_sddc or host_of(ops(env, "HOST")) or host_of(vc) or ""))
    elif fam in ("legacy", "unsure"):
        label = "vSphere (종류 기록 없음)" if fam == "legacy" else "vCenter (VCF 여부 미확인)"
        notes = [] if host_of(vc) else ["VC_HOST 가 호스트 이름이 아님 -- 게이트웨이가 이 vCenter 에 연결하지 못함"]
        out.append(Infra("primary", shown(vc), _label(env.get("BRCM_PRIMARY_VERSION"), label),
                         [("vCenter", shown(vc))], _have(env, "VC_USER", "VC_PASSWORD"), notes=notes,
                         host=host_of(vc) or ""))
    for n, item in enumerate(places(env.get("FLEET_SDDC_MANAGERS")), 1):
        if not item:
            continue
        if item.split("://")[-1].strip("/").lower() == "auto":
            out.append(Infra("vcf", "auto", "VCF (Operations 에서 SDDC Manager 를 찾음)", [("SDDC Manager", "auto")],
                             _have(env, "FLEET_SDDC_USER", "FLEET_SDDC_PASSWORD"), n, host="auto"))
            continue
        host = host_of(item)
        if not host:
            out.append(Infra("vcf", f"(자리 {n})", "VCF", [], [], n,
                             ["호스트 이름이 아닌 항목 -- 게이트웨이가 건너뜀(값은 표시하지 않음)"]))
            continue
        notes = ["vCenter·NSX 와 그 계정은 기동 때 SDDC Manager 에서 읽음(FLEET_SDDC_* 는 ADMIN 역할이어야 함)"]
        if same(host, own_sddc):
            notes.append("BRCM_PRIMARY_SDDC 와 같음 -- 주 VCF 의 도메인도 SDDC Manager 가 가진 계정으로 읽힘")
        elif fam == "vcf" and not own_sddc:
            # Offline the wizard cannot tell whether this is the primary's own SDDC Manager (the 4a layout
            # by hand): the gateway would count the two as one, and removing it drops the primary's
            # workload domains (R706r2-4). Said, not guessed.
            notes.append("주 VCF 의 SDDC Manager 가 기록되지 않음(BRCM_PRIMARY_SDDC) -- 이 SDDC Manager 의 관리 vCenter 가 "
                         f"VC_HOST({shown(vc)})이면 게이트웨이는 주 VCF 와 한 인프라로 세고, 지우면 주 VCF 의 워크로드 도메인이 빠짐")
        out.append(Infra("vcf", host, _label(env.get(f"FLEET_SDDC_{n}_VERSION"), "VCF (종류 기록 없음)"),
                         [("SDDC Manager", host)], _have(env, "FLEET_SDDC_USER", "FLEET_SDDC_PASSWORD"), n, notes,
                         host=host))
    for n, item in enumerate(places(env.get("FLEET_LEGACY_VCENTERS")), 1):
        if not item:
            continue
        host = host_of(item)
        if not host:
            out.append(Infra("legacy", f"(자리 {n})", "vSphere", [], [], n,
                             ["호스트 이름이 아닌 항목 -- 게이트웨이가 건너뜀(값은 표시하지 않음)"]))
            continue
        accounts, notes = [], []
        for half in ("USER", "PASSWORD"):
            src = legacy_source(env, n, half)
            accounts.append(f"{half}: {src} 에서" if src else f"{half}: 없음")
        if any(a.endswith("없음") for a in accounts):
            notes.append("계정이 없어 게이트웨이가 이 vCenter 를 건너뜀")
        if same(host, vc):
            notes.append("VC_HOST 와 같은 vCenter -- VC_* 계정으로 답함")
        out.append(Infra("legacy", host, _label(env.get(f"FLEET_LEGACY_{n}_VERSION"), "vSphere (종류 기록 없음)"),
                         [("vCenter", host)], accounts, n, notes, host=host))
    return out


def vc_borrowers(env: EnvFile) -> List[Tuple[Infra, List[str]]]:
    """Legacy vCenters that sign in with VC_USER and/or VC_PASSWORD (no own or shared key: fleet order)."""
    out = []
    for i in registered(env):
        if i.role == "legacy" and i.host:
            halves = [h for h in ("USER", "PASSWORD") if legacy_source(env, i.place, h) == f"VC_{h}"]
            if halves:
                out.append((i, halves))
    return out


def borrower_guidance(hits: List[Tuple[Infra, List[str]]]) -> str:
    names = ", ".join(i.name for i, _ in hits)
    keys = " · ".join(f"FLEET_LEGACY_{i.place}_{h}" for i, halves in hits for h in halves)
    first = hits[0][0]
    return (f"레거시 vCenter {names} 은(는) 자기 계정 키가 없어 VC_USER/VC_PASSWORD 를 빌려 씁니다 -- 그것을 바꾸면 그 vCenter 가 "
            "다른 vCenter 의 계정으로 로그인합니다(실패 로그인·잠금, R706r2-1). 아무것도 바꾸지 않았습니다.\n"
            f"  이렇게 바꾸세요: 그 vCenter 마다 자기 계정을 준 뒤 다시 실행 -- brcm-setup config 로 {keys} 를 적거나, "
            f"brcm-setup infra remove {first.name} 뒤 brcm-setup infra add --type 3|4 --vc-host {first.name} (계정을 묻습니다)")


def set_vc_account(env: EnvFile, host: str, user: str, password: str) -> None:
    """The one place VC_HOST/USER/PASSWORD are written. A legacy vCenter that borrows VC_* would sign in
    with whatever replaces it: moving those accounts between keys was the code that kept breaking
    (R706-4, R706r2-1), so a change it would see stops the command instead."""
    new = {"USER": user, "PASSWORD": password}
    hits = [(i, [h for h in halves if env.get(f"VC_{h}") != new[h]]) for i, halves in vc_borrowers(env)]
    hits = [(i, halves) for i, halves in hits if halves]
    if hits:
        raise Abort(borrower_guidance(hits))
    env.set("VC_HOST", host)
    env.set("VC_USER", user)
    env.set("VC_PASSWORD", password)


def known_hosts(env: EnvFile) -> List[str]:
    hosts = [host_of(env.get(k)) or "" for k in ("VC_HOST", "NSX_HOST", "BRCM_PRIMARY_SDDC")]
    hosts.append(host_of(ops(env, "HOST")) or "")
    for key in LIST_KEYS:
        hosts += [host_of(x) or "" for x in places(env.get(key))]
    return [h for h in hosts if h]


# ---------------------------------------------------------------- network: SDDC Manager, vCenter
def _bool(raw: str, default: bool) -> bool:
    raw = (raw or "").strip().lower()
    return default if raw == "" else raw not in ("0", "false", "no", "off")


def vc_tls(env: EnvFile) -> Any:
    return fleet._tls_verify(_bool(env.get("VC_VERIFY_SSL"), True), env.get("VC_CA_BUNDLE"))


# Every password this run has seen (asked, or read from the file). An error text is masked with all of
# them, not only the one its call used: a library may name another account in its message.
SEEN: set = set()


def remember(value: str) -> str:
    if value:
        SEEN.add(value)
    return value


def mask(text: str, secrets: List[str]) -> str:
    from urllib.parse import quote, quote_plus
    out = str(text)
    for s in sorted(set(secrets) | SEEN, key=len, reverse=True):
        # One or two characters would star out every such letter of the message; nothing longer is spared.
        if len(s) >= 3:
            for form in dict.fromkeys((s, quote(s, safe=""), quote_plus(s), quote(s, safe="!$&'()*+,;="))):
                out = out.replace(form, "****")
    return out


def _why(exc: BaseException, secrets: List[str], limit: float = TIMEOUT) -> str:
    if isinstance(exc, asyncio.TimeoutError):
        return f"{limit:.0f}초 안에 답이 없음"
    return mask(f"{type(exc).__name__}: {exc}", secrets)


@dataclass
class Found:
    """What one SDDC Manager says about its management domain. Hosts only -- no account is read."""
    vcenter: str = ""
    nsx: str = ""
    domain: str = ""
    domains: int = 0
    sddc_version: str = ""
    vcenter_version: str = ""
    error: str = ""
    skipped: bool = False


def _sddc_client(host: str, user: str, password: str, env: EnvFile, transport=None) -> Any:
    """The fleet's own client, with the TLS settings the fleet would use for this SDDC Manager."""
    config = fleet.FleetConfig(
        managers=[host], user=user, password=password,
        verify_ssl=_bool(env.get("FLEET_VERIFY_SSL"), _bool(env.get("VC_VERIFY_SSL"), True)),
        ca_bundle=env.get("FLEET_CA_BUNDLE") or env.get("VC_CA_BUNDLE"), timeout=TIMEOUT)
    return fleet.SddcManager(host, config, transport=transport)


async def _signs_in(host: str, user: str, password: str, env: EnvFile, transport=None) -> None:
    sddc = _sddc_client(host, user, password, env, transport)
    try:
        await sddc.login()
        await sddc.elements("/v1/domains")
    finally:
        await sddc.aclose()


def sddc_account_works(host: str, user: str, password: str, env: EnvFile, transport=None) -> str:
    """Empty when this account signs in to this SDDC Manager and reads its domains, else why not (masked).

    The fleet does this at every start with FLEET_SDDC_USER/PASSWORD (and then reads /v1/credentials,
    which this never calls). A swap moves the old primary's SDDC Manager into FLEET_SDDC_MANAGERS; an
    account it refuses dropped the old VCF out of the fleet at the next start, without a word (R706r3-1).
    """
    limit = TIMEOUT * 2
    try:
        asyncio.run(asyncio.wait_for(_signs_in(host, user, password, env, transport), limit))
        return ""
    except Exception as exc:  # noqa: BLE001 - said, and the swap does not happen
        return _why(exc, [password], limit)


async def _discover(host: str, user: str, password: str, env: EnvFile, transport=None) -> Found:
    sddc = _sddc_client(host, user, password, env, transport)
    found = Found()
    try:
        await sddc.login()
        domains = await sddc.elements("/v1/domains")
        vcenters = await sddc.elements("/v1/vcenters")
        clusters = await sddc.elements("/v1/nsxt-clusters")
        try:
            # The VCF release itself, where this SDDC Manager says it; only a hint for the type check.
            managers = await sddc.elements("/v1/sddc-managers")
            found.sddc_version = str(next((m.get("version") for m in managers if m.get("version")), "") or "")
        except Exception:  # noqa: BLE001 - the hosts are what discovery is for
            pass
    finally:
        await sddc.aclose()
    found.domains = len(domains)
    mgmt = next((d for d in domains if str(d.get("type") or "").upper() == "MANAGEMENT"), None)
    if mgmt is None:
        found.error = f"도메인 {len(domains)}개 중 관리 도메인(type MANAGEMENT)이 없음"
        return found
    did = mgmt.get("id")
    found.domain = mgmt.get("name") or str(did or "")
    # The same matching as fleet._read_domains, which also reads /v1/credentials and keeps a domain's
    # host only with an account: the wizard wants the host and no password at all.
    vc = next((v for v in vcenters if (v.get("domain") or {}).get("id") == did), None)
    if vc:
        found.vcenter = host_of(vc.get("fqdn") or vc.get("ipAddress") or "") or ""
        found.vcenter_version = str(vc.get("version") or "")
    nsx = next((n for n in clusters if did in [x.get("id") for x in n.get("domains") or []]), None)
    if nsx:
        found.nsx = host_of(nsx.get("vipFqdn") or nsx.get("vip") or "") or ""
    if not found.vcenter:
        found.error = f"관리 도메인 {found.domain} 의 vCenter 주소가 없음"
    return found


def discover(host: str, user: str, password: str, env: EnvFile, transport=None) -> Found:
    try:
        return asyncio.run(asyncio.wait_for(_discover(host, user, password, env, transport), DISCOVERY_TIMEOUT))
    except Exception as exc:  # noqa: BLE001 - said and asked by hand
        return Found(error=_why(exc, [password], DISCOVERY_TIMEOUT))


def _base(host: str) -> str:
    return f"https://[{host}]" if ":" in host else f"https://{host}"


async def _vcenter_version(host: str, user: str, password: str, verify: Any, transport=None) -> str:
    """vCenter's own version with the account given: /api (7.0 U2 and later), else /rest (older 7.0)."""
    import httpx
    async with httpx.AsyncClient(base_url=_base(host), verify=verify, timeout=TIMEOUT, transport=transport,
                                 headers={"Accept": "application/json"}) as http:
        r = await http.post("/api/session", auth=(user, password))
        rest = r.status_code == 404
        if rest:
            r = await http.post("/rest/com/vmware/cis/session", auth=(user, password))
        if r.status_code not in (200, 201):
            raise RuntimeError(f"로그인 HTTP {r.status_code}")
        body = r.json()
        token = body.get("value") if isinstance(body, dict) else body
        head = {"vmware-api-session-id": str(token)}
        try:
            v = await http.get("/rest/appliance/system/version" if rest else "/api/appliance/system/version",
                               headers=head)
            if v.status_code != 200:
                raise RuntimeError(f"버전 읽기 HTTP {v.status_code}")
            got = v.json()
            got = got.get("value", got) if rest and isinstance(got, dict) else got
            return str((got or {}).get("version") or "")
        finally:
            # A session left open counts against vCenter's session limit until it times out.
            try:
                await http.delete("/rest/com/vmware/cis/session" if rest else "/api/session", headers=head)
            except Exception:  # noqa: BLE001
                pass


def vcenter_version(host: str, user: str, password: str, env: EnvFile, transport=None) -> Tuple[str, str]:
    """(version, "") or ("", why it could not be read). Never raises."""
    try:
        return asyncio.run(_vcenter_version(host, user, password, vc_tls(env), transport)), ""
    except Exception as exc:  # noqa: BLE001 - a warning, the file is already written
        return "", _why(exc, [password])


def _top(version: str) -> Optional[Tuple[int, int]]:
    m = re.match(r"\s*(\d+)(?:\.(\d+))?", version or "")
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def version_matches(kind: Kind, version: str) -> Optional[bool]:
    top = _top(version)
    if top is None:
        return None
    return top[0] == kind.vcenter_major and (kind.vcenter_minor is None or top[1] == kind.vcenter_minor)


# vCenter major -> VCF generation: the gateway's infra.VCF_GENERATION (copied -- importing infra loads the
# gateway's optional dependencies; test_infra_setup compares the two).
VCENTER_TO_VCF = {9: 9, 8: 5, 7: 4, 6: 3}


def recorded_generation(recorded: str) -> Optional[int]:
    """The VCF generation a *_VERSION key holds ("vcf-9" -> 9), None for anything else."""
    m = re.fullmatch(r"\s*vcf-(\d{1,2})\s*", recorded or "", re.IGNORECASE)
    return int(m.group(1)) if m else None


def found_generations(found: "Found") -> List[int]:
    """The generations SDDC Manager itself said: its own release, and its management vCenter's."""
    gens = []
    top = _top(found.sddc_version)
    if top:
        gens.append(top[0])
    vtop = _top(found.vcenter_version)
    if vtop and vtop[0] in VCENTER_TO_VCF:
        gens.append(VCENTER_TO_VCF[vtop[0]])
    return gens


# ---------------------------------------------------------------- talking to the operator
class Abort(Exception):
    """Stops the command with a message and exit code 1; nothing has been written."""


@dataclass
class IO:
    ask: Callable[[str], str] = input
    secret: Callable[[str], str] = getpass.getpass
    out: Any = None
    err: Any = None
    interactive: bool = False

    def say(self, text: str = "") -> None:
        print(text, file=self.out or sys.stdout)

    def warn(self, text: str) -> None:
        print(f"경고: {text}", file=self.err or sys.stderr)


def _bad_text(value: str) -> Optional[str]:
    if any(c in BREAKS or ord(c) < 32 and c != "\t" for c in value):
        return "줄바꿈·제어 문자는 env 파일에 쓸 수 없습니다"
    return None


class Asker:
    def __init__(self, io: IO, args: argparse.Namespace):
        self.io, self.args = io, args

    def text(self, label: str, flag: str, default: str = "", check: Optional[Callable[[str], Optional[str]]] = None,
             optional: bool = False) -> str:
        given = getattr(self.args, flag.lstrip("-").replace("-", "_"), None)
        while True:
            if given is not None:
                value, given = given, None
                from_flag = True
            elif self.io.interactive:
                prompt = f"{label}" + (f" [{default}]" if default else "") + ": "
                value, from_flag = self.io.ask(prompt).strip() or default, False
            elif default or optional:
                return default
            else:
                raise Abort(f"{label} 이(가) 필요합니다: {flag} 로 주세요")
            if not value and optional:
                return ""
            problem = "값이 비어 있습니다" if not value else check(value) if check else None
            if problem is None:
                return value
            if from_flag or not self.io.interactive:
                raise Abort(f"{flag}: {problem}")
            self.io.warn(problem)

    def host(self, label: str, flag: str, default: str = "", optional: bool = False) -> str:
        holder: Dict[str, str] = {}

        def check(value: str) -> Optional[str]:
            host = host_of(value)
            if not host:
                # The value is not repeated: an item refused for "@" may be a URL with a password in it.
                return "호스트 이름(또는 IP)만 적으세요 -- user@, 공백, ';' 이 든 값은 받지 않습니다"
            holder["host"] = host
            return None
        value = self.text(label, flag, default, check, optional)
        if not value:
            return ""
        if holder.get("host", value) != value:
            self.io.say(f"  -> 호스트만 씁니다: {holder['host']}")
        return holder.get("host", value)

    def user(self, label: str, flag: str, default: str = "") -> str:
        return self.text(label, flag, default, _bad_text)

    def password(self, label: str, flag: str, optional: bool = False) -> str:
        """A hidden prompt, or the variable named by --<role>-password-env. Never a value on the command line."""
        name = getattr(self.args, flag.lstrip("-").replace("-", "_"), None)

        def bad(value: str) -> Optional[str]:
            if not value.strip():
                return "비밀번호가 비어 있습니다"
            if any(c in BREAKS for c in value):
                return "줄바꿈·제어 문자(\\r \\n \\v \\f \\x85 \\u2028 등)가 든 비밀번호는 env 파일에 쓸 수 없습니다"
            return None
        if name:
            value = os.environ.get(name)
            # The variable's name is not repeated either: a password typed where its name belongs would show.
            if value is None:
                raise Abort(f"{flag}: 그 이름의 환경 변수가 없습니다 (export 했는지 확인하세요)")
            if optional and value == "":
                return ""
            problem = bad(value)
            if problem:
                raise Abort(f"{flag}: {problem}")
            return remember(value)
        if not self.io.interactive:
            if optional:
                return ""
            raise Abort(f"{label} 이(가) 필요합니다: 비밀번호는 명령줄에 쓰지 않습니다 -- "
                        f"read -rs 로 받은 변수의 이름을 {flag} 로 주세요")
        while True:
            value = self.io.secret(f"{label}" + (" (비우면 위와 같음)" if optional else "") + ": ")
            if optional and value == "":
                return ""
            problem = bad(value)
            if problem is None:
                return remember(value)
            self.io.warn(problem)

    def ask_yes(self, question: str, default: bool) -> bool:
        answer = self.io.ask(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        return default if not answer else answer in ("y", "yes", "예", "네", "ㅇ")

    def confirm(self, question: str, default: bool) -> bool:
        """The usual "are you sure": --yes answers it."""
        if self.args.yes:
            return True
        return self.ask_yes(question, default) if self.io.interactive else False

    def decide(self, question: str, flag: str) -> bool:
        """A choice that changes which infrastructure is the primary: only its own flag or a typed answer
        makes it. --yes does not -- it was meant for "save these keys", and once it also moved a vCenter
        (R706-2)."""
        if getattr(self.args, flag.lstrip("-").replace("-", "_"), False):
            return True
        return self.ask_yes(question, False) if self.io.interactive else False


# ---------------------------------------------------------------- add
@dataclass
class Check:
    """A vCenter to read the version of after the file is written."""
    host: str
    user: str
    password: str = field(repr=False)
    kind: Kind = KINDS[0]
    read: Optional[Tuple[str, str]] = None     # (version, why not) when it was read before the file was written


def _legacy_slot(env: EnvFile, host: str, user: str, password: str, version: str) -> int:
    items = places(env.get("FLEET_LEGACY_VCENTERS"))
    items.append(host)
    n = len(items)
    env.set("FLEET_LEGACY_VCENTERS", ",".join(items))
    for half, value in (("USER", user), ("PASSWORD", password)):
        if value:
            env.set(f"FLEET_LEGACY_{n}_{half}", value)
        else:
            env.delete(f"FLEET_LEGACY_{n}_{half}")
    if version:
        env.set(f"FLEET_LEGACY_{n}_VERSION", version)
    else:
        env.delete(f"FLEET_LEGACY_{n}_VERSION")
    return n


def _set_ops(env: EnvFile, io: IO, host: str, user: str, password: str) -> None:
    for half, value in zip(OPS_KEYS, (host, user, password)):
        env.set(f"OPS_{half}", value)
        if env.get(f"API_{half}"):
            # API_* is read before OPS_*: left, it would keep the old Operations (review R706-7).
            io.say(f"  API_{half} 는 OPS_{half} 보다 먼저 읽혀 덮어쓰므로 지웁니다")
        env.delete(f"API_{half}")


def add(env: EnvFile, ask: Asker, io: IO, transport=None) -> List[Check]:
    a = ask.args
    if a.type:
        product = product_of(a.type)
        if product:
            return add_product(env, product, ask, io, transport)
        kind = kind_of(a.type)
        if kind is None:
            raise Abort("--type 은 1 2 3 4 5 6 (또는 vcf-9 vcf-5 vsphere-8.0 vsphere-7.0 avi ni) 중 하나입니다")
    else:
        if not io.interactive:
            raise Abort("종류가 필요합니다: --type 1|2|3|4|5|6")
        io.say("등록할 인프라 종류를 고르세요:")
        for k in KINDS:
            io.say(f"  {k.number}. {k.label}")
        for p in PRODUCTS:
            if installed(p):
                io.say(f"  {p.number}. {p.label}")
        kind = None
        while kind is None:
            answer = io.ask("번호: ")
            product = product_of(answer)
            if product:
                return add_product(env, product, ask, io, transport)
            kind = kind_of(answer)
            if kind is None:
                io.warn("1, 2, 3, 4, 5, 6 중 하나를 고르세요")
    io.say(f"[{kind.label}]")
    return add_vcf(env, kind, ask, io, transport) if kind.vcf else add_vsphere(env, kind, ask, io, transport)


# What makes the gateway mount Operations, Logs or NSX, or signs them in. A vSphere primary turns these off
# (commented out) where Operations or a Logs host is configured: the other OPS_*/LOGS_* settings do nothing
# without a host and are left as they are, so bringing Operations back is only these lines.
OFF_KEYS = ("OPS_HOST", "OPS_USER", "OPS_PASSWORD", "API_HOST", "API_USER", "API_PASSWORD",
            "LOGS_HOST", "LOGS_OPS_HOST", "LOGS_OPS_USER", "LOGS_OPS_PASSWORD", "NSX_HOST", "NSX_USER", "NSX_PASSWORD")


def logs_configured(env: EnvFile) -> str:
    """A Logs host of its own ("auto" only follows Operations), shown as the fleet's host rule shows it."""
    logs = env.get("LOGS_HOST").strip()
    if logs and logs.lower() != "auto":
        return f"LOGS_HOST {shown(logs)}"
    if env.get("LOGS_OPS_HOST").strip():
        return f"LOGS_OPS_HOST {shown(env.get('LOGS_OPS_HOST'))}"
    return ""


def vvf_guidance(host: str, kind: Kind, what: str) -> str:
    return (f"{what}가 있는 곳에 vSphere {host} 를 주 인프라로 등록하면 vSphere + Operations(VVF) 배치가 되는데, VVF 는 아직 지원하지 "
            "않습니다(게이트웨이는 vCenter 옆의 OPS_HOST 를 VCF 로 읽음). 아무것도 바꾸지 않았습니다.\n"
            "  이렇게 하세요:\n"
            f"    - 이 vCenter 만 쓰려면(Operations·Logs 끔): brcm-setup infra add --type {kind.number} --vc-host {host} --disable-ops ...\n"
            "      (OPS_*·API_*·LOGS_*·NSX_* 의 주소·계정 줄은 지우지 않고 # 로 주석 처리합니다 -- 값이 남아 되살릴 수 있음)\n"
            "    - 그 Operations 가 VCF 의 것이면: 그 VCF 를 먼저 brcm-setup infra add --type 1|2 로 등록한 뒤 "
            f"이 vCenter 를 brcm-setup infra add --type {kind.number} --vc-host {host} 로 레거시로 더합니다")


def add_vsphere(env: EnvFile, kind: Kind, ask: Asker, io: IO, transport=None) -> List[Check]:
    fam = primary_family(env)
    host = ask.host("vCenter 주소", "--vc-host")
    if any(same(host, h) for h in known_hosts(env)):
        io.say(f"{host} 은(는) 이미 등록되어 있습니다 -- 바꾸지 않습니다 (brcm-setup infra list)")
        return []
    have_ops = shown(ops(env, "HOST"))
    beside = ", ".join(x for x in (f"Operations({have_ops})" if have_ops else "", logs_configured(env)) if x)
    if fam is None and beside:
        # VVF is not supported (admin, 2026-11-17): left, the gateway read this vSphere with an Operations
        # beside it as a VCF. Turning Operations off is a choice -- shown, asked, never silent -- and asked
        # before any account, so nobody types a password for a registration that does not happen.
        off = [k for k in OFF_KEYS if env.get(k).strip()]
        io.say(f"{beside}가 이미 있습니다. VVF(vSphere + Operations)는 아직 지원하지 않으므로, 이 vCenter 를 vSphere 전용 주 인프라로 "
               "등록하려면 아래 줄을 끕니다 -- 지우지 않고 # 로 주석 처리해 값이 남습니다(되살릴 수 있음):")
        io.say("  " + ", ".join(off))
        io.say("  Operations·Logs·NSX 도구는 뜨지 않고 vCenter 도구만 씁니다(BRCM_PRIMARY_PLATFORM=legacy).")
        if not ask.decide(f"Operations·Logs 를 끄고 {host} 를 vSphere 전용 주 인프라로 등록할까요?", "--disable-ops"):
            raise Abort(vvf_guidance(host, kind, beside))
    else:
        off = []
    user = ask.user("vCenter 읽기 전용 계정", "--vc-user")
    password = ask.password("vCenter 비밀번호", "--vc-password-env")
    *_, read = try_accounts(env, ask, io, transport, kind, ("", "", ""), (host, user, password), ("", "", ""))
    if fam is None:
        set_vc_account(env, host, user, password)
        env.set("BRCM_PRIMARY_PLATFORM", "legacy")
        env.set("BRCM_PRIMARY_VERSION", kind.key)
        env.delete("BRCM_PRIMARY_SDDC")
        if off:
            for key in off:
                env.comment_out(key)
            io.say("등록된 주 인프라가 없어 이 vCenter 를 vSphere 전용 주 인프라로 등록합니다 -- 위 줄은 주석 처리합니다. "
                   "Operations 를 다시 쓰려면 그 VCF 를 brcm-setup infra add --type 1|2 로 등록합니다(이 vCenter 를 먼저 지우라는 안내가 나옴).")
        else:
            io.say("등록된 인프라가 없어 이 vCenter 를 주 인프라로 등록합니다(vCenter 도구만 씀 -- NSX·Operations·Logs 는 끔).")
            for key in ("NSX_HOST", "LOGS_HOST"):
                if env.get(key):
                    env.set(key, "")
            for half in OPS_KEYS:
                env.delete(f"API_{half}")
    else:
        mounted_primary(env)
        n = _legacy_slot(env, host, user, password, kind.key)
        io.say(f"주 인프라가 이미 있어 레거시 vCenter 로 추가합니다: FLEET_LEGACY_VCENTERS 자리 {n} "
               f"(계정 FLEET_LEGACY_{n}_USER/PASSWORD)")
    return [Check(host, user, password, kind, read)]


def _discovery(ask: Asker, io: IO, env: EnvFile, sddc: str, user: str, password: str, transport) -> Found:
    if ask.args.dry_run:
        # A dry run changes nothing anywhere, a login to SDDC Manager included (review R706-8).
        io.say(f"--dry-run: SDDC Manager {sddc} 에 접속하지 않습니다 -- 그곳에서 읽을 주소는 저장할 때 정해집니다")
        return Found(error="dry-run", skipped=True)
    if ask.args.no_discover:
        return Found(error="--no-discover", skipped=True)
    found = discover(sddc, user, password, env, transport)
    if found.error:
        io.warn(f"SDDC Manager {sddc} 에서 관리 도메인의 vCenter·NSX 주소를 읽지 못했습니다: {found.error}")
    else:
        io.say(f"SDDC Manager {sddc}: 관리 도메인 {found.domain} -- vCenter {found.vcenter}, "
               f"NSX {found.nsx or '(없음)'} (도메인 {found.domains}개)")
    return found


def add_vcf(env: EnvFile, kind: Kind, ask: Asker, io: IO, transport=None) -> List[Check]:
    fam = primary_family(env)
    sddc = ask.host("SDDC Manager 주소", "--sddc-host")
    if any(same(sddc, h) for h in known_hosts(env)):
        io.say(f"{sddc} 은(는) 이미 등록되어 있습니다 -- 바꾸지 않습니다 (brcm-setup infra list)")
        return []
    if fam == "vcf":
        return add_second_vcf(env, kind, sddc, ask, io, transport)
    # A vSphere primary with an Operations beside it (VVF, written by hand) is no longer a case of its own:
    # VVF is not supported (admin, 2026-11-17). Its VCF went into the fleet list, and the guidance to make
    # it the primary ("remove the vSphere first") left that VCF with no mounted vCenter (R706r3-2, w01).
    # It is a vSphere primary like any other: this VCF's own vCenter, or guidance and nothing changed.
    return add_primary_vcf(env, kind, sddc, fam, ask, io, transport)


def _relayout_guidance(old: str, fam: Optional[str], kind: Kind, sddc: str, env: EnvFile) -> str:
    """How to make this VCF the primary while VC_HOST names another vCenter -- by hand, because the
    wizard no longer moves a primary into a legacy place (admin, 2026-11-17)."""
    old_kind = BY_KEY.get(env.get("BRCM_PRIMARY_VERSION").strip().lower()) if fam == "legacy" else None
    again = old_kind.number if old_kind and not old_kind.vcf else "3|4"
    what = "vSphere" if fam == "legacy" else "VCF 여부 미확인"
    # The primary is not removed while anything leans on it (remove, R706r3-2): those go first.
    vcfs = [i.name for i in registered(env) if i.role == "vcf"]
    legacy = [i.name for i in registered(env) if i.role == "legacy" and i.host]
    leaning = " · ".join(x for x in (f"추가 VCF {', '.join(vcfs)}" if vcfs else "",
                                     f"레거시 {', '.join(legacy)}" if legacy else "") if x)
    first = (f"{leaning} 을(를) 먼저 지운 뒤(brcm-setup infra remove -- 남아 있으면 주 인프라를 지우지 "
             f"않음) brcm-setup infra remove {old}, 또는 아래 env 편집으로 바꿉니다" if leaning else f"brcm-setup infra remove {old}")
    beside = shown(ops(env, "HOST"))
    vvf = (f"  (지금 Operations({beside})는 2 에서 이 VCF 의 Operations 로 바뀝니다 -- vSphere + Operations(VVF) 배치는 아직 지원하지 않음)\n"
           if beside else "")
    return (f"지금 주 인프라는 vCenter {old}({what})이고 이 VCF 의 관리 vCenter 와 다릅니다. 마법사는 지금 주 인프라를 레거시로 "
            "옮기지 않습니다 -- 아무것도 바꾸지 않았습니다.\n" + vvf +
            "  이렇게 바꾸세요(이 VCF 를 주 인프라로, 지금 vCenter 는 레거시로):\n"
            f"    1. {first}\n"
            f"    2. brcm-setup infra add --type {kind.number} --sddc-host {sddc} ...   (이 VCF 가 주 인프라가 됨)\n"
            f"    3. brcm-setup infra add --type {again} --vc-host {old}   ({old} 을(를) 레거시로 다시 등록 -- 계정을 묻습니다)\n"
            f"  또는 brcm-setup config 에서 직접: FLEET_LEGACY_VCENTERS 끝에 {old} 를 더하고 그 자리 번호 n 으로 "
            "FLEET_LEGACY_<n>_USER·FLEET_LEGACY_<n>_PASSWORD(지금 VC_USER·VC_PASSWORD 의 값)·FLEET_LEGACY_<n>_VERSION 을 적은 뒤 "
            "VC_HOST·VC_USER·VC_PASSWORD·BRCM_PRIMARY_PLATFORM·BRCM_PRIMARY_VERSION 을 비우고 2 를 실행합니다. "
            "VC_* 를 빌려 쓰던 레거시가 있으면 그것에도 자기 계정을 먼저 적습니다.")


def _nsx_pair(ask: Asker) -> None:
    """Half an NSX account on the command line is a slip: --nsx-user alone tried admin with the SSO password (one of the
    few attempts NSX allows), --nsx-password-env alone was dropped without a word. VCF 5 has always let the password go."""
    if not ask.io.interactive and bool(ask.args.nsx_user) != bool(ask.args.nsx_password_env):
        raise Abort("--nsx-user 와 --nsx-password-env 는 함께 주세요(둘 다 없으면 SSO 계정으로 NSX 에 로그인합니다)")


def add_primary_vcf(env: EnvFile, kind: Kind, sddc: str, fam: Optional[str], ask: Asker, io: IO,
                    transport=None) -> List[Check]:
    a = ask.args
    old = env.get("VC_HOST")
    if old and not host_of(old):
        raise Abort("지금 VC_HOST 가 호스트 이름이 아닙니다(값은 표시하지 않음) -- 먼저 brcm-setup config 로 고치세요")
    old = host_of(old) or ""
    ops_host = ask.host("VCF Operations 주소", "--ops-host")
    ops_user = ask.user("Operations 읽기 전용 계정", "--ops-user")
    ops_password = ask.password("Operations 비밀번호", "--ops-password-env")
    sddc_user = sddc_password = ""
    if not (a.dry_run or a.no_discover):
        io.say("SDDC Manager 계정은 vCenter·NSX 주소를 읽는 데 한 번만 쓰고 저장하지 않습니다 -- 주 VCF 의 SDDC Manager 는 "
               "FLEET_SDDC_MANAGERS 에 넣지 않습니다(넣으면 게이트웨이가 기동마다 관리자급 계정을 SDDC Manager 에서 가져옴).")
        sddc_user = ask.user("SDDC Manager 계정 (읽기 권한이면 됨)", "--sddc-user")
        sddc_password = ask.password("SDDC Manager 비밀번호", "--sddc-password-env")
    if kind.key == "vcf-9":
        _nsx_pair(ask)
        vc_user = ask.user("vCenter·NSX 로그인용 읽기 전용 SSO 계정", "--sso-user")
        vc_password = ask.password("SSO 계정 비밀번호", "--sso-password-env")
        nsx_user, nsx_password = vc_user, vc_password
    found = _discovery(ask, io, env, sddc, sddc_user, sddc_password, transport)
    vc_default = found.vcenter
    if a.vc_host and vc_default and not same(host_of(a.vc_host) or "", vc_default):
        io.warn(f"--vc-host 가 SDDC Manager 가 알려 준 {vc_default} 와 다릅니다 -- 적은 값을 씁니다")
    if found.vcenter and not a.vc_host and kind.key == "vcf-9":
        vc_host = found.vcenter
    elif found.skipped and a.dry_run and not a.vc_host and (kind.key == "vcf-9" or not io.interactive):
        vc_host = PENDING
    else:
        vc_host = ask.host("관리 도메인 vCenter 주소", "--vc-host", vc_default)
    if kind.key == "vcf-5":
        vc_user = ask.user("vCenter 읽기 전용 계정", "--vc-user")
        vc_password = ask.password("vCenter 비밀번호", "--vc-password-env")
    nsx_host = found.nsx
    if a.nsx_host:
        nsx_host = ask.host("NSX 주소", "--nsx-host")
    elif found.skipped and a.dry_run:
        nsx_host = PENDING
    elif not found.nsx:
        nsx_host = ask.host("관리 도메인 NSX 주소 (비우면 NSX 도구는 꺼짐)", "--nsx-host", optional=True)
    if nsx_host and (kind.key == "vcf-5" or a.nsx_user):
        nsx_user = ask.user("NSX 읽기 전용 계정", "--nsx-user", vc_user)
        nsx_password = ask.password("NSX 비밀번호", "--nsx-password-env", optional=True) or vc_password
    if not nsx_host:
        io.say("NSX 주소가 없어 NSX 도구는 꺼진 채로 둡니다(나중에 NSX_HOST·NSX_USER·NSX_PASSWORD).")

    if old:
        if vc_host == PENDING:
            io.say(f"--dry-run: 지금 주 vCenter {old} 가 이 VCF 의 관리 vCenter 인지는 저장할 때 SDDC Manager 에서 읽고 정합니다 "
                   "-- 같으면 계정·종류만 바꾸고, 다르면 아무것도 바꾸지 않고 바꾸는 방법을 안내합니다. 아래는 같은 경우입니다.")
        elif same(old, vc_host):
            # The vCenter VC_HOST already names is this VCF's: nothing moves, the same vCenter is now
            # known as the VCF it belongs to (review R706-2).
            io.say(f"지금 주 vCenter {old} 는 이 VCF 의 관리 vCenter 입니다 -- 옮기지 않고 계정·종류만 바꿉니다.")
        else:
            # Moving the primary into a legacy place is no longer the wizard's (admin, 2026-11-17).
            raise Abort(_relayout_guidance(old, fam, kind, sddc, env))
    read = None
    if vc_host != PENDING:
        nsx_user, nsx_password, read = try_accounts(env, ask, io, transport, kind, (ops_host, ops_user, ops_password),
                                              (vc_host, vc_user, vc_password),
                                              (nsx_host, nsx_user, nsx_password) if nsx_host else ("", "", ""))
    if ops(env, "HOST") and not same(host_of(ops(env, "HOST")) or "", ops_host):
        io.say(f"이미 있던 Operations({shown(ops(env, 'HOST'))})를 이 VCF 의 Operations({ops_host})로 바꿉니다.")
    _set_ops(env, io, ops_host, ops_user, ops_password)
    set_vc_account(env, vc_host, vc_user, vc_password)
    if nsx_host:
        env.set("NSX_HOST", nsx_host)
        env.set("NSX_USER", nsx_user)
        env.set("NSX_PASSWORD", nsx_password)
    elif env.get("NSX_HOST"):
        env.set("NSX_HOST", "")
    env.set("BRCM_PRIMARY_PLATFORM", "vcf")
    env.set("BRCM_PRIMARY_VERSION", kind.key)
    env.set("BRCM_PRIMARY_SDDC", sddc)
    if not env.get("LOGS_HOST"):
        # A vSphere registered first turned Logs off; VCF Operations brings it back (template default).
        env.set("LOGS_HOST", "auto")
    _vcf_hint(found, kind, io)
    return [] if vc_host == PENDING else [Check(vc_host, vc_user, vc_password, kind, read)]


def primary_generation(env: EnvFile, ask: Asker, transport=None) -> Tuple[Optional[int], str]:
    """(VCF generation of the primary VCF, where it came from) -- or (None, why it is not known).
    What the wizard recorded first; else the primary vCenter's own version, read with VC_* (never in a
    dry run: that touches no network)."""
    recorded = env.get("BRCM_PRIMARY_VERSION")
    gen = recorded_generation(recorded)
    if gen:
        return gen, f"기록된 종류 {_label(recorded, recorded)}"
    vc = host_of(env.get("VC_HOST")) or ""
    if ask.args.dry_run or ask.args.no_discover:
        return None, "종류가 기록되지 않았고(BRCM_PRIMARY_VERSION) --dry-run·--no-discover 라 vCenter 버전을 읽지 않음"
    version, why = vcenter_version(vc, env.get("VC_USER"), env.get("VC_PASSWORD"), env, transport)
    if why:
        return None, f"종류가 기록되지 않았고 vCenter {vc} 의 버전을 읽지 못함({why})"
    top = _top(version)
    gen = VCENTER_TO_VCF.get(top[0]) if top else None
    if gen is None:
        return None, f"vCenter {vc} 버전 '{version[:20]}' 에서 VCF 세대를 정하지 못함"
    return gen, f"vCenter {vc} 버전 {version}"


@dataclass
class SwapPlan:
    """Why this VCF may (why == "") or may not take the primary's place, and what that would change."""
    newer: bool
    why: str = ""
    old_sddc: str = ""
    old_key: str = ""


def swap_plan(env: EnvFile, kind: Kind, sddc: str, found: Found, ask: Asker, transport=None,
              user: str = "", password: str = "") -> SwapPlan:
    """The primary VCF is the newest VCF (admin, 2026-11-17). Every condition below is one the swap needs
    to be right; any one missing keeps the primary and adds this VCF as an additional one.

    What needs no network is decided first. The primary's vCenter is signed in to (its version, when no
    type was recorded) only once the swap could otherwise go ahead (R706r3-5), and the old primary's SDDC
    Manager last of all, with the account the fleet will use for it (R706r3-1)."""
    if primary_family(env) != "vcf":
        # VCF with VCF only: a vSphere primary or an unconfirmed one takes no part.
        return SwapPlan(False)
    new = kind.sddc_major or 0
    old_sddc = host_of(env.get("BRCM_PRIMARY_SDDC")) or ""
    gen = recorded_generation(env.get("BRCM_PRIMARY_VERSION"))
    if gen is not None and new <= gen:
        return SwapPlan(False)
    blocked = ""
    if not old_sddc:
        # The old primary can only become an additional VCF through its SDDC Manager.
        blocked = ("지금 주 VCF 의 SDDC Manager 가 기록되어 있지 않아(BRCM_PRIMARY_SDDC) 그것을 추가 VCF 로 돌릴 수 없습니다 -- "
                   "먼저 brcm-setup infra add --type <종류> --sddc-host <주 VCF 의 SDDC Manager> 로 기록하세요")
    elif ask.args.dry_run:
        blocked = "--dry-run 은 주 VCF 를 바꾸지 않습니다"
    elif found.skipped or found.error:
        blocked = f"새 VCF 의 SDDC Manager 를 읽지 못해({found.error}) 버전·관리 vCenter 를 확인하지 못했습니다"
    if gen is None:
        if blocked:
            # Not compared: the swap could not happen anyway, so the primary's vCenter is not signed in to.
            return SwapPlan(False, f"지금 주 VCF 의 종류가 기록되지 않아(BRCM_PRIMARY_VERSION) 비교하지 않습니다 -- {blocked}")
        gen, source = primary_generation(env, ask, transport)
        if gen is None:
            return SwapPlan(False, f"지금 주 VCF 의 버전을 알 수 없어 비교하지 않습니다({source})")
        if new <= gen:
            return SwapPlan(False)
    # The old primary's type goes with it to its fleet place: as recorded, else the kind of its generation.
    recorded = env.get("BRCM_PRIMARY_VERSION").strip().lower()
    plan = SwapPlan(True, why=blocked, old_sddc=old_sddc,
                    old_key=recorded if recorded_generation(recorded) else
                    next((k.key for k in KINDS if k.vcf and k.sddc_major == gen), ""))
    if plan.why:
        return plan
    if not found_generations(found):
        plan.why = "SDDC Manager 가 새 VCF 의 버전을 알려 주지 않아 더 새로운지 확인하지 못했습니다"
    elif any(g != new for g in found_generations(found)):
        plan.why = (f"SDDC Manager 가 알려 준 버전(SDDC Manager {found.sddc_version or '-'}, vCenter "
                    f"{found.vcenter_version or '-'})이 고른 {kind.label} 와 맞지 않습니다")
    elif vc_borrowers(env):
        # The new primary brings its own VC_* account: a legacy borrowing the old one would sign in with it.
        plan.why = borrower_guidance(vc_borrowers(env)).replace(" 아무것도 바꾸지 않았습니다.", " 주 VCF 를 바꾸지 않습니다.")
    else:
        # The same account just read the new SDDC Manager: keeping the new VCF as an additional one when the
        # old SDDC Manager refuses it is safe, and nothing of the primary changes (admin, 2026-11-17).
        why = sddc_account_works(old_sddc, user, password, env, transport)
        if why:
            plan.why = (f"공용 FLEET_SDDC 계정이 지금 주 VCF 의 SDDC Manager {old_sddc} 에서 로그인 실패({why}) -- 두 SDDC Manager 모두 "
                        "같은 ADMIN 계정이어야 교체할 수 있습니다. 주 VCF 를 바꾸지 않고 이 VCF 는 추가 VCF 로 등록합니다"
                        "(그 계정으로 이 SDDC Manager 는 읽혔음).\n"
                        f"  이렇게 고치세요: {old_sddc} 에 같은 ADMIN 계정(지금 FLEET_SDDC_USER 의 이름과 비밀번호)을 만들거나 맞춘 뒤 "
                        f"brcm-setup infra remove {sddc} 하고 brcm-setup infra add --type {kind.number} --sddc-host {sddc} "
                        "--swap-primary 로 다시 실행합니다")
    return plan


# ---------------------------------------------------------------- the sign-ins, before anything is saved
# A VCF was saved after its SDDC Manager answered and only its vCenter was read afterwards: a wrong Operations or NSX
# password showed at the first question (v1.1 on a new VM, 12-29). Avi and NI were tried first already (_sign_in).
def _tls_for(env: EnvFile, what: str) -> Any:
    """As the gateway reads them at start: Operations' through ops() (API_* first), NSX's from NSX_*."""
    read = (lambda half: ops(env, half)) if what == "ops" else (lambda half: env.get(f"NSX_{half}"))
    return fleet._tls_verify(_bool(read("VERIFY_SSL"), True), read("CA_BUNDLE"))


async def _try_account(what: str, host: str, user: str, password: str, verify: Any, source: str, transport=None) -> int:
    """The status Operations or NSX answered this account with. One attempt: NSX locks an account after a few."""
    import httpx
    async with httpx.AsyncClient(base_url=_base(host), verify=verify, timeout=TIMEOUT, transport=transport,
                                 headers={"Accept": "application/json"}) as http:
        if what == "ops":
            body = {"username": user, "password": password}
            if source:
                body["authSource"] = source
            r = await http.post("/suite-api/api/auth/token/acquire", json=body)
            token = (r.json() or {}).get("token") if r.status_code == 200 else ""
            if token:
                await _quietly(http.post("/suite-api/api/auth/token/release",
                                         headers={"Authorization": f"vRealizeOpsToken {token}"}))
            return r.status_code
        return (await http.get("/api/v1/node/version", auth=(user, password))).status_code


async def _quietly(call) -> None:
    try:
        await call
    except Exception:  # noqa: BLE001 - closing a session is a courtesy, its failure is not the account's
        pass


ACCOUNT_LABELS = {"ops": "VCF Operations", "vc": "vCenter", "nsx": "NSX"}


def _refusal(what: str, host: str, user: str, status: int) -> str:
    return (f"{ACCOUNT_LABELS[what]} {host} 이(가) 계정 {user} 을(를) 거절했습니다(HTTP {status}) -- 비밀번호가 틀렸거나, "
            "계정이 잠겼거나, 권한이 없음" + (", 또는 AD·LDAP 계정인데 OPS_AUTH_SOURCE 가 비었거나 다름" if what == "ops" else ""))


def refused(env: EnvFile, io: IO, what: str, host: str, user: str, password: str, transport=None) -> str:
    """Why the product refused this account, or "". Not reached, or an answer that is neither yes nor no, is a warning
    and not a refusal: the wizard may run where the product is down, and the gateway tries again at start."""
    label = ACCOUNT_LABELS[what]
    try:
        status = asyncio.run(asyncio.wait_for(
            _try_account(what, host, user, password, _tls_for(env, what), ops(env, "AUTH_SOURCE").strip(),
                         transport), TIMEOUT * 2))
    except Exception as exc:  # noqa: BLE001 - said, never a traceback
        io.warn(f"{label} {host} 의 로그인을 확인하지 못했습니다({_why(exc, [password], TIMEOUT * 2)}) -- 나중에 brcm-setup check")
        return ""
    if status in (200, 201):
        io.say(f"  확인: {label} {host} 로그인")
        return ""
    if status in (401, 403):
        return _refusal(what, host, user, status)
    io.warn(f"{label} {host} 의 로그인을 확인하지 못했습니다(HTTP {status}) -- 나중에 brcm-setup check")
    return ""


def _keep_refused(why: str, ask: Asker, io: IO) -> None:
    if not (io.interactive and ask.ask_yes(why + " -- 그래도 저장할까요?", False)):
        raise Abort(why + " -- 아무것도 바꾸지 않았습니다 (값을 고쳐 다시 add, 확인 없이 쓰려면 --no-verify)")


def try_accounts(env: EnvFile, ask: Asker, io: IO, transport, kind: Kind, ops_: Tuple[str, str, str],
                 vc: Tuple[str, str, str], nsx: Tuple[str, str, str]) -> Tuple[str, str, Optional[Tuple[str, str]]]:
    """Sign in to each product that has a host; the NSX account to save, and what vCenter said (its version, or why
    not) for verify(), so that it is signed in to once. VCF 9 asks one SSO account for vCenter and
    NSX, and an NSX that does not take SSO accounts needs its own: asked here, once it refused that one."""
    if ask.args.dry_run or ask.args.no_verify:
        return nsx[1], nsx[2], None
    io.say("로그인을 시험합니다 (아직 아무것도 쓰지 않았습니다) ...")
    if ops_[0]:
        why = refused(env, io, "ops", *ops_, transport)
        if why:
            _keep_refused(why, ask, io)
    read = vcenter_version(*vc, env, transport)
    status = re.search(r"로그인 HTTP (401|403)$", read[1])
    if status:
        _keep_refused(_refusal("vc", vc[0], vc[1], int(status.group(1))), ask, io)
    host, user, password = nsx
    if not host:
        return user, password, read
    why = refused(env, io, "nsx", host, user, password, transport)
    if why and kind.key == "vcf-9" and not ask.args.nsx_user:
        if not io.interactive:
            raise Abort(why + " -- NSX 가 SSO 계정을 받지 않으면 NSX 계정을 --nsx-user·--nsx-password-env 로 주세요. 아무것도 바꾸지 않았습니다")
        io.warn(why)
        io.say("NSX 가 SSO 계정을 받지 않는 환경이면 NSX 의 계정(예: admin, audit)을 따로 적으세요.")
        user = ask.user("NSX 읽기 전용 계정", "--nsx-user")
        password = ask.password("NSX 비밀번호", "--nsx-password-env")
        why = refused(env, io, "nsx", host, user, password, transport)
    if why:
        _keep_refused(why, ask, io)
    return user, password, read


def add_second_vcf(env: EnvFile, kind: Kind, sddc: str, ask: Asker, io: IO, transport=None) -> List[Check]:
    mounted_primary(env)
    io.say(f"주 인프라가 이미 있습니다(Operations: {shown(ops(env, 'HOST')) or '(없음)'}). Operations 는 하나만 씁니다 -- "
           "추가 VCF 로 등록하면 기존 OPS_* 를 그대로 둡니다.")
    user, password = env.get("FLEET_SDDC_USER"), env.get("FLEET_SDDC_PASSWORD")
    asked = not (user and password)
    if not asked:
        io.say("SDDC Manager 계정은 모든 추가 인스턴스가 FLEET_SDDC_USER/PASSWORD 하나를 함께 씁니다 -- 그 계정으로 확인합니다.")
    else:
        user = ask.user("SDDC Manager 계정 (ADMIN 역할, 모든 추가 인스턴스 공용)", "--sddc-user")
        password = ask.password("SDDC Manager 비밀번호", "--sddc-password-env")
    found = _discovery(ask, io, env, sddc, user, password, transport)
    vc = host_of(env.get("VC_HOST")) or ""
    if found.vcenter and vc and same(found.vcenter, vc) and primary_family(env) == "vcf":
        # The primary's own SDDC Manager, registered after the primary was (by hand, or before this
        # wizard): kept as information only, for the same reason the primary's is (module docstring).
        io.say(f"SDDC Manager {sddc} 의 관리 vCenter 가 주 vCenter {vc} 입니다 -- 주 VCF 의 SDDC Manager 로 기록하고"
               "(BRCM_PRIMARY_SDDC) FLEET_SDDC_MANAGERS 에는 넣지 않습니다. 계정은 저장하지 않습니다.")
        env.set("BRCM_PRIMARY_SDDC", sddc)
        env.set("BRCM_PRIMARY_PLATFORM", "vcf")
        if not env.get("BRCM_PRIMARY_VERSION"):
            env.set("BRCM_PRIMARY_VERSION", kind.key)
        _vcf_hint(found, kind, io)
        return []
    plan = swap_plan(env, kind, sddc, found, ask, transport, user, password)
    if plan.newer and not plan.why:
        if _confirm_swap(env, kind, sddc, found, plan, ask, io):
            return _swap(env, kind, sddc, found, plan, user, password, asked, ask, io, transport)
        plan.why = "확인하지 않아 주 VCF 를 바꾸지 않았습니다(--swap-primary 또는 대화형으로 '예')"
    if found.error and not found.skipped:
        io.warn("주 VCF 의 SDDC Manager 인지 알 수 없어 추가 VCF 로 등록합니다 -- 기동 때도 같은 이유로 빠질 수 있습니다")
    elif found.skipped:
        io.say("SDDC Manager 를 읽지 않아 주 VCF 의 것인지 모릅니다 -- 추가 VCF 로 등록합니다(주 VCF 의 것이면 저장하기 전에 멈추세요).")
    io.say("이 인스턴스는 FLEET_SDDC_MANAGERS 에 더하고, 도메인·vCenter·NSX 와 그 계정은 기동 때 SDDC Manager 에서 읽습니다.")
    if asked:
        env.set("FLEET_SDDC_USER", user)
        env.set("FLEET_SDDC_PASSWORD", password)
    items = places(env.get("FLEET_SDDC_MANAGERS"))
    items.append(sddc)
    n = len(items)
    env.set("FLEET_SDDC_MANAGERS", ",".join(items))
    env.set(f"FLEET_SDDC_{n}_VERSION", kind.key)
    io.say(f"FLEET_SDDC_MANAGERS 자리 {n}")
    if plan.why:
        io.say(plan.why)
    if plan.newer and ask.args.dry_run:
        io.say(f"주 VCF 는 가장 새로운 VCF 입니다 -- {sddc} 를 주 VCF 로 바꾸려면 --dry-run 없이 다시 실행하세요"
               "(바뀔 것을 보인 뒤 묻습니다, 비대화형이면 --swap-primary)")
    elif plan.newer:
        io.say(f"주 VCF 는 가장 새로운 VCF 입니다 -- 나중에 {sddc} 를 주 VCF 로 바꾸려면: brcm-setup infra remove {sddc} 뒤 "
               f"brcm-setup infra add --type {kind.number} --sddc-host {sddc} --swap-primary")
    _vcf_hint(found, kind, io)
    return []


def _confirm_swap(env: EnvFile, kind: Kind, sddc: str, found: Found, plan: SwapPlan, ask: Asker, io: IO) -> bool:
    """Show what the swap changes, then ask -- only --swap-primary or a typed yes makes it (Asker.decide)."""
    primary = next(i for i in registered(env) if i.role == "primary")
    io.say(f"더 새로운 VCF 입니다: 지금 주 VCF {primary.name} [{primary.kind}] -> {sddc} [{kind.label}]. "
           "주 VCF 는 가장 새로운 VCF 입니다 -- 바꾸면:")
    io.say(f"  - 주 인프라(VC_HOST·VC_USER/PASSWORD·NSX_*·BRCM_PRIMARY_*)가 {sddc} 의 관리 도메인 {found.domain} -- vCenter "
           f"{found.vcenter}, NSX {found.nsx or '(없음)'} -- 으로 바뀌고, 계정은 이어서 묻는 읽기 전용 계정입니다")
    io.say(f"  - 지금 주 VCF 의 SDDC Manager {plan.old_sddc} 는 추가 VCF(FLEET_SDDC_MANAGERS)가 되어, 게이트웨이가 기동 때 "
           "FLEET_SDDC_USER/PASSWORD(ADMIN 역할)로 그 도메인과 계정을 읽습니다")
    if ask.io.interactive:
        io.say("  - Operations(OPS_*)는 이어서 새 주 VCF 의 Operations 주소를 묻습니다(Enter 면 지금 것 그대로)")
    else:
        io.say("  - Operations(OPS_*)는 --ops-host(와 --ops-user·--ops-password-env)를 주면 그 Operations 로 바뀌고, 아니면 그대로입니다")
    io.say("  - 레거시 vCenter 는 그대로입니다")
    return ask.decide(f"주 VCF 를 {sddc} 로 바꿀까요?", "--swap-primary")


def _swap(env: EnvFile, kind: Kind, sddc: str, found: Found, plan: SwapPlan, user: str, password: str,
          asked: bool, ask: Asker, io: IO, transport=None) -> List[Check]:
    """VCF with VCF only: the new one takes the primary's keys, the old primary's SDDC Manager joins the
    fleet list. No legacy key is read or written (swap_plan refused while one borrows VC_*)."""
    a = ask.args
    if kind.key == "vcf-9":
        _nsx_pair(ask)
        vc_user = ask.user("새 주 VCF 의 vCenter·NSX 로그인용 읽기 전용 SSO 계정", "--sso-user")
        vc_password = ask.password("SSO 계정 비밀번호", "--sso-password-env")
        nsx_user, nsx_password = vc_user, vc_password
        vc_host = found.vcenter
        if a.vc_host and not same(host_of(a.vc_host) or "", vc_host):
            io.warn(f"--vc-host 가 SDDC Manager 가 알려 준 {vc_host} 와 다릅니다 -- 적은 값을 씁니다")
            vc_host = ask.host("관리 도메인 vCenter 주소", "--vc-host")
    else:
        vc_host = ask.host("관리 도메인 vCenter 주소", "--vc-host", found.vcenter)
        vc_user = ask.user("vCenter 읽기 전용 계정", "--vc-user")
        vc_password = ask.password("vCenter 비밀번호", "--vc-password-env")
    nsx_host = ask.host("NSX 주소", "--nsx-host") if a.nsx_host else found.nsx
    if nsx_host and (kind.key == "vcf-5" or a.nsx_user):
        nsx_user = ask.user("NSX 읽기 전용 계정", "--nsx-user", vc_user)
        nsx_password = ask.password("NSX 비밀번호", "--nsx-password-env", optional=True) or vc_password
    had = host_of(ops(env, "HOST")) or ""
    _swap_ops(env, plan, ask, io)
    now = host_of(ops(env, "HOST")) or ""
    nsx_user, nsx_password, read = try_accounts(
        env, ask, io, transport, kind,
        (now, ops(env, "USER"), ops(env, "PASSWORD")) if now and not same(now, had) else ("", "", ""),
        (vc_host, vc_user, vc_password), (nsx_host, nsx_user, nsx_password) if nsx_host else ("", "", ""))
    items = places(env.get("FLEET_SDDC_MANAGERS"))
    have = next((n for n, x in enumerate(items, 1) if same(host_of(x) or "", plan.old_sddc)), 0)
    if have:
        io.say(f"지금 주 VCF 의 SDDC Manager {plan.old_sddc} 는 이미 FLEET_SDDC_MANAGERS 자리 {have} 에 있습니다")
    else:
        items.append(plan.old_sddc)
        have = len(items)
        env.set("FLEET_SDDC_MANAGERS", ",".join(items))
        if plan.old_key:
            env.set(f"FLEET_SDDC_{have}_VERSION", plan.old_key)
        else:
            env.delete(f"FLEET_SDDC_{have}_VERSION")
    if asked:
        env.set("FLEET_SDDC_USER", user)
        env.set("FLEET_SDDC_PASSWORD", password)
    set_vc_account(env, vc_host, vc_user, vc_password)
    if nsx_host:
        env.set("NSX_HOST", nsx_host)
        env.set("NSX_USER", nsx_user)
        env.set("NSX_PASSWORD", nsx_password)
    else:
        # The old primary's NSX and its account belong to it, now read through its SDDC Manager.
        for key in ("NSX_HOST", "NSX_USER", "NSX_PASSWORD"):
            if env.get(key):
                env.set(key, "")
        io.say("새 주 VCF 의 NSX 주소가 없어 NSX 도구는 꺼진 채로 둡니다(나중에 NSX_HOST·NSX_USER·NSX_PASSWORD).")
    env.set("BRCM_PRIMARY_PLATFORM", "vcf")
    env.set("BRCM_PRIMARY_VERSION", kind.key)
    env.set("BRCM_PRIMARY_SDDC", sddc)
    io.say(f"주 VCF: {sddc} (vCenter {vc_host}) · 추가 VCF: {plan.old_sddc} (FLEET_SDDC_MANAGERS 자리 {have})")
    _vcf_hint(found, kind, io)
    return [Check(vc_host, vc_user, vc_password, kind, read)]


def _swap_ops(env: EnvFile, plan: SwapPlan, ask: Asker, io: IO) -> None:
    """Operations is one per gateway, and before the swap it was the old primary's (R706r3-3, admin
    2026-11-17): it may follow the new primary -- asked (Enter keeps it) or --ops-host -- with the
    account asked the way a VCF registration asks it. Kept, the operator is told it still points at
    the old VCF's Operations and how to change it."""
    now = host_of(ops(env, "HOST")) or ""
    host = ask.host("새 주 VCF 의 VCF Operations 주소 (Enter = 지금 것 그대로)", "--ops-host", now, optional=True)
    if host and not same(host, now):
        user = ask.user("Operations 읽기 전용 계정", "--ops-user")
        password = ask.password("Operations 비밀번호", "--ops-password-env")
        if now:
            io.say(f"Operations 를 {now} 에서 새 주 VCF 의 Operations({host})로 바꿉니다.")
        _set_ops(env, io, host, user, password)
        changed = True
    else:
        changed = False
        io.warn(f"Operations 는 그대로 {shown(ops(env, 'HOST')) or '(없음)'} 입니다 -- 옛 주 VCF({plan.old_sddc})의 Operations 이면 "
                "질문은 여전히 옛 VCF 의 Operations 로 갑니다. 바꾸려면 brcm-setup config 로 OPS_HOST·OPS_USER·OPS_PASSWORD"
                "(API_HOST·API_USER·API_PASSWORD 가 있으면 그것이 먼저 읽힘)를 새 VCF 의 Operations 로 고친 뒤 brcm-setup restart")
    # The wizard asks no Logs host of its own: "auto" finds the log service through Operations.
    logs = env.get("LOGS_HOST").strip()
    if logs.lower() == "auto" and not env.get("LOGS_OPS_HOST").strip():
        io.say("Logs 는 LOGS_HOST=auto 라 Operations 를 따라갑니다" + (" -- 새 Operations 의 Logs 를 씁니다." if changed else "."))
    elif logs or env.get("LOGS_OPS_HOST").strip():
        what = logs_configured(env) or "LOGS_HOST auto"
        io.say(f"Logs({what})는 마법사가 묻지 않아 그대로 둡니다 -- 새 VCF 의 Logs 로 바꾸려면 brcm-setup config 로 "
               "LOGS_HOST(=auto 면 Operations 를 따라감)·LOGS_OPS_HOST 를 고치세요.")
    else:
        io.say("Logs 는 꺼져 있어(LOGS_HOST 없음) 그대로 둡니다.")


def _vcf_hint(found: Found, kind: Kind, io: IO) -> None:
    """What SDDC Manager itself said about the release, beside the vCenter check that follows."""
    top = _top(found.sddc_version)
    if top and kind.sddc_major and top[0] != kind.sddc_major:
        io.warn(f"SDDC Manager 버전 {found.sddc_version} -- 선택한 {kind.label} 와 다릅니다. 종류를 다시 확인하세요")
    vtop = _top(found.vcenter_version)
    if vtop and vtop[0] != kind.vcenter_major:
        io.warn(f"SDDC Manager 가 알려 준 관리 도메인 vCenter 버전 {found.vcenter_version} -- "
                f"선택한 {kind.label} 의 vCenter {kind.vcenter_major}.x 와 다릅니다")


def verify(checks: List[Check], env: EnvFile, io: IO, transport=None) -> None:
    for c in checks:
        version, why = c.read or vcenter_version(c.host, c.user, c.password, env, transport)
        if why:
            io.warn(f"vCenter {c.host} 의 버전을 읽지 못했습니다({why}) -- 저장한 것은 그대로입니다. "
                    "계정·주소를 확인하려면 brcm-setup check")
            continue
        ok = version_matches(c.kind, version)
        if ok:
            io.say(f"확인: vCenter {c.host} 버전 {version} -- {c.kind.label} 와 맞습니다")
        elif ok is None:
            io.warn(f"vCenter {c.host} 가 버전을 알려 주지 않았습니다")
        else:
            want = (f"vCenter {c.kind.vcenter_major}.x" if c.kind.vcenter_minor is None
                    else f"vCenter {c.kind.vcenter_major}.{c.kind.vcenter_minor}")
            io.warn(f"vCenter {c.host} 버전은 {version} 인데 선택한 종류는 {c.kind.label}({want}) 입니다. "
                    f"잘못 골랐으면: brcm-setup infra remove {c.host} 뒤 다시 add")


# ---------------------------------------------------------------- Avi / Operations for Networks
# The admin (2026-12-01): Avi and Operations for Networks are registered the way a VCF is -- "pick it, answer
# its questions" -- not by hand in the env file. Each is one appliance beside the VMware estate (product
# servers #878/#881, mounted only when AVI_HOST / NI_HOST is set), so registering it is one set of keys and
# adding again replaces it. The sign-in is tried BEFORE anything is written, with the product server's own
# client (so what passes here is what the gateway will do at start): a wrong password costs a question, not a
# restart that comes up without the tools.
@dataclass(frozen=True)
class Product:
    number: str
    key: str
    label: str
    prefix: str
    aliases: Tuple[str, ...]


PRODUCTS = (
    Product("5", "avi", "Avi Load Balancer", "AVI_", ("alb", "avi load balancer", "nsx alb", "nsx advanced load balancer")),
    Product("6", "ni", "VCF Operations for Networks", "NI_",
            ("vrni", "network insight", "operations for networks", "vcf operations for networks", "ops for networks")),
)
# Keys `remove avi|ni` empties: what mounts the product and signs it in. The rest (tenant, TLS, caps) is left.
PRODUCT_KEYS = {"avi": ("AVI_HOST", "AVI_USER", "AVI_PASSWORD"), "ni": ("NI_HOST", "NI_USER", "NI_PASSWORD")}


def product_of(text: str) -> Optional[Product]:
    t = " ".join((text or "").strip().lower().split())
    for p in PRODUCTS:
        if t in (p.number, p.key, p.label.lower()) or t in p.aliases:
            return p
    return None


def _yes_no(value: str) -> Optional[str]:
    return None if value.strip().lower() in ("true", "false") else "true 또는 false 로 적으세요"


class _TenantError(Exception):
    def __init__(self, status: int):
        super().__init__(f"tenant read failed ({status})")
        self.status = status


def _sign_in(product: Product, values: Dict[str, Any], transport=None) -> Tuple[str, str]:
    """(what was read, why it failed): ("Avi 31.1.1", "") or ("", reason). The product server's own client and
    Config, so the check is the gateway's own sign-in."""
    secrets = [values.get("password", "")]
    src = os.path.join(HERE, "..", "..", "servers", f"{product.key}-mcp", "src")
    if os.path.isdir(src) and src not in sys.path:
        sys.path.append(src)            # a clone without the venv, as for brcm_mcp above; the venv's copy wins

    async def run() -> str:
        if product.key == "avi":
            from avi_mcp.api_client import AviClient
            from avi_mcp.config import Config as AviConfig
            client = AviClient(AviConfig(host=values["host"], user=values["user"], password=values["password"],
                                         tenant=values.get("tenant") or "admin", verify_ssl=values["verify_ssl"],
                                         ca_bundle=values.get("ca_bundle", ""), timeout=TIMEOUT), transport=transport)
            try:
                version = await client.login()
                # /login does not look at the tenant; X-Avi-Tenant is applied from the next call on (#890 review P3-1).
                # One small read under it, so a tenant the account cannot see fails here and not at the first question.
                try:
                    await client.get("/api/virtualservice", {"page_size": 1, "fields": "name"})
                except Exception as exc:  # noqa: BLE001 - said as the tenant's problem below
                    raise _TenantError(getattr(exc, "status", 0)) from exc
            finally:
                await client.aclose()
            return (f"Avi {version}" if version else "Avi (버전 알 수 없음)") + f", 테넌트 {values.get('tenant') or 'admin'} 읽기 확인"
        from ni_mcp.api_client import NiClient
        from ni_mcp.config import Config as NiConfig
        client = NiClient(NiConfig(host=values["host"], user=values["user"], password=values["password"],
                                   domain_type=values["domain_type"], domain_value=values.get("domain_value", ""),
                                   verify_ssl=values["verify_ssl"], ca_bundle=values.get("ca_bundle", ""),
                                   timeout=TIMEOUT), transport=transport)
        try:
            await client.login()
        finally:
            await client.aclose()
        return "Operations for Networks 토큰 받음"

    try:
        return asyncio.run(asyncio.wait_for(run(), TIMEOUT * 2)), ""
    except ImportError:
        return "", f"{product.key}_mcp 가 설치되어 있지 않음(brcm-setup update 로 최신 코드를 받으세요)"
    except _TenantError as exc:
        return "", (f"로그인은 됐지만 테넌트 '{values.get('tenant') or 'admin'}' 로 가상 서비스를 읽지 못함"
                    + (f"(HTTP {exc.status})" if exc.status else "") + " -- 테넌트 이름과 그 테넌트에 대한 계정 권한 확인")
    except Exception as exc:  # noqa: BLE001 - every failure is a reason to say, never a traceback
        status = getattr(exc, "status", 0)
        if status in (401, 403):
            hint = "계정·비밀번호" + ("·도메인(LOCAL/LDAP)" if product.key == "ni" else "") + " 확인"
            return "", f"HTTP {status} -- {hint}"
        why = _why(exc, secrets, TIMEOUT * 2)
        if "CERTIFICATE_VERIFY_FAILED" in why or "certificate verify failed" in why.lower():
            # The first failure in a lab with self-signed certificates (#890 review P3-4).
            why += (f" -- 자체 서명 인증서면 인증서 검증을 false 로(--{product.key}-verify-ssl false), 운영 환경이면 "
                    f"발급 CA 를 /etc/brcm-mcp/ 에 두고 {product.prefix}CA_BUNDLE 로 지정")
        return "", why


def installed(product: Product) -> bool:
    """Whether this tree holds the product's server: the public release ships a subset (1.1: no vDefend),
    and registering one it lacks failed later with an ImportError at the sign-in check (#916 review P2-1)."""
    # The tree, not the venv: an old venv without the product is "run brcm-setup update" (said at the sign-in
    # check), while a tree without its folder cannot get it from any update.
    from pathlib import Path
    return (Path(__file__).resolve().parents[2] / "servers" / f"{product.key}-mcp").is_dir()


def instructions_file(env: EnvFile) -> str:
    """The paste text for the optional products registered now, by its path in this tree (the public release has
    release/public/ at its root)."""
    from pathlib import Path
    kinds = "".join(f"-{p.key}" for p in PRODUCTS if env.get(f"{p.prefix}HOST").strip())
    root = Path(__file__).resolve().parents[2]
    folder = "release/public/pais" if (root / "release" / "public" / "pais").is_dir() else "pais"
    return f"{folder}/agent-instructions{kinds}.txt"


def add_product(env: EnvFile, product: Product, ask: Asker, io: IO, transport=None) -> List[Check]:
    if not installed(product):
        raise Abort(f"{product.label} 서버가 이 배포에 들어 있지 않습니다 -- 등록할 수 없습니다")
    io.say(f"[{product.label}]")
    pre = product.prefix
    old = env.get(f"{pre}HOST").strip()
    if old:
        io.say(f"  이미 등록된 {product.label}({shown(old)})를 이 값으로 바꿉니다 -- 하나만 둡니다")
    values: Dict[str, Any] = {}
    flag = f"--{product.key}"
    what = "Controller(또는 클러스터 VIP)" if product.key == "avi" else "플랫폼 노드"
    values["host"] = ask.host(f"{product.label} {what} 주소", f"{flag}-host", default=host_of(old) or "" if old else "")
    values["user"] = ask.user("계정 (읽기 전용이면 충분)" if product.key == "avi" else "계정 (auditor 면 충분)",
                              f"{flag}-user", default=env.get(f"{pre}USER"))
    values["password"] = ask.password("비밀번호", f"{flag}-password-env")
    if product.key == "avi":
        values["tenant"] = ask.text("테넌트", "--avi-tenant", default=env.get("AVI_TENANT") or "admin", check=_bad_text)
    else:
        def domain_check(value: str) -> Optional[str]:
            return None if value.strip().upper() in ("LOCAL", "LDAP") else "LOCAL 또는 LDAP 로 적으세요"
        values["domain_type"] = ask.text("도메인 종류 (LOCAL / LDAP)", "--ni-domain-type",
                                         default=env.get("NI_DOMAIN_TYPE") or "LOCAL", check=domain_check).strip().upper()
        if values["domain_type"] == "LDAP":
            values["domain_value"] = ask.text("LDAP 도메인 (예: corp.local)", "--ni-domain-value",
                                              default=env.get("NI_DOMAIN_VALUE"), check=_bad_text)
    verify = ask.text("인증서 검증 (true / false -- 랩의 자체 서명 인증서면 false)", f"{flag}-verify-ssl",
                      default=env.get(f"{pre}VERIFY_SSL") or "true", check=_yes_no).strip().lower()
    values["verify_ssl"] = verify == "true"
    values["ca_bundle"] = env.get(f"{pre}CA_BUNDLE")
    if not (ask.args.dry_run or ask.args.no_verify):
        io.say("  로그인을 시험합니다 (아직 아무것도 쓰지 않았습니다) ...")
        read, why = _sign_in(product, values, transport)
        if why:
            message = f"{product.label} 에 로그인하지 못했습니다: {why}"
            if not (io.interactive and ask.ask_yes(message + " -- 그래도 저장할까요?", False)):
                raise Abort(message + " -- 아무것도 바꾸지 않았습니다 (값을 고쳐 다시 add, 확인 없이 쓰려면 --no-verify)")
        else:
            io.say(f"  확인: {read}")
    env.set(f"{pre}HOST", values["host"])
    env.set(f"{pre}USER", values["user"])
    env.set(f"{pre}PASSWORD", values["password"])
    if product.key == "avi":
        env.set("AVI_TENANT", values["tenant"])
    else:
        env.set("NI_DOMAIN_TYPE", values["domain_type"])
        if values.get("domain_value"):
            env.set("NI_DOMAIN_VALUE", values["domain_value"])
        else:
            env.delete("NI_DOMAIN_VALUE")
    env.set(f"{pre}VERIFY_SSL", verify)
    tool = "avi_query" if product.key == "avi" else "ni_query"
    io.say(f"  다시 시작하면 {tool} 가 뜹니다. PAIS 에서 새 tool 을 승인하고, 에이전트의 Instructions 를"
           f" {instructions_file(env)} 의 내용으로 바꾸세요")
    return []


def remove_product(env: EnvFile, product: Product) -> Infra:
    keys = PRODUCT_KEYS[product.key]
    host = env.get(keys[0]).strip()
    if not host:
        raise Abort(f"{product.label} 은(는) 등록되어 있지 않습니다 ({keys[0]} 가 비어 있음)")
    for key in keys:
        env.set(key, "")
    return Infra(role="product", name=product.label, kind=product.key, hosts=[("주소", shown(host))], accounts=[], host=host)


def show_products(env: EnvFile, io: IO) -> None:
    for p in PRODUCTS:
        host = env.get(f"{p.prefix}HOST").strip()
        if host:
            have = _have(env, f"{p.prefix}USER", f"{p.prefix}PASSWORD")
            io.say(f"- {p.label}: {shown(host)}" + (f"  (계정: {', '.join(have)})" if have else "  (계정 키 없음)"))


# ---------------------------------------------------------------- remove
def _pick(env: EnvFile, name: str) -> Infra:
    want = (name or "").strip().lower()
    asked = host_of(want)
    hits = [i for i in registered(env)
            if i.name.lower() == want or (asked and i.host and i.host != "auto" and same(i.host, asked))]
    if len(hits) > 1:
        # The primary's own SDDC Manager also in the fleet list: the fleet entry is what can go alone.
        fleet_hits = [i for i in hits if i.role == "vcf"]
        if len(fleet_hits) == 1 and all(i.role in ("vcf", "primary") for i in hits):
            return fleet_hits[0]
        # The typed name is not repeated, here or below: "remove <password>" showed it (R706r2-6), and the
        # host rule does not tell a password from a short host name.
        raise Abort(f"입력한 이름에 맞는 인프라가 {len(hits)}개입니다 -- 전체 호스트 이름을 쓰세요: "
                    + ", ".join(f"{i.name}({i.kind})" for i in hits))
    if not hits:
        raise Abort("그 이름의 인프라가 없습니다(입력한 이름은 표시하지 않습니다) -- brcm-setup infra list 의 이름을 쓰세요")
    return hits[0]


def remove(env: EnvFile, name: str, ask: Asker, io: IO) -> Infra:
    infra = _pick(env, name)
    if infra.role == "legacy":
        _drop_place(env, "FLEET_LEGACY_VCENTERS", infra.place)
        for suffix in ("USER", "PASSWORD", "VERSION"):
            env.delete(f"FLEET_LEGACY_{infra.place}_{suffix}")
        return infra
    if infra.role == "vcf":
        _drop_place(env, "FLEET_SDDC_MANAGERS", infra.place)
        env.delete(f"FLEET_SDDC_{infra.place}_VERSION")
        _drop_sddc_account(env)
        return infra
    fam = primary_family(env)
    others = [i for i in registered(env) if i.role == "vcf"]
    if others:
        # Whatever the primary is: the fleet is built from the mounted vCenter, so without VC_HOST every
        # additional VCF stops answering, and adding it again is refused as "already registered" -- no way
        # out from the wizard (R706r3-2; only a VCF primary was checked before, R706-4 again).
        legacy = [i.name for i in registered(env) if i.role == "legacy" and i.host]
        names = ", ".join(i.name for i in others)
        then = (f" 레거시 {', '.join(legacy)} 도 남아 있으면 그것도 먼저 지웁니다(아래 안내가 다시 나옴)." if legacy else "")
        lost = "(Operations 도 함께 지워짐)" if fam == "vcf" else "(주 vCenter 가 없으면 추가 VCF 가 답하지 않음)"
        raise Abort(f"추가 VCF 인스턴스 {names} 이(가) 남아 있어 주 인프라 {infra.name} 을(를) 지우지 않았습니다{lost}. 마법사는 추가 VCF 를 "
                    "주 인프라로 올리지 않습니다 -- 이렇게 바꾸세요: 추가 VCF 를 먼저 지우고(brcm-setup infra remove "
                    f"{names}){then} 주 인프라를 지운 뒤, 주 인프라로 쓸 것을 brcm-setup infra add 로 "
                    "먼저 등록하고 나머지를 다시 add 합니다(더 새로운 VCF 를 add 하면 주 VCF 를 바꿀지 묻습니다)")
    legacy = [i for i in registered(env) if i.role == "legacy" and i.host]
    if legacy:
        # Without VC_HOST the legacy vCenters lose the mounted vCenter they lean on and the account they
        # may borrow from VC_*: they all went dark (R706-4). Raising one in its place is not the wizard's
        # any more (admin, 2026-11-17): what to change is said instead.
        raise Abort(_promote_guidance(env, infra, fam, legacy))
    if fam == "vcf":
        for half in OPS_KEYS:
            if env.get(f"OPS_{half}"):
                env.set(f"OPS_{half}", "")
            env.delete(f"API_{half}")
        for key in ("NSX_HOST", "NSX_USER", "NSX_PASSWORD"):
            if env.get(key):
                env.set(key, "")
        _drop_sddc_account(env)
    for key in ("BRCM_PRIMARY_PLATFORM", "BRCM_PRIMARY_VERSION", "BRCM_PRIMARY_SDDC"):
        env.delete(key)
    # No legacy host is left (above), so nothing borrows VC_*.
    for key in ("VC_HOST", "VC_USER", "VC_PASSWORD"):
        if env.get(key):
            env.set(key, "")
    return infra


def _promote_guidance(env: EnvFile, infra: Infra, fam: Optional[str], legacy: List[Infra]) -> str:
    top = legacy[0]
    n = top.place
    version = env.get(f"FLEET_LEGACY_{n}_VERSION") or "vsphere-8.0 또는 vsphere-7.0"
    borrowers = [i.name for i, _ in vc_borrowers(env) if i.place != n]
    vcf = (" 주 VCF 를 지우는 것이면 OPS_HOST·OPS_USER·OPS_PASSWORD(와 API_*)·NSX_HOST·NSX_USER·NSX_PASSWORD·BRCM_PRIMARY_SDDC·"
           "LOGS_HOST 도 비웁니다(vCenter 도구만)." if fam == "vcf" else "")
    lend = (f" VC_* 를 빌려 쓰던 {', '.join(borrowers)} 에는 먼저 자기 계정(FLEET_LEGACY_<자리>_USER·_PASSWORD)을 적습니다."
            if borrowers else "")
    return (f"주 인프라 {infra.name} 을(를) 지우면 레거시 vCenter {len(legacy)}대({', '.join(i.name for i in legacy)})가 기대는 "
            "주 vCenter(VC_HOST)가 없어져 답하지 않습니다 -- 지우지 않았습니다. 마법사는 레거시를 주 인프라로 올리지 않습니다.\n"
            "  이렇게 바꾸세요:\n"
            f"    - 레거시를 모두 지운 뒤(brcm-setup infra remove {top.name} ...) 주 인프라를 지우고, 다시 brcm-setup infra add\n"
            f"    - 또는 brcm-setup config 에서 레거시 하나({top.name}, 자리 {n})를 주 인프라로: VC_HOST={top.name}, "
            f"VC_USER·VC_PASSWORD=그 vCenter 의 계정, BRCM_PRIMARY_PLATFORM=legacy, BRCM_PRIMARY_VERSION={version}; "
            f"FLEET_LEGACY_VCENTERS 의 자리 {n} 을 비우고(쉼표는 남김 -- 뒤 자리 번호가 그대로 맞도록) "
            f"FLEET_LEGACY_{n}_USER·FLEET_LEGACY_{n}_PASSWORD·FLEET_LEGACY_{n}_VERSION 줄을 지웁니다.{vcf}{lend} "
            "그 뒤 brcm-setup restart")


def _drop_place(env: EnvFile, key: str, place: int) -> None:
    """Empty the place and keep the commas: the numbers after it belong to other vCenters' keys."""
    items = places(env.get(key))
    if 0 < place <= len(items):
        items[place - 1] = ""
    items = places(",".join(items))
    env.set(key, ",".join(items))


def _drop_sddc_account(env: EnvFile) -> None:
    if not any(places(env.get("FLEET_SDDC_MANAGERS"))):
        # No SDDC Manager is left to use it: an admin password should not stay behind for nothing.
        for key in ("FLEET_SDDC_USER", "FLEET_SDDC_PASSWORD"):
            if env.get(key):
                env.set(key, "")


# ---------------------------------------------------------------- list
def show(env: EnvFile, io: IO) -> None:
    try:
        _show_vmware(env, io)
    finally:
        if any(env.get(f"{p.prefix}HOST").strip() for p in PRODUCTS):
            io.say("함께 등록된 제품:")
            show_products(env, io)


def _show_vmware(env: EnvFile, io: IO) -> None:
    infras = registered(env)
    lone_ops = "" if env.get("VC_HOST") else shown(ops(env, "HOST"))
    if lone_ops:
        # Not an infrastructure to the gateway: no vCenter is mounted (R706r2-2). Said, not counted.
        io.say(f"참고: Operations({lone_ops})만 있고 주 vCenter(VC_HOST)가 없습니다 -- 게이트웨이는 이것을 인프라로 세지 않습니다"
               "(Operations 도구만 뜸). brcm-setup infra add 로 그 VCF(또는 vSphere)를 등록하세요.")
    if not infras:
        io.say("등록된 인프라가 없습니다 -- brcm-setup infra add")
        return
    io.say(f"등록된 인프라 {len(infras)}개 ({env.path})")
    if not any(i.role == "primary" for i in infras):
        io.warn("주 vCenter(VC_HOST)가 없어 게이트웨이가 아래 레거시·추가 VCF 를 띄우지 않습니다(플릿은 주 vCenter 로 만듦) "
                "-- 먼저 주 인프라를 등록하세요(brcm-setup infra add)")
    for n, i in enumerate(infras, 1):
        role = {"primary": "주, VC_HOST", "vcf": f"추가 VCF, FLEET_SDDC_MANAGERS 자리 {i.place}",
                "legacy": f"레거시, FLEET_LEGACY_VCENTERS 자리 {i.place}"}[i.role]
        io.say(f"{n}. {i.name}  [{i.kind}]  ({role})")
        if i.hosts:
            io.say("   주소: " + ", ".join(f"{w} {h}" for w, h in i.hosts))
        if i.accounts:
            io.say("   계정: " + ", ".join(i.accounts))
        for note in i.notes:
            io.say(f"   참고: {note}")


# ---------------------------------------------------------------- main
class Parser(argparse.ArgumentParser):
    """argparse with no abbreviations and one fixed error text.

    "--ops-pass X" was an abbreviation of --ops-password-env, so a password typed after it became a
    variable name; "unrecognized arguments: --ops-pasword=..." and "--yes: ignored explicit argument
    '<pw>'" printed the value back (review R706-5). No message of argparse's is shown: any of them may
    quote what was typed.
    """

    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: 인자가 맞지 않습니다 (입력한 값은 표시하지 않습니다) -- brcm-setup infra <add|list|remove> -h\n")


def parser() -> argparse.ArgumentParser:
    p = Parser(prog="brcm-setup infra", description=__doc__.split("\n\n")[0])
    p.add_argument("--env", default=DEFAULT_ENV)
    sub = p.add_subparsers(dest="command", required=True, parser_class=Parser)
    a = sub.add_parser("add", help="인프라 등록 (대화형, 또는 아래 옵션)")
    a.add_argument("--type", help="1 VCF 9.x | 2 VCF 5.x | 3 vSphere 8.0 | 4 vSphere 7.0 | 5 Avi | 6 Operations for Networks")
    for role in ("ops", "sddc", "vc", "nsx"):
        a.add_argument(f"--{role}-host")
    for role in ("ops", "sddc", "sso", "vc", "nsx"):
        a.add_argument(f"--{role}-user")
        a.add_argument(f"--{role}-password-env", metavar="ENV_NAME",
                       help="비밀번호를 담은 환경 변수의 이름 (값이 아니라 이름)")
    for role in ("avi", "ni"):
        a.add_argument(f"--{role}-host")
        a.add_argument(f"--{role}-user")
        a.add_argument(f"--{role}-password-env", metavar="ENV_NAME", help="비밀번호를 담은 환경 변수의 이름 (값이 아니라 이름)")
        a.add_argument(f"--{role}-verify-ssl", metavar="true|false")
    a.add_argument("--avi-tenant")
    a.add_argument("--ni-domain-type", metavar="LOCAL|LDAP")
    a.add_argument("--ni-domain-value")
    a.add_argument("--no-discover", action="store_true", help="SDDC Manager 에서 vCenter·NSX 주소를 읽지 않음")
    a.add_argument("--no-verify", action="store_true", help="저장 전 로그인 시험과 저장 뒤 vCenter 버전 확인을 건너뜀")
    a.add_argument("--swap-primary", action="store_true",
                   help="지금 주 VCF 보다 새로운 VCF 를 더할 때 그것을 주 VCF 로 바꾸고 지금 주 VCF 는 추가 VCF 로 (--yes 로는 바꾸지 않음). "
                        "--ops-host 를 함께 주면 Operations 도 새 VCF 의 것으로")
    a.add_argument("--disable-ops", action="store_true",
                   help="Operations(또는 Logs)가 있는 곳에 vSphere 를 주 인프라로 등록할 때 OPS_*·API_*·LOGS_*·NSX_* 주소·계정 줄을 "
                        "주석 처리 (VVF 는 아직 지원하지 않음, --yes 로는 끄지 않음)")
    r = sub.add_parser("remove", help="인프라 지우기 (바뀔 키를 보인 뒤 묻는다)")
    r.add_argument("name")
    for s in (a, r):
        s.add_argument("--dry-run", action="store_true", help="바뀔 키만 보이고 쓰지 않음 (네트워크도 쓰지 않음)")
        s.add_argument("--yes", "-y", action="store_true", help="저장·지우기 확인을 묻지 않음")
        s.add_argument("--restart", dest="restart", action="store_const", const=True, default=None)
        s.add_argument("--no-restart", dest="restart", action="store_const", const=False)
    sub.add_parser("list", help="등록된 인프라와 계정 키 유무")
    return p


PASSWORD_FLAGS = tuple(f"--{role}-password-env" for role in ("ops", "sddc", "sso", "vc", "nsx", "avi", "ni"))


def _refuse_password_values(argv: List[str]) -> None:
    for arg in argv:
        flag = arg.split("=", 1)[0]
        if flag.startswith("--") and "pass" in flag.lower() and flag not in PASSWORD_FLAGS:
            # Not even echoed back: the value is the thing that must not be shown.
            raise SystemExit("비밀번호는 명령줄로 받지 않습니다 -- 숨김 입력으로 묻거나, read -rs 로 받은 "
                             "변수의 이름을 --<역할>-password-env 로 주세요")


GONE_FLAGS = ("--move-primary", "--promote")


def _refuse_gone_flags(argv: List[str]) -> None:
    if any(arg.split("=", 1)[0] in GONE_FLAGS for arg in argv):
        # Scripts written for the round-2 wizard would otherwise get argparse's bare "bad argument".
        raise SystemExit("--move-primary·--promote 는 없어졌습니다(관리자 결정 2026-11-17) -- 마법사는 주 인프라를 레거시로 옮기거나 "
                         "레거시를 주 인프라로 올리지 않고, 그럴 때 무엇을 고칠지 안내합니다(옵션 없이 다시 실행)")


# Keys whose value decides what is registered. Two lines with different values are read differently:
# systemd and this wizard take the last, the gateway's load_env_file (brcm-setup check, ask) the first.
WATCHED = ("VC_", "NSX_", "OPS_", "API_", "LOGS_HOST", "BRCM_PRIMARY_", "FLEET_", "AVI_", "NI_")


def duplicates(env: EnvFile) -> List[str]:
    values: Dict[str, set] = {}
    for line in env.lines:
        m = _LINE.match(line)
        if m and m.group(1).startswith(WATCHED):
            values.setdefault(m.group(1), set()).add(parse_value(m.group(2)))
    return sorted(k for k, v in values.items() if len(v) > 1)


def main(argv: Optional[List[str]] = None, io: Optional[IO] = None, transport=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _refuse_password_values(argv)
    _refuse_gone_flags(argv)
    args = parser().parse_args(argv)
    io = io or IO(interactive=sys.stdin.isatty())
    try:
        env = EnvFile(args.env)
    except OSError as exc:
        io.warn(f"{args.env} 을(를) 읽지 못했습니다({type(exc).__name__}) -- 설치(install.sh)가 만든 파일이어야 합니다")
        return 1
    for key in duplicates(env):
        # Names only: the values may be passwords (R706r2-5).
        io.warn(f"{key} 이(가) 여러 줄에 서로 다른 값으로 있습니다 -- 서비스(systemd)와 이 마법사는 마지막 줄, brcm-setup check·ask 는 "
                "첫 줄을 읽습니다. brcm-setup config 로 한 줄만 남기세요(이 마법사가 그 키를 바꾸면 한 줄로 합칩니다)")
    if args.command == "list":
        show(env, io)
        return 0
    ask = Asker(io, args)
    saved = False
    try:
        if args.command == "add":
            checks = add(env, ask, io, transport)
            infra = None
        else:
            product = product_of(args.name)
            infra = remove_product(env, product) if product else remove(env, args.name, ask, io)
            checks = []
        if not env.changes:
            io.say("바뀐 것이 없습니다.")
            return 0
        io.say(f"바뀔 키 {len(env.changes)}개:")
        for line in env.describe():
            io.say(f"  {line}")
        if args.dry_run:
            io.say("(--dry-run: 쓰지 않았습니다)")
            return 0
        # The keys first, then the question: "remove sddc-b" once asked before showing it would empty twelve (R706-9).
        question = f"{infra.name} [{infra.kind}] 을(를) 지울까요?" if infra else "이대로 저장할까요?"
        if (infra or io.interactive) and not ask.confirm(question, infra is None):
            raise Abort("취소했습니다 -- 아무것도 바꾸지 않았습니다")
        count = len(env.changes)
        env.save()
        saved = True
        io.say(f"저장했습니다: {env.path} (키 {count}개)")
        if checks and not args.no_verify:
            verify(checks, env, io, transport)
        if args.restart is None:
            restart = io.interactive and ask.ask_yes("지금 서비스를 다시 시작해 적용할까요?", False)
        else:
            restart = args.restart
    except Abort as exc:
        io.warn(str(exc))
        return 1
    except (EOFError, KeyboardInterrupt):
        io.warn("중단했습니다 -- " + ("저장은 끝났고 서비스는 다시 시작하지 않았습니다(brcm-setup restart)" if saved
                                     else "아무것도 바꾸지 않았습니다"))
        return INTERRUPTED
    except (OSError, RuntimeError) as exc:
        io.warn(f"저장하지 못했습니다: {mask(str(exc), [])}")
        return 1
    if restart:
        return RESTART
    io.say("적용하려면: brcm-setup restart")
    return 0


if __name__ == "__main__":
    sys.exit(main())
