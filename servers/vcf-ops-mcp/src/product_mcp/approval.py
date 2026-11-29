"""Out-of-band human approval for mutating calls.

`confirm=true` is a flag the MODEL fills in. It records that the model meant
to write, and it stops a one-shot accident, but it is not authorization: a
model that decides not to wait for the user can simply set it and call again.
Everything that arrives through the MCP channel is, ultimately, the model.

So the gate has to live somewhere the model cannot reach. This broker parks
the tool call and waits for a file that only root can create, on the server
itself. The operator sees the request in the service log, decides, and runs

    product-mcp-approve <id>          # or --deny <id>

Nothing the model can say produces that file.
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from dataclasses import dataclass
from typing import Optional, Set

log = logging.getLogger("product_mcp.approval")

APPROVED = "approved"
DENIED = "denied"
TIMEOUT = "timeout"
UNAVAILABLE = "unavailable"


@dataclass
class Decision:
    """The outcome of one approval request.

    `outcome` is one of APPROVED, DENIED, TIMEOUT or UNAVAILABLE;
    `request_id` is the id printed in the log banner (a bare "-" when no
    request was ever opened); `waited` is how many seconds the tool call was
    parked; `detail` carries the reason behind an UNAVAILABLE outcome.
    """

    outcome: str
    request_id: str
    waited: float = 0.0
    detail: str = ""

    @property
    def ok(self) -> bool:
        """True only when a person actually approved the call."""
        return self.outcome == APPROVED


class ApprovalBroker:
    """Wait for a root-created marker file, or give up."""

    def __init__(self, directory: str, timeout: float = 60.0,
                 poll_interval: float = 0.5) -> None:
        """Configure where marker files are looked for, and for how long.

        Args:
            directory: Root-owned directory the operator's marker files
                appear in. This process only ever reads it.
            timeout: Seconds to wait for a decision before giving up;
                floored at 0.05.
            poll_interval: Seconds between checks of the directory; floored
                at 0.05.
        """
        self.directory = directory
        # A floor, not a policy: a zero timeout would make the gate
        # meaningless. Sensible production values are tens of seconds.
        self.timeout = max(0.05, float(timeout))
        self.poll_interval = max(0.05, float(poll_interval))
        # An id is honoured once. Without this, a marker file left behind by a
        # previous approval could wave through a later request -- and the
        # service account cannot delete files from a root-owned directory.
        self._consumed: Set[str] = set()

    # -- helpers -------------------------------------------------------------

    def _path(self, request_id: str, suffix: str = "") -> str:
        """Build the marker-file path for one request.

        Args:
            request_id: The id printed in the approval banner.
            suffix: "" for the approve marker, ".deny" for the deny marker.

        Returns:
            The path the operator's command would create.
        """
        return os.path.join(self.directory, request_id + suffix)

    def available(self) -> Optional[str]:
        """Return why approvals cannot work, or None when they can.

        Returns:
            A human-readable reason when the approval directory is missing
            or unreadable, otherwise None.
        """
        if not os.path.isdir(self.directory):
            return f"approval directory {self.directory} does not exist"
        if not os.access(self.directory, os.R_OK | os.X_OK):
            return f"approval directory {self.directory} is not readable"
        return None

    @staticmethod
    def new_id() -> str:
        """Mint a fresh request id: eight random hex characters.

        Returns:
            The id used both in the log banner and as the marker filename.
        """
        # Unguessable, so an approval cannot be planted before the request.
        return secrets.token_hex(4)

    # -- the gate ------------------------------------------------------------

    async def wait_for(self, summary: str, detail: str = "") -> Decision:
        """Park the call until an operator decides, or the timeout expires.

        Logs an APPROVAL REQUIRED banner carrying the request id and the
        exact command to run, then polls the approval directory for a
        marker. Fails CLOSED: a missing or unreadable directory returns
        UNAVAILABLE rather than letting the call through. Each id is
        honoured once, so a leftover marker cannot approve a later request.

        Args:
            summary: One line naming what is about to change; this is what
                the operator reads before deciding.
            detail: Optional second line of context, dropped from the banner
                when empty or identical to `summary`.

        Returns:
            A Decision whose outcome is APPROVED, DENIED, TIMEOUT or
            UNAVAILABLE. Only APPROVED means the call may proceed.
        """
        problem = self.available()
        if problem:
            # Fail CLOSED. An approval gate that opens when it is broken is
            # worse than no gate, because everyone believes it is there.
            log.error("approval required but unavailable: %s", problem)
            return Decision(UNAVAILABLE, "-", 0.0, problem)

        request_id = self.new_id()
        banner = "=" * 68
        extra = f"\n  {detail}" if detail and detail != summary else ""
        log.warning("\n%s\nAPPROVAL REQUIRED  id=%s\n  %s%s\n"
                    "  approve:  product-mcp-approve %s\n"
                    "  deny:     product-mcp-approve --deny %s\n"
                    "  expires in %.0fs -- no decision means no change\n%s",
                    banner, request_id, summary, extra,
                    request_id, request_id, self.timeout, banner)

        started = time.monotonic()
        deadline = started + self.timeout
        while time.monotonic() < deadline:
            if request_id not in self._consumed:
                if os.path.exists(self._path(request_id, ".deny")):
                    self._consumed.add(request_id)
                    waited = time.monotonic() - started
                    log.warning("approval %s DENIED after %.1fs",
                                request_id, waited)
                    return Decision(DENIED, request_id, waited)
                if os.path.exists(self._path(request_id)):
                    self._consumed.add(request_id)
                    waited = time.monotonic() - started
                    log.warning("approval %s GRANTED after %.1fs",
                                request_id, waited)
                    return Decision(APPROVED, request_id, waited)
            await asyncio.sleep(self.poll_interval)

        waited = time.monotonic() - started
        self._consumed.add(request_id)
        log.warning("approval %s TIMED OUT after %.1fs", request_id, waited)
        return Decision(TIMEOUT, request_id, waited)
