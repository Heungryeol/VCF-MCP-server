"""This checkout's sources first, for the gateway tests and the servers they start (#659 G-33, #677 review).

With brcm-mcp installed editable from another checkout (the admin's machine has main's), a worktree's gateway tests
imported that checkout's gateway and products -- and so did the `brcm_mcp.server` / `brcm_mcp.check` processes they
start, whose environment had no PYTHONPATH. Every test module imports this first.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
PATHS = [os.path.join(ROOT, "gateway", "src")] + [os.path.join(ROOT, "servers", s, "src") for s in
                                                  ("vcenter-mcp", "nsx-mcp", "vcf-ops-mcp", "vcf-logs-mcp", "avi-mcp", "ni-mcp",
                                                   # vdefend was left to the editable install, which on the admin's box
                                                   # pointed at a removed worktree: test_tool_contract failed 4 on main
                                                   # there while CI was green (#923 review P3-3).
                                                   "vdefend-mcp")]


def use_this_checkout() -> None:
    for p in reversed(PATHS):
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)


def child_env(env: dict) -> dict:
    """`env` with this checkout's sources on PYTHONPATH, ahead of anything already there."""
    out = dict(env)
    out["PYTHONPATH"] = os.pathsep.join(PATHS + ([out["PYTHONPATH"]] if out.get("PYTHONPATH") else []))
    return out


use_this_checkout()
