"""The first label of a name, what is compared when a host registered by its FQDN is asked for by its short name.

What stands before the first dot of an address is no name: asked for 10.10.10.8, every host of 10.x was taken, and the 10 of
"최근 10일" named them too (2026-12-24). An address is its own label. Operations has the same (product_mcp/objname.py): a product
server imports no other product.
"""
from __future__ import annotations

import re
from typing import Any

_ADDRESS = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)")


def first_label(name: Any) -> str:
    text = str(name or "").strip().lower()
    return text if _ADDRESS.match(text) else text.split(".")[0]
