"""Read the brcm-mcp env file the way systemd does, for logs-probe.

A copy of brcm_mcp.server.parse_env_value: logs_mcp must not import the
gateway (servers/ stay independent of it), and quote stripping alone read a
password the installer wrote as "it's \\$x" differently from the service,
so only logs-probe failed to sign in. gateway/tests/test_gateway.py
checks that the two copies agree.
"""
from __future__ import annotations

import os


def parse_env_value(raw: str) -> str:
    """Decode one EnvironmentFile value the way systemd 253 does.

    The installer writes passwords quoted (lib.sh quote_env) so that spaces,
    '#', '$' and quotes survive. Stripping the quotes is not enough: a value
    like "it's \\$x" must come back as it's $x, or a check run by hand logs
    in with a different password than the service uses.
      'single'   everything literal up to the closing quote
      "double"   backslash keeps a following " \\ ` $ ; before any other
                 character both are kept
      unquoted   backslash keeps the next character; whitespace trimmed
    """
    value = raw.strip()
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "'":
            end = value.find("'", i + 1)
            if end < 0:
                end = len(value)
            out.append(value[i + 1:end])
            i = end + 1
        elif ch == '"':
            i += 1
            while i < len(value) and value[i] != '"':
                if value[i] == "\\" and i + 1 < len(value):
                    nxt = value[i + 1]
                    out.append(nxt if nxt in '"\\`$' else "\\" + nxt)
                    i += 2
                else:
                    out.append(value[i])
                    i += 1
            i += 1
        elif ch == "\\" and i + 1 < len(value):
            out.append(value[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def load(path: str) -> None:
    """Set each KEY=value of the file in os.environ unless already set."""
    if not path or not os.path.exists(path):
        return
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if line and not line.startswith(("#", ";")) and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), parse_env_value(v))
