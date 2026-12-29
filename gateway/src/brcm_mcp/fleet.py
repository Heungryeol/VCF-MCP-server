"""VCF fleet: find every VCF instance's vCenter and NSX and answer from the right one.

A large site has several VCF instances (one SDDC Manager each), and every
instance has a management and workload domains, each with its own vCenter
and NSX. The env file names one vCenter/NSX per product; the fleet adds the
rest without anyone typing their accounts:

  FLEET_SDDC_MANAGERS  sddc-a.lab,sddc-b.lab     (one per VCF instance)
  FLEET_SDDC_USER / FLEET_SDDC_PASSWORD           an SDDC Manager ADMIN account

At start the gateway signs in to each SDDC Manager, reads its domains, their
vCenters and NSX clusters, and the accounts SDDC Manager keeps for them
(/v1/credentials, admin only), and builds one more copy of vcenter_* and
nsx_* per domain (vcenter_query also runs that domain's vSAN pre-check).
Those copies are NOT mounted -- mounting the same product twice would
register every tool name twice and grow the tool list of a 16K model -- the
middleware below calls them instead when a question names the domain,
instance, vCenter or NSX ("ks-wld01 의 VM 목록").

Legacy vCenters (2026-11-13, user): a vCenter that no SDDC Manager knows -- a
vSphere 7 site kept beside VCF -- is listed by hand:

  FLEET_LEGACY_VCENTERS  ks-vcs8.rainbow.lab,ks-vcs7.rainbow.lab
  FLEET_LEGACY_1_USER / FLEET_LEGACY_1_PASSWORD   the first listed vCenter's own account
  FLEET_LEGACY_2_USER / FLEET_LEGACY_2_PASSWORD   the second's, and so on: the number is the
                                                  comma place as written ("a,,b": b is 3)
  FLEET_LEGACY_USER / FLEET_LEGACY_PASSWORD       the account of those with no numbered one
                                                  (unset = VC_USER / VC_PASSWORD)

Each item is a host: a scheme, a path and a port are taken off, and an item that
is still no host name (a login before "@", a space, a ";") is left out by its
place number alone -- its text is never logged, it may hold a password.

The lab's legacy vCenters share one account; a customer's need not (the admin,
2026-11-14), so each may have its own, by its place in the list. The user and
the password fall through the three steps separately. The log says which step
gave each vCenter its account, never a value. A vCenter no step gives an account
is not signed in to and shows as "no account"; the others and the VCF domains
are served (CLAUDE.md 3).

Each becomes a Domain of kind LEGACY under the pseudo-instance "legacy" with a
vcenter copy only, so "ks-vcs7 의 VM 목록" reaches it like any domain and the
infrastructure overview (infra.py) can tell VCF from legacy rows.

Skeleton (admin decision 2026-10-15: start with the admin accounts SDDC
Manager returns; read-only service accounts per device come later, README
8-10). Passwords stay in memory: never logged, never written, masked in
every printout. Unverified on the lab: the response shapes below follow the
SDDC Manager public API (/v1/tokens, /v1/domains, /v1/vcenters,
/v1/nsxt-clusters, /v1/credentials); `brcm-setup fleet-probe` prints what
the lab returns, passwords masked.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

log = logging.getLogger("brcm_mcp.fleet")

# Products that live per domain. Operations and Logs are one per fleet and
# stay as configured.
PER_DOMAIN = ("vcenter", "nsx")

# The pseudo-instance and kind of a hand-listed legacy vCenter. Not a host name, so
# it cannot collide with an SDDC Manager; "legacy/ks-vcs7" is the domain key.
LEGACY_INSTANCE = "legacy"
LEGACY_KIND = "LEGACY"

# The gateway's own "ask the default vCenter" (handover's target summary, admin decision 11-17): a sentence that names a
# target -- "ks-vcs7 VM 토폴로지" to find a VM called ks-vcs7 -- sent to the mounted vCenter, not to that target's copy.
# Only the gateway writes it, and the router takes it out before the product reads the sentence.
DEFAULT_MARK = "[default-vcenter-only]"

# The VM the hand-over already found in a target's copy ((target key, name in lower case)), while it asks that copy
# about it: handover._target_summary probed it a moment ago, and the router would only ask the same thing again.
KNOWN_VM = contextvars.ContextVar("brcm_fleet_known_vm", default=None)

# Set while the gateway reads the default vCenter for an answer of its own (statefine.py's verdict over several
# infrastructures): not a turn of the conversation. The router keeps `last`, `latest` and the user's page as they were
# and counts the read, so the next "나머지 보여줘" asks the user's list again and pages to where the user was, as it does
# for a copy (Target.side_calls) -- the read replaced the default vCenter's own continuation, and "VM 목록 보여줘" ->
# "인프라 상태 괜찮아?" -> "나머지 보여줘" had nothing left to continue (review R783-5).
SIDE_READ = contextvars.ContextVar("brcm_fleet_side_read", default=False)

# The name of an object the mounted Operations itself has just reported on, while the gateway reads that object's alerts (issuesfirst.py). A legacy
# vCenter's name is refused at Operations because an answer to it would be another environment's value; here the reader takes only an answer whose first line
# says that the alerts are this object's (#1224: "가장 먼저 볼 것: ks-vcs7", and then "Operations 조회 실패").
# Set too for a question that Operations offered itself under its table of VMs, about the VM in it of that name (rowpick.its_own_chip).
OF_OBJECT = contextvars.ContextVar("brcm_fleet_of_object", default="")

# "나머지 보여줘" after the gateway's own questions replaced what a copy continues: the user's list is asked again and
# paged up to where the user was (FleetRouter._replay), at most this many pages deep -- deeper, the reply says so.
REPLAY_PAGES = 3
# The router's page memory of the default domain, per product (FleetRouter._on_default): no domain key starts so.
DEFAULT_PAGES = "(default)/"


def note_side_call(target: "Target") -> None:
    """The gateway asked `target`'s copy a question of its own, outside the router (Target.side_calls)."""
    target.side_calls += 1


# The env names each product's Config.from_env reads, per product, for the
# account a target overrides.
ENV_NAMES = {
    "vcenter": ("VC_HOST", "VC_USER", "VC_PASSWORD"),
    "nsx": ("NSX_HOST", "NSX_USER", "NSX_PASSWORD"),
}


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    return default if raw == "" else raw not in ("0", "false", "no", "off")


def _ops_env(name: str) -> str:
    # The Operations product reads API_*; backends.apply_env_aliases copies OPS_*
    # there only when API_* is unset. Read in the same order, or fleet and the
    # product could reach two different Operations (refactor review 2026-10-16).
    return os.getenv(f"API_{name}") or os.getenv(f"OPS_{name}", "")


def _tls_verify(verify_ssl: bool, ca_bundle: str) -> Any:
    """An explicit VERIFY_SSL=false wins over a CA bundle, as in the products:
    a stale *_CA_BUNDLE line once crash-looped them (refactor review 2026-10-16)."""
    if not verify_ssl:
        return False
    return ca_bundle or True


_LEGACY_NUMBERED = re.compile(r"FLEET_LEGACY_(\d+)_(USER|PASSWORD)")


def _is_set(name: str) -> bool:
    # Whitespace alone is a line left half-filled, not an account: taken as set it hid the next step's
    # value and signed in with a blank (re-QA 605-60). Only the test strips; the value is kept whole.
    return bool((os.environ.get(name) or "").strip())


@dataclass
class LegacyAccount:
    """The account of one FLEET_LEGACY_VCENTERS entry and the env name each half came from ("" = unset)."""
    user: str = ""
    password: str = field(default="", repr=False)
    user_from: str = ""
    password_from: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.user.strip() and self.password.strip())

    @property
    def split(self) -> bool:
        """Both halves found, at different steps: legitimate (a shared user, an own password) and also
        what a half-filled numbered pair looks like."""
        return self.complete and self.source.startswith("user from")

    @property
    def source(self) -> str:
        """Where the account came from, for the log: names only -- no value, no length."""
        if not self.user_from or not self.password_from:
            return (f"user from {self.user_from or '(not set)'}, "
                    f"password from {self.password_from or '(not set)'}")
        stem = self.user_from[:-len("USER")]
        if self.password_from.upper() == (stem + "PASSWORD").upper():
            return stem + "*"
        return f"user from {self.user_from}, password from {self.password_from}"


# What a listed vCenter may be once the scheme, the path and the port are off: a DNS name, an IPv4
# address, or an IPv6 address.
_HOST_SHAPE = re.compile(r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?\.?|[0-9a-f]*:[0-9a-f:.]+", re.I)
# RFC 1035's bounds. The shape alone let a 100,000-character item through as a vCenter's name -- in the start log,
# the domain key and every answer that names the infrastructure (review R605-20).
_HOST_MAX, _LABEL_MAX = 253, 63


def _is_host(host: str) -> bool:
    """Whether `host` is a DNS name or an IP address a client can be made for. The shape regex took "::::" and
    "1:2" as IPv6 and "999.1.1.1" as a name: each became a vCenter that never answers, named in every list (R605-20)."""
    import ipaddress
    if not host or len(host) > _HOST_MAX or not _HOST_SHAPE.fullmatch(host):
        return False
    if ":" in host or re.fullmatch(r"[\d.]+", host):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return False
        return True
    return all(0 < len(label) <= _LABEL_MAX for label in host.rstrip(".").split("."))


def _legacy_host(item: str) -> Optional[str]:
    """The host of one FLEET_LEGACY_VCENTERS item, "" for an empty place, None when it is no host.

    The item was kept as written but for the scheme, and what was written became the vCenter's name:
    the start log, the domain key, the infrastructure's name in answers and chips. A pasted URL with
    its login ("https://user:secret@vc7.lab/") put the password in all of them, "vc7.lab:443" and
    "vc7.lab/ui" were names no question says and a second domain beside "vc7.lab", and "a.lab;b.lab"
    was one vCenter that never answers (review R605-3, R605-16). So only the host is kept, and an
    item that still is not one is refused whole -- nothing of it is returned, so nothing of it can be
    logged: which part was the secret is not known.
    """
    item = item.strip()
    if not item:
        return ""
    if "@" in item or ";" in item or any(c.isspace() for c in item):
        return None
    host = re.split(r"[/?#]", item.split("://", 1)[-1], maxsplit=1)[0]
    if host.startswith("["):                      # [fe80::1]:443
        host, _, port = host[1:].partition("]")
        if port and not re.fullmatch(r":\d+", port):
            return None
    elif host.count(":") == 1:                    # more colons are a bare IPv6 address, which has no port
        host, _, port = host.partition(":")
        if not port.isdigit():
            return None
    return host if _is_host(host) else None


def _legacy_places(raw: str) -> Tuple[List[str], List[int], int, List[int]]:
    """(the vCenters listed, the comma place of each from 1, the number of places, the places whose
    item is no host name).

    The place is counted as the operator wrote the commas: "a,,b,c" makes b the third. Dropping the
    empty item first made c the third, and c signed in with the account written for b -- a lockout
    on someone else's vCenter (re-QA 605-56). Empty places at the end are not places: a trailing
    comma moves no number. An item that is no host name keeps its place for the same reason and is
    left out like an empty one.
    """
    items = [_legacy_host(h) for h in raw.split(",")]
    while items and items[-1] == "":
        items.pop()
    places = [n for n, h in enumerate(items, 1) if h]
    return [h for h in items if h], places, len(items), [n for n, h in enumerate(items, 1) if h is None]


def _legacy_accounts(places: List[int], slots: int) -> Tuple[List[LegacyAccount], List[str], List[str]]:
    """(the account of the vCenter at each of `places`, the numbered names past the list, those of an
    empty place). Names only, sorted.

    Each half is the first set of FLEET_LEGACY_<n>_*, FLEET_LEGACY_*, VC_*, on its own: a site that
    shares the user and differs in the password writes the password alone. An empty value is unset,
    as everywhere in this file -- the env template ships the names empty.
    A number that is no vCenter's place is most likely a miscount, and its vCenter would silently sign
    in with the shared account: named in a warning. 0 is not a place in the list and is left alone.
    """
    def first(names: List[str]) -> Tuple[str, str]:
        return next(((os.environ[n], n) for n in names if _is_set(n)), ("", ""))
    accounts = []
    for n in places:
        user, user_from = first([f"FLEET_LEGACY_{n}_USER", "FLEET_LEGACY_USER", "VC_USER"])
        password, password_from = first([f"FLEET_LEGACY_{n}_PASSWORD", "FLEET_LEGACY_PASSWORD", "VC_PASSWORD"])
        accounts.append(LegacyAccount(user, password, user_from, password_from))
    taken = {f"FLEET_LEGACY_{n}_{half}" for n in places for half in ("USER", "PASSWORD")}
    stray, empty = [], []
    for name in os.environ:
        found = _LEGACY_NUMBERED.fullmatch(name)
        if not found or not _is_set(name) or int(found.group(1)) == 0 or name in taken:
            continue
        # "01" is not the name read for the first vCenter: said, like a number past the list.
        gap = found.group(1) == str(int(found.group(1))) and int(found.group(1)) <= slots
        (empty if gap else stray).append(name)
    return accounts, sorted(stray), sorted(empty)


def _manager_places(raw: str) -> Tuple[List[str], List[int], bool, List[Tuple[int, int]]]:
    """(the SDDC Managers listed, the comma places of the items that were no host name, whether "auto" is listed,
    [(place, the earlier place of the same SDDC Manager)] for an item listed twice).

    The same host rule as a legacy vCenter (_legacy_host): the list was kept as written but for the
    scheme and a trailing "/", so "https://admin@local:secret@sddc.lab" became the SDDC Manager's
    name -- the instance's name in the start log, the domain keys and the infrastructure answers
    (review R605-11). An item that is no host name is refused whole and said by its place only.
    The same SDDC Manager twice ("sddc-a.lab,sddc-a.lab:443") signed in twice and listed every domain
    twice: the later one is dropped and said (review R662-2).
    """
    managers: List[str] = []
    rejected: List[int] = []
    repeats: List[Tuple[int, int]] = []
    first: Dict[str, int] = {}
    auto = False
    for place, item in enumerate(raw.split(","), 1):
        item = item.strip()
        if not item:
            continue
        if item.split("://")[-1].strip("/").lower() == "auto":      # "https://auto" was the keyword before (R662-5)
            auto = True
            continue
        host = _legacy_host(item)
        if not host:
            rejected.append(place)
        elif _host_key(host) in first:
            repeats.append((place, first[_host_key(host)]))
        else:
            first[_host_key(host)] = place
            managers.append(host)
    return managers, rejected, auto, repeats


def manager_notes(config: "FleetConfig") -> List[Tuple[int, str]]:
    """The start log's and the probe's lines for refused FLEET_SDDC_MANAGERS items. Numbers only."""
    return [(logging.WARNING, f"FLEET_SDDC_MANAGERS place {place} is not a host name -- skipped "
                              "(write the host alone: no user@, no spaces, no ';'; its value is not logged)")
            for place in sorted(set(config.managers_rejected))] + \
        [(logging.WARNING, f"FLEET_SDDC_MANAGERS place {place} not used: same SDDC Manager as place {earlier}")
         for place, earlier in config.managers_repeats]


@dataclass
class FleetConfig:
    managers: List[str] = field(default_factory=list)
    # FLEET_SDDC_MANAGERS=auto: the SDDC Managers come from VCF Operations, whose
    # relationships run fleet -> VCF instance -> management/workload domains
    # (admin, 2026-10-16). Accounts still come from each SDDC Manager.
    auto: bool = False
    ops_host: str = ""
    ops_user: str = ""
    ops_password: str = field(default="", repr=False)
    ops_auth_source: str = ""
    ops_verify_ssl: bool = True
    ops_ca_bundle: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    verify_ssl: bool = True
    ca_bundle: str = ""
    timeout: float = 60.0
    discovery_timeout: float = 60.0
    products: Tuple[str, ...] = PER_DOMAIN
    legacy: List[str] = field(default_factory=list)
    legacy_user: str = ""
    legacy_password: str = field(default="", repr=False)
    # One per `legacy` entry, in its order (a name listed twice keeps both places: the first one's
    # account is the vCenter's). Empty for a config built by hand: the shared account above is used.
    legacy_accounts: List[LegacyAccount] = field(default_factory=list)
    # FLEET_LEGACY_<n>_* names whose number is no place in the list: names only, for one warning.
    legacy_stray: List[str] = field(default_factory=list)
    # The comma place (from 1) of each `legacy` entry and the number of places; a place between two
    # commas with nothing in it has no entry. Empty for a config built by hand: 1, 2, 3...
    legacy_places: List[int] = field(default_factory=list)
    legacy_slots: int = 0
    # FLEET_LEGACY_<n>_* names whose place in the list is empty: names only.
    legacy_empty: List[str] = field(default_factory=list)
    # The places whose item was no host name (_legacy_host). Numbers only: the item itself is not kept,
    # so a login pasted into it has nowhere to show from.
    legacy_rejected: List[int] = field(default_factory=list)
    # The same for FLEET_SDDC_MANAGERS: the places (from 1, as written) of items that were no host name.
    managers_rejected: List[int] = field(default_factory=list)
    # (place, earlier place) of an SDDC Manager listed twice: the later one is not used.
    managers_repeats: List[Tuple[int, int]] = field(default_factory=list)

    def legacy_place(self, index: int) -> int:
        return self.legacy_places[index] if index < len(self.legacy_places) else index + 1

    def legacy_account(self, index: int) -> LegacyAccount:
        """The account of the `index`-th (0-based) FLEET_LEGACY_VCENTERS entry."""
        if index < len(self.legacy_accounts):
            return self.legacy_accounts[index]
        # Built by hand, not from the env: which env name it was is not known, so none is claimed.
        return LegacyAccount(self.legacy_user, self.legacy_password, "legacy_user", "legacy_password")

    @classmethod
    def from_env(cls) -> "FleetConfig":
        managers, managers_rejected, auto, managers_repeats = _manager_places(os.getenv("FLEET_SDDC_MANAGERS", ""))
        products = tuple(p.strip() for p in os.getenv("FLEET_PRODUCTS", ",".join(PER_DOMAIN)).split(",")
                         if p.strip() in PER_DOMAIN)
        def num(name, default):
            try:
                return float(os.getenv(name, "") or default)
            except ValueError:
                return default
        timeout, discovery_timeout = num("FLEET_TIMEOUT", 60.0), num("FLEET_DISCOVERY_TIMEOUT", 60.0)
        # Unset = the vCenter's: SDDC Manager signs in with the SSO admin, which is
        # often the VC_* account, and a lab without trusted certificates for
        # vCenter has none for SDDC Manager either (admin, 2026-10-15).
        vc_verify = _bool("VC_VERIFY_SSL", True)
        legacy, legacy_places, legacy_slots, legacy_rejected = _legacy_places(os.getenv("FLEET_LEGACY_VCENTERS", ""))
        legacy_accounts, legacy_stray, legacy_empty = _legacy_accounts(legacy_places, legacy_slots)
        return cls(managers=managers, user=os.getenv("FLEET_SDDC_USER") or os.getenv("VC_USER", ""),
                   password=os.getenv("FLEET_SDDC_PASSWORD") or os.getenv("VC_PASSWORD", ""),
                   verify_ssl=_bool("FLEET_VERIFY_SSL", vc_verify),
                   ca_bundle=os.getenv("FLEET_CA_BUNDLE") or os.getenv("VC_CA_BUNDLE", ""),
                   timeout=timeout, discovery_timeout=discovery_timeout, products=products,
                   auto=auto, ops_host=_ops_env("HOST").split("://")[-1].split("/")[0],
                   ops_user=_ops_env("USER"), ops_password=_ops_env("PASSWORD"),
                   ops_auth_source=_ops_env("AUTH_SOURCE"),
                   ops_verify_ssl=_bool("API_VERIFY_SSL", _bool("OPS_VERIFY_SSL", True)),
                   ops_ca_bundle=_ops_env("CA_BUNDLE"),
                   legacy=legacy,
                   legacy_user=os.getenv("FLEET_LEGACY_USER") or os.getenv("VC_USER", ""),
                   legacy_password=os.getenv("FLEET_LEGACY_PASSWORD") or os.getenv("VC_PASSWORD", ""),
                   legacy_accounts=legacy_accounts, legacy_stray=legacy_stray,
                   legacy_places=legacy_places, legacy_slots=legacy_slots, legacy_empty=legacy_empty,
                   legacy_rejected=legacy_rejected, managers_rejected=managers_rejected,
                   managers_repeats=managers_repeats)

    @property
    def sddc(self) -> bool:
        """Whether any SDDC Manager is to be read (listed, or found through Operations)."""
        return bool(self.managers) or self.auto

    @property
    def enabled(self) -> bool:
        # A list of nothing but refused items still starts the fleet: the warning that says why no
        # legacy vCenter shows is made there, and with the fleet off nothing would say it.
        return self.sddc or bool(self.legacy) or bool(self.legacy_rejected) or bool(self.managers_rejected)

    def problems(self) -> List[str]:
        if not self.enabled:
            return []
        # A legacy vCenter without an account is not a problem of the fleet: it alone is left out
        # (legacy_missing), where it once kept every VCF domain from loading (re-QA 605-57).
        missing: List[str] = []
        if not self.sddc:
            return []
        missing += [n for n, v in (("FLEET_SDDC_USER", self.user), ("FLEET_SDDC_PASSWORD", self.password)) if not v]
        if self.auto:
            missing += [n for n, v in (("OPS_HOST", self.ops_host), ("OPS_USER", self.ops_user),
                                       ("OPS_PASSWORD", self.ops_password)) if not v]
        return [f"{n} is not set" for n in missing]

    def legacy_missing(self, index: int) -> List[str]:
        """The env names to set for the `index`-th legacy vCenter to have an account ([] = it has one)."""
        accounts = [self.legacy_account(i) for i in range(len(self.legacy))]
        out = []
        for half in ("USER", "PASSWORD"):
            without = [i for i, acc in enumerate(accounts) if not getattr(acc, half.lower()).strip()]
            if index in without:
                # Every vCenter without one: the shared name is what to set. Only some: theirs.
                out.append(f"FLEET_LEGACY_{half}" if len(without) == len(accounts)
                           else f"FLEET_LEGACY_{self.legacy_place(index)}_{half}")
        return out


def legacy_only(config: FleetConfig) -> Optional[FleetConfig]:
    """The config without its SDDC Managers, when problems() is the SDDC Managers' and legacy vCenters are listed;
    None when nothing is left to load.

    problems() is only ever the SDDC Managers' (their account, Operations' for auto) -- a legacy vCenter signs in with
    its own -- yet it kept the whole fleet from loading, and with it legacy vCenters whose account was fine
    (review R605-10, re-QA 605-65). A list of refused items alone still loads, to say why (FleetConfig.enabled)."""
    if not (config.legacy or config.legacy_rejected):
        return None
    from dataclasses import replace
    return replace(config, managers=[], auto=False)


def fleet_left(alone: Optional[FleetConfig]) -> str:
    """What still loads once the SDDC Managers are not read (legacy_only's config, or None): said with every problem.
    A list of refused items alone loads to say why, and "the legacy vCenters still load" over "0 domain(s) found" said
    what did not happen (review R761-6)."""
    if alone is None:
        return "fleet not loaded"
    if not alone.legacy:
        return "SDDC Managers not read; no legacy vCenter to load either (every FLEET_LEGACY_VCENTERS item was refused)"
    return "SDDC Managers not read; the legacy vCenters still load"


@dataclass
class Account:
    host: str
    user: str
    password: str = field(repr=False)


@dataclass
class Domain:
    """One domain of one VCF instance, with the accounts SDDC Manager keeps."""
    instance: str                       # the SDDC Manager host
    name: str
    kind: str = ""                      # MANAGEMENT / VI
    fleet: str = ""                     # the VCF fleet above the instance, when Operations said
    vcenter: Optional[Account] = None
    nsx: Optional[Account] = None
    # The instance as the key writes it, when its short name does not tell it from another listed SDDC Manager
    # (tell_sites_apart); "" is the short name.
    site: str = ""

    @property
    def key(self) -> str:
        return f"{self.site or _short(self.instance)}/{self.name}"

    @property
    def legacy(self) -> bool:
        """A hand-listed vCenter outside VCF (FLEET_LEGACY_VCENTERS), not an SDDC Manager's domain."""
        return self.kind == LEGACY_KIND

    def labels(self) -> List[str]:
        """Words a question may use to name this domain.

        Not the instance (SDDC Manager) name: it names every domain of the
        instance, so it cannot pick one (QA 2026-10-15). Not product words or
        generic names either: a vCenter called "vcenter" would take every
        "vCenter 인증서" question.
        """
        out = [self.key, self.name]                 # "sddc-b/ks-m01" picks one of two "ks-m01"
        for acc in (self.vcenter, self.nsx):
            if acc and acc.host:
                # An IP has no short name: "192.168.10.21" shortened is "192",
                # and "VLAN 192 포트그룹" went to that domain (QA 2026-10-16).
                out += [acc.host] + ([] if _is_ip(acc.host) else [_short(acc.host)])
        return [w.lower() for w in dict.fromkeys(out)
                if w and len(w) >= 3 and w.lower() not in GENERIC_NAMES]


GENERIC_NAMES = {"vcenter", "vc", "nsx", "nsxt", "nsx-t", "sddc", "sddc-manager", "sddcmanager", "vsan",
                 "ops", "vcf", "esx", "esxi", "manager", "mgmt", "management", "test", "lab", "prod",
                 "default", "domain", "workload", "cluster", "host", "vm", "admin",
                 # The appliance's own words: a legacy vCenter listed as "vcsa.corp.local" took every "VCSA 인증서 만료
                 # 알림" to its vCenter-tools-only reply (review R705-5). The FQDN still names it.
                 "vcsa", "vcs", "psc", "vami", "appliance"}


def _is_ip(host: str) -> bool:
    # "10.0.0.5" shortened is "10": an IP is compared whole, never by its first part.
    return bool(re.fullmatch(r"[\d.]+|[0-9a-f]*:[0-9a-f:]+", (host or "").lower()))


def _short(host: str) -> str:
    return (host or "").split(".")[0]


def _host_key(host: str) -> str:
    return (host or "").lower().rstrip(".")


def _same_host(a: str, b: str) -> bool:
    """Whole names when both have dots: sddc-manager.site-a and .site-b are two
    instances (QA B2); a short name matches the FQDN it starts."""
    a, b = _host_key(a), _host_key(b)
    if "." in a and "." in b:
        return a == b
    return _short(a) == _short(b)


def tell_sites_apart(domains: List[Domain]) -> None:
    """Key the domains of two SDDC Managers that share a short name by the whole instance name.

    sddc-a.site1.lab and sddc-a.site2.lab are two sites (FLEET_SDDC_MANAGERS compares items whole, as it should: the
    other site is not swallowed -- review R662-7), but both management domains were "sddc-a/ks-m01": the probe, the
    router's "ambiguous domain" reply and the infrastructure answers could not say which was which, and the key itself
    named both (R662-8). Only those instances: every other key stays as it was, so a key an operator wrote keeps working.
    """
    hosts: Dict[str, set] = {}
    for d in domains:
        if not d.legacy:
            hosts.setdefault(_short(d.instance).lower(), set()).add(_host_key(d.instance))
    for d in domains:
        if not d.legacy and len(hosts.get(_short(d.instance).lower(), ())) > 1:
            d.site = _host_key(d.instance)


def _attach_sddc(sddc: str, fleet: str, managers: List[str], fleet_of: Dict[str, str]) -> None:
    """Record the fleet of the SDDC Manager Operations named, and add it to
    `managers` unless it is already listed.

    One function for discover() and the --probe printout, which had their own
    copies: a probe that kept the fleet differently would show a mapping the
    gateway does not use (review 2026-10-16). A listed short name ("sddc01"
    for sddc01.lab) keeps the fleet too, since domains are looked up by the
    name as listed.
    """
    fleet_of[_host_key(sddc)] = fleet
    listed = False
    for m in managers:
        if _same_host(m, sddc):
            fleet_of[_host_key(m)] = fleet
            listed = True
    if not listed:
        managers.append(sddc)


def masked(text: str, secrets: List[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "****")
    return text


_ERROR_KEYS = ("error", "detail", "why", "message", "reason")


def scrubbed(payload: Any, account: Optional["Account"]) -> Any:
    """`payload` with the account it was read with taken out of what a product said went wrong.

    A copy's error text is the product's and goes into answers as it is; none carries the account
    today, but a client library that puts the URL or the login in its exception would hand the
    password to the model (re-QA 605-59). Only error texts -- the strings under an error key, and
    every string of a failed answer -- are touched, and of the account only the password and a full
    sign-in name ("user@domain"). The products are not changed (CLAUDE.md 1).
    """
    if account is None or not isinstance(payload, (dict, list)):
        return payload
    # The password, when it is long enough to be nothing else, and the user only as a whole sign-in name
    # with its domain ("svc@vsphere.local"). A bare user name is an ordinary word: SDDC Manager hands out
    # the NSX account "admin", and taking that out of a failed NSX answer turned "Ask the NSX
    # administrator" into "****istrator" and the segment "admin-seg-01" into "****-seg-01" (re-QA 605-62);
    # a four-character password "1234" did the same to host names and build numbers.
    password = account.password if account.password and len(account.password.strip()) >= 8 else ""
    user = account.user if account.user and "@" in account.user and len(account.user.strip()) >= 8 else ""
    if not (password or user):
        return payload
    whole_user = re.compile(r"(?<![\w.@-])" + re.escape(user) + r"(?![\w@-])") if user else None
    # A client library that puts the URL in its exception writes the password URL-encoded
    # ("p%40ss%21word"), which a plain replace never finds (review R605-11).
    from urllib.parse import quote, quote_plus
    # httpx and urllib3 write the userinfo with the sub-delims kept ("p%40ss!word"): that form too (review R662-3).
    secrets = list(dict.fromkeys(v for v in (password, quote(password, safe=""), quote_plus(password),
                                             quote(password, safe="!$&'()*+,;=")) if v))

    def clean(text: str) -> str:
        for secret in secrets:
            text = text.replace(secret, "****")
        return whole_user.sub("****", text) if whole_user else text

    def walk(node: Any, hot: bool) -> Any:
        if isinstance(node, str):
            return clean(node) if hot else node
        if isinstance(node, list):
            return [walk(v, hot) for v in node]
        if isinstance(node, dict):
            # An error given as an object ({"error": {"message": ...}}) marks a failed answer as a text does.
            failed = hot or isinstance(node.get("error"), (str, dict)) or node.get("ok") is False \
                or node.get("authenticated") is False or node.get("reachable") is False
            return {k: walk(v, failed or k in _ERROR_KEYS) for k, v in node.items()}
        return node
    return walk(payload, False)


# ---------------------------------------------------------------- discovery
class SddcManager:
    """The few read calls discovery needs. Admin token from /v1/tokens."""

    def __init__(self, host: str, config: FleetConfig, transport=None):
        import httpx
        self.host = host
        self.config = config
        verify: Any = _tls_verify(config.verify_ssl, config.ca_bundle)
        # An IPv6 address goes back in brackets: the listed "[fd00::10]:443" is kept as its host alone (R662-1).
        self._http = httpx.AsyncClient(base_url=f"https://[{host}]" if ":" in host else f"https://{host}", verify=verify, timeout=config.timeout,
                                       transport=transport, headers={"Accept": "application/json"})
        self._token = ""
        self.last_meta: Dict[str, Any] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def login(self) -> None:
        r = await self._http.post("/v1/tokens", json={"username": self.config.user,
                                                      "password": self.config.password})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"SDDC Manager {self.host} login HTTP {r.status_code}")
        self._token = (r.json() or {}).get("accessToken") or ""
        if not self._token:
            raise RuntimeError(f"SDDC Manager {self.host} login returned no token")

    async def elements(self, path: str, **params) -> List[Dict[str, Any]]:
        """Every element of a paged list.

        Every request asks for pageSize 100, the first without a page number,
        and the next numbers follow the server's own pageMetadata.pageNumber:
        mixing the server default size on page one with size 100 after it lost
        elements (QA 2026-10-15), and whether pages count from 0 or 1 is the
        server's to say.
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        query: Dict[str, Any] = dict(params, pageSize=100)
        for fetched in range(1, 1001):             # pages read; 1000 stops a server that never ends
            r = await self._http.get(path, params=query, headers={"Authorization": f"Bearer {self._token}"})
            if r.status_code >= 400:
                raise RuntimeError(f"SDDC Manager {self.host} GET {path} HTTP {r.status_code}")
            body = r.json() or {}
            rows = body.get("elements") or []
            fresh = [e for e in rows if str(e.get("id") or e) not in seen]
            seen.update(str(e.get("id") or e) for e in rows)
            out += fresh
            meta = body.get("pageMetadata") or {}
            self.last_meta = meta
            number, total = meta.get("pageNumber"), meta.get("totalPages") or 1
            # Counting pages read, not page numbers, works for 0- and 1-based servers.
            if not fresh or fetched >= total or len(out) >= int(meta.get("totalElements") or 10 ** 9):
                return out
            if number is None:
                # No page number to follow: assume 0-based and say so, rather than stop at page one.
                log.warning("fleet: %s %s has no pageMetadata.pageNumber; reading on from page %d",
                            self.host, path, fetched)
                number = fetched - 1
            query = dict(params, pageSize=100, pageNumber=int(number) + 1)
        return out


_HOSTLIKE = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}|\d{1,3}(?:\.\d{1,3}){3}")
_HOST_KEYS = re.compile(r"sddc|fqdn|host|address|url|endpoint", re.I)


@dataclass
class OpsInstance:
    """A VCF instance as Operations sees it, and where its SDDC Manager is."""
    name: str
    fleet: str = ""
    domains: List[Tuple[str, str]] = field(default_factory=list)     # (name, kind)
    sddc: str = ""
    why: str = ""                       # which field gave `sddc`, for the probe and the log
    candidates: List[str] = field(default_factory=list)
    parents: List[Tuple[str, str]] = field(default_factory=list)     # (name, kind), for the probe


class OpsTree:
    """fleet -> VCF instance -> domains from VCF Operations relationships.

    Lab (VCF 9.1.1, 2026-10-16): the instance's identifier SDDCManager_Hostname
    holds the SDDC Manager FQDN; its parents are Universe and VCF World (VCFWorld).

    Read only: token, resources of kind VcfAdapterInstance, each one's parents,
    children and properties. Names of the fleet kind and of the field that
    holds the SDDC Manager address were not seen in the lab yet, so the
    search is by shape: a parent whose kind says "fleet"; an identifier or
    property whose key names a host and whose value is a host name; the
    VCF_DEPLOYMENT child (the lab's "ks-sddc9-mgr", 2026-10-08), completed
    with the DNS domain of OPS_HOST when it has no dots.

    Discovery signs in with the SDDC Manager admin password, so only an
    address under an identifier/property key that says "sddc" (and names no
    other product), not guessed, and
    is not this env's vCenter/NSX/Operations is used; every other one is a
    candidate the probe prints for FLEET_SDDC_MANAGERS (QA B1: a collector
    host, a vCenter or NSX URL was taken and got the password).
    """

    def __init__(self, config: FleetConfig, transport=None):
        import httpx
        self.config = config
        verify: Any = _tls_verify(config.ops_verify_ssl, config.ops_ca_bundle)
        self._http = httpx.AsyncClient(base_url=f"https://{config.ops_host}/suite-api", verify=verify,
                                       timeout=config.timeout, transport=transport,
                                       headers={"Accept": "application/json"})

    async def aclose(self) -> None:
        await self._http.aclose()

    async def login(self) -> None:
        body = {"username": self.config.ops_user, "password": self.config.ops_password}
        if self.config.ops_auth_source:
            body["authSource"] = self.config.ops_auth_source
        r = await self._http.post("/api/auth/token/acquire", json=body,
                                  headers={"Content-Type": "application/json"})
        if r.status_code != 200 or not (r.json() or {}).get("token"):
            raise RuntimeError(f"Operations {self.config.ops_host} login HTTP {r.status_code}")
        self._http.headers["Authorization"] = f"vRealizeOpsToken {r.json()['token']}"

    async def _get(self, path: str, **params) -> Dict[str, Any]:
        r = await self._http.get(path, params=params or None)
        if r.status_code != 200:
            raise RuntimeError(f"Operations GET {path} HTTP {r.status_code}")
        return r.json() or {}

    async def _related(self, rid: str, kind: str) -> List[Tuple[str, str, Dict[str, Any]]]:
        got = await self._get(f"/api/resources/{rid}/relationships/{kind}")
        return [((x.get("resourceKey") or {}).get("name") or x.get("name") or "",
                 (x.get("resourceKey") or {}).get("resourceKindKey") or x.get("resourceKindKey") or "", x)
                for x in got.get("resourceList") or []]

    def _usable(self, value: str, why: str, guessed: bool) -> bool:
        # The key must say sddc: sites name every management VM "sddc-…", and a
        # vcenterHost of ks-sddc-vc01 got the admin password (QA B1 re-check).
        key = why.split(" ", 1)[-1].lower() if why.startswith(("identifier ", "property ")) else ""
        if guessed or "sddc" not in key or re.search(r"vcenter|\bvc|nsx|ops|proxy|collector", key.replace("sddc", "")):
            return False
        own = {(os.getenv(n) or "").split("://")[-1].strip("/").lower()
               for n in ("VC_HOST", "NSX_HOST", "OPS_HOST", "API_HOST")}
        return value.lower() not in own and self.config.ops_host.lower() != value.lower()

    def _suffix(self) -> str:
        host = self.config.ops_host
        return host.split(".", 1)[1] if "." in host and not _is_ip(host) else ""

    async def instances(self) -> List[OpsInstance]:
        got = await self._get("/api/resources", resourceKind="VcfAdapterInstance", pageSize=100)
        out = []
        for r in got.get("resourceList") or []:
            rid = r.get("identifier")
            key = r.get("resourceKey") or {}
            inst = OpsInstance(name=key.get("name") or rid or "?")
            if not rid:
                continue
            found: List[Tuple[str, str, bool]] = []          # (address, where, guessed)
            for ident in key.get("resourceIdentifiers") or []:
                k = (ident.get("identifierType") or {}).get("name") or ""
                v = str(ident.get("value") or "").split("://")[-1].strip("/").split("/")[0].split(":")[0]
                if _HOST_KEYS.search(k) and _HOSTLIKE.fullmatch(v.lower()):
                    found.append((v, f"identifier {k}", False))
            try:
                props = await self._get(f"/api/resources/{rid}/properties")
                for p in props.get("property") or []:
                    k, v = p.get("name") or "", str(p.get("value") or "")
                    v = v.split("://")[-1].strip("/").split("/")[0].split(":")[0]
                    if _HOST_KEYS.search(k) and _HOSTLIKE.fullmatch(v.lower()):
                        found.append((v, f"property {k}", False))
            except Exception as exc:  # noqa: BLE001 - the relationships still name the domains
                log.warning("fleet: Operations properties of %s: %s", inst.name, exc)
            for name, kind, _ in await self._related(rid, "parents"):
                inst.parents.append((name, kind))
                # Lab: the parents are Universe and "VCF World" (VCFWorld); one Operations
                # sees one fleet, so VCFWorld is read as the fleet.
                if re.search(r"fleet|vcfworld", kind.lower()) and name and not inst.fleet:
                    inst.fleet = name
            for name, kind, _ in await self._related(rid, "children"):
                if kind.lower() in ("vcfdomain", "vcf_domain") or "domain" in kind.lower():
                    inst.domains.append((name, kind))
                elif "deployment" in kind.lower() and name:
                    whole = "." in name or _is_ip(name)
                    full = name if whole or not self._suffix() else f"{name}.{self._suffix()}"
                    found.append((full, f"child {kind} {name}" + ("" if whole else " + OPS_HOST domain"), not whole))
            inst.candidates = list(dict.fromkeys(v for v, _, _ in found))
            # Identifiers, then properties, then the child -- the first one discovery may sign in to.
            usable = next(((v, why) for v, why, guessed in found if self._usable(v, why, guessed)), None)
            if usable:
                inst.sddc, inst.why = usable
            out.append(inst)
        return out


async def ops_sddc_managers(config: FleetConfig, transport=None) -> Tuple[List[OpsInstance], List[str]]:
    """The VCF instances Operations knows, each with its SDDC Manager address."""
    tree = OpsTree(config, transport=transport)
    try:
        await tree.login()
        found = await tree.instances()
    finally:
        await tree.aclose()
    errors = [f"Operations: VCF instance {i.name} has no SDDC Manager address it can sign in to "
              f"(candidates: {', '.join(i.candidates) or 'none'}) -- write it in FLEET_SDDC_MANAGERS"
              for i in found if not i.sddc]
    return found, errors


def _account_rank(c: Dict[str, Any]) -> int:
    # VCF 9.1 lab: the SSO administrator and NSX admin are SYSTEM, root SSH is
    # USER, SDDC Manager's own accounts are SERVICE (passwords not returned).
    return {"USER": 0, "SYSTEM": 0, "SERVICE": 2}.get(str(c.get("accountType") or "").upper(), 1)


def _pick_credential(creds: List[Dict[str, Any]], kind: str, names: List[str],
                     domain: str) -> Optional[Dict[str, Any]]:
    """The account to use for one vCenter/NSX among SDDC Manager's records.

    vCenter: the SSO administrator (credentialType SSO) -- what vCenter's API
    accepts; NSX: the API admin (credentialType API). Matched by the resource
    name (the FQDN SDDC Manager registered) or, failing that, by domain.
    """
    # Where SDDC Manager keeps it: the vCenter SSO administrator is a PSC record
    # (resourceType PSC, credentialType SSO, resourceName = the vCenter FQDN);
    # VCENTER records hold root SSH (QA 2026-10-15, VCF 4.x-5.x API). Both
    # are read, PSC first. A USER account before a SERVICE one: SDDC Manager's
    # own service accounts must not be locked by a stale password.
    order = {"VCENTER": (("PSC", "SSO"), ("VCENTER", "SSO"), ("VCENTER", "API")),
             "NSXT_MANAGER": (("NSXT_MANAGER", "API"), ("NSXT_MANAGER", "SSO"))}[kind]
    names = [n.lower() for n in names if n]

    def res(c, key):
        return str((c.get("resource") or {}).get(key) or "").lower()
    for rtype, ctype in order:
        pool = [c for c in creds if res(c, "resourceType") == rtype.lower()
                and str(c.get("credentialType") or "").upper() == ctype and c.get("password")]
        hits = [c for c in pool if res(c, "resourceName") in names] or \
               [c for c in pool if res(c, "domainName") == domain.lower()]
        hits.sort(key=_account_rank)
        if hits:
            return hits[0]
    if kind == "VCENTER":
        # Workload domains joined to the management SSO: one PSC/SSO record for the
        # whole instance, under the management vCenter's name (unverified on the lab).
        # Not SERVICE: SDDC Manager's own service accounts must not be borrowed
        # (a stale password would lock them; QA 2026-10-15). The lab's SSO
        # admin is SYSTEM (VCF 9.1, 2026-10-15), so SYSTEM counts.
        sso = [c for c in creds if res(c, "resourceType") == "psc"
               and str(c.get("credentialType") or "").upper() == "SSO" and c.get("password")
               and str(c.get("accountType") or "USER").upper() != "SERVICE"]
        if len({(c.get("username"), c.get("password")) for c in sso}) == 1:
            return sso[0]
    return None


async def _discover_one(host: str, config: FleetConfig, transport=None) -> List[Domain]:
    sddc = SddcManager(host, config, transport=transport)
    try:
        await sddc.login()
        return await _read_domains(sddc)
    finally:
        await sddc.aclose()


async def _read_domains(sddc: SddcManager) -> List[Domain]:
    """The domains of one SDDC Manager already signed in to.

    Apart from the login so the probe reads them on its own session: it
    signed in once to print the shapes, and a second login per manager
    (discover()) made two failed logins per run with a wrong password -- an
    SSO lockout risk (QA 2026-10-16).
    """
    host = sddc.host
    domains: List[Domain] = []
    raw_domains = await sddc.elements("/v1/domains")
    vcenters = await sddc.elements("/v1/vcenters")
    clusters = await sddc.elements("/v1/nsxt-clusters")
    creds: List[Dict[str, Any]] = []
    for rtype in ("PSC", "VCENTER", "NSXT_MANAGER"):
        creds += await sddc.elements("/v1/credentials", resourceType=rtype)
    for d in raw_domains:
        did, name = d.get("id"), d.get("name") or d.get("id") or "?"
        dom = Domain(instance=host, name=name, kind=d.get("type") or "")
        vc = next((v for v in vcenters if (v.get("domain") or {}).get("id") == did), None)
        if vc:
            fqdn = vc.get("fqdn") or vc.get("ipAddress") or ""
            c = _pick_credential(creds, "VCENTER", [fqdn, vc.get("ipAddress", "")], name)
            if c:
                dom.vcenter = Account(fqdn, c.get("username", ""), c.get("password", ""))
        nsx = next((n for n in clusters if did in [x.get("id") for x in n.get("domains") or []]), None)
        if nsx:
            vip = nsx.get("vipFqdn") or nsx.get("vip") or ""
            nodes = [m.get("fqdn", "") for m in nsx.get("nodes") or []]
            c = _pick_credential(creds, "NSXT_MANAGER", [vip, nsx.get("vip", "")] + nodes, name)
            if c:
                dom.nsx = Account(vip, c.get("username", ""), c.get("password", ""))
        domains.append(dom)
    return domains


def legacy_domains(config: FleetConfig) -> List[Domain]:
    """One LEGACY domain per FLEET_LEGACY_VCENTERS entry, with that entry's account.

    No network call: the vCenter is only signed in to when its copy answers, so an
    unreachable legacy site -- or one whose account is wrong -- costs nothing at start
    and says so in its own rows, beside the others' (CLAUDE.md 3).
    A name listed twice is one domain, with the account of its first place. One with no
    complete account keeps its Account (the host names it) and gets no copy (build_targets).
    """
    return [dom for dom, _, _ in _legacy_entries(config)[0]]


def _legacy_entries(config: FleetConfig) -> Tuple[List[Tuple[Domain, LegacyAccount, int]], List[Tuple[int, int]]]:
    """([(domain, its account, its index in config.legacy)], [(a repeated vCenter's place, its first place)])."""
    out: List[Tuple[Domain, LegacyAccount, int]] = []
    repeats: List[Tuple[int, int]] = []
    kept = [h for i, h in enumerate(config.legacy)
            if not any(_same_host(h, config.legacy[j]) for j in range(i))]
    for index, host in enumerate(config.legacy):
        first = next((i for d, _, i in out if _same_host(host, d.vcenter.host)), None)
        if first is not None:
            repeats.append((config.legacy_place(index), config.legacy_place(first)))
            continue
        # Two sites' vCenters of one short name (ks-vc01.site-a, ks-vc01.site-b) were both "legacy/ks-vc01": one key for
        # two vCenters, so a question by key named both and the probe's lines could not tell them apart (#659 G-34).
        shared = sum(1 for h in kept if not _is_ip(h) and _short(h).lower() == _short(host).lower()) > 1
        name = host if _is_ip(host) or shared else _short(host)
        acc = config.legacy_account(index)
        out.append((Domain(instance=LEGACY_INSTANCE, name=name, kind=LEGACY_KIND,
                           vcenter=Account(host, acc.user, acc.password)), acc, index))
    return out, repeats


def _places_line(config: FleetConfig) -> str:
    """"1=a.lab, 3=b.lab (place 2 is empty)": which number is which vCenter. Hosts only."""
    # "none" for a list of refused items alone: the line read "legacy places:  (places 1, 2 are not host names)", the
    # empty list a gap the operator could take for a cut-off value (review R605-22).
    line = ", ".join(f"{config.legacy_place(i)}={h}" for i, h in enumerate(config.legacy)) or "none"
    taken = {config.legacy_place(i) for i in range(len(config.legacy))}
    bad = sorted(set(config.legacy_rejected))
    gaps = [str(n) for n in range(1, config.legacy_slots + 1) if n not in taken and n not in bad]
    if gaps:
        line += f" (place {gaps[0]} is empty)" if len(gaps) == 1 else f" (places {', '.join(gaps)} are empty)"
    if bad:
        # Not "empty": the operator wrote something there and would look for it.
        line += (f" (place {bad[0]} is not a host name)" if len(bad) == 1
                 else f" (places {', '.join(map(str, bad))} are not host names)")
    return line


def _numbered_set(config: FleetConfig, place: int) -> bool:
    return any(_is_set(f"FLEET_LEGACY_{place}_{half}") for half in ("USER", "PASSWORD"))


def _is_mounted(host: str) -> bool:
    """Whether a legacy entry is the vCenter VC_HOST names -- build_targets' rule for a legacy domain."""
    env = os.getenv("VC_HOST", "").strip().lower()
    if not env:
        return False
    host = host.lower()
    return env == host or (not _is_ip(env) and not _is_ip(host) and _same_host(env, host))


def legacy_notes(config: FleetConfig, vcf_hosts: List[str]) -> Tuple[List[Domain], List[Tuple[int, str]]]:
    """(the legacy domains to add, [(logging level, line)]) -- what the start log and the probe both say.

    Names of env entries and hosts only: no value of an account, nor its length. The lines are made
    here once so the probe cannot say something the service does not do.
    """
    entries, repeats = _legacy_entries(config)
    lines: List[Tuple[int, str]] = []
    places = _places_line(config)
    numbered = bool(config.legacy_stray or config.legacy_empty) or \
        any(_numbered_set(config, config.legacy_place(i)) for i in range(len(config.legacy)))
    for place in sorted(set(config.legacy_rejected)):
        # The number, never the item: it was refused because it may hold a login (review R605-3).
        lines.append((logging.WARNING, f"FLEET_LEGACY_VCENTERS place {place} is not a host name -- skipped "
                                       "(write the host alone: no user@, no spaces, no ';'; its value is not logged)"))
    if numbered:
        # The operator counts places by eye; this is the count the gateway made (re-QA 605-56).
        lines.append((logging.INFO, f"legacy places: {places}"))
    if config.legacy_stray:
        # A vCenter taken out of the middle of the list with the numbers left as they were cannot be
        # told from a miscount: the places beside the names are what shows it.
        lines.append((logging.WARNING, f"{', '.join(config.legacy_stray)} ignored: no such place in "
                                       f"FLEET_LEGACY_VCENTERS -- places: {places}"))
    refused = [n for n in config.legacy_empty if int(_LEGACY_NUMBERED.fullmatch(n).group(1)) in config.legacy_rejected]
    empty = [n for n in config.legacy_empty if n not in refused]
    if empty:
        lines.append((logging.WARNING, f"{', '.join(empty)} ignored: that place in "
                                       f"FLEET_LEGACY_VCENTERS is empty -- places: {places}"))
    if refused:
        lines.append((logging.WARNING, f"{', '.join(refused)} ignored: that place in "
                                       f"FLEET_LEGACY_VCENTERS is not a host name -- places: {places}"))
    for place, first in repeats:
        if _numbered_set(config, place):
            lines.append((logging.WARNING, f"FLEET_LEGACY_{place}_* not used: same vCenter as place {first} "
                                           f"-- places: {places}"))
        else:
            # "a.lab:443,a.lab" were two domains of one key before the port was taken off; now the
            # second is dropped, and a dropped line of the env file is said (review R605-16).
            lines.append((logging.WARNING, f"FLEET_LEGACY_VCENTERS place {place} not used: same vCenter as "
                                           f"place {first}"))
    domains: List[Domain] = []
    for dom, acc, index in entries:
        place = config.legacy_place(index)
        if any(_same_host(dom.vcenter.host, h) for h in vcf_hosts):
            # The operator listed it by mistake or it was brought into VCF later.
            lines.append((logging.WARNING, f"legacy vCenter {dom.vcenter.host} is a VCF domain's vCenter "
                                           "-- listed once, as VCF"))
            continue
        domains.append(dom)
        if _is_mounted(dom.vcenter.host):
            # The mounted product answers for it with VC_*: "credentials from FLEET_LEGACY_2_*" named an
            # account nothing signs in with (re-QA 605-58).
            unused = f"FLEET_LEGACY_{place}_*" if _numbered_set(config, place) else \
                "FLEET_LEGACY_*" if _is_set("FLEET_LEGACY_USER") or _is_set("FLEET_LEGACY_PASSWORD") else ""
            lines.append((logging.INFO, f"legacy {dom.name}: mounted vCenter (VC_*)"
                                        + (f"; {unused} not used" if unused else "")))
            continue
        missing = config.legacy_missing(index)
        if missing:
            verb = "is" if len(missing) == 1 else "are"
            lines.append((logging.WARNING, f"legacy {dom.name}: {', '.join(missing)} {verb} not set "
                                           "-- this vCenter is skipped"))
            continue
        # Which step gave the account is what an operator needs when one vCenter of several fails to
        # sign in; the account itself stays out of the log. Halves from two steps are said louder: a
        # numbered pair with one line forgotten signs in with someone else's other half.
        if acc.split:
            lines.append((logging.WARNING, f"legacy {dom.name}: credentials from {acc.source} "
                                           "-- the two halves come from different steps"))
        else:
            lines.append((logging.INFO, f"legacy {dom.name}: credentials from {acc.source}"))
    return domains, lines


async def discover(config: FleetConfig, transport=None) -> Tuple[List[Domain], List[str]]:
    """Every domain of every SDDC Manager, with accounts. Errors are per instance.

    All instances at once, each within FLEET_DISCOVERY_TIMEOUT: sequential
    discovery with an unreachable instance or two outlasted update.sh's
    health wait and rolled the deploy back (QA 2026-10-15).
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.discovery_timeout

    async def one(host):
        # One deadline for the whole discovery: Operations first, then the SDDC
        # Managers, both before the service listens (QA C1: two full timeouts).
        left = max(0.5, deadline - loop.time())
        try:
            return host, await asyncio.wait_for(_discover_one(host, config, transport), left), ""
        except Exception as exc:  # noqa: BLE001 - one instance down must not stop the others
            reason = "no answer in time" if isinstance(exc, asyncio.TimeoutError) else f"{type(exc).__name__}: {exc}"
            return host, [], f"{host}: {masked(reason, [config.password])}"
    domains: List[Domain] = []
    errors: List[str] = []
    managers = list(config.managers)
    fleet_of: Dict[str, str] = {}
    # The listed SDDC Managers start now, not after Operations: a silent
    # Operations would otherwise use the whole deadline and leave them 0.5 s
    # (refactor review 2026-10-16).
    listed = [asyncio.ensure_future(one(h)) for h in managers]
    if config.auto:
        try:
            found_ops, ops_errors = await asyncio.wait_for(ops_sddc_managers(config, transport),
                                                           max(0.5, deadline - loop.time()))
        except Exception as exc:  # noqa: BLE001 - listed SDDC Managers still count
            reason = "no answer in time" if isinstance(exc, asyncio.TimeoutError) else f"{type(exc).__name__}: {exc}"
            found_ops, ops_errors = [], [f"Operations {config.ops_host}: "
                                         f"{masked(reason, [config.ops_password, config.password])}"]
        errors += ops_errors
        for e in ops_errors:
            log.warning("fleet: %s", e)
        for inst in found_ops:
            if not inst.sddc:
                continue
            _attach_sddc(inst.sddc, inst.fleet, managers, fleet_of)
            log.info("fleet: Operations instance %s%s -> SDDC Manager %s (%s)", inst.name,
                     f" in fleet {inst.fleet}" if inst.fleet else "", inst.sddc, inst.why)
    found_too = [asyncio.ensure_future(one(h)) for h in managers[len(listed):]]
    for host, found, error in await asyncio.gather(*listed, *found_too):
        for d in found:
            d.fleet = fleet_of.get(_host_key(host), "")
        domains += found
        if error:
            errors.append(error)
            log.warning("fleet: %s skipped", error)
    tell_sites_apart(domains)
    # A legacy vCenter that an SDDC Manager also returned is that domain, not a second one.
    known = [d.vcenter.host for d in domains if d.vcenter and d.vcenter.host]
    legacy, lines = legacy_notes(config, known)
    lines = manager_notes(config) + lines
    for level, line in lines:
        log.log(level, "fleet: %s", line)
    return domains + legacy, errors


# ---------------------------------------------------------------- building
_ENV_LOCK = threading.Lock()


@contextmanager
def env_overlay(values: Dict[str, str]) -> Iterator[None]:
    """Set env names only while a product's Config.from_env reads them.

    The products read their account from the environment and nowhere else
    (CLAUDE.md: the gateway does not change servers/), so a second copy is
    built by showing from_env the target's account for a moment.
    """
    with _ENV_LOCK:
        saved = {k: os.environ.get(k) for k in values}
        try:
            os.environ.update(values)
            yield
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


@dataclass
class Target:
    domain: Domain
    servers: Dict[str, Any] = field(default_factory=dict)   # product -> FastMCP (not mounted)
    clients: List[Any] = field(default_factory=list)
    # The env-configured domain: answered by the mounted products. Kept as a
    # target so its names count when a name is shared with another domain.
    primary: bool = False
    # How many times the gateway asked this copy something of its own, outside the router (infra.py's summary, the
    # every-environment fan-out). Each such question replaces what the copy continues on "나머지 보여줘": after
    # "ks-vcs7 VM 목록" >> "ks-vcs7 상태 보여줘" (its infrastructure, read from the copy) the copy had nothing left and
    # the hand-over moved "나머지" to VCF's NSX (review R705r2-3). The router compares it with what it saw last.
    side_calls: int = field(default=0, compare=False)


def build_targets(domains: List[Domain], backends: List[Any], products: Tuple[str, ...]) -> List[Target]:
    """One unmounted copy of each per-domain product for every domain.

    Skips the domain that is already the env-configured one (same vCenter
    or NSX host as the mounted backend), so the primary is not built twice.
    """
    import importlib
    by_name = {b.spec.name: b for b in backends}
    vc_env, nsx_env = os.getenv("VC_HOST", "").lower(), os.getenv("NSX_HOST", "").lower()
    env_hosts = [h for h in (vc_env, nsx_env) if h]

    def is_configured(dom: Domain, envs: List[str], accounts) -> bool:
        # An FQDN or IP in the env is compared whole: "vcenter.site-a.lab" must
        # not take "vcenter.site-b.lab" (QA 2026-10-15). Only a bare short name
        # in the env is compared with the short name.
        hosts = [a.host.lower() for a in accounts if a and a.host]
        # A legacy vCenter is typed by hand, and "ks-vcs7" beside VC_HOST=ks-vcs7.rainbow.lab is the same
        # vCenter: compared whole it became a second, legacy row of the mounted one (QA 605-10). Two FQDNs
        # are still compared whole (_same_host), so another site's vCenter is not taken.
        if dom.legacy and any(_same_host(env, h) for env in envs for h in hosts if not _is_ip(h) and not _is_ip(env)):
            return True
        for env in envs:
            if "." in env or _is_ip(env):
                if env in hosts:
                    return True
            elif env in {_short(h) for h in hosts if not _is_ip(h)}:
                return True
        return False
    # The vCenter decides first: workload domains sharing one NSX Manager both
    # match NSX_HOST, and then neither was taken as the configured one
    # (QA 2026-10-16). The NSX host decides only when the vCenter does not.
    configured = [d for d in domains if vc_env and is_configured(d, [vc_env], [d.vcenter])]
    if len(configured) != 1:
        configured = [d for d in domains if is_configured(d, env_hosts, [d.vcenter, d.nsx])]
    if len(configured) > 1:
        log.warning("fleet: VC_HOST/NSX_HOST match %d domains (%s); none is taken as the configured one -- "
                    "write the FQDN", len(configured), ", ".join(d.key for d in configured))
        configured = []
    targets: List[Target] = []
    for dom in domains:
        accounts = {"vcenter": dom.vcenter, "nsx": dom.nsx}
        if dom in configured:
            targets.append(Target(dom, primary=True))
            continue
        target = Target(dom)
        for product in products:
            acc, primary = accounts.get(product), by_name.get(product)
            if not acc or primary is None or primary.mcp is None:
                continue
            if dom.legacy and not (acc.user.strip() and acc.password.strip()):
                # No step gave this vCenter an account (legacy_notes said which name to set). A copy
                # built anyway would sign in with a blank password: failed logins on a customer's SSO.
                continue
            spec = primary.spec
            host_env, user_env, pass_env = ENV_NAMES[product]
            try:
                # MCP_HANDOFF_DIR empty: a copy must not write the primary's
                # last-<product>.json; the fleet router keeps the domain for paging.
                # VC_TURN_MEMORY_TARGET: whose memory the copy's is, in the gateway's context box (W-779); vCenter's only.
                with env_overlay({host_env: acc.host, user_env: acc.user, pass_env: acc.password,
                                  "MCP_HANDOFF_DIR": "", "VC_TURN_MEMORY_TARGET": dom.key}):
                    config = importlib.import_module(f"{spec.package}.config").Config.from_env()
                server_mod = importlib.import_module(f"{spec.package}.server")
                index = primary.index if primary.index is not None else server_mod.load_index(config)
                client = getattr(importlib.import_module(f"{spec.package}.{spec.client_module}"),
                                 spec.client_class)(config)
                target.servers[product] = server_mod.build_server(config, index, client)
                target.clients.append(client)
            except Exception as exc:  # noqa: BLE001 - one product of one domain
                log.warning("fleet: %s %s not built: %s", dom.key, product,
                            masked(f"{type(exc).__name__}: {exc}", [acc.password]))
        targets.append(target)        # also with no copy: a named domain then says "not connected"
        log.info("fleet: %s ready (%s)", dom.key, ", ".join(sorted(target.servers)) or "nothing connected")
    return targets


# ---------------------------------------------------------------- routing
def _named(label: str, text: str) -> bool:
    # Korean particles are \w ("ks-wld01의"): only Latin letters, digits,
    # '_', '-' and a dot followed by more name end a name (QA 2026-10-15).
    return re.search(rf"(?<![a-z0-9_.-]){re.escape(label)}(?![a-z0-9_-]|\.[a-z0-9])", text) is not None


def same_appliance(hits: List[Target], product: str) -> Optional[Target]:
    """The target to ask when every candidate reaches the same appliance.

    Workload domains may share one NSX Manager (a supported, common layout),
    so "ks-wld-nsx01 세그먼트 목록" named both and was refused as ambiguous
    (QA 2026-10-16). For that product's tools they are one appliance and the
    answers are identical: the configured (mounted) one if it is among them,
    else the first with a copy. Other products stay ambiguous -- a shared NSX
    says nothing about which vCenter "ks-wld-nsx01 VM 목록" means.
    """
    if product not in PER_DOMAIN or len(hits) < 2:
        return None
    accounts = [getattr(t.domain, product) for t in hits]
    if any(a is None or not a.host for a in accounts):
        return None
    if len({_host_key(a.host) for a in accounts}) != 1:
        return None
    return next((t for t in hits if t.primary), None) or \
        next((t for t in hits if t.servers.get(product) is not None), hits[0])


def pick_target(targets: List[Target], request: str, name: str = "") -> Optional[Target]:
    """The one target a question names; None = the configured domain."""
    found = named_targets(targets, request, name)
    return found[0] if len(found) == 1 else None


def named_targets(targets: List[Target], request: str, name: str = "") -> List[Target]:
    """Targets named by their longest matching label. Two or more = ambiguous.

    Longest label first, so "ks-wld01-vc01" wins over "ks-wld01"; a label two
    targets share ("m01" in two instances) names both.
    """
    text = f"{request or ''} {name or ''}".lower()
    best, hits = 0, []
    for t in targets:
        size = max((len(lb) for lb in t.domain.labels() if _named(lb, text)), default=0)
        if size > best:
            best, hits = size, [t]
        elif size and size == best:
            hits.append(t)
    if len(hits) > 1:
        # "sddc-b 의 ks-m01": the instance name narrows a shared domain name.
        narrowed = [t for t in hits if any(_named(n, text) for n in
                                           {t.domain.instance.lower(), _short(t.domain.instance).lower()})]
        if len(narrowed) == 1:
            return narrowed
    return hits


# What hangs on a name that picked a target: the possessive, the particle or the colon after it, and quotes or brackets
# around it. A particle counts only where a word ends ("ks-vcs7 에러" keeps its 에러), so a Korean word that starts
# like one is not cut. Left in, "'ks-vcs7' 의 VM", "(ks-vcs7) VM", "ks-vcs7's VM", "ks-vcs7 과 …" reached the copy as
# "' VM", "() VM", "'s VM", "과 …" (review R705-10).
_NAME_OPEN = r"(?:[\[(「『'\"‘“]\s*)?"
_NAME_CLOSE = r"(?:'s(?![a-z])|\s*[\])」』'\"’”](?:'s(?![a-z]))?)?"
_NAME_TAIL = (r"(?:\s*(?:에\s*있는|에서의|에서|의|에|쪽|은|는|이|가|을|를|으로|로|도|만|과|와|이랑|랑|하고)(?![가-힣])"
              r"|\s*[:：,])?")
# A kind word right beside the name says the name is an object of that kind: "ks-vcs7 VM 상세 정보" asks about the VM
# called ks-vcs7 -- the vCenter's own appliance, in its own inventory. Cut, it became the VM list (review R705-1).
_VM_WORD = r"(?:vms?|가상\s*머신|가상머신|virtual\s*machines?)"
# A quote or bracket round the name still leaves the VM word beside it: main sent "'ks-vcs7' VM 상세 정보" whole and the
# copy answered its VM ks-vcs7 (review R705r4-1). Not 's: "ks-vcs7's VMs" are the vCenter's VMs.
_VM_AFTER = re.compile(rf"(?:\s*[\])」』'\"’”])?\s*{_VM_WORD}(?![a-z0-9_-])", re.I)
_VM_BEFORE = re.compile(rf"(?<![a-z0-9_-]){_VM_WORD}\s*(?:[\[(「『'\"‘“]\s*)?$", re.I)
_VM_ANY = re.compile(rf"(?<![a-z0-9_-]){_VM_WORD}(?![a-z0-9_-])", re.I)
# A list asks for many: "VM 목록" + name ks-vcs7 is ks-vcs7's VMs, not one VM of that name.
_LISTING = re.compile(r"목록|리스트|전체|모든|(?<![a-z])(?:list|all)(?![a-z])", re.I)


def _target_label_rx(label: str) -> "re.Pattern[str]":
    # The same bounds as _named: what named the target is what is taken out.
    return re.compile(rf"{_NAME_OPEN}(?<![a-z0-9_.-]){re.escape(label)}(?![a-z0-9_-]|\.[a-z0-9]){_NAME_CLOSE}{_NAME_TAIL}",
                      re.I)


def _bare_label_rx(label: str) -> "re.Pattern[str]":
    return re.compile(rf"(?<![a-z0-9_.-]){re.escape(label)}(?![a-z0-9_-]|\.[a-z0-9])", re.I)


def _first_mention(target: Target, text: str):
    """(the match with what hangs on it, the bare name's match) of the leftmost label; the longest at one place."""
    best = None
    for label in target.domain.labels():
        bare = _bare_label_rx(label).search(text)
        if bare and (best is None or bare.start() < best[1].start()
                     or (bare.start() == best[1].start() and bare.end() > best[1].end())):
            best = (label, bare)
    if best is None:
        return None, None
    label, bare = best
    whole = next((m for m in _target_label_rx(label).finditer(text) if m.start() <= bare.start() < m.end()), bare)
    return whole, bare


def names_an_object(target: Target, text: str) -> bool:
    """Whether the first mention of the target is an object's name: a VM word right after it or right before it."""
    _, bare = _first_mention(target, text or "")
    if bare is None:
        return False
    return bool(_VM_AFTER.match(text, bare.end()) or _VM_BEFORE.search(text[:bare.start()]))


def without_target_name(target: Target, request: str) -> str:
    """The sentence minus the one mention that named the target, for the copy that answers it.

    The name picked the copy and has done its work. Left in, the vCenter product read it as an object of its own:
    "ks-vcs7 클러스터 목록 보여줘" came back `not_found` from ks-vcs7's own vCenter (159, 2026-11-17 -- the router's
    tests use stubs that ignore the sentence). Only the first mention goes, with what hangs on it: in "ks-vcs7 의
    ks-vcs7 VM 상태" the second is a VM of that name (developer A, PR #597 comment). At one place the longest label
    wins, so "legacy/ks-vcs7" or the FQDN goes whole. "" when nothing is left.

    Whether a mention with a VM word beside it ("ks-vcs7 VM 상세 정보") is a VM's name is not this function's call:
    the words cannot say whether such a VM exists -- kept on the words alone, "ks-vcs7 VM 스냅샷 목록" was "no VM named
    'ks-vcs7'" wherever there is none (review R705r2-1). The router asks the copy (copy_vm_candidate), and for the
    single-VM shapes alone the default vCenter too (vm_candidate), and keeps the sentence whole only for a VM that is there.
    """
    text = request or ""
    whole, _ = _first_mention(target, text)
    if whole is None:
        return " ".join(text.split())
    return " ".join((text[:whole.start()] + " " + text[whole.end():]).split())


# vCenter's word on a place it does not have (vcenter_mcp/vm_scope.not_applied; test_gateway compares the two).
_PLACE_NOTE = re.compile(r"\s*'(?P<name>[^']+)' 은\(는\) (?:[^'.]*?)조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다\.")


def without_own_name_note(result, target: Target):
    """The default vCenter's answer without "'ks-m01' 은(는) … 조건으로 적용하지 않았습니다" when ks-m01 is its own domain or vCenter: the
    sentence goes to it whole (test_the_default_domain_is_asked_as_before), and only the gateway knows that the whole vCenter is
    what was asked for. Any other name's note stays, a cluster's beside it too ("ks-m01-cl01")."""
    from .handover import as_result, result_payload      # handover imports this module
    payload = result_payload(result)
    if not isinstance(payload, dict):
        return result
    own, changed = target.domain.labels(), dict(payload)
    for key in ("headline", "suggested_reply", "reply"):
        if isinstance(payload.get(key), str):
            changed[key] = _PLACE_NOTE.sub(lambda m: "" if m.group("name").lower() in own else m.group(0), payload[key]).strip()
    return result if changed == payload else as_result(changed)


def asks_one_vm(request: str) -> bool:
    """A VM word and no word of a list: the sentence may be about one VM ("VM 상태 보여줘" + name ks-vcs7). A list asks
    for many and its name is the scope ("VM 목록" + name ks-vcs7 is ks-vcs7's VMs)."""
    return bool(_VM_ANY.search(request or "")) and not _LISTING.search(request or "")


# The single-VM questions the router may answer from a VM of the target's name (review R705r3-1, the admin's allowlist):
# "<name> VM 상세 정보/정보 [보여줘]", "VM <name> 상세 정보/정보", "가상머신 <name> 정보", and "VM 상세 정보/정보/상태
# [보여줘]" with the name in `name`. Only these: read from "a VM of that name exists", every sentence with a VM word
# beside the name went to the default vCenter's inventory -- "ks-vcs7 VM 몇 대야?", "ks-vcs7 VM 중 꺼져 있는 것",
# "ks-vcs7 VM 현황" counted VCF's 189 VMs instead of ks-vcs7's 188 wherever ks-vcs7's VCSA is a VM of VCF (159).
# A list, a count, a state breakdown, "요약" ask about ks-vcs7's VMs, as on main: the copy, without the name -- unless
# the copy itself holds a VM of that name (copy_vm_candidate, review R705r4-1), when the sentence goes whole as on main.
# "<name> VM 상태/현황" is not in it either: the vCenter product itself reads it as the VM list (with no `name`), so the
# default vCenter answered its own 189-VM list under the "[기본 vCenter … 의 VM]" line; main answered the copy's list.
# With the name in `name` the product reads "VM 상태" as that VM's state, so that shape keeps it.
_ONE_VM_DETAIL = r"\s*(?:상세\s*정보|정보)"
_ONE_VM_NAMED = r"\s*(?:상세\s*정보|정보|상태)"
# One VM, so the singular: "ks-vcs7 VMs 정보" asks about ks-vcs7's VMs (review R705r4-2).
_ONE_VM_WORD = r"(?:vm|가상\s*머신|가상머신|virtual\s*machine)"
_ONE_VM_RX: Dict[str, "re.Pattern[str]"] = {}


def _one_vm_rx(key: str) -> "re.Pattern[str]":
    if not _ONE_VM_RX:
        # targets.py imports this module; its verb ending is read once both are loaded, so the two cannot drift.
        from .targets import _VERB
        tail = rf"\s*(?:을|를|은|는|좀)?\s*{_VERB}"
        _ONE_VM_RX.update(after=re.compile(rf"\s*{_ONE_VM_WORD}{_ONE_VM_DETAIL}{tail}", re.I),
                          named=re.compile(rf"\s*{_ONE_VM_WORD}{_ONE_VM_NAMED}{tail}", re.I),
                          before=re.compile(rf"\s*{_ONE_VM_WORD}\s*", re.I),
                          detail=re.compile(rf"(?:\s*의)?{_ONE_VM_DETAIL}{tail}", re.I))
    return _ONE_VM_RX[key]


def copy_vm_candidate(target: Target, request: str, name: str = "") -> str:
    """The target's name as a VM's name to look for in the target's OWN copy, as the sentence (or `name`) wrote it;
    "" when the sentence gives no reason to think the name is a VM's.

    A reason is a VM word right beside the first mention ("ks-vcs7 VM 스냅샷 있어?", "VM ks-vcs7 상태"), or `name` holding
    one of the target's labels in a sentence about one VM ("VM 현황" + name ks-vcs7). Never for a list -- its name is the
    scope -- and never when the sentence names the target twice ("ks-vcs7 의 ks-vcs7 VM 상태": the second is the object).

    Wider than vm_candidate on purpose: a VM the copy holds is what main answered, with the sentence as it was. Where
    ks-vcs7's VCSA is in its own inventory (a self-managed VCSA, the common layout), 1c6c6f1 took the name out of
    "ks-vcs7 VM CPU 사용량" and answered the copy's whole VM list (review R705r4-1). Only the copy is asked: the default
    vCenter's VM answers the single-VM shapes alone (vm_candidate), or "ks-vcs7 VM 몇 대야?" counted VCF's VMs (R705r3-1).
    """
    text = " ".join((request or "").split())
    if _LISTING.search(text):
        return ""
    whole, bare = _first_mention(target, text)
    if bare is not None and names_an_object(target, text):
        rest = text[:whole.start()] + " " + text[whole.end():]
        return "" if names_target(target, rest) else bare.group(0)
    given = (name or "").strip()
    if given and given.lower() in target.domain.labels() and asks_one_vm(text) \
            and not names_target(target, without_target_name(target, text)):
        return given
    return ""


def vm_candidate(target: Target, request: str, name: str = "") -> str:
    """The target's name as a VM's name to look for in the target's copy AND the default vCenter, as the sentence (or
    `name`) wrote it; "" when the sentence is not one of the single-VM shapes above (_ONE_VM_DETAIL). "" means the
    default vCenter is not asked (copy_vm_candidate may still ask the copy)."""
    text = " ".join((request or "").split())
    if len(text) > 120:
        # Longer is no short single-VM question; the patterns' optional blanks stay linear on #640's inputs too.
        return ""
    _, bare = _first_mention(target, text)
    if bare is not None:
        before, after = text[:bare.start()], text[bare.end():]
        if not before.strip() and _one_vm_rx("after").fullmatch(after):
            return bare.group(0)
        if _one_vm_rx("before").fullmatch(before) and _one_vm_rx("detail").fullmatch(after):
            return bare.group(0)
        return ""
    given = (name or "").strip()
    if given and given.lower() in target.domain.labels() and _one_vm_rx("named").fullmatch(text):
        return given
    return ""


def vm_probe_name(target: Target, label: str) -> str:
    """The VM name to probe for: the domain's key ("legacy/ks-vcs7") names no VM, its name does -- main sent
    "legacy/ks-vcs7 VM 상세 정보" whole and the copy answered its VM ks-vcs7 (review R705r4-1)."""
    return target.domain.name if label.lower() == target.domain.key.lower() else label


def keeps_name(target: Target, request: str, name: str, is_vm: bool = False) -> bool:
    """Whether `name`, one of the target's own labels, is still an object of the sentence the copy gets: the sentence
    still names the target after its first mention went, or it asks about one VM that the inventory says is there
    (`is_vm`, from the router's VM check -- review R705r2-1)."""
    if names_target(target, request):
        return True
    return is_vm and asks_one_vm(request)


def default_vm_tag(host: str) -> str:
    """The line in front of a VM answer the gateway took from the default vCenter for a target's name: the VCSA of a
    legacy vCenter is often a VM of VCF's management cluster, and that answer said nothing of where it came from
    (159 run 43903967205, review R705r2-5, rule 4)."""
    return f"[기본 vCenter({host or 'configured'}) 의 VM] "


def tag_answer(payload: Dict[str, Any], tag: str) -> None:
    """`tag` in front of the first of reply / suggested_reply / headline the answer has -- where the router's target
    tag goes, so one line names the source whichever of them the model prints."""
    for key in ("reply", "suggested_reply", "headline"):
        if isinstance(payload.get(key), str):
            payload[key] = tag + payload[key]
            return


def names_target(target: Target, text: str) -> bool:
    """Whether `text` still names the target by one of its labels."""
    low = (text or "").lower()
    return any(_named(label, low) for label in target.domain.labels())


def mentioned_targets(targets: List[Target], request: str, name: str = "") -> List[Target]:
    """Every target any label of which the sentence or `name` holds -- not only the longest one (named_targets): a
    legacy vCenter beside a domain ("ks-wld01 과 ks-vcs7 vSAN 비교") is named too (review R705-6)."""
    text = f"{request or ''} {name or ''}".lower()
    return [t for t in targets if any(_named(label, text) for label in t.domain.labels())]


def make_fleet_middleware(targets: List[Target]):
    """Send a call to the domain the question names; tag the answer with it."""
    from fastmcp import Client
    from fastmcp.server.middleware import Middleware

    from mcp.types import CallToolRequestParams

    from .flow import note_route
    from .handover import VM_DRAW_MARK, VM_PROBE_MARK, answered, as_result, asks_for_rest, product_of, result_payload
    from .handover import is_how_to, no_environment_value
    from .logsdocs import LOG_PLACE_MARK, names_component
    from .plain import finished_chips, with_chips
    from .targets import chip_for, default_too_deep, legacy_named, legacy_reply, nothing_to_continue, state_only, vm_timeout
    from .vkspresence import PRESENCE_MARK
    from .vmtopo import is_vm_topology

    def fail(detail: str, reply: str):
        return as_result({"error": "query_failed", "detail": detail, "suggested_reply": reply,
                          "note": "Reply with `suggested_reply` only."})

    def default_host() -> str:
        primary = next((t for t in targets if t.primary), None)
        if primary is not None and primary.domain.vcenter and primary.domain.vcenter.host:
            return primary.domain.vcenter.host
        return os.getenv("VC_HOST", "").strip().split("://")[-1].strip("/")

    def check_of(payload: Any) -> str:
        # The product's answer to the VM probe: "vm", "no" (not_a_vm), or "failed" for anything else.
        if isinstance(payload, dict) and payload.get("vm_check") == "vm":
            return "vm"
        return "no" if isinstance(payload, dict) and payload.get("error") == "not_a_vm" else "failed"

    class FleetRouter(Middleware):
        def __init__(self):
            # The domain that answered last, per product: "나머지 보여줘" continues
            # there, not on the default domain's older list (QA 2026-10-15).
            self.last: Dict[str, Optional[Target]] = {}
            # Per copy, the user's last question to it ({"args", "rests", "seen"}): what the copy continues on "나머지",
            # how many pages of it the user has seen since, and the copy's side_calls then (Target.side_calls).
            self.pages: Dict[str, Dict[str, Any]] = {}
            # The target the user's last routed call was answered from; None for the default domain and for VCF's
            # Operations and Logs. Read only by _rest_after_legacy.
            self.latest: Optional[Target] = None
            # Per product, the gateway's own reads of the default domain (SIDE_READ): its pages are kept as the copies'
            # are, under DEFAULT_PAGES + product, with this count in place of Target.side_calls.
            self.side: Dict[str, int] = {}

        @staticmethod
        def _marked(request: str) -> bool:
            # The gateway's own sentences: not a turn of the conversation.
            return any(mark in request for mark in (PRESENCE_MARK, VM_PROBE_MARK, VM_DRAW_MARK))

        def _legacy_refusal(self, tool: str, request: str, args: Dict[str, Any]):
            """NSX asked about a legacy vCenter: the vCenter-tools-only reply; None to go on. A how-to goes on to the
            routing below, which finds no NSX copy for a legacy vCenter and says so (review R705-2)."""
            if self._marked(request) or is_how_to(request):
                return None
            found = legacy_named(targets, request, args.get("name", "") or "")
            if not found:
                return None
            note_route(f"fleet {tool} -> {', '.join(t.domain.key for t in found)}: legacy, vCenter tools only")
            return as_result(legacy_reply(found, tool, request=request))

        async def _legacy_door(self, context, call_next, tool: str, request: str, args: Dict[str, Any]):
            """Operations or Logs asked about a legacy vCenter: the vCenter-tools-only reply, or None to go on.

            Operations and Logs are the VCF fleet's: neither is said to collect a hand-listed legacy vCenter, so their
            answer to a sentence naming one is another environment's value under that name -- the hand-over's vSAN
            answer for "ks-vcs7 vSAN 상태" was VCF 9's (159, 2026-11-17). Every route into them passes here (the
            hand-over's forwards, the merged answers), so this is the last door; the hand-over closes it first.

            A how-to is asked, and its answer decides: a document, or a hand-off to the documents, is no environment's
            value and goes on (handover.no_environment_value); a value is replaced by the same reply. Let through by its
            words alone, "ks-vcs7 심각 알림 어떻게 확인해?" was answered with VCF's alerts and "ks-vcs7 로그인 실패 기록 어떻게
            봐?" with VCF Logs' lines -- Operations answers a how-to-shaped value question with the value (review R705r2-2).
            """
            if self._marked(request):
                return None
            found = legacy_named(targets, request, args.get("name", "") or "")
            if not found or tool == "ops_query" and OF_OBJECT.get() and not args.get("name") and request.startswith((f"{OF_OBJECT.get()} ", f"{OF_OBJECT.get()}의 ")):
                return None
            if is_how_to(request):
                result = await call_next(context)
                if no_environment_value(result_payload(result)):
                    note_route(f"fleet {tool}: how-to about legacy {found[0].domain.key} answered with a document")
                    self.latest = None
                    return result
                note_route(f"fleet {tool}: how-to about legacy {found[0].domain.key} answered with a value; refused")
            else:
                note_route(f"fleet {tool} -> {', '.join(t.domain.key for t in found)}: legacy, vCenter tools only")
            # The reply the user reads is about the legacy vCenter: the next "나머지" is said to have nothing of it to
            # continue (_rest_after_legacy). The value refused above stays in the product's paging memory, and left
            # alone "나머지" was VCF's alerts page 2 -- page 1 the user never saw (review R705r3-3).
            self.latest = found[0]
            return as_result(legacy_reply(found, tool, request=request))

        def _rest_after_legacy(self, tool: str, request: str, args: Dict[str, Any]):
            """"나머지 보여줘" for NSX, Operations or Logs right after a legacy vCenter answered: nothing of VCF's is what
            the user was reading. The hand-over moves a continuation the copy could not give to the product the copy's
            refusal names, and with no name in it NSX answered VCF's segments (review R705r2-3). None to go on."""
            latest = self.latest
            if latest is None or not latest.domain.legacy or not asks_for_rest(request) \
                    or mentioned_targets(targets, request, args.get("name", "") or ""):
                return None
            note_route(f"fleet {tool}: 나머지 after legacy {latest.domain.key}; not continued elsewhere")
            seen = self.pages.get(latest.domain.key)
            return as_result(nothing_to_continue(latest, tool, (seen or {}).get("args", {}).get("request", "")))

        async def _find_vm(self, context, call_next, target: Target, label: str, both: bool = True) -> Dict[str, str]:
            """Whether `label` is one VM in the target's copy and in the default vCenter, asked of both at once with the
            VM probe (the product answers "vm"/"not_a_vm" and changes no memory; nothing here changes `last`, `pages`
            or the ledger -- the copy is called directly and the default vCenter below this router), each within
            targets.vm_timeout(). {"copy": …, "default": …}, each "vm", "no", "timeout", "failed" or "none" (no copy);
            "default" is "not asked" when `both` is False (copy_vm_candidate: the copy alone).

            Both, because on 159 (run 43903967205) the VCSA of ks-vcs7 is a VM of VCF's management cluster, not of
            ks-vcs7's own inventory: "ks-vcs7 VM 상세 정보" was not_found from the copy."""
            known = KNOWN_VM.get()
            if known == (target.domain.key, label.lower()):
                return {"copy": "vm", "default": "not asked"}
            probe = {"request": f"{label} VM 토폴로지 {VM_PROBE_MARK}", "name": label}
            wait = vm_timeout()

            async def own() -> str:
                server = target.servers.get("vcenter")
                if server is None:
                    return "none"

                async def ask():
                    async with Client(server) as client:
                        return await client.call_tool("vcenter_query", probe, raise_on_error=False)
                return check_of(scrubbed(result_payload(await asyncio.wait_for(ask(), wait)), target.domain.vcenter))

            async def default() -> str:
                return check_of(result_payload(await asyncio.wait_for(call_next(context.copy(
                    message=CallToolRequestParams(name="vcenter_query", arguments=dict(probe)))), wait)))

            async def guarded(coro) -> str:
                try:
                    return await coro
                except asyncio.TimeoutError:
                    return "timeout"
                except Exception as exc:  # noqa: BLE001 - not confirmed: the name goes, and the answer says so
                    log.info("fleet: VM probe of %r failed (%s)", label, type(exc).__name__)
                    return "failed"
            if not both:
                checks = {"copy": await guarded(own()), "default": "not asked"}
                note_route(f"fleet: is {label!r} a VM? {target.domain.key} {checks['copy']} (the copy only)")
                return checks
            got = await asyncio.gather(guarded(own()), guarded(default()))
            checks = {"copy": got[0], "default": got[1]}
            note_route(f"fleet: is {label!r} a VM? {target.domain.key} {got[0]}, default {got[1]}")
            return checks

        async def _presence(self, context, call_next, tool: str, request: str, args: Dict[str, Any]):
            """The gateway's Supervisor count (vkspresence.py), of the vCenter the user's sentence named.

            The hand-over puts that domain's key in `name` (vkspresence.request_args) -- the sentence itself is the
            gateway's and names nothing (R582-8). "ks-wld01-vc01 에 Supervisor 있어?" was checked on the default vCenter
            alone and answered "…vCenter(ks-m01-vc01)에도 Supervisor 가 없습니다" while ks-wld01 had one (#585, R582-3).
            The copy is asked as the default is: no turn, so `last`, `latest` and the pages stay as they were. Every
            other registered vCenter goes back by name (`unchecked`), so the answer can say which ones were not looked
            at -- "다른 vCenter 는 확인 밖" left the operator to work out which those were."""
            given = str(args.get("name") or "").strip()
            hits = named_targets(targets, "", given) if given else []
            target = hits[0] if len(hits) == 1 and not hits[0].primary else None
            server = target.servers.get("vcenter") if target is not None else None
            plain = {"request": request}
            if server is not None:
                note_route(f"fleet {tool}: supervisor count -> {target.domain.key}")
                async with Client(server) as client:
                    result = await client.call_tool(tool, plain, raise_on_error=False)
                payload = scrubbed(result_payload(result), target.domain.vcenter)
            else:
                if given:
                    note_route(f"fleet {tool}: supervisor count of {given!r} not routable ({len(hits)} named); default vCenter")
                target = None
                payload = result_payload(await call_next(context.copy(message=CallToolRequestParams(name=tool,
                                                                                                    arguments=plain))))
            if not isinstance(payload, dict):
                return as_result(payload)
            checked = target.domain.vcenter.host if target is not None else default_host()
            others: List[str] = []
            for t in targets:
                host = t.domain.vcenter.host if t.domain.vcenter and t.domain.vcenter.host else ""
                if not host or _host_key(host) == _host_key(checked) or (t.primary and target is None):
                    continue
                others.append(host if _is_ip(host) else _short(host))
            if target is not None and default_host() and _host_key(default_host()) != _host_key(checked):
                others.insert(0, default_host() if _is_ip(default_host()) else _short(default_host()))
            extra: Dict[str, Any] = {"unchecked": list(dict.fromkeys(others))}
            if not payload.get("vcenter") and checked:
                # A failure carries no host; the answer must name the vCenter that was asked, not the default (R907-P1).
                extra["vcenter"] = checked
            return as_result(dict(payload, **extra))

        async def _from_default(self, context, call_next, tool: str, args: Dict[str, Any], product: str, label: str):
            """The sentence as it was, to the default vCenter, which holds the VM of the target's name, its answer headed
            with where it came from (R705r2-5).

            `last` and `latest` stay as they were: one VM's answer is nothing to continue, and the user's list is still
            the target copy's. Cleared, "ks-vcs7 VM 목록 >> ks-vcs7 VM 상세 정보 >> 나머지 보여줘" found nothing on the
            default vCenter and the hand-over moved it to VCF's NSX segments (review R705r3-2); base gave rows 16-30."""
            note_route(f"fleet {context.message.name}: {label!r} is a VM of the default vCenter; asked there")
            result = await call_next(context.copy(message=CallToolRequestParams(name=tool, arguments=args)))
            payload = result_payload(result)
            if not isinstance(payload, dict) or not answered(payload):
                # Not a VM answer ("no VM named …"): there is no VM to say the source of.
                return result
            tag_answer(payload, default_vm_tag(default_host()))
            payload.setdefault("used", {})
            if isinstance(payload["used"], dict):
                payload["used"]["vm_in"] = "default"
            return as_result(payload)

        async def _on_default(self, context, call_next, tool: str, product: str, request: str, args: Dict[str, Any],
                              marked: bool):
            """The default domain's answer. Its pages are remembered as a copy's are, and replayed only after the
            gateway's own reads of it (SIDE_READ) -- the only thing that changes self.side -- so every other
            conversation on the default domain goes as it went."""
            key = DEFAULT_PAGES + product
            rest = not marked and asks_for_rest(request)
            seen = self.pages.get(key) if rest else None
            count = self.side.get(product, 0)
            if seen is not None and seen["seen"] != count:
                # The same depth limit as a copy's (_replay), whether or not the default vCenter is a fleet target: with
                # no primary target (FLEET_LEGACY_VCENTERS alone) a list eight pages in was asked eight times for one
                # "나머지" (review R783r2-2). The reply names no domain: the user never saw one for the default vCenter.
                if seen["rests"] >= REPLAY_PAGES:
                    note_route(f"fleet: default {product} continuation replaced by the gateway, {seen['rests']} pages deep")
                    return as_result(default_too_deep(tool, seen["args"].get("request", "")))
                note_route(f"fleet: default {product} continuation replaced by the gateway's own reads; the list asked again")

                def ask(arguments):
                    return call_next(context.copy(message=CallToolRequestParams(name=tool, arguments=arguments)))
                await ask(seen["args"])
                for _ in range(seen["rests"]):
                    await ask(dict(args))
                result = await ask(dict(args))
            else:
                result = await call_next(context)
            payload = result_payload(result)
            if marked:
                if not self._discarded(request, payload):
                    self.last[product] = None
                return result
            if rest and seen is not None:
                seen["rests"] += 1 if answered(payload) else 0
                seen["seen"] = count
            elif not rest:
                self.pages[key] = {"args": dict(args), "rests": 0, "seen": count}
            return result

        async def _replay(self, client, tool: str, seen: Dict[str, Any], sent: Dict[str, Any]):
            """The user's list asked of the copy again and paged to where the user was, then the page after: the copy's
            continuation was replaced by the gateway's own questions (Target.side_calls). The pages in between are the
            copy's answers the user has seen already, and are not returned."""
            await client.call_tool(tool, seen["args"], raise_on_error=False)
            for _ in range(seen["rests"]):
                await client.call_tool(tool, dict(sent), raise_on_error=False)
            return await client.call_tool(tool, sent, raise_on_error=False)

        async def on_call_tool(self, context, call_next):
            tool = context.message.name or ""
            product = product_of(tool)
            args = dict(context.message.arguments or {})
            request = args.get("request", "") if isinstance(args.get("request"), str) else ""
            marked = self._marked(request)
            if product not in PER_DOMAIN:
                if marked:
                    return await call_next(context)
                stay = self._rest_after_legacy(tool, request, args)
                if stay is not None:
                    return stay
                door = await self._legacy_door(context, call_next, tool, request, args)
                if door is not None:
                    return door
                self.latest = None
                return await call_next(context)
            if DEFAULT_MARK in request:
                # The default vCenter by the gateway's choice (DEFAULT_MARK). A VM probe leaves `last` as it was, as on the
                # primary path below; the VM answer the user sees is a turn on the default vCenter, headed with where it
                # came from (R705r2-5).
                args["request"] = " ".join(request.replace(DEFAULT_MARK, " ").split())
                if VM_PROBE_MARK in request or VM_DRAW_MARK in request:
                    return await call_next(context.copy(message=CallToolRequestParams(name=tool, arguments=args)))
                return await self._from_default(context, call_next, tool, args, product, args.get("name") or "")
            if PRESENCE_MARK in request:
                # The gateway's own Supervisor count after Operations found no VKS object (vkspresence.py):
                # its sentence is the gateway's, not the user's, so its words name no domain -- a workload
                # domain called "supervisor" took it -- and it is not a turn of the conversation: clearing
                # `last` here answered "나머지 보여줘" from the default vCenter, untagged, after a ks-wld01
                # list (review of #582, R582-1, R582-8). The merged sentence names the vCenter it checked.
                return await self._presence(context, call_next, tool, request, args)
            if request.startswith(LOG_PLACE_MARK):
                # The gateway's where-is-the-log sentence (logsdocs.py), asked of the default vCenter whatever the
                # sentence's words are: the note is the bundle's, not a domain's, and a domain called "hostd" must not
                # take it. What it is depends on the answer. The rows are the user's answer from the default vCenter
                # and are recorded as any default-domain answer is -- `last`, `latest`, its pages -- so the "나머지"
                # after them is the default vCenter's. "Not a component" (or a failure) is no turn: vCenter remembered
                # nothing, and the list of another domain is still continued there (reviews R807-2, R807b-1).
                result = await call_next(context)
                if names_component(result_payload(result)):
                    self.last[product] = None
                    self.latest = None
                    self.pages[DEFAULT_PAGES + product] = {"args": dict(args), "rests": 0, "seen": self.side.get(product, 0)}
                return result
            if product == "nsx" and not marked:
                stay = self._rest_after_legacy(tool, request, args)
                if stay is not None:
                    return stay
                # NSX is VCF's too: a legacy vCenter named anywhere in the sentence, beside a domain or not (R705-6).
                refused = self._legacy_refusal(tool, request, args)
                if refused is not None:
                    return refused
            hits = named_targets(targets, request, args.get("name", "") or "")
            if not hits and asks_for_rest(request):
                hits = [self.last[product]] if self.last.get(product) else []
            shared = same_appliance(hits, product)
            if shared is not None:
                hits = [shared]
            if len(hits) > 1:
                keys = ", ".join(t.domain.key for t in hits)
                return fail(f"ambiguous domain: {keys}",
                            f"같은 이름이 여러 도메인에 있음({keys}). '{hits[0].domain.key}' 처럼 인스턴스/도메인으로, "
                            "또는 vCenter·NSX 이름으로 다시 물어보기.")
            if not hits or hits[0].primary:
                if SIDE_READ.get():
                    # The gateway's own read (SIDE_READ): no turn, only counted, so the user's list is asked again.
                    self.side[product] = self.side.get(product, 0) + 1
                    return await call_next(context)
                # Since #43 only the other domains' copies kept `last` through a discarded probe; the
                # default domain's cleared it, and the list of ks-wld01 was continued here (R582-1).
                # Only a probe waits for its answer: any other sentence is the user's turn on the default
                # domain and ends the memory BEFORE the call, so a call that raises ends it too (R582b-1).
                probe = VM_PROBE_MARK in request or VM_DRAW_MARK in request
                if not probe:
                    self.last[product] = None
                    self.latest = None
                from .backends import vcenter_lists_all_of   # backends imports this module
                own = (args.get("name") or "").strip()
                if hits and product == "vcenter" and not (marked or probe) and own.lower() in hits[0].domain.labels() and vcenter_lists_all_of(request, own):
                    # "ks-m01 의 꺼진 VM" + name="ks-m01": vCenter looked for an object of that name and said there is none. Not asked first and
                    # again without it: the answer dropped stayed in vCenter's memory and came out as "나머지" (BRCM_LEDGER_FOLLOW=off).
                    args = {k: v for k, v in args.items() if k != "name"}
                    context = context.copy(message=CallToolRequestParams(name=tool, arguments=args))
                out = await self._on_default(context, call_next, tool, product, request, args, probe or marked)
                # The next page of "ks-m01 의 VM 목록" names nothing, and says again what was not applied.
                own_target = hits[0] if hits else next((t for t in targets if t.primary), None) if asks_for_rest(request) else None
                if own_target is None or product != "vcenter":
                    return out
                return without_own_name_note(out, own_target)
            target = hits[0]
            # Whether the name is a VM's is asked of the inventories, not read from the words (R705r2-1), in two checks
            # (review R705r4-1). One of the single-VM shapes ("ks-vcs7 VM 상세 정보", vm_candidate): the copy and the
            # default vCenter at once, the copy first -- the default vCenter's VM answers these alone (R705r3-1). Any other
            # sentence with a VM word beside the name (copy_vm_candidate): the copy alone; a VM there keeps the sentence
            # whole, as main sent it. Else the copy, without the name. vCenter only -- NSX's copy has no VM inventory.
            asks = not marked and product == "vcenter" and bool(request)
            given = args.get("name", "") or ""
            label = vm_candidate(target, request, given) if asks else ""
            known = KNOWN_VM.get()
            if not label and asks and known and known[0] == target.domain.key:
                # The hand-over's own question about the VM it found in this copy a moment ago ("ks-vcs7 VM 상태 보여줘" +
                # name, handover._target_summary): not a shape of the allowlist, and still that VM.
                label = known[1]
            own = copy_vm_candidate(target, request, given) if asks and not label else ""
            checks: Dict[str, str] = {}
            if label:
                checks = await self._find_vm(context, call_next, target, vm_probe_name(target, label))
                if checks["copy"] != "vm" and checks["default"] == "vm":
                    return await self._from_default(context, call_next, tool, args, product, label)
            elif own:
                # No line when it is not confirmed: the copy's answer without the name is what 1c6c6f1 gave these.
                checks = await self._find_vm(context, call_next, target, vm_probe_name(target, own), both=False)
            is_vm = checks.get("copy") == "vm"
            server = target.servers.get(product)
            if server is None and product == "nsx" and target.domain.legacy:
                # A legacy vCenter never has an NSX copy: the account hint below sent the operator to
                # SDDC Manager, which does not know this vCenter (QA 605-9). The same finished reply as for
                # Operations and Logs (targets.legacy_reply): it says so and offers the vCenter questions. Reached by a
                # how-to only ("ks-vcs7 을 NSX 컴퓨트 매니저로 등록하는 방법"): any other sentence was refused above.
                return as_result(legacy_reply([target], tool, request=request))
            if server is None and target.domain.legacy:
                # SDDC Manager knows nothing of a legacy vCenter: its account is the env file's.
                return fail(f"{target.domain.key}: no {product} copy",
                            f"'{target.domain.key}' 의 {product} 는 연결되지 않음(레거시 vCenter 의 계정이 없거나 "
                            "연결 실패 — FLEET_LEGACY_<번호>_USER/PASSWORD 또는 FLEET_LEGACY_USER/PASSWORD). "
                            "`brcm-setup fleet-probe` 로 확인.")
            if server is None:
                # Named but not connected: say so instead of the default domain's answer.
                return fail(f"{target.domain.key}: no {product} copy",
                            f"'{target.domain.key}' 의 {product} 는 연결되지 않음(SDDC Manager 에서 계정을 못 찾았거나 "
                            "연결 실패). `brcm-setup fleet-probe` 로 확인.")
            log.info("fleet: %s -> %s", tool, target.domain.key)
            note_route(f"fleet {tool} -> {target.domain.key}")
            sent = dict(args)
            if request:
                if names_an_object(target, request) and (marked or is_vm):
                    # The gateway's own VM sentence, or a VM the copy holds: the name is the object.
                    sent["request"] = " ".join(request.split())
                else:
                    stripped = without_target_name(target, request)
                    # Nothing left ("ks-vcs7" alone, the name in `name` too), or only a word of state ("ks-vcs7 현황
                    # 보여줘" may be a VM's state -- the admin's 605-26 decision): the sentence as it was. The hand-over
                    # answers the bare name and "<name> 상세 정보" with a VM or the infrastructure before it gets here.
                    sent["request"] = request if not stripped or state_only(stripped) else stripped
            given = sent.get("name")
            if isinstance(given, str) and given.strip().lower() in target.domain.labels() \
                    and not keeps_name(target, sent.get("request", ""), given, is_vm=marked or is_vm):
                # The model put the vCenter's own name in the object slot ("클러스터 목록" + name ks-vcs7), or the handover
                # took it from the sentence: the copy read it as a VM. Kept when it still is an object (keeps_name):
                # "ks-vcs7 의 ks-vcs7 VM 상태", "VM 상태 보여줘" + name ks-vcs7 when that VM is in the copy.
                sent["name"] = ""
            if sent != args:
                note_route(f"fleet: asked {target.domain.key} as {sent.get('request', '')!r}")
            key = target.domain.key
            rest = not marked and asks_for_rest(sent.get("request", ""))
            seen = self.pages.get(key) if rest else None
            replay = seen is not None and seen["seen"] != target.side_calls
            if replay and seen["rests"] >= REPLAY_PAGES:
                note_route(f"fleet: {key} continuation replaced by the gateway, {seen['rests']} pages deep; said so")
                self.latest = target
                return as_result(nothing_to_continue(target, tool, seen["args"].get("request", ""), deep=True))
            async with Client(server) as client:
                if replay:
                    # Base answered rows 16-30 here; with the infrastructure summary in between the copy had nothing left.
                    note_route(f"fleet: {key} continuation replaced by the gateway's own questions; the list asked again")
                    result = await self._replay(client, tool, seen, sent)
                else:
                    result = await client.call_tool(tool, sent, raise_on_error=False)
            payload = scrubbed(result_payload(result), getattr(target.domain, product))
            if not isinstance(payload, dict):
                return fail(f"{target.domain.key}: no answer", f"'{target.domain.key}' 에서 답을 받지 못함.")
            if not self._discarded(request, payload):
                self.last[product] = target
            if not marked:
                self.latest = target
                if rest and seen is not None:
                    seen["rests"] += 1 if answered(payload) else 0
                    seen["seen"] = target.side_calls
                elif not rest:
                    self.pages[key] = {"args": dict(sent), "rests": 0, "seen": target.side_calls}
            # The copy's chips name nothing ("호스트 목록 보여줘"), and pressed they went to the default vCenter -- another
            # environment's answer under this one's (159 run 43896152255, R705-14). Each goes back here by name.
            if isinstance(payload.get("next"), list):
                payload["next"] = [chip_for(target, c) if isinstance(c, str) else c for c in payload["next"]]
            # The same chips as the product's lean server spelled them out in `note` (#236): those lines are what the
            # model prints, and they named nothing still -- ks-vcs7's list showed "- 여유 공간이 가장 적은 데이터스토어 3개
            # 보여줘", which pressed was VCF's (159 11-17, the R705-14 shape through `note`).
            block = finished_chips(payload.get("note"))
            if block is not None:
                payload["note"] = with_chips(payload["note"], [chip_for(target, c) for c in block[1]])
            unsure = [v for v in checks.values() if v in ("timeout", "failed")]
            if label and not is_vm and unsure:
                why = "시간 초과" if "timeout" in unsure else "확인 실패"
                tag_answer(payload, f"'{label}' 이 VM 인지 확인하지 못해({why}) 이름을 떼고 {target.domain.name} 의 vCenter 에 "
                                    "물었습니다.\n\n")
            if checks and checks["default"] != "not asked":
                payload.setdefault("used", {})
                if isinstance(payload["used"], dict):
                    payload["used"]["vm_check"] = {key: checks["copy"], "default": checks["default"]}
            tag_answer(payload, f"[대상(target): {target.domain.key}] ")
            payload.setdefault("target", target.domain.key)
            return as_result(payload)

        @staticmethod
        def _discarded(request: str, payload: Any) -> bool:
            """The gateway's "is this a VM?" call that found none: the user never sees it, so it
            must not change the domain "나머지 보여줘" continues on (QA2 on #43)."""
            return (VM_PROBE_MARK in request or VM_DRAW_MARK in request) and not is_vm_topology(payload)

    return FleetRouter()


async def close_targets(targets: List[Target]) -> None:
    for t in targets:
        for client in t.clients:
            closer = getattr(client, "aclose", None)
            if closer:
                try:
                    await closer()
                except Exception:  # noqa: BLE001
                    log.exception("fleet: close failed for %s", t.domain.key)


# ---------------------------------------------------------------- probe
async def _probe(config: FleetConfig, transport=None) -> int:
    """What the lab returns, passwords masked: the shapes discovery relies on.

    One login per SDDC Manager and one to Operations: the domains are read on
    the session that printed the shapes, not by a second discover() run,
    which doubled every failed login with a wrong password (SSO lockout
    risk, QA 2026-10-16).
    """
    code = 0
    managers = list(config.managers)
    fleet_of: Dict[str, str] = {}
    errors: List[str] = []
    if config.auto:
        print(f"==> VCF Operations {config.ops_host}: fleet -> VCF instance -> domains (FLEET_SDDC_MANAGERS=auto)")
        tree = None
        try:
            tree = OpsTree(config, transport=transport)
            await tree.login()
            found = await tree.instances()
            print(f"    login ok; {len(found)} VCF instance(s) (VcfAdapterInstance)")
            for inst in found:
                print(f"    fleet {inst.fleet or '(no fleet parent found)'} / instance {inst.name}")
                for name, kind in inst.domains:
                    print(f"      domain {name} ({kind})")
                if not inst.fleet:
                    print(f"      parents: {', '.join(f'{n} ({k})' for n, k in inst.parents) or 'none'}")
                print(f"      SDDC Manager: {inst.sddc or 'NOT FOUND'}" + (f"  <- {inst.why}" if inst.why else ""))
                others = [c for c in inst.candidates if c != inst.sddc]
                if others:
                    print(f"      other candidates (never signed in to): {', '.join(others)}")
                if inst.sddc:
                    _attach_sddc(inst.sddc, inst.fleet, managers, fleet_of)
                else:
                    print("      not used automatically (the SDDC admin password would go to it): write the right "
                          f"one in FLEET_SDDC_MANAGERS, e.g. FLEET_SDDC_MANAGERS=auto,{inst.candidates[0] if inst.candidates else '<sddc-manager-fqdn>'}")
        except Exception as exc:  # noqa: BLE001 - the probe reports
            reason = masked(f"{type(exc).__name__}: {exc}", [config.ops_password, config.password])
            print(f"    FAILED: {reason}")
            errors.append(f"Operations {config.ops_host}: {reason}")
            code = 1
        finally:
            if tree is not None:
                await tree.aclose()
    domains: List[Domain] = []
    for host in managers:
        print(f"==> SDDC Manager {host}")
        sddc = None
        try:
            # Inside the try: a client that cannot be made for a host stopped the probe with a traceback (R662-1).
            sddc = SddcManager(host, config, transport=transport)
            await sddc.login()
            print("    login ok (admin token)")
            for path, params in (("/v1/domains", {}), ("/v1/vcenters", {}), ("/v1/nsxt-clusters", {}),
                                 ("/v1/credentials", {"resourceType": "PSC"}),
                                 ("/v1/credentials", {"resourceType": "VCENTER"}),
                                 ("/v1/credentials", {"resourceType": "NSXT_MANAGER"})):
                rows = await sddc.elements(path, **params)
                keys = sorted(rows[0]) if rows else []
                print(f"    {path} {params or ''}: {len(rows)} element(s); keys of the first: {', '.join(keys)};"
                      f" pageMetadata {sddc.last_meta or '-'}")
                if path == "/v1/credentials":
                    for c in rows[:8]:
                        r = c.get("resource") or {}
                        print(f"      {r.get('resourceType')} {r.get('resourceName')} domain={r.get('domainName')}"
                              f" {c.get('credentialType')}/{c.get('accountType')} user={c.get('username')}"
                              f" password={'present' if c.get('password') else 'MISSING'}")
            found_domains = await _read_domains(sddc)
            for d in found_domains:
                d.fleet = fleet_of.get(_host_key(host), "")
            domains += found_domains
        except Exception as exc:  # noqa: BLE001 - the probe reports
            reason = masked(f"{type(exc).__name__}: {exc}", [config.password])
            print(f"    FAILED: {reason}")
            errors.append(f"{host}: {reason}")
            code = 1
        finally:
            if sddc is not None:
                await sddc.aclose()
    tell_sites_apart(domains)                  # the keys discovery gives them
    # Legacy vCenters are not signed in to here (discovery does not either): listed so the operator sees
    # their names and account, and a VCF duplicate, before the gateway starts.
    vcf_hosts = [d.vcenter.host for d in domains if d.vcenter]
    legacy, lines = legacy_notes(config, vcf_hosts)
    lines = manager_notes(config) + lines
    for level, line in lines:
        print(f"    {'WARNING: ' if level >= logging.WARNING else ''}{line}")
    domains += legacy
    print("==> Domains discovery would use")
    for d in domains:
        vc = "no vCenter account" if not d.vcenter else \
            f"{d.vcenter.host}, no account" if d.legacy and not (d.vcenter.user.strip() and d.vcenter.password.strip()) \
            else f"{d.vcenter.host} as {d.vcenter.user}"
        nsx = f"{d.nsx.host} as {d.nsx.user}" if d.nsx else "no NSX account"
        fleet = f" fleet {d.fleet}" if d.fleet else ""
        print(f"    {d.key} ({d.kind}){fleet}: vCenter {vc}; NSX {nsx}; names: {', '.join(d.labels())}")
    seen: Dict[str, List[Domain]] = {}
    for d in domains:
        for label in d.labels():
            seen.setdefault(label, []).append(d)
    for label, doms in seen.items():
        if len(doms) < 2:
            continue
        keys = ", ".join(d.key for d in doms)
        shared = [p for p in PER_DOMAIN if same_appliance([Target(d) for d in doms], p) is not None]
        if shared:
            # A shared NSX Manager (or vCenter) answers its own tools the same for every domain.
            print(f"    note: '{label}' names {keys}, which share one {'/'.join(shared)} -- "
                  f"{'/'.join(p + '_*' for p in shared)} answer from it; other tools ask to choose")
        else:
            print(f"    WARNING: '{label}' names {keys} -- a question using it will be asked to choose")
    for e in errors:
        print(f"    error: {e}")
    return code


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    import asyncio
    parser = argparse.ArgumentParser(prog="fleet-probe", description=_probe.__doc__)
    parser.add_argument("--env-file")
    args = parser.parse_args(argv)
    if args.env_file:
        from .server import load_env_file
        load_env_file(args.env_file)
    config = FleetConfig.from_env()
    if not config.enabled:
        print("FLEET_SDDC_MANAGERS and FLEET_LEGACY_VCENTERS are not set: the fleet is off (only the configured "
              "products are served). FLEET_SDDC_MANAGERS=auto finds the SDDC Managers from VCF Operations.")
        return 0
    if config.problems():
        print("; ".join(config.problems()))
        alone = legacy_only(config)
        if alone is None:
            return 2
        # The service starts the legacy vCenters without the SDDC Managers (server.build_fleet): so does the probe.
        print(fleet_left(alone) + ":")
        asyncio.run(_probe(alone))
        return 2
    return asyncio.run(_probe(config))


if __name__ == "__main__":
    raise SystemExit(main())
