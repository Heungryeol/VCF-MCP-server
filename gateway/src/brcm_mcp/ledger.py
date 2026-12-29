"""The conversation ledger: one row per answer the gateway delivered, per conversation (#672, step 2).

Why: the state a follow-up reads ("나머지 보여줘", a bare "해결 방법", a chip) was kept in four places -- each product's
own memory, the products' hand-off files (MCP_HANDOFF_DIR), the gateway's in-process Turn, and all of it under one
"global" key for every chat. When two of them disagree the user is continued from an answer they never saw (#669
R669-1: an answer the gateway asked for and threw away wrote "I answered last"). The ledger is the one record the
gateway trusts: only what reached the user is written, in order, under the conversation it belongs to, and it
survives a restart of the gateway.

What a row holds is what a follow-up needs, not the answer: the tool asked and the product that answered, the
sentence, the reference the answer opened ("KB 376425 · Cause", "p.4241"), its chips. 0.5 KB a row; 2,000 calls a day
for 30 days is ~30 MB. The sentences carry names of the customer's environment, so the file is 0600 and rows older than
BRCM_LEDGER_DAYS (default 30) are deleted.

The follow column (W-779 step 2, BRCM_LEDGER_FOLLOW=on): what vCenter's own memory held after the answer -- the page the
next "나머지" continues, the document the next "해결 방법" opens (turn_memory.Remembered, 16 fields). Written only on a row
whose answer changed it (NULL = as the row before), 1-3 KB then; the column of a row older than BRCM_LEDGER_FOLLOW_HOURS
(default 24) is emptied, so the file stays a day of follow plus the 0.5 KB rows above. Only the groups switched on with
BRCM_LEDGER_FOLLOW=read and BRCM_LEDGER_FOLLOW_GROUPS read it (W-779 step 4); with it merely on, the answers are the same.
NSX's continuation memory is in the same column under a key of its own ("nsx:", nsx_mcp.turn_context -- the document
being read and where its next page starts, the remembered list's mark and how much of it was shown; six fields, 0.1-0.3
KB, no sentence and no row of the list). Written by the same rule, read by nothing yet (#1025, the NSX part, step 1);
in the shadow and read settings NSX compares its memory with it and the differences are logged (step 2).

Which conversation: the first of the headers in CONVERSATION_HEADERS a request carries, else "global" -- what the
gateway used before. Whether PAIS passes Open WebUI's chat id on to the MCP server is not known yet (#672 "먼저 확인할
것"), so each distinct set of request header NAMES is logged once, never their values.

A failing file is a warning per kind and BACKOFF_SECONDS of not touching it: the calls of that minute are answered and
not recorded, and a restart inside it resumes the product of the answer before (R674-15).

Off by default (BRCM_LEDGER=off): nothing is written and the gateway behaves as before. On, the gateway's Turn for a
conversation starts from the ledger's last row (last_product) and the conversation key replaces "global".
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

log = logging.getLogger("brcm_mcp.ledger")

DEFAULT_PATH = "/var/lib/brcm-mcp/ledger.db"
DEFAULT_DAYS = 30
# How long a follow value is kept in its row (BRCM_LEDGER_FOLLOW_HOURS). The product's own memory lasts 600 s
# (VC_TURN_MEMORY_TTL); a day is for a restart to resume from and for the shadow period to compare against.
DEFAULT_FOLLOW_HOURS = 24
# A row's follow is read back through at most this many rows of the conversation: a target not seen in them has not
# changed lately, and the file's index is by conversation, so the read stays one short scan.
FOLLOW_ROWS_READ = 60
# Checked in order; the value names the conversation. Not mcp-session-id: Open WebUI connects a new MCP client for a tool
# call (utils/middleware.py connect_mcp_server), and on 159 the flow log could not tell two chats apart by session
# (deploy/photon/flow.py _best_session) -- keyed by it, every call would be a conversation of its own and "나머지 보여줘"
# would find nothing to continue. X-OpenWebUI-Chat-Id is what Open WebUI sends with ENABLE_FORWARD_USER_INFO_HEADERS=true
# (FORWARD_SESSION_INFO_HEADER_CHAT_ID, utils/tools.py build_tool_server_headers); a client in between (PAIS) has to pass
# it on, which is what the header-name log below finds out.
CONVERSATION_HEADERS = ("x-openwebui-chat-id", "x-chat-id", "x-conversation-id")
# Distinct sets of header names logged; enough for the tool path, the agent path and a stray client.
NAME_SETS_LOGGED = 10
# A reference an answer opened: "KB 376425 · Cause", "VCF 9.1 문서 p.4241 · …", "p.3859".
_REF = re.compile(r"KB\s*\d{5,7}(?:\s*·\s*[^\n]{1,60})?|p\.\d{1,5}")
_ON = ("on", "1", "true", "yes")
# A sentence's secret is not kept for 30 days (R674-4): "암호는 Passw0rd!" / "password=…" / "token: …" -> "****". The products
# never need the value back, and the flow log masks only argument keys.
# Only a keyword as a word of its own ("암호화" and "pwdLastSet" are not), only after a separator that assigns a value
# (는/은, ":", "=", "is"), and only a value that looks like one -- a digit or a symbol in it, or 16 characters or more --
# so "암호 정책 보여줘", "토큰 만료 알림", "password 변경 방법" stay as asked (R674-11). "root/VMware1!" too.
_SECRET_KEY_WORD = r"(?:암호(?!화)|비밀\s*번호|비번|패스워드|(?<![a-z])(?:password|passwd|pwd|token|secret|api[_ -]?key)(?![a-z])|토큰)"
# One way to read each run of blanks (#659 G-45): "\s*" before "\s+is" let the two share the blanks, and "password" + 10,000
# blanks + "x" took 0.9 s (20,000: about 4 s) on every call the ledger kept.
_SECRET_IN_TEXT = re.compile(_SECRET_KEY_WORD + r"(\s*(?:는|은|:|=)\s*|\s+is(?:\s*[:=]\s*|\s+))(\S+)", re.I)
# Not after "/" or ":" -- "/root/vmware-support.tgz", "https://nsx01/admin/settings2" are paths (R674-14).
_SECRET_AFTER_ACCOUNT = re.compile(r"(?<![\w.:/-])((?:root|admin|administrator(?:@[\w.-]+)?))/(\S+)", re.I)
# A date or a time is what a sentence about expiry says, not a secret ("root 암호는 2026-12-01 에 만료돼?").
_DATE_LIKE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?[.,?!]*$")


def _secret_like(value: str) -> bool:
    # Not complete by design: a secret with no separator ("암호 VMware1! 로 바꿨는데") stays as said -- the masking
    # keeps the obvious "X is Y" forms out of a 30-day file; it is no promise (docs/MANUAL.md).
    if _DATE_LIKE.match(value):
        return False
    return len(value) >= 6 and (bool(re.search(r"[0-9!@#$%^&*+]", value)) or len(value) >= 16)


def masked(text: str) -> str:
    """The sentence with the values that look like secrets as "****"."""
    def keep(m, head):
        return head + "****" if _secret_like(m.group(m.lastindex)) else m.group(0)
    text = _SECRET_IN_TEXT.sub(lambda m: keep(m, m.group(0)[:m.start(2) - m.start(0)]), text)
    return _SECRET_AFTER_ACCOUNT.sub(lambda m: keep(m, m.group(1) + "/"), text)
# A product's own paging memory lasts 10-30 minutes; a last_product older than this continues nothing (R674-3).
RESUME_SECONDS = 1800
# How long a locked database may hold a call (R674-1): sqlite's default is 5 s, on the event loop.
DB_TIMEOUT = 0.5
# After a failure the file is left alone this long, so a database that stays locked costs one wait, not one per call
# (R674-13).
BACKOFF_SECONDS = 60.0
_SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation TEXT NOT NULL,
    ts REAL NOT NULL,
    tool TEXT NOT NULL,
    product TEXT,
    request TEXT NOT NULL,
    ref TEXT,
    chips TEXT,
    follow TEXT
);
CREATE INDEX IF NOT EXISTS turns_by_conversation ON turns (conversation, id);
CREATE INDEX IF NOT EXISTS turns_by_time ON turns (ts);
"""


def enabled() -> bool:
    return os.getenv("BRCM_LEDGER", "").strip().lower() in _ON


def follow_enabled() -> bool:
    """BRCM_LEDGER_FOLLOW (W-779): "off" -- the column is not written, the product gets no context box. Any other value,
    and unset (which is "read", see follow_mode), records. The ledger (BRCM_LEDGER=on, the file opened, with the follow
    column) is where it is written and recovered from after a restart; without it the follow of the running process
    still works (handover.follow_box)."""
    return follow_mode() != "off"


_mode_warned: set = set()


def follow_mode() -> str:
    """BRCM_LEDGER_FOLLOW as one of "off", "record" (any value that is not one of the others: step 2), "shadow" (step 3: the
    product's own memory is compared with the follow column on every read and the difference logged, the answers are not
    touched), "read" (step 4: the shadow as well, and the groups named in BRCM_LEDGER_FOLLOW_GROUPS are read by the product
    from the ledger instead of its own slot). Unset is "read"; record and shadow log one warning (#1033 QA P2-1)."""
    value = os.getenv("BRCM_LEDGER_FOLLOW", "").strip().lower()
    if not value:
        # Unset is "read" (W-779 step 5, admin decision of 12-11): the cover devices that made up for the product's memory
        # of answers the user never got are gone, so reading what the user was shown is what a deployment runs with. The
        # ledger file (BRCM_LEDGER=on) is not needed for it -- without one the follow of the running process is read.
        return "read"
    if value in ("off", "0", "false", "no"):
        return "off"
    mode = value if value in ("shadow", "read") else "record"
    if mode != "read" and value not in _mode_warned:
        # Since step 5 the cover devices are gone: "record" (step 2) and "shadow" (step 3) -- values a deployment set while
        # they stood, and "on"/"true"/"1" typed for "switch it on" -- read nothing, and answers the user never saw are
        # continued with no word in the log (#1033 QA P2-1: "KB 440685 · Resolution (이어서)"). The modes stay (the shadow
        # is a debugging aid and its tests stand), so the deployment is told once.
        _mode_warned.add(value)
        log.warning("BRCM_LEDGER_FOLLOW=%r is %s: nothing is read from the ledger and, since W-779 step 5, nothing covers "
                    "an answer the user never saw -- unset it (read) or set \"off\"", value, mode)
    return mode


def follow_shadow() -> bool:
    """True when the product is to compare what it remembers with what the ledger holds (follow_mode shadow or read; the
    groups it reads from the ledger are left out of the comparison -- they are the ledger's values by then)."""
    return follow_mode() in ("shadow", "read")


# The groups of the product's memory (vcenter_mcp.turn_memory.SHADOW_GROUPS) that BRCM_LEDGER_FOLLOW_GROUPS may switch to
# reading from the ledger, built so far: one group a step (W-779 step 4: doc, rest, fleet, object, then notes). A name in the variable that is not
# here is ignored with one warning.
READ_GROUPS_BUILT = ("doc", "rest", "fleet", "object", "notes", "question")
# NSX's groups (nsx_mcp.turn_context: "nsx." and its own group names; #1025, the NSX part, step 3). Read by default (the
# admin's decision 3 on #1083: once the allow-list's P3s were in, with a 159 run that reads them). "nsx.none" reads none
# of them -- the way back, beside BRCM_LEDGER_FOLLOW=off.
READ_GROUPS_NAMED = ("nsx.doc", "nsx.rest")
# The word that switches NSX's list off ("none" is vCenter's, and both when said alone).
NSX_NONE = "nsx.none"
_groups_warned: set = set()


def follow_groups() -> frozenset:
    """BRCM_LEDGER_FOLLOW_GROUPS ("doc,rest", ...): the groups the products read from the ledger. Only when
    BRCM_LEDGER_FOLLOW is read; unset (or "all") means every group built, vCenter's (READ_GROUPS_BUILT) and NSX's
    (READ_GROUPS_NAMED); "none" alone is the shadow alone.

    The value is two lists in one: the mounted vCenter's groups (the names without a dot) and NSX's ("nsx...."). A list
    the value says nothing about is that product's default -- all its groups: "nsx.doc,nsx.rest" switched vCenter's six
    off, which nobody who writes that line means (QA r1 of #1083, P2-2), and the same holds the other way now that NSX's
    are read by default -- the template's "doc,rest,fleet,object,notes,question", uncommented, does not switch NSX's off.
    Each list is switched off by its own word: "none" for vCenter's ("none,nsx.doc": NSX's document group alone),
    "nsx.none" for NSX's ("nsx.none": vCenter's six and none of NSX's -- the way back). "none" alone -- no other name
    beside it, of either product -- is both: the shadow alone, as before. With a name beside it, "none" is vCenter's
    word only: "none,doc" is vCenter's doc group (the name wins over "none") and NSX's two (its list said nothing), and
    "none,nsx.doc" NSX's document group alone (#1103 QA r1 P3-3: this said "none with no name of NSX's" before).

    Only a name that is built narrows a list. A name that is not ("nsx", "nsx_doc", "dco") is warned about and says
    nothing for either list -- alone it leaves the default (QA r2 of #1083, P3), which is every group since #1103:
    "BRCM_LEDGER_FOLLOW_GROUPS=off" reads all eight, as unset does. The switch is BRCM_LEDGER_FOLLOW=off."""
    if follow_mode() != "read":
        return frozenset()
    raw = os.getenv("BRCM_LEDGER_FOLLOW_GROUPS", "").strip().lower()
    if not raw:
        # unset: every group built -- vCenter's since W-779 step 5, NSX's since the admin's decision 3 on #1083
        return frozenset(READ_GROUPS_BUILT + READ_GROUPS_NAMED)
    names = [n.strip() for n in raw.replace(";", ",").split(",") if n.strip()]
    vcenter: list = []
    nsx: list = []
    every = vcenter_off = nsx_off = False
    for name in names:
        if name == "all":
            every = True
        elif name in ("none", "-"):
            vcenter_off = True
        elif name == NSX_NONE:
            nsx_off = True
        elif name in READ_GROUPS_NAMED:
            nsx.append(name)
        elif name in READ_GROUPS_BUILT:
            vcenter.append(name)
        else:
            if name not in _groups_warned:
                _groups_warned.add(name)
                log.warning("handover ledger: BRCM_LEDGER_FOLLOW_GROUPS names %r, which is not built (built: %s; and all, "
                            "none, %s); ignored", name, ", ".join(READ_GROUPS_BUILT + READ_GROUPS_NAMED), NSX_NONE)
    if every:
        vcenter, nsx = list(READ_GROUPS_BUILT), list(READ_GROUPS_NAMED)
    elif not vcenter and not vcenter_off:
        vcenter = list(READ_GROUPS_BUILT)
    if nsx_off or (vcenter_off and not vcenter and not nsx and not every):
        nsx = []                                        # "nsx.none"; "none" alone is both lists
    elif not nsx and not every:
        nsx = list(READ_GROUPS_NAMED)
    return frozenset(vcenter + nsx)


def follow_reads(*groups: str) -> bool:
    """True when the product reads every one of `groups` from the ledger (follow_mode read and each named in
    follow_groups). A question the gateway asks a product of its own is kept out of the user's memory only for the groups
    read: the inner box holds its writes, but a group the product keeps in its own slot (off, record, shadow, or read with
    the group not named) still has them when the user asks next -- so a feature that asks such a question checks the
    groups that question writes (#1092 QA r5 P3 F1: Avi's members' VM column and vCenter's rest/fleet)."""
    if follow_mode() != "read":
        return False
    read = follow_groups()
    return all(g in read for g in groups)


def follow_reads_vcenter() -> bool:
    """True when every group of vCenter's memory built (READ_GROUPS_BUILT) is read from the ledger -- the gate of a question
    the gateway asks vCenter of its own (Avi's members' VM column, Avi's engine hosts). Not the groups such a question was
    measured to write: a write that empties a field is a write too, and a measurement that filtered empty values left
    two out (remember_fleet empties rest_page and kb_page -- #1101 QA r1 P2-1: after a vCenter list, Avi's check and
    "다음 페이지", the page the user saw was gone where doc or rest was kept in vCenter's own slot). A gate narrowed to a
    measurement breaks silently when the measurement is wrong or vCenter starts writing one group more; all of them does
    not."""
    return follow_reads(*READ_GROUPS_BUILT)


def _follow_hours() -> float:
    try:
        hours = float(os.getenv("BRCM_LEDGER_FOLLOW_HOURS", "") or DEFAULT_FOLLOW_HOURS)
    except ValueError:
        log.warning("BRCM_LEDGER_FOLLOW_HOURS=%r is not a number: %d hours", os.getenv("BRCM_LEDGER_FOLLOW_HOURS"),
                    DEFAULT_FOLLOW_HOURS)
        hours = DEFAULT_FOLLOW_HOURS
    return max(hours, 0.0)


# A slot's own time in the stored follow, where it is not its row's: a slot taken while the file rested is written with a
# later answer's row, and with that row's time it would live longer than the product keeps its memory (#1159 Codex P2).
SLOT_TIME = "_at"


def _follow_json(follow: Dict[str, Dict[str, Any]], older: Optional[Dict[str, float]] = None) -> str:
    """The follow value as stored: {target: {field: value}}. The sentences in it (the one a cut list answered, the one a
    fleet table answered, the last question a remedy follows up) go through masked() like the request column does, and
    none is longer than a request is. `older`: the time of a slot that is older than the row (SLOT_TIME)."""
    clean: Dict[str, Dict[str, Any]] = {}
    for target, slot in follow.items():
        slot = dict(slot)
        if isinstance(slot.get("fleet_request"), str):
            slot["fleet_request"] = masked(slot["fleet_request"][:2000])
        if isinstance(slot.get("last_question"), str):                  # what the user asked, as the request column has it
            slot["last_question"] = masked(slot["last_question"][:2000])
        for cut in ("rest_page", "rest_aside"):                         # the cut list's sentence, and the one set aside
            page = slot.get(cut)
            if isinstance(page, dict) and isinstance(page.get("request"), str):
                slot[cut] = dict(page, request=masked(page["request"][:2000]))
        if older and target in older:
            slot[SLOT_TIME] = older[target]
        clean[str(target)[:120]] = slot
    return json.dumps(clean, ensure_ascii=False, default=str, separators=(",", ":"))


def _days() -> float:
    try:
        days = float(os.getenv("BRCM_LEDGER_DAYS", "") or DEFAULT_DAYS)
    except ValueError:
        log.warning("BRCM_LEDGER_DAYS=%r is not a number: %d days", os.getenv("BRCM_LEDGER_DAYS"), DEFAULT_DAYS)
        days = DEFAULT_DAYS
    return max(days, 0.0)


def reference(payload: Any) -> str:
    """The document or page an answer opened, from its headline ("" for a table or a refusal)."""
    if not isinstance(payload, dict):
        return ""
    head = str(payload.get("headline") or payload.get("summary") or "")
    found = _REF.search(head)
    return found.group(0).strip()[:120] if found else ""


class Ledger:
    """A SQLite file, one connection, a lock: the gateway's calls run on one event loop but tool calls may run in threads."""

    def __init__(self, path: str, days: float) -> None:
        self.path = path
        self.days = days
        self._lock = threading.Lock()
        self._purged = 0.0
        self._failing: set = set()                      # the kinds ("read", "write") failing now, each warned once
        self._paused_until = 0.0
        directory = os.path.dirname(path)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, mode=0o700, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=DB_TIMEOUT)
        for name in (path, path + "-wal", path + "-shm"):
            if os.path.exists(name):
                os.chmod(name, 0o600)                   # an existing 0644 file too (R674-5, R674-13)
        self._db.execute("PRAGMA journal_mode=WAL")      # a reader never waits for a writer
        self._db.executescript(_SCHEMA)
        self.has_follow = self._add_follow_column()
        try:
            self.purge()
        except Exception as exc:  # noqa: BLE001 - a locked file at start delays the purge, it does not turn the ledger off
            self.failed("purge", exc)

    def _add_follow_column(self) -> bool:
        """Does the file have the follow column? A file made before W-779 has none: it is added once, and only when
        BRCM_LEDGER_FOLLOW asks for it -- with the switch off the file is not altered, so a file another connection holds
        locked cannot turn the whole ledger off at start (admin QA of #983, P2-1). Every SELECT below names its columns, so
        a gateway of the older version reads the new file as before (going back is safe). False: the follow column is not
        there (and could not be added), the rest of the ledger works."""
        columns = [row[1] for row in self._db.execute("PRAGMA table_info(turns)").fetchall()]
        if "follow" in columns:
            return True
        if not follow_enabled():
            return False
        try:
            self._db.execute("ALTER TABLE turns ADD COLUMN follow TEXT")
        except sqlite3.OperationalError as exc:
            if "follow" in [row[1] for row in self._db.execute("PRAGMA table_info(turns)").fetchall()]:
                return True                              # another process added it between the check and now
            log.warning("handover ledger: the follow column could not be added (%s); the follow column is off, the ledger "
                        "works as before", exc)
            return False
        return True

    def purge(self, now: Optional[float] = None) -> int:
        """Delete the rows older than `days` and empty the follow column of the rows older than the follow hours; at most
        once an hour, and at start."""
        now = time.time() if now is None else now
        if now - self._purged < 3600:
            return 0
        self._purged = now                              # an hour to the next try, also when this one fails
        gone = 0
        with self._lock:
            if self.days > 0:                           # 0 or less: no row is deleted (documented); the follow column
                gone = self._db.execute("DELETE FROM turns WHERE ts < ?", (now - self.days * 86400,)).rowcount
            if self.has_follow:                         # is still emptied after its hours (admin QA of #983, P3-1)
                self._db.execute("UPDATE turns SET follow = NULL WHERE follow IS NOT NULL AND ts < ?",
                                 (now - _follow_hours() * 3600,))
        if gone:
            log.info("ledger: %d rows older than %g days deleted", gone, self.days)
        return gone

    def write(self, conversation: str, tool: str, product: Optional[str], request: str, payload: Any,
              now: Optional[float] = None, follow: Optional[Dict[str, Dict[str, Any]]] = None,
              follow_ts: Optional[Dict[str, float]] = None) -> None:
        """One row for the answer the user got. `follow`: {target: the product's memory after the answer} for the targets
        this answer changed (see the module's follow column); None writes NULL -- "as the row before". `follow_ts`: when
        each of them was taken; kept with the slot when that was before this answer."""
        chips = payload.get("next") if isinstance(payload, dict) and isinstance(payload.get("next"), list) else []
        row = (conversation, time.time() if now is None else now, tool, product,
               masked(request[:2000]), reference(payload),
               json.dumps([str(c)[:200] for c in chips[:6]], ensure_ascii=False))
        older = {t: at for t, at in (follow_ts or {}).items() if row[1] - at > 1.0}
        with self._lock:
            if self.has_follow:
                self._db.execute("INSERT INTO turns (conversation, ts, tool, product, request, ref, chips, follow) "
                                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row + (_follow_json(follow, older) if follow else None,))
            else:                                       # a file without the column (the switch off, or it could not be added)
                self._db.execute("INSERT INTO turns (conversation, ts, tool, product, request, ref, chips) "
                                 "VALUES (?, ?, ?, ?, ?, ?, ?)", row)
        try:
            self.purge(row[1])
        except Exception as exc:  # noqa: BLE001 - the row is written; the old rows wait for the next hour
            self.failed("purge", exc)

    def last(self, conversation: str) -> Optional[Dict[str, Any]]:
        rows = self.recent(conversation, 1)
        return rows[0] if rows else None

    def last_follow(self, conversation: str, now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
        """What the product's memory held after the user's last answers of this conversation, newest value per target:
        {target: {"ts": the row's time or the slot's own (SLOT_TIME), "slot": {field: value}}}. Rows with no follow are skipped (NULL = unchanged), and
        so are the ones older than the follow hours. {} on any failure or while the file is paused (R674-1)."""
        if self.paused() or not self.has_follow:
            return {}
        now = time.time() if now is None else now
        found: Dict[str, Dict[str, Any]] = {}
        try:
            with self._lock:
                rows = self._db.execute(
                    "SELECT ts, follow FROM (SELECT id, ts, follow FROM turns WHERE conversation = ? ORDER BY id DESC "
                    "LIMIT ?) WHERE follow IS NOT NULL AND ts >= ? ORDER BY id DESC",
                    (conversation, FOLLOW_ROWS_READ, now - _follow_hours() * 3600)).fetchall()
            for ts, text in rows:
                for target, slot in json.loads(text or "{}").items():
                    if target not in found and isinstance(slot, dict):
                        at = slot.pop(SLOT_TIME, None)
                        found[target] = {"ts": min(ts, at) if isinstance(at, (int, float)) else ts, "slot": slot}
        except Exception as exc:  # noqa: BLE001 - a locked or broken file must not fail the call that reads it
            self.failed("read", exc)
            return {}
        self.recovered("read")
        return found

    def resume(self, conversation: str, now: Optional[float] = None) -> Optional[str]:
        """The product a new Turn of this conversation starts from: the last answer's, when it is recent enough that the
        product still has the page to continue (RESUME_SECONDS); None on any failure (R674-1: a locked or broken file
        must not fail the call that reads it)."""
        if self.paused():
            return None
        try:
            last = self.last(conversation)
        except Exception as exc:  # noqa: BLE001
            self.failed("read", exc)
            return None
        self.recovered("read")
        now = time.time() if now is None else now
        if not last or now - float(last.get("ts") or 0) > RESUME_SECONDS:
            return None
        return last.get("product")

    def paused(self, now: Optional[float] = None) -> bool:
        return (time.time() if now is None else now) < self._paused_until

    def failed(self, what: str, exc: BaseException) -> None:
        """One warning per kind until it works again, not a traceback per call (R674-9); in the 159 journal's
        "handover" lines. The file is then left alone for BACKOFF_SECONDS."""
        self._paused_until = time.time() + BACKOFF_SECONDS
        if what not in self._failing:
            self._failing.add(what)
            log.warning("handover ledger: %s failed (%s: %s); calls are answered, not recorded; retried in %gs", what,
                        type(exc).__name__, exc, BACKOFF_SECONDS)

    def recovered(self, what: str) -> None:
        if what in self._failing:
            self._failing.discard(what)
            log.info("handover ledger: %s works again", what)

    def recent(self, conversation: str, n: int = 5) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._db.execute("SELECT ts, tool, product, request, ref, chips FROM turns WHERE conversation = ? "
                                   "ORDER BY id DESC LIMIT ?", (conversation, n))
            rows = cur.fetchall()
        return [{"ts": r[0], "tool": r[1], "product": r[2], "request": r[3], "ref": r[4],
                 "chips": json.loads(r[5] or "[]")} for r in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()


_ledger: Optional[Ledger] = None
_opened = False
_names_logged: set = set()


def get() -> Optional[Ledger]:
    """The process's ledger, or None when off or when the file cannot be opened (logged once; rule 3: the gateway
    still answers, as it did before the ledger)."""
    global _ledger, _opened
    if _opened:
        return _ledger
    _opened = True
    if not enabled():
        return None
    path = (os.getenv("BRCM_LEDGER_PATH", "") or DEFAULT_PATH).strip()
    try:
        _ledger = Ledger(path, _days())
        log.info("handover ledger: on, %s, rows kept %g days", path, _ledger.days)
    except Exception as exc:  # noqa: BLE001 - a bad path or a read-only disk turns the ledger off, not the gateway
        log.warning("handover ledger: %s cannot be opened (%s); off", path, exc)
        _ledger = None
    return _ledger


def reset() -> None:
    """For tests: read BRCM_LEDGER* again on the next get()."""
    global _ledger, _opened, _names_logged
    if _ledger is not None:
        _ledger.close()
    _ledger, _opened, _names_logged = None, False, set()


def conversation_key() -> str:
    """The conversation of the current request: the first CONVERSATION_HEADERS value, else "global"."""
    try:
        from fastmcp.server.dependencies import get_http_headers
        headers = {str(k).lower(): v for k, v in (get_http_headers(include_all=True) or {}).items()}
    except Exception:  # noqa: BLE001 - stdio or in-memory: no headers
        return "global"
    # One name at most 64 characters and the line at most 600 (#659 G-41): a client can send any header it likes.
    names = ", ".join(sorted(str(h)[:64] for h in headers))[:600] or "(none)"
    if names not in _names_logged and len(_names_logged) < NAME_SETS_LOGGED:
        # Names only: which header, if any, carries a chat id is the open question of #672; values may be secrets.
        # "handover" in the line: the 159 journal command shows CALL/handover/ERROR lines only (lab-probe.sh).
        _names_logged.add(names)
        log.info("handover ledger: request header names: %s", names)
        if len(_names_logged) == NAME_SETS_LOGGED:
            # Said once when full: a lab probe or curl filling the slots first hid the PAIS path's set without a word (G-41).
            log.info("handover ledger: %d header name sets logged; later new sets are not logged in this process",
                     NAME_SETS_LOGGED)
    for name in CONVERSATION_HEADERS:
        value = str(headers.get(name) or "").strip()
        if value:
            # A digest, not a cleaned value: "chat/1" and "chat_1", or two long ids cut at 120, were one key (R674-6).
            return f"{name}:{hashlib.sha256(value.encode('utf-8', 'replace')).hexdigest()[:32]}"
    return "global"
