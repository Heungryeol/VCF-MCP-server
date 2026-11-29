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
    chips TEXT
);
CREATE INDEX IF NOT EXISTS turns_by_conversation ON turns (conversation, id);
CREATE INDEX IF NOT EXISTS turns_by_time ON turns (ts);
"""


def enabled() -> bool:
    return os.getenv("BRCM_LEDGER", "").strip().lower() in _ON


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
        try:
            self.purge()
        except Exception as exc:  # noqa: BLE001 - a locked file at start delays the purge, it does not turn the ledger off
            self.failed("purge", exc)

    def purge(self, now: Optional[float] = None) -> int:
        """Delete the rows older than `days`; at most once an hour, and at start."""
        now = time.time() if now is None else now
        if self.days <= 0 or now - self._purged < 3600:   # 0 or less: nothing is deleted (documented)
            return 0
        self._purged = now                              # an hour to the next try, also when this one fails
        with self._lock:
            gone = self._db.execute("DELETE FROM turns WHERE ts < ?", (now - self.days * 86400,)).rowcount
        if gone:
            log.info("ledger: %d rows older than %g days deleted", gone, self.days)
        return gone

    def write(self, conversation: str, tool: str, product: Optional[str], request: str, payload: Any,
              now: Optional[float] = None) -> None:
        chips = payload.get("next") if isinstance(payload, dict) and isinstance(payload.get("next"), list) else []
        row = (conversation, time.time() if now is None else now, tool, product,
               masked(request[:2000]), reference(payload),
               json.dumps([str(c)[:200] for c in chips[:6]], ensure_ascii=False))
        with self._lock:
            self._db.execute("INSERT INTO turns (conversation, ts, tool, product, request, ref, chips) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)", row)
        try:
            self.purge(row[1])
        except Exception as exc:  # noqa: BLE001 - the row is written; the old rows wait for the next hour
            self.failed("purge", exc)

    def last(self, conversation: str) -> Optional[Dict[str, Any]]:
        rows = self.recent(conversation, 1)
        return rows[0] if rows else None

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
