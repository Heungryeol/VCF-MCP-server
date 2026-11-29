"""vCenter vSAN Management API: the maintenance-mode pre-check.

pyVmomi 8.0.3 carries the vSAN bindings and vsanapiutils, so the vSAN managed
objects come from the same vCenter session (endpoint /vsanHealth). pyVmomi is
synchronous; every call here runs in a worker thread.

What the pre-check gives (vim.vsan.ResourceCheckResult): data to move, data to
resync, objects that would become inaccessible or non-compliant, and per fault
domain / host the capacity before and after. It gives no duration -- neither
does the vCenter screen -- so the service never invents one.
"""
from __future__ import annotations

import asyncio
import logging
import re
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..vc_client import scrub_text

log = logging.getLogger("vcenter_mcp.vsan")

try:                                        # only on servers that installed pyvmomi
    from pyVim.connect import Disconnect, SmartConnect
    from pyVmomi import vim
    import vsanapiutils
    AVAILABLE = True
except Exception:                           # noqa: BLE001 - the module must still import
    SmartConnect = Disconnect = vim = vsanapiutils = None   # type: ignore
    AVAILABLE = False

# vSAN's names for the three maintenance-mode data actions.
MODES = ("ensureObjectAccessibility", "evacuateAllData", "noAction")


class VsanError(RuntimeError):
    """A vSAN call failed; the message is safe to show (no credentials)."""


def _short(name: str) -> str:
    return str(name or "").lower().split(".")[0]


def _node_uuid(host) -> str:
    # The vSAN node UUID: the pre-check's entity and what a stored check's
    # hostUuid is compared with. Raises when the host has no vSAN config.
    return host.configManager.vsanSystem.config.clusterInfo.nodeUuid


def _object_action(details) -> Optional[str]:
    """The data action (MODES) of a ResourceCheckTaskDetails, None when vSAN does not say."""
    return getattr(getattr(getattr(details, "maintenanceSpec", None), "vsanMode", None), "objectAction", None)


def _cluster_row(c) -> Dict[str, Any]:
    vsan = getattr(getattr(c, "configurationEx", None), "vsanConfigInfo", None)
    return {"cluster": c.name, "vsan": bool(getattr(vsan, "enabled", False)),
            "hosts": sorted(h.name for h in c.host)}


class VsanVc:
    def __init__(self, config):
        self.config = config
        self._si = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ session
    def _context(self):
        if not self.config.vc_verify_ssl:
            return ssl._create_unverified_context()
        if self.config.vc_ca_bundle:
            return ssl.create_default_context(cafile=self.config.vc_ca_bundle)
        return ssl.create_default_context()

    def _connect_blocking(self):
        if not AVAILABLE:
            raise VsanError("pyvmomi>=8.0.3 is not installed on this server")
        # Without a timeout a vCenter that stops answering held the worker
        # thread and the tool call forever, past VSAN_PRECHECK_WAIT (review
        # 2026-10-15). VSAN_TIMEOUT (default 5 min) is the limit.
        return SmartConnect(host=self.config.vc_host, user=self.config.vc_user,
                            pwd=self.config.vc_password, sslContext=self._context(),
                            httpConnectionTimeout=int(self.config.timeout))

    async def _session(self):
        async with self._lock:
            if self._si is not None:
                try:
                    await asyncio.to_thread(self._si.CurrentTime)
                    return self._si
                except Exception:           # noqa: BLE001 - expired session: reconnect
                    self._si = None
            self._si = await asyncio.to_thread(self._connect_blocking)
            return self._si

    async def close(self) -> None:
        if self._si is not None and Disconnect is not None:
            try:
                await asyncio.to_thread(Disconnect, self._si)
            except Exception:               # noqa: BLE001
                pass
        self._si = None

    @staticmethod
    def api_version() -> str:
        # vsanapiutils defaults to vsan.version.version3 (vSAN 6.6); the
        # resource check methods are version10, so vCenter 9.1.1 answered
        # MethodNotFound (lab probe 2026-10-15). The newest version this pyVmomi
        # knows is one vCenter 9.x accepts. GetLatestVmodlVersion would ask the
        # server, but it turns off TLS verification for the whole process.
        from pyVmomi import VmomiSupport
        return VmomiSupport.newestVersions.GetName("vsan")

    def _mos(self, si) -> Dict[str, Any]:
        mos = vsanapiutils.GetVsanVcMos(si._stub, context=self._context(), version=self.api_version())
        # vsanapiutils builds a new stub for /vsanHealth and copies only the
        # cookie, so SmartConnect's timeout never reached the vSAN calls
        # (QA 2026-10-15): a stuck vsan-health held the tool call forever.
        for mo in mos.values():
            args = getattr(getattr(mo, "_stub", None), "schemeArgs", None)
            if isinstance(args, dict):
                args.setdefault("timeout", int(self.config.timeout))
        return mos

    # ------------------------------------------------------------ inventory
    @staticmethod
    def _all(si, kind) -> List[Any]:
        content = si.RetrieveContent()
        view = content.viewManager.CreateContainerView(content.rootFolder, [kind], True)
        try:
            return list(view.view)
        finally:
            view.Destroy()

    def _find_host(self, si, name: str):
        hosts = self._all(si, vim.HostSystem)
        return self._match_host(hosts, name), sorted(h.name for h in hosts)

    @staticmethod
    def _match_host(hosts, name: str):
        """The host the user named, or None. A wrong host here runs the check on
        another host and labels it as this one (review 2026-10-15)."""
        wanted = str(name or "").lower().strip()
        full = [h for h in hosts if h.name.lower() == wanted]
        if full:
            return full[0]
        # Short name only for names: "10.0.0.2" is not "10", and "esx01.b.lab"
        # must not take esx01.a.lab. Exact only: "esx1" must not take esx10.
        if re.fullmatch(r"[\d.]+|[0-9a-f]*:[0-9a-f:]+", wanted):
            return None
        if "." in wanted:
            # An FQDN asked of a host registered by its short name only.
            bare = [h for h in hosts if "." not in h.name and h.name.lower() == _short(wanted)]
            return bare[0] if len(bare) == 1 else None
        short = [h for h in hosts if _short(h.name) == wanted]
        return short[0] if len(short) == 1 else None   # two esx01 in two domains: ask

    # The blocking readers take the session they run on: reading self._si in
    # the worker thread could see a reconnect of another call in between.
    def _host_list_blocking(self, si) -> Dict[str, Any]:
        return {"clusters": [_cluster_row(c) for c in self._all(si, vim.ClusterComputeResource)]}

    async def clusters(self) -> Dict[str, Any]:
        si = await self._session()
        return await asyncio.to_thread(self._host_list_blocking, si)

    # ------------------------------------------------------------ pre-check
    @staticmethod
    def _spec(host, mode: str):
        # The entity is the host's vSAN node UUID (not the managed object id):
        # that is what the vCenter Data Migration Pre-check sends. Unverified
        # on the lab until `brcm-setup vsan-probe` prints a stored spec.
        return vim.vsan.ResourceCheckSpec(
            operation="EnterMaintenanceMode", entities=[_node_uuid(host)],
            maintenanceSpec=vim.host.MaintenanceSpec(
                vsanMode=vim.vsan.host.DecommissionMode(objectAction=mode)))

    @staticmethod
    def _age_minutes(stamp) -> Optional[float]:
        if not isinstance(stamp, datetime):
            return None
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - stamp).total_seconds() / 60

    def _precheck_blocking(self, si, name: str, mode: str, wait: int, reuse: int,
                           allow_run: bool) -> Dict[str, Any]:
        host, every = self._find_host(si, name)
        if host is None:
            return {"found": False, "hosts": every}
        cluster = host.parent
        if not isinstance(cluster, vim.ClusterComputeResource):
            return {"found": True, "host": host.name, "error": "host is not in a cluster"}
        rcs = self._mos(si)["vsan-cluster-resource-check-system"]
        spec = self._spec(host, mode)
        status = rcs.GetResourceCheckStatus(spec, cluster)
        base = {"found": True, "host": host.name, "cluster": cluster.name, "mode": mode}
        decided = self._decide(status, host, mode, reuse, allow_run)
        if decided is None:
            decided = self._run_and_wait(si, rcs, spec, cluster, wait)
        return dict(base, **decided)

    def _decide(self, status, host, mode: str, reuse: int, allow_run: bool) -> Optional[Dict[str, Any]]:
        """What the stored status answers, or None when a new check must run.

        No vCenter call here: the choice between reading, reusing and starting
        a check is the part QA kept finding wrong, so it stays testable alone.
        """
        result = getattr(status, "result", None)
        age = self._age_minutes(getattr(result, "timestamp", None))
        # ResourceCheckStatusType values: resourceCheckRunning / Completed / Failed /
        # Cancelled / NoRecentValue / NotSupported / Uninitialized. "running" alone
        # missed resourceCheckRunning and a re-ask started a second check (QA 2026-10-15).
        kind = str(getattr(status, "status", "") or "").lower()
        running = "running" in kind
        broken = "failed" in kind or "cancel" in kind
        if "notsupported" in kind:
            return dict(state="failed", error="vSAN resource check is not supported on this cluster")
        mine = self._same_check(status, host, mode)
        if running:
            if mine is False:
                # vSAN keeps one check per cluster: say whose it is, do not start another.
                return dict(state="busy", other=self._whose(status))
            return dict(state="running", task=self._task_id(status))
        usable = result is not None and not broken and mine is not False
        if usable and age is not None and age <= reuse:
            return dict(state="reused", age_minutes=round(age, 1), **self._result(result))
        if not allow_run:
            if usable:
                # No timestamp means the age is unknown, not zero (review 2026-10-15).
                return dict(state="stale", age_minutes=None if age is None else round(age, 1),
                            **self._result(result))
            return dict(state="disabled", last_failed=broken)
        return None

    def _run_and_wait(self, si, rcs, spec, cluster, wait: int) -> Dict[str, Any]:
        """Start the check, wait up to `wait` seconds, then read its result once."""
        task = rcs.PerformResourceCheck(spec, cluster)
        vc_task = vsanapiutils.ConvertVsanTaskToVcTask(task, si._stub)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            state = str(vc_task.info.state)
            if state in ("success", "error"):
                break
            time.sleep(2)
        state = str(vc_task.info.state)
        if state == "error":
            err = getattr(vc_task.info, "error", None)
            return dict(state="failed", error=scrub_text(getattr(err, "msg", None) or str(err),    # #764 K-57
                                                         getattr(self.config, "vc_user", ""),
                                                         getattr(self.config, "vc_password", "")))
        if state != "success":
            return dict(state="running", task=vc_task._moId)
        result = getattr(rcs.GetResourceCheckStatus(spec, cluster), "result", None)
        if result is None:
            return dict(state="failed", error="the check finished without a result")
        return dict(state="fresh", age_minutes=0.0, **self._result(result))

    @staticmethod
    def _same_check(status, host, mode) -> Optional[bool]:
        """Is the stored/running check for this host and mode? None when vSAN does not say.

        GetResourceCheckStatus may hold the cluster's last check, which can be
        another host's or another mode's; reusing it labelled as this one
        would be a wrong answer that looks right (QA 2026-10-15).
        """
        details = getattr(status, "task", None)
        if details is None:
            return None
        node = _node_uuid(host)
        same_host = None
        if getattr(details, "hostUuid", None):
            same_host = details.hostUuid == node
        elif getattr(details, "host", None) is not None:
            same_host = getattr(details.host, "_moId", None) == getattr(host, "_moId", None)
        action = _object_action(details)
        same_mode = None if action is None else str(action) == mode
        if same_host is False or same_mode is False:
            return False
        if same_host is None and same_mode is None:
            return None
        return True

    @staticmethod
    def _whose(status) -> str:
        details = getattr(status, "task", None)
        host = getattr(getattr(details, "host", None), "name", None) or getattr(details, "hostUuid", None)
        action = _object_action(details)
        return f"{host or '?'} ({action or '?'})"

    @staticmethod
    def _task_id(status) -> str:
        details = getattr(status, "task", None)          # ResourceCheckTaskDetails
        task = getattr(details, "task", None)
        return str(getattr(task, "_moId", "") or "")

    @staticmethod
    def _result(r) -> Dict[str, Any]:
        def entity(e) -> Dict[str, Any]:
            keys = ("name", "capacity", "postOperationCapacity", "usedCapacity",
                    "postOperationUsedCapacity", "additionalRequiredCapacity",
                    "components", "maxComponents")
            return {k: getattr(e, k, None) for k in keys}
        domains = []
        for fd in getattr(r, "faultDomains", None) or []:
            row = entity(fd)
            hosts = []
            for h in getattr(fd, "hosts", None) or []:
                e = entity(h)
                e["name"] = e.get("name") or getattr(getattr(h, "host", None), "name", None)
                hosts.append(e)
            row["hosts"] = hosts
            domains.append(row)
        health = getattr(r, "health", None)
        return {
            "status": str(getattr(r, "status", "") or ""),
            "timestamp": str(getattr(r, "timestamp", "") or ""),
            "data_to_move": getattr(r, "dataToMove", None),
            "data_to_resync": getattr(r, "dataToResync", None),
            "inaccessible": len(getattr(r, "inaccessibleObjects", None) or []),
            "noncompliant": len(getattr(r, "nonCompliantObjects", None) or []),
            "messages": [str(getattr(m, "message", "") or getattr(m, "key", ""))
                         for m in (getattr(r, "messages", None) or [])][:5],
            "fault_domains": domains,
            "health": str(getattr(health, "overallHealth", "") or "") if health is not None else "",
        }

    async def precheck(self, name: str, mode: str) -> Dict[str, Any]:
        si = await self._session()
        # One limit for the whole call: each request has its own socket
        # timeout, so the wait plus a few slow requests could still add up.
        # VSAN_TIMEOUT (default 5 min) is that limit; it is never shorter than
        # the pre-check wait itself.
        timeout = self.config.timeout
        limit = timeout if timeout > self.config.precheck_wait else self.config.precheck_wait + timeout
        try:
            return await asyncio.wait_for(asyncio.to_thread(
                self._precheck_blocking, si, name, mode, self.config.precheck_wait,
                self.config.precheck_reuse_minutes, self.config.allow_precheck), limit)
        except asyncio.TimeoutError:
            raise VsanError(f"vCenter vSAN did not answer within {limit:.0f} s") from None

    # ------------------------------------------------------------ probe
    def _probe_blocking(self, si) -> Dict[str, Any]:
        about = si.content.about
        out: Dict[str, Any] = {"vcenter": f"{about.fullName}", "api_version": self.api_version(),
                               "clusters": []}
        mos = self._mos(si)
        rcs = mos["vsan-cluster-resource-check-system"]
        for c in self._all(si, vim.ClusterComputeResource):
            row: Dict[str, Any] = _cluster_row(c)
            if row["vsan"]:
                # The node UUIDs, to compare with the stored check's hostUuid: is
                # the spec's entity the node UUID (still unverified on the lab)?
                nodes = {}
                for h in c.host:
                    try:
                        nodes[h.name] = _node_uuid(h)
                    except Exception as exc:    # noqa: BLE001 - the probe reports
                        nodes[h.name] = f"? ({type(exc).__name__})"
                row["node_uuids"] = nodes
                try:
                    st = rcs.GetResourceCheckStatus(None, c)
                    res = getattr(st, "result", None)
                    details = getattr(st, "task", None)
                    action = _object_action(details)
                    row["last_check"] = {"status": str(getattr(st, "status", "")),
                                         "timestamp": str(getattr(res, "timestamp", "") or ""),
                                         "data_to_move": getattr(res, "dataToMove", None),
                                         "host": getattr(getattr(details, "host", None), "name", None),
                                         "hostUuid": getattr(details, "hostUuid", None),
                                         "objectAction": action,
                                         "entities": [e.name for fd in (getattr(res, "faultDomains", None) or [])
                                                      for e in (getattr(fd, "hosts", None) or [])][:6]}
                except Exception as exc:    # noqa: BLE001 - the probe reports
                    # A vmodl fault's str() is a multi-line dump; its class and method say enough.
                    method = getattr(exc, "method", None)
                    row["last_check"] = {"error": type(exc).__name__ + (f" ({method})" if method else "")
                                         + (f": {exc.msg}" if getattr(exc, "msg", None) else "")}
            out["clusters"].append(row)
        return out

    async def probe(self) -> Dict[str, Any]:
        si = await self._session()
        return await asyncio.to_thread(self._probe_blocking, si)
