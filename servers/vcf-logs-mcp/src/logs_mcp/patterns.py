"""Known log patterns and the documents that explain them.

A pattern pack is a JSON file:

    {"pack": "nvidia-gpu", "version": "2026-10-14", "source": "<vendor doc URL>",
     "patterns": [
       {"id": "nvidia.xid79", "component": "NVIDIA GPU", "severity": "critical",
        "match": ["NVRM: Xid \\\\(.*\\\\): 79\\\\b"],      # Python regex, case-insensitive
        "hint": ["Xid"],                                # words for the log store's pre-filter
        "title": "GPU 가 버스에서 떨어짐(fallen off the bus)",
        "meaning": "...", "check": "...",
        "docs": "GPU has fallen off the bus Xid 79"}    # search phrase for related documents
     ]}

Built-in packs ship in logs_mcp/patterns/. A site adds or overrides packs in
LOGS_PATTERN_SOURCE (kb/logs/ in the repo): a pattern with the same id
replaces the built-in one, so a vendor-specific wording can be corrected
without a code change.

Matching runs on the server over the lines one search returned; the model
sees counts, first/last time and one sample per pattern, never raw pages.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("logs_mcp.patterns")

# The regex parser, for the literal gate below. Private to CPython (re._parser since 3.11,
# sre_parse before); without it every regex is searched as before.
try:
    import re._constants as _rc
    import re._parser as _rp
except ImportError:                     # pragma: no cover - older or other Pythons
    try:
        import sre_constants as _rc     # type: ignore
        import sre_parse as _rp         # type: ignore
    except ImportError:
        _rc = _rp = None

BUILTIN_DIR = os.path.join(os.path.dirname(__file__), "patterns")
SEVERITY_ORDER = {"critical": 0, "error": 1, "warning": 2, "info": 3}

# Lines worth a look even when no pattern names them. Kept apart from the
# packs so "패턴 밖 오류" stays honest: these say "an error-looking line", not
# what it means.
# A line saying a fault ended ("restored", "deasserted", "nfs: server OK") is
# not that fault: counted as a PSU failure it put a recovery at the top.
# "back up" is a return, not a backup: "Back up of Native Key Provider has failed" (vc.backup_failed).
RECOVERY = re.compile(
    r"\b(restored|deasserted|recovered|re-?established|cleared|back (up(?! of\b)|online)|"
    r"returned to normal|is OK|server \S+ OK)\b", re.I)

# Words the log store may pre-filter on. Plain product words (hostd, vSAN,
# path, storage) select most of an ESXi host's log; digits ("41") match any
# timestamp minute. Errors are found by meaning words and by pattern codes.
ERROR_TERMS = ["error", "errors", "err", "fail", "failed", "failure", "failing", "fatal",
               "critical", "panic", "exception", "timeout", "timed", "unreachable", "denied",
               "lost", "down", "degraded", "corrupt", "corruption", "abort", "aborted",
               "uncorrectable", "correctable", "isolated", "partitioned", "not responding",
               "unexpected", "killed", "blocked", "throttling", "throttled", "slowdown",
               "retirement", "remapping", "remapped", "Xid", "NVRM", "FQXSP", "FQXSF",
               "BugCheck", "Oops", "lockup", "PSOD", "APD", "PDL", "MCE", "EDAC", "CMCI",
               "ERRDISABLE", "errdisabled", "UPDOWN", "ADJCHANGE", "NOTIFICATION", "congestion"]
_HINT_STOP = {"hostd", "vpxa", "vsan", "path", "storage", "clock", "controller", "redundancy",
              "certificate", "handshake", "tunnel", "bgp", "%bgp", "ntp", "postgres", "database",
              "vmon", "vpxd", "dpdk", "vsip", "dfw", "datapathd", "nsx-proxy", "geneve", "tep",
              "dimm", "pcie", "riser", "drive", "fan", "temperature", "thermal", "power supply",
              "psu", "%power", "%fan", "%psu", "%temp", "%envmon", "%mlag", "mlag", "%stp",
              "spanning-tree", "transceiver", "%transceiver", "%xcvr", "vmnic", "uplink redundancy",
              "network connectivity", "multipathd", "nfs: server", "chronyd", "ntpd",
              "systemd", "fdm", "lsom", "plog", "grid", "vmiop", "vgpu-mgr", "kernel-power"}

# Kubernetes API audit records (Supervisor and VKS control planes send them
# to the same store). They are one JSON line per API request, carry
# "?timeout=32s" and "limits":{"memory":...} in their URIs and bodies, and
# on the first lab filled the error table and matched the DIMM pattern on a
# VM ("ks-vsp", 2026-10-15). They describe requests, not faults.
AUDIT_LINE = re.compile(r'"apiVersion"\s*:\s*"audit\.k8s\.io/')


GATE_MIN_CHARS = 3


def required_literals(pattern: str) -> Tuple[str, ...]:
    """The lower-case ASCII literals (3+ characters) every match of `pattern` must contain, from the
    regex's parse tree, or () when it cannot tell. 150 patterns times every candidate line is 150
    searches a line; most regexes name a word no other line has ("fdatasync", "ImagePullBackOff"),
    and a substring test is a fraction of a search (the colleague's detector found ~1/5 the cost).
    Conservative: only unbroken literal runs count, a branch (|) contributes what all of its
    alternatives contain, a repeat only when it must occur, a lookbehind/lookahead only when
    positive. Anything the walk does not know breaks the run and adds nothing, so the gate can only
    be too weak, never wrong; a parse failure means no gate."""
    if _rp is None:
        return ()
    try:
        return tuple(sorted(_required(_rp.parse(pattern))))
    except Exception:  # noqa: BLE001 - a private parser; any surprise means "no gate"
        return ()


def _required(seq) -> set:
    out: set = set()
    run: List[str] = []

    def flush():
        if len(run) >= GATE_MIN_CHARS:
            out.add("".join(run))
        run.clear()

    for op, av in seq:
        if op is _rc.LITERAL:
            # Only ASCII: the gate reads the line with casefold(), which also folds the Kelvin sign and
            # the long s to k and s; a non-ASCII literal's folding is not worth reasoning about.
            if av < 128:
                run.append(chr(av).lower())
                continue
            flush()
            continue
        flush()
        if op is _rc.SUBPATTERN:
            out |= _required(av[-1])
        elif op is _rc.BRANCH:
            sets = [_required(b) for b in av[1]]
            union = set().union(*sets)
            # Common by containment, not equality: (crash|crashed) requires "crash".
            out |= {lit for lit in union if all(any(lit in x for x in s) for s in sets)}
        elif op in (_rc.MAX_REPEAT, _rc.MIN_REPEAT, getattr(_rc, "POSSESSIVE_REPEAT", None)):
            if av[0] >= 1:
                out |= _required(av[2])
        elif op is getattr(_rc, "ATOMIC_GROUP", None):
            out |= _required(av)
        elif op is _rc.ASSERT:
            out |= _required(av[1])
        # AT (\b ^ $), IN, ANY, NOT_LITERAL, ASSERT_NOT, GROUPREF, ...: the run is broken, nothing required.
    flush()
    return out


@dataclass
class Pattern:
    id: str
    component: str
    severity: str
    match: List[re.Pattern]
    hint: List[str]
    title: str
    meaning: str = ""
    check: str = ""
    docs: str = ""
    pack: str = ""
    source: str = ""
    # Which document sets may explain it: "broadcom" (kb/vcenter, kb/nsx) and
    # "vendor" (kb/logs). A Linux OOM line matched a Broadcom KB about VM
    # snapshots -- a confident pointer to the wrong page is worse than none.
    docs_from: Tuple[str, ...] = ("broadcom", "vendor")
    generic: bool = False
    kb: Tuple[str, ...] = ()            # pinned Broadcom pages (kb_id in the bundles)
    # Words a follow-up fix question uses for this pattern ("잠금 해제", "unlock"): the gateway sends
    # such a question to the pinned KB (kb_followup in the answer), see LogsService._kb_followup.
    asked_as: Tuple[str, ...] = ()
    # Questions an answer that found this pattern offers next, first ("이어서 물어볼 만한 것"): the
    # showcase's next question is the pack's to say, not code per pattern.
    next: Tuple[str, ...] = ()
    # Regexes for the gateway's fix route: what a question must also say to mean this pattern's KB
    # with no earlier answer, and what makes it another subject even after one (3rd QA, 10-23).
    asked_with: str = ""
    not_asked_with: str = ""
    # Per regex, the literals a line must contain for it to match (required_literals); () = no gate.
    gate: Tuple[Tuple[str, ...], ...] = ()

    def hits(self, text: str, folded: Optional[str] = None) -> bool:
        """Whether any regex matches. `folded` is text.casefold(), passed by classify so 150
        patterns fold a line once; a regex whose required literals are not in it is not searched."""
        if folded is None:
            folded = text.casefold()
        for i, rx in enumerate(self.match):
            need = self.gate[i] if i < len(self.gate) else ()
            if need and not all(lit in folded for lit in need):
                continue
            if rx.search(text):
                return True
        return False

    def fields(self, text: str) -> Tuple[str, ...]:
        """The named groups of the first regex that matches with any, in
        group order ("sc-demo", "10.50.89.231"). A pack names what a line
        is about (who, from where) this way instead of code per pattern;
        the unclassified template masks those numbers, and "who tried from
        where" was the question (showcase F3, 2026-10-22)."""
        return tuple(self.named(text).values())

    def named(self, text: str) -> Dict[str, str]:
        """fields() by group name, in group order ({"op": ..., "user": ...})."""
        text = clean(text)
        for rx in self.match:
            if not rx.groupindex:
                continue
            m = rx.search(text)
            if m:
                out = {n: (who(v) if n == "user" else v.strip())
                       for n, v in sorted(m.groupdict().items(), key=lambda kv: rx.groupindex[kv[0]]) if v}
                if out:
                    return out
        return {}


_VPXUSER = re.compile(r"vpxuser(?::(.*))?", re.I)


def who(user: str) -> str:
    """A user as an operator reads it. hostd names a change vCenter made "vpxuser:<the user who asked
    vCenter>" -- that user, said to have gone through vCenter; "vpxuser" alone tells only that vCenter
    did it, and no user is guessed. RFC 5424 escapes the domain's backslash."""
    u = (user or "").strip().strip('"').replace("\\\\", "\\")
    m = _VPXUSER.fullmatch(u)
    if not m:
        return u
    real = (m.group(1) or "").strip()
    return f"{real} (vCenter 경유)" if real else "vCenter 경유(vpxuser)"


def kb_followup(p: Pattern) -> List[Dict[str, Any]]:
    """The Broadcom KB numbers pinned to a pattern, as the gateway uses them: a fix question about
    the pattern ("vCenter 로그인 실패 해결방법") opens that KB through `tool` (NSX KBs are
    nsx_query's), and `words` are how such a question names the pattern (`asked_as`). Pure: the
    answer's kb_followup and the gateway's guarded import (brcm_mcp.backends) both read it here,
    so there is no second copy to drift."""
    out = []
    for k in p.kb:
        m = re.fullmatch(r"kb-(\d{5,7})", k)
        if m:
            out.append({"kb": m.group(1), "tool": "nsx_query" if p.pack == "vmware-nsx" else "vcenter_query",
                        "pattern": p.title, "words": list(p.asked_as),
                        **({"with": p.asked_with} if p.asked_with else {}),
                        **({"without": p.not_asked_with} if p.not_asked_with else {})})
    return out


@dataclass
class PatternIndex:
    patterns: List[Pattern] = field(default_factory=list)
    packs: Dict[str, int] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)

    @classmethod
    def load(cls, extra_dirs: Iterable[str] = ()) -> "PatternIndex":
        by_id: Dict[str, Pattern] = {}
        index = cls()
        files = sorted(glob.glob(os.path.join(BUILTIN_DIR, "*.json")))
        for d in extra_dirs:
            if d and os.path.isdir(d):
                files += sorted(glob.glob(os.path.join(d, "*.json")))
        for path in files:
            try:
                with open(path, encoding="utf-8") as f:
                    pack = json.load(f)
            except (OSError, ValueError) as exc:
                index.errors.append(f"{os.path.basename(path)}: {exc}")
                continue
            if not isinstance(pack, dict) or not isinstance(pack.get("patterns"), list):
                continue          # a document bundle's metadata, not a pack
            name = str(pack.get("pack") or os.path.basename(path))
            n = 0
            for raw in pack["patterns"]:
                try:
                    p = Pattern(
                        id=str(raw["id"]), component=str(raw.get("component", name)),
                        severity=str(raw.get("severity", "warning")).lower(),
                        match=[re.compile(m, re.I) for m in raw["match"]],
                        gate=tuple(required_literals(m) for m in raw["match"]),
                        hint=[str(h) for h in raw.get("hint") or []],
                        title=str(raw.get("title") or raw["id"]),
                        meaning=str(raw.get("meaning", "")), check=str(raw.get("check", "")),
                        docs=str(raw.get("docs", "")), pack=name,
                        source=str(raw.get("source") or pack.get("source") or ""),
                        # An empty list is a choice ("no pointer"), not "use the pack's".
                        docs_from=tuple(raw["docs_from"] if "docs_from" in raw
                                        else pack.get("docs_from") or ("broadcom", "vendor")),
                        generic=bool(raw.get("generic", False)),
                        kb=tuple(str(k) for k in raw.get("kb") or ()),
                        asked_as=tuple(str(w) for w in raw.get("asked_as") or ()),
                        next=tuple(str(q) for q in raw.get("next") or ()),
                        asked_with=str(raw.get("asked_with") or ""),
                        not_asked_with=str(raw.get("not_asked_with") or ""))
                    for rx in (p.asked_with, p.not_asked_with):
                        re.compile(rx)      # a broken one drops the pattern here, not the route later
                except (KeyError, re.error, TypeError) as exc:
                    index.errors.append(f"{name}/{raw.get('id', '?')}: {exc}")
                    continue
                by_id[p.id] = p
                n += 1
            index.packs[name] = index.packs.get(name, 0) + n
        index.patterns = list(by_id.values())
        for e in index.errors:
            log.warning("pattern pack: %s", e)
        log.info("log patterns: %d from %d packs", len(index.patterns), len(index.packs))
        return index

    def stats(self) -> Dict[str, Any]:
        return {"patterns": len(self.patterns), "packs": dict(self.packs),
                "pack_errors": len(self.errors)}

    def hints(self) -> List[str]:
        """Pre-filter words: error meanings plus the distinctive words of the packs."""
        out: List[str] = list(ERROR_TERMS)
        seen = {x.lower() for x in out}
        for p in self.patterns:
            for h in p.hint:
                low = h.lower()
                if low in seen or low in _HINT_STOP or low.isdigit() or len(low) < 4:
                    continue
                seen.add(low)
                out.append(h)
        return out

    def classify(self, text: str) -> Optional[Pattern]:
        """The pattern a line belongs to: a specific one over a catch-all, then
        the most severe. A recovery line ("restored", "deasserted") is none."""
        text = clean(text)
        if RECOVERY.search(text) or AUDIT_LINE.search(text) or is_noise(text):
            return None
        best: Optional[Pattern] = None
        folded = text.casefold()
        for p in self.patterns:
            if not p.hits(text, folded):
                continue
            key = (p.generic, SEVERITY_ORDER.get(p.severity, 9))
            if best is None or key < (best.generic, SEVERITY_ORDER.get(best.severity, 9)):
                best = p
        return best


# RFC 5424 structured data as ESXi and NSX send it: [esx@4413 sub="..." opID="..."].
_SD = re.compile(r'\[[\w.-]+@\d+(?:\s+[\w.-]+="(?:[^"\\]|\\.)*")*\s*\]')
_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\S+|[A-Z][a-z]{2}\s+\d+\s+[\d:]+)\s+")
# Severity said in the line: level="INFO" (NSX), In(166)/Db(167)/Vb(168) (ESXi 8+),
# "severity=info".
# JSON loggers: "level":"info"; an HTTP access record that answered 2xx/3xx
# ("uri":"/appplatform/authorize","status":200, Supervisor control plane, 100-question run).
# The access-record branch ends in an empty group: it says no level word, and parse_line
# reads a match whose groups are all empty as "info" -- removing "()" makes it an error again.
_QUIET = re.compile(r'\blevel="?(info|debug|trace|verbose)\b|\b(In|Db|Vb)\(\d{3}\)|'
                    r'\bseverity\s*[=:]\s*"?(info|debug|trace|verbose)\b|'
                    r'"level"\s*:\s*"(info|debug|trace)"|^(?!.*"level"\s*:\s*"(?:error|warn|fatal)).*"uri":"[^"]*".*"status":\s*[23]\d\d\b()',
                    re.I)
# Lines that look like faults to a word filter and are not: vSAN's trace
# buffers print periodic statistics ("vsantraceUrgent ... DOMTraceCompSchedStats3:
# {'num ...", first lab 2026-10-15, counted 312 times as an availability problem).
# hostd prints the TCP stack's "congestion control algorithm: newreno" at start-up; the
# store's "congestion" word filter brought 211 of them into esx08's unclassified table
# (100-question run, 2026-10-17).
# The stats record is "DOMTraceCompSchedStats3:" -- no word break before "Stats", so the first
# form never matched on the lab (158 rows topped esx09's table, 100-question run).
# Supervisor services dump Go structs of the Pod they reconcile (harbor's "...LastProbeTime:...",
# "&Capabilities{...}" continuation lines), and a periodic health record says "errors":null --
# a word filter takes all of them for errors.
# hostd's "Clear APD state for 'vdisk' object" is housekeeping, not an APD (292 lines answered
# "APD 로그 있어?"); HA's periodic state dump and isolation pinger chatter filled "HA 장애조치
# 로그" ahead of the VM resets (100-question run).
# The ESXi shell audit records each command with its exit ("auditID=\"shell.cmd\" command=\"esxcli
# vsan storage disk list\" result=\"failed\""): an operator typing, read as a vSAN disk failure.
# Fdm's config dump ("Failover is enabled", "# failover hosts specified") and hostd's "translated
# error to success" carry an error stem and say nothing is wrong (159 lab, 2026-10-19).
# vsantraceUrgent's state-callback records ("DOMTraceLeafDiskDecomStateCb: {'obj': ...}") are trace
# dumps too: 265 of them led the unclassified table of "Logs 서버 오류 로그" (159, 2026-10-19).
NOISE = re.compile(r"\bvsantrace\w*\b.*(?:Stats\d*:|\bDOMTrace\w*:\d+: \{')|^\S*\s*\{'num |congestion control algorithm"
                   r"|\"state\":\"OK\".*\"errors\":null|Clear APD state for"
                   r"|ICMP reply for non-existent pinger|\bhostId=host-\d+ state=\w+ master="
                   r"|auditID=\"shell\.cmd\"|^(?!.*\bfail(?:ed|ure)\b).*(?:\bFailover is enabled\b|\bfailover hosts specified\b)"
                   r"|translated error to success"
                   # hostd's network reads (queryNetworkHint every minute) and a change's completion line:
                   # the "네트워크 구성 변경" topic reads every NetworkSystem line (F4, 159 10-23).
                   # A failed read stays (QA L2): only the Created line and a success.
                   r"|^(?!.*\bStatus\s+(?:error|fail))(?=.*\bhaTask-\S*?NetworkSystem\.(?:query|retrieve)\w*)"
                   r"|\bTask Completed\s*:\s*haTask-\S*?NetworkSystem\.\S+\s+Status success"
                   r"|\[VpxLRO\] -- FINISH\b.*\bhost\.NetworkSystem\."
                   # vSAN ConfigStore's INFO chatter, which the change topic's commitTransaction matches.
                   r"|\[ConfigStore:[^\]]*\].*\bCommitTransaction invoked\b"
                   # kubelet-watchdog's all-clear and its routine check line: "No image pull failure
                   # found", "Checking image pull failure and attempt to pull it using ctr" (159, 10-19).
                   r"|\bNo [\w ]{0,20}\bfailures? found\b|kubelet-watchdog: Checking image pull failure\b")
# A struct dump is noise only as a continuation line or an info record: the same dump
# follows a real klog error ("E1016 ... err=\"etcdserver: request timed out\" ...
# LastProbeTime:..."), and that one must stay (QA 2026-10-17).
_DUMP = re.compile(r"LastProbeTime:|&Capabilities\{|ObjectMeta:\{")
_KLOG_LOUD = re.compile(r"(?<![A-Za-z0-9])[EWF]\d{4}\s+\d\d:\d\d:\d\d|\"level\"\s*:\s*\"(error|warn)", re.I)


def is_noise(text: str) -> bool:
    t = clean(text)
    return bool(NOISE.search(t) or (_DUMP.search(t) and not _KLOG_LOUD.search(t)))

# Container runtimes add "stdout F " (CRI log format) and Supervisor services colour their
# levels with ANSI codes: "stdout F \x1b[90m2026-10-15 ...\x1b[32mINFO\x1b[0m utils.go:336
# Successfully created or updated Pod CR" read as an error candidate and, being one long
# line with a pod spec in it, as a certificate failure (harbor, 100-question run). The
# store may already have dropped the ESC byte, hence the optional \x1b.
_ANSI = re.compile(r"\x1b?\[\d{1,3}(?:;\d{1,3})*m")
_CRI = re.compile(r"^(\S+\s+)?(?:stdout|stderr)\s+[FP]\s+")
# klog: "I1016 16:40:03.123 ..." is info, W/E/F are not.
_KLOG_INFO = re.compile(r"^I\d{4}\s+\d\d:\d\d:\d\d")


def clean(text: str) -> str:
    """The line without colour codes and the container runtime's stream prefix."""
    t = _ANSI.sub("", text or "")
    return _CRI.sub(lambda m: m.group(1) or "", t, count=1)


# Severity at the head of the message, Java/logback style: "INFO: [server.config.
# ThrottleFilter.doFilter] - Allowing GET ..." (VCF Operations node, first lab:
# 111 such lines topped the unclassified table because "ThrottleFilter" starts
# with the stem "throttl"). Upper case only, so "info hostd[1]" prose is not read.
# Within the first six words: "NSX 1234 - - INFO dbus-daemon ..." put it fourth (QA).
_HEAD_LEVEL = re.compile(r"^(?:\S+\s+){0,5}?[\[<]?(INFO|DEBUG|TRACE|VERBOSE|FINE|FINER)[\]>]?(?=[:\s\]>])")


_ERRORISH = re.compile(r"\b(err\w*|warn\w*|crit\w*|fatal|severe|fail\w*|exception|panic|alert)\b|"
                       r"\b(Er|Wa|Cr|Al|Em)\(\d{3}\)", re.I)


_ESX_LEVEL = {"in": "info", "db": "debug", "vb": "verbose"}
_ESX_LOUD = re.compile(r"\bWARNING:|\besx\.problem\.|\bvob\.|ha-eventmgr\][^\n]*\bEvent\b|didn't have a heartbeat"
                       r"|\b(?:failed|failure|lost|timed? ?out|error)\b", re.I)


def parse_line(text: str) -> Tuple[str, str, str]:
    """(program, said severity or "", message) of one syslog line.

    The "unmatched" table showed whole RFC 5424 headers ("NSX # [nsx@# comp=..."),
    which nobody could read (first lab). Program + message is what an operator
    scans for.
    """
    t = _TS.sub("", clean((text or "").strip()), count=1)
    quiet = _QUIET.search(t)
    level = (next((g for g in quiet.groups() if g), "") or "info").lower() if quiet else ""
    # ESXi writes its level as In(166) / Db(167) / Vb(168): read as "in", every ESXi INFO
    # line stayed an error candidate (a resync topic showed In(166) progress as errors).
    if level in _ESX_LEVEL:
        # ...but ESXi 8 stamps every vmkernel line In(182), WARNINGs included, and hostd's
        # event manager reports lost access or a red alarm at In(166) (QA 5ce7b5e): those stay.
        level = "" if _ESX_LOUD.search(t) else _ESX_LEVEL[level]
    if not level:
        head = _HEAD_LEVEL.match(t)
        # "ERROR: Failed to get INFO from host", "WARNING: NMP: INFO path down",
        # "Failed to fetch DEBUG bundle": the INFO/DEBUG there is a word in an
        # error, not the line's level (QA 2026-10-15).
        if head and not _ERRORISH.search(t[:head.start(1)]):
            level = head.group(1).lower()
        elif _KLOG_INFO.match(t):
            level = "info"
    sd = _SD.search(t)
    if sd:
        head, msg = t[:sd.start()].split(), t[sd.end():].strip()
        # head: [host] app procid msgid -- the program is the first word that
        # is not the host and not a number or "-".
        words = [w for w in head if w != "-" and not w.isdigit()]
        app = words[1] if len(words) >= 2 and "." in words[0] else (words[0] if words else "")
        return app, level, msg
    m = re.match(r"^(?:\S+\.\S+\s+)?([\w./-]+?)(?:\[\d+\])?:\s+(.*)$", t)
    if m:
        return m.group(1), level, m.group(2)
    return "", level, t


def is_quiet(text: str) -> bool:
    """The line itself says INFO/DEBUG: an error word in it (errorCode=0,
    "failed=0") does not make it an error."""
    return parse_line(text)[1] in ("info", "debug", "trace", "verbose", "fine", "finer")


TEMPLATE_CHARS = 140
# Storage device identifiers (naa.6000..., eui.000..., t10.ATA_____..., mpx.vmhba0:C0:T0:L0): one row per
# LUN hid that one message was the same on every device (#106, after the colleague's template miner).
_DEV = re.compile(r"(?<![\w.])(?:naa|eui|t10|mpx)\.[\w.:-]+", re.I)
# vCenter managed object ids (vm-123, host-45, domain-c7, dvportgroup-9, datastore-12, resgroup-8,
# resgroup-v3, network-10, dvs-4, datacenter-2, group-d1/v3/n5/h4/p6). Not inside a name: an "esx08-vm-1"
# is a VM, a "ha-host" has no digits.
_MOID = re.compile(r"(?<![\w-])(?:(?:vm|host|dvportgroup|dvs|datastore|datacenter|network|resgroup)-\d+|"
                   r"domain-[cs]\d+|resgroup-v\d+|group-[dvnhps]\d+)(?![\w-])")
_MAC = re.compile(r"(?<![\w:])(?:[0-9a-f]{2}:){5}[0-9a-f]{2}(?![\w:])", re.I)


def template(text: str) -> str:
    """A line with its variable parts folded, for counting unmatched errors:
    "program: message", without the syslog header."""
    return _template(text)[:TEMPLATE_CHARS]


def template_for_grouping(text: str, names: Iterable[str] = ()) -> str:
    """template() with the names of what the line is about folded to <OBJ>: the host or entity the
    caller asked for, in its full and short form. Across hosts "hostd: esx08 lookup failed" and
    "hostd: esx09 lookup failed" are one message; template() keeps the names on purpose (a row that
    says which host is what an operator reads), so this is a separate key for grouping and
    correlation, never the row's text."""
    t = _template(text)
    forms = set()
    for n in names:
        n = (n or "").strip()
        if not n:
            continue
        forms.add(n)
        short = n.split(".", 1)[0]
        # A two-letter short form ("vm", "db") would fold ordinary words.
        if short != n and len(short) >= 3:
            forms.add(short)
    for n in sorted(forms, key=len, reverse=True):
        t = re.sub(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", "<OBJ>", t, flags=re.I)
    return t[:TEMPLATE_CHARS]


def _template(text: str) -> str:
    app, _level, msg = parse_line(text)
    t = f"{app}: {msg}" if app else msg
    # A time or a JSON blob inside the message split one message into a row per day / per
    # policy ("#-#-#5T1#" vs "#-#-#6T1#"; vsansystem's "XML conversion failed for blob: {...}"
    # took five rows of esx08's table, 100-question run).
    t = re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?Z?", "<time>", t)
    # vCenter relays its events with a second syslog header ("<time> ks-vcs9-mgmt.rainbow.lab
    # vcenter-server: The dvPort ..."), and that header led every vCenter row (159 lab).
    t = re.sub(r"^(?:[\w./-]+:\s+)?<time>\s+\S+\s+(?=[\w./-]+(?:\[\d+\])?:\s)", "", t)
    # Before the hex and number folds: a device id, a MAC and a MoID are digits to them, and "naa.#"
    # and "<time> vm-#" said less than what they are.
    t = _MAC.sub("<MAC>", t)
    t = _DEV.sub("<DEV>", t)
    t = _MOID.sub("<MOID>", t)
    # klog's date ("E1018 ...", "E1019 ...") split one error into a row per day (159 lab).
    t = re.sub(r"(?<![A-Za-z0-9])([EWIF])\d{4}(?=\s)", r"\1####", t)
    # Keep what an API failure says in its JSON body (NSX "Request failed: {...error_message...}"),
    # fold the rest: two different NSX errors became one row with nothing to read (QA). A
    # Supervisor service's line may be the JSON record itself ({"level":"error",...,"msg":...}).
    m = re.search(r"(^|:\s*)\{\".*$", t)
    if m:
        said = re.search(r'"(?:error_message|message|msg|reason|error)"\s*:\s*"([^"]{1,80})', m.group(0))
        t = t[:m.start()] + m.group(1) + ("{… " + said.group(1) + " …}" if said else "{…}")
    # VCF Automation services put their context in brackets before the message ("WARN event-broker
    # [host='ebs-app-…' thread=… user='service-account-…' trace=…] c.v.a.…: message"): rows split
    # by service account and the 140-character cut fell before the message (159, 2026-10-19).
    t = re.sub(r"\[host='[^\]]*\]\s*", "", t)
    # Not inside a name: "…-29871960xgdp.vmx" became "…-2987196" + "0x#" (159, 2026-10-19).
    t = re.sub(r"(?<![A-Za-z0-9])0x[0-9a-f]+", "0x#", t, flags=re.I)
    # Bare hex ids ("BackMap_Lookup failed (bpn 4000061e7b)") made one row per page number
    # (159 lab, 2026-10-19). Eight or more hex digits with a digit and a letter in them.
    # Folded to "#" like a number: "bpn 40000654d7" and "bpn 4000061250" made two rows (159, 10-19).
    t = re.sub(r"(?<![A-Za-z0-9])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}(?![A-Za-z0-9])", "#", t, flags=re.I)
    t = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", "<uuid>", t, flags=re.I)
    # Whole numbers only: "k8s" and "v1" are names, and "k#s" read as noise.
    # Digits glued to digits count too: "(?<![A-Za-z])" alone turned 2345670us into #0us and
    # cpu45 into cpu4#, one row per value (QA 2026-10-17). Names (k8s, v1, esx08) keep letters.
    t = re.sub(r"\bcpu\d+", "cpu#", t)
    t = re.sub(r"(?<![A-Za-z0-9])\d+(?=(?:us|ms|ns)?(?![A-Za-z0-9]))", "#", t)
    return t


# Bundles in kb/ that explain no log line. The vSphere 9.0 books (#1194) are how-to pages, and two words shared with a title were
# enough: "Failed to allocate memory for the session cache" was offered "Allocate Memory Resources to a Virtual Machine".
_NOT_FOR_LOG_LINES = ("addon-vsphere90-manuals-",)


class DocSearch:
    """Related documents for a pattern, from the same KB bundles the products use.

    Uses vcenter_mcp's KnowledgeBase engine (BM25 over the tars in kb/). The
    engine keeps its cache in VC_KB_CACHE, shared by the whole process, so
    each directory here gets a cache file of its own instead.
    """

    def __init__(self, dirs: List[str], cache_dir: str, min_score: float = 8.0):
        # The products' threshold (12) is tuned for "answer this question from a
        # document". Here a document is a pointer next to log evidence, and the
        # search phrase is short, so a lower bar is the right trade.
        self.bases = []
        try:
            from vcenter_mcp.kb import KnowledgeBase
        except Exception as exc:  # noqa: BLE001 - documents are optional
            log.warning("related documents off (vcenter_mcp KB engine not importable): %s", exc)
            return

        class _KB(KnowledgeBase):
            def __init__(self, source, cache):
                super().__init__(source=source, min_score=min_score)
                self._cache_file = cache

            def _cache_path(self):
                return self._cache_file

        vendor = [d for d in dirs if os.path.basename(d.rstrip("/")) == "logs"]
        broadcom = [d for d in dirs if d not in vendor]
        # kb/vcenter and kb/nsx both carry the same VCF 9.1 manual tar. One
        # directory of links, each file once, keeps a single copy in memory.
        merged = os.path.join(cache_dir, "logs-docs-broadcom")
        try:
            os.makedirs(merged, exist_ok=True)
            for old in os.listdir(merged):
                os.unlink(os.path.join(merged, old))
            for d in broadcom:
                if not os.path.isdir(d):
                    continue
                for fn in sorted(os.listdir(d)):
                    # Absolute: a relative LOGS_DOCS_SOURCE made every link dangle.
                    src, dst = os.path.abspath(os.path.join(d, fn)), os.path.join(merged, fn)
                    if fn.startswith((".", *_NOT_FOR_LOG_LINES)) or not os.path.isfile(src) or os.path.lexists(dst):
                        continue
                    os.symlink(src, dst)
        except OSError as exc:
            log.warning("related documents: cannot prepare %s: %s", merged, exc)
            merged = ""
        for tag, d in [("broadcom", merged)] + [("vendor", v) for v in vendor]:
            if not d or not os.path.isdir(d) or not any(
                    not n.startswith(".") for n in os.listdir(d)):
                continue
            cache = os.path.join(cache_dir, f"logs-docs-{tag}.json")
            try:
                self.bases.append((tag, _KB(d, cache).load()))
            except Exception:  # noqa: BLE001
                log.exception("related documents: cannot load %s", d)

    def title(self, kb_id: str) -> str:
        """The title of a pinned page, or "" when the bundles do not carry it."""
        for _tag, b in self.bases:
            for sec in getattr(b, "sections", []) or []:
                if sec.kb_id == kb_id:
                    return _section_title(sec)
        return ""

    def _article(self, kb_id: str) -> List[Any]:
        """Every section of one article, across the bases (built once)."""
        if not hasattr(self, "_by_kb"):
            self._by_kb: Dict[str, List[Any]] = {}
            for _tag, b in self.bases:
                for sec in getattr(b, "sections", []) or []:
                    if sec.kb_id:
                        self._by_kb.setdefault(sec.kb_id, []).append(sec)
        return self._by_kb.get(kb_id, [])

    def kb_match(self, line: str, kb_ids: Iterable[str] = (), threshold: float = 0.8
                 ) -> Optional[Dict[str, Any]]:
        """The Broadcom article this log line is the symptom of, when one fits.

        Operator rule (2026-10-15): name a KB and its fix only when the log
        line matches it by 80% or more; otherwise say what to check. "Match"
        is the share of the line's own words -- program and message, numbers
        and ids folded away -- that the article contains. KB symptom
        sections quote the log line, so a real hit scores high, and a page
        that merely shares a topic does not reach the bar.
        Candidates: the pattern's pinned KBs, then a BM25 search on the
        message in the Broadcom bundles.
        """
        app, _level, msg = parse_line(line)
        want = _match_words(f"{app} {msg}")
        if len(want) < 3:
            return None                       # too little to judge a match on
        candidates: List[str] = [k for k in kb_ids if k]
        for tag, b in self.bases:
            if tag != "broadcom":
                continue
            try:
                candidates += [sec.kb_id for sec, _s in b.search(msg, limit=5) if sec.kb_id]
            except Exception:  # noqa: BLE001
                continue
        best: Optional[Dict[str, Any]] = None
        for kb_id in dict.fromkeys(candidates):
            # Knowledge-base articles only: a manual page is not "the KB for
            # this line", and its size alone covers most words (a 0.6 "match"
            # of the vSphere Web Services API guide to an NSX IDPS line).
            if not _is_kb_article(kb_id):
                continue
            secs = self._article(kb_id)
            if not secs:
                continue
            # One section has to carry the words -- Symptoms sections quote the
            # log line. Summed over a long article, unrelated words added up.
            score = max(len(want & _match_words(f"{s.heading} {s.text} {getattr(s, 'english', '')}"))
                        for s in secs) / len(want)
            if best is None or score > best["score"]:
                best = {"kb_id": kb_id, "title": _section_title(secs[0]), "score": score,
                        "fix": _resolution(secs)}
        return best if best and best["score"] >= threshold else None

    def stats(self) -> Dict[str, Any]:
        return {"bases": len(self.bases),
                "sections": sum(len(getattr(b, "sections", []) or []) for _, b in self.bases)}

    def find(self, phrase: str, limit: int = 1,
             scope: Tuple[str, ...] = ("broadcom", "vendor")) -> List[Tuple[str, str]]:
        """[(kb_id, title)] best first across the bases in `scope`."""
        if not phrase:
            return []
        hits = []
        for tag, b in self.bases:
            if tag not in scope:
                continue
            try:
                # A few candidates: the first may fail the title check below
                # while the second is the right page (APD -> KB 318712).
                hits += b.search(phrase, limit=max(5, limit * 5))
            except Exception:  # noqa: BLE001
                continue
        hits.sort(key=lambda h: -h[1])
        want = _words(phrase)
        out, seen = [], set()
        for section, _score in hits:
            key = section.kb_id or section.title
            if key in seen:
                continue
            seen.add(key)
            # BM25 always returns something; a pointer is shown only when the
            # page's own title shares two real words with what the line is
            # (KB 320782 "vc-ws1a-broker" answered a vPostgres error).
            have = _words(f"{section.title} {section.heading}")
            if len(want & have) < 2:
                continue
            out.append((section.kb_id, _section_title(section)))
            if len(out) >= limit:
                break
        return out


def _section_title(sec) -> str:
    """A section's own title, or its heading when the title is only the kb_id."""
    return sec.title if sec.title and sec.title != sec.kb_id else sec.heading


_STOP = {"the", "and", "for", "with", "from", "this", "that", "error", "errors", "failed",
         "failure", "esxi", "vmware", "host", "issue", "issues", "when", "after", "not"}


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9-]{2,}", (text or "").lower()) if w not in _STOP}


_MATCH_STOP = _STOP | {"has", "have", "had", "was", "were", "been", "are", "while", "into", "out",
                       "will", "can", "could", "may", "any", "all", "but", "its", "via", "per", "our",
                       "your", "you", "they", "than", "then", "there", "which", "who", "what", "under"}


def _match_words(text: str) -> set:
    """Words that identify a log line: no numbers, ids or filler."""
    t = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|0x[0-9a-f]+|#", " ", (text or "").lower())
    return {w.strip(".:-") for w in re.findall(r"[a-z][a-z0-9_.:-]{2,}", t)
            if w.strip(".:-") not in _MATCH_STOP and not re.fullmatch(r"[a-z]?\d[\d.:-]*", w)}


_FIX_HEADINGS = ("resolution", "workaround", "fix", "해결", "조치")


def _resolution(sections) -> str:
    """The first sentences of the article's Resolution/Workaround section."""
    for sec in sections:
        if any(h in (sec.heading or "").lower() for h in _FIX_HEADINGS):
            text = re.sub(r"\s+", " ", sec.text or "").strip()
            # Lead-in only: the full steps belong in the KB, not in a 2.8K reply.
            cut = re.split(r"(?<=[.!?。])\s", text)
            return " ".join(cut[:2])[:220]
    return ""


def _is_kb_article(kb_id: str) -> bool:
    return bool(re.fullmatch(r"(kb-)?\d{4,}", kb_id or ""))
