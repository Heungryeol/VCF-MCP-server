"""The 159 lab's NSX gateways and segments, for the segment-path and VM topology tests.

Pure data (no imports from this directory): the gateway's tests load it by
path next to the vCenter fixtures, whose demo module has the same name as
this directory's.
"""
from __future__ import annotations

OVERLAY_TZ = "/infra/sites/default/enforcement-points/default/transport-zones/tz-overlay"
VLAN_TZ = "/infra/sites/default/enforcement-points/default/transport-zones/tz-vlan"
# The 159 lab's gateways; t1-vks-data has a UUID id (automation-made), so its
# display name must come from the Tier-1 list, not the path.
LAB_T0 = [{"id": "ks-vcf9-external-gw", "display_name": "ks-vcf9-external-gw", "ha_mode": "ACTIVE_STANDBY",
           "path": "/infra/tier-0s/ks-vcf9-external-gw"}]
LAB_T1 = [{"id": "t1-avi-mgmt", "display_name": "t1-avi-mgmt", "tier0_path": "/infra/tier-0s/ks-vcf9-external-gw",
           "path": "/infra/tier-1s/t1-avi-mgmt"},
          {"id": "6c1f0e9a-uuid", "display_name": "t1-vks-data", "tier0_path": "/infra/tier-0s/ks-vcf9-external-gw",
           "path": "/infra/tier-1s/6c1f0e9a-uuid"},
          {"id": "t1-orphan", "display_name": "t1-orphan", "path": "/infra/tier-1s/t1-orphan"}]


def seg(name, gw_path="", subnet="", vlan=None, tz=OVERLAY_TZ, unique=""):
    out = {"id": name, "display_name": name, "transport_zone_path": tz, "admin_state": "UP",
           "path": f"/infra/segments/{name}",
           "subnets": [{"gateway_address": subnet}] if subnet else []}
    if gw_path:
        out["connectivity_path"] = gw_path
    if vlan is not None:
        out["vlan_ids"] = [str(vlan)]
    if unique:
        out["unique_id"] = unique
    return out


LAB_SEGMENTS = [
    seg("seg-avi-mgmt", "/infra/tier-1s/t1-avi-mgmt", "192.168.180.1/24"),
    seg("seg-avi-data", "/infra/tier-1s/6c1f0e9a-uuid", "192.168.130.1/24", vlan=130, tz=VLAN_TZ),
    seg("seg-test", "/infra/tier-1s/6c1f0e9a-uuid", "192.168.202.1/24", unique="uuid-seg-test"),
    seg("seg-iso", subnet="10.99.0.1/24"),
    seg("VLAN121-Edge-Uplink", vlan=121, tz=VLAN_TZ),
    seg("seg-t0-direct", "/infra/tier-0s/ks-vcf9-external-gw", "10.50.0.1/24"),
    seg("seg-orphan", "/infra/tier-1s/t1-orphan", "10.60.0.1/24"),
]
