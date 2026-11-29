"""Whether a colour sentence's object is an ESXi host, asked of Operations (#659 G-04, admin decision 2026-11-19).

"esx11.rainbow.lab 이 왜 RED 상태야?" goes to the merged cause analysis (incident.py: vCenter's connection state,
Operations' alerts and the host's logs -- the colour of a host whose vpxa stopped is explained by the first one).
The rule read "host" off the name's shape (`esx<digit>…`), so "ks-esx01.rainbow.lab 왜 빨간색이야?" and "호스트 ks-host-07 이
왜 빨간색이야?" got Operations' alert table alone. Customers name hosts their own way, and the admin's decision is to
compare the name with Operations' objects instead: the gateway asks ops_query under KIND_MARK (product_mcp.tools, a
read-only answer that leaves Operations' paging memory alone) and sends the sentence to the merged analysis when the
name is a HostSystem and nothing else.

Only for the sentences the health-colour route already takes (handover.asks_health_colour) whose name is not
esx-shaped (those reach the analysis earlier, as before). A failed or slow check keeps Operations' colour answer,
which is what main gave. BRCM_COLOUR_KIND=off turns it off; BRCM_COLOUR_KIND_TIMEOUT (seconds, default 5) bounds it.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

# A copy of product_mcp.tools.KIND_MARK; gateway/tests/test_colour_kind.py checks the two are the same.
KIND_MARK = "[object-kind-only]"
HOST = "HostSystem"


def enabled() -> bool:
    return os.getenv("BRCM_COLOUR_KIND", "on").strip().lower() not in ("0", "off", "false", "no")


def timeout() -> float:
    try:
        return min(30.0, max(1.0, float(os.getenv("BRCM_COLOUR_KIND_TIMEOUT", "5"))))
    except ValueError:
        return 5.0


def request_for(name: str) -> str:
    return f"{KIND_MARK} {name}"


def is_host(payload: Optional[Dict[str, Any]]) -> bool:
    """True only for a read that found that name as a host and as nothing else: two objects of one name (a host and a
    VM) stay with Operations' answer, which shows both."""
    return bool(payload and payload.get("ok") and payload.get("kinds") == [HOST])
