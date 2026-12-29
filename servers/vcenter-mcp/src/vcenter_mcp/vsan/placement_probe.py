"""brcm-setup vsan-placement: where one VM's vSAN objects sit, as vCenter reports it.

Read only. Asks the vSAN management API (VsanObjectSystem.QueryPhysicalPlacements, the call behind the
vSphere Client's "Physical disk placement" view) for one VM and prints each object's component tree:
the tree's own type names, the host of every component, its state and its fault domain. On an ESA
cluster this is where the performance leg and the capacity leg of an object would show; this probe
prints what the API says and names nothing itself, so the lab's answer decides what a query can claim.

    python -m vcenter_mcp.vsan.placement_probe [--vm NAME] [--raw] [--env-file /etc/brcm-mcp/brcm-mcp.env]

Without --vm it lists the VMs on each vSAN cluster and stops.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any, List

from ..config import Config
from . import envfile
from .precheck import Settings
from .vc import VsanVc, vim

RAW_LIMIT = 8000
LIST_LIMIT = 40


def _line(depth: int, text: str) -> str:
    return "      " + "  " * depth + text


def _tree(node: Any, depth: int, out: List[str]) -> None:
    """One component-tree node: its type, then the basic info when it has one, then its children."""
    info = getattr(node, "basicInfo", None)
    head = f"[{getattr(node, 'type', '?')}]"
    if info is not None:
        disks = []
        for label, disk in (("cache", getattr(info, "cacheDiskInfo", None)),
                            ("capacity", getattr(info, "capacityDiskInfo", None))):
            if disk is not None:
                # vim.vsan.DiskInfo carries diskName / diskUuid (pyVmomi 9.1.1); name / uuid kept for other shapes
                # (admin QA #884 P2: the cell was always "?").
                disks.append(f"{label} disk {getattr(disk, 'diskName', None) or getattr(disk, 'name', None) or getattr(disk, 'diskUuid', None) or getattr(disk, 'uuid', '?')}")
        # pyVmomi reads an unset field as None, not a missing attribute: "or '?'" keeps None off the line.
        head += (f" host {getattr(info, 'hostName', None) or '?'} · state {getattr(info, 'componentState', None) or '?'}"
                 f" · fault domain {getattr(info, 'faultDomainName', None) or getattr(info, 'faultDomainUuid', None) or '?'}"
                 + (" · " + ", ".join(disks) if disks else ""))
    out.append(_line(depth, head))
    for child in getattr(node, "children", None) or []:
        _tree(child, depth + 1, out)


def _blocking(vc: VsanVc, si, vm_name: str, raw: bool) -> List[str]:
    out: List[str] = []
    clusters = [c for c in vc._all(si, vim.ClusterComputeResource)
                if getattr(getattr(c.configurationEx, "vsanConfigInfo", None), "enabled", False)]
    if not vm_name:
        for c in clusters:
            names = sorted({v.name for h in c.host for v in h.vm})
            out.append(f"cluster {c.name}: {len(names)} VMs")
            out.extend(_line(0, n) for n in names[:LIST_LIMIT])
            if len(names) > LIST_LIMIT:
                out.append(_line(0, f"... {len(names) - LIST_LIMIT} more"))
        return out or ["no vSAN cluster"]
    vms = [v for v in vc._all(si, vim.VirtualMachine) if v.name == vm_name]
    if not vms:
        raise LookupError(f"no VM named {vm_name!r}")
    if len(vms) > 1:
        out.append(f"note: {len(vms)} VMs are named {vm_name!r}; reading the first ({vms[0]._moId})")
    vm = vms[0]
    cluster = getattr(getattr(getattr(vm, "runtime", None), "host", None), "parent", None)
    out.append(f"VM {vm.name} on cluster {getattr(cluster, 'name', '?')}")
    objsys = vc._mos(si)["vsan-cluster-object-system"]
    spec = vim.cluster.VsanQueryPhysicalPlacementSpecs(vms=[vm])
    # pyVmomi binds the Python name and the WSDL name (VsanQueryPhysicalPlacements) to the same call, so one call is
    # enough; a second try only repeated the same failure (admin QA #884 P3-1).
    method = "QueryPhysicalPlacements"
    try:
        result = getattr(objsys, method)(cluster, spec)
    except Exception as exc:                # noqa: BLE001 - the probe reports, and the exit code says it failed
        # Keep what was found before the call (cluster, moref note): without it a failure on 159 says nothing about
        # which VM was asked (#884 QA round 2 P3-b).
        raise RuntimeError("\n".join(out + [f"{method}: {type(exc).__name__}: "
                                             f"{getattr(exc, 'msg', None) or str(exc)[:200]}"])) from exc
    out.append(f"method {method}, {len(result or [])} placement(s)")
    for placement in result or []:
        for d in getattr(placement, "details", None) or []:
            out.append(f"  object {getattr(d, 'name', '?')} · type {getattr(d, 'type', '?')} · uuid {getattr(d, 'uuid', '?')}"
                       f" · policy {getattr(d, 'spbmProfileName', '?')} · health {getattr(d, 'healthState', '?')}")
            for comp in getattr(d, "components", None) or []:
                _tree(comp, 0, out)
    if raw:
        text = repr(result)
        # Say how much was cut: one ESA RAID-5 VM does not fit the first object in 8,000 characters (P3-3).
        out.append(f"raw ({min(len(text), RAW_LIMIT)} of {len(text)} chars):")
        out.append(text[:RAW_LIMIT])
    return out


async def _run(vm_name: str, raw: bool) -> int:
    settings = Settings.from_vcenter(Config.from_env())
    vc = VsanVc(settings)
    print(f"==> vCenter {settings.vc_host} (vSAN API /vsanHealth), VSAN_TIMEOUT {settings.timeout:g}s")
    try:
        si = await vc._session()
        for line in await asyncio.to_thread(_blocking, vc, si, vm_name, raw):
            print(line)
        return 0
    except Exception as exc:                # noqa: BLE001 - the probe reports
        print(f"    FAILED: {type(exc).__name__}: {exc}")
        return 1
    finally:
        await vc.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vsan-placement", description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default="/etc/brcm-mcp/brcm-mcp.env")
    parser.add_argument("--vm", default="", help="VM name; without it the VMs of each vSAN cluster are listed")
    parser.add_argument("--raw", action="store_true", help="also print the API's raw reply (first %d characters)" % RAW_LIMIT)
    args = parser.parse_args(argv)
    envfile.load(args.env_file)
    return asyncio.run(_run(args.vm, args.raw))


if __name__ == "__main__":
    sys.exit(main())
