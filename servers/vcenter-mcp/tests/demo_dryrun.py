"""Run every demo question through the server against a synthetic vCenter.

No model, no PAIS, no lab: a fake REST vCenter and a fake vSphere SDK with
a 188-VM inventory shaped like the lab's. Each question goes through the
lean tool exactly as PAIS would send it (sentence only, no sort/top), and
the report says which path answered, the headline, the row count and the
wire size. Anything not `ok`, over the cap, or with no table is a defect to
fix BEFORE deploying -- the point is one deploy, not one per question.

    cd tests && PYTHONPATH=../src:. python3 demo_dryrun.py
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import types
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from vcenter_mcp import tools as tools_module
from vcenter_mcp import vim_client
from vcenter_mcp import vm_detail as vm_page
from vcenter_mcp.config import Config
from vcenter_mcp.spec_index import ApiIndex
from vcenter_mcp.tools import ToolService, slim_result, wire_len, row_count

GIB = 1024 ** 3
TIB = 1024 ** 4
NOW = datetime.now(timezone.utc)


def _zone():
    """The user's zone, read here and not asked of the product (_local_tz): one that answered in UTC would have been expected to."""
    name = os.environ.get("VC_TZ", "").strip() or "Asia/Seoul"
    return timezone(timedelta(hours=9)) if name == "Asia/Seoul" else ZoneInfo(name)      # a Photon VM without tzdata has no zone files


def created_this_month() -> int:
    """How many fixture VMs were created in the current calendar month.

    The fixture dates VMs relative to today, so "9월에 만든 VM" matches a
    different number every day. A test that hard-codes the count fails on
    the day the month rolls over -- which is what happened on 09-10 -- and
    says nothing about the code.
    """
    # In the server's calendar (VC_TZ, Asia/Seoul), not UTC: between 00:00
    # and 09:00 KST a VM created "16 days ago" is in this month for the
    # server and in the last one for UTC, and the test failed on 159 on
    # 2026-10-17 00:13 KST ("10 of 188" != "9 of 188") with no code change.
    tz = _zone()
    now = NOW.astimezone(tz)
    return sum(1 for i in range(188)
               if (NOW - timedelta(days=(i * 13) % 400)).astimezone(tz).month == now.month
               and (NOW - timedelta(days=(i * 13) % 400)).astimezone(tz).year == now.year)


def this_month() -> int:
    """The month number the server reads "N월" against (VC_TZ)."""
    return NOW.astimezone(_zone()).month


def month(back, count=1):
    """The first and last day of the calendar month `back` months ago; with `count`, of that many months from it."""
    today = _today()
    at = today.year * 12 + today.month - 1 - back
    return date(at // 12, at % 12 + 1, 1), date((at + count) // 12, (at + count) % 12 + 1, 1) - timedelta(days=1)


def _today():
    return datetime.now(_zone()).date()                     # not the product's own "now": a wrong one would be expected as well as answered


def wait_out_midnight(*_):
    """In the last minute and a half of a day, wait for the next one: a count taken before midnight and an answer given after it are of two days."""
    now = datetime.now(_zone())
    left = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - now).total_seconds()
    if left < 90:
        time.sleep(left + 0.1)


def says_since(answer, words, **ago):
    """What `answer()` gives back, and whether its line has "<words>(<when>부터)" for a stretch of that length up to now: to the minute it was asked in,
    and with no hour when that is 00:00."""
    def when():
        return f"{datetime.now(_zone()) - timedelta(**ago):%Y-%m-%d %H:%M}".removesuffix(" 00:00")
    before, out, after = when(), answer(), when()
    return out, any(f"{words}({at}부터)" in str(out.get("headline")) for at in (before, after))


def period_days():
    """The first and last day of each period a test asks for, on the user's calendar. The lab dates its VMs back from today, so a count written
    down holds on one day only: the thirteen of "이번 달" were fourteen on 2026-12-26, and main's CI failed from that midnight."""
    today = _today()
    monday, year = today - timedelta(days=today.weekday()), today.year
    september = date(year if today.month >= 9 else year - 1, 9, 1)
    return {"이번 달": (month(0)[0], today), "지난달": month(1), "지지난달": month(2), "9월": (september, september.replace(day=30)),
            "이번 주": (monday, today), "지난주": (monday - timedelta(days=7), monday - timedelta(days=1)), "어제": (today - timedelta(days=1),) * 2,
            "올해": (date(year, 1, 1), today), "작년": (date(year - 1, 1, 1), date(year - 1, 12, 31)), "1~3월": (date(year, 1, 1), date(year, 3, 31))}


def made(period, which=lambda vm: True):
    """The lab's VMs made in that period, those `which` holds for: what an answer about them has to have."""
    first, last = period_days()[period]
    return [vm for vm in VMS if first <= vm["created"].astimezone(_zone()).date() <= last and which(vm)]


def longer_year():
    """"올해" or "작년", whichever has more of the lab's VMs: in January "올해" has one or two, too few for an order or a second page."""
    return max(("올해", "작년"), key=lambda period: len(made(period)))


def said_days(period):
    """The days the answer says beside the period: it is open at the end until the period is over."""
    first, last = period_days()[period]
    return f"({first})" if first == last < _today() else f"({first}부터)" if last >= _today() else f"({first}~{last})"


# ----------------------------------------------------------------- inventory
def make_inventory():
    vms = []
    for i in range(188):
        name = (f"bvx-testvm{i:02d}" if i < 3 else
                f"ks-llmtest{i}win" if i < 6 else
                f"[260905] esx09a-esx-{i:02d}a" if i < 30 else
                f"rainbow-mgmt-vcf-workload-{i:03d}")
        vms.append({
            "moid": f"vm-{1000 + i}", "name": name,
            "power": "POWERED_OFF" if i % 3 == 0 else "POWERED_ON",
            "cpu": 2 + (i % 4) * 2, "mem_mib": 4096 * (1 + i % 8),
            "host": f"host-{i % 4}", "ds": f"datastore-{i % 6}",
            "net": f"network-{i % 5}", "pool": f"resgroup-{i % 3}",
            "committed": (10 + i * 7) * GIB, "uncommitted": 5 * GIB,
            "tools": ("toolsNotInstalled" if i % 7 == 0 else
                      "toolsNotRunning" if i % 5 == 0 else "toolsOk"),
            "hw": "vmx-15" if i % 9 == 0 else "vmx-21",
            "created": NOW - timedelta(days=(i * 13) % 400),
            # 2026-11-19 uptime: a powered-on VM was switched on (i * 37) % 1440 hours ago; on every tenth
            # (i % 10 == 1) the guest OS restarted two hours ago without a power cycle (bootTime stays, uptime
            # resets); only a VM whose Tools runs gets the restart flag.
            "boot": None if i % 3 == 0 else NOW - timedelta(hours=(i * 37) % 1440 + 1),
            "guest_up": None if i % 3 == 0 else (7200 if i % 10 == 1 else ((i * 37) % 1440 + 1) * 3600),
            "snap": (i % 11 == 0),
            "snap_age": (i * 3) % 90,
        })
    hosts = [{"moid": f"host-{i}", "name": f"esx{8 + i:02d}.rainbow.lab",
              "version": "9.1.0", "build": "24500000",
              "state": "CONNECTED", "cluster": "domain-c8"} for i in range(4)]
    stores = [{"moid": f"datastore-{i}", "name": f"rainbow-sr0{i}-ds-0{i}",
               "type": "VSAN" if i == 0 else "VMFS",
               "capacity": 3577 * GIB if i else 71538 * GIB,
               "free": int((3577 * GIB if i else 71538 * GIB)
                           * [0.218, 0.142, 0.148, 1.0, 0.6, 0.35][i])}
              for i in range(6)]
    nets = [{"moid": f"network-{i}", "name": f"pg-vlan-{100 + i}"} for i in range(5)]
    nets[4]["name"] = "VDS-ESX09-PG"
    pools = [{"moid": f"resgroup-{i}", "name": ["prod", "dev", "lab"][i]}
             for i in range(3)]
    return vms, hosts, stores, nets, pools


VMS, HOSTS, STORES, NETS, POOLS = make_inventory()


# ---------------------------------------------------------------- REST fake
def op(oid, params=None):
    return {"get": {"operationId": oid, "summary": oid.replace("_", " "),
                    "parameters": params or [],
                    "responses": {"200": {"description": "ok"}}}}


def path_param(name):
    return [{"name": name, "in": "path", "required": True,
             "schema": {"type": "string"}}]


def q(name):
    return {"name": name, "in": "query",
            "schema": {"type": "array", "items": {"type": "string"}}}


SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": op("list_vm", [q("names"), q("power_states"), q("hosts")]),
    "/api/vcenter/vm/{vm}": op("get_vm", path_param("vm")),
    "/api/vcenter/vm/{vm}/tools": op("get_tools", path_param("vm")),
    "/api/vcenter/vm/{vm}/guest/identity": op("get_identity", path_param("vm")),
    "/api/vcenter/vm/{vm}/hardware/disk": op("list_disk", path_param("vm")),
    "/api/vcenter/vm/{vm}/power": op("get_power", path_param("vm")),
    "/api/vcenter/host": op("list_host", [q("names")]),
    "/api/vcenter/datastore": op("list_datastore", [q("names")]),
    "/api/vcenter/cluster": op("list_cluster", [q("names")]),
    "/api/vcenter/network": op("list_network", [q("names")]),
    "/api/vcenter/datacenter": op("list_datacenter", [q("names")]),
    "/api/vcenter/resource-pool": op("list_resource_pool", [q("names")]),
    "/api/vcenter/folder": op("list_folder", [q("names")]),
    "/api/vcenter/storage/policies": op("list_storage_policies", []),
}}


def vm_detail(v):
    return {
        "name": v["name"], "power_state": v["power"], "guest_OS": "UBUNTU_64",
        "cpu": {"count": v["cpu"], "cores_per_socket": 1},
        "memory": {"size_MiB": v["mem_mib"]},
        "disks": [{"key": "2000", "value": {
            "label": "Hard disk 1", "type": "SCSI", "capacity": v["committed"],
            "backing": {"type": "VMDK_FILE",
                        "vmdk_file": f"[{STORES[int(v['ds'][-1])]['name']}] a/b.vmdk"}}}],
        "nics": [{"key": "4000", "value": {
            "label": "Network adapter 1", "type": "VMXNET3", "state": "CONNECTED",
            "mac_address": "00:50:56:98:1a:2b",
            "backing": {"type": "DISTRIBUTED_PORTGROUP",
                        "network_name": NETS[int(v['net'][-1])]["name"],
                        "network": v["net"]}}}],
        "cdroms": [], "scsi_adapters": [], "sata_adapters": [], "nvme_adapters": [],
        "serial_ports": [], "parallel_ports": [], "floppies": [],
        "boot": {"type": "EFI", "delay": 0}, "hardware": {"version": v["hw"].upper()},
    }


def _der(tag, body):
    n = len(body)
    size = bytes([n]) if n < 128 else bytes([0x80 | len(n.to_bytes((n.bit_length() + 7) // 8, "big"))]) \
        + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + size + body


def fake_pem(cn, issuer, not_after, not_before=datetime(2025, 10, 28, tzinfo=timezone.utc)):
    """A PEM whose X.509 layout carries this subject CN, issuer CN and validity -- nothing signs it. Enough for the
    readers here, which take the names and the dates (vks_certs.cert_facts)."""
    import base64

    def name(text):
        return _der(0x30, _der(0x31, _der(0x30, _der(0x06, bytes.fromhex("550403")) + _der(0x0C, text.encode()))))

    def when(stamp):
        return _der(0x17, stamp.strftime("%y%m%d%H%M%SZ").encode()) if stamp.year < 2050 \
            else _der(0x18, stamp.strftime("%Y%m%d%H%M%SZ").encode())
    algorithm = _der(0x30, _der(0x06, bytes.fromhex("2a8648ce3d040302")))
    tbs = _der(0x30, _der(0xA0, _der(0x02, b"\x02")) + _der(0x02, b"\x03\xe8") + algorithm + name(issuer)
               + _der(0x30, when(not_before) + when(not_after)) + name(cn) + _der(0x30, b""))
    body = base64.b64encode(_der(0x30, tbs + algorithm + _der(0x03, b"\x00"))).decode()
    lines = "\n".join(body[i:i + 64] for i in range(0, len(body), 64))
    return f"-----BEGIN CERTIFICATE-----\n{lines}\n-----END CERTIFICATE-----\n"


def _service(state="STARTED", startup="AUTOMATIC", health="HEALTHY", message=""):
    info = {"name_key": "", "description_key": "", "startup_type": startup, "state": state}
    if state == "STARTED":
        info["health"] = health
        info["health_messages"] = [{"id": "x", "default_message": message, "args": []}] if message else []
    return info


# vCenter's own services (/api/vcenter/services): everything set to start is running; the API endpoint runs with a
# warning; three are stopped because they are started by hand or disabled (vcsa.py, 2026-11-21).
VC_SERVICES = {
    "vpxd": _service(), "vpxd-svcs": _service(), "vsphere-ui": _service(), "sts": _service(), "lookupsvc": _service(),
    "vmware-vpostgres": _service(), "rhttpproxy": _service(), "envoy": _service(), "eam": _service(), "sps": _service(),
    "vsan-health": _service(), "vlcm": _service(), "wcp": _service(), "content-library": _service(),
    "trustmanagement": _service(), "certificatemanagement": _service(), "vstats": _service(),
    "vapi-endpoint": _service(health="HEALTHY_WITH_WARNINGS", message="Failed to connect to 1 service endpoint."),
    "vmcam": _service("STOPPED", "MANUAL"), "netdumper": _service("STOPPED", "MANUAL"),
    "vcha": _service("STOPPED", "DISABLED"),
}
VC_HEALTH = {"system": "green", "applmgmt": "green", "database-storage": "green", "load": "green", "mem": "green",
             "storage": "green", "swap": "green", "software-packages": "green"}
VC_TLS = {"subject_dn": "CN=vc.rainbow.lab,C=US", "issuer_dn": "CN=CA,DC=vsphere,DC=local,C=US,O=vc.rainbow.lab",
          "valid_from": "2025-10-28T05:12:33.000Z", "valid_to": "2027-10-28T05:12:33.000Z"}
VC_STS = fake_pem("ssoserverSign", "CA", datetime(2035, 10, 26, tzinfo=timezone.utc))
VC_ROOT = fake_pem("CA", "CA", datetime(2035, 10, 26, tzinfo=timezone.utc))


class Rest:
    async def send(self, prepared):
        url = prepared.url
        path = url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        query = dict(getattr(prepared, "query", None) or {})
        names = query.get("names")
        if isinstance(names, str):
            names = [names]
        if path == "api/vcenter/vm":
            rows = [{"vm": v["moid"], "name": v["name"], "power_state": v["power"],
                     "cpu_count": v["cpu"], "memory_size_MiB": v["mem_mib"]}
                    for v in VMS]
            if names:
                rows = [r for r in rows if r["name"] in names]
            return 200, rows, {}
        if path == "api/vcenter/host":
            return 200, [{"host": h["moid"], "name": h["name"],
                          "connection_state": h["state"], "power_state": "POWERED_ON"}
                         for h in HOSTS], {}
        if path == "api/vcenter/datastore":
            return 200, [{"datastore": s["moid"], "name": s["name"], "type": s["type"],
                          "capacity": s["capacity"], "free_space": s["free"]}
                         for s in STORES], {}
        if path == "api/vcenter/cluster":
            return 200, [{"cluster": "domain-c8", "name": "rainbow-cluster",
                          "drs_enabled": True, "ha_enabled": True},
                         {"cluster": "domain-c9", "name": "mgmt-cluster",
                          "drs_enabled": False, "ha_enabled": True}], {}
        if path == "api/vcenter/network":
            return 200, [{"network": n["moid"], "name": n["name"],
                          "type": "DISTRIBUTED_PORTGROUP"} for n in NETS], {}
        if path == "api/vcenter/datacenter":
            return 200, [{"datacenter": "datacenter-2", "name": "rainbow-dc"}], {}
        if path == "api/vcenter/resource-pool":
            return 200, [{"resource_pool": p["moid"], "name": p["name"]}
                         for p in POOLS], {}
        if path == "api/vcenter/folder":
            return 200, [{"folder": "group-v3", "name": "vm", "type": "VIRTUAL_MACHINE"}], {}
        if path == "api/vcenter/storage/policies":
            return 200, [{"policy": "aa6d5a82-1c88-45da-85d3-3d74b91a5bad", "name": "vSAN Default Storage Policy",
                          "description": "Storage policy used as default for vSAN datastores"},
                         {"policy": "f4e5bade-15a2-4805-bf8e-52318c4ce6c2", "name": "Management Storage Policy - Regular",
                          "description": "Storage policy used for management VMs"}], {}
        # vCenter itself (vcsa.py): its services, the appliance's health marks and uptime, its certificates.
        if path == "api/vcenter/services":
            return 200, VC_SERVICES, {}
        if path.startswith("api/appliance/health/"):
            mark = VC_HEALTH.get(path.rsplit("/", 1)[-1])
            return (200, mark, {}) if mark else (404, {"error_type": "NOT_FOUND"}, {})
        if path == "api/appliance/system/uptime":
            return 200, 1052340.5, {}
        if path == "api/vcenter/certificate-management/vcenter/tls":
            return 200, dict(VC_TLS), {}
        if path == "api/vcenter/certificate-management/vcenter/signing-certificate":
            return 200, {"active_cert_chain": {"cert_chain": [VC_STS, VC_ROOT]},
                         "signing_cert_chains": [{"cert_chain": [VC_STS, VC_ROOT]}]}, {}
        if path == "api/vcenter/certificate-management/vcenter/trusted-root-chains":
            return 200, [{"chain": "8f2c41d7a0b35e6f"}], {}
        if path == "api/vcenter/certificate-management/vcenter/trusted-root-chains/8f2c41d7a0b35e6f":
            return 200, {"cert_chain": {"cert_chain": [VC_ROOT]}}, {}
        m = re.match(r"api/vcenter/vm/([^/]+)(/.*)?$", path)
        if m:
            v = next((x for x in VMS if x["moid"] == m.group(1)), VMS[0])
            tail = m.group(2) or ""
            if tail == "/tools":
                return 200, {"run_state": "RUNNING" if v["tools"] == "toolsOk"
                             else "NOT_RUNNING", "version_status": "CURRENT"
                             if v["tools"] == "toolsOk" else "UNMANAGED"}, {}
            if tail == "/guest/identity":
                return 200, {"host_name": f"{v['name']}.lab", "ip_address": "10.0.0.5",
                             "full_name": {"default_message": "Ubuntu 22.04"},
                             "family": "LINUX"}, {}
            if tail == "/hardware/disk":
                return 200, [{"disk": "2000"}], {}
            if tail == "/power":
                return 200, {"state": v["power"]}, {}
            return 200, vm_detail(v), {}
        return 404, {"error_type": "NOT_FOUND"}, {}

    async def health(self):
        return {"reachable": True}


# ----------------------------------------------------------------- SDK fake
class Ref:
    def __init__(self, moid):
        self._moId = moid


class VgpuDevice:
    """A VirtualPCIPassthrough with a VmiopBackingInfo, as pyVmomi shapes it."""
    def __init__(self, profile):
        self.backing = types.SimpleNamespace(vgpu=profile)


class Node:
    def __init__(self, name, age):
        self.name = name
        self.createTime = NOW - timedelta(days=age)
        self.description = ""
        self.childSnapshotList = []


DVS = [
    {"moid": "dvs-10", "name": "ks-mgmt-vds01", "version": "9.0.0", "hosts": 4,
     "ports": 128, "pgs": ["mgmt-pg", "vmotion-pg", "vsan-pg", "ks-mgmt-vds01-DVUplinks"],
     "uuid": "50 2a 11 22 33 44 55 66-77 88 99 aa bb cc dd ee", "mtu": 9000},
]
DVPGS = [
    {"moid": "dvpg-11", "name": "mgmt-pg", "dvs": "dvs-10", "ports": 8, "vlan": 10, "uplink": False, "vms": 12},
    {"moid": "dvpg-12", "name": "vmotion-pg", "dvs": "dvs-10", "ports": 8, "vlan": 20, "uplink": False, "vms": 0},
    {"moid": "dvpg-13", "name": "vsan-pg", "dvs": "dvs-10", "ports": 8, "vlan": 30, "uplink": False, "vms": 0},
    {"moid": "dvpg-14", "name": "ks-mgmt-vds01-DVUplinks", "dvs": "dvs-10", "ports": 8, "vlan": 0, "uplink": True, "vms": 0},
]


def host_hardware(h):
    """Lenovo SR650 V4 lab shape; esx08 and esx10 carry an NVIDIA L40S each."""
    i = int(h["moid"].split("-")[1])
    pci = [types.SimpleNamespace(vendorId=0x8086, vendorName="Intel Corporation",
                                 classId=0x0200, deviceName="Ethernet Controller E810-C"),
           types.SimpleNamespace(vendorId=0x8086, vendorName="Intel Corporation",
                                 classId=0x0200, deviceName="Ethernet Controller E810-C")]
    if h["moid"] in ("host-0", "host-2"):
        pci += [types.SimpleNamespace(vendorId=0x10de, vendorName="NVIDIA Corporation",
                                      classId=0x0300, deviceName="NVIDIA L40S"),
                types.SimpleNamespace(vendorId=0x10de, vendorName="NVIDIA Corporation",
                                      classId=0x0403, deviceName="NVIDIA audio")]
    return {
        "hardware.systemInfo": types.SimpleNamespace(
            vendor="Lenovo", model="ThinkSystem SR650 V4", serialNumber=f"J30AB{100 + i}"),
        "hardware.biosInfo": types.SimpleNamespace(biosVersion="KAE110M-1.20"),
        "hardware.cpuPkg": [types.SimpleNamespace(
            description="Intel(R) Xeon(R) 6530 CPU @ 2.10GHz")],
        "hardware.cpuInfo": types.SimpleNamespace(numCpuPackages=2, numCpuCores=64),
        "hardware.memorySize": 512 * 1024 ** 3,
        "hardware.pciDevice": pci,
    }


# pyVmomi device classes are told apart by class name (vm_detail._leaf);
# these stand-ins carry the same names.
class VirtualDisk(types.SimpleNamespace):
    pass


class VirtualVmxnet3(types.SimpleNamespace):
    pass


class VirtualE1000e(types.SimpleNamespace):
    pass


class ParaVirtualSCSIController(types.SimpleNamespace):
    pass


class ClusterComputeResource(types.SimpleNamespace):
    pass


class VirtualDiskSeSparseBackingInfo(types.SimpleNamespace):
    pass


def disk_backing(v, store):
    """The thin base disk; on a VM with a snapshot the current backing is the
    SE sparse delta (-000001.vmdk) whose parent is that base, as vSphere
    reports it."""
    base = types.SimpleNamespace(
        fileName=f"[{store['name']}] {v['name']}/{v['name']}.vmdk",
        datastore=types.SimpleNamespace(name=store["name"]),
        thinProvisioned=True, eagerlyScrub=None, diskMode="persistent", parent=None)
    if not v["snap"]:
        return base
    return VirtualDiskSeSparseBackingInfo(
        fileName=f"[{store['name']}] {v['name']}/{v['name']}-000001.vmdk",
        datastore=base.datastore, diskMode="persistent", parent=base)


def vm_detail_props(v):
    """The DETAIL_PROPS of one demo VM, shaped as pyVmomi returns them: one
    thin disk on a PVSCSI controller and one vmxnet3 on a distributed port
    group, matching the REST fake's single disk and NIC."""
    host = HOSTS[int(v["host"].split("-")[1])]
    net = NETS[int(v["net"].split("-")[1])]
    store = STORES[int(v["ds"].split("-")[1])]
    pg = types.SimpleNamespace(name=net["name"], key=f"dvportgroup-{net['moid']}")
    running = v["tools"] == "toolsOk"
    return {
        "name": v["name"],
        "runtime.powerState": "poweredOn" if v["power"] == "POWERED_ON" else "poweredOff",
        "runtime.host": types.SimpleNamespace(
            name=host["name"], parent=ClusterComputeResource(name="rainbow-cluster")),
        "runtime.consolidationNeeded": False,
        "resourcePool": types.SimpleNamespace(name=POOLS[int(v["pool"].split("-")[1])]["name"]),
        "parent": types.SimpleNamespace(name="vm"),
        "network": [pg],
        "snapshot": (types.SimpleNamespace(rootSnapshotList=[Node("before-patch", v["snap_age"])])
                     if v["snap"] else None),
        "config.version": v["hw"],
        "config.guestFullName": "Ubuntu Linux (64-bit)",
        "config.createDate": v["created"],
        "config.firmware": "efi",
        "config.hardware": types.SimpleNamespace(
            numCPU=v["cpu"], numCoresPerSocket=1, memoryMB=v["mem_mib"],
            device=[ParaVirtualSCSIController(key=1000, busNumber=0),
                    VirtualDisk(key=2000, controllerKey=1000, capacityInBytes=v["committed"],
                                deviceInfo=types.SimpleNamespace(label="Hard disk 1"),
                                backing=disk_backing(v, store)),
                    VirtualVmxnet3(key=4000, macAddress="00:50:56:98:1a:2b",
                                   deviceInfo=types.SimpleNamespace(label="Network adapter 1"),
                                   connectable=types.SimpleNamespace(connected=True),
                                   backing=types.SimpleNamespace(port=types.SimpleNamespace(
                                       portgroupKey=pg.key))),
                    # The same vGPUs the fleet fake gives ks-llmtest3/4/5win.
                    *([VgpuDevice("grid_a100-20c")] if v["name"] in ("ks-llmtest3win", "ks-llmtest5win") else
                      [VgpuDevice("grid_a100-40c"), VgpuDevice("grid_a100-40c")]
                      if v["name"] == "ks-llmtest4win" else [])]),
        "config.cpuAllocation": types.SimpleNamespace(reservation=0, limit=-1),
        "config.memoryAllocation": types.SimpleNamespace(reservation=0, limit=-1),
        **({"guest.guestFullName": "Ubuntu Linux (64-bit)", "guest.ipAddress": "10.0.0.5",
            "guest.net": [types.SimpleNamespace(macAddress="00:50:56:98:1a:2b",
                                                ipAddress=["10.0.0.5", "fe80::1"])]}
           if running else {}),
        "guest.toolsRunningStatus": "guestToolsRunning" if running else "guestToolsNotRunning",
        "guest.toolsVersionStatus2": "guestToolsCurrent" if running else "guestToolsNeedUpgrade",
        "guest.toolsVersion": "12352",
    }


class Vim:
    async def collect(self, kind, properties):
        if kind == "Folder":                               # 2026-12-24: rainbow-dc > vm > web-servers > batch-01
            return [{"name": n, "_moid": m, "parent": Ref(up)} for n, m, up in (
                ("vm", "group-v3", "datacenter-2"), ("web-servers", "group-v10", "group-v3"), ("batch-01", "group-v11", "group-v10"))]
        if kind == "Datacenter":
            return [{"name": "rainbow-dc", "_moid": "datacenter-2", "parent": Ref("group-d1")}]
        if kind == "ResourcePool":
            return [{"name": p["name"], "_moid": p["moid"], "parent": Ref("domain-c8")} for p in POOLS]
        if kind == "ClusterComputeResource":
            if "summary.numHosts" in properties:
                # The cluster list's host references: esx11 (host-3) under mgmt-cluster, the other three
                # under rainbow-cluster, as the SDK summary's numHosts 3/1 say. An intended mismatch with the
                # REST list and VM placement above, which keep mgmt-cluster empty (QA B-5): only this query
                # reads `host`.
                ref = lambda m: types.SimpleNamespace(_moId=m)                                      # noqa: E731
                return [{"name": "rainbow-cluster", "_moid": "domain-c8", "summary.numHosts": 3,
                         "host": [ref("host-0"), ref("host-1"), ref("host-2")],
                         "summary.totalCpu": 172800, "summary.totalMemory": 3 * 512 * 1024 ** 3,
                         "configuration.drsConfig": types.SimpleNamespace(enabled=True),
                         "configuration.dasConfig": types.SimpleNamespace(enabled=True),
                         "summary.overallStatus": "green",
                         # EVC off: the key is unset on the summary object. Only when `summary` is asked for.
                         **({"summary": types.SimpleNamespace(currentEVCModeKey=None)} if "summary" in properties else {})},
                        {"name": "mgmt-cluster", "_moid": "domain-c9", "summary.numHosts": 1, "host": [ref("host-3")],
                         "summary.totalCpu": 57600, "summary.totalMemory": 512 * 1024 ** 3,
                         "configuration.drsConfig": types.SimpleNamespace(enabled=False),
                         "configuration.dasConfig": types.SimpleNamespace(enabled=True),
                         "summary.overallStatus": "yellow",
                         **({"summary": types.SimpleNamespace(currentEVCModeKey=None)} if "summary" in properties else {})}]
            return [{"name": "rainbow-cluster", "_moid": "domain-c8"},
                    {"name": "mgmt-cluster", "_moid": "domain-c9"}]       # empty, as in the REST list
        if kind == "DistributedVirtualSwitch":
            return [{"name": d["name"],
                     "summary.productInfo": types.SimpleNamespace(version=d["version"]),
                     "summary.numHosts": d["hosts"], "summary.numPorts": d["ports"],
                     "summary.portgroupName": d["pgs"], "summary.uuid": d["uuid"],
                     "config": types.SimpleNamespace(maxMtu=d["mtu"]), "_moid": d["moid"]} for d in DVS]
        if kind == "DistributedVirtualPortgroup":
            return [{"name": g["name"],
                     "config.distributedVirtualSwitch": Ref(g["dvs"]),
                     "config.numPorts": g["ports"], "config.type": "earlyBinding",
                     "config.defaultPortConfig": types.SimpleNamespace(
                         vlan=types.SimpleNamespace(vlanId=g["vlan"])),
                     "config.uplink": g["uplink"],
                     "vm": [Ref(f"vm-{n}") for n in range(g["vms"])],
                     "_moid": g["moid"]} for g in DVPGS]
        if kind == "HostSystem":
            return [{"name": h["name"], "config.product.fullName": "VMware ESXi",
                     "config.product.version": h["version"],
                     "config.product.build": h["build"],
                     "runtime.connectionState": "connected",
                     "runtime.powerState": "poweredOn",
                     "runtime.inMaintenanceMode": False,
                     **host_hardware(h)} for h in HOSTS]
        rows = []
        for v in VMS:
            rows.append({
                "name": v["name"],
                "runtime.powerState": "poweredOn" if v["power"] == "POWERED_ON" else "poweredOff",
                "runtime.consolidationNeeded": v["name"] == "bvx-testvm00",  # showcase F4 (sc-fill01 in the lab)
                "runtime.host": Ref(v["host"]),
                "datastore": [Ref(v["ds"])],
                "network": [Ref(v["net"])],
                "resourcePool": Ref(v["pool"]),
                "parent": Ref({0: "group-v10", 1: "group-v11"}.get(int(v["host"][-1]), "group-v3")),
                "summary.storage.committed": v["committed"],
                "summary.storage.uncommitted": v["uncommitted"],
                "guest.toolsStatus": v["tools"],
                "guest.toolsRunningStatus": ("guestToolsRunning" if v["tools"] == "toolsOk"
                                             else "guestToolsNotRunning"),
                # One verdict per VM (QA F11): a VM without Tools is 미설치, not also 업그레이드 필요.
                "guest.toolsVersionStatus2": ("guestToolsCurrent" if v["tools"] == "toolsOk"
                                              else "guestToolsNotInstalled" if v["tools"] == "toolsNotInstalled"
                                              else "guestToolsNeedUpgrade"),
                "guest.toolsVersion": "12352",
                "guest.guestFullName": "Ubuntu Linux (64-bit)",
                "guest.hostName": f"{v['name']}.lab",
                "guest.ipAddress": "10.0.0.5",
                "config.guestFullName": "Ubuntu Linux (64-bit)",
                "config.hardware.memoryMB": v["mem_mib"],
                "config.hardware.numCPU": v["cpu"],
                "config.version": v["hw"],
                "config.createDate": v["created"],
                "runtime.bootTime": v["boot"],
                "summary.quickStats.uptimeSeconds": v["guest_up"],
                "snapshot": (types.SimpleNamespace(
                    rootSnapshotList=[Node("before-patch", v["snap_age"])])
                    if v["snap"] else None),
                # 3 LLM VMs hold a vGPU (lab shape: A100 profiles); one of
                # them two. Everything else has a NIC and a disk only.
                "config.hardware.device": [
                    types.SimpleNamespace(backing=types.SimpleNamespace(fileName="x.vmdk")),
                    *([VgpuDevice("grid_a100-20c")] if v["name"] == "ks-llmtest3win" else
                      [VgpuDevice("grid_a100-40c"), VgpuDevice("grid_a100-40c")]
                      if v["name"] == "ks-llmtest4win" else
                      [VgpuDevice("grid_a100-20c")] if v["name"] == "ks-llmtest5win" else []),
                ],
            })
        return rows

    async def collect_vm_detail(self, name):
        v = next((x for x in VMS if x["name"].lower() == name.strip().lower()), None)
        if v is None:
            return {"found": 0}
        detail = vm_page.extract(vm_detail_props(v))
        detail.update(found=1, _moid=v["moid"])
        return detail

    async def collect_host_hardware(self):
        rows = await self.collect("HostSystem", [])
        for r in rows:
            r["_nvidia_packages"] = ([{"name": "NVD-AIE-800", "version": "570.158.02-1OEM.800.1.0.20613240"},
                                      {"name": "nvdgpumgmtdaemon", "version": "570.158.02-1OEM.700.1.0.15843807"}]
                                     if r["name"].startswith(("esx08", "esx10")) else [])
        return rows

    async def collect_triggered_alarms(self):
        # The two alarms vCenter raises in showcase F4, and one host alarm.
        t = "2026-10-27 10:12 KST"                       # 01:12 UTC on the user's calendar
        return [{"alarm": "Virtual machine Consolidation Needed status", "entity": "bvx-testvm00",
                 "entity_type": "VirtualMachine", "status": "yellow", "time": t,
                 "acknowledged": False, "acknowledged_by": "", "description": "Default alarm to monitor VM consolidation needed"},
                {"alarm": "Host connection and power state", "entity": "esx11.rainbow.lab",
                 "entity_type": "HostSystem", "status": "red", "time": t,
                 "acknowledged": True, "acknowledged_by": "VSPHERE.LOCAL\\Administrator", "description": ""}]

    async def collect_licenses(self):
        # Issue #46: an evaluation licence, an ESXi core licence on three hosts
        # (esx11 still on evaluation) and the vCenter instance licence.
        keys = {"eval": "00000-00000-00000-00000-00000", "esx": "AB0CD-1234E-56F7G-8H9J0-1AB2C",
                "vc": "ZY9XW-0J2AB-1C2D3-E4F5G-6H7J8"}
        licenses = [
            {"key": keys["eval"], "name": "Evaluation Mode", "edition": "eval", "product": "", "version": "",
             "total": 0, "used": None, "unit": "", "evaluation": True, "expires": "2026-12-15"},
            {"key": keys["esx"], "name": "VMware vSphere 9 Enterprise Plus", "edition": "esx.vcf.cpuCore",
             "product": "VMware ESX Server", "version": "9.0", "total": 128, "used": 96, "unit": "cpuCore",
             "evaluation": False, "expires": ""},
            {"key": keys["vc"], "name": "VMware vCenter Server 9 Standard", "edition": "vc.standard.instance",
             "product": "VMware VirtualCenter Server", "version": "9.0", "total": 1, "used": 1, "unit": "server",
             "evaluation": False, "expires": "2027-03-31"}]
        assigned = [{"entity": "ks-vcs9-mgmt.rainbow.lab", "entity_id": "a1b2c3d4-vc", "product": "VMware VirtualCenter Server",
                     "key": keys["vc"], "name": "VMware vCenter Server 9 Standard"}]
        for i, h in enumerate(HOSTS):
            last = i == len(HOSTS) - 1
            assigned.append({"entity": h["name"], "entity_id": f"host-{10 + i}", "product": "VMware ESX Server",
                             "key": keys["eval" if last else "esx"],
                             "name": "Evaluation Mode" if last else "VMware vSphere 9 Enterprise Plus"})
        return {"licenses": licenses, "assigned": assigned, "errors": []}

    async def collect_host_certs(self):
        # Each host's certificate from the VMCA, two years out; esx11's expires in
        # 20 days (ops200 #20, 2026-10-30).
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        rows = []
        for h in HOSTS:
            short = h["name"].split(".")[0]
            days = 20 if short == "esx11" else 700
            rows.append({"host": h["name"], "subject": f"C=US,CN={h['name']}", "issuer": "CN=CA,DC=vsphere,DC=local",
                         "not_before": now - timedelta(days=30), "not_after": now + timedelta(days=days),
                         "status": "good"})            # vSphere still says good at 20 days (A's M2)
        return rows

    async def collect_vsan_fault_domains(self):
        # sweep A (2026-11-02): rainbow-cluster runs vSAN with three fault domains
        # (esx08·esx09 in FD-A, esx10 in FD-B, esx11 in FD-C -- the lab's rack
        # shape); mgmt-cluster's one host has vSAN on and no fault domain.
        fd = {"esx08": "FD-A", "esx09": "FD-A", "esx10": "FD-B", "esx11": "FD-C"}
        rows = []
        for h in HOSTS:
            short = h["name"].split(".")[0]
            rows.append({"host": h["name"], "cluster": "rainbow-cluster", "vsan": True,
                         "fault_domain": fd[short], "connection_state": "connected", "esa": False})
        # mgmt-cluster's architecture was not read (an older vCenter): the line says "OSA 기준".
        rows.append({"host": "esx12.rainbow.lab", "cluster": "mgmt-cluster", "vsan": True,
                     "fault_domain": "", "connection_state": "connected", "esa": None})
        return rows

    async def collect_vsan_cmmds(self):
        # 2026-11-19: rainbow-cluster's CMMDS -- esx08 master, esx09 backup, esx10 agent; esx11 is
        # notResponding to vCenter (vpxa stopped, the demo's RED host) and so not asked, yet the
        # master still lists it. mgmt-cluster's single host is its own master.
        uuid = {h["name"]: f"uuid-{h['name'].split('.')[0]}" for h in HOSTS}
        members = sorted(uuid.values())
        role = {"esx08": "master", "esx09": "backup", "esx10": "agent"}
        rows = []
        for h in HOSTS:
            short = h["name"].split(".")[0]
            row = {"host": h["name"], "cluster": "rainbow-cluster", "node_uuid": uuid[h["name"]],
                   "connection_state": "connected", "role": role.get(short, ""), "health": "healthy",
                   "members": members if short == "esx08" else []}
            if short == "esx11":
                row.update(connection_state="notResponding", health="", error="vCenter 연결 notResponding")
            rows.append(row)
        rows.append({"host": "esx12.rainbow.lab", "cluster": "mgmt-cluster", "node_uuid": "uuid-esx12",
                     "connection_state": "connected", "role": "master", "health": "healthy",
                     "members": ["uuid-esx12"]})
        return rows

    async def collect_host_builds(self):
        # sweep D: three hosts on one build, esx11 one build behind (the mix the
        # headline must flag), and the vCenter line from content.about.
        rows = []
        for h in HOSTS:
            behind = h["name"].startswith("esx11")
            build = "24400000" if behind else h["build"]
            rows.append({"name": h["name"], "product": f"VMware ESXi {h['version']} build-{build}",
                         "version": h["version"], "build": build, "connection_state": "connected",
                         "cluster": "rainbow-cluster"})
        rows.append({"_vcenter": True, "name": "ks-vcs9-mgmt.rainbow.lab",
                     "product": "VMware vCenter Server 9.1.0.0", "version": "9.1.0.0",
                     "build": "24600000", "connection_state": "", "cluster": ""})
        return rows

    async def collect_login_events(self, request=""):
        # sweep F: over the last 7 days, bxadm@sample.local failed five times from
        # two addresses (three of them in the last 24 hours) and was locked once
        # (26 hours ago); administrator logged in and failed once from one
        # address; root failed on esx09 (ESXi audit). Older rows drop out of a
        # narrower window the way the real query would.
        from datetime import datetime, timedelta, timezone
        from vcenter_mcp.vim_client import login_window, _local_stamp
        now = datetime.now(timezone.utc)
        hours, span, _said = login_window(request)
        start, end = span or (now - timedelta(hours=hours), now)
        # The ESXi audit rows name their host; vCenter's own session/SSO rows do not. The
        # lockout is recorded without a domain ("bxadm"), as ESXi writes it (QA F11).
        events = [
            (2, "bxadm@sample.local", "10.10.1.21", "", "실패", "BadUsernameSessionEvent", "Cannot login bxadm@sample.local@10.10.1.21"),
            (5, "bxadm@sample.local", "10.10.1.21", "", "실패", "BadUsernameSessionEvent", "Cannot login bxadm@sample.local@10.10.1.21"),
            (9, "bxadm@sample.local", "10.10.1.37", "", "실패", "com.vmware.sso.LoginFailure", "User bxadm@sample.local failed to log in"),
            (12, "VSPHERE.LOCAL\\Administrator", "192.168.110.5", "", "로그인", "UserLoginSessionEvent", "User VSPHERE.LOCAL\\Administrator@192.168.110.5 logged in"),
            (20, "administrator@vsphere.local", "192.168.110.9", "", "실패", "com.vmware.sso.LoginFailure", "User administrator@vsphere.local failed to log in"),
            (26, "bxadm", "", "esx09.rainbow.lab", "잠김", "esx.audit.account.locked", "Remote access for ESXi local user account 'bxadm' has been locked"),
            (40, "bxadm@sample.local", "10.10.1.37", "", "실패", "BadUsernameSessionEvent", "Cannot login bxadm@sample.local@10.10.1.37"),
            (70, "root", "192.168.110.44", "esx09.rainbow.lab", "실패", "esx.audit.account.loginfailures", "Multiple remote login failures for user root on esx09"),
            (150, "bxadm@sample.local", "10.10.1.21", "", "실패", "BadUsernameSessionEvent", "Cannot login bxadm@sample.local@10.10.1.21"),
        ]
        rows = []
        for ago, user, ip, host, kind, type_id, message in events:
            if not start <= now - timedelta(hours=ago) <= end:
                continue
            rows.append({"time": _local_stamp(now - timedelta(hours=ago)), "user": user, "ip": ip, "host": host,
                         "kind": kind, "message": message[:80], "event_type": type_id})
        return rows

    async def collect_vmkernel(self):
        # vmk0 management on a standard vSwitch, vmk1 vMotion and vmk2 vSAN on
        # the vDS (MTU 9000); esx11's vmk1 was left at 1500 (showcase F5);
        # esx08 and esx10 carry an NSX TEP on the vxlan netstack.
        rows = []
        for i, h in enumerate(HOSTS):
            short = h["name"].split(".")[0]
            rows.append({"host": h["name"], "vmk": "vmk0", "portgroup": "Management Network", "switch": "vSwitch",
                         "ip": f"192.168.110.{10 + i}", "mask": "255.255.255.0", "prefix": 24, "mtu": 1500, "netstack": "defaultTcpipStack",
                         "services": ["management"], "switch_mtu": None})
            rows.append({"host": h["name"], "vmk": "vmk1", "portgroup": "vmotion-pg", "switch": "ks-mgmt-vds01",
                         "ip": f"192.168.120.{10 + i}", "mask": "255.255.255.0", "prefix": 24, "mtu": 1500 if short == "esx11" else 9000,
                         "netstack": "vmotion", "services": ["vmotion"], "switch_mtu": 9000})
            rows.append({"host": h["name"], "vmk": "vmk2", "portgroup": "vsan-pg", "switch": "ks-mgmt-vds01",
                         "ip": f"192.168.130.{10 + i}", "mask": "255.255.255.0", "prefix": 24, "mtu": 9000, "netstack": "defaultTcpipStack",
                         "services": ["vsan"], "switch_mtu": 9000})
            if short in ("esx08", "esx10"):
                rows.append({"host": h["name"], "vmk": "vmk10", "portgroup": "nsx-tep-pg", "switch": "ks-mgmt-vds01",
                             "ip": f"192.168.140.{10 + i}", "mask": "255.255.255.0", "prefix": 24, "mtu": 1600, "netstack": "vxlan",
                             "services": [], "switch_mtu": 9000})
        return rows

    async def collect_storage_paths(self):
        # Each host: a local boot disk (one path), and two FC LUNs with four paths each behind the VMFS
        # datastores -- an ALUA array's two active and two standby paths on the first. esx11 lost one fabric
        # to the second LUN: two of its four paths are dead and vSphere calls the device degraded (2026-11-21).
        rows = []
        for h in HOSTS:
            short = h["name"].split(".")[0]
            rows.append({"host": h["name"], "device": "mpx.vmhba0:C0:T0:L0", "display": "Local Disk", "local": True,
                         "states": ["ok"], "paths": [{"name": "vmhba0:C0:T0:L0", "state": "active"}], "datastores": []})
            rows.append({"host": h["name"], "device": "naa.600a098038314b6d2f5d4e7a4c6a3101", "display": "FC Disk",
                         "local": False, "states": ["ok"],
                         "paths": [{"name": f"vmhba{a}:C0:T{t}:L1", "state": "active" if t == 0 else "standby"}
                                   for a in (1, 2) for t in (0, 1)],
                         "datastores": ["rainbow-sr01-ds-01"]})
            lost = short == "esx11"
            rows.append({"host": h["name"], "device": "naa.600a098038314b6d2f5d4e7a4c6a3102", "display": "FC Disk",
                         "local": False, "states": ["degraded"] if lost else ["ok"],
                         "paths": [{"name": f"vmhba{a}:C0:T{t}:L2", "state": "dead" if lost and a == 2 else "active"}
                                   for a in (1, 2) for t in (0, 1)],
                         "datastores": ["rainbow-sr02-ds-02"]})
        return rows

    async def collect_network_hints(self):
        # Two uplinks per host to a pair of Arista ToR switches. esx11's
        # second NIC has no neighbour (LLDP off on that port).
        rows = []
        for i, h in enumerate(HOSTS):
            for n in (0, 1):
                switch = f"ks-tor-0{n + 1}"
                port = f"Ethernet{8 + i}/1"
                hint = None
                if not (h["name"].startswith("esx11") and n == 1):
                    hint = types.SimpleNamespace(
                        device=f"vmnic{n}",
                        connectedSwitchPort=None,
                        lldpInfo=types.SimpleNamespace(
                            chassisId="00:1c:73:aa:bb:0%d" % (n + 1), portId=port,
                            parameter=[
                                types.SimpleNamespace(key="System Name", value=switch),
                                types.SimpleNamespace(
                                    key="Port Description",
                                    value=(f"##Lenovo-{h['name'].split('.')[0]} 10G-Service-LACP-Port-{n + 1}"
                                           if n == 1 else port)),
                                types.SimpleNamespace(
                                    key="System Description",
                                    value=("Arista Networks EOS version 4.32.1F running on "
                                           "an Arista Networks DCS-7050SX3-48YC8")),
                            ]))
                rows.append({"host": h["name"],
                             "pnic": types.SimpleNamespace(
                                 device=f"vmnic{n}",
                                 linkSpeed=types.SimpleNamespace(speedMb=25000)),
                             "hint": hint})
        return rows

    async def collect_failed_tasks(self, hours, span=None):
        # The tasks that ended in error, as vmotion_tasks.task_row gives them, newest first: two failed migrations
        # (a vMotion that got no data over the vMotion network -- the showcase's F5 -- and a relocation refused for
        # space) and a failed snapshot, which is a failed task but no migration (2026-11-21).
        return [
            {"time": "2026-11-21 10:12 KST", "_when": datetime(2026, 11, 21, 1, 12, tzinfo=timezone.utc),
             "vm": "bvx-testvm00", "task": "VirtualMachine.migrate", "migration": True, "user": "VSPHERE.LOCAL\\Administrator",
             "error": "The vMotion failed because the destination host did not receive data from the source host on "
                      "the vMotion network. Please check your vMotion network settings and physical network "
                      "configuration.", "_key": "task-9012"},
            {"time": "2026-11-21 08:47 KST", "_when": datetime(2026, 11, 20, 23, 47, tzinfo=timezone.utc),
             "vm": "ks-llmtest3win", "task": "VirtualMachine.createSnapshot", "migration": False, "user": "backup@vsphere.local",
             "error": "An error occurred while saving the snapshot: Failed to quiesce the virtual machine.",
             "_key": "task-8990"},
            {"time": "2026-11-20 22:30 KST", "_when": datetime(2026, 11, 20, 13, 30, tzinfo=timezone.utc),
             "vm": "bvx-testvm01", "task": "VirtualMachine.relocate", "migration": True, "user": "시스템",
             "error": "Insufficient disk space on datastore 'rainbow-sr01-ds-01'.", "_key": "task-8871"},
        ]

    async def collect_host_info(self):
        # The one-call host read (host_info.py): CPU 20/40/10/30 %, memory
        # 60/30/50/70 % of 2 x 64-core, 512 GiB Lenovo SR650 V4 hosts.
        cpu = [26880, 53760, 13440, 40320]
        mem = [314572, 157286, 262144, 367001]
        hosts = []
        for i, h in enumerate(HOSTS):
            hosts.append({
                "name": h["name"], "_moid": h["moid"], "parent": Ref("domain-c8"),
                "vm": [Ref(v["moid"]) for v in VMS if v["host"] == h["moid"]],
                "runtime.connectionState": "connected", "runtime.powerState": "poweredOn",
                "runtime.inMaintenanceMode": False,
                "summary.quickStats": types.SimpleNamespace(overallCpuUsage=cpu[i], overallMemoryUsage=mem[i]),
                "summary.hardware": types.SimpleNamespace(
                    vendor="Lenovo", model="ThinkSystem SR650 V4", cpuModel="Intel(R) Xeon(R) 6530",
                    cpuMhz=2100, numCpuPkgs=2, numCpuCores=64, numCpuThreads=128, memorySize=512 * GIB),
                "summary.config.product": types.SimpleNamespace(
                    fullName=f"VMware ESXi {h['version']} build-{h['build']}", version=h["version"], build=h["build"]),
                "config.hyperThread": types.SimpleNamespace(available=True, active=True, config=True),
                "config.graphicsInfo": ([types.SimpleNamespace(vendorName="NVIDIA Corporation",
                                                               deviceName="NVIDIA L40S")] if i in (0, 2) else []),
            })
        return {"hosts": hosts,
                "vm_power": {v["moid"]: ("poweredOn" if v["power"] == "POWERED_ON" else "poweredOff") for v in VMS},
                "clusters": {"domain-c8": "rainbow-cluster", "domain-c9": "mgmt-cluster"}}

    async def collect_ip_owners(self):
        # The one-call read of ip_owner.py: the hosts' vmks as collect_vmkernel has them, 12 days up, and each running VM on
        # an address of its own (10.50.0.<i>), those with Tools running reporting it. bvx-testvm01 has a second NIC.
        ns = types.SimpleNamespace
        hosts = (await self.collect_host_info())["hosts"]
        for h in hosts:
            h["config.network.vnic"] = [ns(device=r["vmk"], spec=ns(ip=ns(ipAddress=r["ip"], ipV6Config=None)))
                                        for r in await self.collect_vmkernel() if r["host"] == h["name"]]
            h["runtime.bootTime"] = NOW - timedelta(days=12, hours=3)
            if h["summary.quickStats"] is not None:            # test_incident's host that is not responding has none
                h["summary.quickStats"].uptime = (12 * 24 + 3) * 3600
        vms = []
        for i, v in enumerate(VMS):
            on = v["power"] == "POWERED_ON"
            its = ([f"10.50.0.{i}"] + (["10.60.0.1", "fd00::60"] if i == 1 else [])) if on and v["tools"] == "toolsOk" else []
            vms.append({"name": v["name"], "_moid": v["moid"], "guest.net": [ns(ipAddress=[a], ipConfig=None) for a in its],
                        "guest.ipAddress": its[0] if its else None, "guest.toolsRunningStatus": "guestToolsRunning" if its else "guestToolsNotRunning",
                        "summary.quickStats": ns(uptimeSeconds=v["guest_up"] if its else None, overallCpuUsage=420 if on else 0,
                                                 guestMemoryUsage=1024 if on else 0, hostMemoryUsage=3072 if on else 0),
                        "summary.config.memorySizeMB": v["mem_mib"], "runtime.powerState": "poweredOn" if on else "poweredOff",
                        "runtime.connectionState": "connected", "runtime.bootTime": v["boot"], "runtime.maxCpuUsage": 2100 * v["cpu"],
                        "runtime.host": Ref(v["host"]), "config.template": False})
        return {"hosts": hosts, "vms": vms}

    async def collect_physical(self):
        # The uplink fixture above, each vmnic on the vDS (LLDP listen) as
        # uplink1/uplink2, plus esx09's vmnic2: cabled for later, link down,
        # on no switch (physical.py).
        rows = []
        clusters = ["rainbow-cluster", "mgmt-cluster"]      # mgmt-cluster is empty, as in the REST list
        for r in await self.collect_network_hints():
            n = int(r["pnic"].device[-1])
            rows.append(dict(r, hint_error="", cluster="rainbow-cluster", all_clusters=clusters, uses=[{
                "kind": "vds", "switch": "ks-mgmt-vds01", "uplink": f"uplink{n + 1}",
                "protocol": "lldp", "operation": "listen", "readable": True, "mtu": 9000}]))
        rows.append({"host": "esx09.rainbow.lab", "hint": None, "hint_error": "", "uses": [],
                     "cluster": "rainbow-cluster", "all_clusters": clusters,
                     "pnic": types.SimpleNamespace(device="vmnic2", linkSpeed=None)})
        return rows

    async def collect_pnic_health(self):
        # The same NICs as the two fixtures above, as pnic_health.raw_rows gives them: both uplinks of every host up
        # on the vDS, esx09's unused vmnic2 without a link. Counts over the last hour: esx10's vmnic1 took receive
        # errors (a bad cable or optic), esx08's vmnic0 dropped a few on receive, the rest are clean (2026-11-21).
        from vcenter_mcp import pnic_health
        rows = []
        for r in await self.collect_physical():
            dev = r["pnic"].device
            short = r["host"].split(".")[0]
            counters = {col: 0 for _, col in pnic_health.COUNTERS}
            if (short, dev) == ("esx10", "vmnic1"):
                counters.update(rx_errors=312, rx_drops=18)
            if (short, dev) == ("esx08", "vmnic0"):
                counters.update(rx_drops=57)
            speed = getattr(getattr(r["pnic"], "linkSpeed", None), "speedMb", None)
            rows.append({"host": r["host"], "vmnic": dev, "speed_mb": speed, "duplex": True if speed else None,
                         "driver": "i40en", "switches": [u["switch"] for u in r["uses"]],
                         "counters": counters, "window": 60, "counter_error": ""})
        return rows

    async def collect_map(self, kind, properties):
        if kind == "DistributedVirtualSwitch":
            return {d["moid"]: {"name": d["name"]} for d in DVS}
        if kind == "HostSystem":
            # esx08 and esx09 carry an A100 each; esx09 has no VM on it in
            # the vGPU fixture (ks-llmtest3/4/5 sit on host-3, host-0, host-1).
            gpu = {"host-0": ["grid_a100-20c", "grid_a100-40c"],
                   "host-2": ["grid_a100-20c", "grid_a100-40c"]}
            return {h["moid"]: {"name": h["name"], "_cluster": "rainbow-cluster",
                                **({"vm": [types.SimpleNamespace(name=v["name"]) for v in VMS
                                           if v["host"] == h["moid"]]}
                                   if "vm" in properties else {}),
                                **({"config.sharedPassthruGpuTypes": gpu[h["moid"]]}
                                   if h["moid"] in gpu and "config.sharedPassthruGpuTypes" in properties else {}),
                                **({"hardware.memorySize": 512 * 1024 ** 3, "hardware.cpuInfo": types.SimpleNamespace(numCpuPackages=2, numCpuCores=64),
                                    "runtime.connectionState": "connected"} if "hardware.memorySize" in properties else {})}
                    for h in HOSTS}
        if kind == "Datastore":
            return {s["moid"]: {"name": s["name"], **({"summary.type": s.get("type", "")} if "summary.type" in properties else {})}
                    for s in STORES}
        if kind == "Network":
            return {n["moid"]: {"name": n["name"]} for n in NETS}
        if kind == "ResourcePool":
            return {p["moid"]: {"name": p["name"]} for p in POOLS}
        if kind in ("VirtualMachine", "ClusterComputeResource"):
            rows = await self.collect(kind, ["name"])
            return {f"{kind}-{i}": {"name": r.get("name")} for i, r in enumerate(rows or [])}
        return {}


QUESTIONS = [
    (1, "bvx-testvm01의 CPU, 메모리, 디스크 총량, VMware Tools 상태를 한 번에 정리해줘", "bvx-testvm01"),
    (2, "bvx-testvm01은 어느 데이터스토어를 쓰고 네트워크는 어디에 붙어 있어?", "bvx-testvm01"),
    (3, "bvx-testvm01 전원 상태랑 게스트 OS, IP까지 알려줘", "bvx-testvm01"),
    (4, "bvx-testvm01 하드웨어 버전이랑 펌웨어, 디스크 구성을 같이 보여줘", "bvx-testvm01"),
    (5, "켜져 있는데 VMware Tools가 안 도는 VM 있어?", ""),
    (6, "Tools 미설치 VM들의 게스트 OS 보여줘", ""),
    (7, "Tools 버전이 오래된 VM 중에 켜져 있는 것만 골라줘", ""),
    (8, "스냅샷 있는 VM 이름이랑 며칠 됐는지 한 표로", ""),
    (9, "30일 넘은 스냅샷을 가진 VM 알려줘", ""),
    (10, "bvx-testvm01 스냅샷 있어?", "bvx-testvm01"),
    (11, "bvx-testvm01이 어느 호스트에서 돌고 있어?", "bvx-testvm01"),
    (12, "VM들이 어느 호스트에 몇 대씩 올라가 있는지 보여줘", ""),
    (13, "VM별 실제 디스크 사용량 알려줘", ""),
    (14, "실사용 용량이 가장 큰 VM 5개는?", ""),
    (15, "최근 30일 안에 생성된 VM 있어?", ""),
    (16, "하드웨어 버전이 오래된 VM 찾아줘", ""),
    (17, "ESXi 호스트별 버전이랑 연결 상태를 같이 보여줘", ""),
    (18, "이름에 test 들어간 VM들의 전원 상태까지 같이", ""),
    ("19a", "VM별 게스트 OS 보여줘", ""),
    ("19b", "VM별 호스트명과 IP 보여줘", ""),
    (20, "데이터스토어별 전체 용량과 여유 비율 보여줘", ""),
    (21, "여유 20% 미만 데이터스토어를 여유 적은 순으로", ""),
    (22, "클러스터별 DRS와 HA 설정을 한 표로", ""),
    (23, "이 vCenter 규모를 한눈에 알려줘", ""),
    (24, "호스트 대수, VM 대수, 데이터스토어 여유를 한 장으로 요약해줘", ""),
    (25, "켜진 VM과 꺼진 VM 대수, 그리고 Tools 미설치 대수까지", ""),
    (26, "메모리 상위 5개 VM이 각각 Tools가 도는지도", ""),
    (27, "여유가 가장 부족한 데이터스토어 3개와, 스냅샷 가진 VM 목록", ""),
    (28, "bvx-testvm01과 ks-llmtest3win을 나란히 비교해줘", ""),
    (29, "bvx-testvm01과 ks-llmtest3win 중에 뭐가 더 크게 잡혀 있어?", ""),
    (30, "클러스터 목록이랑 각 클러스터에 호스트가 몇 대인지", ""),
    (31, "호스트별로 VM이 몇 대 올라가 있고 그 호스트 버전은 뭐야?", ""),
    (32, "스냅샷도 있고 Tools도 없는 VM 찾아줘", ""),
    (33, "최근에 만든 VM들이 Tools는 깔려 있어?", ""),
    (34, "하드웨어 버전이 낮은 VM들이 어느 호스트에 있어?", ""),
    (35, "꺼진 VM 중 실사용 용량이 가장 큰 5개", ""),
    (36, "CPU 4개 이상이면서 꺼져 있는 VM 알려줘", ""),
    (37, "디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어", ""),
    (38, "데이터센터 아래 클러스터와 호스트 구성을 보여줘", ""),
    (39, "리소스 풀별로 VM이 어떻게 나뉘어 있어?", ""),
    (40, "포트그룹 목록이랑 각 포트그룹을 쓰는 VM 수", ""),
    ("40b", "여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록", ""),
    ("P1", "VM 목록 10개", ""),
    ("P2", "나머지 보여줘", ""),
    # multi-condition sentences ("~이면서", "~중에")
    ("M1", "메모리 16GB 이상이면서 꺼져 있는 VM", ""),
    ("M2", "켜져 있으면서 Tools가 안 도는 VM", ""),
    ("M3", "CPU 8개 이상인 VM 중 메모리가 가장 큰 3개", ""),
    ("M4", "꺼진 VM 중에 스냅샷 있는 것", ""),
    ("M5", "이름에 test 들어가면서 켜진 VM", ""),
    ("M6", "30일 넘은 스냅샷이 있으면서 꺼진 VM", ""),
    ("M7", "9월에 만들어진 VM들이 Tools는 깔려 있어?", ""),
    ("M8", "지난달 생성된 VM", ""),
    ("M9", "올해 만든 VM 중 꺼져 있는 것", ""),
    # vGPU (SDK device list; 2026-10-08)
    ("G1", "GPU 호스트별 VGPU 프로파일 할당 현황을 보여줘.", ""),
    ("G2", "어느 VM 에 어떤 vGPU 프로파일이 붙었는지 알려줘", ""),
    ("G3", "ks-llmtest4win 의 vGPU 프로파일은?", "ks-llmtest4win"),
    ("G4", "bvx-testvm01 에 GPU 있어?", "bvx-testvm01"),
    # time words stay with vCenter (2026-10-13)
    ("T1", "최근 24시간 안에 생성된 VM 있어?", ""),
    ("T2", "최신 VM 5개 보여줘", ""),
    ("T3", "실시간 VM 전원 상태 보여줘", ""),
]


def build(cap=1000):
    vim_client.AVAILABLE = True
    tools_module.VIM_AVAILABLE = True
    vim_client.vim = types.SimpleNamespace(
        VirtualMachine="VirtualMachine", HostSystem="HostSystem",
        Datastore="Datastore", Network="Network", ResourcePool="ResourcePool",
        DistributedVirtualSwitch="DistributedVirtualSwitch",
        DistributedVirtualPortgroup="DistributedVirtualPortgroup",
        ClusterComputeResource="ClusterComputeResource", Folder="Folder", Datacenter="Datacenter")
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p",
                 max_response_chars=cap, enable_vim=True, lean_tools=True,
                 turn_memory="global")
    svc = ToolService(cfg, index, Rest())
    svc.vim = Vim()
    return svc


def first_lines(text, n=2):
    return " / ".join(str(text).split("\n")[2:2 + n])


async def main(verbose=False):
    svc = build()
    cap = svc.config.max_response_chars
    bad = 0
    for number, sentence, name in QUESTIONS:
        try:
            out = slim_result(await svc.query(request=sentence, name=name, limit=15))
        except Exception as exc:                       # noqa: BLE001
            print(f"[{number}] EXCEPTION {exc!r}")
            bad += 1
            continue
        size = wire_len(out)
        data = out.get("data")
        has_table = (isinstance(data, dict) and data.get("_format") == "markdown") \
            or bool(out.get("table")) or (isinstance(data, dict) and "vm" in data) \
            or (isinstance(data, dict) and not data.get("_format"))
        rows = row_count(data) if not out.get("table") else out["table"].count("\n") - 1
        used = out.get("used") or {}
        via = used.get("source") or used.get("query") or used.get("op_id") or "?"
        flag = ""
        if out.get("error"):
            flag = f"ERROR {out.get('error')}: {str(out.get('detail'))[:70]}"
        elif size > cap:
            flag = f"OVER CAP {size}>{cap}"
        elif not has_table and not out.get("headline"):
            flag = "NO TABLE/HEADLINE"
        elif rows == 0 and not out.get("headline") and not (
                isinstance(data, dict) and data.get("name")):
            flag = "EMPTY"
        if flag:
            bad += 1
        head = (out.get("headline") or "")[:60]
        print(f"[{number}] {'!! ' + flag if flag else 'ok '} {size:4d}ch rows={rows:<3} "
              f"via={via:<28} {head}")
        if verbose or flag:
            body = data.get("table") if isinstance(data, dict) and "table" in data else \
                out.get("table") or json.dumps(data, ensure_ascii=False)[:300]
            print("      " + str(body).replace("\n", "\n      ")[:700])
    print(f"\n{len(QUESTIONS)} questions, {bad} flagged")
    return bad


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(main("-v" in sys.argv)) else 0)
