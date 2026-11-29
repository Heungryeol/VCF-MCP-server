"""The 159 lab's VM networking as the vSphere SDK shapes it, for the VM topology tests.

Cluster ks-mgmt-cl01, hosts esx08..esx11.rainbow.lab, vDS ks-mgmt-cl01-vds01
(VLAN port groups) and ks-mgmt-cl01-vds02 (the NSX segments, VCF 9 style:
dvPGs with config.backingType "nsx"). ks-translate sits on
vCenter-Management-Network with vsanDatastore; sc-fill01 on seg-test. The
rest are made up to cover two NICs, a standard vSwitch, an isolated segment,
an N-VDS opaque network and a VM with more NICs and datastores than a 1,500
character answer holds.

NOTE (unverified against the lab): the exact values vCenter 9 puts in
config.segmentId / config.logicalSwitchUuid are assumed here, not read.
"""
from __future__ import annotations

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402

NS = types.SimpleNamespace


class Ref:
    def __init__(self, moid):
        self._moId = moid


HOSTS = {f"host-{n}": f"esx{n:02d}.rainbow.lab" for n in range(8, 12)}
CLUSTER = "ks-mgmt-cl01"
STORES = {"datastore-1": "vsanDatastore", "datastore-2": "ks-nfs-ds01", "datastore-3": "ks-nfs-ds02",
          "datastore-4": "ks-iso-ds", "datastore-5": "ks-local-esx08"}
DVS = {"dvs-1": "ks-mgmt-cl01-vds01", "dvs-2": "ks-mgmt-cl01-vds02"}
# moid -> (name, switch, vlan, nsx backing, segment id)
DVPGS = {
    "dvportgroup-11": ("vCenter-Management-Network", "dvs-1", 111, "standard", ""),
    "dvportgroup-12": ("ks-mgmt-cl01-vds01-pg-vm-mgmt", "dvs-1", 1611, "standard", ""),
    "dvportgroup-21": ("seg-test", "dvs-2", 0, "nsx", "/infra/segments/seg-test"),
    "dvportgroup-22": ("seg-avi-mgmt", "dvs-2", 0, "nsx", "/infra/segments/seg-avi-mgmt"),
    "dvportgroup-23": ("seg-iso", "dvs-2", 0, "nsx", "/infra/segments/seg-iso"),
    # An NSX VLAN segment: its port group carries the VLAN (130).
    "dvportgroup-24": ("seg-avi-data", "dvs-2", 130, "nsx", "/infra/segments/seg-avi-data"),
}


def nic(n, backing, connected=True):
    return NS(macAddress=f"00:50:56:aa:00:{n:02x}", deviceInfo=NS(label=f"Network adapter {n}"),
              connectable=NS(connected=connected), backing=backing)


def dv(pg):
    return NS(port=NS(portgroupKey=pg, switchUuid="50 2a"))


DISK = NS(backing=NS(fileName="[vsanDatastore] x/x.vmdk"))

# name -> (moid, host, power, datastores, devices)
VMS = {
    "ks-translate": ("vm-101", "host-8", "poweredOn", ["datastore-1"], [DISK, nic(1, dv("dvportgroup-11"))]),
    "sc-fill01": ("vm-102", "host-9", "poweredOn", ["datastore-1"], [DISK, nic(1, dv("dvportgroup-21"))]),
    "sc-mig01": ("vm-103", "host-10", "poweredOff", ["datastore-1"], [DISK, nic(1, dv("dvportgroup-21"))]),
    "sc-two01": ("vm-104", "host-8", "poweredOn", ["datastore-1"],
                 [DISK, nic(1, dv("dvportgroup-12")), nic(2, dv("dvportgroup-21"))]),
    "sc-iso01": ("vm-105", "host-11", "poweredOn", ["datastore-1"], [DISK, nic(1, dv("dvportgroup-23"))]),
    "sc-std01": ("vm-106", "host-8", "poweredOn", ["datastore-5"],
                 [DISK, nic(1, NS(deviceName="VM Network", network=Ref("network-7")), connected=False)]),
    "sc-nvds01": ("vm-107", "host-9", "poweredOn", ["datastore-1"],
                  [DISK, nic(1, NS(opaqueNetworkId="ls-uuid-77", opaqueNetworkType="nsx.LogicalSwitch"))]),
    "sc-wide01": ("vm-108", "host-9", "poweredOn", list(STORES),
                  [DISK] + [nic(i, dv(pg)) for i, pg in enumerate(
                      ["dvportgroup-11", "dvportgroup-12", "dvportgroup-21", "dvportgroup-22",
                       "dvportgroup-23", "dvportgroup-24", "dvportgroup-11", "dvportgroup-12"], start=1)]),
    "sc-twin": ("vm-109", "host-8", "poweredOn", ["datastore-1"], [DISK]),
}
TWINS = {"sc-twin": 2}          # two VMs carry this name


class LabVim:
    """collect / collect_map / collect_one over the tables above."""

    def __init__(self, nsx_props=True):
        self.nsx_props = nsx_props      # False: vCenter answers InvalidProperty for backingType
        self.reads = []

    async def collect(self, kind, properties):
        self.reads.append(("collect", kind))
        if kind == "VirtualMachine":
            rows = []
            for name, (moid, host, power, stores, devices) in VMS.items():
                for k in range(TWINS.get(name, 1)):
                    nets = [Ref(d.backing.port.portgroupKey) for d in devices
                            if getattr(d, "macAddress", None) and getattr(d.backing, "port", None)]
                    rows.append({"name": name, "_moid": moid + ("" if not k else f"-{k}"),
                                 "runtime.host": Ref(host), "runtime.powerState": power,
                                 "datastore": [Ref(s) for s in stores], "network": nets})
            return rows
        if kind == "DistributedVirtualPortgroup":
            if not self.nsx_props and "config.backingType" in properties:
                raise RuntimeError("InvalidProperty: config.backingType")
            out = []
            for moid, (name, switch, vlan, backing, seg) in DVPGS.items():
                row = {"name": name, "_moid": moid, "config.distributedVirtualSwitch": Ref(switch),
                       "config.defaultPortConfig": NS(vlan=NS(vlanId=vlan))}
                if "config.backingType" in properties:
                    row.update({"config.backingType": backing, "config.segmentId": seg,
                                "config.logicalSwitchUuid": "" if backing != "nsx" else f"uuid-{name}"})
                out.append(row)
            return out
        if kind == "ClusterComputeResource":
            return [{"name": CLUSTER, "_moid": "domain-c8"}]
        if kind == "OpaqueNetwork":
            return [{"name": "seg-nvds-web", "_moid": "network-o7", "summary.opaqueNetworkId": "ls-uuid-77"}]
        return []

    async def collect_map(self, kind, properties):
        self.reads.append(("map", kind))
        if kind == "HostSystem":
            return {m: {"name": n, "_cluster": CLUSTER} for m, n in HOSTS.items()}
        if kind == "Datastore":
            return {m: {"name": n} for m, n in STORES.items()}
        if kind == "DistributedVirtualSwitch":
            return {m: {"name": n} for m, n in DVS.items()}
        if kind == "Network":
            names = {m: {"name": v[0]} for m, v in DVPGS.items()}
            names["network-7"] = {"name": "VM Network"}
            return names
        return {}

    async def collect_one(self, kind, moid, properties):
        self.reads.append(("one", kind, moid))
        if kind == "VirtualMachine":
            for name, (vm_moid, host, power, stores, devices) in VMS.items():
                if vm_moid == moid:
                    nets = [Ref(d.backing.port.portgroupKey) for d in devices
                            if getattr(d, "macAddress", None) and getattr(d.backing, "port", None)]
                    return {"_moid": moid, "name": name, "runtime.host": Ref(host), "runtime.powerState": power,
                            "datastore": [Ref(s) for s in stores], "network": nets,
                            "config.hardware.device": devices}
        if kind == "HostSystem":
            return {"_moid": moid, "config.network.portgroup": [
                NS(spec=NS(name="VM Network", vswitchName="vSwitch0", vlanId=0)),
                NS(spec=NS(name="Management Network", vswitchName="vSwitch0", vlanId=110))]}
        return {"_moid": moid}


def build(cap=2800, mode="mermaid", nsx_props=True):
    """demo_dryrun's service (its REST fake and spec) with this lab's SDK behind it."""
    svc = demo_dryrun.build(cap=cap)
    from vcenter_mcp import vim_client
    vim_client.vim = types.SimpleNamespace(**{**vars(vim_client.vim), "OpaqueNetwork": "OpaqueNetwork"})
    svc.vim = LabVim(nsx_props=nsx_props)
    svc.config.topology_chart = mode
    return svc
