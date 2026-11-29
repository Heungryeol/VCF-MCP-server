"""What this lab's VCF Operations holds, before code is written against it (read only).

    python -m brcm_mcp.opsprobe --env-file /etc/brcm-mcp/brcm-mcp.env     (= brcm-setup ops-probe)

Two questions the code cannot answer offline (admin, 2026-10-16):

1. VKS monitoring goes into ops_query, from the metrics Operations collects.
   Which adapter and resource kinds carry Kubernetes (Supervisor, VKS
   clusters, namespaces, nodes, pods), how many objects each has, which
   metrics, properties and alert definitions exist, and how the objects
   relate. Kind names are not guessed in code until this has been seen.
2. Logs (2026-10-16) assumed, unverified: NSX edges are kind EdgeNode and
   host transport nodes TransportNode, /resources takes resourceKind more
   than once, and a Datastore reaches its hosts through parents or children.

Signs in with the Operations account the gateway uses (API_* before OPS_*),
then only GETs. Property values whose name looks like a secret are masked.
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from .fleet import FleetConfig, OpsTree

# Words that mark Kubernetes in an adapter or resource kind's key or name.
# Wide on purpose: the probe lists, it decides nothing.
K8S = re.compile(r"kubernetes|k8s|kube|tanzu|tkg|vks|supervisor|wcp|namespace|\bpods?\b|container|"
                 r"guest ?cluster|cluster ?api|harbor|contour|antrea", re.I)
SECRET = re.compile(r"password|passwd|secret|token|credential|private|key$", re.I)
# Operations' own adapter "Container" holds custom groups (Environment,
# Licensing, Policy ...), not containers: the first lab run spent all of [3]
# on them and sampled no Supervisor kind. Left out unless --adapter names it.
NOT_K8S_ADAPTERS = ("Container",)
# Operations' own metrics every kind has; a sample shows the kind's own first.
GENERIC = re.compile(r"^(badge|System Attributes)\|")


def _items(blob: Any, *names: str) -> List[Dict[str, Any]]:
    """The list under the first of `names` (the suite API names them
    'adapter-kind', 'resource-kind', 'stat-key', ...), or the first list of
    dicts in the response when the name differs by build."""
    if not isinstance(blob, dict):
        return []
    for n in names:
        if isinstance(blob.get(n), list):
            return [x for x in blob[n] if isinstance(x, dict)]
    for v in blob.values():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    return []


def _total(blob: Dict[str, Any], rows: List[Any]) -> int:
    info = blob.get("pageInfo") or {}
    try:
        return int(info.get("totalCount"))
    except (TypeError, ValueError):
        return len(rows)


def _name(r: Dict[str, Any]) -> str:
    key = r.get("resourceKey") or {}
    return key.get("name") or r.get("name") or r.get("identifier") or "?"


def _kind(r: Dict[str, Any]) -> Tuple[str, str]:
    key = r.get("resourceKey") or {}
    return key.get("adapterKindKey") or "", key.get("resourceKindKey") or r.get("resourceKindKey") or ""


class Probe:
    def __init__(self, tree: OpsTree, out=print, max_kinds: int = 12, adapter: str = "",
                 kinds: Tuple[str, ...] = (), match: str = "", name: str = ""):
        self.tree, self.out, self.max_kinds = tree, out, max_kinds
        # --match / --name: "which capacity keys does ks-mgmt-cl01 have?" (2026-10-19: ops answered
        # CPU and memory headroom with no data, and the 40-value cut hid the capacity keys).
        self.match = re.compile(match, re.I) if match else None
        self.name = name
        # --adapter / --kind: a second run looks closely at what the first found.
        self.adapter, self.only = adapter, tuple(k.lower() for k in kinds)

    async def get(self, path: str, **params) -> Dict[str, Any]:
        # GET only. The token request in OpsTree.login is the one POST.
        r = await self.tree._http.get(path, params=params or None)
        if r.status_code != 200:
            raise RuntimeError(f"GET {path} HTTP {r.status_code}")
        return r.json() or {}

    async def try_get(self, path: str, **params) -> Optional[Dict[str, Any]]:
        try:
            return await self.get(path, **params)
        except Exception as exc:  # noqa: BLE001 - one failed read must not end the probe
            self.out(f"    ({exc})")
            return None

    async def run(self) -> int:
        await self.tree.login()
        self.out(f"VCF Operations {self.tree.config.ops_host}: signed in (read only from here)\n")
        kinds = await self.adapter_kinds()
        k8s = await self.kubernetes_kinds(kinds)
        await self.samples(k8s)
        await self.alert_definitions(k8s)
        await self.logs_checks()
        return 0

    async def adapter_kinds(self) -> List[Dict[str, Any]]:
        blob = await self.get("/api/adapterkinds")
        kinds = _items(blob, "adapter-kind", "adapterKind")
        self.out(f"[1] adapter kinds: {len(kinds)}")
        self.out("    " + ", ".join(sorted(k.get("key") or "?" for k in kinds)))
        flagged = [k for k in kinds if K8S.search(f"{k.get('key')} {k.get('name')}")]
        self.out("    Kubernetes-looking: " + (", ".join(f"{k.get('key')} ({k.get('name')})" for k in flagged)
                                              or "none by name -- see [2], kinds are searched in every adapter"))
        return kinds

    async def kubernetes_kinds(self, kinds: List[Dict[str, Any]]) -> List[Tuple[str, str, str]]:
        self.out("\n[2] Kubernetes-looking resource kinds (adapter / kind: objects, metrics, properties)")
        found: List[Tuple[str, str, str]] = []
        for ak in kinds:
            akey = ak.get("key") or ""
            if self.adapter and akey.lower() != self.adapter.lower():
                continue
            if akey in NOT_K8S_ADAPTERS and not self.adapter:
                continue
            adapter_k8s = bool(K8S.search(f"{akey} {ak.get('name')}"))
            blob = await self.try_get(f"/api/adapterkinds/{akey}/resourcekinds")
            for rk in _items(blob or {}, "resource-kind", "resourceKind"):
                rkey = rk.get("key") or ""
                if self.only and rkey.lower() not in self.only:
                    continue
                if self.adapter or self.only or adapter_k8s or K8S.search(f"{rkey} {rk.get('name')}"):
                    found.append((akey, rkey, rk.get("name") or rkey))
        # Kubernetes adapters first: with --max-kinds the samples go to them.
        found.sort(key=lambda f: not K8S.search(f[0]))
        if not found:
            self.out("    none -- this Operations collects no Kubernetes objects (management pack or "
                     "Supervisor integration not configured?)")
            return []
        for akey, rkey, rname in found:
            res = await self.try_get("/api/resources", adapterKind=akey, resourceKind=rkey, pageSize=3)
            rows = _items(res or {}, "resourceList")
            stats = _items(await self.try_get(
                f"/api/adapterkinds/{akey}/resourcekinds/{rkey}/statkeys") or {},
                "resourceTypeAttributes", "stat-key")
            props = _items(await self.try_get(
                f"/api/adapterkinds/{akey}/resourcekinds/{rkey}/properties") or {},
                "resourceTypeAttributes", "property")
            n = _total(res or {}, rows) if res is not None else "?"
            self.out(f"  {akey} / {rkey} ({rname}): {n} objects, {len(stats)} metrics, {len(props)} properties")
            if rows:
                self.out("    e.g. " + ", ".join(_name(r) for r in rows))
            if stats and self.match:
                hit = [s.get("key") or "?" for s in stats if self.match.search(s.get("key") or "")]
                self.out(f"    metrics matching {self.match.pattern!r}: " + (", ".join(hit) or "none"))
            elif stats:
                self.out("    metrics: " + ", ".join((s.get("key") or "?") for s in stats[:30])
                         + (f" ... (+{len(stats) - 30})" if len(stats) > 30 else ""))
            if props:
                self.out("    properties: " + ", ".join((p.get("key") or "?") for p in props[:20])
                         + (f" ... (+{len(props) - 20})" if len(props) > 20 else ""))
        return found

    async def samples(self, k8s: List[Tuple[str, str, str]]) -> None:
        if not k8s:
            return
        self.out(f"\n[3] one object of each kind (up to {self.max_kinds}): relations, latest values")
        shown = 0
        for akey, rkey, _ in k8s:
            if shown >= self.max_kinds:
                self.out(f"    ... {len(k8s) - shown} more kinds not sampled (--max-kinds)")
                break
            res = await self.try_get("/api/resources", adapterKind=akey, resourceKind=rkey, pageSize=1,
                                     **({"name": self.name} if self.name else {}))
            rows = _items(res or {}, "resourceList")
            if not rows:
                continue
            shown += 1
            r = rows[0]
            rid = r.get("identifier") or ""
            health = r.get("resourceHealth") or "-"
            states = ", ".join(sorted({str(s.get("resourceState")) for s in r.get("resourceStatusStates") or []})) or "-"
            self.out(f"  {rkey} '{_name(r)}' health={health} state={states}")
            for rel in ("parents", "children"):
                blob = await self.try_get(f"/api/resources/{rid}/relationships/{rel}")
                rel_rows = _items(blob or {}, "resourceList")
                kinds: Dict[str, List[str]] = {}
                for x in rel_rows:
                    kinds.setdefault("/".join(p for p in _kind(x) if p), []).append(_name(x))
                # Names too: which VKS cluster a node or a namespace belongs to
                # is read from these, not guessed from the names.
                self.out(f"    {rel}: " + (", ".join(
                    f"{k} x{len(v)} ({', '.join(v[:3])}{', ...' if len(v) > 3 else ''})"
                    for k, v in sorted(kinds.items())) or "none"))
            latest = await self.try_get(f"/api/resources/{rid}/stats/latest")
            vals = []
            for v in _items(latest or {}, "values"):
                for s in _items(v.get("stat-list") or {}, "stat"):
                    key = (s.get("statKey") or {}).get("key")
                    data = s.get("data") or []
                    if key and data:
                        vals.append((key, data[-1]))
            vals.sort(key=lambda kv: (bool(GENERIC.match(kv[0])), kv[0]))
            limit = 40 if self.only or self.adapter else 12
            if self.match:
                vals = [kv for kv in vals if self.match.search(kv[0])]
                limit = len(vals) or 1
            self.out("    latest: " + (", ".join(f"{k}={v}" for k, v in vals[:limit])
                                        + (f" ... (+{len(vals) - limit})" if len(vals) > limit else "")
                                        if vals else "none"))
            props = await self.try_get(f"/api/resources/{rid}/properties")
            pv = []
            for p in _items(props or {}, "property"):
                name, val = str(p.get("name") or ""), str(p.get("value") or "")
                pv.append(f"{name}={'****' if SECRET.search(name) else val[:60]}")
            pv.sort(key=lambda x: x.startswith("System Properties|"))
            plimit = 30 if self.only or self.adapter else 12
            if pv:
                self.out("    properties: " + ", ".join(pv[:plimit])
                         + (f" ... (+{len(pv) - plimit})" if len(pv) > plimit else ""))
            alerts = await self.try_get("/api/alerts", resourceId=rid, activeOnly="true", pageSize=20)
            rows_a = _items(alerts or {}, "alerts", "alert")
            if alerts is not None:
                self.out("    active alerts: " + (", ".join(
                    f"{a.get('alertDefinitionName') or a.get('alertDefinitionId')} [{a.get('alertLevel')}]"
                    for a in rows_a[:5]) or "none"))

    async def alert_definitions(self, k8s: List[Tuple[str, str, str]]) -> None:
        if not k8s:
            return
        self.out("\n[4] alert definitions on those kinds")
        for akey in sorted({a for a, _, _ in k8s}):
            blob = await self.try_get("/api/alertdefinitions", adapterKind=akey, pageSize=500)
            defs = _items(blob or {}, "alertDefinitions", "alert-definition")
            mine = [d for d in defs if any(d.get("resourceKindKey") == r for a, r, _ in k8s if a == akey)] or defs
            self.out(f"  {akey}: {len(mine)}")
            for d in mine[:15]:
                sev = ",".join(sorted({str(s.get("severity")) for s in d.get("states") or [] if s.get("severity")}))
                self.out(f"    - {d.get('name')} [{d.get('resourceKindKey')}] {sev}")
            if len(mine) > 15:
                self.out(f"    ... (+{len(mine) - 15})")

    async def logs_checks(self) -> None:
        self.out("\n[5] what logs_incident / logs_query assumed (2026-10-16)")
        for kind in ("EdgeNode", "TransportNode"):
            res = await self.try_get("/api/resources", resourceKind=kind, pageSize=3)
            if res is not None:
                rows = _items(res, "resourceList")
                self.out(f"  resourceKind={kind}: {_total(res, rows)} objects"
                         + (" e.g. " + ", ".join(f"{_name(r)} ({'/'.join(_kind(r))})" for r in rows) if rows else
                            "   <- 0: the NSX node kind has another name here; look for it in [1]/[2] output"))
        res = await self.try_get("/api/resources", resourceKind=["EdgeNode", "TransportNode"], pageSize=1)
        if res is not None:
            self.out(f"  resourceKind=EdgeNode&resourceKind=TransportNode: {_total(res, _items(res, 'resourceList'))} "
                     "objects (should be the two counts above added up)")
        res = await self.try_get("/api/resources", resourceKind="Datastore", pageSize=1)
        rows = _items(res or {}, "resourceList")
        if rows:
            rid = rows[0].get("identifier") or ""
            for rel in ("parents", "children"):
                blob = await self.try_get(f"/api/resources/{rid}/relationships/{rel}")
                hosts = [x for x in _items(blob or {}, "resourceList") if _kind(x)[1] == "HostSystem"]
                self.out(f"  Datastore '{_name(rows[0])}' {rel}: {len(hosts)} HostSystem")


async def _main(max_kinds: int, adapter: str = "", kinds: Tuple[str, ...] = (),
                match: str = "", name: str = "") -> int:
    config = FleetConfig.from_env()
    if not (config.ops_host and config.ops_user and config.ops_password):
        print("ops-probe: no Operations account (API_HOST/API_USER/API_PASSWORD or OPS_*) in the env file")
        return 2
    tree = OpsTree(config)
    try:
        return await Probe(tree, max_kinds=max_kinds, adapter=adapter, kinds=kinds,
                           match=match, name=name).run()
    except Exception as exc:  # noqa: BLE001 - say what failed, never a traceback with the request
        print(f"ops-probe: {exc}")
        return 1
    finally:
        await tree.aclose()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="ops-probe", description=__doc__.split("\n\n")[0])
    ap.add_argument("--env-file", default="/etc/brcm-mcp/brcm-mcp.env")
    ap.add_argument("--max-kinds", type=int, default=12, help="kinds to sample in [3]")
    ap.add_argument("--adapter", default="", help="only this adapter kind, e.g. SupervisorAdapter")
    ap.add_argument("--kind", action="append", default=[], help="only this resource kind (repeatable)")
    ap.add_argument("--match", default="", help="only metric keys matching this regex, all of them")
    ap.add_argument("--name", default="", help="sample the object with this name in [3]")
    args = ap.parse_args(argv)
    if args.env_file:
        from .server import load_env_file
        load_env_file(args.env_file)
    return asyncio.run(_main(args.max_kinds, args.adapter, tuple(args.kind), args.match, args.name))


if __name__ == "__main__":
    sys.exit(main())
