"""The knowledge base on disk: a DiskStore with MemoryStore's methods, kept in one SQLite file (#48 R2).

kb.py keeps one engine -- ranking, answers, paging, chips -- and reads its sections and inverted index through a
store (#48 R1). MemoryStore holds them in this process; DiskStore reads them from a file written once from a loaded
knowledge base, so a large corpus (KB-VCF9.x, 43,188 documents, R3) does not have to fit in the service's memory.
Measured on the vCenter bundles (23,306 sections, 2,146,677 postings, #48 R2 report 11-13): the process at 73 MB
against 683 MB, `search` p50 5.5 ms against 4.2 ms, and every answer of 1,558 document sentences byte for byte the
same. The file is 100.7 MB written from a fresh build and 72.6 MB written from a start that restored the JSON cache,
which then carried no Section.tokens (the admin's 72.5 MB on #588; the module note said 71 MB, the PR body about
100 MB -- both were right for one of the two starts; #48's cache fix gives the tokens back).

The file:

    meta(key, value)                   format, fingerprint, count, side (the small KnowledgeBase fields as JSON)
    sections(pos, kb_id, title, heading, text, source, english, tokens)
    docs(seq, kb_id, positions)        positions: int32 array, in section order; seq keeps the load order
    postings(term, df, positions, weights) WITHOUT ROWID
                                       one row per term: int32 positions and float64 weights (float32 changed
                                       1,445 of the 1,558 answers' scores; the measurement is on #48)
    page_marks(marker, pos)            "(p.N)" at the end of a heading, for page_ref_in

It is written to a temporary name (one per writer) and renamed over the old one, so a server reading the old file keeps answering
while a new one is built. A file of another format or fingerprint, a missing or unreadable one, is not used
(open_current returns None) and the caller builds in memory as before.

The file is checked before it is used (#588-1, admin QA): beside it, `<file>.sha256` holds the SHA-256 of its bytes,
written after the file is flushed to disk (fsync) and renamed. A file whose bytes do not match -- 2,000 bytes
overwritten in the middle answered every document question with `IndexError` on every start, because the meta
table and the fingerprint were intact -- or that has no checksum beside it, is not opened: the start builds in
memory and writes both again. Hashing 72 MB takes a fraction of a second; the file is opened read-only, so its bytes
do not change while it is used.

One connection serves the process and every read takes a lock: the server calls the knowledge base from one event
loop, but four threads on one DiskStore failed with "bad parameter or other API misuse" (admin QA on #588).

CLI:

    python -m vcenter_mcp.kb_store build <kb folder> <index file>   # load the folder as the server does, write
    python -m vcenter_mcp.kb_store stat <index file>
"""
from __future__ import annotations

import array
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .kb import Section

log = logging.getLogger(__name__)

# 2: a store written from a start that restored the rounded version-3 JSON cache carried those rounded weights (#48);
# such a file is not opened again, the next start writes it from the exact index.
# 3: read_titles (#764 K-33, review R804-4). A store written by the build before it carries none, and the two rules that
# read the Markdown titles would answer from them on the start that builds and without them on every restart after it.
FORMAT = "3"
# The KnowledgeBase fields a disk store carries besides the sections and the index: what a loaded knowledge base
# holds after _build (checked against vars() of one, 11-13), and the advisory flag holds_advisories would otherwise
# compute with a scan of every section.
SIDE_FIELDS = ("documents", "archives", "skipped", "pre_translated", "condensed", "bytes_read", "_korean",
               "_advisory_docs", "read_titles")
_SETS = ("pre_translated", "condensed")
_TOKEN_SEP = "\x1f"
_PAGE_MARK = re.compile(r"\(p\.\d+\)$")


def write(kb: Any, path: str, fingerprint: str) -> Dict[str, Any]:
    """Write a loaded knowledge base's store to `path` (temporary file, then rename).

    Returns:
        {"seconds", "bytes", "sections", "terms"}.
    """
    started = time.time()
    store = kb.store
    _clear_stale(path)
    # One temporary name per writer: two processes building the same folder (a restart beside the CLI, the test
    # suite in parallel) must not remove each other's file (#53 QA 10-22, 6).
    tmp = f"{path}.tmp-{os.getpid()}"
    db = sqlite3.connect(tmp)
    try:
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.executescript("""
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE sections(pos INTEGER PRIMARY KEY, kb_id TEXT, title TEXT, heading TEXT, text TEXT, source TEXT,
                      english TEXT, tokens TEXT);
CREATE TABLE docs(seq INTEGER PRIMARY KEY, kb_id TEXT UNIQUE, positions BLOB);
CREATE TABLE postings(term TEXT PRIMARY KEY, df INTEGER, positions BLOB, weights BLOB) WITHOUT ROWID;
CREATE TABLE page_marks(marker TEXT, pos INTEGER);
""")
        sections = store.all_sections()
        db.executemany("INSERT INTO sections VALUES (?,?,?,?,?,?,?,?)",
                       ((i, s.kb_id, s.title, s.heading, s.text, s.source, s.english, _TOKEN_SEP.join(s.tokens))
                        for i, s in enumerate(sections)))
        db.executemany("INSERT INTO docs(kb_id, positions) VALUES (?,?)",
                       ((doc, array.array("i", store.positions(doc)).tobytes()) for doc in store.doc_ids()))
        db.executemany("INSERT INTO postings VALUES (?,?,?,?)",
                       ((term, len(row), array.array("i", row.keys()).tobytes(),
                         array.array("d", row.values()).tobytes())
                        for term, row in store.postings_map.items()))
        db.executemany("INSERT INTO page_marks VALUES (?,?)",
                       ((m.group(0), i) for i, s in enumerate(sections) for m in [_PAGE_MARK.search(s.heading or "")]
                        if m))
        db.execute("CREATE INDEX page_marks_marker ON page_marks(marker)")
        side = {}
        for name in SIDE_FIELDS:
            value = getattr(kb, name, None)
            side[name] = sorted(value) if isinstance(value, set) else value
        db.executemany("INSERT INTO meta VALUES (?,?)",
                       [("format", FORMAT), ("fingerprint", fingerprint), ("count", str(len(sections))),
                        ("side", json.dumps(side, ensure_ascii=False))])
        db.commit()
    except BaseException:
        db.close()
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    db.close()
    # On disk before the rename, and the checksum after it: a power cut in between leaves a file without its
    # checksum, which is not opened (the next start writes both again).
    try:
        digest = _fsync_and_hash(tmp)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    try:
        os.remove(_checksum_path(path))
    except OSError:
        pass
    os.replace(tmp, path)
    sha_tmp = f"{_checksum_path(path)}.tmp-{os.getpid()}"
    with open(sha_tmp, "w", encoding="ascii") as handle:
        handle.write(digest + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(sha_tmp, _checksum_path(path))
    return {"seconds": round(time.time() - started, 2), "bytes": os.path.getsize(path),
            "sections": len(sections), "terms": len(store.postings_map)}


def _checksum_path(path: str) -> str:
    return f"{path}.sha256"


def _fsync_and_hash(path: str) -> str:
    """Flush the file to disk and return the SHA-256 of its bytes."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        os.fsync(handle.fileno())
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _hash(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def intact(path: str) -> bool:
    """Do the file's bytes match the checksum written beside it? No checksum is no match (#588-1)."""
    try:
        with open(_checksum_path(path), encoding="ascii") as handle:
            expected = handle.read().strip()
        return bool(expected) and _hash(path) == expected
    except (OSError, ValueError):
        # A checksum file that is not ASCII (one byte above 0x7f, #609 QA 609-1) is no match either: the start
        # rebuilds, where the UnicodeDecodeError turned the knowledge base off on every start.
        return False


def _clear_stale(path: str, age: float = 3600.0) -> None:
    """Remove temporary files a crashed writer left beside `path` (older than `age` seconds)."""
    folder, base = os.path.split(os.path.abspath(path))
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name.startswith((f"{base}.tmp-", f"{base}.sha256.tmp-")):
            full = os.path.join(folder, name)
            try:
                if time.time() - os.path.getmtime(full) > age:
                    os.remove(full)
            except OSError:
                pass


def open_current(path: str, fingerprint: str) -> Optional["DiskStore"]:
    """The disk store at `path` when it was written from these files by this format; None otherwise."""
    if not path or not os.path.isfile(path):
        return None
    if not intact(path):
        log.warning("knowledge base: disk store %s does not match its checksum (or has none); rebuilding", path)
        return None
    try:
        store = DiskStore(path)
    except (sqlite3.Error, KeyError, ValueError, OSError) as exc:
        log.warning("knowledge base: disk store %s not used (%s)", path, exc)
        return None
    if store.format != FORMAT or store.fingerprint != fingerprint:
        log.info("knowledge base: disk store %s is from other files or another format; rebuilding", path)
        store.close()
        return None
    return store


def apply_side(kb: Any, store: "DiskStore") -> None:
    """Set the small KnowledgeBase fields the store carries."""
    for name, value in store.side.items():
        setattr(kb, name, set(value or []) if name in _SETS else value)


class _Sections(Sequence):
    """`sections` of a disk store, read-only: what KnowledgeBase.sections gives the build path's checks, the scripts
    and the tests that read it."""

    def __init__(self, store: "DiskStore") -> None:
        self._store = store

    def __len__(self) -> int:
        return self._store.count()

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self._store.section(i) for i in range(*index.indices(len(self)))]
        return self._store.section(index)


class _Postings(Mapping):
    """`postings_map` of a disk store, read-only (term -> {position: weight})."""

    def __init__(self, store: "DiskStore") -> None:
        self._store = store

    def __getitem__(self, term: str) -> Dict[int, float]:
        found = self._store.postings(term)
        if not found:
            raise KeyError(term)
        return found

    def __iter__(self):
        return (term for (term,) in self._store._rows("SELECT term FROM postings"))

    def __len__(self) -> int:
        return int(self._store._row("SELECT count(*) FROM postings")[0])


class DiskStore:
    """MemoryStore's methods over the SQLite file (see the module note). Read-only; sections are kept in an LRU.

    `sections`, `by_id` and `postings_map` are read-only views for the KnowledgeBase properties of the same names."""

    def __init__(self, path: str, cache: int = 4096) -> None:
        self.path = path
        self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        # check_same_thread=False lets another thread reach the connection; the lock keeps it to one at a time.
        self._lock = threading.Lock()
        meta = dict(self._rows("SELECT key, value FROM meta"))
        self.format = meta.get("format", "")
        self.fingerprint = meta.get("fingerprint", "")
        self._count = int(meta["count"])
        self.side: Dict[str, Any] = json.loads(meta.get("side") or "{}")
        self._cache: "OrderedDict[int, Section]" = OrderedDict()
        self._cache_size = max(16, int(cache))
        self._docs: Optional[Dict[str, List[int]]] = None
        # One view each, so instances sharing this store (kb._SHARED) see the same objects, as with a MemoryStore.
        self._sections_view = _Sections(self)
        self._postings_view = _Postings(self)

    def close(self) -> None:
        self.db.close()

    def _rows(self, sql: str, params: Tuple = ()) -> List[Tuple]:
        """Every row of a read, under the lock."""
        with self._lock:
            return self.db.execute(sql, params).fetchall()

    def _row(self, sql: str, params: Tuple = ()) -> Optional[Tuple]:
        with self._lock:
            return self.db.execute(sql, params).fetchone()

    @property
    def sections(self) -> Sequence:
        return self._sections_view

    @property
    def by_id(self) -> Dict[str, List[int]]:
        return self._documents()

    @property
    def postings_map(self) -> Mapping:
        return self._postings_view

    # ------------------------------------------------------------ sections
    def count(self) -> int:
        return self._count

    def section(self, position: int) -> Section:
        if position < 0:
            position += self._count
        hit = self._cache.get(position)
        if hit is not None:
            self._cache.move_to_end(position)
            return hit
        row = self._row("SELECT kb_id, title, heading, text, source, english, tokens FROM sections WHERE pos=?",
                        (position,))
        if row is None:
            raise IndexError(position)
        section = Section(kb_id=row[0], title=row[1], heading=row[2], text=row[3], source=row[4],
                          tokens=row[6].split(_TOKEN_SEP) if row[6] else [], english=row[5])
        self._cache[position] = section
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return section

    def all_sections(self) -> List[Section]:
        """Every section (a full read: the read path no longer calls it; scripts and the writer may)."""
        return [self.section(p) for p in range(self._count)]

    def position_of(self, section: Section) -> int:
        for position in self.positions(section.kb_id):
            if self.section(position) == section:
                return position
        raise ValueError(section)

    def headings_ending(self, suffix: str) -> List[Tuple[int, Section]]:
        """(position, section) of the sections whose heading ends with this page mark, in order."""
        if _PAGE_MARK.fullmatch(suffix or ""):
            rows = self._rows("SELECT pos FROM page_marks WHERE marker=? ORDER BY pos", (suffix,))
            return [(p, self.section(p)) for (p,) in rows]
        return [(p, s) for p, s in enumerate(self.all_sections()) if s.heading.endswith(suffix)]

    def any_text_contains(self, needle: str) -> bool:
        """Whether any section's text or English original holds `needle` (already lower-case)."""
        if needle.isascii():
            # SQLite's lower() folds ASCII only; the candidate rows are checked again with Python's.
            # Row by row under the lock, stopping at the first real match: fetching every candidate row first made
            # a word that is everywhere ("nsx") take 0.20 s where the first row already answered (#609 QA 609-2).
            with self._lock:
                cursor = self.db.execute("SELECT text, english FROM sections WHERE instr(lower(text), ?) > 0 "
                                         "OR instr(lower(english), ?) > 0", (needle, needle))
                try:
                    return any(needle in (t or "").lower() or needle in (e or "").lower() for t, e in cursor)
                finally:
                    cursor.close()
        return any(needle in s.text.lower() or needle in s.english.lower() for s in self.all_sections())

    # ----------------------------------------------------------- documents
    def _documents(self) -> Dict[str, List[int]]:
        if self._docs is None:
            self._docs = {doc: array.array("i", blob).tolist()
                          for doc, blob in self._rows("SELECT kb_id, positions FROM docs ORDER BY seq")}
        return self._docs

    def positions(self, doc_id: str) -> List[int]:
        return self._documents().get(doc_id) or []

    def has(self, doc_id: str) -> bool:
        return doc_id in self._documents()

    def doc_ids(self) -> Iterable[str]:
        return self._documents().keys()

    # ------------------------------------------------------------ postings
    def postings(self, term: str) -> Dict[int, float]:
        row = self._row("SELECT positions, weights FROM postings WHERE term=?", (term,))
        if not row:
            return {}
        return dict(zip(array.array("i", row[0]).tolist(), array.array("d", row[1]).tolist()))

    def df(self, term: str) -> int:
        row = self._row("SELECT df FROM postings WHERE term=?", (term,))
        return int(row[0]) if row else 0


def main(argv: List[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(argv) == 3 and argv[0] == "build":
        from .kb import KnowledgeBase
        kb = KnowledgeBase(argv[1]).load()
        if not kb.available():
            print(f"nothing loaded from {argv[1]} ({kb.error or 'empty'})")
            return 1
        kb._advisory_docs = kb.holds_advisories()
        print(json.dumps(write(kb, argv[2], kb._fingerprint()), ensure_ascii=False))
        return 0
    if len(argv) == 2 and argv[0] == "stat":
        store = DiskStore(argv[1])
        print(json.dumps({"format": store.format, "sections": store.count(), "documents": len(store._documents()),
                          "bytes": os.path.getsize(argv[1]), "intact": intact(argv[1])}, ensure_ascii=False))
        return 0
    print(__doc__.split("CLI:", 1)[1].strip())
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
