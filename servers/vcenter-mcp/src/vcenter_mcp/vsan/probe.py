"""brcm-setup vsan-probe: what this lab's vSAN API looks like from vCenter.

Read only: no pre-check is run. Prints the vSAN clusters and hosts vCenter
reports, each host's vSAN node UUID and the last stored resource check per
cluster. (The Operations vSAN metric groups are ops_query's; the probe for
those is vcf-ops-mcp's.)

    python -m vcenter_mcp.vsan.probe [--env-file /etc/brcm-mcp/brcm-mcp.env]
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from ..config import Config
from . import envfile
from .precheck import Settings
from .vc import VsanVc


async def _run() -> int:
    settings = Settings.from_vcenter(Config.from_env())
    vc = VsanVc(settings)
    print(f"==> vCenter {settings.vc_host} (vSAN API /vsanHealth), VSAN_TIMEOUT {settings.timeout:g}s")
    try:
        got = await vc.probe()
        print(f"    {got['vcenter']}, vSAN API {got.get('api_version', '?')}")
        for c in got["clusters"]:
            print(f"    cluster {c['cluster']}: vSAN {'on' if c['vsan'] else 'off'}, hosts {', '.join(c['hosts'])}")
            for host, uuid in (c.get("node_uuids") or {}).items():
                print(f"      node uuid {host}: {uuid}")
            if "last_check" in c:
                print(f"      last resource check: {c['last_check']}")
        return 0
    except Exception as exc:                # noqa: BLE001 - the probe reports
        print(f"    FAILED: {type(exc).__name__}: {exc}")
        return 1
    finally:
        await vc.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vsan-probe", description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", default="/etc/brcm-mcp/brcm-mcp.env")
    args = parser.parse_args(argv)
    # Same rules as the service's EnvironmentFile, so the probe sees what the service sees.
    envfile.load(args.env_file)
    return asyncio.run(_run())


if __name__ == "__main__":
    sys.exit(main())
