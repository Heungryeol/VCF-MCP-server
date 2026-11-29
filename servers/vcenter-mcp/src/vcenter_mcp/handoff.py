"""Which server answered last -- shared between the MCP servers on one VM.

Two servers sit on one agent. "나머지 보여줘" has to reach the one that
answered the previous question, and the model does not always know which
that was (with no chat history it does not know there WAS a previous
question). Each server notes its answers in a file under a directory both
can read (MCP_HANDOFF_DIR); on "나머지 보여줘" a server that was not the
last to answer hands the sentence to the one that was, instead of
continuing a stale list of its own.

Off when MCP_HANDOFF_DIR is unset. Each server writes only its own file
(`last-<name>.json`), so the directory needs no shared group: 1777 is
enough, and a server never overwrites the other's note.
"""
import json
import logging
import os
import time
from typing import Optional

log = logging.getLogger(__name__)


class Handoff:
    def __init__(self, directory: str, me: str, tool: str) -> None:
        self.directory = (directory or "").strip()
        self.me = me
        self.tool = tool
        self.last_at = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.directory)

    def _path(self, name: str) -> str:
        return os.path.join(self.directory, f"last-{name}.json")

    def note_answer(self) -> None:
        """This server just answered a question (not a hand-off)."""
        self.last_at = time.time()
        if not self.enabled:
            return
        try:
            tmp = self._path(self.me) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"tool": self.tool, "at": self.last_at}, f)
            # The units run with UMask=0077, so the note came out 0600 and
            # the other server (another user) could not read it: every
            # hand-off silently failed (2026-10-07). World-readable on
            # purpose -- it holds a tool name and a timestamp.
            os.chmod(tmp, 0o644)
            os.replace(tmp, self._path(self.me))
        except OSError as exc:
            log.warning("handoff: cannot write %s: %s", self._path(self.me), exc)

    def note_kb_miss(self, number: str) -> None:
        """This server was asked for KB `number` and does not hold it.

        Written before handing the sentence to the other server, so that
        when the other server does not hold it either it answers "not
        found" instead of handing it straight back (2026-10-12: "KB 456648"
        went to vcenter_query, which does not hold NSX articles).
        """
        if not self.enabled:
            return
        try:
            tmp = os.path.join(self.directory, f"kbmiss-{self.me}.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"tool": self.tool, "kb": str(number), "at": time.time()}, f)
            os.chmod(tmp, 0o644)
            os.replace(tmp, os.path.join(self.directory, f"kbmiss-{self.me}.json"))
        except OSError as exc:
            log.warning("handoff: cannot write kbmiss note: %s", exc)

    def other_missed(self, number: str, within: float = 180.0) -> bool:
        """Did the other server just hand KB `number` over because it lacks it?"""
        if not self.enabled:
            return False
        try:
            names = os.listdir(self.directory)
        except OSError:
            return False
        now = time.time()
        for name in names:
            if not name.startswith("kbmiss-") or not name.endswith(".json") or name == f"kbmiss-{self.me}.json":
                continue
            try:
                with open(os.path.join(self.directory, name), encoding="utf-8") as f:
                    data = json.load(f)
                if str(data.get("kb")) == str(number) and now - float(data.get("at", 0)) < within:
                    return True
            except (OSError, ValueError):
                continue
        return False

    def other_answered_later(self) -> Optional[str]:
        """The other server's tool name when it answered after this one."""
        if not self.enabled:
            return None
        try:
            names = os.listdir(self.directory)
        except OSError as exc:
            log.warning("handoff: cannot list %s: %s", self.directory, exc)
            return None
        best_tool, best_at = None, self.last_at
        for name in names:
            if not name.startswith("last-") or not name.endswith(".json") or name == f"last-{self.me}.json":
                continue
            try:
                with open(os.path.join(self.directory, name), encoding="utf-8") as f:
                    data = json.load(f)
                at = float(data.get("at", 0))
                if at > best_at:
                    best_tool, best_at = str(data.get("tool", "")), at
            except (OSError, ValueError) as exc:
                log.warning("handoff: cannot read %s: %s", name, exc)
                continue
        return best_tool or None
