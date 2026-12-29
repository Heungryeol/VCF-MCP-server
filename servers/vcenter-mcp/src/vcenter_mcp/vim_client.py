"""vSphere SDK(pyVmomi) 경로 — REST가 답할 수 없는 전수 속성 질의 전용.

vCenter REST API의 VM 목록은 이름, 전원 상태, CPU, 메모리만 돌려준다. Tools 상태나
스냅샷은 VM 하나씩 별도 엔드포인트로만 조회되므로, "Tools 미설치 VM"이나
"30일 넘은 스냅샷" 같은 질문은 REST로는 VM 수만큼 호출해야 답할 수 있다.

pyVmomi의 PropertyCollector는 같은 정보를 한 번의 왕복으로 가져온다. 그래서 이
모듈은 REST를 대체하지 않고, REST가 구조적으로 못 하는 질문만 맡는다.

pyVmomi가 없거나 VC_ENABLE_VIM 이 꺼져 있으면 이 경로는 통째로 비활성이고,
서버는 기존과 동일하게 동작한다.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import ssl
import time
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import asked_plainly, pnic_health, snapshot_ask, uplinks, vm_age, vm_conditions, vm_counts, vm_dropped, vm_scope
from .vc_client import scrub_text
from .objname import first_label

log = logging.getLogger("vcenter_mcp.vim")


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


# vSAN CMMDS role read (2026-11-19): how many hosts are asked at once, and the seconds the whole read may
# take -- under the agent's tool timeout, and short of a hung hostd holding the answer (review R1-7).
CMMDS_WORKERS = max(1, int(_env_number("VC_CMMDS_WORKERS", 5)))   # "0.5" floored to 0 workers (A, #737)
CMMDS_BUDGET = _env_number("VC_CMMDS_BUDGET", 20.0)

try:                                        # 배포 환경에만 있을 수 있다
    from pyVim.connect import SmartConnect, Disconnect
    from pyVmomi import vim
    AVAILABLE = True
except Exception:                           # noqa: BLE001
    SmartConnect = Disconnect = None        # type: ignore
    vim = None                              # type: ignore
    AVAILABLE = False


class VimUnavailable(RuntimeError):
    """pyVmomi 경로를 쓸 수 없을 때.

    Raised when the pyVmomi path cannot be used because the SDK is
    missing or that path is disabled.
    """


# --------------------------------------------------------------- 접속
class VimClient:
    """pyVmomi 연결을 하나 유지하고, 속성 조회를 스레드에서 실행한다.

    pyVmomi는 동기 라이브러리다. 이벤트 루프를 막지 않도록 모든 호출을
    asyncio.to_thread 로 넘긴다.

    Holds one pyVmomi connection and runs every property query in a
    worker thread, so the event loop is never blocked.
    """

    def __init__(self, config):
        """Store the config and prepare the lazily created connection.

        Args:
            config: Server config supplying vc_host, vc_user, vc_password,
                vc_verify_ssl and vc_ca_bundle for the SDK connection.
        """
        self.config = config
        self._si = None
        self._lock = asyncio.Lock()

    # -- 연결 ---------------------------------------------------------
    def _connect_blocking(self):
        """Open a pyVmomi connection; blocking, so call it from a thread.

        The SSL context follows the config: unverified when vc_verify_ssl
        is off, otherwise a default context using vc_ca_bundle when set.

        Returns:
            The connected pyVmomi ServiceInstance.
        """
        context = None
        if not self.config.vc_verify_ssl:
            context = ssl._create_unverified_context()
        elif self.config.vc_ca_bundle:
            context = ssl.create_default_context(cafile=self.config.vc_ca_bundle)
        return SmartConnect(
            host=self.config.vc_host,
            user=self.config.vc_user,
            pwd=self.config.vc_password,
            sslContext=context,
        )

    async def _service_instance(self):
        """Return a live ServiceInstance, reconnecting if the session died.

        Returns:
            The cached ServiceInstance, or a freshly connected one.

        Raises:
            VimUnavailable: If pyVmomi is not installed.
        """
        if not AVAILABLE:
            raise VimUnavailable(
                "pyVmomi is not installed. Install it on the server, or set "
                "VC_ENABLE_VIM=false to disable this path."
            )
        async with self._lock:
            if self._si is not None:
                try:                        # 세션이 살아 있는지 값싸게 확인
                    await asyncio.to_thread(lambda: self._si.CurrentTime())
                    return self._si
                except Exception:           # noqa: BLE001
                    log.info("vim session expired, reconnecting")
                    self._si = None
            self._si = await asyncio.to_thread(self._connect_blocking)
            return self._si

    async def close(self) -> None:
        """Disconnect the held session, ignoring errors, and forget it."""
        if self._si is not None and Disconnect is not None:
            try:
                await asyncio.to_thread(Disconnect, self._si)
            except Exception:               # noqa: BLE001
                pass
            self._si = None

    # -- 속성 조회 -----------------------------------------------------
    def _collect_blocking(self, si, kind, properties: List[str]) -> List[Dict[str, Any]]:
        """한 종류의 객체에서 지정한 속성만 한 번에 가져온다.

        Runs one PropertyCollector sweep over every object of one type,
        following the continuation token until the result is exhausted.

        Args:
            si: Connected ServiceInstance to query.
            kind: vim managed object type to sweep, e.g. vim.VirtualMachine.
            properties: Property paths to fetch, e.g. "guest.toolsStatus".

        Returns:
            One row per object: the requested property paths as keys, plus
            "_moid" holding the managed object id.
        """
        content = si.RetrieveContent()
        view = content.viewManager.CreateContainerView(
            content.rootFolder, [kind], True)
        try:
            traversal = vim.PropertyCollector.TraversalSpec(
                name="toView", path="view", skip=False,
                type=vim.view.ContainerView)
            obj_spec = vim.PropertyCollector.ObjectSpec(
                obj=view, skip=True, selectSet=[traversal])
            prop_spec = vim.PropertyCollector.PropertySpec(
                type=kind, all=False, pathSet=properties)
            filter_spec = vim.PropertyCollector.FilterSpec(
                objectSet=[obj_spec], propSet=[prop_spec])

            rows: List[Dict[str, Any]] = []
            options = vim.PropertyCollector.RetrieveOptions()
            result = content.propertyCollector.RetrievePropertiesEx(
                specSet=[filter_spec], options=options)
            while result is not None:
                for obj in result.objects:
                    row: Dict[str, Any] = {}
                    for prop in obj.propSet or []:
                        row[prop.name] = prop.val
                    row["_moid"] = obj.obj._moId
                    rows.append(row)
                token = getattr(result, "token", None)
                if not token:
                    break
                result = content.propertyCollector.ContinueRetrievePropertiesEx(
                    token=token)
            return rows
        finally:
            try:
                view.Destroy()
            except Exception:               # noqa: BLE001
                pass

    async def collect(self, kind, properties: List[str]) -> List[Dict[str, Any]]:
        """Run one property sweep in a worker thread.

        Args:
            kind: vim managed object type to sweep.
            properties: Property paths to fetch for each object.

        Returns:
            One row per object: the requested paths, plus "_moid".
        """
        si = await self._service_instance()
        return await asyncio.to_thread(self._collect_blocking, si, kind, properties)

    def _map_blocking(self, si, kind, properties: List[str]) -> Dict[str, Dict[str, Any]]:
        """moid 로 찾을 수 있는 참조 표를 만든다.

        `parent.name` 은 pyVmomi 가 그 자리에서 서버에 한 번 더 물어보는
        속성이다. 호스트 수만큼이라 양은 적지만, 반드시 이 스레드 안에서
        끝내야 이벤트 루프가 멈추지 않는다.

        Args:
            si: Connected ServiceInstance to query.
            kind: vim managed object type to sweep.
            properties: Property paths to fetch; "name" and "parent" are
                the ones read back out.

        Returns:
            Mapping of moid to {"name": ...}, plus "_cluster" holding the
            parent's name when a "parent" reference was fetched.
        """
        table: Dict[str, Dict[str, Any]] = {}
        for row in self._collect_blocking(si, kind, properties):
            entry: Dict[str, Any] = {"name": row.get("name") or ""}
            parent = row.get("parent")
            if parent is not None:
                try:
                    entry["_cluster"] = parent.name
                except Exception:           # noqa: BLE001
                    entry["_cluster"] = ""
            # Any other fetched path rides along under its own name
            # ("config.sharedPassthruGpuTypes" for the vGPU query).
            for path in properties:
                if path not in ("name", "parent") and path in row:
                    entry[path] = row.get(path)
            table[row.get("_moid") or ""] = entry
        return table

    # -- 업링크 이웃(LLDP/CDP) ----------------------------------------
    def _network_hints_blocking(self, si) -> List[Dict[str, Any]]:
        """Every host's physical NICs with what the upstream switch says.

        QueryNetworkHint is a method on the host's network system, not a
        property, so it cannot ride the collector sweep. One call per host
        (four in the lab) is cheap.

        Returns:
            One raw row per (host, vmnic): host name, the pnic object, the
            matching hint (or None).
        """
        content = si.RetrieveContent()
        view = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.HostSystem], True)
        rows: List[Dict[str, Any]] = []
        try:
            for host in view.view:
                try:
                    pnics = list(host.config.network.pnic or [])
                except Exception:               # noqa: BLE001
                    pnics = []
                hints: Dict[str, Any] = {}
                unread = False
                try:
                    for hint in host.configManager.networkSystem.QueryNetworkHint() or []:
                        hints[getattr(hint, "device", "")] = hint
                except Exception as exc:        # noqa: BLE001
                    unread = True
                    log.info("network hints unavailable on %s: %s", host.name, exc)
                for pnic in pnics:
                    # Not read is not "no neighbour": the table says which (uplinks.said).
                    rows.append({"host": host.name, "pnic": pnic, "unread": unread,
                                 "hint": hints.get(getattr(pnic, "device", ""))})
        finally:
            try:
                view.Destroy()
            except Exception:                   # noqa: BLE001
                pass
        return rows

    async def collect_network_hints(self) -> List[Dict[str, Any]]:
        """Run the LLDP/CDP neighbour read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._network_hints_blocking, si)

    def _vmkernel_blocking(self, si) -> List[Dict[str, Any]]:
        """Every host's VMkernel adapters: port group / vDS, IP, MTU, netstack
        and the services bound to each (issue #18, showcase F5).

        The vmk list is a host property (config.network.vnic); the service
        binding is another (config.virtualNicManagerInfo); a vDS port group
        is only a key on the vmk, so the distributed port groups and
        switches are read once to name them and to carry the switch MTU.

        Returns:
            One row per (host, vmk) with plain values -- no vim objects, so
            the shaping is testable without pyVmomi.
        """
        content = si.RetrieveContent()
        dvpg: Dict[str, Dict[str, str]] = {}
        dvs_by_uuid: Dict[str, Dict[str, Any]] = {}
        view = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.DistributedVirtualSwitch], True)
        try:
            for sw in view.view:
                uuid = str(_val(sw, "uuid") or _val(sw, "summary", "uuid") or "")
                entry = {"name": str(getattr(sw, "name", "") or ""), "mtu": _val(sw, "config", "maxMtu", default=None)}
                dvs_by_uuid[uuid] = entry
                for pg in (getattr(sw, "portgroup", None) or []):
                    dvpg[str(getattr(pg, "key", "") or "")] = {"name": str(getattr(pg, "name", "") or ""),
                                                               "switch": entry["name"]}
        except Exception as exc:                # noqa: BLE001
            log.info("distributed switches unavailable: %s", exc)
        finally:
            try:
                view.Destroy()
            except Exception:                   # noqa: BLE001
                pass
        view = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.HostSystem], True)
        rows: List[Dict[str, Any]] = []
        try:
            for host in view.view:
                try:
                    vnics = list(host.config.network.vnic or [])
                except Exception as exc:        # noqa: BLE001
                    log.info("vmkernel adapters unavailable on %s: %s", host.name, exc)
                    continue
                services: Dict[str, List[str]] = {}
                try:
                    for cfg in (_val(host, "config", "virtualNicManagerInfo", "netConfig", default=None) or []):
                        kind = str(getattr(cfg, "nicType", "") or "")
                        for sel in (getattr(cfg, "selectedVnic", None) or []):
                            # "management.key-vim.host.VirtualNic-vmk0"
                            dev = str(sel).rsplit("-", 1)[-1]
                            services.setdefault(dev, []).append(kind)
                except Exception as exc:        # noqa: BLE001
                    log.info("vnic manager info unavailable on %s: %s", host.name, exc)
                for v in vnics:
                    dev = str(getattr(v, "device", "") or "")
                    spec = getattr(v, "spec", None)
                    dport = _val(spec, "distributedVirtualPort", default=None)
                    pg_key = str(_val(dport, "portgroupKey") or "")
                    sw_uuid = str(_val(dport, "switchUuid") or "")
                    named = dvpg.get(pg_key, {})
                    switch = named.get("switch") or dvs_by_uuid.get(sw_uuid, {}).get("name", "")
                    rows.append({
                        "host": host.name, "vmk": dev,
                        "portgroup": named.get("name") or str(getattr(v, "portgroup", "") or "") or pg_key,
                        "switch": switch or ("vSwitch" if getattr(v, "portgroup", "") else ""),
                        **_vmk_address(spec),
                        "mtu": _val(spec, "mtu", default=None),
                        "netstack": str(_val(spec, "netStackInstanceKey") or ""),
                        "services": list(services.get(dev, [])),
                        "switch_mtu": dvs_by_uuid.get(sw_uuid, {}).get("mtu") if sw_uuid else None,
                    })
        finally:
            try:
                view.Destroy()
            except Exception:                   # noqa: BLE001
                pass
        return rows

    async def collect_vmkernel(self) -> List[Dict[str, Any]]:
        """Run the VMkernel adapter read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._vmkernel_blocking, si)

    def _host_certs_blocking(self, si) -> List[Dict[str, Any]]:
        """Every host's own TLS certificate: subject, issuer, validity, status.

        "ESXi 호스트 인증서 만료일 보여줘" was answered with the vCenter Machine
        SSL certificate (the pinned route) on 159 (ops200 #20, 2026-10-30):
        no sweep read the hosts' certificates. The REST API has none for
        them; the SDK's HostCertificateManager.certificateInfo does (one
        read per host, a dozen hosts take well under a second).

        Returns:
            One row per host with plain values; a host whose manager is
            unreadable keeps a row with the error, not a silent gap.
        """
        content = si.RetrieveContent()
        rows: List[Dict[str, Any]] = []
        view = content.viewManager.CreateContainerView(content.rootFolder, [vim.HostSystem], True)
        try:
            hosts = list(view.view)
        finally:
            try:
                view.Destroy()
            except Exception:                   # noqa: BLE001
                pass
        for host in hosts:
            row: Dict[str, Any] = {"host": str(getattr(host, "name", "") or "")}
            try:
                info = _val(host, "configManager", "certificateManager", "certificateInfo", default=None)
                row.update(subject=str(getattr(info, "subject", "") or ""),
                           issuer=str(getattr(info, "issuer", "") or ""),
                           not_before=getattr(info, "notBefore", None),
                           not_after=getattr(info, "notAfter", None),
                           status=str(getattr(info, "status", "") or ""))
            except Exception as exc:            # noqa: BLE001
                # Scrubbed and clipped: this text is a cell of the answer (#764 K-57, review R805-3).
                row["error"] = scrub_text(exc, self.config.vc_user, self.config.vc_password)
            rows.append(row)
        return rows

    async def collect_host_certs(self) -> List[Dict[str, Any]]:
        """Run the host certificate read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._host_certs_blocking, si)

    def _storage_paths_blocking(self, si) -> List[Dict[str, Any]]:
        """Every host's storage devices with the state of each path to them.

        "스토리지 경로 상태 보여줘" was answered with the datastore list and "esx08 multipath 상태" with a
        VM list (2026-11-21): nothing read the paths, so an APD or a lost path was known from the log
        patterns alone. The paths are a host property (config.storageDevice.multipathInfo), the
        device's own state another (scsiLun[].operationalState), and the datastore a device backs is
        the VMFS extent list (config.fileSystemVolume.mountInfo). One PropertyCollector sweep for those
        paths alone (the first version walked host.config twice per host, the whole HostConfigInfo each
        time; Q774-9), with the connection state beside them.

        Returns:
            One raw row per (host, disk device) with plain values (storage_path_raw); a host whose
            storage information is not returned keeps a row with the error, not a silent gap.
        """
        from types import SimpleNamespace
        rows: List[Dict[str, Any]] = []
        for h in self._collect_blocking(si, vim.HostSystem, STORAGE_PATH_PROPS):
            name, state = str(h.get("name") or ""), str(h.get("runtime.connectionState") or "")
            luns, multi = h.get("config.storageDevice.scsiLun"), h.get("config.storageDevice.multipathInfo")
            if luns is None and multi is None:
                # A host vCenter cannot reach has no config at all: said, not skipped.
                rows.append({"host": name,
                             "error": f"storage information not returned (connection state: {state or 'unknown'})"})
                continue
            try:
                found = storage_path_raw(name, SimpleNamespace(scsiLun=luns, multipathInfo=multi),
                                         h.get("config.fileSystemVolume.mountInfo") or [])
            except Exception as exc:            # noqa: BLE001
                rows.append({"host": name, "error": scrub_text(exc, self.config.vc_user, self.config.vc_password) or type(exc).__name__})
                continue
            if state and state != "connected":
                # vCenter still holds what the host last sent: shown, and said to be that (Q774-9).
                found = [dict(r, stale=state) for r in found]
            rows.extend(found)
        return rows

    async def collect_storage_paths(self) -> List[Dict[str, Any]]:
        """Run the storage path read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._storage_paths_blocking, si)

    def _cluster_names_blocking(self, si) -> Dict[str, str]:
        """moid -> cluster name, one sweep. `parent.name` on each host is a round trip per host
        (see _map_blocking); the cluster list is one call however many hosts there are."""
        return {str(r.get("_moid") or ""): str(r.get("name") or "")
                for r in self._collect_blocking(si, vim.ClusterComputeResource, ["name"])}

    def _vsan_fault_domains_blocking(self, si) -> List[Dict[str, Any]]:
        """Every host's vSAN fault domain and cluster (sweep A, 2026-11-02).

        The fault domain is a host property (config.vsanHostConfig.faultDomainInfo),
        not a cluster one, and the REST API has nothing for vSAN at all. A host
        with vSAN off, or one whose vsanHostConfig the collector did not return,
        keeps its row with blanks so the caller can say "unknown" rather than
        "no fault domain". The cluster's architecture (ESA or OSA) decides what
        RAID-5 needs (QA F5): configurationEx.vsanEsaEnabled on vSphere 8+,
        None when this vCenter does not report it -- the headline then says
        which rule it used instead of guessing.

        Returns:
            One row per host with plain values: host, cluster, vsan (True/False/None),
            fault_domain, connection_state, esa (True/False/None).
        """
        clusters: Dict[str, Dict[str, Any]] = {}
        for c in self._collect_blocking(si, vim.ClusterComputeResource, ["name", "configurationEx"]):
            cfg = c.get("configurationEx")
            esa = getattr(cfg, "vsanEsaEnabled", None) if cfg is not None else None
            clusters[str(c.get("_moid") or "")] = {"name": str(c.get("name") or ""),
                                                    "esa": bool(esa) if isinstance(esa, bool) else None}
        rows: List[Dict[str, Any]] = []
        for r in self._collect_blocking(si, vim.HostSystem,
                                        ["name", "parent", "config.vsanHostConfig", "runtime.connectionState"]):
            parent = r.get("parent")
            moid = getattr(parent, "_moId", None) if parent is not None else None
            cfg = r.get("config.vsanHostConfig")
            enabled = getattr(cfg, "enabled", None) if cfg is not None else None
            cluster = clusters.get(str(moid or ""), {})
            rows.append({"host": str(r.get("name") or ""),
                         "cluster": cluster.get("name", ""),
                         "vsan": bool(enabled) if isinstance(enabled, bool) else None,
                         "fault_domain": str(_val(cfg, "faultDomainInfo", "name") or ""),
                         "connection_state": str(r.get("runtime.connectionState") or ""),
                         "esa": cluster.get("esa")})
        return rows

    async def collect_vsan_fault_domains(self) -> List[Dict[str, Any]]:
        """Run the vSAN fault domain read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._vsan_fault_domains_blocking, si)

    def _vsan_cmmds_blocking(self, si) -> List[Dict[str, Any]]:
        """Each vSAN host's CMMDS role -- master, backup or agent -- as the host itself reports it.

        "vSAN CMMDS 마스터 누구야" had no answer (admin, 159 2026-11-19): the role lives on the host,
        not in any vCenter property. HostVsanSystem.QueryHostStatus() is the API behind
        `esxcli vsan cluster get` (Local Node State / Sub-Cluster Member UUIDs); vCenter forwards it to
        the host, so a host vCenter cannot reach (notResponding, disconnected) is not asked and keeps
        its row with the reason -- never a guessed role. Each host answers for itself, so two hosts
        saying "master" in one cluster is what a partition looks like, and the master's member list
        says who is in its sub-cluster even when vCenter has lost a host (vSAN's network is not the
        management one).

        The hosts are asked side by side (CMMDS_WORKERS at a time) under one deadline (CMMDS_BUDGET):
        the session has no socket timeout, and a "connected" host whose hostd hangs held the whole
        answer when they were asked one by one (review R1-7). A host still unanswered at the deadline
        keeps its row as a timeout; its call is left to finish in the background.

        A host whose vsanHostConfig did not come back (a disconnected host may not carry it) in a
        cluster with vSAN on keeps a row saying so: dropping it turned the master's member entry for
        it into an unnamed UUID (review R1-8).

        Returns:
            One row per vSAN host: host, cluster, connection_state, node_uuid, role, health,
            members (the member UUIDs this host sees), error.
        """
        clusters: Dict[str, Tuple[str, bool]] = {}
        for c in self._collect_blocking(si, vim.ClusterComputeResource, ["name", "configurationEx"]):
            on = _val(c.get("configurationEx"), "vsanConfigInfo", "enabled", default=None)
            clusters[str(c.get("_moid") or "")] = (str(c.get("name") or ""), on is True)
        rows: List[Dict[str, Any]] = []
        asks: List[Tuple[Dict[str, Any], Any]] = []
        for r in self._collect_blocking(si, vim.HostSystem, ["name", "parent", "config.vsanHostConfig",
                                                             "runtime.connectionState", "configManager.vsanSystem"]):
            cfg = r.get("config.vsanHostConfig")
            parent = r.get("parent")
            cluster, cluster_vsan = clusters.get(str(getattr(parent, "_moId", "") or ""), ("", False))
            enabled = getattr(cfg, "enabled", None) if cfg is not None else None
            if enabled is not True and not (enabled is None and cluster_vsan):
                continue                        # not a vSAN host: no CMMDS role to have
            state = str(r.get("runtime.connectionState") or "")
            row: Dict[str, Any] = {"host": str(r.get("name") or ""), "cluster": cluster, "connection_state": state,
                                   "node_uuid": str(_val(cfg, "clusterInfo", "nodeUuid") or ""),
                                   "role": "", "health": "", "members": []}
            rows.append(row)
            if state and state != "connected":
                row["error"] = f"vCenter 연결 {state}"
            elif enabled is None:
                row["error"] = "vSAN 설정을 읽지 못함"
            elif r.get("configManager.vsanSystem") is None:
                row["error"] = "vSAN 시스템을 읽지 못함"
            else:
                asks.append((row, r["configManager.vsanSystem"]))
        if asks:
            self._ask_cmmds(asks)
        return rows

    @staticmethod
    def _ask_cmmds(asks: List[Tuple[Dict[str, Any], Any]]) -> None:
        """Ask each host's vsanSystem, CMMDS_WORKERS at a time, all within CMMDS_BUDGET seconds.

        Daemon threads, not a ThreadPoolExecutor: an executor's workers are joined at exit, so a hung
        hostd kept `systemctl restart` waiting until its timeout and left one thread per question (A, #737).
        A call still running at the deadline is left to end in the background and says "N초 안에 답 없음";
        one that never got a slot says "시간이 다 돼 묻지 못함" -- never "no answer" for a call not made."""
        slots = threading.BoundedSemaphore(CMMDS_WORKERS)
        deadline = time.monotonic() + CMMDS_BUDGET
        results: Dict[int, Tuple[str, Any]] = {}
        started: set = set()

        def ask(i: int, system: Any) -> None:
            if not slots.acquire(timeout=max(0.0, deadline - time.monotonic())):
                return
            try:
                if time.monotonic() >= deadline:
                    return
                started.add(i)
                try:
                    results[i] = ("ok", system.QueryHostStatus())
                except Exception as exc:        # noqa: BLE001 - one host's failure keeps the others
                    results[i] = ("error", exc)
            finally:
                slots.release()

        threads = [threading.Thread(target=ask, args=(i, system), daemon=True, name=f"cmmds-{i}")
                   for i, (_row, system) in enumerate(asks)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=max(0.0, deadline - time.monotonic()))
        for i, (row, _system) in enumerate(asks):
            got = results.get(i)
            if got is None:
                row["error"] = f"{CMMDS_BUDGET:g}초 안에 답 없음" if i in started else "시간이 다 돼 묻지 못함"
            elif got[0] == "error":
                row["error"] = str(getattr(got[1], "msg", "") or got[1])[:120]
            else:
                status = got[1]
                row.update(role=str(_val(status, "nodeState", "state") or ""),
                           health=str(getattr(status, "health", "") or ""),
                           members=[str(m) for m in (getattr(status, "memberUuid", None) or [])])
                row["node_uuid"] = row["node_uuid"] or str(getattr(status, "nodeUuid", "") or "")

    async def collect_vsan_cmmds(self) -> List[Dict[str, Any]]:
        """Run the vSAN CMMDS role read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._vsan_cmmds_blocking, si)

    def _host_builds_blocking(self, si) -> List[Dict[str, Any]]:
        """Every host's ESXi product line and vCenter's own (sweep D, 2026-11-02).

        The host rows are the host_builds property sweep with the cluster name
        resolved; vCenter's version and build come from ServiceInstance.content.about,
        which no host property carries, as one more row flagged `_vcenter` so the
        shaping can tell it from a host.

        Returns:
            Plain rows: name, product, version, build, connection_state, cluster
            -- and the vCenter row last.
        """
        clusters = self._cluster_names_blocking(si)
        rows: List[Dict[str, Any]] = []
        for r in self._collect_blocking(si, vim.HostSystem, HOST_BUILD_PROPS):
            parent = r.get("parent")
            moid = getattr(parent, "_moId", None) if parent is not None else None
            rows.append({"name": str(r.get("name") or ""),
                         "product": str(r.get("config.product.fullName") or ""),
                         "version": str(r.get("config.product.version") or ""),
                         "build": str(r.get("config.product.build") or ""),
                         "connection_state": str(r.get("runtime.connectionState") or ""),
                         "cluster": clusters.get(str(moid or ""), "")})
        about = _val(si, "content", "about", default=None)
        rows.append({"_vcenter": True, "name": str(getattr(self.config, "vc_host", "") or "vCenter"),
                     "product": str(getattr(about, "fullName", "") or ""),
                     "version": str(getattr(about, "version", "") or ""),
                     "build": str(getattr(about, "build", "") or ""),
                     "connection_state": "", "cluster": ""})
        return rows

    async def collect_host_builds(self) -> List[Dict[str, Any]]:
        """Run the host/vCenter build read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._host_builds_blocking, si)

    @staticmethod
    def _read_login_events(si, ids, begin: datetime, end: datetime) -> Tuple[List[Any], str, str]:
        """(events, which end the cap cut -- "" none, "oldest", "unknown" --, error) of one read of the event store."""
        content = si.RetrieveContent()
        spec = vim.event.EventFilterSpec()
        spec.time = vim.event.EventFilterSpec.ByTime(beginTime=begin.astimezone(timezone.utc), endTime=end.astimezone(timezone.utc))
        spec.eventTypeId = list(ids)
        events: List[Any] = []
        try:
            collector = content.eventManager.CreateCollectorForEvents(spec)
            try:
                collector.SetCollectorPageSize(min(LOGIN_EVENT_CAP, 1000))
                page = list(getattr(collector, "latestPage", None) or [])
                events.extend(page)
                # Older pages until the cap; the collector reads from the newest end.
                while page and len(events) < LOGIN_EVENT_CAP:
                    page = list(collector.ReadPreviousEvents(LOGIN_EVENT_CAP - len(events)) or [])
                    events.extend(page)
                return events, "oldest" if len(events) >= LOGIN_EVENT_CAP else "", ""
            finally:
                try:
                    collector.DestroyCollector()
                except Exception:               # noqa: BLE001
                    pass
        except Exception as exc:                # noqa: BLE001
            log.info("event collector unavailable (%s); falling back to QueryEvents", exc)
            spec.maxCount = LOGIN_EVENT_CAP
            try:
                events = list(content.eventManager.QueryEvents(spec) or [])
            except Exception as exc2:           # noqa: BLE001
                return [], "", f"{type(exc2).__name__}: {exc2}"
            return events, "unknown" if len(events) >= LOGIN_EVENT_CAP else "", ""

    def _login_events_blocking(self, si, hours: int, span: Optional[Tuple[datetime, datetime]] = None,
                               failures: bool = False) -> List[Dict[str, Any]]:
        """Login, login-failure and account-lockout events of the last `hours`, or of `span`
        (sweep F, 2026-11-02): "bxadm@… 인증 실패·잠김" is answered from vCenter's
        own event store, which the REST API does not expose.

        One read filtered by time and by event type id. The ids are the ones
        vCenter and ESXi document for sessions and lockouts; an id this vCenter
        never emits simply returns nothing, so the caller's note names the ids
        asked for rather than claiming every kind was seen. The read goes
        through an event collector from its latest page backwards, so a busy
        vCenter (automation logs in every minute) gives the NEWEST
        LOGIN_EVENT_CAP events and the cut is known to be at the old end. When
        the collector cannot be created, QueryEvents with maxCount is the
        fallback -- its cut side is not documented (QA F9), and the row flag
        says so (`_capped` = "oldest" or "unknown").

        `failures`: the sentence asks for failures and lockouts only. A login a minute is 10,080 in a week, and the cap
        left the last sixteen hours of it: a failure before them was read as none. So when the cap cut the read, it is
        made once more without the successful logins -- at most one collector more, whatever the window.

        Returns:
            Plain rows, newest first: time (user's zone), user, ip, host (the
            ESXi host the event names, "" for vCenter's own), kind
            (실패/잠김/로그인), message (80 chars), event_type (the type id);
            [{"_error": ...}] when the event manager refused the query.
        """
        now = datetime.now(timezone.utc)
        begin, end = span or (now - timedelta(hours=hours), now)
        events, capped, error = self._read_login_events(si, LOGIN_EVENT_IDS, begin, end)
        if error:
            return [{"_error": error}]
        if capped and failures:
            only, cut, error = self._read_login_events(
                si, [i for i in LOGIN_EVENT_IDS if login_event_kind(i) != "로그인"], begin, end)
            if not error:
                events, capped = only, cut
        rows: List[Dict[str, Any]] = []
        for ev in events:
            type_id = str(getattr(ev, "eventTypeId", "") or "") or type(ev).__name__.split(".")[-1]
            message = str(getattr(ev, "fullFormattedMessage", "") or "")
            user = str(getattr(ev, "userName", "") or "")
            if not user:
                # SSO EventEx rows name the account in the message only.
                found = re.search(r"[\w.-]+@[\w.-]+", message)
                user = found.group(0) if found else ""
            ip = str(getattr(ev, "ipAddress", "") or "")
            if not ip:
                for arg in (getattr(ev, "arguments", None) or []):
                    if "ip" in str(getattr(arg, "key", "")).lower():
                        ip = str(getattr(arg, "value", "") or "")
                        break
            rows.append({"time": _local_stamp(getattr(ev, "createdTime", None)),
                         "_when": getattr(ev, "createdTime", None),
                         "user": user, "ip": ip, "host": str(_val(ev, "host", "name") or ""),
                         "kind": login_event_kind(type_id),
                         "message": message[:80], "event_type": type_id})
        rows.sort(key=lambda r: (r["_when"] is None, r["_when"] or datetime.min.replace(tzinfo=timezone.utc)),
                  reverse=True)
        for r in rows:
            r.pop("_when", None)
        if capped and rows:
            rows[0]["_capped"] = capped
        return rows

    async def collect_login_events(self, request: str = "") -> List[Dict[str, Any]]:
        """Run the login-event read in a worker thread, over the window the sentence names."""
        si = await self._service_instance()
        hours, span, _said = login_window(request)
        return await asyncio.to_thread(self._login_events_blocking, si, hours, span, asks_login_failures(request))

    async def collect_failed_tasks(self, hours: int, span: Optional[Tuple[datetime, datetime]] = None) -> List[Dict[str, Any]]:
        """The tasks that ended in error in the last `hours`, or in `span` (vmotion_tasks.py), read in a worker thread."""
        from .vmotion_tasks import collect_blocking
        si = await self._service_instance()
        return await asyncio.to_thread(collect_blocking, si, vim, hours, _local_stamp, None, span)

    async def collect_host_info(self) -> Dict[str, Any]:
        """Hosts, VM power states and cluster names in one collector call
        (host_info.py; imported here so that module stays testable alone)."""
        from .host_info import collect_blocking
        si = await self._service_instance()
        return await asyncio.to_thread(collect_blocking, si, vim)

    async def collect_ip_owners(self) -> Dict[str, List[Dict[str, Any]]]:
        """Every host's vmks and every VM's guest addresses, with their uptime and usage, in one collector call (ip_owner.py)."""
        from .ip_owner import collect_blocking
        si = await self._service_instance()
        return await asyncio.to_thread(collect_blocking, si, vim)

    async def collect_physical(self) -> List[Dict[str, Any]]:
        """Physical NICs, their switch use and LLDP/CDP neighbours (physical.py)."""
        from .physical import collect_blocking
        si = await self._service_instance()
        return await asyncio.to_thread(collect_blocking, self, si, vim)

    async def collect_pnic_health(self) -> List[Dict[str, Any]]:
        """Physical NICs with their link, their virtual switch and their error and drop counts (pnic_health.py)."""
        from .pnic_health import collect_blocking
        si = await self._service_instance()
        return await asyncio.to_thread(collect_blocking, self, si, vim)

    def _triggered_alarms_blocking(self, si) -> List[Dict[str, Any]]:
        """vCenter's own triggered alarms, from the root folder down (issue
        #24, showcase F4: "Virtual machine Consolidation Needed status").

        Returns:
            One row per alarm state with plain values: alarm name and
            description, the entity it fired on (name and type), red/yellow,
            when it fired, and whether someone acknowledged it.
        """
        content = si.RetrieveContent()
        rows: List[Dict[str, Any]] = []
        for state in (getattr(content.rootFolder, "triggeredAlarmState", None) or []):
            info = _val(state, "alarm", "info", default=None)
            entity = getattr(state, "entity", None)
            kind = type(entity).__name__.split(".")[-1] if entity is not None else ""
            fired = getattr(state, "time", None)
            rows.append({
                "alarm": str(getattr(info, "name", "") or ""),
                "entity": str(getattr(entity, "name", "") or ""),
                "entity_type": kind,
                "status": str(getattr(state, "overallStatus", "") or ""),
                "time": _local_stamp(fired),
                "acknowledged": bool(getattr(state, "acknowledged", False)),
                "acknowledged_by": str(getattr(state, "acknowledgedByUser", "") or ""),
                "description": str(getattr(info, "description", "") or "")[:80],
            })
        return rows

    async def collect_triggered_alarms(self) -> List[Dict[str, Any]]:
        """Run the triggered-alarm read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._triggered_alarms_blocking, si)

    def _licenses_blocking(self, si) -> Dict[str, Any]:
        """vCenter's LicenseManager: the licenses it holds and what each one is
        assigned to (issue #46: "현재 라이선스 내역 알려줘" had no route; the
        REST API has no licence list).

        Returns:
            {"licenses": [...], "assigned": [...], "errors": [...]} with plain
            values. Keys are returned whole here and masked by the caller;
            dates are the user's calendar day ("2026-12-15"), or "" when
            vCenter gives none. An assignment read that fails is reported in
            `errors`, not as "assigned to nothing".
        """
        content = si.RetrieveContent()
        lm = getattr(content, "licenseManager", None)
        if lm is None:
            return {"licenses": [], "assigned": [], "errors": ["no licenseManager"]}

        def props_of(obj) -> Dict[str, Any]:
            out: Dict[str, Any] = {}
            for prop in (getattr(obj, "properties", None) or []):
                out[str(getattr(prop, "key", "") or "")] = getattr(prop, "value", None)
            return out

        # An evaluation licence often carries no date of its own; the
        # manager's evaluation block has it.
        evaluation_props = props_of(getattr(lm, "evaluation", None))
        eval_until = evaluation_props.get("expirationDate")
        if not eval_until:
            # Some builds give only the hours left (QA on #51: "만료일 없음" was
            # printed for an evaluation that does run out).
            try:
                hours = float(evaluation_props.get("expirationHours"))
            except (TypeError, ValueError):
                hours = None
            if hours is not None and hours >= 0:
                eval_until = datetime.now(timezone.utc) + timedelta(hours=hours)
        licenses: List[Dict[str, Any]] = []
        for lic in (getattr(lm, "licenses", None) or []):
            props = props_of(lic)
            key = str(getattr(lic, "licenseKey", "") or "")
            edition = str(getattr(lic, "editionKey", "") or "")
            # An empty key is no evaluation key: set("") <= {"0"} is True (QA on #51 L2).
            evaluation = edition == "eval" or (bool(key.replace("-", "")) and set(key.replace("-", "")) <= {"0"})
            licenses.append({
                "key": key,
                "name": str(getattr(lic, "name", "") or ""),
                "edition": edition,
                "product": str(props.get("ProductName") or ""),
                "version": str(props.get("ProductVersion") or ""),
                "total": getattr(lic, "total", None),
                "used": getattr(lic, "used", None),
                "unit": str(getattr(lic, "costUnit", "") or ""),
                "evaluation": evaluation,
                "expires": _local_day(props.get("expirationDate") or (eval_until if evaluation else None)),
            })
        assigned: List[Dict[str, Any]] = []
        errors: List[str] = []
        try:
            lam = getattr(lm, "licenseAssignmentManager", None)
            for item in ((lam.QueryAssignedLicenses() if lam is not None else None) or []):
                lic = getattr(item, "assignedLicense", None)
                props = props_of(item)
                assigned.append({
                    "entity": str(getattr(item, "entityDisplayName", "") or getattr(item, "entityId", "") or ""),
                    "entity_id": str(getattr(item, "entityId", "") or ""),
                    "product": str(props.get("ProductName") or ""),
                    "key": str(getattr(lic, "licenseKey", "") or ""),
                    "name": str(getattr(lic, "name", "") or ""),
                })
        except Exception as exc:                        # noqa: BLE001
            errors.append(f"assignments: {type(exc).__name__}")
        return {"licenses": licenses, "assigned": assigned, "errors": errors}

    async def collect_licenses(self) -> Dict[str, Any]:
        """Run the licence read in a worker thread."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._licenses_blocking, si)

    def _nvidia_packages_blocking(self, si) -> Dict[str, List[Dict[str, str]]]:
        """The NVIDIA VIBs installed on each host, by host name.

        The vGPU host driver (NVD-AIE…, NVD-VGPU…) is not a host property;
        it is read with FetchSoftwarePackages on the host's image config
        manager, one call per host. A host that refuses the call (privilege,
        disconnected) simply has no entry.
        """
        content = si.RetrieveContent()
        view = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.HostSystem], True)
        out: Dict[str, List[Dict[str, str]]] = {}
        try:
            for host in view.view:
                try:
                    pkgs = host.configManager.imageConfigManager.FetchSoftwarePackages() or []
                except Exception as exc:        # noqa: BLE001
                    log.info("software packages unavailable on %s: %s", host.name, exc)
                    continue
                found = []
                for pkg in pkgs:
                    name = str(getattr(pkg, "name", "") or "")
                    if re.search(r"nvd|nvidia", name, re.I):
                        found.append({"name": name,
                                      "version": str(getattr(pkg, "version", "") or "")})
                out[host.name] = found
        finally:
            try:
                view.Destroy()
            except Exception:                   # noqa: BLE001
                pass
        return out

    async def collect_host_hardware(self) -> List[Dict[str, Any]]:
        """The host hardware sweep plus each host's NVIDIA driver packages.

        Returns:
            The HOST_HARDWARE_PROPS rows, each with "_nvidia_packages": the
            NVIDIA VIBs (name, version) installed on that host.
        """
        si = await self._service_instance()
        rows = await asyncio.to_thread(self._collect_blocking, si,
                                       vim.HostSystem, HOST_HARDWARE_PROPS)
        packages = await asyncio.to_thread(self._nvidia_packages_blocking, si)
        for row in rows:
            row["_nvidia_packages"] = packages.get(row.get("name") or "", [])
        return rows

    def _one_blocking(self, si, kind, moid: str, properties: List[str]) -> Dict[str, Any]:
        """Properties of one object by moid, without sweeping its whole type.

        A VM's device list is the heaviest property a VM has; sweeping it for
        every VM to draw one VM's NICs (VM topology, 2026-10-21) would read
        the whole inventory's hardware for a single picture.
        """
        content = si.RetrieveContent()
        obj = kind(moid, si._stub)
        obj_spec = vim.PropertyCollector.ObjectSpec(obj=obj, skip=False)
        prop_spec = vim.PropertyCollector.PropertySpec(type=kind, all=False, pathSet=properties)
        filter_spec = vim.PropertyCollector.FilterSpec(objectSet=[obj_spec], propSet=[prop_spec])
        result = content.propertyCollector.RetrievePropertiesEx(
            specSet=[filter_spec], options=vim.PropertyCollector.RetrieveOptions())
        row: Dict[str, Any] = {"_moid": moid}
        for found in (getattr(result, "objects", None) or []):
            for prop in found.propSet or []:
                row[prop.name] = prop.val
        return row

    async def collect_one(self, kind, moid: str, properties: List[str]) -> Dict[str, Any]:
        """Run `_one_blocking` in a worker thread: {"_moid": moid} plus the paths found."""
        si = await self._service_instance()
        return await asyncio.to_thread(self._one_blocking, si, kind, moid, properties)

    async def collect_map(self, kind, properties: List[str]) -> Dict[str, Dict[str, Any]]:
        """Build a moid-keyed lookup table in a worker thread.

        Args:
            kind: vim managed object type to sweep.
            properties: Property paths to fetch; include "parent" to get
                "_cluster".

        Returns:
            Mapping of moid to {"name": ..., optionally "_cluster": ...}.
        """
        si = await self._service_instance()
        return await asyncio.to_thread(self._map_blocking, si, kind, properties)

    def _vm_detail_blocking(self, si, name: str) -> Dict[str, Any]:
        """Find one VM by exact name and read its detail properties.

        Two property reads: every VM's name (cheap, to find the one), then
        DETAIL_PROPS of that VM alone. Sweeping config.hardware for the whole
        inventory to answer about one VM would read every device list there is.
        """
        from .vm_detail import DETAIL_PROPS, extract
        content = si.RetrieveContent()
        view = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.VirtualMachine], True)
        try:
            collector = content.propertyCollector
            traversal = vim.PropertyCollector.TraversalSpec(
                name="toView", path="view", skip=False, type=vim.view.ContainerView)
            spec = vim.PropertyCollector.FilterSpec(
                objectSet=[vim.PropertyCollector.ObjectSpec(
                    obj=view, skip=True, selectSet=[traversal])],
                propSet=[vim.PropertyCollector.PropertySpec(
                    type=vim.VirtualMachine, all=False, pathSet=["name"])])
            wanted = name.strip().lower()
            matches = []
            exact: List[bool] = []
            result = collector.RetrievePropertiesEx(
                specSet=[spec], options=vim.PropertyCollector.RetrieveOptions())
            while result is not None:
                for obj in result.objects:
                    for prop in obj.propSet or []:
                        if prop.name == "name" and str(prop.val).strip().lower() == wanted:
                            matches.append(obj.obj)
                            exact.append(str(prop.val).strip() == name.strip())
                token = getattr(result, "token", None)
                if not token:
                    break
                result = collector.ContinueRetrievePropertiesEx(token=token)
            if not matches:
                return {"found": 0}
            # An exact-case match first: "KS-Translate" and "ks-translate" are
            # two VMs when both exist (A's review of #42).
            order = sorted(range(len(matches)), key=lambda i: not exact[i])
            matches = [matches[i] for i in order]
            one = vim.PropertyCollector.FilterSpec(
                objectSet=[vim.PropertyCollector.ObjectSpec(obj=matches[0], skip=False)],
                propSet=[vim.PropertyCollector.PropertySpec(
                    type=vim.VirtualMachine, all=False, pathSet=DETAIL_PROPS)])
            got = collector.RetrievePropertiesEx(
                specSet=[one], options=vim.PropertyCollector.RetrieveOptions())
            props: Dict[str, Any] = {}
            for obj in (got.objects if got is not None else []):
                for prop in obj.propSet or []:
                    props[prop.name] = prop.val
            detail = extract(props)
            detail.update(found=len(matches), _moid=matches[0]._moId)
            if len(matches) > 1:
                # Same name in two folders or datacenters: say where each one
                # is, so the person can tell which page this is (QA on #42).
                from .vm_detail import _attr, _name
                detail["same_name"] = [
                    f"{m._moId} (폴더 {_name(_attr(m, 'parent')) or '—'}, "
                    f"호스트 {_name(_attr(m, 'runtime', 'host')) or '—'})" for m in matches]
            return detail
        finally:
            try:
                view.Destroy()
            except Exception:               # noqa: BLE001
                pass

    async def collect_vm_detail(self, name: str) -> Dict[str, Any]:
        """One VM's detail page values, or {"found": 0} when no VM has that name.

        Args:
            name: The VM name, matched exactly, ignoring case.

        Returns:
            `vm_detail.extract` output plus "found" (how many VMs carry the
            name) and "_moid", or {"found": 0}.
        """
        si = await self._service_instance()
        return await asyncio.to_thread(self._vm_detail_blocking, si, name)


# ------------------------------------------------------- 전수 질의 정의
# vSphere's toolsVersionStatus2 words as the table shows them (sweep C, 2026-11-02):
# the customer's question is "which VMs need the upgrade", and the raw
# "guestToolsNeedUpgrade" cost 22 characters a row under the cap. The English
# word survives in `tools_status` beside it.
TOOLS_VERSION_KO = {
    "guestToolsCurrent": "최신", "guestToolsNeedUpgrade": "업그레이드 필요",
    "guestToolsUnmanaged": "게스트 관리", "guestToolsNotInstalled": "미설치",
    "guestToolsTooOld": "너무 오래됨", "guestToolsSupportedOld": "지원되는 구버전",
    "guestToolsSupportedNew": "지원되는 신버전", "guestToolsTooNew": "너무 새 버전",
    "guestToolsBlacklisted": "차단된 버전", "guestToolsUnknown": "알 수 없음", "unknown": "알 수 없음",
}
# The version words that mean "older than vSphere wants": the upgrade list.
TOOLS_NEEDS_UPGRADE = ("업그레이드 필요", "너무 오래됨", "지원되는 구버전", "차단된 버전")


def _tools_version(raw: Any) -> str:
    """VMware Tools' integer build as the dotted release, with the integer kept.

    `guest.toolsVersion` is an int (12352); vCenter's UI and every VMSA talk in
    12.2.0, so an operator cannot compare the column as it stands. The encoding is
    major * 1024 + minor * 32 + patch, which holds for every published pair tried:
    10240=10.0.0, 10336=10.3.0, 11264=11.0.0, 11296=11.1.0, 11328=11.2.0,
    11360=11.3.0, 11365=11.3.5, 12288=12.0.0, 12352=12.2.0.

    Anything that does not decode -- not a number, or too small to be the encoded
    form -- is passed through exactly as it was read, so a build that ever breaks the
    encoding shows its own value instead of a made-up one. The dotted form alone is
    what goes in the cell: carrying the integer too cost a row of the table, and the
    table already shows only ten of 188 VMs.

    Args:
        raw: guest.toolsVersion as the SDK returned it.

    Returns:
        "12.2.0", or the value unchanged when it is not the encoded form.
    """
    text = str(raw or "").strip()
    if not text.isdigit():
        return text
    number = int(text)
    if number < 1024:                      # not the encoded form; say what was read
        return text
    return f"{number // 1024}.{(number % 1024) // 32}.{number % 32}"


def _add_vm_sizing(row: Dict[str, Any], raw: Dict[str, Any]) -> None:
    """Add cpu_count / memory_GiB to `row` from a raw VM sweep row.

    Both tables that carry a VM's size round the same way on purpose: the
    column doubles as a sort key ("메모리 상위 5개"), and two roundings of
    memoryMB/1024 would order the same fleet differently in two answers.
    A missing or non-numeric property leaves the column out rather than
    printing 0 -- an invented 0 GiB VM would sort to the top of "작은 순".

    Args:
        row: The shaped row to add the columns to, in place.
        raw: The raw sweep row carrying config.hardware.numCPU and
            config.hardware.memoryMB.
    """
    # CPU first: the VM list (`tools.py`) already prints CPU(개) then
    # 메모리(GiB), and three tables of the same fleet reading in two
    # different orders is how an operator mistakes one column for the other.
    cpu = raw.get("config.hardware.numCPU")
    if isinstance(cpu, int):
        row["cpu_count"] = cpu
    memory = raw.get("config.hardware.memoryMB")
    if isinstance(memory, (int, float)):
        row["memory_GiB"] = round(memory / 1024, 1)


def _tools_rows(rows: List[Dict[str, Any]],
                host_table: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Shape raw VM rows into VMware Tools rows.

    Args:
        rows: Raw sweep rows carrying the _TOOLS_PROPS paths.
        host_table: moid -> {"name"} of the hosts, when the sweep was joined;
            the host column is then the ESXi host each VM runs on.

    Returns:
        One row per VM with columns name, tools_status, running,
        version_status (Korean), version, power_state, guest_OS and host.
    """
    out = []
    for r in rows:
        raw_status = str(r.get("guest.toolsVersionStatus2") or "unknown")
        ref = r.get("runtime.host")
        moid = getattr(ref, "_moId", None) if ref is not None else None
        out.append({
            "name": r.get("name"),
            "tools_status": str(r.get("guest.toolsStatus") or "unknown"),
            "running": str(r.get("guest.toolsRunningStatus") or "unknown"),
            "version_status": TOOLS_VERSION_KO.get(raw_status, raw_status),
            "version": _tools_version(r.get("guest.toolsVersion")),
            "power_state": str(r.get("runtime.powerState") or ""),
            # vCenter 에 설정된 게스트 OS. Tools 와 무관하게 항상 읽힌다.
            # "Tools 미설치 VM 의 게스트 OS" 는 이 열 하나로 답이 된다.
            "guest_OS": r.get("config.guestFullName") or "",
            "host": str((host_table or {}).get(moid or "", {}).get("name") or ""),
        })
        # "메모리 상위 5개 VM 이 각각 Tools 가 도는지": the sort key has to be
        # a column of THIS table, or the five largest become all 188.
        _add_vm_sizing(out[-1], r)
    return out


def _tools_version_key(version: Any) -> Tuple[int, int, str]:
    """Numeric Tools versions ("12352", and the dotted "12.2.0" the column holds now) sort as numbers,
    "" and words last. The dotted form is compared as its integer: as text "10.3.10" sorts before
    "10.3.5" and "9.10.5" after "12.4.5", and "오래된 순" (sweep C) would be wrong."""
    text = str(version or "")
    if text.isdigit():
        return (0, int(text), "")
    dotted = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", text)
    if dotted:
        major, minor, patch = (int(g) for g in dotted.groups())
        return (0, major * 1024 + minor * 32 + patch, "")
    return (1 if text else 2, 0, text.lower())


def _tools_order(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The upgrade candidates first, then the VMs without Tools, then the rest;
    oldest version first inside each group -- "오래된 순" (sweep C)."""
    def rank(r: Dict[str, Any]) -> int:
        if r.get("version_status") in TOOLS_NEEDS_UPGRADE or r.get("tools_status") == "toolsOld":
            return 0
        if r.get("tools_status") in ("toolsNotInstalled",) or r.get("version_status") == "미설치":
            return 1
        return 2
    return sorted(rows, key=lambda r: (rank(r), _tools_version_key(r.get("version")),
                                       str(r.get("name") or "").lower()))


_TOOLS_PROPS = ["name", "guest.toolsStatus", "guest.toolsRunningStatus",
                "guest.toolsVersionStatus2", "guest.toolsVersion",
                "runtime.powerState", "config.guestFullName",
                "config.hardware.memoryMB", "config.hardware.numCPU", "runtime.host"]


def _flatten_snapshots(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flatten every VM's snapshot tree into one row per snapshot.

    Args:
        rows: Raw rows carrying "name" and the "snapshot" property; a
            VM with no snapshot info is skipped.

    Returns:
        One row per snapshot with columns vm, snapshot, created,
        age_days and description (cut to 80 characters).
    """
    out: List[Dict[str, Any]] = []
    now = _local_now()
    for r in rows:
        info = r.get("snapshot")
        if info is None:
            continue

        def walk(nodes, depth=0):
            """Append a row for each snapshot node, then recurse into children."""
            for node in nodes or []:
                created = getattr(node, "createTime", None)
                age = None
                if isinstance(created, datetime):
                    stamp = created if created.tzinfo else created.replace(
                        tzinfo=timezone.utc)
                    age = (now - stamp).days
                out.append({
                    "vm": r.get("name"),
                    "snapshot": getattr(node, "name", ""),
                    # The minute in the user's calendar, as the alarm times are (_local_stamp). The raw ISO UTC value
                    # ("2026-09-22T02:27:28.647225+00:00") was shown beside a snapshot named "VM Snapshot 9/22/2026,
                    # 11:27:23 AM" and read as a different time (B, Open WebUI 12-24).
                    "created": snapshot_ask.Stamp.of(_local_stamp(created), created) if isinstance(created, datetime) else "",
                    "age_days": age,
                    "description": (getattr(node, "description", "") or "")[:80],
                    "power_state": str(r.get("runtime.powerState") or ""),
                    # Issue #24 (showcase F4): the VM whose chain needs consolidating
                    # shows it here too; the column drops out when no VM does.
                    "consolidation_needed": "예" if r.get("runtime.consolidationNeeded") else "",
                })
                walk(getattr(node, "childSnapshotList", None), depth + 1)

        walk(getattr(info, "rootSnapshotList", None))
    return out


HOST_BUILD_PROPS = ["name", "parent", "config.product.fullName", "config.product.version",
                    "config.product.build", "runtime.connectionState"]


def is_vcenter_row(row: Dict[str, Any]) -> bool:
    """The one row of the build table that is vCenter itself, not a host."""
    return "vcenter" in str(row.get("product") or "").lower()


def _host_rows(rows: List[Dict[str, Any]], _table: Any = None) -> List[Dict[str, Any]]:
    """Shape host rows into ESXi build and version rows.

    Takes either the raw property sweep (config.product.* keys, as
    _hosts_with_vm_counts still reads it) or the plain rows of
    collect_host_builds (product/version/build already flat, plus the cluster
    and the vCenter row) -- the two must not drift apart.

    Returns:
        One row per host with columns name, product, version, build,
        connection_state and cluster; the vCenter row keeps a blank cluster.
    """
    out = []
    for r in rows:
        out.append({
            "name": r.get("name"),
            "product": r.get("product") or r.get("config.product.fullName") or "",
            "version": r.get("version") or r.get("config.product.version") or "",
            "build": str(r.get("build") or r.get("config.product.build") or ""),
            "connection_state": str(r.get("connection_state") or r.get("runtime.connectionState") or ""),
            # The vCenter row is named by its host name; the cluster cell says what it is.
            "cluster": r.get("cluster") or ("(vCenter)" if is_vcenter_row(r) else ""),
        })
    return _host_build_order(out)


def _host_build_order(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Hosts by name, vCenter last: the default sort (by name) would put a
    "ks-vcs…" vCenter between the hosts."""
    return sorted(rows, key=lambda x: (is_vcenter_row(x), str(x.get("name") or "").lower()))


def _as_shaped(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The order the shaping chose (newest event first, cluster then domain)."""
    return rows


# "ESXi 호스트 빌드", "vCenter 빌드 번호", "업그레이드 검토용 현재 버전 정리": the whole
# stack is asked for, so vCenter's own row stays. "호스트 버전" asks about hosts
# only and keeps the table (and its count) as it was before 2026-11-02.
# vcsa / 어플라이언스 are the vCenter by another name: without them "VCSA 버전 알려줘" kept only the
# ESXi rows and the answer had no vCenter line at all (admin QA, 2026-11-02).
ASKS_WHOLE_STACK = re.compile(r"빌드|build|vcenter|v센터|vcsa|업그레이드|upgrade|정리"
                              r"|현재\s*버전|전체\s*버전|종류|분포|최신|latest|vmsa", re.I)


def _host_build_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """Keep vCenter's row only when the sentence asks for builds, vCenter or an
    upgrade review; "호스트 버전" is the hosts alone. A cluster the sentence names narrows
    the hosts to that cluster -- "<클러스터> 클러스터에 포함된 ESXi 호스트 상세 정보" is about
    those hosts, not every host of the vCenter (#220, 2026-11-03)."""
    kept = rows if ASKS_WHOLE_STACK.search(request or "") else [r for r in rows if not is_vcenter_row(r)]
    named = cluster_name_in_request(request)
    if not named:
        return kept
    mine = [r for r in kept if str(r.get("cluster") or "").strip().lower() == named.strip().lower()]
    # 그 이름의 클러스터에 호스트가 하나도 없으면 전체를 주되 거짓으로 좁히지는 않는다 -- 이름이 틀렸거나
    # 클러스터 밖의 호스트일 수 있다. 빈 표를 "없음" 으로 말하지 않는다(규칙 1).
    # No host under that name: give the whole table rather than an empty one read as "none".
    return mine or kept


def host_build_mix(rows: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    """(label, count) of the ESXi versions present, most common first:
    ("9.0.0 build 24755229", 4). The vCenter row is not an ESXi version."""
    counts: Dict[str, int] = {}
    for r in rows:
        if is_vcenter_row(r):
            continue
        label = f"{r.get('version') or '?'} build {r.get('build') or '?'}"
        counts[label] = counts.get(label, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _host_build_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    mix = host_build_mix(rows)
    vc = next((r for r in rows if is_vcenter_row(r)), None)
    return {"hosts": sum(n for _, n in mix), "versions": len(mix),
            "by_version": {label: n for label, n in mix},
            "mixed": len(mix) > 1,
            "vcenter": f"{vc.get('product')} build {vc.get('build')}" if vc else ""}


def _host_state_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """호스트의 전원 상태와 유지보수 모드.

    vCenter 9.1 의 `/api/vcenter/host` 필터에는 clusters, connection_states,
    datacenters, filter, folders, host_uuids, hosts, names 만 있다. 대기(standby)
    상태나 유지보수 모드로 거를 방법이 REST 에는 없다. SDK 의 runtime 속성에는
    둘 다 있으므로 여기서 답한다.

    Args:
        rows: Raw rows carrying name and the runtime.* host properties.

    Returns:
        One row per host with columns name, power_state,
        connection_state and maintenance_mode.
    """
    return [{
        "name": r.get("name"),
        "power_state": str(r.get("runtime.powerState") or ""),
        "connection_state": str(r.get("runtime.connectionState") or ""),
        # None where vCenter gave no value: as False it was counted among the hosts that are not in the mode.
        "maintenance_mode": None if r.get("runtime.inMaintenanceMode") is None else bool(r["runtime.inMaintenanceMode"]),
    } for r in rows]


# The two states a sentence can pick hosts by, each with the forms that leave it out or ask for it to be kept in.
# Left out: "유지보수 모드 아닌 호스트", "유지보수 모드인 호스트 빼고", "hosts not in maintenance mode". The state word alone was the
# filter, so these listed exactly the hosts they leave out -- "전체 4대 중 0대가 해당합니다" where no host is in maintenance. The two next
# to each other only, and only the finished forms, as for a VM's power (QA of #1172): "유지보수 모드 호스트 빼도 돼?" asks about the ones
# in it. "말고도" adds. A negation in none of these forms leaves the state the filter: "유지보수 모드 해제 안 된 호스트", "유지보수 모드에서
# 안 나온 호스트" are the ones still in it, and every host in answer to them read as four left in maintenance (QA of #1174, H2). Kept in: "유지보수 모드 호스트도 빼지 말고 보여줘" -- the state picks no host.
_HOST_STATE_WORDS = {"maintenance": r"(?:유지\s*보수|유지\s*관리|점검|maintenance)", "standby": r"(?:대기|standby)"}
_TAKEN_OUT = (r"빼(?:고|\s*줘요?|\s*주세요)(?![가-힣])|뺀(?![가-힣])|말고(?!\s*도)|제외(?:시키)?(?:하)?고(?![가-힣])"
              r"|제외\s*해\s*(?:줘요?|주세요)|제외\s*[.!~]*\s*$")


def _host_state_forms(word: str) -> Tuple["re.Pattern[str]", "re.Pattern[str]"]:
    """(left out, kept in) for one state's word."""
    named = (word + r"\s*(?:모드|상태|중)?\s*(?:에서|에|로|가|이|인)?\s*"
             r"(?:(?:호스트|(?<![a-z])hosts?|서버|것|거|애)\s*(?:들)?)?\s*(?:만|은|는|을|를|건|걸|도)?\s*")
    in_english = r"\s+(?:for\s+)?(?:those\s+|hosts?\s+)?(?:in\s+|on\s+)?" + word
    # "유지보수 모드 아닌 호스트 말고", "해제된 호스트 빼고": what is left out is left out again, and the state is the filter after all.
    not_again = (r"(?!\s*적)(?!\s*(?:호스트|서버|것|거|애)\s*(?:들)?\s*(?:만|은|는|을|를)?\s*(?:빼|말고|제외))")
    return (re.compile(
        named + r"(?:(?:아닌(?![지가])|제외한(?![가-힣])|안\s*(?:들어간|걸린|된)|(?:있|들어가(?:\s*있)?|걸리)지\s*않은|해제(?:된|한))" + not_again +
        r"|아니(?:고|면서|며)|" + _TAKEN_OUT + ")"
        r"|" + word + r"\s*(?:모드|상태|중)?\s*에서\s*(?:빠져\s*)?나온" + not_again +
        r"|(?<![a-z])(?<!not )(?<!n't )(?<!without )(?:not|except|excluding|without)" + in_english, re.I),
        re.compile(
        named + r"(?:(?:빼(?:먹|놓)?|빠뜨리|제외(?:하|시키)|누락(?:하|시키))\s*지\s*(?:는|도)?\s*(?:말|마|않)|(?:제외|예외|누락)\s*없이)"
        r"|(?:(?<![a-z])(?:not|never|without)|n['’]?t)\s+exclud(?:e|ing)" + in_english, re.I))


_HOST_STATE_FORMS = {state: _host_state_forms(word) for state, word in _HOST_STATE_WORDS.items()}
# The two states named side by side (QA of #1174, P3), where one word speaks for both: "유지보수 모드와 대기 모드 호스트 빼고", "유지보수
# 모드도 대기 모드도 아닌", "not in maintenance or standby" leave both out, and "유지보수 모드이면서 대기 모드인" asks for the hosts in both.
# The word has to stand right behind the pair: "유지보수 모드와 대기 모드 호스트 보여줘, 유지보수 모드 제외하고" leaves one out (#1178 Codex P2).
# "유지보수 모드이거나 대기 모드인" is either, as it was; a comma and "모드이나" (but) join nothing ("유지보수 모드, 대기 모드 아닌 호스트").
_A_HOST_STATE = "(?:" + "|".join(_HOST_STATE_WORDS.values()) + r")\s*(?:모드|상태|중)?\s*"
_OF_HOSTS = r"(?:인\s*)?(?:(?:호스트|서버|것|거)\s*(?:들)?)?\s*"
_STATES_TOGETHER = re.compile(_A_HOST_STATE + _OF_HOSTS + r"(?:와|과|나|이랑|랑|하고|도|및|/|그리고)\s*(?P<second>" + _A_HOST_STATE + ")", re.I)
_NEITHER_IN_ENGLISH = re.compile(r"(?<![a-z])(?<!not )(?<!n't )(?<!without )(?:not|except|excluding|without)\s+(?:for\s+)?(?:those\s+|hosts?\s+)?(?:in\s+|on\s+)?"
                                 r"(?:either\s+)?(?:maintenance|standby)(?:\s+mode)?(?:\s+hosts?)?\s+(?:or|and|nor)\s+(?:maintenance|standby)(?![a-z])", re.I)
_BOTH_STATES = re.compile(_A_HOST_STATE + r"(?:이?면서|이?며|이자|이고|인\s*동시에)\s*(?:동시에\s*)?(?P<second>" + _A_HOST_STATE + ")"
                          r"|(?<![a-z])in\s+(?:both\s+)?(?:maintenance|standby)(?:\s+mode)?\s+and\s+(?:also\s+)?(?:in\s+)?(?:maintenance|standby)(?![a-z])", re.I)
# "유지보수 모드이면서 대기 모드인 호스트 빼고": the hosts in both are left out. Without "인" ("유지보수 모드이고 대기 모드 호스트 빼고") only the second is.
_BOTH_LEFT_OUT = re.compile(_A_HOST_STATE + r"인\s*(?:(?:호스트|서버|것|거|애)\s*(?:들)?)?\s*(?:만|은|는|을|를|건|걸|도)?\s*(?:" + _TAKEN_OUT + ")", re.I)


def _host_state_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The hosts _hosts_in_state picks. One whose mode or power state was not read is kept only where it fits either way (host_state_unread
    says how many are not)."""
    unsure = _host_state_unsure(rows, request)
    return [r for r in _hosts_in_state(rows, request) if id(r) not in unsure]


def _power_unread(row: Dict[str, Any]) -> bool:
    """vCenter gave no power state, or its own word for one it does not know (a host it lost)."""
    return str(row.get("power_state") or "").lower() in ("", "unknown")


def _host_state_unsure(rows: List[Dict[str, Any]], request: str) -> Dict[int, str]:
    """{id(row): which state was not read} for the rows whose missing state would decide whether they are what is asked for."""
    decided: Dict[Tuple[str, Optional[bool]], str] = {}
    out: Dict[int, str] = {}
    for r in rows:
        no_mode, no_power = r.get("maintenance_mode") is None, _power_unread(r)
        if not (no_mode or no_power):
            continue
        # By what was read, the one other thing the sentence can pick by: the forms are read once for each, not for every host.
        key = ("" if no_power else r["power_state"], r.get("maintenance_mode"))
        if key not in decided:
            picked = {(power, mode): bool(_hosts_in_state([{"power_state": power, "maintenance_mode": mode}], request))
                      for power in (("standBy", "poweredOn") if no_power else (key[0],)) for mode in ((True, False) if no_mode else (key[1],))}
            decided[key] = "·".join(said for said, at, unread in (("유지보수", 1, no_mode), ("대기", 0, no_power)) if unread and any(
                kept != picked[other] for one, kept in picked.items() for other in picked if one[1 - at] == other[1 - at]))
        if decided[key]:
            out[id(r)] = decided[key]
    return out


def host_state_unread(rows: List[Dict[str, Any]], request: str) -> str:
    """The line on those hosts for the answer's first line, "" when every state that matters was read."""
    unsure = list(_host_state_unsure(rows, request).values())
    return " ".join(f"{said} 모드인지 확인하지 못한 {unsure.count(said)}대는 넣지 않았습니다(값을 읽지 못함)." for said in dict.fromkeys(unsure))


def _hosts_in_state(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """Narrow host state rows to the subset the request asks about.

    Args:
        rows: Rows from `_host_state_rows`.
        request: The user's sentence. A standby or maintenance word keeps the hosts in that state; one the sentence leaves
            out ("유지보수 모드가 아닌") drops them. Each state is read by itself: "유지보수 모드가 아닌 대기 모드 호스트" is the
            standby hosts that are not in maintenance (#1174 Codex P2) -- but for the two side by side under one word
            (_STATES_TOGETHER, _BOTH_STATES).

    Returns:
        The matching subset, or all rows when no state picks any.
    """
    wanted, left_out = [], []
    for state, (aside, kept_in) in _HOST_STATE_FORMS.items():
        if kept_in.search(request):
            continue
        if aside.search(request):
            left_out.append(state)
        elif re.search(_HOST_STATE_WORDS[state], request, re.I):
            wanted.append(state)

    def is_in(row: Dict[str, Any], state: str) -> bool:
        return row["maintenance_mode"] if state == "maintenance" else "standby" in row["power_state"].lower()

    both, together = _BOTH_STATES.search(request), _STATES_TOGETHER.search(request)
    if both and both.group("second"):
        if any(kept_in.match(request, both.start("second")) for _aside, kept_in in _HOST_STATE_FORMS.values()):
            return rows
        if _BOTH_LEFT_OUT.match(request, both.start("second")):
            return [r for r in rows if not all(is_in(r, state) for state in _HOST_STATE_FORMS)]
    if together and any(kept_in.match(request, together.start("second")) for _aside, kept_in in _HOST_STATE_FORMS.values()):
        return rows
    if _NEITHER_IN_ENGLISH.search(request) or (
            together and any(aside.match(request, together.start("second")) for aside, _kept_in in _HOST_STATE_FORMS.values())):
        wanted, left_out = [], list(_HOST_STATE_FORMS)
    among = all if len(wanted) > 1 and both else any
    return [r for r in rows if (not wanted or among(is_in(r, state) for state in wanted))
            and not any(is_in(r, state) for state in left_out)]


def _host_state_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count hosts by power state and how many are in maintenance.

    Args:
        rows: Rows from `_host_state_rows`.

    Returns:
        {"hosts": ..., "by_power_state": {state: count},
        "in_maintenance": ...}, and "maintenance_unread" when a mode was not read.
    """
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["power_state"]] = counts.get(r["power_state"], 0) + 1
    unread = sum(1 for r in rows if r.get("maintenance_mode") is None)
    return {"hosts": len(rows), "by_power_state": counts,
            "in_maintenance": sum(1 for r in rows if r["maintenance_mode"]),
            **({"maintenance_unread": unread} if unread else {})}


def _guest_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape raw VM rows into guest OS and address rows.

    Args:
        rows: Raw rows carrying name, guest.* and runtime.powerState.

    Returns:
        One row per VM with columns name, guest_os, hostname, ip and
        power_state.
    """
    return [{
        "name": r.get("name"),
        "guest_os": r.get("guest.guestFullName") or "",
        "hostname": r.get("guest.hostName") or "",
        "ip": r.get("guest.ipAddress") or "",
        "power_state": str(r.get("runtime.powerState") or ""),
    } for r in rows]


# An address, a block or a range in the sentence ("10.0.0.5", "10.0.0.0/24", "10.0.0.5~10.0.0.9", "10.0.0.5-9"). Not
# part of a longer dotted number (a version, a fifth octet), each octet at most three digits.
_OCTETS = r"(?:\d{1,3}\.){3}\d{1,3}"
GUEST_IP_ASKED = re.compile(rf"(?<![\d.])({_OCTETS})(?:/(\d{{1,2}})|\s*[~-]\s*({_OCTETS}|\d{{1,3}})(?![\d.]))?(?![\d.]|\.\d)")
# **Which addresses count is an allow-list** (#1076 review P2): the address must be said as a VM's own. An address
# anywhere in a guest sentence filtered ten sentences that name another machine's address -- "vCenter 10.0.0.10 의 VM IP
# 목록", "192.168.110.18 호스트에 있는 VM 아이피", "DNS 8.8.8.8 설정된 VM 게스트", "서브넷 마스크 255.255.255.0 인 VM" --
# and they lost their list. It counts when (a) the address word comes right before it ("IP 가 10.9.9.9", "아이피
# 10.9.9.9", "ip: 10.9.9.9", "주소 10.9.9.9") or it follows a counted address by a joining word ("10.9.9.9 랑 10.9.8.7"),
# or (b) right after it comes a using word ("10.9.9.9 쓰는 VM", "10.9.9.9 인 VM", "10.9.0.0/16 대역 IP", "10.9.9.9 을 가진").
_IP_WORD_BEFORE = re.compile(r"(?:(?:(?<![a-z])ip|아이피)(?:\s*(?:주소|address|addr))?|주소)\s*(?:가|이|는|은|로|:|=|is|of)?\s*(?:대역\s*)?$", re.I)
_JOINED_BEFORE = re.compile(r"^\s*(?:이?랑|와|과|하고|및|또는|이나|or|and|,|·)\s*$", re.I)
# (c) the address word right after it ("10.9.9.9 아이피 VM 이름", "10.0.0.5 IP 가진 VM"); (d) a block the VMs are in
# ("192.168.50.0/24 에 있는 VM" -- a block only: "10.0.0.10 에 있는 VM" is a host's or a vCenter's address).
_IP_WORD_AFTER = re.compile(r"\s*(?:(?<![a-z])ip(?![a-z])|아이피|주소)", re.I)
_IN_THE_BLOCK = re.compile(r"\s*(?:대역)?\s*(?:에|안에|내에)\s*(?:있는|속한|포함된)\s*(?:vm|가상|게스트)", re.I)
_USED_AFTER = re.compile(r"\s*(?:(?:을|를)\s*)?(?:쓰는|사용\s*(?:하는|중인)|가진|갖고|인\s*(?:vm|가상|게스트|것|거|서버)|대역)", re.I)
# ...but not when the word before it says whose address it is instead (case (b) only: "마스크 255.255.255.0 인 VM").
# A version is a dotted number of four too ("버전 8.0.3.0 인 VM IP 목록" said no VM has the address 8.0.3.0 -- A's review
# of #1076, P3-2).
_OTHER_ROLE_BEFORE = re.compile(r"(?:마스크|mask|게이트웨이|gateway|dns|ntp|서버|server|vcenter|esxi?|호스트|host|프록시|proxy|"
                                r"(?:버전|version|빌드|build)\s*(?:은|는|이|가|:|=)?|https?://|[(\[])\s*$", re.I)
# Right after the address: it is the one NOT wanted. Those sentences keep the whole list (what main answered) --
# reading which side a negation falls on is not tried here.
_GUEST_IP_NOT = re.compile(r"\s*(?:은|는|이|가|을|를|대역)?\s*(?:아니|아닌|말고|빼고|제외|이외|외(?![부가-힣]))")


# Whose address it is, said before the address word ("vCenter IP 10.0.0.10", "게이트웨이 주소 10.0.0.1", "관리 IP",
# "vmk IP") or after it ("10.0.0.10 IP 의 vCenter"): another machine's, not a VM's (#1076 review r2-2).
_ROLE = (r"(?:v\s*center|vcsa|esxi?\w*|호스트|host|게이트웨이|gateway|dns|ntp|서버|server|프록시|proxy|관리|mgmt|management|"
         r"vmk\d*|vmkernel|마스크|mask|nsx|avi|컨트롤러|controller|스위치|switch|라우터|router|매니저|manager|엣지|edge|"
         r"어플라이언스|appliance|노드|node)")
_ROLE_BEFORE_WORD = re.compile(_ROLE + r"\s*(?:의|용|쪽)?\s*$", re.I)
_ROLE_AFTER_WORD = re.compile(r"\s*(?:의|인|가|는)?\s*" + _ROLE, re.I)


def _guest_ip_matches(request: str, valid_only: bool = True) -> List[Any]:
    """The regex matches of the addresses a VM-address sentence asks for, or [] when the sentence is not one.

    **All or nothing** (#1076 review r2-1): every address in the sentence must count as a VM's own (the allow-list
    above), or nothing is filtered and the whole list is the answer, as main gave it. Counting some and dropping the
    rest answered half the question in silence ("10.9.9.9 랑 10.9.8.7 IP 인 VM" -> the second VM only)."""
    request = request or ""
    found = list(GUEST_IP_ASKED.finditer(request))
    if not found:
        return []
    counted, owned_ones = [], []
    for m in found:
        before, after = request[:m.start()], request[m.end():]
        word = _IP_WORD_BEFORE.search(before[-24:])
        ok = owned = False
        if word:
            # (a) the address word right before it -- unless the word before THAT says whose ("vCenter IP 10.0.0.10"):
            # then it is that machine's address whatever follows ("호스트 IP 가 … 인 서버의 VM").
            owned = bool(_ROLE_BEFORE_WORD.search(before[-24:][:word.start()]))
            ok = not owned
        if not ok and not owned and not _OTHER_ROLE_BEFORE.search(before[-12:]):
            word_after = _IP_WORD_AFTER.match(after[:8])
            ok = bool(_USED_AFTER.match(after[:14])
                      or (word_after and not _ROLE_AFTER_WORD.match(after[word_after.end():word_after.end() + 14]))
                      or (m.group(2) and _IN_THE_BLOCK.match(after[:20])))
        counted.append(ok)
        owned_ones.append(owned or bool(_OTHER_ROLE_BEFORE.search(before[-12:])))
    # Joined addresses count together, in either direction: "IP 10.9.9.9 랑 10.9.8.7", "10.9.9.9 랑 10.9.8.7 IP 인 VM".
    # Never one that is said to be another machine's ("vCenter IP 10.0.0.10 와 10.9.9.9 IP 인 VM", "DNS 10.0.0.1 랑
    # 10.9.9.9") -- the join made it a VM's and the sentence was filtered by both (#1076 review r3-1).
    changed = True
    while changed:
        changed = False
        for i in range(len(found) - 1):
            if owned_ones[i] or owned_ones[i + 1]:
                continue
            if counted[i] != counted[i + 1] and _JOINED_BEFORE.match(request[found[i].end():found[i + 1].start()]):
                counted[i] = counted[i + 1] = True
                changed = True
    if not all(counted):
        return []
    if any(_GUEST_IP_NOT.match(request[m.end():m.end() + 12]) for m in found):
        return []
    # One that is no address ("999.1.1.1", "/33", a range written backwards) is part of all-or-nothing too: the list
    # was filtered by the others while the first line named it as looked for (A's review of #1076, P3-1).
    if not valid_only:
        return found
    if any(_guest_networks(m) is None for m in found):
        return []
    return found


def guest_ips_invalid(request: str) -> List[str]:
    """What a VM-address sentence wrote as an address that is none ("10.1.1.256", "/33", a range backwards), as
    written. The list is not filtered by the others (all-or-nothing) -- and unfiltered it was not main's whole list
    either: the digits were read as a row count ("IP 10.1.1.1 이나 10.1.1.256 VM" -> "VM 54대를 표시합니다", #1076 QA
    r7 P2). The caller says which one is no address instead."""
    request = request or ""
    found = _guest_ip_matches(request, valid_only=False)
    bad = [m for m in found if _guest_networks(m) is None]
    # Only where an address word stands beside it: "커널 5.15.0.300 인 VM 게스트 정보" counted by its "인 VM" alone and was
    # told its kernel version is no address (A's review of #1076 at 804205c). Without the word nothing is said and
    # nothing filtered, as before.
    # The word may stand beside any of the addresses said together ("IP 10.1.1.1 이나 10.1.1.256").
    if not any(_IP_WORD_BEFORE.search(request[:m.start()][-24:]) or _IP_WORD_AFTER.match(request[m.end():m.end() + 8])
               or re.match(r"\s*대역", request[m.end():m.end() + 6]) for m in found):
        return []
    return [re.sub(r"\s+", "", m.group(0)) for m in bad]


def _guest_networks(m: Any) -> Optional[List[Any]]:
    """One match as ipaddress objects (a range as its networks), or None when it is not an address."""
    import ipaddress

    def plain(text: str) -> str:
        # "10.9.8.07" is 10.9.8.7 to the person who wrote it; ipaddress refuses a leading zero and the answer called
        # it no address (#1076 QA r8 P3-3).
        return re.sub(r"(?<![\d])0+(?=\d)", "", text)
    try:
        first = ipaddress.ip_address(plain(m.group(1)))
        if m.group(2):
            return [ipaddress.ip_network(f"{plain(m.group(1))}/{m.group(2)}", strict=False)]
        if m.group(3):
            # "10.0.0.5~10.0.0.9" and the short "10.0.0.5-9": every address between, not the two ends (review P3).
            end = plain(m.group(3)) if "." in m.group(3) else plain(m.group(1)).rsplit(".", 1)[0] + "." + plain(m.group(3))
            last = ipaddress.ip_address(end)
            return None if last < first else list(ipaddress.summarize_address_range(first, last))
        return [first]
    except ValueError:
        return None                                    # 999.1.1.1: not an address


def guest_ips_said(request: str) -> str:
    """The counted addresses as the sentence wrote them plus the particle, for the answer's first line: "10.9.9.9 인",
    and "10.9.0.0/24 안에 있는" for a block or a range (an address is not "a block")."""
    found = _guest_ip_matches(request)
    said = ", ".join(re.sub(r"\s+", "", m.group(0)) for m in found)
    return f"{said} {'안에 있는' if any(m.group(2) or m.group(3) for m in found) else '인'}"


def guest_ips_asked(request: str) -> List[Any]:
    """The addresses, blocks and ranges a VM-address sentence asks for, as ipaddress objects (a range as its
    networks); [] when it names none that counts, or when one is followed by a word that turns it down."""
    out: List[Any] = []
    for m in _guest_ip_matches(request):
        out.extend(_guest_networks(m) or [])
    return out


def _guest_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """"IP 가 10.9.9.9 인 VM 찾아줘" came back as every VM's row -- 188 of them, none with that address, and nothing
    said so (2026-12-15). With an address or a block in the sentence only the VMs whose guest address is it (or in it)
    stay. `ip` is the one primary address VMware Tools reports; the caller says so when nothing matches."""
    import ipaddress
    if vm_dropped.no_address(request):
        return vm_dropped.without_address(rows)
    asked = guest_ips_asked(request)
    if not asked:
        return rows
    kept = []
    for r in rows:
        try:
            ip = ipaddress.ip_address(str(r.get("ip") or "").strip())
        except ValueError:
            continue                                   # no Tools, or no address yet
        if any(ip == a if not hasattr(a, "network_address") else (ip.version == a.version and ip in a) for a in asked):
            kept.append(r)
    return kept


def _vm_name_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape raw VM rows into the minimal rows a name search needs.

    Args:
        rows: Raw rows carrying name and runtime.powerState.

    Returns:
        One row per VM with columns name and power_state.
    """
    return [{
        "name": r.get("name"),
        "power_state": str(r.get("runtime.powerState") or ""),
    } for r in rows]


def _placement_rows(rows: List[Dict[str, Any]],
                    hosts: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """VM 이 지금 어느 ESXi 호스트에 올라가 있는지.

    REST 의 VM 목록에는 이 열이 없다. runtime.host 는 참조라서 이름을 얻으려면
    HostSystem 을 함께 읽어 moid 로 이어붙여야 한다.

    Args:
        rows: Raw VM rows carrying name, runtime.host and
            runtime.powerState.
        hosts: moid-keyed host table from `collect_map`, supplying each
            host's name and "_cluster".

    Returns:
        One row per VM with columns name, host, cluster and
        power_state.
    """
    out = []
    for r in rows:
        ref = r.get("runtime.host")
        moid = getattr(ref, "_moId", None) if ref is not None else None
        host = hosts.get(moid or "", {})
        out.append({
            "name": r.get("name"),
            "host": host.get("name") or "",
            "cluster": host.get("_cluster") or "",
            "power_state": str(r.get("runtime.powerState") or ""),
        })
    return out


_GB = 1024 ** 3


def _storage_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """할당량이 아니라 실제로 쓰고 있는 용량.

    thin provisioning 을 쓰면 할당 100GB 짜리 디스크가 실제로는 12GB 만
    차지한다. 데이터스토어가 왜 차는지는 이 열로만 설명된다.

    Args:
        rows: Raw VM rows carrying name, runtime.powerState and the
            summary.storage.* counters.

    Returns:
        One row per VM with columns name and power_state, plus used_GB
        and not_yet_used_GB when those counters were returned.
    """
    out = []
    for r in rows:
        used = r.get("summary.storage.committed")
        spare = r.get("summary.storage.uncommitted")
        row = {"name": r.get("name"),
               "power_state": str(r.get("runtime.powerState") or "")}
        if isinstance(used, (int, float)):
            row["used_GB"] = round(used / _GB, 1)
        if isinstance(spare, (int, float)):
            row["not_yet_used_GB"] = round(spare / _GB, 1)
        out.append(row)
    return out


def _local_now() -> datetime:
    """Now on the user's calendar (_local_tz): one place, so a test can stand on a chosen day."""
    return datetime.now(_local_tz())


def _local_tz():
    """The calendar the user lives in. "지난주" and "이번달" are judged in it,
    and creation dates are shown in it. VC_TZ, default Asia/Seoul; an
    unknown name falls back to UTC so the sweep never fails on a typo."""
    name = os.getenv("VC_TZ", "Asia/Seoul").strip() or "Asia/Seoul"
    try:
        return ZoneInfo(name)
    except Exception:                                   # noqa: BLE001
        # A Photon VM without tzdata has no zone files: Asia/Seoul silently
        # became UTC and a licence day near KST midnight came out one off
        # (review on #52 L4, the same here).
        if name in _FIXED_ZONES:
            return _FIXED_ZONES[name]
        log.warning("VC_TZ %r unknown here (no tzdata?); dates in UTC", name)
        return timezone.utc


# Zones with no daylight saving, usable without tzdata.
_FIXED_ZONES = {"Asia/Seoul": timezone(timedelta(hours=9), "KST"), "Asia/Tokyo": timezone(timedelta(hours=9), "JST"),
                "UTC": timezone.utc}


def _local_stamp(when: Any) -> str:
    """A timestamp as the user's calendar shows it: "2026-09-16 18:28 KST".

    Alarm times came back as raw ISO UTC ("2026-09-16T09:28:32.088999+00:00")
    in the 157 Playground; the minute in VC_TZ is what an operator reads.
    Naive values are taken as UTC (what pyVmomi hands over); anything that is
    not a datetime is returned as text.
    """
    if not isinstance(when, datetime):
        return str(when or "")
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    local = when.astimezone(_local_tz())
    return f"{local.strftime('%Y-%m-%d %H:%M')} {local.tzname() or ''}".strip()


def _local_day(when: Any) -> str:
    """A date as the user's calendar shows it ("2026-12-15"), "" for none."""
    if not isinstance(when, datetime):
        text = str(when or "").strip()
        return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(_local_tz()).strftime("%Y-%m-%d")


# ------------------------------------------------------------- VM uptime (2026-11-19)
def human_span(seconds: Optional[float]) -> str:
    """"12일 3시간", "5시간 20분", "40분": how long, at the two largest units; "" when unknown."""
    if seconds is None or seconds < 0:
        return ""
    minutes = int(seconds // 60)
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days}일 {hours}시간" if hours else f"{days}일"
    if hours:
        return f"{hours}시간 {mins}분" if mins else f"{hours}시간"
    return f"{mins}분"


# A guest whose OS has been up this much less than the VM has been powered on started again inside it.
GUEST_REBOOT_SLACK = 600
POWER_KO = {"poweredOff": "꺼짐", "suspended": "일시 중지(suspended)"}


def _uptime_rows(rows: List[Dict[str, Any]],
                 host_table: Optional[Dict[str, Dict[str, Any]]] = None,
                 now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """One row per VM: when it was last powered on and for how long, and how long its guest OS has run.

    "VM 업타임" and "<VM> 언제 켜졌어" had no answer (admin, 159 2026-11-19): nothing read the power-on
    time. runtime.bootTime is vCenter's "most recently powered on" timestamp (cleared at power-off);
    quickStats.uptimeSeconds is the guest OS's own uptime, through VMware Tools. They differ when the guest
    started again while the VM stayed on -- a reboot inside the guest, or a reset -- and `guest_restarted`
    says so without naming a cause (review R1-M3). It is judged only while Tools runs: a stopped Tools
    leaves its last uptime behind, which read as a reboot. A powered-on VM without a bootTime says
    "읽지 못함", never a made-up time; a powered-off VM has neither; a suspended one is said as suspended.

    `now` is the clock the spans are measured against, the present unless a caller fixes it: the tests built
    their VMs' boot times from one "now" and this function read another, so on a busy machine -- the suite takes
    more than GUEST_REBOOT_SLACK from import to this test -- a VM that never restarted read as restarted (#764 K-54).
    """
    now = now or datetime.now(timezone.utc)
    out = []
    for r in rows:
        power = str(r.get("runtime.powerState") or "")
        boot = r.get("runtime.bootTime")
        guest = r.get("summary.quickStats.uptimeSeconds")
        tools = str(r.get("guest.toolsRunningStatus") or "")
        on_seconds = None
        stamp = ""
        if isinstance(boot, datetime) and power == "poweredOn":
            when = boot if boot.tzinfo else boot.replace(tzinfo=timezone.utc)
            on_seconds = max(0.0, (now - when).total_seconds())
            stamp = _local_stamp(when)
        guest_seconds = (float(guest) if isinstance(guest, (int, float)) and guest > 0 and power == "poweredOn"
                         and tools in ("guestToolsRunning", "") else None)
        ref = r.get("runtime.host")
        moid = getattr(ref, "_moId", None) if ref is not None else None
        if power != "poweredOn":
            on_for = POWER_KO.get(power, power or "알 수 없음")
        else:
            on_for = human_span(on_seconds) if on_seconds is not None else "읽지 못함"
        restarted = (on_seconds is not None and guest_seconds is not None and tools == "guestToolsRunning"
                     and guest_seconds + GUEST_REBOOT_SLACK < on_seconds)
        out.append({"name": r.get("name"), "power_state": power, "powered_on": stamp, "on_for": on_for,
                    "guest_uptime": human_span(guest_seconds) if guest_seconds is not None else "",
                    "guest_restarted": "예" if restarted else "",
                    "host": str((host_table or {}).get(moid or "", {}).get("name") or ""),
                    # Sort keys, stripped before the table (the refine step).
                    "_on_seconds": on_seconds, "_guest_seconds": guest_seconds})
    return out


# One reading of the sentence for the order and the first line: they disagreed when only the order knew
# "짧은" (review R1-H2). "마지막" is not "recent": "VM 마지막으로 켜진 시간" asks for each VM's last power-on.
_UPTIME_REBOOT = re.compile(r"재부팅|재시작|리부팅|리부트|재기동|reboot|restart", re.I)
_UPTIME_RECENT = re.compile(r"최근|방금|(?<!마지)막\s*켜|새로|짧은|recent|latest|newest|shortest", re.I)


def uptime_wants_reboot(request: str) -> bool:
    return bool(_UPTIME_REBOOT.search(request or ""))


def uptime_wants_recent(request: str) -> bool:
    return uptime_wants_reboot(request) or bool(_UPTIME_RECENT.search(request or ""))


def uptime_order(rows: List[Dict[str, Any]], request: str = "") -> List[Dict[str, Any]]:
    """Powered-on VMs by uptime -- longest first, or newest first when the sentence asks for recent
    power-ons, short uptimes or restarts (then by the guest OS's uptime, which is what a restart resets) --
    then the ones whose time could not be read, then the rest, each by name."""
    recent = uptime_wants_recent(request)
    reboot = uptime_wants_reboot(request)

    def key(r: Dict[str, Any]):
        secs = r.get("_guest_seconds") if reboot and r.get("_guest_seconds") is not None else r.get("_on_seconds")
        group = 0 if secs is not None else 1 if r.get("power_state") == "poweredOn" else 2
        return (group, (secs or 0) if recent else -(secs or 0), str(r.get("name") or "").lower())
    return sorted(rows, key=key)


def _uptime_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The order the sentence asks for; the sort keys never reach the table."""
    ordered = uptime_order(rows, request)
    for r in ordered:
        r.pop("_on_seconds", None)
        r.pop("_guest_seconds", None)
    return ordered


def _uptime_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    on = [r for r in rows if r.get("power_state") == "poweredOn"]
    return {"vms": len(rows), "powered_on": len(on),
            "powered_off": sum(1 for r in rows if r.get("power_state") == "poweredOff"),
            "suspended": sum(1 for r in rows if r.get("power_state") == "suspended"),
            "guest_restarted": [r["name"] for r in on if r.get("guest_restarted")],
            "unread": [r["name"] for r in on if r.get("on_for") == "읽지 못함"]}


def _created_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape raw VM rows into creation date and age rows.

    Args:
        rows: Raw VM rows carrying name, config.createDate and
            runtime.powerState.

    Returns:
        One row per VM with columns name, created (ISO date, empty when
        unknown), age_days (None when unknown) and power_state.
    """
    now = datetime.now(timezone.utc)
    tz = _local_tz()
    out = []
    for r in rows:
        created = r.get("config.createDate")
        age = None
        stamp = ""
        hours = None
        if isinstance(created, datetime):
            when = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
            age = (now - when).days
            hours = (now - when).total_seconds() / 3600.0
            # The date the user's calendar shows (a VM made 23:30 UTC on
            # the 12th was made on the 13th in Seoul).
            stamp = when.astimezone(tz).date().isoformat()
        out.append({"name": r.get("name"), "created": stamp, "age_days": age,
                    "power_state": str(r.get("runtime.powerState") or ""),
                    # hour precision for "최근 24시간" windows; stripped by the
                    # refine step so it never reaches the table.
                    "_age_hours": hours})
    # Newest first: "최신 VM 5개" and "가장 최근에 만든 VM" read the top rows.
    out.sort(key=lambda r: (r["_age_hours"] is None, r["_age_hours"] or 0.0))
    return out


def _template_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The templates of a sweep of the VMs, by name."""
    return sorted(({"name": r.get("name"), "guest_OS": r.get("config.guestFullName") or "", "created": _created_rows([r])[0]["created"]}
                   for r in rows if r.get("config.template") is True), key=lambda r: str(r["name"] or "").lower())


def _hwversion_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape raw VM rows into virtual hardware version rows.

    Args:
        rows: Raw VM rows carrying name, config.version,
            config.guestFullName and runtime.powerState.

    Returns:
        One row per VM with columns name, hardware_version, guest_OS
        and power_state.
    """
    return [{
        "name": r.get("name"),
        "hardware_version": r.get("config.version") or "",
        "guest_OS": r.get("config.guestFullName") or "",
        "power_state": str(r.get("runtime.powerState") or ""),
    } for r in rows]


def _cleanup_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """정리 대상을 검토할 때 사람이 실제로 보는 것들을 한 줄로 모은다.

    "꺼진 VM 일곱 대를 검토해서 지울지 정하자" 는 VM 하나당 상세와 스냅샷과
    실사용 용량을 따로 읽어야 답이 나온다. 일곱 대면 스무 번이 넘는 왕복이고,
    Agent 런타임의 스텝 예산이 먼저 바닥난다. 사용자에게는 오류로만 보인다.
    한 번의 PropertyCollector 왕복으로 같은 것을 모은다.

    판단은 하지 않는다. 지워도 되는지는 사람이 정한다. 이 서버는 읽기 전용이라
    지울 수도 없다.

    Args:
        rows: Raw VM rows carrying name, runtime.powerState,
            summary.storage.committed, snapshot, config.createDate and
            config.guestFullName.

    Returns:
        One row per VM with columns name, power_state, guest_OS and
        snapshots, plus used_GB, oldest_snapshot_days, created and
        age_days when the underlying values were returned.
    """
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        used = r.get("summary.storage.committed")
        created = r.get("config.createDate")
        info = r.get("snapshot")

        count = 0
        oldest = None

        def walk(nodes):
            """Count snapshot nodes and track the oldest age, recursing."""
            nonlocal count, oldest
            for node in nodes or []:
                count += 1
                stamp = getattr(node, "createTime", None)
                if isinstance(stamp, datetime):
                    when = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                    age = (now - when).days
                    oldest = age if oldest is None else max(oldest, age)
                walk(getattr(node, "childSnapshotList", None))

        if info is not None:
            walk(getattr(info, "rootSnapshotList", None))

        row: Dict[str, Any] = {
            "name": r.get("name"),
            "power_state": str(r.get("runtime.powerState") or ""),
            "guest_OS": r.get("config.guestFullName") or "",
            "snapshots": count,
        }
        if isinstance(used, (int, float)):
            row["used_GB"] = round(used / _GB, 1)
        if oldest is not None:
            row["oldest_snapshot_days"] = oldest
        if isinstance(created, datetime):
            when = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
            row["created"] = when.date().isoformat()
            row["age_days"] = (now - when).days
        out.append(row)
    return out


# A power state named only to be left out: "전원 꺼진 VM 빼고", "켜져 있는 것 말고", "VMs except powered off ones". The state words
# alone are the filter ("꺼진 VM"), so such a sentence listed exactly the VMs it asked to leave out. The two have to be next
# to each other: "vCLS 빼고 켜진 VM", "켜진 VM 중 템플릿 제외" leave out something else and stay the filter.
# **Only the finished forms count** (QA of #1172): "빼고", "빼 줘", "말고", "제외하고", "필요 없고", "아닌 것", "제외" at the end. The bare
# stem read "꺼진 VM 빼도 돼?", "꺼진 VM 필요 없는 거 찾아줘", "꺼진 VM 제외됐어?" as "leave the off ones out" and answered a question
# about what may be deleted with the VMs that are running. "말고도" and "외에 … 도" add.
_POWER_STATE_KO = (r"(?P<ko>꺼진|꺼져\s*있는|켜진|켜져\s*있는|실행\s*중인)\s*(?:(?<![a-z])(?:vm|host)s?(?![a-z])|가상\s*머신|호스트|서버|것|거|애)?"
                   r"\s*(?:들)?\s*(?:만|은|는|을|를|이|건|걸|도)?\s*")
_POWER_STATE_EN = r"\s+(?:for\s+)?(?:the\s+|any\s+|those\s+)?powered[\s-]*(?P<en>on|off)(?![a-z])"
_POWER_SET_ASIDE = re.compile(
    _POWER_STATE_KO + r"(?:빼(?:고|\s*줘요?|\s*주세요)(?![가-힣])|뺀(?![가-힣])|말고(?!\s*도)|제외(?:시키)?(?:하)?고(?![가-힣])|제외한(?![가-힣])"
    r"|제외\s*해\s*(?:줘요?|주세요)|제외\s*[.!~]*\s*$|필요\s*없고|아닌\s*(?:것|거|(?<![a-z])(?:vm|host)s?(?![a-z])|가상\s*머신|호스트|서버|애)(?!\s*(?:맞|아니))"
    r"|(?:이외|외)(?:에는|에|의)?(?![가-힣])(?!.*도(?![가-힣])))"
    r"|(?<![a-z])(?:except|exclud(?:e|es|ing)|without|not|other\s+than)" + _POWER_STATE_EN, re.I)
# ... and one it asks NOT to leave out: "꺼진 VM 빼지 말고 보여줘", "제외 없이", "do not exclude powered off VMs". Every VM is the
# answer: neither the state nor its opposite is a filter.
_POWER_KEPT_IN = re.compile(
    _POWER_STATE_KO + r"(?:까지\s*)?(?:(?:빼(?:먹|놓|버리)?|빠뜨리|빠트리|제외(?:하|시키)|누락(?:하|시키))\s*지\s*(?:는|도)?\s*(?:말|마|않)"
    r"|(?:제외|예외|누락|빠짐|빼는\s*(?:것|거))\s*없이|(?:빼|제외하)고\s*싶지)"
    r"|(?:(?<![a-z])(?:not|never|without)|n['’]?t)\s+(?:to\s+)?(?:exclud(?:e|ing)|leav(?:e|ing)\s+out|omit(?:ting)?|skip(?:ping)?|hid(?:e|ing)"
    r"|filter(?:ing)?\s+out)" + _POWER_STATE_EN, re.I)


_POWER_NAMED = {"poweredoff": re.compile(r"꺼진|꺼져\s*있는|powered[\s-]*off", re.I),
                "poweredon": re.compile(r"켜진|켜져\s*있는|실행\s*중인|powered[\s-]*on", re.I)}


def power_left_out(request: str) -> Optional[frozenset]:
    """The power states the sentence leaves out, as vSphere names them, lowered; None when it says nothing of the kind.

    Args:
        request: The user's sentence.

    Returns:
        {"poweredoff"} for "꺼진 VM 빼고" (a suspended VM is not off, and stays), {"poweredoff", "suspended"} for "꺼진 VM 말고 켜진
        VM", which names the state it wants, and nothing at all for "꺼진 VM 빼지 말고": every VM is the answer.
    """
    text = request or ""
    if _POWER_KEPT_IN.search(text):
        return frozenset()
    found = _POWER_SET_ASIDE.search(text)
    if not found:
        return None
    off = found.group("en").lower() == "off" if found.group("en") else found.group("ko").startswith("꺼")
    aside, other = ("poweredoff", "poweredon") if off else ("poweredon", "poweredoff")
    rest = f"{text[:found.start()]} {text[found.end():]}"
    return frozenset({aside, "suspended"} if _POWER_NAMED[other].search(rest) else {aside})


def _cleanup_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """Keep only powered-off VMs when the request asks for them.

    Args:
        rows: Rows from `_cleanup_rows`.
        request: The user's sentence, matched with whitespace and
            punctuation removed.

    Returns:
        The powered-off subset, or all rows when no such word appears.
    """
    left_out = power_left_out(request)
    if left_out is not None:
        return [r for r in rows if r["power_state"].lower() not in left_out]
    text = re.sub(r"[^a-z0-9가-힣]+", "", request.lower())
    if any(w in text for w in ("꺼진", "꺼져", "poweredoff", "poweroff", "중지")):
        return [r for r in rows if r["power_state"].lower() == "poweredoff"]
    return rows


def _cleanup_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarise the cleanup review rows without judging them.

    Args:
        rows: Rows from `_cleanup_rows`.

    Returns:
        {"vms": ..., "used_GB_total": ..., "with_snapshots": ...,
        "decision": ...}, where decision states that this read-only
        server neither decides nor deletes.
    """
    used = sum(r.get("used_GB") or 0 for r in rows)
    return {"vms": len(rows), "used_GB_total": round(used, 1),
            "with_snapshots": sum(1 for r in rows if r["snapshots"]),
            "decision": "This server does not judge and cannot delete. "
                        "Present the rows and let the user decide."}


def _vm_datastore_rows(rows: List[Dict[str, Any]],
                       stores: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """VM 이 어느 데이터스토어를 쓰는지.

    vCenter 9.1 의 `/api/vcenter/vm` 에는 datastores 필터가 없다. REST 로는
    "이 데이터스토어를 쓰는 VM" 을 물을 방법이 아예 없다는 뜻이다. VM 의
    datastore 속성은 참조 목록이라 이름을 얻으려면 Datastore 도 함께 읽어
    moid 로 이어붙여야 한다.

    Args:
        rows: Raw VM rows carrying name, datastore, runtime.powerState
            and the summary.storage.* counters.
        stores: moid-keyed datastore table from `collect_map`.

    Returns:
        One row per VM with columns name, datastores (names, in order
        and deduplicated) and power_state, plus provisioned_GB
        (committed plus uncommitted) when those counters were returned.
    """
    out = []
    for r in rows:
        refs = r.get("datastore") or []
        names = []
        for ref in refs if isinstance(refs, (list, tuple)) else [refs]:
            moid = getattr(ref, "_moId", None)
            entry = stores.get(moid or "", {})
            found = entry.get("name")
            if found and found not in names:
                names.append(found)
        row = {
            "name": r.get("name"),
            "datastores": names,
            "power_state": str(r.get("runtime.powerState") or ""),
        }
        # "디스크를 가장 많이 할당받은 VM 5개와 그 VM 들이 쓰는 데이터스토어"
        # 처럼 크기와 위치를 함께 묻는 문장이 실제로 온다. 이 열이 없으면
        # 정렬할 것이 없어 아무 다섯 줄이 상위 다섯으로 나간다.
        used = r.get("summary.storage.committed")
        spare = r.get("summary.storage.uncommitted")
        if isinstance(used, (int, float)) or isinstance(spare, (int, float)):
            total = (used or 0) + (spare or 0)
            row["provisioned_GB"] = round(total / _GB, 1)
        out.append(row)
    return out


def _vm_datastore_refine(rows: List[Dict[str, Any]],
                         request: str) -> List[Dict[str, Any]]:
    """문장에 데이터스토어 이름이 들어 있으면 그것을 쓰는 VM 만.

    Args:
        rows: Rows from `_vm_datastore_rows`.
        request: The user's sentence, searched for any datastore name
            appearing in the rows.

    Returns:
        Rows using a named datastore, or all rows when none was named.
    """
    wanted = vm_conditions.said_names((name for row in rows for name in row["datastores"]), request)
    if not wanted:
        return rows
    return [r for r in rows if any(n in wanted for n in r["datastores"])]


def _vm_datastore_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count how many VMs sit on each datastore.

    Args:
        rows: Rows from `_vm_datastore_rows`; a VM with no datastore is
            counted under "(unknown)".

    Returns:
        {"vms": ..., "vms_per_datastore": {name: count}}.
    """
    per: Dict[str, int] = {}
    for r in rows:
        for name in r["datastores"] or ["(unknown)"]:
            per[name] = per.get(name, 0) + 1
    return {"vms": len(rows), "vms_per_datastore": per}


def _named_refs(refs: Any, table: Dict[str, Dict[str, Any]]) -> List[str]:
    """moid 참조 목록을 이름 목록으로. 순서 유지, 중복 제거.

    Args:
        refs: One managed object reference or a list of them; None
            entries are skipped.
        table: moid-keyed lookup table from `collect_map`.

    Returns:
        The referenced names, in order and without duplicates.
    """
    out: List[str] = []
    for ref in refs if isinstance(refs, (list, tuple)) else [refs]:
        if ref is None:
            continue
        moid = getattr(ref, "_moId", None)
        found = (table.get(moid or "") or {}).get("name")
        if found and found not in out:
            out.append(found)
    return out


def _resource_pool_rows(rows: List[Dict[str, Any]],
                        pools: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """VM 이 어느 리소스 풀에 들어 있는지.

    REST 의 resource_pools 필터는 식별자만 받는다. 그래서 모델은 풀 목록을
    먼저 부르고, 풀마다 VM 목록을 한 번씩 더 부른다. 실환경에서 다섯 번을
    부르다 턴이 죽었다. 여기서는 한 번에 이어붙인다.

    Args:
        rows: Raw VM rows carrying name, resourcePool and
            runtime.powerState.
        pools: moid-keyed resource pool table from `collect_map`.

    Returns:
        One row per VM with columns name, resource_pool (the first pool
        name, empty when none) and power_state.
    """
    out = []
    for r in rows:
        names = _named_refs(r.get("resourcePool"), pools)
        out.append({"name": r.get("name"),
                    "resource_pool": names[0] if names else "",
                    "power_state": str(r.get("runtime.powerState") or "")})
    return out


def _resource_pool_refine(rows, request: str):
    """문장에 풀 이름이 있으면 그 풀의 VM 만.

    Args:
        rows: Rows from `_resource_pool_rows`.
        request: The user's sentence, searched for any pool name that
            appears in the rows.

    Returns:
        Rows in a named pool, or all rows when no pool was named.
    """
    known = {r["resource_pool"] for r in rows if r["resource_pool"]}
    aside, said = vm_conditions.pools_aside(known, request)
    # Whole: "prod2 리소스 풀의 VM" was the VMs of prod.
    wanted = [n for n in vm_conditions.said_names(known, re.sub(r"(?<=[A-Za-z0-9])[-_](?=(?:리소스\s*)?풀)", " ", said if aside else request or "")) if n not in aside]
    if aside and not wanted:
        # One whose pool was not read may be in the one left out: neither side has it, and the first line says so.
        return [r for r in rows if r["resource_pool"] and r["resource_pool"] not in aside]
    return [r for r in rows if r["resource_pool"] in wanted] if wanted else rows


def _resource_pool_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count how many VMs sit in each resource pool.

    Args:
        rows: Rows from `_resource_pool_rows`; a VM with no pool is
            counted under "(none)".

    Returns:
        {"vms": ..., "vms_per_resource_pool": {name: count}}.
    """
    per: Dict[str, int] = {}
    for r in rows:
        key = r["resource_pool"] or "(none)"
        per[key] = per.get(key, 0) + 1
    return {"vms": len(rows), "vms_per_resource_pool": per}


def _vm_network_rows(rows: List[Dict[str, Any]],
                     networks: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """VM 이 어느 포트그룹에 붙어 있는지.

    Args:
        rows: Raw VM rows carrying name, network and
            runtime.powerState.
        networks: moid-keyed network table from `collect_map`.

    Returns:
        One row per VM with columns name, networks (port group names,
        in order and deduplicated), power_state and the VM's size
        (cpu_count, memory_GiB).
    """
    out = []
    for r in rows:
        out.append({"name": r.get("name"),
                    "networks": _named_refs(r.get("network"), networks),
                    "power_state": str(r.get("runtime.powerState") or "")})
        # "seg-test 에 붙은 VM" 다음에 오는 질문이 거의 늘 "그 VM 들 크기는?"
        # 이었다. 같은 sweep 이 이미 돌았으니 두 열을 더하면 호출이 하나
        # 줄고, 한 질문 한 호출 원칙(규칙 4)에 맞는다.
        _add_vm_sizing(out[-1], r)
    return out


def _vm_network_refine(rows, request: str):
    """Keep only VMs on a port group named in the request.

    Args:
        rows: Rows from `_vm_network_rows`.
        request: The user's sentence, searched for any network name
            that appears in the rows.

    Returns:
        Rows on a named port group, or all rows when none was named.
    """
    wanted = vm_conditions.said_names((n for r in rows for n in r["networks"]), request)
    if not wanted:
        return rows
    return [r for r in rows if any(n in wanted for n in r["networks"])]


def _vm_network_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count how many VMs are attached to each port group.

    Args:
        rows: Rows from `_vm_network_rows`; a VM on no network is
            counted under "(none)".

    Returns:
        {"vms": ..., "vms_per_network": {name: count}}.
    """
    per: Dict[str, int] = {}
    for r in rows:
        for name in r["networks"] or ["(none)"]:
            per[name] = per.get(name, 0) + 1
    return {"vms": len(rows), "vms_per_network": per}



def _vlan_text(setting: Any) -> str:
    """A port group's VLAN as the UI shows it.

    Args:
        setting: The port group's `config.defaultPortConfig`; its `vlan`
            is one of three spec types, or absent on a non-VMware switch.

    Returns:
        "100", "trunk 100-200, 300", "pvlan 5", "0" (none), or "".
    """
    vlan = getattr(setting, "vlan", None) if setting is not None else None
    if vlan is None:
        return ""
    if hasattr(vlan, "pvlanId"):
        return f"pvlan {vlan.pvlanId}"
    ids = getattr(vlan, "vlanId", None)
    if isinstance(ids, (list, tuple)):
        parts = []
        for r in ids:
            start, end = getattr(r, "start", None), getattr(r, "end", None)
            parts.append(f"{start}-{end}" if start != end else f"{start}")
        return "trunk " + ", ".join(parts) if parts else "trunk"
    return str(ids) if ids is not None else ""


def _dvs_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """분산 가상 스위치 목록. REST 에는 스위치 엔드포인트가 없다.

    Args:
        rows: Raw DistributedVirtualSwitch rows carrying name, summary.*
            and config.maxMtu.

    Returns:
        One row per switch with columns name, version, hosts, portgroups,
        ports, mtu, uuid.
    """
    out = []
    for r in rows:
        info = r.get("summary.productInfo")
        names = r.get("summary.portgroupName") or []
        # maxMtu lives on VMwareDVSConfigInfo, the subclass; asking the
        # property collector for "config.maxMtu" on the base type is an
        # InvalidProperty (2026-10-06). Read the whole config and look.
        config = r.get("config")
        out.append({
            "name": r.get("name"),
            "version": str(getattr(info, "version", "") or "") if info is not None else "",
            "hosts": r.get("summary.numHosts") or 0,
            "portgroups": len(names),
            "ports": r.get("summary.numPorts") or 0,
            "mtu": getattr(config, "maxMtu", "") if config is not None else "",
            "uuid": r.get("summary.uuid") or "",
        })
    return out


def _dvpg_rows(rows: List[Dict[str, Any]],
               switches: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """분산 포트그룹 목록: 어느 스위치의 것인지, VLAN, 포트 수, 붙은 VM 수.

    REST 의 network 목록은 이름과 종류뿐이라 VLAN 과 스위치를 못 준다.

    Args:
        rows: Raw DistributedVirtualPortgroup rows.
        switches: moid-keyed switch table from `collect_map`.

    Returns:
        One row per port group with columns name, switch, vlan, ports,
        binding, vms, uplink.
    """
    out = []
    for r in rows:
        ref = r.get("config.distributedVirtualSwitch")
        moid = getattr(ref, "_moId", None) if ref is not None else None
        out.append({
            "name": r.get("name"),
            "switch": switches.get(moid or "", {}).get("name") or "",
            "vlan": _vlan_text(r.get("config.defaultPortConfig")),
            "ports": r.get("config.numPorts") or 0,
            "binding": str(r.get("config.type") or ""),
            "vms": len(r.get("vm") or []),
            "uplink": bool(r.get("config.uplink")),
        })
    return out


def _dvpg_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """업링크 포트그룹은 보통 묻는 대상이 아니다. "업링크" 라고 해야 보인다."""
    text = (request or "").lower()
    if "업링크" in text or "uplink" in text:
        return rows
    return asked_plainly.with_vlan([r for r in rows if not r.get("uplink")], request)


# A sweep that reads its own sentences (FleetQuery.owns_sentence) is asked in more ways than the documents'
# sweep_beats_kb knows: "스토리지 경로 자주 끊겨?", "show storage path status", "rainbow-sr02-ds-02 경로 괜찮아?" went to an
# article that shares a word with them once the KB was loaded -- on 159, never in the unit tests, which run with no KB
# (#774, #775). Such a sentence is the sweep's when it is a question or asks a state, and has no word in it but the
# ones the sweep knows. The first cut took every one of them that had no how-to word of the documents' list, and that
# list has no "best practice", "troubleshooting", "명령어", "어디서": "storage path health best practice?" and "NIC 카운터
# 확인 명령어는?" left their articles for the table (Q774r6-1, Q775r5-1). A word the sweep does not know leaves the
# sentence where the documents' own ladder puts it, as on main. A symptom told as it stands ("스토리지 경로 끊김",
# "vmnic 링크가 간헐적으로 끊겨") asks nothing and keeps its article, as before. (Here and not in kb.py: that file is
# one with NSX's.)
_ASKS_STATE = re.compile(r"\?\s*$|상태|현황|(?<![a-z])(?:status|state|health)(?![a-z])", re.I)
_SWEEP_PARTICLE = re.compile(r"(?:들|별)?(?:에서의|에서는|에서|에는|에도|으로|의|에|은|는|이|가|을|를|도|로|와|과|만)?$")
# A number with its unit ("7일", "24시간", "2개가"), a run of Latin letters and digits, a run of Hangul.
_SWEEP_WORD = re.compile(r"\d+(?:[.:/-]\d+)*(?:개월|시간|주일|개|대|건|번|회|분|초|일|주|달|월|년|시)?(?:간|째|야|이야)?"
                         r"(?:에서|에는|의|에|은|는|이|가|을|를|도|로|만)?(?![0-9a-z가-힣])"
                         r"|[0-9a-z](?:[0-9a-z._:-]*[0-9a-z])?|[가-힣]+", re.I)
# A name: a word with a digit in it ("esx08", "rainbow-sr02-ds-02", "vmnic3", a device id) or a dotted one
# ("esx.rainbow.lab"). A hyphen alone makes none -- "best-practice" and "trouble-shooting" are words.
_SWEEP_NAME = re.compile(r"(?=.*\d)[0-9a-z._:-]+|[0-9a-z-]{2,}(?:\.[0-9a-z-]{2,})+", re.I)
# When it is asked of, said by what happened before: "재부팅 후", "패치 이후", "펌웨어 교체한 뒤로". The word or two
# before the marker say when, whatever they are, and ask nothing.
_SWEEP_SINCE = re.compile(r"(?:(?<=\s)|^)(?:(?:[0-9a-z가-힣._-]+\s+){0,2}(?:이후|직후|이전|후|뒤|전)"
                          r"|[0-9a-z가-힣._-]{2,}(?:이후|직후|후))(?:에|로|부터|에는)?(?=\s)", re.I)

# The endings a state is asked in, written once and put after each predicate's own stems (said): the plain and the
# polite ("끊겨/끊겨요"), the past ("끊겼어/끊겼나요/끊겼습니까"), the stem's ("끊기나요/끊기는지/끊기죠") and the
# adnominal's ("끊긴/끊긴지/끊긴가요"). Each verb once had its endings listed by hand, and the polite ones were not
# there: "스토리지 경로 자주 끊겨요?", "괜찮나요?", "vmnic 링크 괜찮은가요?" went back to the article (Q774r7-1,
# Q775r6-1). What is not an ending here stays a word nobody knows: "끊기면", "끊기려면", "끊겨서", "끊길 때".
_END_PAST = r"(?:어|어요|나|나요|니|습니까|는지|던|을까|을까요|지|죠|지요|네|네요|었어|었어요|었나|었나요|었는지|었습니까)"
_END_STEM = r"(?:나|나요|니|는지|는가|는가요|습니까|을까|을까요|지|죠|지요|네|네요|고)"
_END_IS = r"(?:이야|이에요|예요|야|이니|인가|인가요|인지|입니까|이죠|이지|죠|일까|일까요|이었어|이었어요|였어|였어요|인|임)"


def said(polite: str, past: str, stem: str, adnominal: str, *fused: str) -> str:
    """The forms one predicate is asked in, as a pattern: said("끊겨", "끊겼", "끊기", "끊긴", "끊깁니까", "끊길까")."""
    return "|".join([rf"{polite}요?", past + _END_PAST, stem + _END_STEM, rf"{adnominal}(?:지|가|가요|데|데요)?", *fused])


# The words any of these sweeps is asked with. A state and its predicate, in every ending above; what is asked for
# ("보여줘", "알려주세요", "확인 부탁드립니다"); and the words that put no question of their own into a sentence: whose it
# is and where ("우리", "운영 클러스터"), how often and since when ("요즘", "자꾸", "매일", "툭하면"), how much and which
# of them ("너무", "가장", "제일", "어디", "top"). Wide on purpose -- without them "우리 스토리지 경로 괜찮아?" goes back to
# the article the 159 run failed on. What is not here is every word that asks something else: a way, a cause, a
# meaning, a command, a threshold, 왜 · 뭐 · 어디서.
_SWEEP_ASKED_WITH = re.compile(
    said("있어", "있었", "있", "있는") + "|" + said("없어", "없었", "없", "없는")
    + "|" + said("끊겨", "끊겼", "끊기", "끊긴", "끊깁니까", "끊길까", "끊길까요", "끊김")
    + "|" + said("끊어져", "끊어졌", "끊어지", "끊어진", "끊어집니까", "끊어질까", "끊어질까요")
    + "|" + said("죽어", "죽었", "죽", "죽은") + "|" + said("떨어져", "떨어졌", "떨어지", "떨어진", "떨어집니까")
    + "|" + said("많아", "많았", "많", "많은", "많이")
    + "|" + said("괜찮아", "괜찮았", "괜찮", "괜찮은")
    + "|" + said("다운돼", "다운됐", "다운되", "다운된", "다운됩니까", "다운될까", "다운될까요", "다운되었" + _END_PAST)
    + "|" + said("발생해", "발생했", "발생하", "발생한", "발생합니까", "발생할까", "발생할까요")
    + "|나요|났" + _END_PAST + "|나(?:나요|는지|고|죠)|난|납니까"
    + rf"|(?:상태|정상|문제|장애|단절|다운|발생){_END_IS}?"
    + "|(?:이상|문제)(?:" + said("없어", "없었", "없", "없는") + ")|이상(?:해|해요|한|한지|한가요|합니까)?"
    + rf"|현황|헬스|어때|어때요|어떤가|어떤가요|어떤지|어떻습니까|어떨까|(?:것|거|데|곳|쪽){_END_IS}?|게|건|건가|건가요|건지"
    r"|(?:보여|알려|확인해|점검해|체크해|봐)(?:줘|줘요|주세요|줄래|줄래요|주실래요|주십시오|주시겠어요|주시죠|줄|주실)"
    r"|보여|확인|확인해|확인해요|점검|점검해|체크|체크해|줘|줘요|주세요|줄래|줄래요|부탁|부탁해|부탁해요|부탁드려요|부탁드립니다"
    r"|부탁합니다"
    r"|우리|저희|이|그|저|운영|개발|상용|환경|클러스터|데이터센터|센터|사이트|서버|장비|시스템|인프라|vcenter|vsphere"
    r"|clusters?|datacenters?|prod|production|dev"
    r"|요즘|요새|최근|오늘|지금|현재|아직|아직도|여전히|갑자기|방금|아까|계속|자꾸|또|다시|자주|가끔|종종|매번|항상|평소"
    r"|간헐적|간헐적으로|수시로|매일|매주|툭하면|걸핏하면|종일|하루종일|내내|늘|맨날"
    r"|어제|그제|엊그제|어젯밤|간밤|주말|오전|오후|아침|저녁|낮|밤|새벽"
    r"|너무|많이|좀|조금|약간|꽤|심하게|혹시|정말|진짜|다|전부|전체|모든|모두|각|이렇게|그렇게"
    r"|가장|제일|젤|어디|어디야|어디예요|어디인가요|어디입니까|어떤|어느|순서대로|순서로|순으로|순"
    r"|중|적|동안|몇|개|개야|개예요|개인가요|수"
    r"|is|are|the|of|on|for|in|at|any|all|show|check|there|now|my|our|we|do|does|have|has|it|this|that|still|again"
    r"|often|keep|keeps|currently|today|right|top|most|which|where|ok|okay"
    r"|yesterday|tonight|morning|afternoon|evening|night|weekend|over|during|last|past", re.I)


def says_only(request: str, known: Callable[[str], bool]) -> bool:
    """Whether the sentence has no word in it but names, numbers, the words these sweeps are asked with and the words
    `known` takes (a particle after any of them aside)."""
    text = _SWEEP_SINCE.sub(" ", " ".join((request or "").lower().split()))
    for word in _SWEEP_WORD.findall(text):
        if word[0].isdigit() or (word[0].isascii() and _SWEEP_NAME.fullmatch(word)):
            continue
        stem = word if word[0].isascii() else _SWEEP_PARTICLE.sub("", word)
        if stem and not any(_SWEEP_ASKED_WITH.fullmatch(w) or known(w) for w in {word, stem}):
            return False
    return True


def state_ask_beats_kb(request: str, known: Callable[[str], bool],
                       asked: Optional[Callable[[str], bool]] = None) -> bool:
    """Whether a sweep that reads its own sentences should answer instead of the documents: the sentence is a question
    or asks a state (or what `asked` takes), and says nothing but the words the sweep knows (`known`)."""
    from .kb import without_state_ask          # "상태 어떻게 돼 있어?" asks the state: read without the "어떻게 돼"
    text = without_state_ask((request or "").strip())
    if not (_ASKS_STATE.search(text) or (asked is not None and asked(text))):
        return False
    return says_only(text, known)


class FleetQuery:
    """전수 속성 질의 하나. 어떤 문장이 오면 무엇을 가져와 어떻게 거를지.

    One fleet-wide property query: which requests it answers, what to
    read from vSphere, and how to shape and narrow the result.

    This is the extension point of this module. A new capability is a
    new FleetQuery appended to FLEET_QUERIES; the routing code around
    it does not change. Each entry declares the object type and
    property paths to sweep, a `shape` callback that turns raw rows
    into presentable ones, the words that select it, and optional
    `refine` and `summary` callbacks.

    Matching: `required` is a list of synonym groups and every group
    must match. The request is compared with whitespace and
    punctuation removed, so entries must be written without spaces
    ("resourcepool", not "resource pool").
    """

    def __init__(self, key: str, kind_name: str, properties: List[str],
                 shape: Callable[..., List[Dict[str, Any]]],
                 required: List[List[str]],
                 refine: Optional[Callable[[List[Dict[str, Any]], str], List[Dict[str, Any]]]] = None,
                 summary: Optional[Callable[[List[Dict[str, Any]]], Dict[str, Any]]] = None,
                 note: str = "",
                 join_kind_name: str = "", join_properties: Optional[List[str]] = None,
                 by_name: bool = False, covers_topics: tuple = (),
                 absent_means_none: bool = False, absent_note: str = "",
                 exclude: tuple = (), method: str = "",
                 order: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None,
                 method_takes_request: bool = False,
                 accept: Optional[Callable[[str], bool]] = None,
                 owns_sentence: Optional[Callable[[str], bool]] = None):
        """Declare one fleet-wide query.

        Args:
            key: Stable identifier for this query, used in results and
                tests.
            kind_name: Name of the vim managed object type to sweep, held
                as a string so the module imports without pyVmomi present.
            properties: Property paths to fetch for each swept object.
            shape: Callback turning raw rows into presentable rows. Called
                with the rows alone, or with the join table as a second
                argument when join_kind_name is set.
            required: Synonym groups; the query matches only when every
                group has at least one entry present in the request. The
                request is compared with whitespace and punctuation
                removed, so entries must be written without spaces.
            refine: Optional callback (rows, request) -> rows narrowing the
                result to what the sentence actually asked for.
            summary: Optional callback (rows) -> dict of aggregate counts
                returned alongside the rows.
            note: English explanation of what the query returns and why
                REST cannot answer it; carried back with the result.
            join_kind_name: Optional second vim type to read so that moid
                references in the rows can be resolved to names.
            join_properties: Property paths for that second sweep; defaults
                to ["name"]. Add "parent" to also get "_cluster".
            by_name: True when this query must answer even if the request
                names a single VM, because REST has no equivalent endpoint.
            covers_topics: Roadmap topics this query may answer despite the
                gate that would otherwise defer them.
            absent_means_none: True when the result holds only objects that
                have the thing, so a name missing from it means "none"
                rather than a failed lookup.
            absent_note: English sentence explaining that absence, shown
                when a requested name is missing and absent_means_none.
        """
        self.key = key
        self.kind_name = kind_name          # vim 타입 이름. import 시점 회피용
        self.properties = properties
        self.shape = shape
        self.required = required            # [[동의어...], [동의어...]] 모두 만족해야 매칭
        self.refine = refine
        self.summary = summary
        self.note = note
        # 두 번째 종류를 함께 읽어 moid 로 이어붙일 때. VM 의 runtime.host 는
        # 참조일 뿐이라 호스트 이름을 얻으려면 HostSystem 도 읽어야 한다.
        self.join_kind_name = join_kind_name
        self.join_properties = join_properties or ["name"]
        # REST 에 대응하는 엔드포인트가 없어서, VM 이름이 주어져도 이 경로로
        # 답해야 하는 질의. 스냅샷과 배치가 그렇다.
        self.by_name = by_name
        # 로드맵 게이트가 "다음 제품 담당" 이라고 막는 주제 중, 이 질의가 실제로
        # 답할 수 있는 것. "실제 디스크 사용량" 은 사용량이라는 말 때문에 성능
        # 질문으로 잡히지만 돌려주는 값은 정적인 점유 용량이다. 여기 적힌 주제에
        # 한해서만 게이트를 넘어선다.
        self.covers_topics = covers_topics
        # 결과에 "있는 것만" 담기는 조회인가. 그렇다면 어떤 VM 이 결과에 없다는
        # 것은 이름이 틀렸다는 뜻이 아니라 그 VM 에는 없다는 뜻이다.
        self.absent_means_none = absent_means_none
        self.absent_note = absent_note
        # Words that unmatch this query even when `required` matches:
        # "GPU 가 꽂힌 호스트와 모델" is the host-hardware question, not
        # the per-VM vGPU list that "gpu" alone would select (2026-10-16).
        self.exclude = tuple(exclude)
        # A VimClient method to call instead of a property sweep, for data
        # that only a managed-object method returns (LLDP neighbours come
        # from QueryNetworkHint, not from a property path).
        self.method = method
        # The order rows go out in when the caller gave no sort. Without one
        # the rows go by name, which puts an upgrade list in alphabetical
        # order instead of oldest-first (sweep C, 2026-11-02).
        self.order = order
        # The method reads the sentence itself: the event window ("지난 3일")
        # has to be known before the query is sent, not applied after.
        self.method_takes_request = method_takes_request
        # A last test on the sentence for what word lists cannot say ("역할" only with a host named, #737 A).
        self.accept = accept
        # `accept` leaves the how-to, cause, document and log sentences out itself. Of the sentences it takes, the ones
        # this says are the sweep's even with the documents loaded (see state_ask_beats_kb); None for none.
        self.owns_sentence = owns_sentence

    def kind(self):
        """Resolve the swept object type.

        Returns:
            The vim managed object class named by `kind_name`.

        Raises:
            VimUnavailable: If pyVmomi is not installed.
        """
        return self._type(self.kind_name)

    # 이 조회가 무엇에 대한 것인지. 다음 턴의 "정렬해서 20개만" 이 같은
    # 주제인지 판단할 때 쓴다.
    _SUBJECTS = {"VirtualMachine": "vm", "HostSystem": "host",
                 "Datastore": "datastore", "ClusterComputeResource": "cluster",
                 "Network": "network", "ResourcePool": "resource-pool",
                 "DistributedVirtualSwitch": "dvs",
                 "DistributedVirtualPortgroup": "dvportgroup"}

    @property
    def subject_leaf(self) -> str:
        """Short name for what this query is about.

        Returns:
            The subject leaf for `kind_name` ("vm", "host", "datastore",
            "cluster", "network", "resource-pool"), or "" if unmapped.
        """
        return self._SUBJECTS.get(self.kind_name, "")

    def join_kind(self):
        """Resolve the joined object type, if this query has one.

        Returns:
            The vim class named by `join_kind_name`, or None when unset.

        Raises:
            VimUnavailable: If pyVmomi is not installed.
        """
        return self._type(self.join_kind_name) if self.join_kind_name else None

    @staticmethod
    def _type(name: str):
        """Look up a vim managed object class by name.

        Args:
            name: Attribute name on the pyVmomi `vim` module.

        Returns:
            The named vim class.

        Raises:
            VimUnavailable: If pyVmomi is not installed.
        """
        if not AVAILABLE:
            raise VimUnavailable(
                "pyVmomi is not installed on this server. Install it into the "
                "service venv and restart, or set VC_ENABLE_VIM=false.")
        return getattr(vim, name)


# #830 K-69 (#808 R808b-3): "Tools 레벨 낮은 VM"·"Tools 업데이트 안 된 VM" listed the first page of every VM. Only these whole
# sentences are the upgrade-needed subset -- #808 read the words anywhere and took "… 낮은 VM 말고 최신인 VM" backwards, another
# thing's version ("VM 버전 낮은 VM 의 Tools 상태") as the Tools version and a sort request as a filter (R808c-1~3).
# 문장 전체가 이 꼴일 때만 업그레이드 필요 VM -- 낱말로 읽던 #808 은 부정·다른 대상의 버전·정렬을 거르기로 읽었다.
_LOW_TOOLS = re.compile(
    r"(?:vmware\s*)?tools\s*(?:의\s*)?(?:(?:버전|레벨|level|수준)\s*(?:이|가)?\s*낮은"
    r"|(?:가\s*)?업데이트\s*(?:가\s*)?(?:안\s*된|되지\s*않은|필요한))"
    r"\s*(?:vm|가상\s*머신)(?:들)?(?:\s*(?:목록\s*)?(?:보여\s*줘|보여\s*주세요|알려\s*줘|있어|있나요|있니))?\s*[?？.!]*",
    re.I)


def low_tools_sentence(request: str) -> bool:
    """The whole sentence asks for the VMs whose Tools need an upgrade, in words other than 업그레이드/오래된 (#830 K-69)."""
    return bool(_LOW_TOOLS.fullmatch((request or "").strip()))


# "VMware Tools 안 깔린 VM 중 전원 켜진 것만" was every VM that is on. Not where those are left out ("안 깔린 VM 빼고"): that sentence is read as before.
_NOT_PUT_ON = re.compile(r"(?:안깔(?:린|려있는)|깔리지않은|깔려있지않은)(?!(?:vm|가상머신|것|거|게|애)*(?:들)*(?:은|는|을|를|이|가)?(?:빼|말고|제외|아닌|아니))")
# "버전 오래되거나 안 깔린 VM", "안 깔린 VM 이랑 꺼진 VM": one of two, and the list of those alone would leave the other out.
_BESIDE_ANOTHER = re.compile(r"거나|또는|혹은|아니면|그리고|및|(?<![a-z])or(?![a-z])|(?:깔린|않은|있는)\s*(?:(?:vm|가상\s*머신|것|거)\s*(?:들)?)\s*(?:이랑|랑|과|와|하고)(?![가-힣])", re.I)


def _tools_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """Narrow VMware Tools rows to the subset the request asks about.

    Args:
        rows: Rows from `_tools_rows`.
        request: The user's sentence, matched with whitespace and
            punctuation removed; words for not installed, for upgrade
            needed and for not running each select a different subset.

    Returns:
        The matching subset, or all rows when no such word appears.
    """
    text = re.sub(r"[^a-z0-9가-힣]+", "", request.lower())
    def has(*words):
        """True when any of the words appears in the stripped request."""
        return any(w in text for w in words)
    rows = tools_host_filter(rows, request)
    # A power-state clause narrows first: "켜져 있는데 Tools 가 안 도는" is
    # asking about running VMs only, and a powered-off VM's Tools are not
    # running by definition -- listing those would drown the real answer.
    left_out = power_left_out(request)
    if left_out is not None:
        rows = [r for r in rows if str(r.get("power_state") or "").lower() not in left_out]
    elif has("켜져", "켜진", "켜있", "poweredon", "runningvm", "실행중인"):
        rows = [r for r in rows if r.get("power_state") == "poweredOn"]
    elif has("꺼져", "꺼진", "poweredoff"):
        rows = [r for r in rows if r.get("power_state") == "poweredOff"]
    # "Tools 가 없는 VM", "Tools 없이" -- not installed, said plainly.
    if has("미설치", "notinstalled", "설치안", "tools없", "toolsx없", "없는vm",
           "없이", "설치되지", "설치되어있지") or _NOT_PUT_ON.search(text) and not _BESIDE_ANOTHER.search(request):
        return [r for r in rows if r["tools_status"] in
                ("toolsNotInstalled", "unknown")]
    # Rows shaped here carry the Korean word; rows built elsewhere (the profile
    # tests, an older table) may still carry vSphere's own -- both are read.
    def status(r):
        return TOOLS_VERSION_KO.get(str(r.get("version_status") or ""), str(r.get("version_status") or ""))
    if has("업그레이드", "upgrade", "구버전", "오래된", "outdated") or low_tools_sentence(request):
        return [r for r in rows if status(r) in TOOLS_NEEDS_UPGRADE + ("너무 새 버전",)
                or r["tools_status"] == "toolsOld"]
    # "최신 버전이 설치된 VM": vSphere's own verdict is guestToolsCurrent.
    # guestToolsUnmanaged (open-vm-tools kept by the guest's package
    # manager) is not judged by vSphere, so it is not claimed as current.
    # Without this the question listed every VM (2026-10-02).
    if has("최신", "latest", "current", "uptodate", "최근버전"):
        return [r for r in rows if status(r) == "최신"]
    # Every way a person says "not running". The stripped text has no
    # spaces, so "안 도는" arrives as "안도는" and "안돌" never matched it --
    # the question then came back with every VM in the inventory.
    if has("실행안", "notrunning", "미실행", "안돌", "안도", "돌지않", "안뜨",
           "동작안", "작동안", "실행되지", "중지", "stopped", "notrun"):
        return [r for r in rows if r["running"] != "guestToolsRunning"]
    return rows


def tools_host_in_request(request: str) -> str:
    """"esx09 의 VMware Tools 버전" -> "esx09"; "" when no host is named."""
    host = re.search(r"(?<![a-z0-9])(esxi?\d+[a-z0-9]*(?:\.[a-z0-9-]+)*)", (request or "").lower())
    return host.group(1).rstrip(".") if host else ""


def tools_host_filter(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The VMs on the host the sentence names (sweep C). The sweep is not by_name,
    so the host filter of _fleet_query never reaches it; rows without a host
    column (a sweep read without the join) are left alone."""
    wanted = tools_host_in_request(request)
    if wanted and any(r.get("host") for r in rows):
        return [r for r in rows if _same_host(str(r.get("host") or ""), wanted)]
    return rows


def _tools_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count VMs by Tools status and how many have Tools running.

    Args:
        rows: Rows from `_tools_rows`.

    Returns:
        {"total": ..., "running": ..., "by_status": {status: count}}.
    """
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["tools_status"]] = counts.get(r["tools_status"], 0) + 1
    running = sum(1 for r in rows if r["running"] == "guestToolsRunning")
    return {"total": len(rows), "running": running, "by_status": counts, **tools_version_counts(rows)}


def tools_version_counts(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    """The four numbers of the Tools headline (sweep C): upgrade needed, not
    installed, current, and guest-managed (open-vm-tools, which vSphere does
    not judge)."""
    return {"need_upgrade": sum(1 for r in rows if r.get("version_status") in TOOLS_NEEDS_UPGRADE
                                or r.get("tools_status") == "toolsOld"),
            "not_installed": sum(1 for r in rows if r.get("tools_status") == "toolsNotInstalled"
                                 or r.get("version_status") == "미설치"),
            "current": sum(1 for r in rows if r.get("version_status") == "최신"),
            "unmanaged": sum(1 for r in rows if r.get("version_status") == "게스트 관리")}


def tools_unread(rows: List[Dict[str, Any]]) -> int:
    """How many VMs vCenter gave no Tools verdict of: in none of tools_version_counts, so "0" of the others is not all of them."""
    return sum(1 for r in rows if r.get("version_status") in (None, "", "알 수 없음")
               and r.get("tools_status") not in ("toolsOld", "toolsNotInstalled"))


def _same_host(actual: str, wanted: str) -> bool:
    """"esx09" names esx09.rainbow.lab; a full name must match whole (tools.same_object_name's rule)."""
    a, w = actual.strip().lower(), wanted.strip().lower()
    if not a or not w:
        return False
    return a == w or ("." not in w and "." in a and a.split(".", 1)[0] == w)


def _snapshot_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """Keep the snapshots of the period or the age the sentence says (snapshot_ask).

    Args:
        rows: Rows from `_flatten_snapshots`.
        request: The user's sentence.

    Returns:
        Those snapshots, or all rows when the sentence picks none by time.
    """
    return snapshot_ask.pick(rows, snapshot_ask.asked(request, _local_now()))


def _snapshot_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarise snapshot rows by count, VMs affected and oldest age.

    Args:
        rows: Rows from `_flatten_snapshots`.

    Returns:
        {"total": ..., "vms_with_snapshots": ..., "oldest_days": ...},
        with oldest_days None when no age could be computed.
    """
    ages = [r["age_days"] for r in rows if r.get("age_days") is not None]
    return {"total": len(rows),
            "vms_with_snapshots": len({r["vm"] for r in rows}),
            "oldest_days": max(ages) if ages else None}


def name_needle(request: str) -> str:
    """문장이 "이름에 들어간" 이라고 말한 그 말. 못 뽑으면 "".

    어순이 여럿이다: "이름에 test 들어간", "test 들어간 이름", "test 가 이름에 들어간",
    따옴표로 묶은 것, 영어 contains. 하나라도 빠지면 그 문장은 거르지 못한 채 전수 목록으로
    답하게 된다(QA 2026-11-03, F2 -- required 를 넓히면서 그 가지가 열렸다).
    The word the sentence says is in the name; "" when none of the word orders match.
    """
    patterns = [
        r"이름에\s*['\"]?([A-Za-z0-9._\-]{2,})['\"]?\s*(?:가|이)?\s*(?:들어|포함)",
        r"['\"]([A-Za-z0-9._\-]{2,})['\"].*(?:포함|들어|in\s+the\s+name)",
        r"(?:name\s+contains|containing)\s+['\"]?([A-Za-z0-9._\-]{2,})",
        # "test 가 이름에 들어간 것" -- 이름을 앞에 두고 "이름에" 를 사이에 둔 어순
        r"(?:^|[\s\(])['\"]?([A-Za-z0-9._\-]{2,})['\"]?\s*(?:가|이)?\s*이름에\s*(?:들어|포함)",
        # "test 들어간 이름" -- 이름을 앞에 두는 어순. **문장이 이름을 말할 때만** 본다:
        # 그러지 않으면 "메모리 64GB 포함 VM 목록" 의 64GB, "Windows 포함 VM" 의 Windows 를
        # 찾을 말로 잡아 "0대가 해당합니다"(= 그런 VM 이 없다)로 단정했다(QA 2026-11-03, N3).
        # Only when the sentence says it is about names: otherwise a spec word became the needle
        # and the answer asserted there are none.
        r"(?=.*(?:이름|name))(?:^|[\s\(])['\"]?([A-Za-z0-9._\-]{2,})['\"]?\s*(?:가|이|를|을)?"
        r"\s*(?:들어가|들어간|포함)",
    ]
    for pattern in patterns:
        found = re.search(pattern, request or "", re.IGNORECASE)
        if found:
            return found.group(1)
    return ""


def _name_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """'이름에 nsx가 들어간' 에서 찾을 문자열을 뽑아 그것이 든 행만 남긴다.

    못 뽑았으면 전체를 돌려준다 -- 빈 표는 "그런 VM 이 없다" 로 읽힌다(규칙 1). 거르지 못했다는
    사실은 `name_search_headline` 이 말한다.
    Returns all rows when no needle could be read: an empty table would be read as "none exist".
    """
    needle = name_needle(request)
    if not needle:
        return rows
    low = needle.lower()
    return [r for r in rows if low in (r.get("name") or "").lower()]


def _created_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """'최근 30일', '지난주' 처럼 기간이 적혀 있으면 그만큼만 남긴다.

    Args:
        rows: Rows from `_created_rows`.
        request: The user's sentence, its period read by vm_age.

    Returns:
        Rows of the period, or `rows` itself when none is read.
    """
    hours = [r.pop("_age_hours", None) for r in rows]      # hour precision, table-free
    # One reader (vm_age): the ones that stood here read what it did not know as something else, a length always as "at most" (#1195).
    return vm_age.pick(rows, hours, request, datetime.now(_local_tz()))


_OF_THE_LOWEST = ("오래", "낮은", "구버전", "old", "outdated")


def says_which(key: str, rows: List[Dict[str, Any]], request: str) -> bool:
    """Whether the sentence says which version or which pool of the table `key`, as its refine reads it. Not by how many rows that leaves: all of them may be of it."""
    text = (request or "").lower()
    if key == "vm_hardware_version":
        return vm_conditions.hardware_version_asked(request) is not None or any(w in text for w in _OF_THE_LOWEST)
    return any(n and n.lower() in text for n in {str(r.get("resource_pool") or "") for r in rows})


def _hwversion_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """'오래된' 이 붙으면 낮은 버전부터. 판단 기준은 숫자 하나뿐이다.

    Args:
        rows: Rows from `_hwversion_rows`.
        request: The user's sentence; only a word meaning old or
            outdated triggers the filter.

    Returns:
        Only the rows on the lowest hardware version present in this
        environment, or all rows when the request did not ask.
    """
    picked = vm_conditions.by_hardware_version(rows, request)
    if picked is not None:
        return picked
    text = request.lower()
    if not any(w in text for w in _OF_THE_LOWEST):
        return rows

    def number(row):
        """First integer in the row's hardware version, 9999 if absent."""
        found = re.search(r"(\d+)", row.get("hardware_version") or "")
        return int(found.group(1)) if found else 9_999
    ranked = sorted(rows, key=number)
    if not ranked:
        return ranked
    lowest = number(ranked[0])
    # 가장 낮은 버전과 같은 것들만. "오래된 것" 은 상대적인 말이라 임의의
    # 임계를 두는 대신 이 환경에서 실제로 가장 낮은 값을 기준으로 삼는다.
    return [r for r in ranked if number(r) == lowest]


def _storage_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Total the space VMs occupy and the space not yet used.

    Args:
        rows: Rows from `_storage_rows`.

    Returns:
        {"vms": ..., "used_GB_total": ...,
        "not_yet_used_GB_total": ...}.
    """
    used = sum(r.get("used_GB") or 0 for r in rows)
    spare = sum(r.get("not_yet_used_GB") or 0 for r in rows)
    return {"vms": len(rows), "used_GB_total": round(used, 1),
            "not_yet_used_GB_total": round(spare, 1)}


def _placement_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count VMs per ESXi host.

    Args:
        rows: Rows from `_placement_rows`; a VM with no host is counted
            under "unknown".

    Returns:
        {"vms": ..., "hosts": ..., "vms_per_host": {host: count}}.
    """
    per_host: Dict[str, int] = {}
    for r in rows:
        key = r.get("host") or "unknown"
        per_host[key] = per_host.get(key, 0) + 1
    return {"vms": len(rows), "hosts": len(per_host), "vms_per_host": per_host}


def _vgpu_profile(device: Any) -> str:
    """The vGPU profile a virtual device carries, or "" when it is not a GPU.

    A vGPU is a VirtualPCIPassthrough whose backing is
    VirtualPCIPassthroughVmiopBackingInfo with `vgpu` = profile name
    ("grid_a100-20c"). A whole GPU handed to the VM (DirectPath I/O) is
    the same device class with a plain PCI or dynamic backing and no
    `vgpu`; it is reported as "DirectPath I/O" so the row still says the
    VM holds a GPU.

    Args:
        device: One entry of config.hardware.device (pyVmomi object or a
            fixture namespace).

    Returns:
        The profile name, "DirectPath I/O", or "".
    """
    backing = getattr(device, "backing", None)
    vgpu = getattr(backing, "vgpu", None) if backing is not None else None
    if vgpu:
        return str(vgpu)
    kind = type(device).__name__
    if "PCIPassthrough" in kind or "pcipassthrough" in str(
            getattr(device, "_wsdlName", "")).lower():
        return "DirectPath I/O"
    return ""


def _without_gpu_rows(rows: List[Dict[str, Any]], hosts: Dict[str, Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """(the VMs with no vGPU and no passthrough GPU, how many did not give their devices): the other side of _vgpu_rows."""
    out, unread = [], 0
    for r in rows:
        devices = r.get("config.hardware.device")
        if devices is None:
            unread += 1
        elif not any(_vgpu_profile(d) for d in devices):
            memory = r.get("config.hardware.memoryMB")
            out.append({"name": r.get("name"), "host": (hosts.get(getattr(r.get("runtime.host"), "_moId", None) or "") or {}).get("name") or "", "power_state": str(r.get("runtime.powerState") or ""),
                        "cpu_count": r.get("config.hardware.numCPU"), "memory_GiB": round(memory / 1024, 1) if memory else None})
    return out, unread


def _vgpu_rows(rows: List[Dict[str, Any]],
               hosts: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """어느 VM 에 어떤 vGPU 프로파일이 붙어 있는지, 호스트별로.

    vCenter REST 에는 vGPU 항목이 없다. VM 의 config.hardware.device 를
    훑어 vGPU 백킹을 가진 장치만 고르고, 호스트는 runtime.host 를 HostSystem
    표로 이어 이름을 붙인다. GPU 를 제공하는 호스트(sharedPassthruGpuTypes
    가 비어 있지 않은 호스트)에 할당된 VM 이 하나도 없으면 그 호스트도
    "할당 없음" 행으로 남긴다. "호스트별 할당 현황" 은 빈 호스트까지
    보여야 현황이다.

    Args:
        rows: Raw VM rows carrying name, config.hardware.device,
            runtime.host and runtime.powerState.
        hosts: moid-keyed host table from `collect_map` with "name",
            "_cluster" and, when fetched, "config.sharedPassthruGpuTypes".

    Returns:
        One row per (VM, GPU device) with columns name, host,
        vgpu_profile and power_state, then one "(할당 없음)" row per GPU
        host without a VM.
    """
    out = []
    seen_hosts = set()
    for r in rows:
        ref = r.get("runtime.host")
        moid = getattr(ref, "_moId", None) if ref is not None else None
        host = hosts.get(moid or "", {})
        # Two identical vGPUs on one VM are one row, "grid_a100-40c ×2":
        # two equal rows read as a bug.
        counts: Dict[str, int] = {}
        for device in (r.get("config.hardware.device") or []):
            profile = _vgpu_profile(device)
            if profile:
                counts[profile] = counts.get(profile, 0) + 1
        if not counts:
            continue
        seen_hosts.add(moid)
        for profile, n in counts.items():
            out.append({
                "name": r.get("name"),
                "host": host.get("name") or "",
                "vgpu_profile": profile if n == 1 else f"{profile} ×{n}",
                "power_state": str(r.get("runtime.powerState") or ""),
            })
    out.sort(key=lambda r: (r["host"], r["name"] or ""))
    for moid, host in sorted(hosts.items(), key=lambda kv: kv[1].get("name") or ""):
        types_ = host.get("config.sharedPassthruGpuTypes") or []
        if types_ and moid not in seen_hosts:
            # The host's supported profiles used to ride on every row: 30
            # L40S names per VM, the longest cell of the answer and not what
            # was asked (2026-10-14, "할당 현황"). Only what is assigned now.
            out.append({"name": "(할당 없음)", "host": host.get("name") or "",
                        "vgpu_profile": "", "power_state": ""})
    return out


def _vgpu_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count vGPU assignments per host and per profile.

    Args:
        rows: Rows from `_vgpu_rows`; "(할당 없음)" rows count as a host
            with zero assignments.

    Returns:
        {"assignments": n, "hosts": n, "per_host": {host: {profile: n}}}.
    """
    per_host: Dict[str, Dict[str, int]] = {}
    total = 0
    for r in rows:
        bucket = per_host.setdefault(r.get("host") or "unknown", {})
        label = r.get("vgpu_profile") or ""
        if label:
            profile, _, times = label.partition(" ×")
            n = int(times) if times.isdigit() else 1
            bucket[profile] = bucket.get(profile, 0) + n
            total += n
    return {"assignments": total, "hosts": len(per_host), "per_host": per_host}


_NVIDIA_VENDOR = 4318                      # 0x10de
HOST_HARDWARE_PROPS = ["name", "hardware.systemInfo", "hardware.biosInfo",
                       "hardware.cpuPkg", "hardware.cpuInfo", "hardware.memorySize",
                       "hardware.pciDevice", "config.graphicsInfo",
                       "runtime.connectionState"]
# vGPU host driver major -> vGPU software branch, for the documentation to
# open: 535 = vGPU 16, 550 = 17, 570 = 18, 580 = 19.
_VGPU_BRANCH = {"470": "13", "510": "14", "525": "15", "535": "16",
                "550": "17", "570": "18", "580": "19"}


def _nvidia_driver(packages: Any) -> str:
    """"570.158.02 (vGPU 18)" from the host's NVIDIA VIB list, or ""."""
    best = ""
    for pkg in (packages or []):
        name = str(pkg.get("name", "") if isinstance(pkg, dict) else getattr(pkg, "name", ""))
        version = str(pkg.get("version", "") if isinstance(pkg, dict) else getattr(pkg, "version", ""))
        m = re.search(r"(\d{3})\.(\d+)(?:\.(\d+))?", version)
        if not m:
            continue
        driver = m.group(0)
        branch = _VGPU_BRANCH.get(m.group(1))
        text = f"{driver} (vGPU {branch})" if branch else driver
        # Prefer the vGPU manager VIB over a GPU-management or bootbank helper.
        if re.search(r"AIE|VGPU|GPU", name, re.I) or not best:
            best = text
    return best


def _val(obj: Any, *path: str, default: Any = "") -> Any:
    """Nested attribute read that tolerates None anywhere on the path."""
    cur = obj
    for part in path:
        if cur is None:
            return default
        cur = getattr(cur, part, None)
    return default if cur is None else cur


def _hardware_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape host rows into one hardware row per host.

    Columns: host, vendor, model, serial, bios, cpu, sockets, cores,
    memory_gb, gpus ("NVIDIA L40S ×2" from the PCI list; "" when none).
    """
    out = []
    for r in rows:
        counts: Dict[str, int] = {}
        # config.graphicsInfo lists the physical GPUs, one entry each. The
        # PCI list is the fallback -- and with SR-IOV on, it carries every
        # virtual function too: one L40S showed as "NVIDIA L40S ×33" on
        # esx08 (2026-10-19).
        graphics = r.get("config.graphicsInfo") or []
        for g in graphics:
            vendor_name = str(getattr(g, "vendorName", "") or "")
            if "nvidia" in vendor_name.lower() or not vendor_name:
                label = str(getattr(g, "deviceName", "") or "NVIDIA GPU")
                counts[label] = counts.get(label, 0) + 1
        for dev in ([] if graphics else (r.get("hardware.pciDevice") or [])):
            vendor_id = getattr(dev, "vendorId", None)
            vendor_name = str(getattr(dev, "vendorName", "") or "")
            class_id = getattr(dev, "classId", None)
            # Display controllers only (class 0x03xx): an NVIDIA card also
            # shows an audio function and a bridge, which are not GPUs.
            is_display = isinstance(class_id, int) and (class_id & 0xFF00) == 0x0300
            if (vendor_id == _NVIDIA_VENDOR or "nvidia" in vendor_name.lower()) and is_display:
                label = str(getattr(dev, "deviceName", "") or "NVIDIA GPU")
                counts[label] = counts.get(label, 0) + 1
        gpus = " · ".join(f"{k} ×{n}" if n > 1 else k for k, n in counts.items())
        pkgs = r.get("hardware.cpuPkg") or []
        cpu = str(getattr(pkgs[0], "description", "") or "").strip() if pkgs else ""
        cpu = re.sub(r"\s+", " ", cpu)
        mem = r.get("hardware.memorySize")
        info = r.get("hardware.systemInfo")
        serial = str(_val(info, "serialNumber")).strip()
        if not serial:
            # Older hosts carry the tag in otherIdentifyingInfo instead.
            for item in (_val(info, "otherIdentifyingInfo", default=None) or []):
                key = str(_val(item, "identifierType", "key")).lower()
                if key in ("servicetag", "serialnumbertag") and _val(item, "identifierValue"):
                    serial = str(_val(item, "identifierValue")).strip()
                    break
        out.append({
            "host": r.get("name") or "",
            "vendor": str(_val(info, "vendor")).strip(),
            "model": str(_val(info, "model")).strip(),
            "serial": serial,
            "bios": str(_val(r.get("hardware.biosInfo"), "biosVersion")).strip(),
            "cpu": cpu,
            "sockets": _val(r.get("hardware.cpuInfo"), "numCpuPackages", default=""),
            "cores": _val(r.get("hardware.cpuInfo"), "numCpuCores", default=""),
            "memory_gb": round(int(mem) / 1024 ** 3) if isinstance(mem, (int, float)) and mem else "",
            "gpus": gpus,
            "nvidia_driver": _nvidia_driver(r.get("_nvidia_packages")) if gpus else "",
            "connection": str(r.get("runtime.connectionState") or ""),
        })
    out.sort(key=lambda r: r["host"])
    return out


def _hardware_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """"GPU 가 꽂힌 호스트" keeps only the hosts that carry a GPU."""
    text = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    if "gpu" in text or "그래픽" in text:
        with_gpu = [r for r in rows if r.get("gpus")]
        return with_gpu if with_gpu else rows
    return rows


def _hardware_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    models: Dict[str, int] = {}
    gpu_hosts = 0
    for r in rows:
        key = f"{r.get('vendor', '')} {r.get('model', '')}".strip() or "unknown"
        models[key] = models.get(key, 0) + 1
        if r.get("gpus"):
            gpu_hosts += 1
    return {"hosts": len(rows), "by_model": models, "gpu_hosts": gpu_hosts}


_LLDP_PLATFORM = re.compile(r"running on an?\s+(.+?)\s*$", re.I)
_LLDP_VERSION = re.compile(r"EOS version\s+(\S+)", re.I)


def _uplink_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shape (host, pnic, hint) rows into one uplink row per vmnic.

    Columns: host, vmnic, link, switch, switch_port, port_label (the
    switch admin's port description, when it differs), switch_model,
    switch_os, protocol. LLDP is read first (Arista sends its platform
    and EOS version in the system description); CDP fills in when LLDP
    is absent.
    """
    out = []
    for r in rows:
        pnic, hint = r.get("pnic"), r.get("hint")
        speed = _val(pnic, "linkSpeed", "speedMb", default=None)
        link = f"{int(speed) // 1000} Gb" if isinstance(speed, int) and speed >= 1000 \
            else (f"{speed} Mb" if speed else "down")
        row = {"host": r.get("host") or "", "vmnic": str(getattr(pnic, "device", "") or ""),
               "link": link, "switch": "", "switch_port": "", "port_label": "",
               "switch_model": "", "switch_os": "", "protocol": ""}
        lldp = getattr(hint, "lldpInfo", None) if hint is not None else None
        cdp = getattr(hint, "connectedSwitchPort", None) if hint is not None else None
        if lldp is not None:
            params = {str(getattr(p, "key", "")): str(getattr(p, "value", ""))
                      for p in (getattr(lldp, "parameter", None) or [])}
            desc = params.get("System Description", "")
            # The port id is the physical port ("Ethernet49/1"); the port
            # description is whatever the switch admin typed ("##Lenovo-esx9
            # 10G-Service-LACP-Port-1", lab 2026-10-16) -- shown beside it.
            port_id = str(getattr(lldp, "portId", "") or "").strip()
            label = params.get("Port Description", "").strip()
            row.update({
                "protocol": "LLDP",
                "switch": params.get("System Name", "") or str(getattr(lldp, "chassisId", "") or ""),
                "switch_port": port_id or label,
                "port_label": label if (port_id and label and label != port_id) else "",
            })
            m = _LLDP_PLATFORM.search(desc)
            if m:
                row["switch_model"] = m.group(1).strip()
            m = _LLDP_VERSION.search(desc)
            if m:
                row["switch_os"] = f"EOS {m.group(1)}"
            elif desc:
                row["switch_os"] = desc[:60]
        elif cdp is not None:
            row.update({
                "protocol": "CDP",
                "switch": str(getattr(cdp, "devId", "") or ""),
                "switch_port": str(getattr(cdp, "portId", "") or ""),
                "switch_model": str(getattr(cdp, "hardwarePlatform", "") or ""),
                "switch_os": str(getattr(cdp, "softwareVersion", "") or "")[:60],
            })
        elif r.get("unread"):
            row["protocol"] = uplinks.NOT_READ
        out.append(row)
    out.sort(key=lambda r: (r["host"], r["vmnic"]))
    return out


_SERVICE_KO = {"management": "Management", "vmotion": "vMotion", "vsan": "vSAN",
               "vsanwitness": "vSAN Witness", "faulttolerancelogging": "FT",
               "vsphereprovisioning": "Provisioning", "vspherereplication": "Replication",
               "vspherereplicationnfc": "Replication NFC", "vspherebackupnfc": "Backup NFC",
               "nvmetcp": "NVMe/TCP", "nvmerdma": "NVMe/RDMA", "ptp": "PTP"}


def _vmk_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per VMkernel adapter: host, vmk, portgroup, switch, ip, mtu,
    netstack, services. The NSX TEP shows up as the "vxlan" netstack, so it
    is named as a service too."""
    out = []
    for r in rows:
        services = [_SERVICE_KO.get(str(x).lower(), str(x)) for x in (r.get("services") or [])]
        stack = str(r.get("netstack") or "")
        if stack == "vxlan" and "NSX TEP" not in services:
            services.append("NSX TEP")
        if stack == "hyperbus" and "NSX hyperbus" not in services:
            services.append("NSX hyperbus")        # vmk50, the container-network stack
        if stack == "vmotion" and "vMotion" not in services:
            services.append("vMotion")
        portgroup = r.get("portgroup") or ""
        if not portgroup and stack in ("vxlan", "hyperbus") and r.get("switch"):
            portgroup = "(NSX 포트)"                # an opaque vDS port NSX made, no port group
        out.append({"host": r.get("host") or "", "vmk": r.get("vmk") or "",
                    "portgroup": portgroup, "switch": r.get("switch") or "",
                    # 192.168.113.25/30: the prefix rides on the address (a
                    # column of its own cost two rows under the cap); the
                    # dotted mask is its own column, dropped unless asked.
                    "ip": (f"{r.get('ip')}/{r.get('prefix')}" if r.get("ip") and r.get("prefix") is not None
                           else r.get("ip") or ""),
                    "mask": r.get("mask") or "",
                    "mtu": r.get("mtu") if r.get("mtu") is not None else "",
                    "netstack": stack or "defaultTcpipStack",
                    "services": ", ".join(services),
                    "vds_mtu": r.get("switch_mtu") if r.get("switch_mtu") is not None else ""})
    out.sort(key=lambda r: (r["host"], _vmk_order(r["vmk"])))
    return out


def _vmk_order(dev: str) -> int:
    m = re.search(r"(\d+)$", dev or "")
    return int(m.group(1)) if m else 0


_VMK_SERVICE_ASK = re.compile(r"vmotion|vsan|management|관리|tep|nsx|provisioning|replication|\bft\b", re.I)


# A question about addresses: the mask column stays and the first line lists
# subnets. One pattern for both places (QA on #36: they differed); "대역폭"
# is bandwidth, not a range of addresses.
VMK_ASKS_SUBNET = re.compile(r"서브넷|subnet|마스크|mask|prefix|프리픽스|대역(?!폭)|cidr|네트워크\s*주소", re.I)


def _vmk_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """"vMotion vmk MTU 보여줘" keeps the adapters bound to that service."""
    # The dotted mask is eleven more characters a row; a table that is not
    # about addresses keeps the prefix only and two more rows under the cap.
    if not VMK_ASKS_SUBNET.search(request or ""):
        rows = [{k: v for k, v in r.items() if k != "mask"} for r in rows]
    # "esx11 vmk1 서브넷 마스크 알려줘": the one adapter asked for (#25 follow-up).
    # One that does not exist is none, not every adapter in silence (QA on
    # #36: "esx11 vmk5 서브넷" listed vmk0-2).
    dev = re.search(r"(?<![a-z0-9])vmk(\d+)(?!\d)", (request or "").lower())
    if dev:
        rows = [r for r in rows if str(r.get("vmk", "")) == f"vmk{dev.group(1)}"]
        if not rows:
            return []
    wants = {m.group(0).lower().replace("관리", "management") for m in _VMK_SERVICE_ASK.finditer(request or "")}
    if not wants:
        return rows
    # Every service the sentence names, not the first: "vMotion 이랑 vSAN VMkernel MTU 비교" kept the vMotion adapters only.
    kept = [r for r in rows
            if any(w in str(r.get("services", "")).lower()
                   or (w in ("nsx", "tep") and "NSX TEP" in str(r.get("services", ""))) for w in wants)]
    return kept if kept else rows


def vmk_service_fell_back(rows: List[Dict[str, Any]], request: str) -> bool:
    """True when the sentence names a VMkernel service no row carries -- `_vmk_refine` then keeps every adapter."""
    wants = {m.group(0).lower().replace("관리", "management") for m in _VMK_SERVICE_ASK.finditer(request or "")}
    if not wants or not rows:
        return False
    return not any(any(w in str(r.get("services", "")).lower()
                       or (w in ("nsx", "tep") and "NSX TEP" in str(r.get("services", ""))) for w in wants) for r in rows)


def _cn(dn: str) -> str:
    """The CN of a distinguished name ("C=US,CN=esx08.lab" -> "esx08.lab"), else the name as given."""
    m = re.search(r"(?:^|,)\s*CN=([^,]+)", dn or "")
    return m.group(1).strip() if m else (dn or "")


# Host certificate status words as vSphere reports them (vim.host.CertificateManager.CertificateInfo).
_CERT_STATUS_KO = {"good": "정상", "expiring": "만료 임박", "expiringShortly": "만료 임박(곧)",
                   "expired": "만료됨", "revoked": "폐기됨", "unknown": "알 수 없음"}


def _host_cert_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per host: subject CN, issuer CN, valid-to date, days left and
    the status word -- the soonest expiry first, and ❗ on an expired or
    expiring row so it stands out in the table (the VMkernel marks' rule)."""
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        if r.get("error"):
            out.append({"host": r.get("host") or "", "subject": "", "issuer": "", "expires": "",
                        "days_left": "", "status": f"읽지 못함: {r['error']}"[:80]})
            continue
        until = r.get("not_after")
        days: Any = ""
        if isinstance(until, datetime):
            stamp = until if until.tzinfo else until.replace(tzinfo=timezone.utc)
            days = (stamp - now).days
        status = str(r.get("status") or "")
        word = _CERT_STATUS_KO.get(status, status)
        if status in ("expired", "revoked"):
            word = "❗ " + word
        elif status in ("expiring", "expiringShortly") or (days != "" and days < 30):
            # vSphere may still say "good" at 29 days; the operator's threshold wins (A's review, M2).
            word = "❗ 만료 임박" if days == "" or days >= 0 else "❗ 만료됨"
        elif not word:
            word = "알 수 없음" if days == "" else "정상"           # neither status nor date read (L4)
        out.append({"host": r.get("host") or "", "subject": _cn(r.get("subject") or ""),
                    "issuer": _cn(r.get("issuer") or ""),
                    "expires": _local_stamp(until)[:10] if isinstance(until, datetime) else "",
                    "days_left": days, "status": word})
    out.sort(key=lambda x: (x["days_left"] == "", x["days_left"] if x["days_left"] != "" else 0, x["host"]))
    return out


def _host_cert_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    flagged = [r["host"] for r in rows if str(r.get("status") or "").startswith("❗")]
    issuers = sorted({r["issuer"] for r in rows if r.get("issuer")})
    soonest = next((r for r in rows if r.get("days_left") != ""), None)
    return {"hosts": len(rows), "flagged": flagged, "issuers": issuers,
            # "1일 미만" for 0, as the headline says it: the two disagreed in one answer (#1075 review P3-1).
            "soonest": (f"{soonest['host']} {soonest['expires']} "
                        f"({'1일 미만' if soonest['days_left'] == 0 else str(soonest['days_left']) + '일'})") if soonest else ""}


# ------------------------------------------------------- storage paths (2026-11-21)
# vSphere's words for a device (ScsiLunState) in the operator's: "lostCommunication" is the state an all-paths-down
# starts with and "timeout" the one it reaches once the host's APD timeout has passed. None of them says "permanent
# device loss": a PDL is told by the array's SCSI sense, which is in the host's log, not in this property.
LUN_STATE_KO = {"ok": "정상", "degraded": "저하", "lostCommunication": "연결 끊김", "timeout": "APD 시간 초과",
                "error": "오류", "off": "꺼짐", "quiesced": "비활성", "unknownState": "알 수 없음"}
# The device states that mean no I/O reaches the device.
LUN_STATES_LOST = ("lostCommunication", "timeout", "error")
PATH_UNREAD = "읽지 못함"
PATH_STALE = "마지막으로 받은 값"
PATH_NO_LIVE = "활성 경로 없음"
# Said with every "none" and "normal": the table holds the values of now, and a path that dropped and came back
# is not in them. A list of past words kept missing one ("자주 끊겨?", "끊겼었어?", "주말에 …" -- Q774r2-2, r3-2,
# r4-1), so the claim carries its own time whatever the sentence asked.
PATH_NOW_ONLY = "(끊겼다 붙은 이력은 이 값에 없음)"
PATH_NOTE_ROOM = 300          # storage_path_room of a cap of about 1070: below it "지금은" stands without the note
STORAGE_PATH_PROPS = ["name", "runtime.connectionState", "config.storageDevice.scsiLun",
                      "config.storageDevice.multipathInfo", "config.fileSystemVolume.mountInfo"]


def storage_path_raw(host: str, device: Any, mounts: Any = ()) -> List[Dict[str, Any]]:
    """One plain row per disk device of `host` from its HostStorageDeviceInfo (and its VMFS mounts, for the datastore a
    device backs): {"host", "device", "display", "local", "states", "paths": [{"name", "state"}], "datastores"}.

    Disks only: a CD-ROM or an enclosure is a SCSI device with one path too, and no datastore sits on it."""
    luns = {str(getattr(lun, "key", "") or ""): lun for lun in (getattr(device, "scsiLun", None) or [])}
    on_disk: Dict[str, List[str]] = {}
    for mount in mounts or []:
        volume = getattr(mount, "volume", None)
        for extent in (getattr(volume, "extent", None) or []):
            disk = str(getattr(extent, "diskName", "") or "")
            name = str(getattr(volume, "name", "") or "")
            if disk and name and name not in on_disk.setdefault(disk, []):
                on_disk[disk].append(name)
    rows: List[Dict[str, Any]] = []
    for entry in (_val(device, "multipathInfo", "lun", default=None) or []):
        lun = luns.get(str(getattr(entry, "lun", "") or ""))
        kind = str(getattr(lun, "lunType", "") or "")
        if lun is not None and kind and kind != "disk":
            continue
        canonical = str(getattr(lun, "canonicalName", "") or "") or str(getattr(entry, "id", "") or "")
        local = getattr(lun, "localDisk", None)
        rows.append({
            "host": host, "device": canonical, "display": str(getattr(lun, "displayName", "") or ""),
            "local": bool(local) if local is not None else None,
            "states": [str(s) for s in (getattr(lun, "operationalState", None) or [])],
            # `state` since vSphere 4.0; `pathState` is its older name and still filled.
            "paths": [{"name": str(getattr(p, "name", "") or ""),
                       "state": str(getattr(p, "state", "") or getattr(p, "pathState", "") or "")}
                      for p in (getattr(entry, "path", None) or [])],
            "datastores": sorted(on_disk.get(canonical, [])),
        })
    return rows


def _storage_path_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per (host, device): the datastore it backs, its paths counted by state and one status cell -- the device's
    own state and the lost paths, ❗ on anything but healthy. Rows with a mark first, then by host and datastore."""
    out = []
    for r in rows:
        if r.get("error"):
            out.append({"host": r.get("host") or "", "datastore": "", "device": "", "paths": "", "active": "",
                        "standby": "", "dead": "", "status": f"{PATH_UNREAD}: {r['error']}"[:90]})
            continue
        states = [str(p.get("state") or "") for p in (r.get("paths") or [])]
        total, dead = len(states), states.count("dead")
        live = states.count("active") + states.count("standby")
        other = total - live - dead
        said = [s for s in (r.get("states") or []) if s]
        lun = said[0] if said else ""
        # The first value is the device's main state; one after it that is not ok is said too ("ok" + "degraded" in
        # the API's own example; Q774-8).
        also = [s for s in said[1:] if s not in ("ok", lun)]
        wrong, parts = False, []
        if lun and lun != "ok":
            wrong = True
            parts.append(", ".join(f"{LUN_STATE_KO.get(s, s)}({s})" for s in [lun] + also))
        elif also:
            wrong = True
            parts.append("정상(ok) · 추가 상태 " + ", ".join(f"{LUN_STATE_KO.get(s, s)}({s})" for s in also))
        if total and dead == total:
            wrong = True
            parts.append("모든 경로 끊김")
        else:
            if dead:
                wrong = True
                parts.append(f"경로 {dead}개 끊김")
            if not live:
                # Every path disabled or unknown, or no path at all: no I/O has a way to the device, whatever the
                # device's own state says (Q774-2).
                wrong = True
                parts.append(PATH_NO_LIVE if total else f"{PATH_NO_LIVE}(경로 0개)")
        if other:
            parts.append(f"비활성·미상 경로 {other}개")
        if not parts:
            # No word from the device is not "healthy": only what was read is said.
            parts.append("정상" if lun == "ok" else "경로 정상(장치 상태 미확인)")
        if r.get("stale"):
            # Before the state it qualifies: "정상 · 호스트 응답 없음(…)" began with "정상" (Q774r2-1).
            parts[0] = f"({PATH_STALE} · 호스트 {HOST_STATE_KO.get(str(r['stale']), str(r['stale']))}) " + parts[0]
        if wrong:
            parts[0] = "❗ " + parts[0]
        out.append({"host": r.get("host") or "", "datastore": ", ".join(r.get("datastores") or []) or "-",
                    "device": r.get("device") or "", "paths": total, "active": states.count("active"),
                    "standby": states.count("standby"), "dead": dead, "status": " · ".join(parts)})
    out.sort(key=lambda x: (0 if str(x["status"]).startswith(("❗", PATH_UNREAD)) else 1 if PATH_STALE in str(x["status"]) else 2,
                            x["host"], x["datastore"], x["device"]))
    return out


HOST_STATE_KO = {"notResponding": "응답 없음", "disconnected": "연결 끊김"}


def storage_path_counts(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the headline says of shaped rows: devices, hosts, the kinds of trouble, the paths in all, the hosts not
    read and the hosts whose values are the last vCenter received."""
    read = [r for r in rows if not str(r.get("status") or "").startswith(PATH_UNREAD)]
    number = lambda r, col: r.get(col) if isinstance(r.get(col), int) else 0       # noqa: E731
    all_dead = [r for r in read if r.get("paths") and r.get("dead") == r.get("paths")]
    some_dead = [r for r in read if r.get("dead") and r.get("dead") != r.get("paths")]
    lost = [r for r in read if any(f"({s})" in str(r.get("status") or "") for s in LUN_STATES_LOST)]
    flagged = [r for r in read if str(r.get("status") or "").startswith("❗")]
    state_bad = [r for r in read if any(f"({s})" in str(r.get("status") or "") for s in LUN_STATE_KO if s != "ok")]
    unsure = [r for r in read if "미확인" in str(r.get("status") or "")]
    no_live = [r for r in read if PATH_NO_LIVE in str(r.get("status") or "")]
    return {"devices": len(read), "hosts": len({r.get("host") for r in read}),
            # "esx11 스토리지 경로 몇 개야?" is answered from these: 3 devices are not 3 paths (Q774-6).
            "paths": sum(number(r, "paths") for r in read), "active": sum(number(r, "active") for r in read),
            "standby": sum(number(r, "standby") for r in read), "dead": sum(number(r, "dead") for r in read),
            "all_dead": len(all_dead), "some_dead": len(some_dead), "lost": len(lost), "flagged": len(flagged),
            "state_bad": len(state_bad), "unsure": len(unsure), "no_live": len(no_live),
            "stale": sorted({str(r.get("host") or "") for r in read if PATH_STALE in str(r.get("status") or "")}),
            "unread": sorted({str(r.get("host") or "") for r in rows if str(r.get("status") or "").startswith(PATH_UNREAD)})}


_PDL_SAID = re.compile(r"(?<![a-z])pdl(?![a-z])|permanent\s+device\s+loss|영구\s*손실", re.I)
_APD_SAID = re.compile(r"(?<![a-z])apd(?![a-z])|all\s+paths?\s+down", re.I)


def storage_path_room(cap: int) -> int:
    """How long the first line may be under this cap: an answer with one table row takes about 700 characters beside
    it, and the table should keep more than that one row."""
    return max(120, min(cap - 720, int(cap * 0.3)))


PATH_NO_NIC_NOTE = ' 같은 문장의 vmnic(물리 NIC) 상태는 이 답에 없습니다 — "vmnic 상태 보여줘" 로 따로 물어 주세요.'


# "vmnic 제외하고 스토리지 경로 상태": the NIC is left out on purpose, and a line saying it is not here would only repeat the ask
# (#816 QA Q816-4). "말고도" adds ("vmnic 상태 말고도 스토리지 경로도 같이") and "필요 없고"·"안 봐도 돼" leave out, said in other
# words (#848 K-76, R816c-1·2) -- but not asked ("NIC 안 봐도 돼?", "안 봐도 되는지", R921-4).
_NIC_LEFT_OUT = re.compile(r"(?:vmnic|물리\s*nic|nic)\s*(?:상태|정보|목록|현황)?\s*(?:은|는|을|를|도)?\s*"
                           r"(?:제외|빼고|말고(?!\s*도)|없이|필요\s*없(?![^,.]*[?？])|안\s*(?:봐|보여\s*줘)도(?![^,.]*[?？])(?!\s*되는지)|궁금하지\s*않|관심\s*없)"
                           r"|(?:without|except|excluding)\s+(?:the\s+)?(?:vmnics?|nics?)(?![a-z])", re.I)


def storage_path_headline(rows: List[Dict[str, Any]], name: str = "", request: str = "",
                          room: Optional[int] = None) -> str:
    """The first line over the storage path table: how many devices of how many hosts, what is wrong with how many, the
    hosts not read -- and, when it matters, that a PDL is not something these values tell.

    Over `room` characters the marked devices are named one instead of three, then counted without names and the
    closing notes said short; the counts and what was not read stay."""
    line = ""
    for shown, brief in ((3, False), (1, False), (0, True)):
        # Under the smallest caps the note beside "지금은" is the first thing given up: it cost the table a column.
        line = _storage_path_headline(rows, request, shown, brief, note=room is None or room >= PATH_NOTE_ROOM)
        if room is None or len(line) <= room:
            break
    # One sentence for both ("스토리지 경로랑 vmnic 상태 보여줘"): the paths answer, and the line says the NIC table is not in it
    # -- the answer used to be silent about the half it did not give (#764 K-60, Q785-1).
    if (pnic_health.asks(request or "") and not _NIC_LEFT_OUT.search(request or "")
            and (room is None or len(line) + len(PATH_NO_NIC_NOTE) <= room)):
        line += PATH_NO_NIC_NOTE
    return line


def _storage_path_headline(rows: List[Dict[str, Any]], request: str, shown: int, brief: bool,
                           note: bool = True) -> str:
    whole = storage_path_counts(rows)
    short = [h.split(".")[0] for h in whole["unread"]]
    if not whole["devices"]:
        return (f"스토리지 경로를 읽지 못함 — 호스트 {len(short)}대({', '.join(short)})." if short
                else "스토리지 장치가 없습니다.")
    stale = [h.split(".")[0] for h in whole["stale"]]
    stale_rows = [r for r in rows if PATH_STALE in str(r.get("status") or "")]
    fresh = [r for r in rows if r not in stale_rows]
    # "정상" and "없음" are said of the values read now. A host vCenter has lost shows what it last sent, and that is
    # not a reading: asked for alone, its old values said "읽은 호스트에서는 … 모두 정상" (Q774r2-1) -- and it is the
    # host an APD most often leaves not responding.
    only_stale = bool(stale_rows) and not storage_path_counts(fresh)["devices"]
    told = rows if only_stale else fresh
    c = storage_path_counts(told)
    hosts = sorted({str(r.get("host") or "") for r in told if not str(r.get("status") or "").startswith(PATH_UNREAD)})
    # Not read now: no answer at all, or last-received values. A "none" over the hosts that were read is said as that
    # -- the host that does not answer may be the one in APD (Q774-1).
    blind = short + ([] if only_stale else stale)
    lead = (f"{hosts[0]}: 스토리지 장치 {c['devices']}개의 경로 — " if len(hosts) == 1
            else f"스토리지 장치 {c['devices']}개(호스트 {c['hosts']}대)의 경로 — ")
    asked = storage_paths_asked_by_name(rows, request)
    if asked:
        lead = f"{', '.join(asked)} — " + lead
    marked = [r for r in told if str(r.get("status") or "").startswith("❗")]
    if not c["flagged"]:
        # A lost host's last values are not "now" (only_stale): the line before them says what they are.
        body = (("읽은 호스트에서는 " if blind else "") + ("" if only_stale else "지금은 ") + "끊긴 경로 없음, "
                + ("장치 상태 모두 정상" if not c["unsure"]
                   else f"장치 상태 정상 {c['devices'] - c['unsure']}개·미확인 {c['unsure']}개")
                + (PATH_NOW_ONLY if note and not (brief or only_stale) else "") + ".")
    else:
        # One device can be in two of these (a degraded device with two dead paths): the count of devices leads.
        bits = [text for text, n in ((f"모든 경로 끊김 {c['all_dead']}", c["all_dead"]),
                                     (f"일부 경로 끊김 {c['some_dead']}", c["some_dead"]),
                                     (f"{PATH_NO_LIVE} {c['no_live']}", c["no_live"]),
                                     (f"장치 상태가 정상이 아님 {c['state_bad']}", c["state_bad"])) if n]
        # Which ones, in the line itself: under a small cap the table keeps the host and the status and gives up the
        # device and datastore columns, and "esx11 | ❗ 저하" alone does not say which device.
        named = [f"{str(r.get('host') or '').split('.')[0]} "
                 + (str(r.get("datastore")) if r.get("datastore") not in ("", "-", None) else str(r.get("device") or ""))
                 for r in marked[:shown]]
        more = f" 외 {len(marked) - len(named)}개" if len(marked) > len(named) else ""
        body = (f"❗ 주의 장치 {c['flagged']}개(" + ", ".join(bits) + ")"
                + (f" — {', '.join(named)}{more}." if named else "."))
    line = lead + body
    gone = _storage_paths_gone(told)
    if _APD_SAID.search(request or ""):
        # The question's own word first: a device is in APD when no path to it is left, which vSphere says as
        # lostCommunication (then timeout) and the path list as every path dead.
        apd = len([r for r in told if (r.get("paths") and r.get("dead") == r.get("paths"))
                   or any(f"({s})" in str(r.get("status") or "") for s in ("lostCommunication", "timeout"))])
        first = ("" if only_stale else "지금 ") + (f"APD 상태(남은 경로 없음)인 장치 {apd}개" if apd
                                                 else "APD 상태(남은 경로 없음)인 장치 없음")
        if only_stale:
            first = f"지금 값을 읽은 호스트가 없어 APD 여부는 알 수 없음 — {PATH_STALE} 기준으로는 " + first
        elif blind:
            first = (f"읽은 호스트 {c['hosts']}대에서" + (" " if apd else "는 ") + first
                     + f" — {', '.join(blind)} 는 지금 값을 읽지 못함")
        if not apd and c["unsure"]:
            first += f"(경로 기준 — 장치 상태 미확인 {c['unsure']}개)"
        old_apd = len(_storage_paths_gone(stale_rows)) if not only_stale else 0
        if old_apd:
            # The lost host's last values were an APD: said in the APD sentence itself (Q774r3-3).
            first += f" — {', '.join(stale)} 의 {PATH_STALE}으로는 APD {old_apd}개"
        line = first + ". " + line
    if only_stale:
        line = f"{', '.join(stale)} 는 vCenter 와 연결이 끊겨 지금 값을 읽지 못함 — 아래는 {PATH_STALE}. " + line
    if _PATH_PAST.search(request or ""):
        # A table of now under "어제 밤 dead path 있었어?" read as "there was none" (Q774r2-2). Where the past is: the
        # host's events (esx.problem.storage.redundancy.lost, .apd.start -- vCenter keeps them) and its log, which this
        # table does not read (Q774r4-6: "vCenter 는 이력을 갖지 않음" was not true).
        where = str((gone or marked or [{"host": hosts[0]}])[0].get("host") or "").split(".")[0]
        # Over a lost host's last values the line that follows says they are not of now (Q774r5-2).
        line = (("" if only_stale else "이 표는 지금 값입니다 — ")
                + f"지난 끊김은 호스트 이벤트·로그('{where} APD 로그'). " + line)
    if short and not (brief and blind and _APD_SAID.search(request or "")):       # named in the APD sentence already
        line += f" 읽지 못한 호스트 {len(short)}대({', '.join(short)})."
    if stale and not only_stale:
        worse = len([r for r in stale_rows if str(r.get("status") or "").startswith("❗")])
        line += (f" {', '.join(stale)} 는 {PATH_STALE}(장치 {len(stale_rows)}개, 위 수에서 뺌)" if brief else
                 f" {', '.join(stale)} 는 vCenter 와 연결이 끊겨 그 호스트의 장치 {len(stale_rows)}개는 {PATH_STALE}이라 "
                 "위 수에서 뺌")
        line += (f" — 그 값으로는 주의 장치 {worse}개." if worse else ".")
    stale_gone = _storage_paths_gone(stale_rows)
    if _PDL_SAID.search(request or "") or c["lost"] or c["all_dead"] or stale_gone:
        # The host to ask the log of: the one with the lost device (read now, else by its last values), else a marked
        # one, else the first in the table.
        where = str((gone or stale_gone or marked or [{"host": hosts[0]}])[0].get("host") or "").split(".")[0]
        line += (f" PDL 여부는 이 값에 없음('{where} PDL 로그')." if brief else
                 f" PDL(영구 손실) 여부는 이 값에 없음 — 호스트 로그의 SCSI sense 로 확인('{where} PDL 로그').")
    return line


def _storage_paths_gone(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows of devices nothing reaches: every path dead, or a lost state."""
    return [r for r in rows if (r.get("paths") and r.get("dead") == r.get("paths"))
            or any(f"({s})" in str(r.get("status") or "") for s in LUN_STATES_LOST)]


# A point or a stretch in the past, a trend: asked of values vCenter holds for now alone.
_PATH_PAST = re.compile(r"어젯밤|어제|그제|그저께|지난|간밤|새벽|(?<![가-힣])밤(?![가-힣])|(?<![a-z0-9])\d{1,2}\s*시(?![간스])"
                        # A stretch said in numbers, "최근", "~한 적", a date (Q774r3-2). Not the digits of a name (esx11).
                        r"|최근|(?<![a-z0-9.])\d+\s*(?:시간|분|일|주|개월)(?![부반])|(?<![가-힣])전(?![가-힣])"
                        r"|적\s*(?:이|은|도)?\s*(?:있|없)|\d{1,2}\s*월\s*\d{1,2}\s*일|\d{4}-\d{2}-\d{2}"
                        r"|전에|방금|아까|있었"
                        r"|트렌드|추이|추세|이력|히스토리|언제|(?<![a-z])(?:yesterday|history|trends?|ago|when)(?![a-z])"
                        r"|last\s+(?:night|week|month)", re.I)


_DEVICE_ID = re.compile(r"(?<![a-z0-9])(?:naa|eui|t10|mpx)\.[0-9a-z:._-]*[0-9a-z]", re.I)


def storage_paths_named(rows: List[Dict[str, Any]], word: str) -> List[Dict[str, Any]]:
    """The rows of the datastore or the device called `word`, on every host."""
    wanted = (word or "").strip().lower()
    return [r for r in rows if wanted and (
        str(r.get("device") or "").lower() == wanted
        or wanted in [d.strip().lower() for d in str(r.get("datastore") or "").split(",")])]


def storage_paths_asked_by_name(rows: List[Dict[str, Any]], request: str) -> List[str]:
    """The datastores and devices of these rows that the sentence names ("rainbow-sr02-ds-02 데이터스토어 경로 상태",
    "naa.600a…3102 경로 상태"), as the table spells them."""
    lowered = (request or "").lower()
    ids = {m.group(0).lower() for m in _DEVICE_ID.finditer(lowered)}
    found: List[str] = []
    for r in rows:
        device = str(r.get("device") or "")
        if device and device.lower() in ids and device not in found:
            found.append(device)
        for store in [d.strip() for d in str(r.get("datastore") or "").split(",")]:
            if store and store != "-" and store not in found and re.search(
                    rf"(?<![a-z0-9_.-]){re.escape(store.lower())}(?![a-z0-9_-])", lowered):
                found.append(store)
    return found


def storage_path_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """Operators ask by the datastore that went wrong: the rows of the datastores or devices the sentence names, on
    every host; every row when it names none of them (Q774-5)."""
    asked = [a.lower() for a in storage_paths_asked_by_name(rows, request)]
    kept = [r for r in rows if str(r.get("device") or "").lower() in asked
            or any(d.strip().lower() in asked for d in str(r.get("datastore") or "").split(","))]
    rows = kept if asked and kept else rows
    # A host named beside the datastore narrows too: "esx11 의 rainbow-sr02-ds-02 데이터스토어 경로 상태" showed all four
    # hosts' rows (Q774r2-4).
    lowered = (request or "").lower()
    on_host = [r for r in rows if any(
        re.search(rf"(?<![a-z0-9._-]){re.escape(n)}(?![a-z0-9_-])", lowered)
        for n in {str(r.get("host") or "").lower(), first_label(r.get("host"))} if n)]
    return on_host or rows


def storage_path_chips(rows: List[Dict[str, Any]]) -> List[str]:
    """What to ask after a table with a marked device: that host's paths alone, and its APD lines in the log -- the host
    of a device nothing reaches before any other marked one (the first marked row was a degraded device on another
    host; Q774r2-6). Nothing marked and a host not read or lost: that host's paths and its own state. [] otherwise
    (the generic follow-ups stay)."""
    listed = [r for r in rows if isinstance(r, dict)]
    one_host = len({str(r.get("host") or "") for r in listed}) == 1
    marked = (_storage_paths_gone(listed) or [r for r in listed if str(r.get("status") or "").startswith("❗")])[:1]
    if marked:
        host = str(marked[0].get("host") or "").split(".")[0]
        return ([] if one_host else [f"{host} 스토리지 경로 상태 보여줘"]) + [f"{host} APD 로그 보여줘"]
    blind = [r for r in listed if str(r.get("status") or "").startswith(PATH_UNREAD) or PATH_STALE in str(r.get("status") or "")][:1]
    if blind:
        host = str(blind[0].get("host") or "").split(".")[0]
        return ([] if one_host else [f"{host} 스토리지 경로 상태 보여줘"]) + [f"{host} 상태 보여줘"]
    return []


def _storage_path_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return storage_path_counts(rows)


# The sentence asks for the state of storage paths or devices as vCenter holds it now. A storage word with a path word
# ("스토리지 경로 상태", "LUN 경로", "dead path"), a multipath word, or APD/PDL asked as a state ("APD 상태인 장치 있어?").
# Not the log lines of one ("esx08 APD 경로 다운 로그" is the log search's), not what the words mean, not how to fix it,
# and not its cause -- those are the documents' and the cause analysis's, as before.
_PATH_STORAGE = re.compile(r"스토리지|저장소|storage|(?<![a-z])luns?(?![a-z])|디바이스|장치|(?<![a-z])devices?(?![a-z])"
                           r"|데이터\s*스토어|datastores?|(?<![a-z])(?:vm)?hbas?\d*(?![a-z])|(?<![a-z])san(?![a-z])|iscsi"
                           r"|(?<![a-z0-9])(?:naa|eui|t10|mpx)\.[0-9a-z]"
                           r"|(?<![a-z])fc(?![a-z])|파이버\s*채널|fibre\s*channel|(?<![a-z])(?:apd|pdl)(?![a-z])", re.I)
_PATH_WORD = re.compile(r"경로|(?<![a-z])paths?(?![a-z])", re.I)
_PATH_MULTI = re.compile(r"멀티\s*패스|다중\s*경로|multi\s*-?\s*path(?:ing)?|경로\s*이중화|path\s+redundancy", re.I)
# A path said dead needs no storage word: "dead path" is the storage stack's own word for it.
_PATH_DEAD = re.compile(r"dead\s+paths?|데드\s*패스|(?:죽은|끊긴|끊어진)\s*경로|경로\s*(?:가\s*|이\s*)?(?:죽|끊)", re.I)
_PATH_FAULT = re.compile(r"(?<![a-z])(?:apd|pdl)(?![a-z])|all\s+paths?\s+down|permanent\s+device\s+loss", re.I)
_PATH_STATE_ASKED = re.compile(r"상태|현황|있어|있나|있는|있습니까|발생|났어|났나|확인|보여|알려|점검|체크"
                               r"|(?<![a-z])(?:status|state|any|show|check|list)(?![a-z])", re.I)
_PATH_NOT = re.compile(r"로그|(?<![a-z])logs?(?![a-z])|방법|절차|어떻게|해결|조치|복구|설정|구성\s*방법|변경|바꾸|추가|삭제"
                       r"|원인|이유|왜|(?<![a-z])(?:why|cause|how|fix|resolve|configure|claim|rule)(?![a-z])"
                       r"|뭐야|무엇|뜻|의미|이란|란\s*무엇|차이|개념|설명|(?<![a-z])(?:what\s+is|meaning|difference)(?![a-z])"
                       r"|(?<![a-z])kbs?(?![a-z])|문서|가이드|guide|정책|policy|psp|satp|round\s*robin|라운드\s*로빈"
                       # What losing one would do is a document question ("스토리지 경로 하나 죽으면 어떤 영향", kb-line KA2).
                       r"|영향|impact|(?:죽|끊기|끊어지|빠지|잃)으?면"
                       r"|네트워크|통신|vmotion|패킷|packet|파일\s*경로|저장\s*경로|백업"
                       # A command to run and LUN masking (claim rules) are not the state of a path (Q774r2-3).
                       r"|명령|커맨드|(?<![a-z])(?:commands?|esxcli)(?![a-z])|마스킹|(?<![a-z])mask(?:ing|ed)?(?![a-z])"
                       # How to and what is recommended, in the words the list above did not have. Not the documents'
                       # whole how-to list (kb._ASKS_HOW): it has 주의 · 권장 · 순서 · 단계 · 모범 in it, and "스토리지 경로
                       # 주의 장치 있어?" -- the table's own "❗ 주의 장치" asked back -- fell to the datastore list, "권장 경로
                       # 2개 미만인 LUN 보여줘" to nothing (Q774r6-2).
                       r"|트러블|troubleshoot|워크어라운드|workaround|매뉴얼|하는\s*법|(?<![a-z])(?:steps|procedure|manual)(?![a-z])"
                       r"|best\s*-?\s*practice|베스트\s*프랙티스|recommend|documentation|(?<![a-z])docs?(?![a-z])"
                       r"|주의\s*(?:사항|점)|권장\s*(?:사항|구성|설정|값)|권고|모범\s*(?:사례|구성)|요구\s*사항|제한\s*사항"
                       # How it is set up, in the steps or as a case ("multipath 구성 단계 알려줘", "경로 이중화 상태
                       # 구성하려면?", "스토리지 경로 상태 사례"): the table answered them (Q774r7-2).
                       r"|구성\s*(?:단계|순서|절차)|구성하(?:려면|는|기)|사례"
                       r"|릴리스|(?<![a-z])release(?![a-z])|노트"
                       # What a state is, where it is looked up, what is known about it: asked of the product, and
                       # "APD 상태란?" was answered "APD 장치 없음" (Q774r6-4).
                       r"|란\s*\??\s*$|정의|종류|(?<![a-z])faq(?![a-z])|참고\s*자료|known\s+issues?|알려진\s*(?:문제|이슈)"
                       r"|explain|타임\s*아웃|time\s*-?\s*out|조건|어디\s*에?서\s*(?:봐|보[가-힣]|확인)", re.I)
# A datastore asked by its name alone: "rainbow-sr02-ds-02 경로 상태" has no storage word, and the device id beside it
# ("naa.… 경로 상태") was already taken (Q774r2-4). A name (a hyphen or a dot in it), a path word and a condition.
# A host by its short name too ("esx08 경로 괜찮아?"): letters, then digits. Whether it is a host of this vCenter is the
# caller's to confirm, as for the others -- with the KB loaded these went to an unrelated article while the same
# question with the FQDN was the table (Q774r6-3).
_PATH_NAME = re.compile(r"(?<![a-z0-9])(?!nsx|vsan|vcf|tier)(?:[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)+|[a-z]+\d+(?![a-z0-9._-]))", re.I)
# Every other word of such a sentence must be one of these -- the path word, a condition with its ending, a word of
# the storage adapter, the words that ask. A list of the other things "경로" is said of (routes, a VM's disk, an
# upgrade) kept missing one: "전원 경로", "network path", "폴더 경로", "코어덤프 경로", "ISO 경로" (Q774r4-2).
_PATH_NAME_WORD = re.compile(
    r"경로|paths?"
    r"|(?:상태|현황|문제|장애|이상|정상|이중화|헬스|단절)[가-힣]*|다운(?!로드)[가-힣]*|(?:끊|죽|괜찮)[가-힣]*"
    r"|dead|down|lost|status|state|health|healthy"
    r"|vmhba\d*|hba|fc|iscsi|scsi|san|어댑터|adapters?|호스트|hosts?|esxi?\d*"
    r"|(?:있|없|보여|알려|확인|점검|체크)[가-힣]*|봐|봐줘|어때[가-힣]*|어떤지|어떻[가-힣]*|동안|적"
    r"|자주|간헐[가-힣]*|계속|종종|가끔|수시로"
    r"|지금|현재|혹시|좀|전체|모든|모두"
    r"|is|are|the|of|on|for|any|all|show|check|there|ok|okay|now", re.I)
_PATH_NAME_PARTICLE = re.compile(r"(?:에서의|에서는|에서|에는|에도|으로|의|에|은|는|이|가|을|를|도|로|와|과|만)$")


# The words of its own this sweep takes a sentence from the documents with (state_ask_beats_kb): what it reads and
# the words of its table. The states and the ways of asking are the sweeps' common ones (_SWEEP_ASKED_WITH), each
# with the endings it is asked in and no more ("상태란", "끊기면", "다운타임" are other questions).
_PATH_OWNED = re.compile(
    r"스토리지|저장소|storage|luns?|디바이스|장치|devices?|데이터스토어|datastores?|경로|paths?"
    r"|멀티패스|멀티|패스|다중|multipath(?:ing)?|multi|이중화|redundancy|apd|pdl|데드"
    r"|vmhba|hba|fc|iscsi|scsi|san|어댑터|adapters?|호스트|hosts?|esxi?"
    r"|주의|필요한|권장|미만|미만인|이하|이하인|수보다|적은|부족|부족한"
    r"|dead|down|lost|status|state|health|healthy", re.I)


def storage_paths_own(request: str) -> bool:
    """Whether a sentence asks_storage_paths took is this table's even with the documents loaded."""
    return state_ask_beats_kb(request, lambda word: bool(_PATH_OWNED.fullmatch(word) or _PATH_PAST.search(word)))


def _only_a_name_and_a_path(text: str) -> bool:
    """Whether nothing is left of the sentence once its names, its time words and the words above are taken out."""
    # The caller's own hint for a sentence with a name in it (" vm", " host" appended to what is matched) is not a
    # word of the sentence.
    text = re.sub(r" (?:vm|host)$", "", text)
    rest = _PATH_NAME.sub(" ", _DEVICE_ID.sub(" ", text))
    for word in re.findall(r"[0-9A-Za-z가-힣]+", rest):
        stem = _PATH_NAME_PARTICLE.sub("", word)
        # A word of the past is taken whole ("있었어", "지난주"): cut out of the sentence it left "어" and "주" behind,
        # and "<datastore> 경로 문제 있었어?" was not taken while the same question with no name was (Q774r5-1).
        if not (_PATH_NAME_WORD.fullmatch(word) or not stem or _PATH_NAME_WORD.fullmatch(stem)
                or _PATH_PAST.search(word) or re.fullmatch(r"\d+[가-힣]{0,2}", word)):
            return False
    return True


# "데이터스토어 경로" alone is also how an operator says a datastore's /vmfs/volumes path or its ds:/// URL: with no
# other storage word beside it, the sentence must ask a condition to be a path-state question (Q774-4).
_PATH_DATASTORE = re.compile(r"데이터\s*스토어|datastores?", re.I)
_PATH_CONDITION = re.compile(r"상태|현황|끊|죽|다운|단절|장애|정상|이상|문제|이중화|헬스|괜찮"
                             r"|(?<![a-z])(?:dead|down|lost|status|state|health|healthy)(?![a-z])", re.I)
# A storage device asked by its state with no path word: "스토리지 장치 상태 보여줘", "LUN 상태 보여줘". The table reads
# the device's own state (operationalState), so these are its sentences; the plain list ("LUN 목록") is not (Q774-3).
_DEVICE_WORD = re.compile(r"(?:스토리지|저장소|storage|scsi)\s*(?:장치|디바이스|devices?)|(?<![a-z])luns?(?![a-z])", re.I)
_DEVICE_NOT = re.compile(r"vsan|목록|리스트|(?<![a-z])list(?![a-z])|용량|크기|(?<![a-z])(?:size|capacity)(?![a-z])", re.I)


def _storage_path_rule(request: str) -> str:
    """Which reading makes the sentence a storage path question: "paths" (a storage word with a path word, a
    multipath word, a dead path), "device" (a device asked by its state), "fault" (APD/PDL asked as a state), "name"
    (a name with a path word and a condition, nothing else) -- or "" for none."""
    # "스토리지 경로 상태 어떻게 돼 있어?" asks the state: 어떻게 is a how-to word only when it is not "<상태> 어떻게 돼"
    # (kb.without_state_ask, the reading match_fleet_queries itself uses). It fell to the datastore list (2026-11-21).
    from .kb import without_state_ask
    text = without_state_ask(request or "")
    if _PATH_NOT.search(text):
        return ""
    if _PATH_MULTI.search(text) or _PATH_DEAD.search(text):
        return "paths"
    if _PATH_STORAGE.search(text) and _PATH_WORD.search(text):
        return "paths" if (_PATH_STORAGE.search(_PATH_DATASTORE.sub(" ", text)) or _PATH_CONDITION.search(text)) else ""
    if _DEVICE_WORD.search(text) and _PATH_CONDITION.search(text) and not _DEVICE_NOT.search(text):
        return "device"
    if (_PATH_WORD.search(text) and _PATH_CONDITION.search(text) and _PATH_NAME.search(text)
            and _only_a_name_and_a_path(text)):
        return "name"
    return "fault" if (_PATH_FAULT.search(text) and _PATH_STATE_ASKED.search(text)) else ""


def asks_storage_paths(request: str) -> bool:
    """"스토리지 경로 상태 보여줘", "죽은 스토리지 경로 있어?", "esx08 multipath 상태", "APD 상태인 장치 있어?",
    "스토리지 장치 상태 보여줘", "LUN 상태 보여줘"."""
    return bool(_storage_path_rule(request))


def storage_paths_by_name_alone(request: str) -> bool:
    """True when nothing but a name makes the sentence a storage path question ("rainbow-sr02-ds-02 경로 상태").

    The sentence alone cannot tell a datastore's name from a VM's: "bvx-testvm01 디스크 경로 문제" was taken from the
    VM's disk table and answered "이름을 확인해 주세요" (Q774r3-1). The caller takes such a sentence only after the
    name is found among this vCenter's datastores and hosts (storage_path_names_in), and leaves it where it went
    otherwise."""
    return _storage_path_rule(request) == "name"


def storage_path_names_in(request: str, names: List[str]) -> List[str]:
    """The datastore or host names of `names` that the sentence spells as whole words (a host by its FQDN or its
    short name)."""
    lowered = (request or "").lower()
    found = []
    for name in names:
        full = str(name or "").lower()
        # "esx11.corp.lab" is not this vCenter's esx11.rainbow.lab: a name ends where no more name follows, a dot
        # with more name after it included (Q774r4-4 -- it was taken and then answered "이름을 확인해 주세요").
        if full and any(re.search(rf"(?<![a-z0-9._-]){re.escape(n)}(?![a-z0-9_-]|\.[a-z0-9])", lowered)
                        for n in {full, first_label(full)} if n):
            found.append(str(name))
    return found


# ---------------------------------------------------- vSAN fault domains (sweep A)
# Fault domains (or hosts, when none are configured) a storage policy needs:
# RAID-1 keeps FTT+1 replicas plus FTT witnesses, RAID-6 is 4+2, and RAID-5 is
# 3+1 on the original architecture (OSA). The Express Storage Architecture
# (ESA, vSAN 8+) lays RAID-5 out adaptively: 2+1 under six hosts, 4+1 from six
# (QA F5). The numbers are vSAN's placement rule, not a sizing recommendation.
VSAN_POLICY_NEEDS: List[Tuple[str, int]] = [
    ("RAID-1 FTT=1", 3), ("RAID-5 FTT=1", 4), ("RAID-1 FTT=2", 5), ("RAID-6 FTT=2", 6), ("RAID-1 FTT=3", 7),
]
NO_FAULT_DOMAIN = "(미구성: 호스트가 각자 FD)"
VSAN_OFF = "(vSAN 미사용)"


def raid5_needs(esa: Optional[bool], hosts: int) -> int:
    """Fault domains RAID-5 FTT=1 needs: 4 on OSA (3+1) and when the architecture
    is unknown; on ESA 3 (2+1) under six hosts, 5 (4+1) from six."""
    if esa is True:
        return 3 if hosts < 6 else 5
    return 4


def _vsan_fd_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per (cluster, fault domain): the hosts in it. A cluster whose
    hosts carry no fault domain name gets one row per host under
    NO_FAULT_DOMAIN -- vSAN then treats each host as its own domain, which is
    what the policy arithmetic below counts. A cluster with vSAN off on every
    host is one row saying so; a host outside any cluster is skipped (no vSAN).
    `arch` carries the cluster's architecture (ESA / OSA / "" unknown) so the
    RAID-5 rule can be chosen -- and named -- from the rows alone."""
    by_cluster: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if r.get("_error"):
            continue
        cluster = str(r.get("cluster") or "")
        if not cluster:
            continue
        by_cluster.setdefault(cluster, []).append(r)
    out: List[Dict[str, Any]] = []
    for cluster in sorted(by_cluster):
        hosts = by_cluster[cluster]
        esa = next((h.get("esa") for h in hosts if isinstance(h.get("esa"), bool)), None)
        arch = "ESA" if esa is True else "OSA" if esa is False else ""
        if hosts and all(h.get("vsan") is False for h in hosts):
            out.append({"cluster": cluster, "fault_domain": VSAN_OFF, "hosts": len(hosts),
                        "host_names": ", ".join(sorted(_short(h.get("host")) for h in hosts)), "arch": arch})
            continue
        named = [h for h in hosts if h.get("fault_domain")]
        if not named:
            for h in sorted(hosts, key=lambda x: str(x.get("host") or "")):
                out.append({"cluster": cluster, "fault_domain": NO_FAULT_DOMAIN, "hosts": 1,
                            "host_names": _short(h.get("host")), "arch": arch})
            continue
        groups: Dict[str, List[str]] = {}
        for h in hosts:
            # A vSAN host with no FD name in a cluster that has them: its own
            # domain, shown under its name so the count is not silently off.
            key = str(h.get("fault_domain") or f"(없음) {_short(h.get('host'))}")
            groups.setdefault(key, []).append(_short(h.get("host")))
        for fd in sorted(groups):
            out.append({"cluster": cluster, "fault_domain": fd, "hosts": len(groups[fd]),
                        "host_names": ", ".join(sorted(groups[fd])), "arch": arch})
    return out


def _short(name: Any) -> str:
    return str(name or "").split(".")[0]


def vsan_fd_counts(rows: List[Dict[str, Any]]) -> Dict[str, Tuple[int, int, bool, Optional[bool]]]:
    """cluster -> (fault domains, hosts, configured, esa). Without fault domains
    the host count is the domain count (each host is one); esa is None when the
    architecture was not read."""
    out: Dict[str, Tuple[int, int, bool, Optional[bool]]] = {}
    for r in rows:
        cluster = str(r.get("cluster") or "")
        if r.get("fault_domain") == VSAN_OFF:
            continue
        fds, hosts, configured, esa = out.get(cluster, (0, 0, True, None))
        hosts += int(r.get("hosts") or 0)
        if r.get("fault_domain") == NO_FAULT_DOMAIN:
            configured = False
        arch = str(r.get("arch") or "")
        if arch in ("ESA", "OSA"):
            esa = arch == "ESA"
        out[cluster] = (fds + 1, hosts, configured, esa)
    return out


def vsan_policy_verdicts(domains: int, esa: Optional[bool] = None, hosts: int = 0) -> List[Dict[str, Any]]:
    """What `domains` fault domains (or hosts) allow, policy by policy, by the
    numbers alone: usable now, and after one domain is lost -- still compliant
    (유지), or readable but not re-protectable until the domain returns (재보호
    불가). RAID-5's need follows the architecture (raid5_needs). Per-VM policy
    assignments are PBM's and are not read here."""
    out = []
    for label, need in VSAN_POLICY_NEEDS:
        if label.startswith("RAID-5"):
            need = raid5_needs(esa, hosts or domains)
        usable = domains >= need
        after = "유지" if domains - 1 >= need else ("재보호 불가" if usable else "")
        out.append({"policy": label, "needs": need, "usable": usable, "after_one_lost": after})
    return out


_POLICY_ASK = re.compile(r"raid\s*-?\s*([156])(?:[^0-9]{0,12}ftt\s*=?\s*([123]))?|ftt\s*=?\s*([123])", re.I)


def policies_in_request(request: str) -> List[str]:
    """Every policy the sentence names, in order and without repeats:
    "RAID1-FTT2 vs RAID6-FTT2" -> ["RAID-1 FTT=2", "RAID-6 FTT=2"] (QA F4: the
    first match alone judged one side of a comparison). RAID-5 and RAID-6
    imply their FTT; a bare FTT means RAID-1."""
    out: List[str] = []
    for m in _POLICY_ASK.finditer(request or ""):
        raid, ftt = m.group(1), m.group(2) or m.group(3)
        label = ("RAID-5 FTT=1" if raid == "5" else "RAID-6 FTT=2" if raid == "6"
                 else f"RAID-1 FTT={ftt or '1'}")
        if label not in out:
            out.append(label)
    return out


def policy_in_request(request: str) -> str:
    """The first policy the sentence names, or "" (policies_in_request has them all)."""
    found = policies_in_request(request)
    return found[0] if found else ""


# "FTT 1 정책 VM 목록": which VMs carry a policy is the PBM API's, not the
# fault-domain table's (QA F13).
ASKS_POLICY_VMS = re.compile(r"vm\s*(?:목록|리스트|list|들)|가상\s*머신|어떤\s*vm|어느\s*vm", re.I)


def _vsan_fd_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """"ks-mgmt-cl01 폴트 도메인": that cluster's rows only (the row has no name
    column, so the generic name filter cannot do it). An unknown cluster name
    leaves no row, and the caller says which clusters there are."""
    text = (request or "").lower()
    clusters = {str(r.get("cluster") or "") for r in rows}
    named = [c for c in clusters if c and re.search(rf"(?<![a-z0-9_-]){re.escape(c.lower())}(?![a-z0-9_-])", text)]
    if named:
        return [r for r in rows if r.get("cluster") in named]
    if cluster_name_in_request(request):
        return []                       # a cluster named that is none of these: the caller says so
    return rows


def cluster_name_in_request(request: str) -> str:
    """A token shaped like a cluster name ("ks-mgmt-cl01", "mgmt-cluster"), or ""."""
    for token in re.findall(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+", request or ""):
        if re.search(r"cluster|(?:^|[-_])cl\d*(?:[-_]|$)", token, re.IGNORECASE):
            return token
    return ""


def _vsan_fd_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = vsan_fd_counts(rows)
    return {"clusters": len(counts),
            "fault_domains_per_cluster": {c: fds for c, (fds, _h, _cfg, _e) in counts.items()},
            "hosts_per_cluster": {c: hosts for c, (_f, hosts, _cfg, _e) in counts.items()},
            "unconfigured": [c for c, (_f, _h, cfg, _e) in counts.items() if not cfg],
            "architecture": {c: ("ESA" if e is True else "OSA" if e is False else "")
                             for c, (_f, _h, _cfg, e) in counts.items()}}


# ------------------------------------------------------- vSAN CMMDS roles (2026-11-19)
CMMDS_ROLE_KO = {"master": "마스터", "backup": "백업", "agent": "에이전트"}
# vim.vsan.host.NodeState's other values: said as states, never folded into a role (review R1-5).
CMMDS_STATE_KO = {"enteringMaintenanceMode": "유지보수 모드 진입 중", "exitingMaintenanceMode": "유지보수 모드 해제 중",
                  "decommissioning": "해체 중", "starting": "시작 중", "stopping": "중지 중",
                  "disabled": "vSAN 꺼짐", "error": "오류"}
_CMMDS_ORDER = {"master": 0, "backup": 1, "agent": 2}
NO_CLUSTER = "(클러스터 밖 vSAN 호스트)"
# The names a first line spells out before it counts the rest ("esx11, esx12 외 3대").
CMMDS_NAMES = 3


def _vsan_cmmds_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per vSAN host: cluster, host, role (Korean), what the master sees, health and
    vCenter's connection state -- clusters by name, master first. A host that could not be asked
    says why in the role cell ("확인 못 함 (…)"); a state that is no role (decommissioning, entering
    maintenance) is said as that state. The master's row counts the cluster's hosts in its
    sub-cluster ("3/4"), names the ones it does not see, and names apart the members from outside
    the cluster (a stretched or two-node cluster's witness): counting them in gave "4/3" (R1-6).
    Every other host says whether the master sees it."""
    names = {str(r.get("node_uuid")): str(r.get("host") or "") for r in rows if r.get("node_uuid")}
    by_cluster: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if r.get("_error"):
            continue
        by_cluster.setdefault(str(r.get("cluster") or ""), []).append(r)
    out: List[Dict[str, Any]] = []
    for cluster in sorted(by_cluster, key=lambda c: (c == "", c)):
        hosts = by_cluster[cluster]
        masters = [h for h in hosts if str(h.get("role") or "") == "master" and not h.get("error")]
        # One master: its member list is the sub-cluster. Two or none: no single list to compare with.
        master_members = [str(m) for m in masters[0].get("members") or []] if len(masters) == 1 else None
        own = {str(h.get("node_uuid")) for h in hosts if h.get("node_uuid")}
        shaped = []
        for r in hosts:
            role = str(r.get("role") or "")
            if r.get("error"):
                cell = f"확인 못 함 ({r['error']})"
            elif role in CMMDS_ROLE_KO:
                cell = CMMDS_ROLE_KO[role]
            elif role:
                cell = f"{CMMDS_STATE_KO.get(role, role)} ({role})"
            else:
                cell = "확인 못 함 (역할 없음)"
            seen = ""
            if role == "master" and not r.get("error") and master_members is not None and cluster:
                inside = [m for m in master_members if m in own]
                missing = [str(h.get("host") or "") for h in hosts
                           if h.get("node_uuid") and str(h.get("node_uuid")) not in master_members]
                seen = f"{len(inside)}/{len(hosts)}"
                if missing:
                    seen += " (안 보임: " + _some(missing) + ")"
                outside = [m for m in master_members if m not in own]
                if outside:
                    seen += f" (+ 이 클러스터 밖 {len(outside)}개: " + _some(
                        [names.get(m, m[:8]) for m in outside]) + " — witness 일 수 있음)"
            elif master_members is not None and r.get("node_uuid"):
                # Is it in the master's sub-cluster? Says the most about a host vCenter lost.
                seen = "마스터에 보임" if str(r.get("node_uuid")) in master_members else "마스터에 안 보임"
            shaped.append({"cluster": cluster or NO_CLUSTER, "host": str(r.get("host") or ""), "cmmds_role": cell,
                           "members_seen": seen, "vsan_health": str(r.get("health") or ""),
                           "connection_state": str(r.get("connection_state") or ""),
                           "_order": (4 if r.get("error") else _CMMDS_ORDER.get(role, 3))})
        shaped.sort(key=lambda x: (x["_order"], x["host"]))
        for x in shaped:
            x.pop("_order", None)
        out.extend(shaped)
    return out


def _short_host(name: str) -> str:
    return str(name or "").split(".")[0]


def _some(names: List[str], keep: int = CMMDS_NAMES) -> str:
    """"a, b, c 외 4대": a long list of hosts kept to a few names and a count (R1-3)."""
    short = [_short_host(n) for n in names]
    return ", ".join(short[:keep]) + (f" 외 {len(short) - keep}대" if len(short) > keep else "")


# A host the sentence names that may not be in any vSAN cluster: "esx99", "esx99.rainbow.lab".
# Not a version: "ESXi8.0 vSAN 마스터" is no host called ESXi8.0 (review R2-L2).
_CMMDS_HOST_TOKEN = re.compile(r"(?<![a-z0-9_-])(esxi?[-_]?\d+(?!\.\d)[a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*)", re.I)
# Cluster-shaped words of the CMMDS vocabulary, not cluster names: "vSAN sub-cluster member 보여줘".
_CMMDS_NOT_A_CLUSTER = {"sub-cluster", "sub_cluster"}


def cmmds_cluster_in_request(request: str) -> str:
    token = cluster_name_in_request(request)
    return "" if token.lower() in _CMMDS_NOT_A_CLUSTER else token


def cmmds_host_in_request(request: str) -> str:
    m = _CMMDS_HOST_TOKEN.search(request or "")
    return m.group(1) if m else ""


def _vsan_cmmds_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """A named cluster keeps its rows; a named host keeps its whole cluster -- a role means nothing
    without the other members. A cluster or host named that is none of these keeps no row, and the
    caller says which there are (R1 low: "esx99 vSAN 마스터야?" answered with every cluster)."""
    text = (request or "").lower()
    clusters = {str(r.get("cluster") or "") for r in rows}
    named = [c for c in clusters if c and re.search(rf"(?<![a-z0-9_-]){re.escape(c.lower())}(?![a-z0-9_-])", text)]
    if not named:
        named = [str(r.get("cluster") or "") for r in rows if _cmmds_named(r, text)]
    if named:
        kept = [r for r in rows if r.get("cluster") in named]
        # The host the sentence names goes first: with many agents the table is cut and the first line
        # counts agents, so "esx10 vSAN 역할 뭐야" answered without esx10 (review R2-N2).
        asked = [r for r in kept if _cmmds_named(r, text)]
        return asked + [r for r in kept if r not in asked]
    if cmmds_cluster_in_request(request) or cmmds_host_in_request(request):
        return []
    return rows


def _cmmds_named(row: Dict[str, Any], text: str) -> bool:
    h = str(row.get("host") or "").lower()
    return bool(h) and bool(re.search(rf"(?<![a-z0-9_-]){re.escape(h)}(?![a-z0-9_-])", text)
                            or re.search(rf"(?<![a-z0-9_-]){re.escape(_short_host(h))}(?![a-z0-9_.-])", text))


def cmmds_named_rows(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The rows of the hosts the sentence names."""
    text = (request or "").lower()
    return [r for r in rows if _cmmds_named(r, text)]


# "역할" alone with vSAN is also a disk's, a tier's, a network's role ("vSAN 캐시 디스크 역할은 뭐야"), and "뭐야"
# asks what CMMDS is: only a named host makes these a CMMDS role question ("esx10 vSAN 역할 뭐야", A #737).
_CMMDS_ROLE_ONLY = ("역할은", "역할알려", "역할보여", "역할뭐")
_CMMDS_ROLE_WORDS = ("cmmds", "마스터", "master", "백업노드", "backupnode", "backup노드", "에이전트노드", "agentnode",
                     "agent노드", "노드역할", "호스트역할", "noderole", "hostrole", "subcluster", "서브클러스터",
                     "clusterget", "백업이야", "백업인지", "에이전트야", "에이전트인지")
_CMMDS_CONCEPT = re.compile(r"뭐야|뭔가요|뭔데|뭐지|무엇|what\s+is|what's", re.I)


def cmmds_accepts(request: str) -> bool:
    text = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    host = bool(cmmds_host_in_request(request))
    if _CMMDS_CONCEPT.search(request or "") and not host:
        return False
    if any(w in text for w in _CMMDS_ROLE_ONLY) and not any(w in text for w in _CMMDS_ROLE_WORDS):
        return host
    return True


def vsan_cmmds_by_cluster(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, List[str]]]:
    """cluster -> {"master", "backup", "agent", "other", "unknown"} of short host names from the shaped
    rows; "other" entries carry their state ("d(해체 중)")."""
    back = {v: k for k, v in CMMDS_ROLE_KO.items()}
    out: Dict[str, Dict[str, List[str]]] = {}
    for r in rows:
        roles = out.setdefault(str(r.get("cluster") or ""),
                               {"master": [], "backup": [], "agent": [], "other": [], "unknown": []})
        cell = str(r.get("cmmds_role") or "")
        short = _short_host(r.get("host") or "")
        if cell in back:
            roles[back[cell]].append(short)
        elif cell.startswith("확인 못 함"):
            roles["unknown"].append(short)
        else:
            roles["other"].append(f"{short}({cell.split(' (')[0]})")
    return out


def _vsan_cmmds_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    by = vsan_cmmds_by_cluster(rows)
    return {"clusters": len(by), "masters": {c: v["master"] for c, v in by.items()},
            "partition_suspected": [c for c, v in by.items() if len(v["master"]) > 1],
            "unknown": {c: v["unknown"] for c, v in by.items() if v["unknown"]}}


# ------------------------------------------------- login / lockout events (sweep F)
# Event type ids asked of vCenter's event manager. The three bare names are the
# session events every vCenter raises; the dotted ones are the SSO and ESXi
# audit EventEx ids for failed logins and lockouts. An id this vCenter never
# emits returns nothing -- which is why the answer's note lists them.
LOGIN_EVENT_IDS: Tuple[str, ...] = (
    "BadUsernameSessionEvent", "UserLoginSessionEvent", "NoAccessUserEvent",
    "com.vmware.sso.LoginFailure", "esx.audit.account.loginfailures", "esx.audit.account.locked",
)
LOGIN_EVENT_CAP = 1000
LOGIN_WINDOW_HOURS, LOGIN_WINDOW_MAX_HOURS = 24, 24 * 7


def login_event_kind(type_id: str) -> str:
    """실패 / 잠김 / 로그인 from the event type id; the id itself when it is none of those."""
    t = (type_id or "").lower()
    if "lock" in t:
        return "잠김"
    if "badusername" in t or "fail" in t or "noaccess" in t:
        return "실패"
    if "login" in t:
        return "로그인"
    return type_id


# "11월 3일 로그인 실패 이력": a calendar date, not a 3-day window (QA F11).
_CALENDAR_DATE = re.compile(r"\d{1,2}월\d{1,2}일|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}")


def event_window(request: str) -> Tuple[int, int, str]:
    """(hours used, hours asked for, note). "지난 3일" 72, "48시간" 48, "일주일"
    168, "지난 2주" 336 asked -> 168 used; 24 when the sentence names none.
    Never more than seven days (the event database keeps far more, but the
    answer must fit one call and one screen) -- the note says when the ask
    was cut, and when a calendar date was ignored (dates are not supported)."""
    text = re.sub(r"\s+", "", (request or "").lower())
    asked = LOGIN_WINDOW_HOURS
    note = ""
    dated = bool(_CALENDAR_DATE.search(text))
    m = re.search(r"(\d+)(?:시간|hours?|h\b)", text)
    if m:
        asked = int(m.group(1))
    elif (m := re.search(r"(?<!월)(?<!월\d)(?<!월\d\d)(\d+)(?:일(?!자)|days?)", text)) and not re.search(
            r"\d{1,2}월" + re.escape(m.group(1)) + r"일", text):
        asked = int(m.group(1)) * 24
    elif (m := re.search(r"(\d+)(?:주|weeks?)", text)):
        asked = int(m.group(1)) * 24 * 7
    elif re.search(r"일주일|한주|주일|week", text):
        asked = 24 * 7
    elif re.search(r"어제|yesterday", text):
        asked = 48
    elif dated:
        note = "날짜 지정은 지원하지 않아 기본 24시간으로 조회"
    used = max(1, min(asked, LOGIN_WINDOW_MAX_HOURS))
    if used < asked:
        note = f"요청 {_hours_label(asked)} → 최대 7일로 조회"
    return used, asked, note


def event_window_hours(request: str) -> int:
    """The window actually read, in hours (event_window's first value)."""
    return event_window(request)[0]


def login_window(request: str) -> Tuple[int, Optional[Tuple[datetime, datetime]], str]:
    """(hours, (start, end) or None, the words of the first line) of the login-event read: the failed tasks' reading of the
    same words (vmotion_tasks.said_span, window_for). "지난주", "금주", "이틀" and "지난 30분" were read as 24 hours, and the line
    did not say that something else had been asked."""
    from .vmotion_tasks import _HOW_OFTEN, _PERIOD_MINUTES, said_span, window_for
    from .weekuntil import without_deadline
    request = without_deadline(request, _local_now())
    hours, _asked, note = event_window(request)
    span = said_span(request, hours, note, _local_now())
    if span:
        return hours, (span.start, span.end), span.said
    # Minutes said_span did not take, and "이틀에 한 번", are no period: "요청 10분 → 읽지 못함" would call them one.
    hours, note = window_for(_HOW_OFTEN.sub(" ", _PERIOD_MINUTES.sub(" ", request or "")), hours, note)
    return hours, None, f"지난 {_hours_label(hours)}" + (f"({note})" if note else "")


def _hours_label(hours: int) -> str:
    return f"{hours // 24}일" if hours % 24 == 0 and hours > 24 else f"{hours}시간"


_ACCOUNT_IN_REQUEST = re.compile(
    r"([\w.-]+@[\w.-]+)|계정\s*([A-Za-z][\w.@\\-]*)"
    r"|(?<![\w@.-])([A-Za-z][\w.-]*)\s*(?:계정|의|이|가|은|는)?\s*(?:로그인|login|logon|계정)", re.I)
_NOT_AN_ACCOUNT = {"vcenter", "vsphere", "esxi", "esx", "sso", "nsx", "vcf", "ops", "ssh", "vami", "api",
                   "user", "users", "account", "web", "client", "ui", "host", "vm", "vapi", "ad", "ldap",
                   # The period before the word: "last week 로그인 실패" was narrowed to an account named "week".
                   "today", "yesterday", "hour", "hours", "day", "days", "week", "weeks", "month", "minutes", "last", "past", "recent"}
# "esx09 로그인 실패" names a host, not an account (QA F8).
_HOST_SHAPED = re.compile(r"^(?:esxi?\d+[a-z0-9]*(?:\.[a-z0-9-]+)*|[a-z0-9-]+\.[a-z0-9-]+\.[a-z]{2,})$", re.I)


def account_in_request(request: str) -> str:
    """The account the sentence asks about ("bxadm@sample.local", "계정 bxadm",
    "bxadm 계정 잠김", "administrator 로그인 실패"), lower-cased; "" when none.
    A host-shaped token (esx09, esx09.rainbow.lab) is never an account."""
    for m in _ACCOUNT_IN_REQUEST.finditer(request or ""):
        found = (m.group(1) or m.group(2) or m.group(3) or "").strip().lower().rstrip(".")
        if found and found not in _NOT_AN_ACCOUNT and not _HOST_SHAPED.match(found):
            return found
    return ""


def host_in_request(request: str) -> str:
    """"esx09 로그인 실패" -> "esx09": the ESXi host whose events are asked for."""
    m = re.search(r"(?<![a-z0-9])(esxi?\d+[a-z0-9]*(?:\.[a-z0-9-]+)*)", (request or "").lower())
    return m.group(1).rstrip(".") if m else ""


def _account_matches(user: str, wanted: str) -> bool:
    """Case-insensitive; "VSPHERE.LOCAL\\Administrator" answers to administrator@vsphere.local
    and to the bare "administrator"; an event recorded without a domain ("bxadm") answers
    to bxadm@sample.local (QA F11)."""
    u = (user or "").strip().lower()
    if "\\" in u:
        domain, _, local = u.partition("\\")
        u = f"{local}@{domain}"
    if not u or not wanted:
        return False
    if u == wanted:
        return True
    if "@" not in wanted:
        return u.split("@", 1)[0] == wanted
    return "@" not in u and u == wanted.split("@", 1)[0]


def _login_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The event rows as the table shows them; an error from the event manager
    becomes no rows (the headline says it, from the summary)."""
    return [{"time": r.get("time") or "", "user": r.get("user") or "", "ip": r.get("ip") or "",
             "host": r.get("host") or "", "kind": r.get("kind") or "", "message": r.get("message") or "",
             "event_type": r.get("event_type") or ""}
            for r in rows if not r.get("_error")]


def asks_login_failures(request: str) -> bool:
    """A failure or lockout word and none for the successful logins."""
    text = re.sub(r"\s+", "", (request or "").lower())
    return bool(re.search(r"실패|fail|잠김|잠금|잠겼|lock|인증오류|인증에러", text) and not re.search(r"성공|success|전체|모든|all", text))


def _login_refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The account named keeps its rows only; a host named keeps the events of
    that host; a failure/lockout word drops the successful logins (they are
    the bulk of a busy vCenter's events)."""
    wanted = account_in_request(request)
    if wanted:
        rows = [r for r in rows if _account_matches(str(r.get("user") or ""), wanted)]
    host = host_in_request(request)
    if host:
        rows = [r for r in rows if _same_host(str(r.get("host") or ""), host)]
    if asks_login_failures(request):
        rows = [r for r in rows if r.get("kind") in ("실패", "잠김")]
    return rows


def login_headline(raw: Any, all_rows: List[Dict[str, Any]], rows: List[Dict[str, Any]], request: str) -> str:
    """The first line of the login-event answer (sweep F): the window, the failure
    count with distinct users and client IPs, the lockouts -- for the account
    (or host) asked about when there is one. Zero is said as "none recorded in
    the window", never as "no such account"; a refused query says so; what the
    event store cannot show (SSO/AD lockouts, vAPI session settings) is said
    when the sentence asks for it."""
    _hours, _span, window = login_window(request)
    error = next((r.get("_error") for r in (raw or []) if isinstance(r, dict) and r.get("_error")), "")
    if error:
        return f"{window} 로그인 이벤트를 읽지 못함: {str(error)[:80]}."
    account = account_in_request(request)
    host = host_in_request(request)
    hosts = {str(r.get("host") or "") for r in rows if r.get("host")}
    subject = account or (next(iter(hosts)) if host and len(hosts) == 1 else host)
    who = f"{subject}: " if subject else ""
    text = re.sub(r"\s+", "", (request or "").lower())
    extras = []
    if re.search(r"잠김|잠금|잠겼|lock", text):
        extras.append("SSO/AD 계정 잠김은 vCenter 이벤트에 남지 않음(여기 잠김은 ESXi 로컬 계정)")
    if re.search(r"타임아웃|timeout|세션|session|vapi", text):
        extras.append("vAPI 세션 타임아웃 설정값은 API 로 못 읽음(KB)")
    tail = (" " + " · ".join(extras) + ".") if extras else ""
    capped = next((r.get("_capped") for r in (raw or []) if isinstance(r, dict) and r.get("_capped")), "")
    if capped == "oldest":
        # The window asked is not the window read then: say from when.
        first = str((raw or [{}])[-1].get("time") or "")
        tail = (f" ❗ {LOGIN_EVENT_CAP}건 상한: 최신 {LOGIN_EVENT_CAP}건만, 더 오래된 이벤트는 빠졌습니다"
                + (f"(읽은 것은 {first} 부터)." if first else ".") + tail)
    elif capped:
        tail = (f" ❗ {LOGIN_EVENT_CAP}건 상한에 걸려 일부가 빠졌고, 어느 쪽이 빠졌는지는 알 수 없습니다"
                "(기간을 좁혀 다시 물어 주세요).") + tail
    if not rows:
        if (account or host) and all_rows:
            others = len({str(r.get('user') or '').lower() for r in all_rows if r.get('user')})
            return (f"{who}{window} 로그인 실패·잠김 이벤트 없음 (같은 기간 다른 사용자 {others}명의 이벤트 "
                    f"{len(all_rows)}건은 있음). 이벤트 DB 보존 기간 밖이면 보이지 않습니다.") + tail
        return (f"{who}{window} 로그인 실패·잠김 이벤트 없음 (조회한 기간에 기록 없음; "
                f"이벤트 DB 보존 기간 밖이면 보이지 않습니다).") + tail
    s = _login_summary(rows)
    parts = [f"로그인 실패 {s['failures']}건"
             + (f"(IP {s['ips']}개)" if account else f"(사용자 {s['users']}명, IP {s['ips']}개)"),
             f"잠김 이벤트 {s['locked']}건"]
    if s["logins"]:
        parts.append(f"로그인 {s['logins']}건")
    return f"{who}{window} " + ", ".join(parts) + "." + tail


def _login_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    failures = [r for r in rows if r.get("kind") == "실패"]
    return {"events": len(rows), "failures": len(failures),
            "locked": sum(1 for r in rows if r.get("kind") == "잠김"),
            "logins": sum(1 for r in rows if r.get("kind") == "로그인"),
            "users": len({str(r.get("user") or "").lower() for r in failures if r.get("user")}),
            "ips": len({r.get("ip") for r in failures if r.get("ip")}),
            "by_kind": {k: sum(1 for r in rows if r.get("kind") == k)
                        for k in ("실패", "잠김", "로그인") if any(r.get("kind") == k for r in rows)}}


def _cluster_rows(rows: List[Dict[str, Any]],
                  host_table: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """One row per cluster: hosts, VMs, total CPU/memory, DRS, HA, status (issue #94 item 2: the REST
    list has only drs/ha flags). A value the SDK did not give stays blank, never 0.

    VMs are counted through the cluster's own `host` references and the joined hosts' `vm` lists:
    `summary.usageSummary` is not a property on vCenter 9.x -- the sweep failed with
    InvalidProperty on the lab (159, 2026-10-30). The join reads only name and vm (no `parent`,
    whose name costs one round trip per host, QA B-1); the moid match keeps two datacenters'
    "mgmt-cluster" apart. A host read without its vm list leaves the cell blank, never 0."""
    out = []
    for r in rows:
        hosts = r.get("summary.numHosts")
        vms: Optional[int] = None
        refs = [getattr(h, "_moId", None) for h in (r.get("host") or [])]
        mine = [(host_table or {}).get(m or "") for m in refs]
        if refs and all(h is not None and "vm" in h for h in mine):
            vms = sum(len(h.get("vm") or []) for h in mine)
        elif not refs and isinstance(hosts, (int, float)) and int(hosts) == 0:
            vms = 0
        cpu = r.get("summary.totalCpu")
        mem = r.get("summary.totalMemory")
        drs = _val(r.get("configuration.drsConfig"), "enabled", default=None)
        ha = _val(r.get("configuration.dasConfig"), "enabled", default=None)
        summary = r.get("summary")
        evc = getattr(summary, "currentEVCModeKey", None)
        if isinstance(evc, str) and evc.strip():
            evc = evc.strip()
        else:
            # "off" only from a summary object that was read and carries the field (unset = EVC off). No summary,
            # or one without the field, is "not read": a dropped or refused property must never read as off.
            evc = "off" if summary is not None and hasattr(summary, "currentEVCModeKey") else ""
        out.append({"name": r.get("name") or "",
                    "hosts": int(hosts) if isinstance(hosts, (int, float)) else "",
                    "vms": int(vms) if isinstance(vms, (int, float)) else "",
                    "cpu_GHz": round(float(cpu) / 1000.0, 1) if isinstance(cpu, (int, float)) else "",
                    "memory_GB": int(round(float(mem) / 1024 ** 3)) if isinstance(mem, (int, float)) else "",
                    "drs": ("on" if drs else "off") if isinstance(drs, bool) else "",
                    "ha": ("on" if ha else "off") if isinstance(ha, bool) else "",
                    "evc": evc,
                    "status": str(r.get("summary.overallStatus") or "")})
    out.sort(key=lambda x: x["name"])
    return out


_ASKS_EVC = re.compile(r"(?<![a-z])evc(?![a-z])", re.I)


def asks_evc(request: str) -> bool:
    """Whether the sentence asks about EVC. The one test for the column here and the first line in tools.py:
    two copies of the pattern would drift (QA 595-4)."""
    return bool(_ASKS_EVC.search(request or ""))


def _cluster_evc_column(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The EVC column only for a question about EVC: every other cluster answer keeps its eight columns
    (a ninth costs width on each of them, and the small model reads narrower tables better)."""
    if asks_evc(request):
        return rows
    return [{k: v for k, v in r.items() if k != "evc"} for r in rows]


def _cluster_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"clusters": len(rows),
            "hosts": sum(r["hosts"] for r in rows if isinstance(r["hosts"], int)),
            "vms": sum(r["vms"] for r in rows if isinstance(r["vms"], int))}


def _vmk_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    mtus: Dict[str, int] = {}
    for r in rows:
        key = str(r.get("mtu") or "?")
        mtus[key] = mtus.get(key, 0) + 1
    return {"adapters": len(rows), "hosts": len({r.get("host") for r in rows}), "by_mtu": mtus,
            "over_vds": [f"{r['host']} {r['vmk']}" for r in rows if vmk_mtu_mismatch(r)],
            "odd_in_portgroup": [f"{r['host']} {r['vmk']}" for r in vmk_odd_ones(rows)]}


def vmk_mtu_mismatch(row: Dict[str, Any]) -> bool:
    """A vmk whose MTU is LARGER than its distributed switch's: frames the
    switch will not carry (a TEP at 1600 on a 9000 vDS is fine)."""
    sw = row.get("vds_mtu")
    mtu = row.get("mtu")
    try:
        return sw not in ("", None) and mtu not in ("", None) and int(mtu) > int(sw)
    except (TypeError, ValueError):
        return False


def _vmk_address(spec: Any) -> Dict[str, Any]:
    """ip, mask and prefix of a vmk (#25 follow-up, showcase F5: one host's
    vMotion vmk on a /30 inside the others' /24 is the fault to find).
    IPv4 first; an IPv6-only vmk gives its first global address and prefix
    length (link-local fe80:: is every vmk's and says nothing)."""
    ip = str(_val(spec, "ip", "ipAddress") or "")
    mask = str(_val(spec, "ip", "subnetMask") or "")
    if ip:
        return {"ip": ip, "mask": mask, "prefix": mask_prefix(mask)}
    for a in (_val(spec, "ip", "ipV6Config", "ipV6Address", default=None) or []):
        addr = str(getattr(a, "ipAddress", "") or "")
        if addr and not addr.lower().startswith("fe80"):
            plen = getattr(a, "prefixLength", None)
            return {"ip": addr, "mask": "", "prefix": int(plen) if plen is not None else None}
    return {"ip": "", "mask": "", "prefix": None}


def mask_prefix(mask: str) -> Optional[int]:
    """255.255.255.0 -> 24; None for no mask or one that is not contiguous."""
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen if mask else None
    except ValueError:
        return None


def vmk_address(row: Dict[str, Any]) -> Tuple[str, Optional[int]]:
    """(address, prefix length) of a row, from "ip/prefix" or the two keys."""
    ip = str(row.get("ip") or "")
    if "/" in ip:
        ip, _, plen = ip.partition("/")
        return ip, int(plen) if plen.isdigit() else None
    prefix = row.get("prefix")
    return ip, int(prefix) if prefix not in ("", None) else None


def vmk_subnet(row: Dict[str, Any]) -> str:
    """The network a vmk sits in, "192.168.113.0/24"; "" when the address
    or the prefix is missing."""
    ip, prefix = vmk_address(row)
    if not ip or prefix is None:
        return ""
    try:
        return str(ipaddress.ip_interface(f"{ip}/{prefix}").network)
    except ValueError:
        return ""


_NSX_STACKS = {"vxlan": "NSX TEP", "hyperbus": "NSX hyperbus"}


def vmk_group(row: Dict[str, Any]) -> str:
    """What a vmk is compared WITH. A real port group by its name; NSX's
    opaque ports all read "(NSX 포트)", so they go by netstack instead --
    on the real lab the TEPs (9000) and hyperbus (1500, as designed) shared
    "(NSX 포트)" and every vmk50 came out as the odd one (157, 2026-10-21)."""
    pg = str(row.get("portgroup") or "")
    if not pg or pg.startswith("("):
        stack = str(row.get("netstack") or "")
        return _NSX_STACKS.get(stack, stack) if stack else ""
    return pg


def vmk_labeler(rows: List[Dict[str, Any]]) -> Callable[[Dict[str, Any]], str]:
    """The comparison key of a vmk among `rows`: its group, and its switch
    too when the same group name sits on more than one switch. Two VCF
    clusters each with a "vmotion-pg" on their own vDS (and their own
    network pool) are two groups, not a split (QA on #36)."""
    switches: Dict[str, set] = {}
    for r in rows:
        switches.setdefault(vmk_group(r), set()).add(str(r.get("switch") or ""))
    ambiguous = {g for g, sw in switches.items() if g and len(sw) > 1}

    def label(row: Dict[str, Any]) -> str:
        group = vmk_group(row)
        return f"{group}@{row.get('switch')}" if group in ambiguous and row.get("switch") else group
    return label


def _vmk_by_portgroup(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    label = vmk_labeler(rows)
    by_pg: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        key = label(r)
        if key and r.get("mtu") not in ("", None):
            by_pg.setdefault(key, []).append(r)
    return by_pg


def _mtu_counts(group: List[Dict[str, Any]]) -> Dict[Any, int]:
    counts: Dict[Any, int] = {}
    for r in group:
        counts[r["mtu"]] = counts.get(r["mtu"], 0) + 1
    return counts


def vmk_odd_ones(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The adapters whose MTU differs from the other hosts' on the same port
    group -- "that host alone is 9000" (showcase F5). Only when one MTU is
    the clear majority: on a 2:2 split there is no "rest" to differ from,
    and picking one named the wrong hosts (QA on #25: esx08·esx11 at 9000
    came out as "esx09, esx10 differ"). Ties are `vmk_split_portgroups`."""
    odd: List[Dict[str, Any]] = []
    for group in _vmk_by_portgroup(rows).values():
        if len(group) < 2:
            continue
        counts = _mtu_counts(group)
        if len(counts) < 2:
            continue
        top = max(counts.values())
        if sum(1 for n in counts.values() if n == top) > 1:
            continue                                  # a tie: no majority to name
        common = max(counts, key=lambda k: counts[k])
        label = vmk_labeler(rows)
        odd += [dict(r, _common=common, _group=label(r)) for r in group if r["mtu"] != common]
    return odd


def vmk_split_portgroups(rows: List[Dict[str, Any]]) -> List[Tuple[str, List[Tuple[Any, List[str]]]]]:
    """Port groups whose hosts split evenly between MTUs, as
    [(portgroup, [(mtu, [short host, ...]), ...])], larger MTU first --
    "vmotion-pg: MTU 9000 = esx08·esx11, MTU 1500 = esx09·esx10"."""
    out = []
    for pg, group in _vmk_by_portgroup(rows).items():
        counts = _mtu_counts(group)
        if len(counts) < 2:
            continue
        top = max(counts.values())
        if sum(1 for n in counts.values() if n == top) < 2:
            continue
        sides = []
        for mtu in sorted(counts, key=lambda m: -int(m) if str(m).isdigit() else 0):
            hosts = sorted({str(r.get("host", "")).split(".")[0] for r in group if r["mtu"] == mtu})
            sides.append((mtu, hosts))
        out.append((pg, sides))
    return out


def vmk_peers(rows: List[Dict[str, Any]], host: str) -> List[Tuple[str, List[Tuple[Any, List[str]]]]]:
    """For a host named in the question: the OTHER hosts' MTUs on each port
    group this host's adapters use -- the comparison the named view lost
    ("esx11 VMkernel 어댑터 MTU 보여줘", QA on #25)."""
    label = vmk_labeler(rows)
    mine = {label(r) for r in rows if str(r.get("host", "")) == host} - {""}
    out = []
    for pg, group in _vmk_by_portgroup(rows).items():
        if pg not in mine:
            continue
        others = [r for r in group if str(r.get("host", "")) != host]
        if not others:
            continue
        sides = []
        for mtu in sorted(_mtu_counts(others), key=lambda m: -int(m) if str(m).isdigit() else 0):
            sides.append((mtu, sorted({str(r.get("host", "")).split(".")[0]
                                       for r in others if r["mtu"] == mtu})))
        out.append((pg, sides))
    return out


def vmk_subnet_splits(rows: List[Dict[str, Any]]) -> List[Tuple[str, List[Tuple[str, List[str]]]]]:
    """Port groups whose hosts' vmks sit in more than one subnet, as
    [(group, [(subnet, [short host, ...]), ...])], the most hosts first --
    "vmotion-pg: 192.168.113.0/24 = esx08·esx09·esx10, 192.168.113.24/30 =
    esx11" (#25 follow-up, showcase F5)."""
    by_group: Dict[str, Dict[str, set]] = {}
    label = vmk_labeler(rows)
    for r in rows:
        group, net = label(r), vmk_subnet(r)
        # NSX's TEPs come from per-cluster IP pools: different subnets are
        # the design, not a fault (QA on #36).
        if str(r.get("netstack") or "") in _NSX_STACKS:
            continue
        if group and net:
            by_group.setdefault(group, {}).setdefault(net, set()).add(str(r.get("host", "")).split(".")[0])
    out = []
    for group, nets in by_group.items():
        if len(nets) < 2 or len(set().union(*nets.values())) < 2:
            continue
        sides = sorted(((net, sorted(hosts)) for net, hosts in nets.items()), key=lambda kv: (-len(kv[1]), kv[0]))
        out.append((group, sides))
    return out


def vmk_subnet_peers(rows: List[Dict[str, Any]], host: str) -> List[Tuple[str, str, List[Tuple[str, List[str]]]]]:
    """For a named host: per port group it uses, its own subnet and the
    OTHER hosts' subnets that differ from it, as [(group, mine, [(subnet,
    [hosts])])] -- empty sides mean every other host is in the same one."""
    out = []
    label = vmk_labeler(rows)
    done = set()
    for r in rows:
        if str(r.get("host", "")) != host or str(r.get("netstack") or "") in _NSX_STACKS:
            continue
        group, mine = label(r), vmk_subnet(r)
        # One sentence per group: two vmks of one group on this host said
        # "서브넷 다름" twice (QA on #36).
        if not group or not mine or group in done:
            continue
        done.add(group)
        others: Dict[str, set] = {}
        for o in rows:
            if str(o.get("host", "")) != host and label(o) == group and vmk_subnet(o):
                others.setdefault(vmk_subnet(o), set()).add(str(o.get("host", "")).split(".")[0])
        if not others:
            continue
        differ = sorted(((n, sorted(h)) for n, h in others.items() if n != mine), key=lambda kv: (-len(kv[1]), kv[0]))
        out.append((group, mine, differ))
    return out


def vmk_fault_rows(rows: List[Dict[str, Any]]) -> set:
    """(host, vmk) of the adapters the first line names as out of line:
    larger than the vDS, the odd MTU out, or in a subnet the rest of the
    group is not in. A cut table keeps them first (QA on #36: esx11's row
    went off the table while the first line pointed at it)."""
    keys = {(r.get("host"), r.get("vmk")) for r in rows if vmk_mtu_mismatch(r)}
    keys |= {(r.get("host"), r.get("vmk")) for r in vmk_odd_ones(rows)}
    label = vmk_labeler(rows)
    for group, sides in vmk_subnet_splits(rows):
        if len(sides) > 1 and len(sides[0][1]) > len(sides[1][1]):
            minority = {net for net, _ in sides[1:]}
            keys |= {(r.get("host"), r.get("vmk")) for r in rows
                     if label(r) == group and vmk_subnet(r) in minority}
    return keys


FAULT_MARK = "❗"


def vmk_mark_faults(rows: List[Dict[str, Any]], among: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """The rows with the cell that is out of line marked "❗1500" / "❗192.168.113.25/30", so the eye
    finds it in the table without reading the first line (admin, 2026-10-29). `among` is the set the
    comparison runs over (every host's adapters) when `rows` is one host's. A clear majority marks
    the minority; an even split marks both sides -- the inconsistency is the point, and naming one
    side as "the odd one" picked the wrong hosts before (QA on #25)."""
    among = among if among is not None else rows
    mtu_keys = {(r.get("host"), r.get("vmk")) for r in among if vmk_mtu_mismatch(r)}
    mtu_keys |= {(r.get("host"), r.get("vmk")) for r in vmk_odd_ones(among)}
    label = vmk_labeler(among)
    for group, _sides in vmk_split_portgroups(among):
        mtu_keys |= {(r.get("host"), r.get("vmk")) for r in among if label(r) == group}
    net_keys = set()
    for group, sides in vmk_subnet_splits(among):
        if len(sides) > 1 and len(sides[0][1]) > len(sides[1][1]):
            minority = {net for net, _ in sides[1:]}
        else:
            minority = {net for net, _ in sides}                       # a tie: both sides
        net_keys |= {(r.get("host"), r.get("vmk")) for r in among
                     if label(r) == group and vmk_subnet(r) in minority}
    out = []
    for r in rows:
        key = (r.get("host"), r.get("vmk"))
        if key in mtu_keys or key in net_keys:
            r = dict(r)
            if key in mtu_keys and r.get("mtu") not in ("", None):
                r["mtu"] = f"{FAULT_MARK}{r['mtu']}"
            if key in net_keys and r.get("ip"):
                r["ip"] = f"{FAULT_MARK}{r['ip']}"
        out.append(r)
    return out


def _uplink_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    switches = sorted({r["switch"] for r in rows if r.get("switch")})
    return {"uplinks": len(rows), "with_neighbor": sum(1 for r in rows if r.get("switch")),
            "switches": switches, "down": sum(1 for r in rows if r.get("link") == "down")}


# 이름을 말한 분산 스위치 질문에서 이름으로 좁힌다. REST 에 스위치 엔드포인트가 없어 이름이 붙어도
# 전수 조회로 답하는데(#221), 좁히지 않으면 "ks-mgmt-vds01 상세 정보" 에 스위치 4개가 통째로 나갔다
# (159, 2026-11-03). 그 이름이 없으면 전체를 주되 빈 표를 "없음" 으로 말하지 않는다(규칙 1) --
# 말하는 일은 `dvs_headline` 이 한다.
# Narrow a named switch question. The sweep answers even with a name (REST has no switch endpoint);
# unnarrowed it returned every switch for one named one.
def _by_named_row(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    packed = re.sub(r"\s+", "", (request or "").lower())
    mine = [r for r in rows if str(r.get("name") or "").strip()
            and re.sub(r"\s+", "", str(r["name"]).lower()) in packed]
    # 그 이름이 없으면 전체를 준다. 빈 표로 돌리면 머리말을 붙일 자리까지 사라진다 --
    # "없다" 는 사실은 `dvs_headline` 이 말하고, 표는 있는 것을 보여 준다(규칙 1).
    # An empty table would take the headline's place with it: the headline says "not there",
    # the table shows what is.
    return mine or rows


# 문장이 포트그룹을 말하고 있는가. 이것을 먼저 요구하지 않으면 이름이 "-pg" 로 끝나는 VM 질문
# ("web-pg VM 의 네트워크 보여줘")에 포트그룹 문장이 붙었다(QA 2026-11-03, F4b).
# Require the sentence to be about port groups: otherwise a VM whose name ends in -pg got one.
# 운영자는 포트그룹을 "네트워크" 라고도 부른다(vSphere UI 의 Networks). 그 말을 빼 두었더니
# "mgmt-pg 네트워크 보여줘" 가 이름을 대고 물었는데 아무 말 없이 거르지 않은 VM 표로 끝났다
# (QA 2026-11-03, N2).
# Operators also say "네트워크" for a port group; leaving it out lost the warning for that phrasing.
_SAYS_PG = re.compile(r"포트\s*그룹|portgroup|port group|dvpg|네트워크|network", re.IGNORECASE)
_PG_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+")
# 이름 모양으로 거르지 않는다 -- 랩의 진짜 포트그룹 이름에 esx 도 cl01 도 들어 있다
# (VDS-ESX09-HoloPG, ks-mgmt-cl01-vds01-pg-vm-mgmt). 대신 **문장**을 본다: 토큰 바로 뒤에서
# 그것을 클러스터·호스트·스위치·VM 이라고 부르면 포트그룹 후보가 아니다("ks-mgmt-cl01 클러스터의
# 분산 포트그룹 보여줘"). 점이 있는 FQDN 은 호스트다(QA 2026-11-03, F4).
# Judge by what the sentence calls the token, not by the token's shape: the lab's real port-group
# names contain both "esx" and "cl01".
_CALLED_OTHER = re.compile(
    r"\s*(?:(?:의|은|는|에|에서)\s*)?(?:클러스터|cluster|호스트|host|스위치|switch|vm|가상\s*머신|서버|server)",
    re.IGNORECASE)


def portgroup_name_in_request(request: str, names, others=()) -> str:
    """문장이 포트그룹이라고 부른 이름 중 어느 것과도 맞지 않는 것(없으면 "").

    "mgmt-pg 분산 포트그룹 보여줘" 는 랩에 그런 포트그룹이 없는데도 VM 109대의 네트워크 표로
    답했다 -- 물어본 이름은 그 표 어디에도 없다(159, 2026-11-03).
    The name the sentence calls a port group when no row carries it.
    """
    if not _SAYS_PG.search(request or ""):
        return ""
    known = {re.sub(r"\s+", "", str(n).lower()) for n in names if n}
    # 표가 알고 있는 다른 이름(VM·호스트)은 포트그룹 후보가 아니다. 문장 모양만 보던 때는
    # "bvx-testvm01 의 포트그룹 보여줘" 가 그 VM 이름을 "없는 포트그룹" 이라고 단정했다 --
    # 있는 객체를 없다고 말하는 것이다(QA 2026-11-03, N1). 데이터로 판정한다.
    # Names the table itself knows (VMs, hosts) are not port-group candidates.
    not_pg = {re.sub(r"\s+", "", str(n).lower()) for n in others if n}
    text = request or ""
    for found in _PG_TOKEN.finditer(text):
        token = found.group(0)
        lowered = token.lower()
        if "." in token:                       # FQDN 은 호스트다 / a dotted name is a host
            continue
        if lowered in not_pg:
            continue
        # "rainbow-cluster" 처럼 이름 자체가 클러스터라고 말하는 것. 랩의 진짜 포트그룹 이름에 든
        # "cl01" 과 달리 "-cluster" 로 끝나는 포트그룹은 없다.
        # A name that says it is a cluster; the lab's port groups carry "cl01", never "-cluster".
        if re.search(r"[-_]cluster$", lowered):
            continue
        # 표의 이름들이 이 토큰으로 시작하면 그것은 그 이름들을 담은 것(클러스터·스위치)이고
        # 빠진 포트그룹이 아니다. "ks-mgmt-cl01 의 포트그룹 보여줘" 가 "그런 포트그룹이 없습니다"
        # 로 나갔는데, ks-mgmt-cl01 은 표의 포트그룹 6개와 스위치 2개의 앞머리다 -- 있는 것을
        # 없다고 말한 것이다(159 f, 2026-11-03). 문장 모양이 아니라 표의 이름으로 판정한다.
        # When the table's own names start with the token it is their container, not a missing one.
        if any(n.startswith(lowered + "-") or n.startswith(lowered + "_") for n in known):
            continue
        if _CALLED_OTHER.match(text, found.end()):
            continue
        if lowered not in known:
            return token
    return ""


def switch_name_in_request(request: str, rows: List[Dict[str, Any]]) -> str:
    """문장이 부른 스위치 이름 중 어느 행과도 맞지 않는 것(없으면 ""). 머리말이 그것을 말한다."""
    names = {re.sub(r"\s+", "", str(r.get("name") or "").lower()) for r in rows}
    for token in re.findall(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+", request or ""):
        if re.search(r"vds|dvs|switch|스위치", token, re.IGNORECASE) and token.lower() not in names:
            return token
    return ""


FLEET_QUERIES: List[FleetQuery] = [
    # VMkernel 어댑터. "VMkernel 어댑터 MTU 보여줘", "esx11 VMkernel 어댑터 MTU",
    # "vMotion vmk MTU 보여줘" were no_match; the vDS MTU alone does not say
    # which host's vmk sits at 1500 (issue #18, showcase F5, 2026-10-20).
    FleetQuery(
        key="host_vmk",
        kind_name="HostSystem",
        properties=["name"],
        shape=_vmk_rows,
        required=[["~vmk", "vmkernel", "vm커널", "커널어댑터", "커널포트", "vmk어댑터",
                   "넷스택", "netstack", "tcpip스택", "vmotionmtu",       # "vMotion MTU 확인해줘" (QA on #25)
                   # "vMotion 네트워크 구성도" listed VMs; the vMotion network IS
                   # the vmk adapters that carry it (QA 2 on #14).
                   "vmotion네트워크", "vmotionnetwork", "vmotion어댑터",
                   # "vMotion 서브넷 보여줘" was no_match (#25 follow-up, F5).
                   "vmotion서브넷", "vmotionsubnet", "vmotion대역", "vmotion마스크", "vmotionip",
                   # "vMotion 넷마스크/CIDR", "vmotion 아이피", "esx11 vmotion 설정
                   # 확인" were no_match or a VM list (QA on #36).
                   "vmotionnetmask", "vmotion넷마스크", "vmotioncidr", "vmotion아이피",
                   # "설정 확인" only: "vMotion 설정 방법/변경/요구사항" are the
                   # documents' (QA2 on #36).
                   "vmotion설정확인"]],
        # "vMotion 대역폭 제한" is bandwidth (QA on #36: it became the subnet table).
        # "패킷", "플로우", "토폴로지" ... stay with the flow topic that owns them ("vmk 패킷 드롭" is a counter, not this
        # table); only the word "트래픽" is let through below (covers_topics), as a service's name.
        exclude=("대역폭", "bandwidth", "패킷", "packet", "플로우", "flow", "토폴로지", "topology", "통신경로"),
        refine=_vmk_refine,
        summary=_vmk_summary,
        method="collect_vmkernel",
        by_name=True,
        # "vMotion 트래픽 담당하는 VMkernel NIC MTU" is this table; "트래픽" there names the service, it is not a flow
        # analysis (it was sent to Operations for Networks, 159, 2026-11-10, #414).
        covers_topics=("netflow",),
        note=("Each host's VMkernel adapters (vmk) with the port group or vDS "
              "they sit on, IP, MTU, TCP/IP netstack and the services bound to "
              "them (Management, vMotion, vSAN, NSX TEP = the vxlan netstack). "
              "Read via the vSphere SDK."),
    ),
    # The cluster list with substance (issue #94 item 2, show 10-27): REST /api/vcenter/cluster has
    # only the DRS/HA flags; hosts, VMs, CPU and memory are the SDK's summary. Korean words only, so
    # the English "list clusters" of the routing baseline keeps its REST answer.
    FleetQuery(
        key="clusters",
        kind_name="ClusterComputeResource",
        properties=["name", "host", "summary.numHosts", "summary.totalCpu",
                    "summary.totalMemory", "configuration.drsConfig", "configuration.dasConfig",
                    # "우리 클러스터에 evc모드 적용되어 있어?" got this table with no EVC column and the model filled
                    # the gap with its own sentence (#591). One more property of the same sweep, no extra call.
                    # The whole `summary`, not `summary.currentEVCModeKey`: the declared type of the property is the
                    # base ComputeResource.Summary and the EVC key lives on the cluster subtype, the shape that came
                    # back InvalidProperty for `summary.usageSummary` on the lab (159, 2026-10-30). A refused path is
                    # dropped by the retry in _collect_tolerant and the row would then read "off" (QA 595-1).
                    "summary.overallStatus", "summary"],
        join_kind_name="HostSystem",
        join_properties=["name", "vm"],
        shape=_cluster_rows,
        refine=_cluster_evc_column,
        required=[["클러스터"], ["목록", "조회", "현황", "정보", "리스트", "보여", "알려", "전체", "있어", "몇개", "몇대",
                                # "mgmt-cluster 클러스터 호스트 수" answered the whole fleet's 4 hosts (A's L2 on #142).
                                "호스트수", "vm수", "개수", "대수"]],
        # "<클러스터> 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘" 가 이 전수 조회에 걸려 클러스터 요약
        # 한 줄로 답했다(랩에서는 그 안의 VM 목록) -- 물어본 것은 호스트다(159, 2026-11-03, #220).
        # 이미 있던 호스트목록·호스트들·호스트상태·호스트이름 옆에 상세·정보·사양 꼴을 더한다.
        # A host-detail question is not the cluster summary (#220).
        exclude=("호스트목록", "호스트들", "호스트상태", "호스트이름",
                 "호스트상세", "호스트정보", "호스트사양", "호스트버전", "호스트빌드", "호스트의정보", "호스트의상세",
                 # "호스트는"·"호스트가뭐" 는 조사형이라 너무 넓었다: "클러스터 상태 보여줘 호스트는
                 # 정상이야?" 가 clusters 를 끄고 REST 호스트 목록으로 떨어져 클러스터 상태 주의 경고를
                 # 잃었다(QA V4 on #220, 2026-11-03). 호스트를 주어로 삼은 꼴만 남긴다.
                 # Particle forms were too wide; only the shapes that make the host the subject stay.
                 "호스트보여", "호스트알려", "호스트리스트",
                 "vm목록", "vm들", "가상머신", "데이터스토어", "vsan", "용량", "사용률", "사용량", "추이", "알람", "알림",
                 "nsx", "엣지", "edge", "전송", "구성도", "토폴로지", "관계", "supervisor", "vks", "쿠버", "k8s",
                 "kubernetes", "매니저", "방법", "절차", "추가", "생성", "유지보수", "설정", "라이선스", "인증서",
                 "업그레이드", "버전", "리소스풀", "남은", "여유", "예측", "runway"),
        summary=_cluster_summary,
        by_name=True,
        note=("Clusters from the vSphere SDK: hosts, VMs, total CPU (GHz) and memory (GB), DRS, HA and "
              "overall status. A blank cell is a value the SDK did not report, not zero."),
    ),
    # vSAN fault domains and what the storage policies need of them (sweep A,
    # 2026-11-02): "vSAN 폴트 도메인 구성", "RAID6 FTT2 정책 쓸 수 있어?". The
    # host's vsanHostConfig is the only place the domain is written; the
    # policy arithmetic is counts only (PBM, which holds each VM's policy, is
    # not read). "컨트롤러"/"펌웨어" keep the RAID controller questions with the
    # hardware sweep and the manuals.
    # vSAN CMMDS roles (admin, 2026-11-19): "vSAN CMMDS 마스터 누구야", "vSAN 마스터 노드 어디야",
    # "ks-mgmt-cl01 vSAN 백업 노드". Each host's own HostVsanSystem.QueryHostStatus() -- the vSAN health
    # summary of Operations does not say which host is the master. "마스터" needs a vSAN word with it
    # ("마스터 이미지", "SDDC Manager 마스터" are not CMMDS); "cmmds" alone is enough.
    FleetQuery(
        key="vsan_cmmds",
        kind_name="HostSystem",
        properties=["name"],
        shape=_vsan_cmmds_rows,
        # English spaced forms are matched on the space-free text: "vSAN backup node" is "vsanbackupnode".
        required=[["cmmds", "vsan", "브이산"],
                  # "역할" alone is also a permission or a service's role ("vSAN 관리자 역할", "vSAN Health
                  # Service 역할", review R2-N1): only with a node or host word, or asked of one host.
                  ["cmmds", "마스터", "~master", "백업노드", "backupnode", "backup노드", "에이전트노드", "agentnode",
                   "agent노드", "노드역할", "호스트역할", "noderole", "hostrole", "subcluster", "서브클러스터",
                   "clusterget", "역할뭐", "역할은", "역할알려", "역할보여",
                   "백업이야", "백업인지", "에이전트야", "에이전트인지"]],
        # The table is who holds which role now. Everything else stays where it went (review R1):
        # a log or alert word is Logs' or Operations' ("CMMDS 오류 로그" -- "Failed to find object from
        # CMMDS" is a vsansystem log line); when, why and what-if are the logs' or a document's ("마스터
        # 노드 바뀐 시간", "failover 원인", "재부팅 해도 돼?") -- the current master would read as an
        # answer to "when"; a metric is Operations' ("마스터 노드 CPU 사용률" reached vCenter's refusal and
        # stopped there); a VM sentence keeps its VM answer ("vsanDatastore 에 있는 마스터 VM", the
        # datastore's default name carries "vsan"); a key, a document or a tool is not a role either.
        exclude=("방법", "절차", "어떻게", "howto", "procedure", "nsx", "sddc", "이미지", "image", "템플릿",
                 # "지정된 호스트" asks who the master is; only setting one is a how-to (A, #737).
                 "template", "변경", "바꾸", "바뀌", "바뀐", "지정방법", "지정하", "지정할", "지정해", "설정", "선출",
                 "election",
                 "로그", "~log", "~logs", "syslog", "오류", "에러", "~error", "~errors", "알림", "알람", "~alert",
                 "~alarm", "원인", "이유", "왜", "언제", "시간", "시각", "이력", "history", "failover", "페일오버",
                 "장애", "영향", "재부팅", "reboot", "재시작", "restart", "해도돼", "괜찮",
                 "cpu", "메모리", "memory", "사용률", "사용량", "추이", "성능", "performance", "지연", "latency",
                 "iops", "~vm", "~vms", "가상머신", "스냅샷", "snapshot", "datastore", "데이터스토어",
                 "암호화", "encryption", "kms", "키", "~key", "~kb", "문서", "사용법", "usage", "cmmdstool",
                 "하는일", "개념", "설명", "의미", "란무엇", "무엇인",
                 # "역할" is also the permission word: "vSAN 역할 기반 권한" is SSO's roles, not CMMDS.
                 "권한", "permission", "rbac", "사용자", "~user", "~users", "계정", "account",
                 "관리자", "~admin", "administrator", "서비스", "service", "어플라이언스", "appliance"),
        refine=_vsan_cmmds_refine,
        summary=_vsan_cmmds_summary,
        order=_as_shaped,
        method="collect_vsan_cmmds",
        accept=cmmds_accepts,
        covers_topics=("vsan",),
        note=("Each vSAN host's CMMDS role as the host reports it (HostVsanSystem.QueryHostStatus, the "
              "API behind `esxcli vsan cluster get`): master, backup or agent. members_seen is how many "
              "of the cluster's vSAN hosts the master's sub-cluster holds. A host vCenter cannot reach "
              "is not asked; its row says so instead of a role. Two masters in one cluster means the "
              "hosts are partitioned."),
    ),
    FleetQuery(
        key="vsan_fault_domains",
        kind_name="HostSystem",
        properties=["name"],
        shape=_vsan_fd_rows,
        required=[["폴트도메인", "faultdomain", "fault도메인", "장애도메인", "=fd", "~ftt",
                   "raid1", "raid5", "raid6", "erasurecoding", "이레이저코딩"]],
        exclude=("컨트롤러", "controller", "펌웨어", "firmware", "드라이버", "driver", "방법", "절차", "어떻게",
                 "howto", "procedure", "nsx", "설정방법", "구성방법", "만드는", "생성", "추가", "변경"),
        refine=_vsan_fd_refine,
        summary=_vsan_fd_summary,
        order=_as_shaped,
        method="collect_vsan_fault_domains",
        covers_topics=("vsan",),
        note=("Each vSAN cluster's fault domains with the hosts in them, from the hosts' "
              "vsanHostConfig (SDK). The policy lines count domains only -- RAID-1 FTT=1 needs 3, "
              "RAID-5 4, RAID-1 FTT=2 5, RAID-6 6, RAID-1 FTT=3 7 -- and say what one lost domain "
              "leaves; without fault domains every host is one. Which policy each VM actually uses "
              "is in the PBM API, which this server does not read."),
    ),
    # 물리 NIC 상태(2026-11-21, GSS 런북 Nic Down · NIC Errors). "vmnic 다운된 것 있어?", "물리 NIC 오류 카운터" 가
    # 아래 업링크 이웃 표(어느 스위치 포트에 꽂혔나)로 답해졌다. 링크·소속 가상 스위치·최근 1시간 오류/드롭 수를 읽는다.
    # host_uplinks 보다 앞에 두고, 상태·오류를 묻는 문장만 받는다(pnic_health.asks) -- 이웃을 묻는 문장은 그대로 간다.
    FleetQuery(
        key="host_pnics",
        kind_name="HostSystem",
        properties=["name"],
        shape=pnic_health.shape,
        required=[["~nic", "~nics", "~pnic", "~pnics", "~vmnic", "업링크", "uplink", "랜카드", "물리닉",
                   "네트워크어댑터", "네트워크카드", "networkadapter", "networkcard"]],
        refine=pnic_health.refine,
        summary=pnic_health.summary,
        order=_as_shaped,
        method="collect_pnic_health",
        # A question or a state word, and what asks for the counts themselves ("esx08 vmnic2 rx errors", "최근 7일 NIC
        # 오류"): with the documents loaded those went to the hardware-vendor article (159, 11-21).
        owns_sentence=lambda request: state_ask_beats_kb(request, pnic_health.knows, pnic_health.asks_values),
        by_name=True,
        # "패킷 드롭" carries the flow topic's word 패킷; a NIC's drop count is read here.
        covers_topics=("netflow",),
        # A sentence that also asks the storage paths is the storage sweep's, as before this sweep existed: this one
        # stands first in the list and answered "스토리지 경로랑 vmnic 상태 보여줘" with the NIC table alone -- "링크 지금은
        # 모두 정상" over a host whose storage path was dead (QA of #785, Q785-1).
        accept=lambda request: pnic_health.asks(request) and not asks_storage_paths(request),
        note=("Each host's physical NICs: link speed (\"down\" when there is no link), the virtual switch that uses "
              "the NIC, and the receive/transmit error and drop counts summed over the host's real-time samples "
              "(about the last hour, not since boot). ❗ marks a NIC a switch uses whose link is down, a half-duplex "
              "link and any error or drop count above zero; a down NIC no switch uses is \"미사용\". CRC errors are not "
              "counted apart from other receive errors in these values. Read via the vSphere SDK "
              "(host network configuration and PerformanceManager)."),
    ),
    # Each host's TLS certificate (ops200 #20, 2026-10-30): "ESXi 호스트 인증서
    # 만료일" went to the vCenter Machine SSL pinned route. Needs a host word so
    # that "vCenter 인증서 만료" keeps its pinned answer.
    FleetQuery(
        key="host_certs",
        kind_name="HostSystem",
        properties=["name"],
        shape=_host_cert_rows,
        required=[["인증서", "certificate", "~cert", "~certs", "~ssl"],
                  ["호스트", "~host", "~hosts", "esx", "esxi"]],
        # "교체"·"갱신" alone are state questions too ("교체 필요한 호스트 인증서"; A's review L3) -- only
        # the how-to words leave this sweep, and they take the replacement questions with them.
        exclude=("vcenter", "v센터", "nsx", "sddc", "방법", "절차", "어떻게", "howto", "procedure"),
        summary=_host_cert_summary,
        method="collect_host_certs",
        by_name=True,
        note=("Each ESXi host's own TLS certificate: subject CN, issuer CN, valid-to date, days left "
              "and vSphere's status word; ❗ marks expired, expiring or under 30 days. "
              "The vCenter Machine SSL certificate is a different object (ask for \"vCenter 인증서\")."),
    ),
    # Storage paths and device states (2026-11-21, GSS runbooks APD / PDL): "스토리지 경로 상태 보여줘" was the datastore
    # list, "esx08 multipath 상태" a VM list, "APD 상태인 장치 있어?" no_match -- the paths were read nowhere. First in
    # the sentence's reading (asks_storage_paths); the word list here only keeps the judgement off other sentences.
    FleetQuery(
        key="host_storage_paths",
        kind_name="HostSystem",
        properties=["name"],
        shape=_storage_path_rows,
        required=[["경로", "~path", "~paths", "멀티패스", "데드패스", "multipath", "~apd", "~pdl",
                   "allpathsdown", "permanentdeviceloss",
                   # A device asked by its state, with no path word (Q774-3).
                   "~lun", "~luns", "스토리지장치", "스토리지디바이스", "저장소장치", "storagedevice", "scsi장치",
                   "scsi디바이스", "scsidevice"]],
        summary=_storage_path_summary,
        refine=storage_path_refine,
        order=_as_shaped,
        method="collect_storage_paths",
        by_name=True,
        accept=asks_storage_paths,
        owns_sentence=storage_paths_own,
        note=("Each host's disk devices with the paths to them counted by state (active, standby, dead), the "
              "device's own state as vSphere reports it (ScsiLun.operationalState) and the VMFS datastore it "
              "backs. ❗ marks a device with a dead path or a state other than ok. \"lostCommunication\" and "
              "\"timeout\" are the all-paths-down (APD) states; a permanent device loss (PDL) is not in this "
              "property -- it is told by the SCSI sense in the host's log. Read via the vSphere SDK."),
    ),
    # 업링크 이웃. 호스트 vmnic 마다 LLDP/CDP 로 받은 스위치 이름·포트·모델·
    # OS 버전. Arista 는 LLDP 시스템 설명에 플랫폼과 EOS 버전을 싣는다.
    FleetQuery(
        key="host_uplinks",
        kind_name="HostSystem",
        properties=["name"],
        shape=_uplink_rows,
        required=[["업링크", "uplink", "~vmnic", "물리nic", "물리닉", "~pnic",
                   "스위치포트", "lldp", "cdp", "상단스위치", "top-of-rack", "~tor",
                   "어느스위치", "스위치에", "스위치와", "스위치모델", "~eos"]],
        refine=uplinks.in_order,
        summary=_uplink_summary,
        method="collect_network_hints",
        by_name=True,
        # With `name` a host ("T0 업링크 상태" asked of esx10), the host's own uplinks are the answer (#1170).
        covers_topics=("nsx_uplinks",),
        note=("Each host's physical NICs with the upstream switch they are "
              "cabled to, as the switch announces it over LLDP (or CDP): switch "
              "name, port, platform model and OS version. Empty switch columns "
              "mean the switch does not send LLDP/CDP on that port. Read via the "
              "vSphere SDK (QueryNetworkHint)."),
    ),
    # 호스트 하드웨어. "GPU 가 꽂힌 호스트와 모델" 이 VM 별 vGPU 표로 답해졌고,
    # 제조사·모델·시리얼·BIOS 는 아예 경로가 없었다(2026-10-16). 장애 때
    # 물리 서버 KB(Lenovo)를 찾는 첫 질문이 이것이라 가장 앞에 둔다.
    FleetQuery(
        key="host_hardware",
        kind_name="HostSystem",
        properties=HOST_HARDWARE_PROPS,
        shape=_hardware_rows,
        method="collect_host_hardware",
        required=[["host", "호스트", "esxi", "서버", "물리", "gpu"],
                  ["하드웨어", "hardware", "모델", "model", "제조사", "vendor",
                   "드라이버", "driver", "vib", "소프트웨어릴리스", "softwarerelease",
                   "소프트웨어버전", "softwareversion", "vgpu버전", "vgpuversion",
                   "시리얼", "serial", "bios", "바이오스", "펌웨어", "firmware",
                   "스펙", "사양", "꽂힌", "꽂혀", "장착", "달린", "탑재",
                   "cpu모델", "프로세서", "processor", "메모리용량", "물리메모리",
                   "gpu모델", "그래픽카드"]],
        refine=_hardware_refine,
        summary=_hardware_summary,
        covers_topics=("gpu",),
        by_name=True,
        # "하드웨어 버전이 낮은 VM들이 어느 호스트에 있어?" is the VM
        # hardware-version sweep, not the physical server.
        exclude=("하드웨어버전", "hardwareversion", "vmx", "=vm", "가상머신",
                 "게스트", "guest", "스냅샷", "tools", "프로파일", "profile"),
        note=("Vendor, model, serial, BIOS, CPU, memory, the NVIDIA GPUs (from "
              "the PCI device list) and the NVIDIA host driver VIB version "
              "(with its vGPU software branch) of every ESXi host, read via "
              "the vSphere SDK."),
    ),
    # vGPU 프로파일. REST 에는 없고 SDK 의 장치 목록에만 있다. "GPU 호스트별
    # vGPU 프로파일 할당 현황" 이 호스트 목록으로 답해졌다(2026-10-08).
    # 사용률을 묻는 문장("GPU 사용률")은 로드맵의 performance 가 먼저 잡아
    # VCF Operations 로 보낸다; 이 조회는 gpu 주제만 덮는다.
    FleetQuery(
        key="vm_vgpu",
        kind_name="VirtualMachine",
        properties=["name", "config.hardware.device", "runtime.host",
                    "runtime.powerState"],
        join_kind_name="HostSystem",
        join_properties=["name", "parent", "config.sharedPassthruGpuTypes"],
        shape=_vgpu_rows,
        required=[["gpu", "그래픽"]],
        exclude=("꽂힌", "꽂혀", "장착", "탑재", "하드웨어", "시리얼", "bios", "제조사",
                 "드라이버", "driver", "vib", "소프트웨어", "software"),
        summary=_vgpu_summary,
        by_name=True,
        covers_topics=("gpu",),
        absent_means_none=True,
        absent_note=("This VM has no vGPU or passthrough GPU device. The list "
                     "only contains VMs that hold one, so an empty result is "
                     "the answer, not a failed lookup."),
        note=("Which vGPU profile (or whole passthrough GPU) each VM holds, "
              "with the host it runs on. A \"(할당 없음)\" row is a GPU host with no "
              "VM assigned. Read via the vSphere SDK; the REST API has no "
              "vGPU field. GPU utilisation is not here: that is VCF "
              "Operations."),
    ),
    FleetQuery(
        key="vm_tools",
        kind_name="VirtualMachine",
        properties=_TOOLS_PROPS,
        join_kind_name="HostSystem",
        join_properties=["name"],
        shape=_tools_rows,
        required=[["tools", "툴즈", "툴"]],
        refine=_tools_refine,
        summary=_tools_summary,
        order=_tools_order,
        note=("VMware Tools status for every VM, read in one call via the "
              "vSphere SDK. `guest_OS` is the guest OS configured in vCenter, "
              "which is readable whether or not Tools is installed. "
              "`version_status` is vSphere's own verdict (최신 / 업그레이드 필요 / 미설치 / "
              "게스트 관리 = open-vm-tools kept by the guest). `version` is the dotted release "
              "(12.2.0); the API returns only the integer (12352) and the UI and VMSAs talk in the "
              "dotted form. Which Tools build is the "
              "latest, and which VMSA it answers, is said only from a loaded KB or release "
              "note -- never from memory."),
    ),
    FleetQuery(
        key="vm_snapshots",
        kind_name="VirtualMachine",
        properties=["name", "snapshot", "runtime.powerState", "runtime.consolidationNeeded",
                    "config.version", "config.template"],      # for the VMs without one: read at all, and no template
        shape=_flatten_snapshots,
        required=[["snapshot", "스냅샷", "스냅샵", "스냅"]],
        refine=_snapshot_refine,
        summary=_snapshot_summary,
        by_name=True,
        absent_means_none=True,
        absent_note=("This VM has no snapshots. The list only contains VMs that "
                     "have at least one, so an empty result is the answer, not "
                     "a failed lookup."),
        note="Snapshots across all VMs. The vCenter REST API does not expose these.",
    ),
    # ESXi and vCenter builds (sweep D, 2026-11-02; was host_version). The vCenter
    # row comes from content.about through collect_host_builds; the property
    # list stays for _hosts_with_vm_counts, which sweeps the hosts itself.
    # "vcenter빌드" lets "vCenter 빌드 번호" in without a host word; "vCenter
    # 어플라이언스 버전" (no build word) keeps its no_match of the baseline.
    # "<클러스터> 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘" 를 답하는 곳이 없었다. clusters 전수 조회가
    # 가져가 클러스터 요약 한 줄로 답했고, 그것을 막자 "포함" 때문에 VM 이름 검색으로 새서 VM 109대 중 15대
    # 목록이 나갔다(159, 2026-11-03, #220). 호스트 상세 표는 host_builds 의 것과 같은 것(이름·제품·버전·
    # 빌드·연결 상태·클러스터)이므로 같은 속성·같은 shape 를 쓰고, 문장이 부른 클러스터로 좁힌다.
    # 클러스터 낱말을 함께 요구하므로 "호스트 목록 보여줘" 는 전처럼 REST 호스트 목록이 답한다.
    # A cluster's hosts had no route: `clusters` took it, and blocking that sent it to the VM name
    # search. Same properties and shape as host_builds, narrowed to the cluster the sentence names;
    # a cluster word is required so a bare "호스트 목록" keeps the REST list (#220).
    FleetQuery(
        key="cluster_hosts",
        kind_name="HostSystem",
        properties=HOST_BUILD_PROPS,
        shape=_host_rows,
        required=[["호스트", "host", "esxi"],
                  ["클러스터", "cluster"]],
        exclude=("vm", "가상머신", "머신", "데이터스토어", "datastore", "vsan", "폴트", "fault",
                 "용량", "사용률", "사용량", "추이", "알람", "알림", "nsx", "엣지", "edge",
                 "구성도", "토폴로지", "관계", "방법", "절차", "어떻게", "유지보수", "인증서", "라이선스",
                 "스위치", "포트그룹", "리소스풀", "supervisor", "vks", "쿠버", "k8s",
                 # 클러스터 자신을 묻는 문장은 clusters 의 것이다 / the cluster itself stays with `clusters`
                 "클러스터목록", "클러스터정보", "클러스터현황", "클러스터상태", "클러스터요약", "호스트수"),
        refine=_host_build_refine,
        summary=_host_build_summary,
        order=_host_build_order,
        method="collect_host_builds",
        # host_builds 와 같은 이유로 by_name: vCenter REST 의 호스트 목록에는 버전·빌드가 없다.
        # 이것이 없으면 "esx11 ESXi 버전과 클러스터 확인해줘" 가 (호스트 낱말 + 클러스터 낱말로)
        # 이 조회에 걸린 뒤 이름 때문에 조회가 버려지고, REST 가 연결·전원만 담긴 표로 답했다 --
        # 물어본 버전이 응답에 아예 없다(QA V3 on #220, 2026-11-03).
        # Same reason as host_builds: REST's host list carries no version or build.
        by_name=True,
        note=("The ESXi hosts of the cluster the sentence names, with product, version, build, "
              "connection state and cluster. Narrowed by `_host_build_refine`; when no host carries "
              "that cluster name the whole table is given rather than an empty one."),
    ),
    FleetQuery(
        key="host_builds",
        kind_name="HostSystem",
        properties=HOST_BUILD_PROPS,
        shape=_host_rows,
        # "vCenter 어플라이언스 버전 알려줘" / "vCenter 버전이 뭐야?" / "VCSA 버전" used to fall through to
        # get_api_vcenter_vm_vm and answer "이 항목은 대상 하나 단위로 조회합니다. 이름을 함께 말해 주세요
        # (예: bvx-dev 디스크 목록 보여줘)" -- a request for a VM name from someone who asked the
        # vCenter's version (admin QA, 2026-11-02). "vCenter 빌드 번호" already worked.
        # Not a bare 어플라이언스 / appliance: "vSphere Replication·SDDC Manager·Cloud Proxy 어플라이언스 버전"
        # are other products' versions and would be answered with the ESXi builds table (review of #202).
        required=[["host", "호스트", "esxi", "vcenter빌드", "v센터빌드", "vcenterbuild", "현재버전정리", "현재버전",
                   "vcenter버전", "v센터버전", "vcenterversion", "vcsa", "vcenter어플라이언스", "vcenterappliance"],
                  ["version", "버전", "build", "빌드"]],
        # "ESXi 최신 버전이 뭐야", "최신 버전(8.0 U3j) 업그레이드 검토" get the builds of now with
        # "latest is the KB's" in the first line (QA F3: excluded, they fell to the REST host
        # list and the cleanup review). The how-to words alone leave.
        # A VM's own version question keeps its route: the words above would otherwise take
        # "VM 하드웨어 버전" and "<vm> 의 게스트 OS 버전" with them.
        exclude=("업그레이드방법", "업그레이드절차", "어떻게", "방법", "절차",
                 "하드웨어버전", "hardwareversion", "tools", "vmx", "펌웨어", "firmware", "드라이버", "driver", "nsx",
                 "게스트os", "guestos", "가상머신버전", "vm버전",
                 # A compatibility / support question about vCenter versions is the documents' (KB 452319),
                 # not this environment's builds table (review of #202; KB loaded).
                 "호환", "compat", "매트릭스", "matrix", "지원"),
        refine=_host_build_refine,
        summary=_host_build_summary,
        order=_host_build_order,
        method="collect_host_builds",
        by_name=True,
        note=("ESXi version and build of every host (the REST host list carries neither), the cluster "
              "each is in, and vCenter's own product line from the SDK's ServiceInstance.about. "
              "These are the values now. Whether they are the latest, and which VMSA they answer, is "
              "said only when a loaded KB or release note states it -- otherwise only the current "
              "values are given."),
    ),
    # Login failures and lockouts from vCenter's event store (sweep F, 2026-11-02):
    # "bxadm@sample.local 로그인 실패 이력", "계정 잠김 이벤트". The roadmap's
    # events/trend topics ("로그" inside "로그인", "이력") are covered here, and
    # the KB's "실패"/"잠김" words give way in kb.wants_kb for this shape of
    # sentence. Session timeouts and vAPI settings are not changed here.
    FleetQuery(
        key="login_failures",
        kind_name="Event",
        properties=[],
        shape=_login_rows,
        required=[["로그인", "login", "logon", "인증", "auth", "계정", "account", "잠김", "잠금", "lockout", "locked"],
                  ["실패", "fail", "잠김", "잠금", "잠겼", "lock", "거부", "denied", "이벤트", "event", "이력",
                   "기록", "history", "시도", "attempt"]],
        # "파일 잠김 오류 해결", "비밀번호 만료 이력" are the manuals' and Operations'. The customer's
        # own sentence carries "타임아웃/연결 지연 에러" beside the account (QA F7): those words
        # do not leave, the first line says what of them the events cannot show.
        exclude=("방법", "절차", "어떻게", "howto", "procedure", "해제", "풀어", "원인", "왜", "해결", "조치",
                 "파일", "file", "vmdk", "nsx", "ops", "인증서", "certificate",
                 "비밀번호", "password", "패스워드", "암호", "만료", "라이선스", "license"),
        refine=_login_refine,
        summary=_login_summary,
        order=_as_shaped,
        method="collect_login_events",
        method_takes_request=True,
        # "연결 지연" is the performance topic's word; with an account's failures in the
        # sentence the events answer and the first line says the rest is the KB's (QA F7).
        covers_topics=("events", "trend", "credentials", "performance"),
        note=("vCenter's own events for sessions and lockouts over the asked window (24 hours unless the "
              "sentence says otherwise, at most 7 days or the calendar week it names), read with EventManager.QueryEvents filtered to "
              + ", ".join(LOGIN_EVENT_IDS)
              + ". Time is the user's zone; `ip` is the client address the event carries. "
              "An event kind this vCenter writes under another id is not in the table. Nothing in the "
              "window means none were recorded in it (or the event database no longer keeps it); "
              "no setting is changed here."),
    ),
    FleetQuery(
        key="vm_guest",
        kind_name="VirtualMachine",
        properties=["name", "guest.guestFullName", "guest.hostName",
                    "guest.ipAddress", "runtime.powerState"],
        shape=_guest_rows,
        refine=_guest_refine,
        required=[["게스트", "guest", "ip", "아이피", "호스트네임", "hostname"]],
        note="Guest OS, hostname and IP for every VM.",
    ),
    FleetQuery(
        key="vm_guest_os",
        kind_name="VirtualMachine",
        properties=["name", "guest.guestFullName", "config.guestFullName", "runtime.powerState", "config.template",
                    "config.hardware.numCPU", "config.hardware.memoryMB", "summary.storage.committed"],
        shape=vm_counts.shape,
        refine=vm_counts.refine,
        # Never by its words: ToolService._counted_or_confirmed reads the sentence (vm_counts.asked) and runs it.
        required=[["게스트", "guest"]],
        accept=lambda request: False,
        note="guest_os: what VMware Tools reports, else the VM's own setting (설정값).",
    ),
    FleetQuery(
        key="vm_in_place",
        kind_name="VirtualMachine",
        properties=list(vm_scope.PROPERTIES),
        shape=vm_counts.shape,
        # Never by its words: ToolService._vms_in_place reads the sentence (vm_scope.asked) and runs it.
        required=[["vm"]],
        accept=lambda request: False,
        note="The VMs of one cluster, host, datastore, resource pool, folder or datacenter.",
    ),
    FleetQuery(
        key="vm_cleanup_review",
        kind_name="VirtualMachine",
        properties=["name", "runtime.powerState", "summary.storage.committed",
                    "snapshot", "config.createDate", "config.guestFullName"],
        shape=_cleanup_rows,
        refine=_cleanup_refine,
        summary=_cleanup_summary,
        # 방아쇠는 "검토" 쪽 말이지 "삭제" 라는 동사가 아니다. 삭제와 delete 를
        # 넣었더니 "bvx-testvm01 삭제해줘" 까지 이 조회로 왔다. 그것은 변경
        # 요청이고, 읽기 전용이라 거절한다고 답해야 하는 문장이다. 정리 대상을
        # 검토하는 질문과 지금 지우라는 명령은 다른 것이다.
        # "정리" 를 그대로 넣었더니 "표로 정리해줘" 가 걸렸다. 데모에서 제일
        # 많이 쓰는 문장이다. 한국어에서 정리는 치운다는 뜻과 보기 좋게
        # 늘어놓는다는 뜻을 겸한다. 치운다는 쪽 어미만 받는다.
        required=[["정리할", "정리대상", "정리후보", "지울", "검토", "회수",
                   "불필요", "안쓰는", "안쓰",
                   "cleanup", "clean", "review", "reclaim", "unused"],
                  ["vm", "가상머신", "머신", "장비"]],
        covers_topics=("performance",),
        note=("Everything needed to review VMs for cleanup, in one pass: power "
              "state, space actually used, snapshot count and age, and when "
              "each VM was created. This server does not decide and cannot "
              "delete anything -- it is read-only. Show the rows and let the "
              "user decide."),
    ),
    FleetQuery(
        key="host_state",
        kind_name="HostSystem",
        properties=["name", "runtime.powerState", "runtime.connectionState",
                    "runtime.inMaintenanceMode"],
        shape=_host_state_rows,
        refine=_host_state_refine,
        summary=_host_state_summary,
        required=[["호스트", "host", "esxi"],
                  ["대기", "standby", "유지보수", "점검", "maintenance",
                   "전원상태", "powerstate"]],
        note=("Host power state and maintenance mode. The REST host list can "
              "filter on connection state only, so standby and maintenance "
              "mode are not reachable there."),
    ),
    FleetQuery(
        key="vm_placement",
        kind_name="VirtualMachine",
        properties=["name", "runtime.host", "runtime.powerState"],
        join_kind_name="HostSystem",
        join_properties=["name", "parent"],
        shape=_placement_rows,
        required=[["vm", "가상머신", "머신", "장비"],
                  ["호스트", "host", "esxi", "올라", "배치", "어느서버"]],
        summary=_placement_summary,
        by_name=True,
        note=("Which ESXi host each VM is running on. The REST VM list does not "
              "carry this."),
    ),
    FleetQuery(
        key="vm_datastore",
        kind_name="VirtualMachine",
        properties=["name", "datastore", "runtime.powerState",
                    "summary.storage.committed",
                    "summary.storage.uncommitted"],
        join_kind_name="Datastore",
        join_properties=["name"],
        shape=_vm_datastore_rows,
        refine=_vm_datastore_refine,
        summary=_vm_datastore_summary,
        # 여기서 이름은 VM 이름 열이다. 사용자가 대는 이름은 데이터스토어라
        # by_name 으로 거르면 엉뚱하게 not_found 가 난다. 데이터스토어 이름은
        # refine 이 문장에서 찾아 쓴다.
        required=[["데이터스토어", "datastore", "datastores", "스토리지",
                   "storage"],
                  ["vm", "가상머신", "머신", "장비"]],
        note=("Which datastores each VM sits on, with the space provisioned "
              "to it. vCenter 9.1's REST VM list has no datastores filter, so "
              "this is the only way to ask."),
    ),
    FleetQuery(
        key="vm_storage",
        kind_name="VirtualMachine",
        properties=["name", "summary.storage.committed",
                    "summary.storage.uncommitted", "runtime.powerState"],
        shape=_storage_rows,
        # "용량" 을 그대로 넣었더니 "사용량" 이 자기 자신을 만족시켰다. 그래서
        # "각 호스트의 CPU 와 메모리 사용량" 이 VM 디스크 조회로 갔고, 서버가
        # 호스트 질문에 VM 스토리지 표를 답인 척 내밀었다. 로드맵 게이트를
        # 넘어서는 질의라 더 나빴다. 디스크를 명시적으로 부르고, 대상이 VM 일
        # 때만 받는다. 호스트의 CPU 와 메모리 사용률은 VCF Operations 몫이다.
        required=[["디스크", "스토리지", "storage", "disk", "vmdk", "용량", "공간", "capacity", "space"],
                  ["실사용", "사용량", "실제", "used", "consumed", "commit"],
                  ["vm", "가상머신", "머신", "장비"]],
        summary=_storage_summary,
        by_name=True,
        covers_topics=("performance",),
        note=("Space each VM actually occupies, not what was allocated. With "
              "thin provisioning the two differ widely."),
    ),
    # VM uptime and last power-on (admin, 159 2026-11-19): "VM 업타임 보여줘", "sc-fill01 언제 켜졌어?",
    # "최근 재부팅된 VM". Before vm_created: "새로 켜진 VM" carries its "새로". A host's uptime ("esx08 업타임")
    # is not a VM's, and an event history ("파워온 이벤트 이력") is the event log's -- bootTime is only the
    # most recent power-on.
    FleetQuery(
        key="vm_uptime",
        kind_name="VirtualMachine",
        properties=["name", "runtime.powerState", "runtime.bootTime", "summary.quickStats.uptimeSeconds",
                    "runtime.host", "guest.toolsRunningStatus"],
        join_kind_name="HostSystem",
        join_properties=["name"],
        shape=_uptime_rows,
        refine=_uptime_refine,
        summary=_uptime_summary,
        order=_as_shaped,
        by_name=True,
        # Words that ask WHEN or HOW LONG, never a bare state: "전원 켜진 VM 하드웨어 버전", "재부팅된 VM 네트워크"
        # are filters for other sweeps and went to this table (review R1-H1), so "전원켜진"/"재부팅된"/"파워온"
        # alone are not here -- "재부팅된 VM" and "최근 재부팅" are. Not "켜진 VM"/"켜졌어?" (the power state)
        # nor "부팅 시간" (how long a boot takes). English "uptime" only next to a VM word: the routing
        # baseline's bare "uptime" and "appliance system uptime" are not a VM's question.
        required=[["업타임", "vmuptime", "vmsuptime", "uptimeofvm", "uptimeofall", "가상머신uptime", "shortestuptime",
                   "longestuptime", "가동시간", "가동기간", "기동시간", "구동시간", "켜진시간", "켜진시각", "켜진시점",
                   "켜진지", "켜진날", "켜진날짜", "켠시각", "켠시간", "켠시점", "부팅시각", "부팅시점", "vmboottime",
                   "~boottime", "lastpoweron", "poweron시", "poweredon시", "poweron된시", "poweron된지", "poweron한시",
                   "언제poweron",
                   "최근켜진", "최근에켜진", "방금켜진", "막켜진", "켜진순", "최근부팅", "최근에부팅", "최근재부팅",
                   "최근리부트", "최근리부팅", "최근재시작", "최근재기동",
                   "재부팅된vm", "재부팅된가상머신", "재부팅한vm", "리부팅된vm", "리부트된vm", "재기동된vm",
                   "재기동된가상머신", "언제켜", "언제부팅", "언제재부팅", "언제기동", "기동됐", "기동된시각",
                   "얼마나켜", "오래켜", "켜져있었",
                   # When/how long with a state word is still an uptime question (review R2-N2) -- a restart only
                   # with a VM word before it: alone, "ks-mgmt-cl01 재부팅된 시점"·"어젯밤 재부팅된 거 있어?" are
                   # host or cluster questions for Logs (review R3-1).
                   "vm재부팅된", "vm들중재부팅", "vm중재부팅", "가상머신재부팅된", "가상머신중재부팅",
                   "파워온시점", "파워온시각", "파워온시간", "파워온된시", "며칠째켜", "몇일째켜", "부팅된지",
                   "부팅된시각"]],
        # Logs' and Operations' questions stay (R1-M1): a cause ("재부팅된 원인"), a service ("vpxd 재시작"),
        # an HA restart (an event, VmRestartedByHAEvent -- bootTime cannot tell it from a manual power-on, R1-M2),
        # another sweep's subject (hardware version, network, resource pool, name search, creation date),
        # a boot that takes long, a chart, an action.
        exclude=("호스트", "~host", "~hosts", "esx", "vcenter", "nsx", "엣지", "edge", "sddc", "매니저", "manager",
                 "supervisor", "어플라이언스", "appliance", "방법", "절차", "어떻게", "howto", "procedure",
                 "이력", "history", "이벤트", "event", "로그", "~log", "~logs", "알림", "알람", "~alert", "~alarm",
                 "스냅샷", "snapshot", "데이터스토어", "datastore", "cpu", "메모리", "memory", "사용률", "추이",
                 "원인", "이유", "왜", "서비스", "service", "vpxd", "hostd", "~ha", "하드웨어", "hardware", "네트워크",
                 "~network", "리소스풀", "resourcepool", "이름에", "생성", "만든", "created", "느려", "느림", "에러",
                 # An action only as its verb: "조회해줘"·"확인해줘" are the commonest way to ask (review R2-N1).
                 "~error", "오래걸", "최적화", "그래프", "차트", "chart", "켜줘", "켜야", "파워온해줘", "재부팅해줘",
                 "재시작해줘", "꺼줘", "클러스터", "cluster", "vsan", "domain", "노드", "~node",
                 # An Operations metric (A on #741). Not "서버"/"server"/"db"/"ops"/"vcf": they are in VM names
                 # ("db01", "web-server01", "vcf-ops01") and beside the VM word ("DB VM 업타임") -- A's re-review on #741.
                 # A server that is no VM, asked of Operations or Logs, stays there by the gateway's _VM_UPTIME_OWN.
                 "지표", "metric", "operations"),
        note=("Each VM's last power-on (runtime.bootTime, vCenter's own record) and how long it has been on, "
              "and the guest OS's uptime (quickStats.uptimeSeconds, via VMware Tools). guest_restarted marks a "
              "guest that started again while the VM stayed powered on -- a reboot inside the guest or a reset; "
              "it is judged only while Tools runs. Only the most recent power-on is known here: earlier "
              "power-ons and HA restarts are in vCenter's events, which this answer does not read. A powered-on "
              "VM whose time was not read says 읽지 못함 -- not a time."),
    ),
    FleetQuery(
        key="vm_templates",
        kind_name="VirtualMachine",
        properties=["name", "config.template", "config.guestFullName", "config.createDate"],
        shape=_template_rows,
        required=[["템플릿", "template"]],
        # The whole sentence: a template of a content library, an alert or a pod is another thing.
        accept=vm_conditions.asks_for_templates,
        note="The VM templates of this vCenter: a sweep of the VMs has them, and the REST list of VMs leaves them out.",
    ),
    FleetQuery(
        key="vm_created",
        kind_name="VirtualMachine",
        properties=["name", "config.createDate", "runtime.powerState"],
        shape=_created_rows,
        refine=_created_refine,
        required=[["생성", "만들어", "만든", "created", "새로", "최신vm",
                   "최신가상머신", "최신순", "newest", "latestvm"],
                  # "bvx-testvm00 생성일", "<VM> 언제 만들어졌어?" name the VM instead of saying "VM"
                  # (200-question run, 2026-10-29): the date words alone are a VM's question.
                  ["vm", "가상머신", "머신", "장비", "생성일", "만들어졌", "생성날짜", "생성시각"]],
        exclude=("데이터스토어", "datastore", "스냅샷", "snapshot"),
        note="When each VM was created, newest first. The REST API does not expose this.",
    ),
    FleetQuery(
        key="vm_hardware_version",
        kind_name="VirtualMachine",
        properties=["name", "config.version", "config.guestFullName",
                    "runtime.powerState"],
        shape=_hwversion_rows,
        refine=_hwversion_refine,
        required=[["하드웨어버전", "하드웨어", "hardwareversion", "vmx",
                   "가상하드웨어", "compatibility"]],
        note=("Virtual hardware version of every VM. Older versions cannot use "
              "newer vSphere features."),
    ),
    FleetQuery(
        key="vm_name_search",
        kind_name="VirtualMachine",
        properties=["name", "runtime.powerState"],
        shape=_vm_name_rows,
        # "포함" 하나로는 너무 넓다. "ks-mgmt-cl01 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘" 가
        # 이 조회에 걸려 VM 109대 중 15대 목록으로 답했다(159, 2026-11-03, #220). 이름 부분 검색은
        # VM 을 말한 문장의 것이고, 호스트를 말한 문장의 것이 아니다.
        # "포함" alone is too wide: a cluster's HOST question landed here as a VM name search (#220).
        # "서버"·"이름" 이 없으면 "이름에 test 들어간 서버 보여줘", "test 들어간 이름 보여줘" 가
        # no_match 가 된다(QA V5, 2026-11-03). 아래 exclude 가 호스트 문장을 막으므로 "서버" 를
        # 넣어도 물리 호스트 질문을 가져가지 않는다.
        # Without "서버"/"이름" two plain phrasings fell to no_match; the exclude below keeps host
        # sentences out, so "서버" is safe here.
        required=[["들어간", "들어가", "포함", "contains", "containing"],
                  ["vm", "가상머신", "머신", "장비", "서버", "이름"]],
        exclude=("호스트", "host", "esxi"),
        refine=_name_refine,
        note="Substring search over VM names. The REST filter only matches exactly.",
    ),
    FleetQuery(
        key="vm_resource_pool",
        kind_name="VirtualMachine",
        properties=["name", "resourcePool", "runtime.powerState"],
        join_kind_name="ResourcePool",
        join_properties=["name"],
        shape=_resource_pool_rows,
        refine=_resource_pool_refine,
        summary=_resource_pool_summary,
        required=[["리소스풀", "resourcepool", "resourcepools", "풀", "pool"],
                  ["vm", "가상머신", "머신", "장비"]],
        note=("Which resource pool each VM belongs to. The REST filter takes "
              "identifiers only, so asking this over REST costs one call per "
              "pool."),
    ),
    FleetQuery(
        key="vm_network",
        kind_name="VirtualMachine",
        properties=["name", "network", "runtime.powerState",
                    "config.hardware.numCPU", "config.hardware.memoryMB"],
        join_kind_name="Network",
        join_properties=["name"],
        shape=_vm_network_rows,
        refine=_vm_network_refine,
        summary=_vm_network_summary,
        required=[["포트그룹", "portgroup", "portgroups", "네트워크", "network"],
                  ["vm", "가상머신", "머신", "장비"]],
        note=("Which port groups each VM is attached to, with each VM's vCPU "
              "and memory, from one sweep. Ask per VM over REST and it costs "
              "one call each."),
    ),
    # 분산 스위치. REST 에는 스위치 자체를 나열하는 엔드포인트가 없어서
    # "분산 스위치 정보 보여줘" 가 no_match 였다(2026-10-06).
    FleetQuery(
        key="dvs_list",
        kind_name="DistributedVirtualSwitch",
        properties=["name", "summary.productInfo", "summary.numHosts",
                    "summary.numPorts", "summary.portgroupName",
                    "summary.uuid", "config"],
        shape=_dvs_rows,
        refine=_by_named_row,
        required=[["분산스위치", "분산가상스위치", "분산가상네트워크스위치",
                   "distributedswitch", "distributedvirtualswitch",
                   "dvswitch", "=dvs", "=vds"]],
        note=("Distributed virtual switches with version, member hosts, port "
              "groups, ports and MTU. The vCenter REST API has no switch "
              "endpoint, so this comes from the vSphere SDK."),
    ),
    FleetQuery(
        key="dvportgroup_list",
        kind_name="DistributedVirtualPortgroup",
        properties=["name", "config.distributedVirtualSwitch", "config.numPorts",
                    "config.type", "config.defaultPortConfig", "config.uplink",
                    "vm"],
        join_kind_name="DistributedVirtualSwitch",
        join_properties=["name"],
        shape=_dvpg_rows,
        refine=_dvpg_refine,
        required=[["분산포트그룹", "분산포트", "dvportgroup", "dvportgroups",
                   "distributedportgroup", "distributedportgroups", "=dvpg",
                   "분산스위치포트그룹", "distributedswitchportgroup"]],
        note=("Distributed port groups with their switch, VLAN, port count, "
              "binding type and attached VM count. The REST network list "
              "carries only name and type. Uplink port groups are left out "
              "unless asked for."),
    ),
]


def match_fleet_queries(request: str) -> List["FleetQuery"]:
    """문장이 가리키는 전수 조회 전부. 정의 순서대로.

    한 문장이 둘을 부르는 일이 흔하다. "하드웨어 버전 11인 VM 들의 Tools
    상태" 는 버전 조회와 Tools 조회 둘 다다. 하나만 돌려주면 모델이 나머지
    반쪽을 얻으러 한 번 더 부르고, 그 두 번째 호출에서 출력이 잘려 턴이
    죽는 것을 실환경에서 반복해서 봤다.

    Args:
        request: The user's sentence. It is lowercased and stripped of
            everything but letters, digits and Hangul, then a query
            matches when every one of its `required` groups has at
            least one entry present in that text.

    Returns:
        The matching FleetQuery objects in FLEET_QUERIES order; empty
        when the request is empty or nothing matches.
    """
    if not request:
        return []
    # "폴트 도메인 구성 어떻게 돼 있어?" asks for the table, but 어떻게 is in these routes' exclude lists as a how-to
    # word: the state phrase is read as its noun alone (kb.without_state_ask, #204 item 1).
    from .kb import without_state_ask
    lowered = without_state_ask(request.lower())
    text = re.sub(r"[^a-z0-9가-힣]+", "", lowered)

    def present(word: str) -> bool:
        # "=vds": a whole word in the sentence as written. "vds" as a
        # substring matched the port group name "VDS-ESX09-PG" and sent
        # "VDS-ESX09-PG 를 사용하는 VM 목록" to the switch list (2026-10-06).
        if word.startswith("="):
            return re.search(rf"(?<![a-z0-9]){re.escape(word[1:])}(?![a-z0-9-])",
                             lowered) is not None
        if word.startswith("~"):
            # A whole word that may carry a trailing number: "~vmnic" is
            # vmnic0 and vmnic1 but not "vm nics"; "~tor" is the switch,
            # not the middle of "datastores" (2026-10-16).
            return re.search(rf"(?<![a-z0-9]){re.escape(word[1:])}(?![a-z-])",
                             lowered) is not None
        return word in text

    return [q for q in FLEET_QUERIES
            if all(any(present(word) for word in group) for group in q.required)
            and not any(present(word) for word in q.exclude)
            and (q.accept is None or q.accept(request))]


def match_fleet_query(request: str) -> Optional[FleetQuery]:
    """문장이 전수 속성 질의를 가리키면 그 정의를 돌려준다.

    Args:
        request: The user's sentence, matched as in
            `match_fleet_queries`.

    Returns:
        The first matching FleetQuery, or None when nothing matches.
    """
    found = match_fleet_queries(request)
    return found[0] if found else None
