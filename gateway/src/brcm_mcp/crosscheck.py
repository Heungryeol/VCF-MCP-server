"""Cross-check the tools' numbers against the products' APIs, read independently (read only).

    python -m brcm_mcp.crosscheck --env-file /etc/brcm-mcp/brcm-mcp.env     (= brcm-setup crosscheck)

The admin cannot compare every answer with the Operations UI (2026-10-17).
This asks the running gateway the way the agent does (MCP tools/call), then
reads the same facts straight from VCF Operations (suite-api) and VCF
Operations for Logs (search), with its own small queries -- not the tools'
code -- and prints PASS / FAIL / INFO per fact. A FAIL is a number the tool
gave that the API does not back; the line says both.

The API side is deliberately plain: count objects of a kind that are not
NOT_EXISTING, read one property, count lines with one exact host name. It
shares only the transports (OpsTree's sign-in, logs_mcp's search client)
with the tools, so a wrong rule in the tools does not repeat here.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from .fleet import FleetConfig, OpsTree

SUP = "SupervisorAdapter"


class Mcp:
    """The running gateway, as Private AI Services calls it (X-BRCM-Raw: JSON, not the finished text)."""

    def __init__(self, timeout: float = 90):
        import httpx
        port = os.getenv("MCP_PORT") or "8080"
        path = os.getenv("MCP_PATH") or "/mcp"
        self.url = f"http://127.0.0.1:{port}{path}"
        self.headers = {"Content-Type": "application/json", "X-BRCM-Raw": "1",
                        "Accept": "application/json, text/event-stream"}
        token = os.getenv("MCP_API_TOKEN")
        if token:
            self.headers["Authorization"] = f"{os.getenv('MCP_API_TOKEN_SCHEME') or 'Apikey'} {token}"
        self._http = httpx.Client(timeout=timeout)
        self._id = 10

    def close(self) -> None:
        self._http.close()

    def _rpc(self, body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        r = self._http.post(self.url, headers=self.headers, content=json.dumps(body))
        sid = r.headers.get("mcp-session-id")
        if sid:
            self.headers["Mcp-Session-Id"] = sid
        raw = r.text
        for line in raw.splitlines():
            if line.startswith("data:"):
                raw = line[5:]
                break
        return json.loads(raw) if raw.strip() else None

    def open(self) -> None:
        self._rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "brcm-crosscheck", "version": "1"}}})
        self._rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def ask(self, tool: str, request: str, name: str = "") -> Dict[str, Any]:
        self._id += 1
        args: Dict[str, Any] = {"request": request}
        if name:
            args["name"] = name
        got = self._rpc({"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                         "params": {"name": tool, "arguments": args}}) or {}
        result = got.get("result") or {}
        data = result.get("structuredContent")
        if isinstance(data, dict):
            return data.get("result", data) if set(data) == {"result"} else data
        text = "\n".join(c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text")
        try:
            return json.loads(text)
        except ValueError:
            return {"reply": text, "error": got.get("error")}


def reply_of(out: Dict[str, Any]) -> str:
    return str(out.get("reply") or out.get("suggested_reply") or out.get("fallback_reply") or out.get("headline") or "")


def number(rx: str, text: str, group: int = 1) -> Optional[int]:
    m = re.search(rx, text)
    return int(m.group(group)) if m else None


class Ops:
    def __init__(self, tree: OpsTree):
        self.tree = tree

    async def get(self, path: str, **params) -> Dict[str, Any]:
        r = await self.tree._http.get(path, params=params or None)
        if r.status_code != 200:
            raise RuntimeError(f"GET {path} HTTP {r.status_code}")
        return r.json() or {}

    async def post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        # Read-only queries that the suite API takes as POST (stats/properties/alerts query).
        r = await self.tree._http.post(path, json=body, headers={"Content-Type": "application/json"})
        if r.status_code != 200:
            raise RuntimeError(f"POST {path} HTTP {r.status_code}")
        return r.json() or {}

    async def existing(self, kind: str, adapter: str = SUP) -> List[Dict[str, Any]]:
        got = await self.get("/api/resources", adapterKind=adapter, resourceKind=kind, pageSize=5000)
        out = []
        for r in got.get("resourceList") or []:
            states = {s.get("resourceState") for s in r.get("resourceStatusStates") or []}
            if (r.get("resourceKey") or {}).get("resourceKindKey") == kind and not (states and states <= {"NOT_EXISTING"}):
                out.append(r)
        return out

    async def prop(self, ids: List[str], key: str) -> Dict[str, str]:
        """{id: value} of one property, any spelling of its first segment."""
        head, _, rest = key.partition("|")
        keys = list(dict.fromkeys((key, head.lower() + "|" + rest, key.lower())))
        out: Dict[str, str] = {}
        for i in range(0, len(ids), 500):
            got = await self.post("/api/resources/properties/latest/query",
                                  {"resourceIds": ids[i:i + 500], "propertyKeys": keys})
            for v in got.get("values") or []:
                for it in (v.get("property-contents") or {}).get("property-content") or []:
                    vals = it.get("values") or it.get("data") or []
                    if vals:
                        out[v.get("resourceId")] = str(vals[-1])
        return out

    async def stat(self, ids: List[str], key: str) -> Dict[str, float]:
        out: Dict[str, float] = {}
        keys = list(dict.fromkeys((key, key.lower())))
        got = await self.post("/api/resources/stats/latest/query",
                              {"resourceId": ids, "statKey": keys, "currentOnly": True})
        for v in got.get("values") or []:
            for s in (v.get("stat-list") or {}).get("stat") or []:
                data = [x for x in s.get("data") or [] if isinstance(x, (int, float))]
                if data:
                    out[v.get("resourceId")] = data[-1]
        return out


class Report:
    def __init__(self, out=print):
        self.out, self.fails, self.passes = out, 0, 0

    def check(self, name: str, api: Any, tool: Any, ok: Optional[bool] = None, note: str = "") -> None:
        if ok is None:
            ok = api == tool
        if tool is None:
            tag = "FAIL"
            note = (note + " " if note else "") + "(tool reply had no such number)"
        else:
            tag = "PASS" if ok else "FAIL"
        self.fails += tag == "FAIL"
        self.passes += tag == "PASS"
        self.out(f"{tag:4s}  {name}: API={api}  tool={tool}{('  ' + note) if note else ''}")

    def info(self, name: str, text: str) -> None:
        self.out(f"INFO  {name}: {text}")

    def skip(self, name: str, why: str) -> None:
        self.out(f"SKIP  {name}: {why}")


# Which question each check asks and the regex that reads its number from the reply. One table, so
# the test can run the real vks.answer through the same regexes: hand-written replies kept passing
# while a wording change in vks.py would fail only on the lab (BACKLOG #81).
REPLY_NUMBERS: Dict[str, Tuple[str, str]] = {
    "pods": ("실행 안 되는 파드 있어?", r"파드\(pods\) (\d+)개"),
    "pods_bad": ("실행 안 되는 파드 있어?", r"Ready 아님\(not Running or not Ready\) (\d+)개"),
    "nodes": ("Supervisor 노드 상태", r"노드\(nodes\) (\d+)개"),
    "nodes_bad": ("Supervisor 노드 상태", r"Ready 아님 (\d+)개"),
    "k8s_ns": ("Supervisor 네임스페이스 목록", r"네임스페이스\(namespaces[^)]*\) (\d+)개"),
    "vsphere_ns": ("vSphere 네임스페이스 목록", r"NamespaceV2\) (\d+)개"),
    # The gloss went in 11-19 (the overview's head became items); the older wording still reads on a lab not yet updated.
    "guests": ("VKS 클러스터 상태 알려줘", r"VKS 클러스터(?:\(VKS clusters\))? (\d+)개"),
    "services": ("Supervisor 서비스 상태", r"서비스\(services\) (\d+)개"),
    "pvcs": ("VKS PVC 사용률", r"PVC (\d+)개"),
    "pvcs_unbound": ("VKS PVC 사용률", r"Bound 아님 (\d+)개"),
    "deployments": ("Deployment 상태 보여줘", r"워크로드\(Deployment\) (\d+)개"),
    "alerts": ("VKS 알림 있어?", r"Supervisor\) (\d+)건"),
}


async def vks_checks(ops: Ops, mcp: Mcp, rep: Report) -> None:
    pods = await ops.existing("KubernetesPod")
    sup = await ops.existing("SupervisorCluster")
    if not sup:
        rep.skip("VKS", "no SupervisorAdapter/SupervisorCluster object in Operations")
        return
    sup_ids = [s["identifier"] for s in sup]
    agg = await ops.stat(sup_ids, "Summary|PodCount")
    out = mcp.ask("ops_query", REPLY_NUMBERS["pods"][0])
    text = reply_of(out)
    rep.check("pods existing (KubernetesPod not NOT_EXISTING)", len(pods), number(REPLY_NUMBERS["pods"][1], text))
    if agg:
        rep.info("pods Supervisor Summary|PodCount", f"{int(sum(agg.values()))} (Operations' own count, for comparison)")
    ids = [p["identifier"] for p in pods]
    status, ready = await ops.prop(ids, "Summary|Status"), await ops.prop(ids, "Summary|Ready")
    bad = 0
    for rid in ids:
        st, rd = status.get(rid, ""), ready.get(rid, "")
        try:
            rdn = float(rd) if rd else None
        except ValueError:
            rdn = None
        if (st and st.lower() not in ("running", "succeeded")) or (rdn is not None and rdn < 1 and st.lower() != "succeeded"):
            bad += 1
    rep.check("pods not Running or not Ready", bad, number(REPLY_NUMBERS["pods_bad"][1], text))

    nodes = await ops.existing("KubernetesNode")
    st = await ops.prop([n["identifier"] for n in nodes], "Status|Status")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["nodes"][0]))
    rep.check("Supervisor nodes", len(nodes), number(REPLY_NUMBERS["nodes"][1], text))
    rep.check("Supervisor nodes Ready=false", sum(1 for v in st.values() if v.lower() == "false"),
              number(REPLY_NUMBERS["nodes_bad"][1], text))

    nss = await ops.existing("KubernetesNamespace")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["k8s_ns"][0]))
    rep.check("Kubernetes namespaces", len(nss), number(REPLY_NUMBERS["k8s_ns"][1], text))
    vns = await ops.existing("NamespaceV2", adapter="VMWARE")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["vsphere_ns"][0]))
    rep.check("vSphere namespaces (VMWARE NamespaceV2)", len(vns), number(REPLY_NUMBERS["vsphere_ns"][1], text))

    guests = await ops.existing("GuestCluster")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["guests"][0]))
    rep.check("VKS clusters (GuestCluster)", len(guests), number(REPLY_NUMBERS["guests"][1], text))
    for g in guests:
        name = (g.get("resourceKey") or {}).get("name", "")
        rep.check(f"VKS cluster {name} in the table", True, name in text)

    kinds = ("GenericSupervisorService", "PAISSupervisorService", "TKGSupervisorService", "VeleroSupervisorService")
    services = [s for k in kinds for s in await ops.existing(k)]
    status = await ops.prop([s["identifier"] for s in services], "Summary|Status")
    failed = sorted((s.get("resourceKey") or {}).get("name", "") for s in services
                    if status.get(s["identifier"], "ReconcileSucceeded") != "ReconcileSucceeded")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["services"][0]))
    rep.check("Supervisor services", len(services), number(REPLY_NUMBERS["services"][1], text))
    first = text.split("\n\n")[0]
    rep.check("services not ReconcileSucceeded named in line 1", failed,
              sorted(n for n in failed if n in first) if failed else [], note="" if failed else "(none failed)")

    pvcs = await ops.existing("KubernetesPersistentVolumeClaim")
    status = await ops.prop([p["identifier"] for p in pvcs], "Summary|Status")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["pvcs"][0]))
    rep.check("PVCs", len(pvcs), number(REPLY_NUMBERS["pvcs"][1], text))
    rep.check("PVCs not Bound", sum(1 for v in status.values() if v.lower() != "bound"),
              number(REPLY_NUMBERS["pvcs_unbound"][1], text))

    deps = await ops.existing("KubernetesDeployment")
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["deployments"][0]))
    rep.check("Deployments", len(deps), number(REPLY_NUMBERS["deployments"][1], text))

    alerts: Dict[str, Any] = {}
    for rq in ({"adapterKind": [SUP]}, {"adapterKind": ["VMWARE"], "resourceKind": ["Pod", "NamespaceV2", "SupervisorCluster"]}):
        got = await ops.post("/api/alerts/query", {"activeOnly": True, "resource-query": rq})
        for a in got.get("alerts") or []:
            alerts[a.get("alertId")] = a
    text = reply_of(mcp.ask("ops_query", REPLY_NUMBERS["alerts"][0]))
    rep.check("VKS/Supervisor active alerts", len(alerts), number(REPLY_NUMBERS["alerts"][1], text))


async def logs_checks(ops: Ops, mcp: Mcp, rep: Report) -> None:
    try:
        from logs_mcp.api_client import LogsClient, LogsError
        from logs_mcp.config import Config
    except Exception as exc:  # noqa: BLE001 - Logs not installed here
        rep.skip("Logs", f"logs_mcp not importable ({exc})")
        return
    cfg = Config.from_env()
    client = LogsClient(cfg)
    try:
        hosts = [(r.get("resourceKey") or {}).get("name", "")
                 for r in (await ops.get("/api/resources", resourceKind="HostSystem", pageSize=1000)).get("resourceList") or []]
        hosts = sorted(h for h in hosts if h)
        if not hosts:
            rep.skip("Logs", "no HostSystem in Operations")
            return
        busy = None
        counts: Dict[str, int] = {}
        end = int(time.time() * 1000)
        start = end - 3600_000
        for h in hosts:
            body = {"query": {"bool": {"filter": [{"range": {cfg.time_field: {"gte": str(start), "lte": str(end)}}}],
                                       "must": [{"match_phrase": {cfg.host_field: h}}]}},
                    "size": 0, "trackTotalHits": True}
            try:
                got = await client.search(body)
                counts[h] = int((got.get("events") or {}).get("total") or 0)
            except LogsError as exc:
                rep.skip(f"Logs count {h}", str(exc))
        if counts:
            busy = max(counts, key=counts.get)
        text = reply_of(mcp.ask("logs_query", "syslog 수집 안 되는 호스트 있어?"))
        silent_api = sorted(h.split(".")[0] for h, n in counts.items() if n == 0)
        first = text.split("\n\n")[0]
        silent_tool = sorted(h.split(".")[0] for h in counts if re.search(rf"(?<![\w-]){re.escape(h.split('.')[0])}(?![\w-])",
                                                                           first.split("0줄", 1)[-1] if "0줄" in first else ""))
        rep.check("hosts with 0 lines in the last hour (collection check)", silent_api, silent_tool,
                  note="(tool reads its own last hour, seconds apart)")
        if busy:
            text = reply_of(mcp.ask("logs_query", f"지난 1시간 {busy} 로그"))
            tool_n = number(r"전체 (\d+)줄", text)
            api_n = counts[busy]
            ok = tool_n is not None and abs(tool_n - api_n) <= max(50, api_n * 0.05)
            rep.check(f"{busy} lines in the last hour", api_n, tool_n, ok,
                      note="(within 5% / 50 lines: the windows differ by the seconds between the reads)")
        # One topic: lines that say Xid in 24h, counted the plain way.
        body = {"query": {"bool": {"filter": [{"range": {cfg.time_field: {"gte": str(end - 86400_000), "lte": str(end)}}}],
                                   "must": [{"match_phrase": {cfg.text_field: "Xid"}}]}},
                "size": 0, "trackTotalHits": True}
        try:
            api_n = int(((await client.search(body)).get("events") or {}).get("total") or 0)
            text = reply_of(mcp.ask("logs_query", "GPU Xid 로그 있어?"))
            tool_n = number(r"전체 (\d+)줄", text)
            # The tool also searches NVRM / vgpu-mgr / vmiop, so it may count more, never fewer.
            rep.check("lines with 'Xid' in 24h (tool >= API)", api_n, tool_n,
                      ok=tool_n is not None and tool_n >= api_n * 0.95)
        except LogsError as exc:
            rep.skip("Logs Xid count", str(exc))
    finally:
        await client.aclose()


# ---- Operations metrics, capacity and alerts (developer A's 21 questions, 2026-10-19) ---------------
# The same facts the BVX-Agent answers, read with plain suite-api calls: latest stats, one stats series,
# alerts/query, children relationships. Numbers that are rounded in the reply are compared within the
# rounding; values that move between the two reads (a 5-minute sample, an alert count) within a small band.

def md_tables(text: str) -> List[List[Dict[str, str]]]:
    """Every markdown table in a reply, as rows keyed by the header cells."""
    tables, rows, head = [], [], None
    for line in (text or "").splitlines() + [""]:
        if line.startswith("|") and line.endswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if head is None:
                head = cells
            elif not set("".join(cells)) <= set("-: "):
                rows.append(dict(zip(head, cells)))
        elif head is not None:
            tables.append(rows)
            rows, head = [], None
    return tables


def cell(rows: List[Dict[str, str]], col: str, first: str = "") -> Optional[str]:
    """The cell of the first row whose first column is `first` (or the first row), column starting `col`."""
    for r in rows:
        if first and next(iter(r.values()), "") != first:
            continue
        for k, v in r.items():
            if k.startswith(col):
                return v
    return None


def num(text: Optional[str]) -> Optional[float]:
    m = re.search(r"-?[\d,]+(?:\.\d+)?", text or "")
    return float(m.group(0).replace(",", "")) if m else None


def near(a: Optional[float], b: Optional[float], tol: float) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


async def ops_checks(ops: Ops, mcp: Mcp, rep: Report, cluster: str = "", datastore: str = "") -> None:
    clusters = await ops.existing("ClusterComputeResource", adapter="VMWARE")
    if not clusters:
        rep.skip("Operations", "no ClusterComputeResource")
        return
    cl = next((c for c in clusters if (c.get("resourceKey") or {}).get("name") == cluster), clusters[0])
    cname, cid = cl["resourceKey"]["name"], cl["identifier"]
    keys = {"cpu": "OnlineCapacityAnalytics|cpu|demand|capacityRemaining",
            "mem": "OnlineCapacityAnalytics|mem|demand|capacityRemaining",
            "disk": "OnlineCapacityAnalytics|diskspace|demand|capacityRemaining",
            "cpu_d": "OnlineCapacityAnalytics|cpu|demand|timeRemaining",
            "mem_d": "OnlineCapacityAnalytics|mem|demand|timeRemaining",
            "disk_d": "OnlineCapacityAnalytics|diskspace|demand|timeRemaining",
            "pct": "OnlineCapacityAnalytics|capacityRemainingPercentage"}
    api = {k: (await ops.stat([cid], v)).get(cid) for k, v in keys.items()}

    # 1. Headroom: "<cluster> 클러스터의 남은 용량(CPU·메모리·스토리지)은?"
    text = reply_of(mcp.ask("ops_query", f"{cname} 클러스터의 남은 용량(CPU·메모리·스토리지)은?"))
    rows = (md_tables(text) or [[]])[-1]
    pairs = (("CPU remaining (GHz)", "cpu", 1000, "CPU 남은 용량", 0.06),
             ("memory remaining (GB)", "mem", 1024 * 1024, "메모리(Memory) 남은 용량", 0.06),
             ("storage remaining (GB)", "disk", 1, "스토리지(Storage) 남은 용량", 0.06),
             ("CPU time remaining (days)", "cpu_d", 1, "CPU 남은 기간", 0.5),
             ("memory time remaining (days)", "mem_d", 1, "메모리(Memory) 남은 기간", 0.5),
             ("storage time remaining (days)", "disk_d", 1, "스토리지(Storage) 남은 기간", 0.5))
    for label, k, div, col, tol in pairs:
        a = round(api[k] / div, 1) if api[k] is not None else None
        t = num(cell(rows, col, cname))
        rep.check(f"{cname} {label}", a, t, ok=near(a, t, tol))
    t = num(cell(rows, "전체 남은 비율", cname))
    a = round(api["pct"], 1) if api["pct"] is not None else None
    rep.check(f"{cname} capacity remaining %", a, t, ok=near(a, t, 0.06))

    # 2. VM fit: remaining demand / average demand of the powered-on VMs under the cluster's hosts.
    hosts = [r["identifier"] for r in (await ops.get(f"/api/resources/{cid}/relationships/children")).get("resourceList") or []
             if (r.get("resourceKey") or {}).get("resourceKindKey") == "HostSystem"]
    vms: List[str] = []
    for h in hosts:
        vms += [r["identifier"] for r in (await ops.get(f"/api/resources/{h}/relationships/children")).get("resourceList") or []
                if (r.get("resourceKey") or {}).get("resourceKindKey") == "VirtualMachine"
                and not ({x.get("resourceState") for x in r.get("resourceStatusStates") or []} <= {"NOT_EXISTING"}
                         and r.get("resourceStatusStates"))]
    vms = sorted(set(vms))
    if vms and api["cpu"] and api["mem"]:
        cs = [x for x in (await ops.stat(vms, "cpu|demandmhz")).values() if x > 0]
        ms = [x for x in (await ops.stat(vms, "mem|host_demand")).values() if x > 0]
        fit_c = int(api["cpu"] // (sum(cs) / len(cs))) if cs else None
        fit_m = int(api["mem"] // (sum(ms) / len(ms))) if ms else None
        text = reply_of(mcp.ask("ops_query", f"{cname} 클러스터에 지금 사양으로 VM 을 몇 대 더 올릴 수 있어?"))
        rows = (md_tables(text) or [[]])[-1]
        rep.check(f"{cname} VMs that fit by CPU", fit_c, num(cell(rows, "CPU 기준", cname)),
                  ok=near(fit_c, num(cell(rows, "CPU 기준", cname)), 1), note="(demand moves between reads: +-1)")
        rep.check(f"{cname} VMs that fit by memory", fit_m, num(cell(rows, "메모리 기준", cname)),
                  ok=near(fit_m, num(cell(rows, "메모리 기준", cname)), 1))

    # 3. Datastore run-out: the named one, or the one Operations says fills first.
    stores = await ops.existing("Datastore", adapter="VMWARE")
    sids = [d["identifier"] for d in stores]
    days = await ops.stat(sids, "OnlineCapacityAnalytics|diskspace|total|timeRemaining") or \
        await ops.stat(sids, "OnlineCapacityAnalytics|timeRemaining")
    by_name = {d["resourceKey"]["name"]: d["identifier"] for d in stores}
    ds = datastore if datastore in by_name else (min(days, key=days.get) if days else None)
    ds = next((n for n, i in by_name.items() if i == ds), ds) if ds and ds not in by_name else ds
    if ds:
        text = reply_of(mcp.ask("ops_query", f"{ds} 데이터스토어 여유 공간이 언제쯤 소진될 것으로 예측돼?"))
        rows = (md_tables(text) or [[]])[-1]
        d = days.get(by_name[ds])
        shown = cell(rows, "남은 기간", ds)
        ok = (d is not None and shown is not None and
              (("1년 이상" in shown) if d >= 365 else near(d, num(shown), 0.5)))
        rep.check(f"{ds} time remaining (days)", d, shown, ok=ok, note="(365+ is shown as '1년 이상')")

    # 4. Trend: the cluster's memory usage over the last 24 hours, 5-minute samples.
    end = int(time.time() * 1000)
    got = await ops.get(f"/api/resources/{cid}/stats", statKey="mem|usage_average", begin=end - 86_400_000, end=end)
    xs = [x for v in got.get("values") or [] for s in (v.get("stat-list") or {}).get("stat") or []
          for x in s.get("data") or [] if isinstance(x, (int, float))][:400]
    if xs:
        text = reply_of(mcp.ask("ops_get_metric", f"{cname}의 지난 24시간 메모리 사용률 추이는?", cname))
        rows = (md_tables(text) or [[]])[0]
        for label, val, col in (("avg", sum(xs) / len(xs), "평균"), ("min", min(xs), "최소"), ("max", max(xs), "최대")):
            t = num(cell(rows, col))
            rep.check(f"{cname} memory usage 24h {label} (%)", round(val, 2), t, ok=near(val, t, 0.1),
                      note="(the two reads are seconds apart)")

    # 5. Alerts: active by severity, active CRITICAL, started in the last 24 hours.
    async def alerts(body):
        got = await ops.post("/api/alerts/query?page=0&pageSize=1000", body)
        return got.get("alerts") or []
    active = await alerts({"activeOnly": True})
    by = {}
    for a in active:
        by[a.get("alertLevel")] = by.get(a.get("alertLevel"), 0) + 1
    text = reply_of(mcp.ask("ops_query", "경보를 심각도별로 집계해줘"))
    tool_by = {m.group(1): int(m.group(2)) for m in re.finditer(r"(CRITICAL|IMMEDIATE|WARNING|INFORMATION) (\d+)건", text.split("\n")[0])}
    rep.check("active alerts by severity", dict(sorted(by.items())), dict(sorted(tool_by.items())),
              ok=all(abs(by.get(k, 0) - tool_by.get(k, 0)) <= 1 for k in set(by) | set(tool_by)))
    text = reply_of(mcp.ask("ops_query", "지금 활성화된 Critical 경보 보여줘"))
    crit_tool = 0 if "CRITICAL 알람 0건" in text else number(r"(\d+)건", text.split("\n")[0])
    rep.check("active CRITICAL alerts", by.get("CRITICAL", 0), crit_tool)
    day = await alerts({"activeOnly": False, "startTimeRange": {"startTime": end - 86_400_000, "endTime": end}})
    text = reply_of(mcp.ask("ops_query", "지난 24시간 새로 발생한 경보는?"))
    n_tool = number(r"알림\(Alerts\) (\d+)건", text)
    rep.check("alerts started in the last 24 hours", len(day), n_tool,
              ok=n_tool is not None and abs(n_tool - len(day)) <= 1, note="(+-1: an alert may start between the reads)")

    # 6. Rankings: network usage now (VMs that exist), CPU growth over 30 days.
    vm_all = await ops.existing("VirtualMachine", adapter="VMWARE")
    names = {v["identifier"]: v["resourceKey"]["name"] for v in vm_all}
    net = await ops.stat(list(names), "net|usage_average")
    if net:
        top = max(net, key=net.get)
        text = reply_of(mcp.ask("ops_top_n", "네트워크 사용량이 가장 많은 VM 5대는?"))
        rows = (md_tables(text) or [[]])[-1]
        first = next(iter(rows[0].values()), None) if rows else None
        rep.check("VM with the most network usage now", names[top], first,
                  note=f"(API {net[top]:.1f} KBps; a 5-minute sample can swap close neighbours)")
    got = await ops.post("/api/resources/stats/query",
                         {"resourceId": list(names), "statKey": ["cpu|usage_average"], "begin": end - 30 * 86_400_000,
                          "end": end, "rollUpType": "AVG", "intervalType": "DAYS", "intervalQuantifier": 1})
    change = {}
    for v in got.get("values") or []:
        for st in (v.get("stat-list") or {}).get("stat") or []:
            d = [x for x in st.get("data") or [] if isinstance(x, (int, float))]
            if len(d) >= 2:
                change[v.get("resourceId")] = d[-1] - d[0]
    if change:
        top = max(change, key=change.get)
        text = reply_of(mcp.ask("ops_top_n", "지난 30일 동안 CPU 사용률이 가장 많이 오른 VM 은?"))
        rows = (md_tables(text) or [[]])[-1]
        first = next(iter(rows[0].values()), None) if rows else None
        rep.check("VM whose CPU usage rose most in 30 days (existing VMs)", names[top], first,
                  note=f"(API change {change[top]:+.2f}%p)")


async def _main(only: str, cluster: str = "", datastore: str = "") -> int:
    rep = Report()
    config = FleetConfig.from_env()
    if not (config.ops_host and config.ops_user and config.ops_password):
        print("crosscheck: no Operations account (API_HOST/API_USER/API_PASSWORD or OPS_*) in the env file")
        return 2
    tree = OpsTree(config)
    mcp = Mcp()
    try:
        await tree.login()
        mcp.open()
        print(f"crosscheck: gateway {mcp.url} against Operations {config.ops_host} (read only)\n")
        ops = Ops(tree)
        for name, fn in (("vks", vks_checks), ("logs", logs_checks),
                         ("ops", lambda o, m, r: ops_checks(o, m, r, cluster, datastore))):
            if only and only != name:
                continue
            print(f"[{name}]")
            try:
                await fn(ops, mcp, rep)
            except Exception as exc:  # noqa: BLE001 - one area failing must not hide the other
                print(f"ERROR {name}: {type(exc).__name__}: {exc}")
                rep.fails += 1
            print()
    finally:
        mcp.close()
        await tree.aclose()
    print(f"{rep.passes} passed, {rep.fails} failed")
    return 1 if rep.fails else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="crosscheck", description=__doc__.split("\n\n")[0])
    ap.add_argument("--env-file", default="/etc/brcm-mcp/brcm-mcp.env")
    ap.add_argument("--only", choices=("vks", "logs", "ops"), default="")
    ap.add_argument("--cluster", default="", help="cluster to check (default: the first)")
    ap.add_argument("--datastore", default="", help="datastore to check (default: the one that fills first)")
    args = ap.parse_args(argv)
    if args.env_file:
        from .server import load_env_file
        load_env_file(args.env_file)
    return asyncio.run(_main(args.only, args.cluster, args.datastore))


if __name__ == "__main__":
    sys.exit(main())
