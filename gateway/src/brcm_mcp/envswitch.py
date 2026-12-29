"""One reading of the gateway's on-by-default feature switches (BRCM_CHARTS, BRCM_INFRA, ...).

The same line stood in some thirty places, each spelled a little differently, so a change of what counts as "off" had
to find them all. A leaf: it imports nothing of this package, so any module can use it without a cycle. Read at every
call, never kept -- a switch may change after import (the env file is loaded by main(), tests patch the environment).

Not for the switches that are off until set (BRCM_LEDGER, BRCM_INFRA_TYPO_ASK, ...): there an unknown word is off, here
it is on, and one function with a default would hide that.
"""
from __future__ import annotations

import os

_OFF = ("off", "0", "false", "no")


def on(name: str) -> bool:
    """True unless `name` is set to off/0/false/no (any case, spaces around it). Unset, empty and any other word are on."""
    return os.getenv(name, "").strip().lower() not in _OFF
