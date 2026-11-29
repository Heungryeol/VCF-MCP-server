"""vSAN maintenance-mode pre-check for vcenter_query.

Self-contained (its own pyVmomi session to the vSAN endpoint), so the rest
of vcenter_mcp only calls asks_for_precheck() and VsanPrecheck.precheck().
Added 2026-10-15 by the admin, moved from the separate vsan-mcp module; the
vCenter owner reviews it like any other change to this package.
"""
from .precheck import VSAN_NO_PAGING, VsanPrecheck, asks_for_precheck

__all__ = ["VSAN_NO_PAGING", "VsanPrecheck", "asks_for_precheck"]
