"""Legacy vCenters and named targets behind the gateway (targets.py, fleet.without_target_name; 159, 2026-11-17).

The virtual estate of the lab: the configured VCF 9.1 vCenter (mounted) and two legacy vCenters from
FLEET_LEGACY_VCENTERS, ks-vcs7 (vSphere 7.0.3) and ks-vcs8 (8.0.3), each answered by the REAL vCenter product code
(demo_dryrun's ToolService over its own fake clusters and hosts), behind the gateway's real middleware in compose()'s
order: hand-over -> every-environment fan-out -> fleet router. Operations, Logs and NSX are stand-ins that record what
they were asked: the point is what reaches them. What this cannot show: how a real 7.0/8.0 appliance answers the
vCenter 9 API the product speaks.

What main did on 159 with these sentences, and what they must do now:
- "ks-vcs7 클러스터 목록 보여줘" was not_found (the copy read ks-vcs7 as a VM): the name is taken out first.
- "ks-vcs7 vSAN 상태 보여줘" came back with VCF 9's vSAN state from Operations: never -- vCenter tools only.
- "ks-vcs7 최근 로그인 실패 기록 보여줘" (logs) searched the VCF Logs; "ks-vcs7 CPU 사용률 보여줘" (ops) was no_match.
- "전체 환경 클러스터 목록 보여줘" answered from the default vCenter alone.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import types
import unittest
from copy import deepcopy
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
from _clock import still  # noqa: E402 - the clock out of two answers compared
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
import test_incident as TI                                           # noqa: E402  (paths, demo_dryrun)
import test_gateway as G                                             # noqa: E402  (EnvCase for the compose test)

from brcm_mcp import fleet, handover, infra, ledger, notgreen, targets                           # noqa: E402
from brcm_mcp import targets as T                                    # noqa: E402
from vcenter_mcp import tools as vc_tools                            # noqa: E402

VC_DEMO = TI.VC_DEMO
ALL_Q = "전체 환경 클러스터 목록 보여줘"
SDDC = "sddc-a.rainbow.lab"
ENV = {"VC_HOST": "ks-vcs9-mgmt.rainbow.lab", "OPS_HOST": "ks-ops.rainbow.lab", "API_HOST": "",
       "BRCM_PRIMARY_PLATFORM": "vcf", "BRCM_INFRA_CHARS": "2800", "BRCM_TARGETS": "", "BRCM_TARGETS_CHARS": "",
       "BRCM_TARGETS_TIMEOUT": "", "BRCM_INFRA": "", "BRCM_LEGACY_UPGRADE": "", "BRCM_LEGACY_UPGRADE_TIMEOUT": "",
       "BRCM_LEGACY_UPGRADE_CHARS": ""}
# These tests pin the router's own head lines ("[대상(target): …]", "[기본 vCenter(…) 의 VM]") and what reaches each copy.
# The line that takes those head lines' place when several infrastructures are registered (infraline.py) is
# test_infra_line's, on the same lab; here it is off.
ENV["BRCM_INFRA_LINE"] = "off"
# A product's document answer (the shape vcenter_mcp/kb.py writes, handover.document_rank reads) and a hand-off to the
# documents (Operations' "documentation" topic): neither holds an environment's value (R705r2-2).
DOC_ANSWER = {"status": 200, "ok": True, "source": "kb", "headline": "KB 2150152 Add a vCenter Server adapter",
              "data": [{"title": "Add a vCenter Server adapter", "excerpt": "근거 일치도: ★★★ 1. Go to Integrations ..."}]}
DOC_HANDOFF = {"error": "not_available_yet", "topic": "documentation", "owner": "vCenter MCP (문서 검색)",
               "suggested_reply": "확인할 곳(Where to check): vCenter MCP (문서 검색). VCF Operations에 있는 이 정보: 0건(not in Operations)."}
CHIPS7 = ["ks-vcs7 호스트 목록 보여줘", "ks-vcs7 클러스터 목록 보여줘", "ks-vcs7 트리거된 알람 보여줘",
          "ks-vcs7 인프라 현황 보여줘"]


# The demo's VM list is one module-global list that every vCenter of the lab reads. A vCenter with its own inventory
# (vcenter(..., vcsa=…)) swaps it in for each of its calls, under one lock per event loop: the router probes two
# vCenters at once, and one must not read the other's inventory between two awaits.
_INVENTORY_LOCKS: dict = {}
BASE_VMS = [v for v in VC_DEMO.VMS if v["moid"] != "vm-9999"]


def vcsa_vm(name="ks-vcs7"):
    return dict(VC_DEMO.VMS[10], moid="vm-9999", name=name)


def _inventory_lock():
    loop = asyncio.get_running_loop()
    return _INVENTORY_LOCKS.setdefault(id(loop), asyncio.Lock())


def vcenter(tag, clusters, version, broken=None, slow=0.0, probe=None, vcsa=None):
    """vcenter_query (the real product over `clusters` [(name, hosts, status)], hosts and alarms renamed "<tag>-…")
    and vcenter_server_info. `calls` holds the (request, name) each vcenter_query got.

    `vcsa` gives this vCenter an inventory of its own: the demo's VMs, plus the VM `vcsa` names when it is a string
    (False: the demo's VMs only). As on 159: ks-vcs7's VCSA is a VM of VCF's default vCenter only (review R705r3-1)."""
    from fastmcp import FastMCP
    from vcenter_mcp.tools import next_into_note, slim_result
    svc = VC_DEMO.build(2800)

    def lean(result):
        # The lean server's last step (vcenter_mcp/server.py, _make_lean): `next` spelled out as finished lines in `note`
        # -- what the model reads on 159. Without it the tests saw a `note` no model gets (review R717-1).
        result = slim_result(result)
        cap = ((svc.config.kb_response_chars or svc.config.max_response_chars)
               if isinstance(result, dict) and result.get("source") == "kb" else svc.config.max_response_chars)
        on = os.getenv("VC_NEXT_IN_NOTE", "1").strip().lower() not in ("0", "false", "no", "off")
        return next_into_note(result, cap, svc.config.next_in_note and on)
    own = None if vcsa is None else BASE_VMS + ([vcsa_vm(vcsa)] if isinstance(vcsa, str) else [])
    inner, hosts, alarms = svc.vim.collect, svc.vim.collect_host_info, svc.vim.collect_triggered_alarms

    async def collect(kind, properties):
        if kind == "ClusterComputeResource" and "summary.numHosts" in properties:
            return [{"name": n, "_moid": f"domain-c{i}", "summary.numHosts": h, "host": [],
                     "summary.totalCpu": 57600 * h, "summary.totalMemory": h * 512 * 1024 ** 3,
                     "configuration.drsConfig": types.SimpleNamespace(enabled=True),
                     "configuration.dasConfig": types.SimpleNamespace(enabled=True),
                     "summary.overallStatus": st} for i, (n, h, st) in enumerate(clusters)]
        if kind == "HostSystem" and properties == ["name", "vm"]:
            return []
        return await inner(kind, properties)

    async def host_info():
        raw = await hosts()
        for r in raw["hosts"]:
            r["name"] = f"{tag}-{r['name']}"
        return raw

    async def triggered():
        return [dict(a, entity=f"{tag}-{a['entity']}") for a in await alarms()]
    inner_map = svc.vim.collect_map

    async def collect_map(kind, properties):
        # The host sweep's parents are this vCenter's clusters, as many hosts each as the cluster sweep says, the rest
        # lone hosts: both sweeps name the same clusters, so the topology drawn from them can be checked (review F9).
        got = await inner_map(kind, properties)
        if kind == "HostSystem":
            parents = [n for n, h, _ in clusters for _ in range(h)]
            for i, (_, entry) in enumerate(sorted(got.items())):
                entry["_cluster"] = parents[i] if i < len(parents) else entry["name"]
        return got
    svc.vim.collect, svc.vim.collect_host_info, svc.vim.collect_triggered_alarms = collect, host_info, triggered
    svc.vim.collect_map = collect_map
    m = FastMCP(tag)
    calls = []

    @m.tool(name="vcenter_query")
    async def vcenter_query(request: str, name: str = ""):
        calls.append((request, name))
        if broken:
            raise broken
        if slow:
            await asyncio.sleep(slow)
        if probe is not None and "[vm-topology-only]" in request:
            # A vCenter with no VM of that name ("no"), or one slow to say ("slow").
            if probe == "slow":
                await asyncio.sleep(3.0)
            return {"ok": True, "status": 200, "data": [], "error": "not_a_vm"}
        if own is None:
            return lean(await svc.query(request=request, name=name, limit=15))
        async with _inventory_lock():
            VC_DEMO.VMS[:] = own
            try:
                return lean(await svc.query(request=request, name=name, limit=15))
            finally:
                VC_DEMO.VMS[:] = BASE_VMS

    @m.tool(name="vcenter_server_info")
    async def vcenter_server_info():
        if broken:
            raise broken
        return {"vcenter": {"host": f"{tag}.rainbow.lab", "authenticated": True,
                            "appliance": {"version": version, "build": "24957454"}}}
    m.calls = calls
    m.svc = svc
    return m


def stand_in(tool, reply, answer=None):
    """A product tool that records its calls and answers `reply` (or the whole `answer`): the products that must not be
    asked, or whose answer's kind is the point (a document or a value, R705r2-2)."""
    from fastmcp import FastMCP
    m = FastMCP(tool)
    calls = []

    @m.tool(name=tool)
    async def query(request: str, name: str = ""):
        calls.append((request, name))
        return dict(answer) if answer is not None else {"status": "ok", "ok": True, "reply": reply}
    m.calls = calls
    return m


def legacy(host, server=None):
    dom = fleet.Domain(instance=fleet.LEGACY_INSTANCE, name=host.split(".")[0], kind=fleet.LEGACY_KIND,
                       vcenter=fleet.Account(host, "u", "p"))
    if getattr(server, "svc", None) is not None:
        # As the fleet starts a copy (fleet.py: VC_TURN_MEMORY_TARGET = the domain's key): its memory is its own in the
        # gateway's context box, not the mounted vCenter's.
        server.svc.turns.target = dom.key
    return fleet.Target(dom, servers={"vcenter": server} if server is not None else {})


class Lab:
    """The mounted VCF 9.1 vCenter, Operations/Logs/NSX stand-ins, and the fleet's targets, in compose()'s order."""

    def __init__(self, vc7=None, vc8=None, extra=(), sddc=False, vc9=None, ops=None, logs=None, nsx=None):
        from fastmcp import FastMCP
        forget_tool_caches()  # fastmcp's tool caches kept every lab built (#1118, _caches.py)
        from brcm_mcp.handover import make_middleware
        self.vc9 = vc9 or vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0")
        self.vc7 = vc7 or vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800")
        self.vc8 = vc8 or vcenter("vc8", [("legacy8-cl01", 2, "green"), ("legacy8-cl02", 4, "yellow")], "8.0.3.00400")
        self.ops = stand_in("ops_query", "VCF 9 Operations: vSAN 정상, CPU 41%", ops)
        self.logs = stand_in("logs_query", "VCF Logs: 0줄", logs)
        self.nsx = nsx or stand_in("nsx_query", "VCF 9 NSX 세그먼트 12개")
        self.targets = [legacy("ks-vcs7.rainbow.lab", self.vc7), legacy("ks-vcs8.rainbow.lab", self.vc8)] + list(extra)
        if sddc:
            # The default vCenter as an SDDC Manager's management domain, and one workload domain with a copy.
            self.wld = vcenter("wld", [("wld01-cl01", 5, "green")], "9.1.1.0")
            self.targets = [fleet.Target(fleet.Domain(SDDC, "ks-m01", "MANAGEMENT",
                                                      vcenter=fleet.Account("ks-vcs9-mgmt.rainbow.lab", "u", "p")),
                                         primary=True),
                            fleet.Target(fleet.Domain(SDDC, "ks-wld01", "VI",
                                                      vcenter=fleet.Account("ks-wld01-vc01.rainbow.lab", "u", "p")),
                                         servers={"vcenter": self.wld})] + self.targets
        self.parent = FastMCP("brcm")
        for m in (self.vc9, self.ops, self.logs, self.nsx):
            self.parent.mount(m)
        self.parent.add_middleware(make_middleware({"vcenter_query", "ops_query", "logs_query", "nsx_query"}))
        infra.configure(self.targets)
        T.configure(self.targets)
        self.parent.add_middleware(T.make_all_targets_middleware(self.targets))
        self.parent.add_middleware(fleet.make_fleet_middleware(self.targets))

    def ask(self, tool, request, **more):
        return json.loads(G.call_tool(self.parent, tool, dict(more, request=request)))

    def raw(self, tool, request, **more):
        return G.call_tool(self.parent, tool, dict(more, request=request))

    def asked_elsewhere(self):
        return self.ops.calls + self.logs.calls + self.nsx.calls


def asked(copy):
    """What a vCenter was asked, without the VM probes (the router's and the hand-over's "is it a VM?")."""
    return [c for c in copy.calls if "[vm-topology-only]" not in c[0]]


def head(out):
    # The router tags the first of reply / suggested_reply / headline the answer has.
    return out.get("reply") or out.get("suggested_reply") or out.get("headline") or ""


class Base(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ENV}
        for k, v in ENV.items():
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        infra._RELEASES.clear()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        infra.configure([])
        T.configure([])
        infra._RELEASES.clear()


class TestTheNameThatPickedTheTarget(Base):
    """The copy gets the sentence without the target's name (developer A, PR #597 comment)."""

    def test_the_159_sentence_lists_ks_vcs7s_clusters(self):
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs7 클러스터 목록 보여줘")
        self.assertNotIn("error", out, str(out)[:300])
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] 클러스터 1개 — 호스트 3대"), head(out))
        self.assertIn("legacy7-cl01", json.dumps(out, ensure_ascii=False))
        self.assertEqual(lab.vc7.calls, [("클러스터 목록 보여줘", "")])
        self.assertEqual(lab.vc9.calls, [])

    def test_the_ways_of_naming_it(self):
        for q in ("ks-vcs7 의 클러스터 목록", "ks-vcs7의 클러스터 목록", "ks-vcs7 에서 클러스터 목록 보여줘",
                  "ks-vcs7.rainbow.lab 클러스터 목록 보여줘", "legacy/ks-vcs7 클러스터 목록 보여줘",
                  "KS-VCS7 클러스터 목록 보여줘", "ks-vcs7: 클러스터 목록 보여줘"):
            with self.subTest(q=q):
                lab = Lab()
                out = lab.ask("vcenter_query", q)
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] 클러스터 1개"), head(out))
                self.assertNotIn("ks-vcs7", lab.vc7.calls[0][0].lower())

    def test_ks_vcs8_hosts_still_answer_and_are_ks_vcs8s(self):
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs8 호스트 목록 보여줘")
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs8] 호스트 4대"), head(out))
        self.assertIn("vc8-esx08", json.dumps(out, ensure_ascii=False))
        self.assertNotIn("vc9-esx", json.dumps(out, ensure_ascii=False))

    def test_the_name_in_the_object_slot_is_not_sent_as_an_object(self):
        lab = Lab()
        out = lab.ask("vcenter_query", "클러스터 목록 보여줘", name="ks-vcs7")
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] 클러스터 1개"), head(out))
        self.assertEqual(lab.vc7.calls, [("클러스터 목록 보여줘", "")])

    def test_the_same_name_twice_strips_only_the_first(self):
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 의 ks-vcs7 VM 상태", name="ks-vcs7")
        # The second mention is a VM of that name, and so is `name`: both reach the copy.
        self.assertEqual(lab.vc7.calls, [("ks-vcs7 VM 상태", "ks-vcs7")])

    def test_without_target_name(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        cut = fleet.without_target_name
        self.assertEqual(cut(t7, "ks-vcs7 의 legacy7-cl01 클러스터 정보"), "legacy7-cl01 클러스터 정보")
        self.assertEqual(cut(t7, "ks-vcs7 의 ks-vcs7 VM 상태"), "ks-vcs7 VM 상태")
        self.assertEqual(cut(t7, "ks-vcs70 클러스터"), "ks-vcs70 클러스터")              # whole names only
        self.assertEqual(cut(t7, "ks-vcs7 에러 로그"), "에러 로그")                      # 에러 is no particle
        self.assertEqual(cut(t7, "ks-vcs7에서 VM 목록"), "VM 목록")
        self.assertEqual(cut(t7, "ks-vcs7.rainbow.lab 에 있는 VM"), "VM")
        self.assertEqual(cut(t7, "ks-vcs7"), "")

    def test_an_sddc_domain_is_stripped_too(self):
        lab = Lab(sddc=True)
        out = lab.ask("vcenter_query", "ks-wld01 클러스터 목록 보여줘")
        self.assertTrue(head(out).startswith("[대상(target): sddc-a/ks-wld01] 클러스터 1개 — 호스트 5대"), head(out))
        self.assertEqual(lab.wld.calls, [("클러스터 목록 보여줘", "")])
        # An SDDC domain is VCF: Operations is its own, and a sentence naming it reaches Operations as before.
        lab.ask("ops_query", "ks-wld01 CPU 사용률 보여줘")
        self.assertEqual(lab.ops.calls, [("ks-wld01 CPU 사용률 보여줘", "")])

    def test_the_default_domain_is_asked_as_before(self):
        # The mounted vCenter is not a copy: what it gets is unchanged (the router's primary path).
        lab = Lab(sddc=True)
        lab.ask("vcenter_query", "ks-m01 클러스터 목록 보여줘")
        self.assertEqual(lab.vc9.calls, [("ks-m01 클러스터 목록 보여줘", "")])

    def test_the_default_domains_name_is_no_place_that_is_missing(self):
        # vCenter does not know the domain's name: it says that it was not applied, and the gateway takes that out -- the whole vCenter is
        # what was asked for. No other name's, a cluster's with the domain's at its head least of all.
        from vcenter_mcp import vm_scope
        self.assertEqual(fleet._PLACE_NOTE.sub("", f"전체. {vm_scope.not_applied('ks-m01', False)}"), "전체.")
        self.assertEqual(fleet._PLACE_NOTE.sub("", f"전체. {vm_scope.not_applied('ks-m01', False, ('폴더',))}"), "전체.")
        for q, plain in (("ks-m01 의 VM 목록", "VM 목록"), ("ks-m01 에서 꺼진 VM 목록", "꺼진 VM 목록"), ("ks-m01 도메인의 꺼진 VM", "꺼진 VM 목록"), ("ks-m01 의 꺼진 VM 몇 대야?", "꺼진 VM 몇 대야?"),
                         ("ks-vcs9-mgmt 의 꺼진 VM", "꺼진 VM 목록"), ("ks-vcs9-mgmt.rainbow.lab 에서 메모리 16GB 이상인 VM", "메모리 16GB 이상인 VM")):
            lab = Lab(sddc=True)
            self.assertEqual(lab.ask("vcenter_query", q)["headline"], Lab(sddc=True).ask("vcenter_query", plain)["headline"], q)
            self.assertEqual(asked(lab.vc9), [(q, "")])
        # The name lifted into `name`, as models do.
        for q, name, plain in (("ks-m01 에서 꺼진 VM 목록", "ks-m01", "꺼진 VM 목록"), ("ks-m01 의 꺼진 VM", "KS-M01", "꺼진 VM 목록"), ("ks-m01 VM 목록", "ks-m01", "VM 목록"),
                               ("VM 목록", "ks-m01", "VM 목록"), ("ks-m01 의 VM 몇 대야?", "ks-m01", "VM 몇 대야?")):
            lab = Lab(sddc=True)
            self.assertEqual(lab.ask("vcenter_query", q, name=name)["headline"], Lab(sddc=True).ask("vcenter_query", plain)["headline"], q)
            self.assertEqual(asked(lab.vc9), [(q, "")])                 # once: an answer asked for and dropped came out as "나머지"
        self.assertIsNone(Lab(sddc=True).ask("vcenter_query", "ks-m01 VM 몇 대야?", name="ks-m01").get("error"))
        for q, name in (("ks-m02 의 꺼진 VM 목록", "ks-m02"), ("ks-m01 전원 상태", "ks-m01"), ("ks-m01 VM 상세 정보", "ks-m01")):
            lab = Lab(sddc=True)
            self.assertEqual(lab.ask("vcenter_query", q, name=name)["error"], "not_found", q)
            self.assertEqual(asked(lab.vc9), [(q, name)])               # an answer asked for and dropped would change the conversation
        # The vCenter's own VM has the vCenter's name: "VM 상태" of it is that one's, and the whole list came (code review of 894f3e42).
        for q in ("VM 상태 보여줘", "VM 상태", "가상머신 상태 알려줘", "켜진 VM이야?", "VM 메모리 16GB 이상이야?", "VM 메모리가 8GB 미만인가?", "켜진 VM 인지 알려줘", "꺼진 VM 인지 확인해줘"):
            lab = Lab(sddc=True)
            lab.ask("vcenter_query", q, name="ks-vcs9-mgmt")
            self.assertEqual(asked(lab.vc9), [(q, "ks-vcs9-mgmt")])
        # A cluster's note beside the domain's own name stays: only its own is taken out.
        from brcm_mcp.handover import as_result, result_payload
        both = {"ok": True, "headline": f"전체. {vm_scope.not_applied('ks-m01', False)} {vm_scope.not_applied('ks-m01-cl01', False)}"}
        cleaned = fleet.without_own_name_note(as_result(both), Lab(sddc=True).targets[0])
        self.assertEqual(result_payload(cleaned)["headline"], f"전체. {vm_scope.not_applied('ks-m01-cl01', False)}")
        self.assertIn("'ks-m02' 은(는) 이름을 찾지 못해", Lab(sddc=True).ask("vcenter_query", "ks-m02 의 꺼진 VM 목록")["headline"])
        self.assertIn("'ks-m01-cl01' 은(는) 이름을 찾지 못해", Lab(sddc=True).ask("vcenter_query", "ks-m01-cl01 에서 꺼진 VM 목록")["headline"])


class TestABareNameIsTheInfrastructuresSummary(Base):
    """A's exception (a): nothing left, or only 상세 정보/정보/상태/현황/요약 -- infra.py's one-infrastructure answer."""

    def test_the_159_sentence(self):
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs7 상세 정보")
        self.assertEqual(out["used"]["source"], "gateway-infra", str(out)[:300])
        self.assertEqual(out["used"]["infra"], "ks-vcs7.rainbow.lab")
        self.assertEqual(out["used"]["asked_as"], "summary of legacy/ks-vcs7")
        self.assertIn("vSphere 7.0", out["reply"])
        self.assertNotIn("ks-mgmt-cl01", out["reply"])                  # nothing of the default vCenter
        self.assertNotIn(("ks-vcs7 상세 정보", ""), lab.vc7.calls)       # the sentence itself never reached the copy
        # A legacy infrastructure's summary carries its topology (infratopo, the admin 11-17) above the headline and
        # the tables (11-17 11:29), under nothing but the line that says no VM of the name was found (re-QA 605-45).
        lines = out["reply"].split("\n")
        self.assertTrue(lines[0].startswith("'ks-vcs7' 이라는 VM 은"), lines[0])
        self.assertEqual(lines[1], "")
        self.assertTrue(lines[2].startswith("**ks-vcs7.rainbow.lab 인프라 토폴로지** — vSphere 7.0, vCenter → 데이터센터 → 클러스터 → 호스트"),
                        lines[2])
        self.assertLess(out["reply"].index("```mermaid"), out["reply"].index("**ks-vcs7.rainbow.lab 인프라 현황**"))
        # The picture is ks-vcs7's: its cluster with its three hosts, its fourth host outside any cluster.
        for line in ("n2([데이터센터: rainbow-dc])", "n3(클러스터: legacy7-cl01)", "n4[호스트: esx08.rainbow.lab]",
                     "n5[호스트: esx09.rainbow.lab]", "n6[호스트: esx10.rainbow.lab]", "n7[호스트: esx11.rainbow.lab · 단독]",
                     "n2==>n3", "n2-->n7", "n3-->n4", "n3-->n5", "n3-->n6"):
            self.assertIn(f"\n{line}\n", out["reply"], line)
        self.assertLess(out["reply"].index("**ks-vcs7.rainbow.lab 인프라 현황**"), out["reply"].index("**① vCenter**"))
        self.assertIn(("클러스터별 호스트 목록 보여줘", ""), lab.vc7.calls)

    def test_r1_the_summary_is_within_the_cap_at_every_cap(self):
        """#710 re-check R1: the hand-over added used.asked_as and used.vm_check after build() had fitted the answer --
        "ks-vcs7" was 2,839 chars at 2,800 with nine empty clusters beside legacy7-cl01. They are now measured with the
        answer. At every cap from 600 to 2800 (step 4): within the cap, or no bigger than main's smallest answer where
        no shape fits; and where the answer as main sends it (BRCM_INFRA_TOPOLOGY=off -- main's code path) fits, the
        answer under the topology is that, to the byte."""
        from unittest import mock
        from brcm_mcp.vmtopo import wire_len
        vc7 = vcenter("vc7", [("legacy7-cl01", 3, "green")] + [(f"empty-cl{i:02d}", 0, "green") for i in range(10)],
                      "7.0.3.01800")
        lab = Lab(vc7=vc7)
        fits = 0
        for q in ("ks-vcs7", "ks-vcs7 상세 정보"):
            for cap in range(600, 2801, 4):
                with mock.patch.dict(os.environ, {"BRCM_INFRA_CHARS": str(cap)}):
                    on = lab.ask("vcenter_query", q)
                    with mock.patch.dict(os.environ, {"BRCM_INFRA_TOPOLOGY": "off"}):
                        off = lab.ask("vcenter_query", q)
                self.assertEqual(on["used"]["asked_as"], "summary of legacy/ks-vcs7", cap)
                self.assertLessEqual(wire_len(on), max(cap, wire_len(off)), (q, cap))
                self.assertNotIn("인프라 토폴로지**", off["reply"], cap)
                if wire_len(off) <= cap:
                    fits += 1
                    self.assertLessEqual(wire_len(on), cap, (q, cap))
                    top = on["reply"].split("\n\n", 1)
                    rest = top[1].split("\n\n", 1)[1] if "인프라 토폴로지**" in top[1].split("\n", 1)[0] else top[1]
                    self.assertEqual(f"{top[0]}\n\n{rest}", off["reply"], (q, cap))
                    self.assertEqual({k: v for k, v in on["used"].items() if k != "topology"}, off["used"], (q, cap))
        self.assertGreater(fits, 800)

    def test_the_topology_chips_reach_the_copy(self):
        """The chip that draws the topology alone, and the table chip of its counts-only line (#710 review F2), are
        that legacy vCenter's: the copy is asked, the default vCenter is not."""
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs7.rainbow.lab 인프라 토폴로지 보여줘")
        self.assertEqual((out["used"]["view"], out["used"]["infra"]), ("topology", "ks-vcs7.rainbow.lab"))
        self.assertIn("n3(클러스터: legacy7-cl01)", out["reply"])
        lab.vc7.calls.clear()
        lab.vc9.calls.clear()
        table = lab.ask("vcenter_query", "ks-vcs7.rainbow.lab 클러스터별 호스트 목록 보여줘")
        self.assertEqual(lab.vc7.calls, [("클러스터별 호스트 목록 보여줘", "")])
        self.assertEqual(lab.vc9.calls, [])
        self.assertIn("| legacy7-cl01 | 3 |", json.dumps(table, ensure_ascii=False))

    def test_it_is_the_chips_answer(self):
        a = Lab().ask("vcenter_query", "ks-vcs7 상세 정보")
        b = Lab().ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
        line = "'ks-vcs7' 이라는 VM 은 ks-vcs7·기본 vCenter 에서 찾지 못해 ks-vcs7.rainbow.lab 인프라 현황으로 답합니다."
        self.assertEqual(a["reply"], f"{line}\n\n{b['reply']}")
        self.assertEqual(a["used"]["vm_check"], {"legacy/ks-vcs7": "no", "default": "no"})

    def test_the_other_summary_words(self):
        for q, name in (("ks-vcs7", ""), ("ks-vcs7 정보", ""), ("ks-vcs7 상세 정보 보여줘", ""),
                        ("상세 정보", "ks-vcs7"), ("ks-vcs7 상세 정보", "ks-vcs7")):
            with self.subTest(q=q, name=name):
                out = Lab().ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertEqual((out.get("used") or {}).get("infra"), "ks-vcs7.rainbow.lab", str(out)[:200])

    def test_a_word_of_state_with_no_vm_of_the_name_is_the_infrastructure(self):
        # The admin's decision (11-17, R705-4): a VM of that name first; there is none here.
        for q in ("ks-vcs7 상태 보여줘", "ks-vcs7 현황 보여줘", "ks-vcs7 현황"):
            with self.subTest(q=q):
                out = Lab().ask("vcenter_query", q)
                self.assertEqual(out["used"]["infra"], "ks-vcs7.rainbow.lab", str(out)[:200])
                self.assertTrue(out["reply"].startswith("'ks-vcs7' 이라는 VM 은"), out["reply"][:80])

    def test_summary_and_overview_go_as_the_sentence_was(self):
        for q in ("ks-vcs7 요약 알려줘", "ks-vcs7 개요"):
            with self.subTest(q=q):
                lab = Lab()
                out = lab.ask("vcenter_query", q)
                self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-infra", q)
                self.assertEqual(lab.vc7.calls, [(q, "")])

    def test_more_than_the_summary_words_is_the_copys_question(self):
        for q, name in (("ks-vcs7 VM 상세 정보", ""), ("ks-vcs7 호스트 상태", ""), ("ks-vcs7 상세 정보", "web01")):
            with self.subTest(q=q, name=name):
                lab = Lab()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-infra", q)
                # One question to the copy; a VM word beside the name is asked of the inventories first (R705r2-1).
                self.assertEqual(len(asked(lab.vc7)), 1)

    def test_an_sddc_domains_bare_name_is_its_instances_summary(self):
        lab = Lab(sddc=True)
        out = lab.ask("vcenter_query", "ks-wld01 상세 정보")
        self.assertEqual(out["used"]["infra"], SDDC, str(out)[:300])
        self.assertIn("ks-wld01", out["reply"])
        self.assertIn("ks-m01", out["reply"])                           # the instance's two domains

    def test_a_vcf_instances_summary_keeps_the_notice_first_and_the_topology_line_right_under_it(self):
        """The admin, 11-17 14:10: a VCF infrastructure's answer has its topology on top -- under nothing but the line
        that says the answer is not what was asked. Operations here is a stand-in with no picture and the instance has
        two vCenters, so the topology is the one line that says why; the tables are the BRCM_INFRA_FLEET=off answer's."""
        os.environ["BRCM_INFRA_FLEET"] = "off"
        try:
            before = Lab(sddc=True).ask("vcenter_query", "ks-wld01 상세 정보")
        finally:
            del os.environ["BRCM_INFRA_FLEET"]
        lab = Lab(sddc=True)
        out = lab.ask("vcenter_query", "ks-wld01 상세 정보")
        lines = out["reply"].split("\n")
        self.assertEqual(lines[0], before["reply"].split("\n")[0])
        self.assertTrue(lines[0].startswith("'ks-wld01' 이라는 VM 은 "), lines[0])
        self.assertEqual(lines[2], f"**{SDDC} 인프라 토폴로지** — VCF 9.x, 플릿 구성도를 읽지 못함: Operations 답에 플릿 구성도가 없음. "
                                   "항목별 현황은 아래.")
        self.assertEqual("\n".join(lines[:2] + lines[4:]), before["reply"])
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("failed", "no chart"))
        self.assertEqual(out["used"]["asked_as"], before["used"]["asked_as"])
        # Operations was asked the fleet answer and its alerts, nothing else; nothing of it is in the reply.
        self.assertEqual([q for q, _ in lab.ops.calls], [infra.infrafleet.ALERTS_REQUEST, infra.infrafleet.REQUEST])
        self.assertNotIn("VCF 9 Operations", out["reply"])

    def test_without_an_sddc_manager_operations_is_asked_and_what_it_did_is_what_is_said(self):
        """R716-1: the mounted vCenter with no fleet domain of its own (the VCF named by the Operations host). Its
        answer asked Operations nothing and said "Operations 조회 실패". Operations is asked; this stand-in answers
        without a picture, and that is the reason given."""
        lab = Lab(sddc=False)
        out = lab.ask("vcenter_query", "VCF 환경만 보여줘")
        self.assertEqual([q for q, _ in lab.ops.calls], [infra.infrafleet.ALERTS_REQUEST, infra.infrafleet.REQUEST])
        self.assertEqual((out["used"]["topology"], out["used"]["fleet"]), ("drawn", "no chart"))
        self.assertIn("플릿 구성도 대신 vCenter 의 토폴로지: Operations 답에 플릿 구성도가 없음.", out["reply"].split("\n")[0])
        self.assertNotIn("조회 실패", out["reply"])
        # "VCF 인프라 현황" there: Operations answered, with no picture to lay over the tables -- its answer, as on main.
        lab = Lab(sddc=False)
        self.assertEqual(lab.ask("ops_query", "VCF 인프라 현황 보여줘")["reply"], "VCF 9 Operations: vSAN 정상, CPU 41%")

    def test_with_the_overview_off_the_copy_answers_the_sentence(self):
        os.environ["BRCM_INFRA"] = "off"
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 상세 정보")
        self.assertEqual(lab.vc7.calls, [("상세 정보", "")])


class TestLegacyUsesVcenterToolsOnly(Base):
    """A's point 1: a legacy vCenter is asked of vCenter tools only; no other product is called for it."""

    def refused(self, out, name="ks-vcs7"):
        self.assertEqual(out.get("error"), "legacy_vcenter_only", str(out)[:300])
        self.assertTrue(out["reply"].startswith(f"'{name}' 은 레거시 vCenter 로 등록돼 있어 vCenter 도구로만 조회합니다."),
                        out["reply"])
        self.assertEqual(out["next"], [c.replace("ks-vcs7", name) for c in CHIPS7])

    def test_ops_cpu(self):
        lab = Lab()
        self.refused(lab.ask("ops_query", "ks-vcs7 CPU 사용률 보여줘"))
        self.assertEqual(lab.asked_elsewhere() + lab.vc7.calls + lab.vc9.calls, [])

    def test_logs_login_failures(self):
        lab = Lab()
        out = lab.ask("logs_query", "ks-vcs7 최근 로그인 실패 기록 보여줘")
        self.refused(out)
        self.assertIn("VCF Operations for Logs", out["reply"])
        self.assertNotIn("0줄", out["reply"])
        self.assertEqual(lab.asked_elsewhere(), [])

    def test_nsx_segments_still_refused(self):
        lab = Lab()
        out = lab.ask("nsx_query", "ks-vcs8 세그먼트 목록")
        self.refused(out, "ks-vcs8")
        self.assertIn("레거시 vCenter 에는 NSX 가 없음", out["suggested_reply"])
        self.assertEqual(lab.asked_elsewhere(), [])

    def test_the_vsan_hand_over_does_not_answer_with_vcf(self):
        # 159: vCenter refused "vSAN 상태" as Operations', the hand-over asked ops_query, and VCF 9's vSAN was the answer.
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs7 vSAN 상태 보여줘")
        self.refused(out)
        self.assertEqual(out["used"]["handed_to"], "ops_query")
        self.assertIn("vCenter 가 VCF Operations(ops_query)에 넘기는 질문", out["reply"])
        self.assertEqual(lab.ops.calls, [])
        self.assertNotIn("VCF 9 Operations", json.dumps(out, ensure_ascii=False))
        self.assertEqual(lab.vc7.calls, [("vSAN 상태 보여줘", "")])     # ks-vcs7's own vCenter was asked first

    def test_cpu_on_vcenter_query_is_the_same_refusal(self):
        lab = Lab()
        self.refused(lab.ask("vcenter_query", "ks-vcs7 CPU 사용률 보여줘"))
        self.assertEqual(lab.ops.calls, [])

    def test_login_failures_on_vcenter_query_stay_with_its_vcenter(self):
        # The hand-over's route to logs_query is dropped; ks-vcs7's own vCenter answers what it can (its events).
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs7 최근 로그인 실패 기록 보여줘")
        self.assertEqual(lab.logs.calls, [])
        self.assertEqual(lab.vc7.calls[0][0], "최근 로그인 실패 기록 보여줘")
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7]"), head(out))

    def test_the_merged_cause_analysis_asks_no_other_product(self):
        for tool in ("vcenter_query", "ops_query", "logs_query"):
            with self.subTest(tool=tool):
                lab = Lab()
                out = lab.ask(tool, "ks-vcs7 응답없음 원인 분석해줘")
                self.assertEqual(lab.asked_elsewhere(), [])
                text = json.dumps(out, ensure_ascii=False)
                self.assertNotIn("VCF 9 Operations", text)
                self.assertNotIn("VCF 9 NSX", text)
                # Since 11-17 (the admin) the upgrade guidance, from every tool (TestLegacyCauseIsUpgradeGuidance).
                self.assertEqual(out.get("error"), "legacy_cause_upgrade")

    def test_the_merged_cause_analysis_with_the_guidance_off_is_mains(self):
        os.environ["BRCM_LEGACY_UPGRADE"] = "off"
        try:
            for tool in ("vcenter_query", "ops_query", "logs_query"):
                with self.subTest(tool=tool):
                    lab = Lab()
                    out = lab.ask(tool, "ks-vcs7 응답없음 원인 분석해줘")
                    self.assertEqual(lab.asked_elsewhere(), [])
                    self.assertNotIn("VCF 9", json.dumps(out, ensure_ascii=False))
                    if tool != "vcenter_query":
                        self.assertEqual(out.get("error"), "legacy_vcenter_only")
        finally:
            os.environ.pop("BRCM_LEGACY_UPGRADE", None)

    def test_the_name_argument_names_it_too(self):
        lab = Lab()
        self.refused(lab.ask("ops_query", "CPU 사용률 보여줘", name="ks-vcs7"))
        self.assertEqual(lab.ops.calls, [])

    def test_the_version_once_read_is_said(self):
        lab = Lab()
        lab.ask("vcenter_query", "VMware 인프라 현황 보여줘")              # the list reads every vcenter_server_info
        out = lab.ask("ops_query", "ks-vcs7 CPU 사용률 보여줘")
        self.assertTrue(out["reply"].startswith("'ks-vcs7' 은 vSphere 7.0 인프라(레거시 vCenter)로 등록돼 있어 "
                                                "vCenter 도구로만 조회합니다."), out["reply"])
        self.assertEqual(lab.ops.calls, [])

    def test_the_chips_reach_its_vcenter(self):
        lab = Lab()
        for chip in CHIPS7[:3]:
            with self.subTest(chip=chip):
                out = lab.ask("vcenter_query", chip)
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7]"), head(out))
                self.assertNotIn("error", out)
        out = lab.ask("vcenter_query", CHIPS7[3])
        self.assertEqual(out["used"]["infra"], "ks-vcs7.rainbow.lab")

    def test_its_infrastructure_overview_is_answered_from_any_query_tool(self):
        lab = Lab()
        out = lab.ask("ops_query", "ks-vcs7 인프라 현황 보여줘")
        self.assertEqual(out["used"]["infra"], "ks-vcs7.rainbow.lab")
        self.assertEqual(lab.ops.calls, [])

    def test_the_fleet_router_is_the_last_door(self):
        # Without the hand-over's gate (a route that reaches Operations some other way): the router refuses too.
        from fastmcp import FastMCP
        lab = Lab()
        parent = FastMCP("router-only")
        parent.mount(lab.ops)
        parent.mount(lab.logs)
        parent.add_middleware(fleet.make_fleet_middleware(lab.targets))
        for tool in ("ops_query", "logs_query"):
            out = json.loads(G.call_tool(parent, tool, {"request": "ks-vcs7 vSAN 상태 보여줘"}))
            self.assertEqual(out.get("error"), "legacy_vcenter_only", tool)
        self.assertEqual(lab.asked_elsewhere(), [])

    def test_neighbours_that_must_not_change(self):
        lab = Lab()
        for tool, q in (("ops_query", "CPU 사용률 보여줘"), ("ops_query", "ks-vcs70 CPU 사용률 보여줘"),
                        ("logs_query", "최근 로그인 실패 기록 보여줘"), ("nsx_query", "세그먼트 목록 보여줘")):
            with self.subTest(tool=tool, q=q):
                out = lab.ask(tool, q)
                self.assertNotEqual(out.get("error"), "legacy_vcenter_only", q)
        self.assertIn(("CPU 사용률 보여줘", ""), lab.ops.calls)
        self.assertIn(("ks-vcs70 CPU 사용률 보여줘", ""), lab.ops.calls)
        self.assertEqual(len(lab.logs.calls), 1)
        self.assertEqual(len(lab.nsx.calls), 1)
        # vSAN with no target is still handed over to Operations, as on main.
        lab.ask("vcenter_query", "vSAN 상태 보여줘")
        self.assertIn(("vSAN 상태 보여줘", ""), lab.ops.calls)

    def test_a_legacy_vcenter_that_is_the_mounted_one_is_left_alone(self):
        # Its Operations and Logs are the ones this env was set up beside (a legacy primary): not refused.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        mounted = fleet.Target(fleet.Domain(fleet.LEGACY_INSTANCE, "ks-vcs9-mgmt", fleet.LEGACY_KIND,
                                            vcenter=fleet.Account("ks-vcs9-mgmt.rainbow.lab", "u", "p")), primary=True)
        ops = stand_in("ops_query", "ops")
        parent = FastMCP("p")
        parent.mount(ops)
        parent.add_middleware(make_middleware({"ops_query"}))
        T.configure([mounted])
        parent.add_middleware(fleet.make_fleet_middleware([mounted]))
        G.call_tool(parent, "ops_query", {"request": "ks-vcs9-mgmt CPU 사용률 보여줘"})
        self.assertEqual(len(ops.calls), 1)


class TestAVmOfOperationsTableWithALegacyName(Base):
    """158 12-28: "VM 메모리 사용률 상위 5개" of Operations held the VM ks-vcs7 (that vCenter's appliance is a VM of VCF's), and the question Operations offered under
    the table was refused as one about the legacy vCenter ks-vcs7."""
    TOP5, CHIP = "VM 메모리 사용률 상위 5개", "ks-vcs7의 지난 24시간 메모리 사용률 추이는?"

    def last(self, *turns, kind="VirtualMachine", word="VM", first="ks-vcs7", chip=True):
        table = f"{word} 메모리 사용률 현재(current) 상위 2개입니다.\n\n| 이름(Name) | 현재(current) |\n|---|---|\n| {first} | 90.0 |\n| web-01 | 80.0 |"
        box = Lab(ops={"status": "ok", "ok": True, "reply": table, "used": {"op_id": "post_suite_api_api_resources_stats_latest_query", "resourceKind": kind},
                       "next": [f"{first}의 지난 24시간 메모리 사용률 추이는? (memory usage trend, last 24 hours)"] * chip + ["VM 메모리 사용률 지난 7일 추이는?"]})
        for tool, request, more in turns:
            count = len(box.ops.calls)
            out = box.ask(tool, request, **more)
        return out, box.ops.calls[count:]

    def test_its_own_question_is_asked_of_operations(self):
        top = ("ops_query", self.TOP5, {})
        for turns in ((top, ("ops_query", self.CHIP, {})), (top, ("ops_query", self.CHIP, {"name": "ks-vcs7"})), (top, ("vcenter_query", self.CHIP, {})),
                      (top, ("ops_query", self.CHIP + " (memory usage trend, last 24 hours)", {})), (top, ("ops_query", self.CHIP, {}), ("ops_query", self.CHIP, {}))):
            out, calls = self.last(*turns)
            self.assertEqual(calls, [(turns[-1][1], "")], turns)
            self.assertTrue(head(out).startswith("앞 표의 VM ks-vcs7 로 읽었습니다(같은 이름의 레거시 vCenter 가 아님). VM 메모리"), head(out))

    def test_anything_else_with_the_name_is_refused_as_before(self):
        top = ("ops_query", self.TOP5, {})
        chip = ("ops_query", self.CHIP, {})
        for turns, how in (((chip,), {}), ((top, chip), {"first": "db-01"}), ((top, chip), {"chip": False}), ((top, chip), {"kind": "HostSystem", "word": "호스트"}),
                           ((top, ("vcenter_query", "VM 목록", {}), chip), {}), ((top, ("vcenter_query", "호스트 목록", {}), chip), {}), ((top, ("logs_query", self.CHIP, {})), {}),
                           ((top, ("ops_query", self.CHIP, {"name": "web-01"})), {}),
                           *(((top, ("ops_query", q, {})), {}) for q in ("ks-vcs7의 지난 24시간 CPU 사용률 추이는?", "ks-vcs7의 지난 7일 메모리 사용률 추이는?", "ks-vcs7 메모리 사용률", "ks-vcs7 vSAN 상태", "ks-vcs7 알림 보여줘",
                                                                         "ks-vcs7의 지난 24시간 메모리 사용률 추이는? ks-vcs8 도", "ks-vcs7 VM CPU 사용률"))):
            out, calls = self.last(*turns, **how)
            self.assertEqual((out.get("error"), calls), ("legacy_vcenter_only", []), (turns, how))
        with mock.patch.dict(os.environ, {"BRCM_ROW_PICK": "off"}):
            self.assertEqual(self.last(top, chip)[0].get("error"), "legacy_vcenter_only")


class TestNothingLeftOfAnotherDomainsList(Base):
    """G-70 of #1195: "나머지" after "ks-wld01 호스트 목록" had nothing left, and offered "호스트 목록 보여줘", which is the default vCenter's."""

    def chips(self, *turns):
        done = {"status": 200, "ok": True, "data": [], "redirect": "other_tool", "suggested_reply": "이어서 보여줄 내용이 없습니다.",
                "note": "If another tool (vcenter_query) answered the previous question, call that tool ONCE", "used": {"source": "paging"}}
        box = Lab(sddc=True, nsx=stand_in("nsx_query", "", done))
        for q in turns:
            out = box.ask("vcenter_query", q)
        self.assertTrue(out["reply"].startswith("이어서 보여줄 내용이 없습니다."), out)
        return out.get("next", [])

    def test_the_chips_name_the_domain(self):
        named = ["ks-wld01 의 VM 목록 보여줘", "ks-wld01 데이터스토어 목록 보여줘", "ks-wld01 호스트 목록 보여줘"]
        bare = ["VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록 보여줘"]
        for turns, want in ((("ks-wld01 호스트 목록", "나머지"), named), (("ks-wld01 호스트 목록", "나머지", "나머지 보여줘"), named), (("호스트 목록", "나머지"), bare),
                            (("ks-wld01 호스트 목록", "호스트 목록", "나머지"), bare)):
            self.assertEqual(self.chips(*turns), want, turns)
        with mock.patch.dict(os.environ, {"BRCM_STARTER_CHIPS": "off"}):
            self.assertFalse(any("목록" in c for c in self.chips("ks-wld01 호스트 목록", "나머지")))


class TestEveryEnvironment(Base):
    """A's point 3: "전체 환경 …" with no target named -- every vCenter, a section each, nothing summed."""

    def test_the_three_environments_answer_in_one_reply(self):
        lab = Lab()
        out = lab.ask("vcenter_query", ALL_Q)
        reply = out["reply"]
        self.assertIn("등록된 대상 3곳에 물음(asked 3 targets): 3곳이 답함", reply)
        self.assertIn("[대상(target): 기본(configured) · VCF 9.x] 클러스터 1개 — 호스트 4대", reply)
        self.assertIn("[대상(target): legacy/ks-vcs7 · vSphere 7.0] 클러스터 1개 — 호스트 3대", reply)
        self.assertIn("[대상(target): legacy/ks-vcs8 · vSphere 8.0] 클러스터 2개 — 호스트 6대", reply)
        for name in ("ks-mgmt-cl01", "legacy7-cl01", "legacy8-cl01", "legacy8-cl02"):
            self.assertIn(f"| {name} |", reply)
        self.assertLess(reply.index("기본(configured)"), reply.index("legacy/ks-vcs7"))
        self.assertLess(reply.index("legacy/ks-vcs7"), reply.index("legacy/ks-vcs8"))
        self.assertEqual(out["used"]["answered"], ["기본(configured)", "legacy/ks-vcs7", "legacy/ks-vcs8"])
        self.assertIn(T.NOT_SUMMED, reply)
        self.assertNotIn("호스트 13대", reply)                           # 4 + 3 + 6: never added up
        self.assertLessEqual(T._wire_len(out), 2800)
        # Each vCenter got the question without the words for all.
        self.assertEqual([c[0] for c in lab.vc7.calls + lab.vc8.calls + lab.vc9.calls], ["클러스터 목록 보여줘"] * 3)
        self.assertEqual(lab.asked_elsewhere(), [])

    def test_the_words_for_all(self):
        for q in (ALL_Q, "모든 vCenter 의 클러스터 목록", "vCenter별 클러스터 현황", "환경별 클러스터 목록",
                  "각 vCenter 클러스터 목록 보여줘", "cluster list across all vcenters", "show all vcenter alarms",
                  "모든 환경 호스트 목록"):
            self.assertTrue(T.asks_all(q), q)
        # R705-9: only the four shapes -- "대상"/"사이트" and a bare 전체/모든 are one vCenter's questions.
        for q in ("클러스터 전체 목록", "모든 VM 목록 보여줘", "전체 호스트 수", "클러스터 목록 보여줘",
                  "vCenter 버전 알려줘", "전체 리소스 사용량 추이", "환경 변수 설정 방법", "등록된 대상 전체 클러스터",
                  "VM 대상별 백업 상태", "모든 대상 VM 스냅샷 목록", "전체 사이트 목록", "전체 환경설정 백업 방법"):
            self.assertFalse(T.asks_all(q), q)
        self.assertEqual(T.plain_question("환경별로 클러스터 목록"), "클러스터 목록")
        # R705-3: a vCenter scope leaves "vCenter" -- "버전 알려줘" alone is no question a vCenter answers.
        self.assertEqual(T.plain_question("모든 vCenter 의 클러스터 목록"), "vCenter 클러스터 목록")
        self.assertEqual(T.plain_question("vCenter별 클러스터 현황"), "vCenter 클러스터 현황")
        self.assertEqual(T.plain_question("모든 vCenter 버전 알려줘"), "vCenter 버전 알려줘")
        self.assertEqual(T.plain_question("각 vCenter 의 빌드 번호"), "vCenter 빌드 번호")
        self.assertEqual(T.plain_question("전체 환경 vCenter 버전"), "vCenter 버전")

    def test_the_other_phrasings_fan_out(self):
        for q in ("모든 vCenter 의 클러스터 목록", "vCenter별 클러스터 목록", "환경별 클러스터 목록 보여줘"):
            with self.subTest(q=q):
                out = Lab().ask("vcenter_query", q)
                self.assertIn("등록된 대상 3곳에 물음", out["reply"])

    def test_an_ordinary_question_is_the_configured_answer_untouched(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        for q in ("클러스터 목록 보여줘", "클러스터 전체 목록", "모든 VM 목록 보여줘", "호스트 목록 보여줘",
                  "VM 대상별 백업 상태", "모든 대상 VM 스냅샷 목록", "전체 사이트 목록"):
            with self.subTest(q=q):
                alone = FastMCP("alone")
                alone.mount(vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0"))
                alone.add_middleware(make_middleware({"vcenter_query"}))
                T.configure([])
                infra.configure([])
                want = G.call_tool(alone, "vcenter_query", {"request": q})
                lab = Lab()
                self.assertEqual(lab.raw("vcenter_query", q), want, q)
                self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])

    def test_off_answers_as_main(self):
        os.environ["BRCM_TARGETS"] = "off"
        lab = Lab()
        out = lab.ask("vcenter_query", ALL_Q)
        self.assertNotIn("등록된 대상", json.dumps(out, ensure_ascii=False))
        self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])

    def test_a_named_target_answers_alone_even_with_the_word_all(self):
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs8 의 전체 환경 클러스터 목록")
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs8]"), head(out))
        self.assertNotIn("등록된 대상", json.dumps(out, ensure_ascii=False))
        self.assertEqual(lab.vc7.calls + lab.vc9.calls, [])

    def test_a_target_that_is_down_is_named_and_the_others_still_answer(self):
        lab = Lab(vc7=vcenter("vc7", [], "7.0.3.01800", broken=ConnectionError("refused")))
        out = lab.ask("vcenter_query", ALL_Q)
        self.assertIn("3곳에 물음(asked 3 targets): 2곳이 답함, 1곳은 답하지 못함", out["reply"])
        self.assertRegex(out["reply"], r"\[대상\(target\): legacy/ks-vcs7\] (응답 없음|답하지 못함)")
        self.assertIn("| legacy8-cl01 |", out["reply"])
        self.assertIn("| ks-mgmt-cl01 |", out["reply"])
        self.assertEqual(out["used"]["answered"], ["기본(configured)", "legacy/ks-vcs8"])
        self.assertTrue(out["ok"])

    def test_a_target_with_no_account_is_listed_not_dropped(self):
        lab = Lab(extra=[legacy("ks-vcs6.rainbow.lab")])
        out = lab.ask("vcenter_query", ALL_Q)
        self.assertIn("4곳에 물음(asked 4 targets): 3곳이 답함, 1곳은 답하지 못함", out["reply"])
        self.assertIn("[대상(target): legacy/ks-vcs6] 응답 없음(no answer): 연결 안 됨(레거시 vCenter 의 계정이 없거나",
                      out["reply"])

    def test_a_slow_target_is_cut_off_at_the_timeout(self):
        # 2.0s, not 0.5s: on a loaded CI runner the targets that do answer took longer than 0.5s and were cut too
        # (run 49850290207, "2곳은 답하지 못함"). The slow target still sleeps well past the cut.
        os.environ["BRCM_TARGETS_TIMEOUT"] = "2.0"
        lab = Lab(vc8=vcenter("vc8", [("legacy8-cl01", 2, "green")], "8.0.3.00400", slow=8.0))
        out = lab.ask("vcenter_query", ALL_Q)
        self.assertIn("legacy/ks-vcs8 · vSphere 8.0] 응답 없음(no answer): 2초 안에 답이 없음(timeout)", out["reply"])
        self.assertIn("| legacy7-cl01 |", out["reply"])

    def test_over_the_cap_the_tables_go_and_every_target_keeps_its_line(self):
        os.environ["BRCM_TARGETS_CHARS"] = "1500"
        many = [(f"legacy8-cluster-{i:02d}", 2, "green") for i in range(12)]
        lab = Lab(vc8=vcenter("vc8", many, "8.0.3.00400"))
        out = lab.ask("vcenter_query", ALL_Q)
        self.assertLessEqual(T._wire_len(out), 1500)
        for key in ("기본(configured)", "legacy/ks-vcs7", "legacy/ks-vcs8"):
            self.assertIn(f"[대상(target): {key}", out["reply"])
        self.assertIn("클러스터 12개", out["reply"])                       # the count survives its table
        self.assertNotIn("| legacy8-cluster-11 |", out["reply"])
        self.assertIn("ks-vcs8 클러스터 목록 보여줘", out["next"])
        # The chip names the target, so pressing it asks that target alone -- name stripped -- and brings the table.
        again = lab.ask("vcenter_query", "ks-vcs8 클러스터 목록 보여줘")
        self.assertIn("legacy8-cluster-11", json.dumps(again, ensure_ascii=False))
        self.assertNotIn("등록된 대상", json.dumps(again, ensure_ascii=False))

    def test_the_vcenter_scope_keeps_its_word(self):
        # R705-3 (N080, N148): "모든 vCenter 버전 알려줘" was asked as "버전 알려줘" and nobody answered.
        for q, sent in (("모든 vCenter 버전 알려줘", "vCenter 버전 알려줘"), ("vCenter별 버전", "vCenter 버전"),
                        ("각 vCenter 의 빌드 번호", "vCenter 빌드 번호")):
            with self.subTest(q=q):
                lab = Lab()
                out = lab.ask("vcenter_query", q)
                self.assertIn("등록된 대상 3곳에 물음(asked 3 targets): 3곳이 답함", out["reply"])
                self.assertEqual(lab.vc7.calls[0][0], sent)

    def test_the_list_of_every_vcenter_is_the_infrastructure_list(self):
        for q in ("모든 vCenter 목록", "등록된 vCenter 목록 보여줘"):
            with self.subTest(q=q):
                out = Lab().ask("vcenter_query", q)
                self.assertEqual(out["used"]["source"], "gateway-infra", str(out)[:200])
                self.assertIn("ks-vcs7", out["reply"])
                self.assertIn("ks-vcs8", out["reply"])

    def test_no_vcenter_answering_is_the_configured_answer_as_on_main(self):
        # "모든 vCenter 백업 상태": no vCenter answers it -- not a reply of three refusals, main's answer.
        # (The sentence here was "모든 vCenter 인증서 만료일" until 2026-11-21: each vCenter now reads its own
        # certificates, which is the test below.)
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        q = "모든 vCenter 백업 상태"
        alone = FastMCP("alone")
        alone.mount(vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0"))
        alone.add_middleware(make_middleware({"vcenter_query"}))
        want = G.call_tool(alone, "vcenter_query", {"request": q})
        lab = Lab()
        self.assertEqual(lab.raw("vcenter_query", q), want)

    def test_every_vcenter_answers_with_its_own_certificates(self):
        # vcenter-mcp reads Machine SSL, STS and the trusted roots itself (vcsa.py, 2026-11-21): asked of every
        # vCenter, each one's table comes back under its own target line.
        out = Lab().ask("vcenter_query", "모든 vCenter 인증서 만료일")
        self.assertIn("등록된 대상 3곳에 물음(asked 3 targets): 3곳이 답함", out["reply"])
        self.assertEqual(out["reply"].count("vCenter 인증서 3개 — "), 3)
        for key in ("기본(configured)", "legacy/ks-vcs7", "legacy/ks-vcs8"):
            self.assertIn(f"[대상(target): {key}", out["reply"])

    def test_a_question_every_vcenter_hands_on_goes_where_it_went(self):
        # "전체 환경 vSAN 상태": each vCenter says it is Operations' -- the configured one's refusal goes on and the hand-over
        # moves it to Operations as on main; no section of refusals.
        lab = Lab()
        out = lab.ask("vcenter_query", "전체 환경 vSAN 상태 보여줘")
        self.assertEqual(out.get("reply"), "VCF 9 Operations: vSAN 정상, CPU 41%")
        self.assertEqual(len(lab.ops.calls), 1)

    def test_a_crash_of_the_merge_leaves_the_configured_answer(self):
        from unittest import mock
        lab = Lab()
        with mock.patch.object(T, "merge", side_effect=RuntimeError("boom")):
            out = lab.ask("vcenter_query", ALL_Q)
        self.assertTrue(head(out).startswith("클러스터 1개 — 호스트 4대"), head(out))

    def test_other_tools_and_the_rest_of_a_list_are_not_fanned_out(self):
        lab = Lab()
        self.assertEqual(lab.ask("ops_query", "전체 환경 알림 보여줘")["reply"], "VCF 9 Operations: vSAN 정상, CPU 41%")
        self.assertNotIn("등록된 대상", lab.raw("vcenter_query", "나머지 보여줘"))
        self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])

    def test_an_sddc_domain_is_one_of_the_targets(self):
        lab = Lab(sddc=True)
        out = lab.ask("vcenter_query", ALL_Q)
        self.assertIn("[대상(target): sddc-a/ks-m01 · VCF 9.x] 클러스터 1개", out["reply"])
        self.assertIn("[대상(target): sddc-a/ks-wld01 · VCF 9.x] 클러스터 1개 — 호스트 5대", out["reply"])
        self.assertIn("등록된 대상 4곳에 물음", out["reply"])


class TestReview705(Base):
    """The first independent review of #705: each finding by the sentences that showed it."""

    def selfvm(self):
        # ks-vcs7's own appliance VM "ks-vcs7" in its inventory (a self-managed VCSA). The demo's VM list is shared.
        if not any(v["name"] == "ks-vcs7" for v in VC_DEMO.VMS):
            VC_DEMO.VMS.append(dict(VC_DEMO.VMS[10], moid="vm-9999", name="ks-vcs7"))
        self.addCleanup(lambda: VC_DEMO.VMS.__setitem__(slice(None), [v for v in VC_DEMO.VMS if v["moid"] != "vm-9999"]))
        return Lab()

    def test_r705_1_a_vm_of_the_targets_name_stays_an_object(self):
        # The single-VM shapes only (fleet.vm_candidate, review R705r3-1).
        for q, name, sent in (("ks-vcs7 VM 상세 정보", "", ("ks-vcs7 VM 상세 정보", "")),
                              ("ks-vcs7 VM 정보", "", ("ks-vcs7 VM 정보", "")),
                              ("VM 상태 보여줘", "ks-vcs7", ("VM 상태 보여줘", "ks-vcs7")),
                              ("VM ks-vcs7 상세 정보", "", ("VM ks-vcs7 상세 정보", "")),
                              ("가상머신 ks-vcs7 정보", "", ("가상머신 ks-vcs7 정보", ""))):
            with self.subTest(q=q, name=name):
                lab = self.selfvm()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                # The copy says it holds that VM (the probe), then is asked the sentence with the name (R705r2-1).
                self.assertEqual(lab.vc7.calls, [("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7"), sent])
                self.assertNotIn("15대를 표시", head(out))                   # the VM, not the VM list
        # Any other sentence with a VM word beside the name: the copy alone is asked whether it holds that VM, and it
        # does, so the sentence goes whole, as main sent it; the default vCenter is not asked (R705r3-1, R705r4-1).
        for q in ("ks-vcs7 VM 스냅샷 있어?", "ks-vcs7 VM CPU 사용량", "VM ks-vcs7 상태", "ks-vcs7 VM 현황",
                  "ks-vcs7 VM 상태 보여줘"):
            with self.subTest(q=q):
                lab = self.selfvm()
                lab.ask("vcenter_query", q)
                self.assertEqual(lab.vc7.calls, [("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7"), (q, "")])
                self.assertEqual(lab.vc9.calls, [])
        lab = self.selfvm()
        self.assertIn("ks-vcs7:", head(lab.ask("vcenter_query", "ks-vcs7 VM 상세 정보")))

    def test_r705_1_neighbours(self):
        for q, name, sent in (("ks-vcs7 클러스터 목록 보여줘", "", ("클러스터 목록 보여줘", "")),
                              ("클러스터 목록 보여줘", "ks-vcs7", ("클러스터 목록 보여줘", "")),
                              ("ks-vcs7 호스트 목록", "", ("호스트 목록", "")),
                              ("VM 목록 보여줘", "ks-vcs7", ("VM 목록 보여줘", "")),
                              # A list: its name is the scope, asked without it and with no VM probe (R705r2-1).
                              ("ks-vcs7 VM 목록 보여줘", "", ("VM 목록 보여줘", ""))):
            with self.subTest(q=q, name=name):
                lab = self.selfvm()
                lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertEqual(lab.vc7.calls, [sent])

    def test_r705_1_operations_asked_about_its_vm(self):
        lab = Lab()
        out = lab.ask("ops_query", "ks-vcs7 VM CPU 사용률 보여줘")
        self.assertEqual(out["error"], "legacy_vcenter_only")
        self.assertIn("VCF Operations 의 VM 지표는 VCF 의 VM 것입니다 — 레거시 vCenter 안의 VM 은 vCenter 도구로 조회합니다.",
                      out["reply"])
        self.assertEqual(out["next"][0], "ks-vcs7 VM 상세 정보")
        self.assertEqual(lab.ops.calls, [])
        self.assertNotIn("VM 지표", lab.ask("ops_query", "ks-vcs7 CPU 사용률 보여줘")["reply"])

    def test_r705_2_a_how_to_answered_with_a_document_passes(self):
        # Asked, and its answer is a document: it stands (R705-2). R705r2-2: the same sentence answered with a value is
        # refused (TestReview705Round2.test_r2_2_*).
        for tool, q in (("ops_query", "ks-vcs7 을 VCF Operations 에 vCenter 어댑터로 추가하는 방법"),
                        ("logs_query", "ks-vcs7 로그 번들 수집 방법"),
                        ("logs_query", "ks-vcs7 로그를 Operations for Logs 로 보내는 법"),
                        ("ops_query", "ks-vcs7 을 Operations 에 연동하려면?")):
            with self.subTest(tool=tool, q=q):
                lab = Lab(ops=DOC_ANSWER, logs=DOC_ANSWER)
                out = lab.ask(tool, q)
                self.assertNotEqual(out.get("error"), "legacy_vcenter_only")
                self.assertEqual(out.get("headline"), DOC_ANSWER["headline"])
                self.assertEqual(len(lab.ops.calls + lab.logs.calls), 1)
        lab = Lab(logs=DOC_ANSWER)
        out = lab.ask("vcenter_query", "ks-vcs7 로그 번들 수집 방법")          # vCenter hands it to Logs' documents, as on main
        self.assertNotEqual(out.get("error"), "legacy_vcenter_only")
        self.assertEqual(lab.logs.calls, [("ks-vcs7 로그 번들 수집 방법", "")])

    def test_r705_2_nsx_how_to_is_still_no_nsx(self):
        # The router's own NSX branch (review M24): a how-to passes the legacy check and finds no NSX copy.
        from fastmcp import FastMCP
        lab = Lab()
        parent = FastMCP("router-only")
        parent.mount(lab.nsx)
        parent.mount(lab.ops)
        parent.add_middleware(fleet.make_fleet_middleware(lab.targets))
        out = json.loads(G.call_tool(parent, "nsx_query", {"request": "ks-vcs7 을 NSX 컴퓨트 매니저로 등록하는 방법"}))
        self.assertEqual(out["error"], "legacy_vcenter_only")
        self.assertIn("레거시 vCenter 에는 NSX 가 없음", out["reply"])
        G.call_tool(parent, "ops_query", {"request": "ks-vcs7 을 Operations 에 연동하는 방법"})
        self.assertEqual(lab.nsx.calls, [])
        self.assertEqual(len(lab.ops.calls), 1)                            # a how-to passes the last door too

    def test_r705_5_a_product_word_is_no_name(self):
        lab = Lab(extra=[legacy("vcsa.corp.local", vcenter("vcsa", [("vcsa-cl01", 1, "green")], "7.0.3.01800"))])
        for tool, q in (("ops_query", "vCSA 인증서 만료 알림 보여줘"), ("logs_query", "VCSA 서비스 재시작 로그"),
                        ("ops_query", "VCSA 백업 실패 알림")):
            with self.subTest(q=q):
                self.assertNotEqual(lab.ask(tool, q).get("error"), "legacy_vcenter_only")
        out = lab.ask("ops_query", "vcsa.corp.local CPU 사용률 보여줘")
        self.assertEqual(out["error"], "legacy_vcenter_only")
        self.assertEqual(out["next"][0], "vcsa.corp.local 호스트 목록 보여줘")    # the chip names it by its host
        self.assertNotIn("vcsa", legacy("vcsa.corp.local").domain.labels())

    def test_r705_6_any_legacy_mention_is_refused(self):
        for env, tool, q, name in (("legacy", "ops_query", "ks-vcs7 과 ks-vcs8 CPU 비교", ""),
                                   ("legacy", "logs_query", "ks-vcs7, ks-vcs8 로그인 실패 로그", ""),
                                   ("sddc", "ops_query", "ks-wld01 과 ks-vcs7 vSAN 상태 비교", ""),
                                   ("sddc", "ops_query", "ks-wld01-vc01 과 ks-vcs7 vSAN 비교", ""),
                                   ("sddc", "ops_query", "ks-wld01 vSAN 상태", "ks-vcs7"),
                                   ("sddc", "vcenter_query", "ks-wld01-vc01 과 ks-vcs7 vSAN 상태 비교", "")):
            with self.subTest(q=q, name=name):
                lab = Lab(sddc=env == "sddc")
                out = lab.ask(tool, q, **({"name": name} if name else {}))
                self.assertEqual(out.get("error"), "legacy_vcenter_only", str(out)[:200])
                self.assertEqual(lab.asked_elsewhere(), [])
        out = Lab().ask("ops_query", "ks-vcs7 과 ks-vcs8 CPU 비교")
        self.assertEqual(out["used"]["targets"], ["legacy/ks-vcs7", "legacy/ks-vcs8"])
        self.assertTrue(out["reply"].startswith("'ks-vcs7', 'ks-vcs8' 은 레거시 vCenter 로"), out["reply"])
        out = Lab(sddc=True).ask("ops_query", "ks-wld01 과 ks-vcs7 vSAN 상태 비교")
        self.assertIn("함께 적은 ks-wld01 은 따로 물어보세요.", out["reply"])
        # The router alone says the same.
        from fastmcp import FastMCP
        lab = Lab(sddc=True)
        parent = FastMCP("router-only")
        parent.mount(lab.ops)
        parent.add_middleware(fleet.make_fleet_middleware(lab.targets))
        out = json.loads(G.call_tool(parent, "ops_query", {"request": "ks-wld01 과 ks-vcs7 vSAN 상태 비교"}))
        self.assertEqual(out["error"], "legacy_vcenter_only")
        self.assertEqual(lab.ops.calls, [])

    def test_r705_8_seventeen_targets_fit_the_cap(self):
        answers = [T.Asked(T.PRIMARY_LABEL, "", {"headline": "클러스터 1개 — 호스트 4대, VM 0대. " + "가" * 150,
                                                  "data": {"table": "| a |"}})]
        answers += [T.Asked(f"legacy/ks-datacenter-legacy-vcenter-{i:02d}", f"ks-datacenter-legacy-vcenter-{i:02d}",
                            {"headline": "클러스터 3개 — 호스트 12대, VM 140대. 상태 주의: " + "나" * 150,
                             "data": {"table": "| b |\n" * 20}}, version="vSphere 7.0") for i in range(16)]
        out = T.merge(ALL_Q, answers, 2800)
        self.assertLessEqual(T._wire_len(out), 2800)
        self.assertIn("등록된 대상 17곳에 물음(asked 17 targets): 17곳이 답함", out["reply"])
        self.assertRegex(out["reply"], r"\(상한 때문에 \d+곳 더 접음: legacy/ks-datacenter-legacy-vcenter-\d\d")
        self.assertEqual(out["used"]["asked"], 17)
        self.assertTrue(out["next"][0].startswith("ks-datacenter-legacy-vcenter-"), out["next"])

    def test_r705_10_what_hangs_on_the_name_goes_with_it(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        cut = fleet.without_target_name
        for q, want in (("'ks-vcs7' 의 VM 목록", "VM 목록"), ("(ks-vcs7) 클러스터 목록", "클러스터 목록"),
                        ("[ks-vcs7] 클러스터 목록", "클러스터 목록"), ('"ks-vcs7" 호스트 목록', "호스트 목록"),
                        ("ks-vcs7's clusters", "clusters"), ("ks-vcs7 과 ks-vcs8 클러스터", "ks-vcs8 클러스터"),
                        ("ks-vcs7이랑 클러스터 목록", "클러스터 목록"), ("ks-vcs7, 호스트 목록", "호스트 목록"),
                        ("ks-vcs7 과제 목록", "과제 목록")):
            with self.subTest(q=q):
                self.assertEqual(cut(t7, q), want)
        # The words do not keep a VM's name any more: the router asks the inventories (R705r2-1, vm_candidate).
        self.assertEqual(cut(t7, "ks-vcs7 VM 상세 정보"), "VM 상세 정보")
        self.assertEqual(cut(t7, "VM ks-vcs7 상태"), "VM 상태")

    def test_r705_14_the_copys_chips_name_its_target(self):
        for q, key, copy in (("ks-vcs7 클러스터 목록 보여줘", "ks-vcs7", "vc7"), ("ks-vcs8 호스트 목록 보여줘", "ks-vcs8", "vc8"),
                             ("ks-vcs8 트리거된 알람 보여줘", "ks-vcs8", "vc8")):
            with self.subTest(q=q):
                lab = Lab()
                out = lab.ask("vcenter_query", q)
                chips = out.get("next") or []
                self.assertTrue(chips, str(out)[:200])
                self.assertTrue(all(c.startswith(f"{key} ") for c in chips), chips)
                # The lines the model prints (the lean server's finished block in `note`, #236) are the same chips:
                # on 159 (11-17) `next` named ks-vcs7 and the printed lines did not.
                from brcm_mcp.plain import finished_chips
                block = finished_chips(out.get("note"))
                self.assertIsNotNone(block, out.get("note"))
                self.assertEqual(block[1], chips)
                before = len(getattr(lab, copy).calls)
                again = lab.ask("vcenter_query", chips[0])
                self.assertEqual(len(getattr(lab, copy).calls), before + 1, chips[0])
                self.assertEqual(lab.vc9.calls, [])
                self.assertTrue(head(again).startswith(f"[대상(target): legacy/{key}]"), head(again))
        lab = Lab(sddc=True)
        chips = lab.ask("vcenter_query", "ks-wld01 클러스터 목록 보여줘").get("next") or []
        self.assertTrue(chips and all(c.startswith("ks-wld01 ") for c in chips), chips)
        lab.ask("vcenter_query", chips[0])
        self.assertEqual(lab.vc9.calls, [])

    def test_m17_the_summary_remembers_the_version(self):
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 상세 정보")                      # infra.run reads vcenter_server_info
        self.assertTrue(lab.ask("ops_query", "ks-vcs7 CPU 사용률 보여줘")["reply"].startswith(
            "'ks-vcs7' 은 vSphere 7.0 인프라(레거시 vCenter)로"))


class TestTheAdminsDecision1117(Base):
    """"<이름> 현황/상태/상세 정보 보여줘": the VM of that name first (asked with the VM probe of both vCenters), else the
    infrastructure; "<이름> 인프라 현황 보여줘" is the infrastructure always."""

    def vm_lab(self, **kw):
        if not any(v["name"] == "ks-vcs7" for v in VC_DEMO.VMS):
            VC_DEMO.VMS.append(dict(VC_DEMO.VMS[10], moid="vm-9999", name="ks-vcs7"))
        self.addCleanup(lambda: VC_DEMO.VMS.__setitem__(slice(None), [v for v in VC_DEMO.VMS if v["moid"] != "vm-9999"]))
        return Lab(**kw)

    def test_a_vm_in_its_own_vcenter_answers_first(self):
        for q in ("ks-vcs7 현황 보여줘", "ks-vcs7 상태 보여줘", "ks-vcs7 상세 정보", "ks-vcs7"):
            with self.subTest(q=q):
                lab = self.vm_lab()
                out = lab.ask("vcenter_query", q)
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] ks-vcs7:"), head(out))
                self.assertEqual(out["next"][0], "ks-vcs7 인프라 현황 보여줘")
                self.assertEqual(out["used"]["vm_in"], "legacy/ks-vcs7")
                # Two probes (its copy, the default vCenter), then the VM question to its copy -- nothing else.
                self.assertEqual([c[0] for c in lab.vc7.calls][-1].split(" VM ")[0], "ks-vcs7")
                self.assertTrue(all("[vm-topology-only]" in c[0] for c in lab.vc9.calls), lab.vc9.calls)
                self.assertFalse(any("[default-vcenter-only]" in c[0] for c in lab.vc7.calls + lab.vc9.calls))

    def test_a_vm_in_the_default_vcenter_answers_from_there(self):
        # The VCSA of ks-vcs7 in VCF's management cluster: ks-vcs7's own vCenter says no VM of that name.
        lab = self.vm_lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", probe="no"))
        out = lab.ask("vcenter_query", "ks-vcs7 현황 보여줘")
        # Where it came from, in front (R705r2-5, required by the admin after 159 run 43903967205).
        self.assertTrue(head(out).startswith("[기본 vCenter(ks-vcs9-mgmt.rainbow.lab) 의 VM] ks-vcs7:"), head(out))
        self.assertEqual(out["used"]["vm_in"], "default")
        self.assertEqual(out["next"][0], "ks-vcs7 인프라 현황 보여줘")
        self.assertEqual(lab.vc9.calls[-1], ("ks-vcs7 VM 상태 보여줘", "ks-vcs7"))
        self.assertFalse(any("[default-vcenter-only]" in c[0] for c in lab.vc9.calls))

    def test_the_infrastructure_sentence_is_the_infrastructure_always(self):
        lab = self.vm_lab()
        out = lab.ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
        self.assertEqual(out["used"]["infra"], "ks-vcs7.rainbow.lab")
        self.assertFalse(any("[vm-topology-only]" in c[0] for c in lab.vc7.calls + lab.vc9.calls))

    def test_a_slow_probe_is_the_infrastructure_said_so_within_the_time(self):
        import time
        os.environ["BRCM_TARGET_VM_TIMEOUT"] = "0.3"
        self.addCleanup(os.environ.pop, "BRCM_TARGET_VM_TIMEOUT", None)
        lab = Lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", probe="slow"))
        began = time.perf_counter()
        out = lab.ask("vcenter_query", "ks-vcs7 현황 보여줘")
        self.assertLess(time.perf_counter() - began, 2.5)
        self.assertTrue(out["reply"].startswith("'ks-vcs7' 이 VM 인지 확인하지 못해(시간 초과) ks-vcs7.rainbow.lab 인프라 "
                                                "현황으로 답합니다."), out["reply"][:120])
        self.assertEqual(out["used"]["vm_check"], {"legacy/ks-vcs7": "timeout", "default": "no"})

    def test_the_line_stays_within_the_cap(self):
        from brcm_mcp.vmtopo import wire_len
        for chars in ("1500", "2800"):
            with self.subTest(chars=chars):
                os.environ["BRCM_INFRA_CHARS"] = chars
                out = Lab().ask("vcenter_query", "ks-vcs7 상세 정보")
                self.assertLessEqual(wire_len(out), int(chars))
                self.assertTrue(out["reply"].startswith("'ks-vcs7' 이라는 VM 은"))
        os.environ["BRCM_INFRA_CHARS"] = ENV["BRCM_INFRA_CHARS"]


def real_ops(svc):
    """ops_query over Operations' real ToolService, and the requests it got."""
    from fastmcp import FastMCP
    m, calls = FastMCP("ops"), []

    @m.tool(name="ops_query")
    async def ops_query(request: str, name: str = ""):
        calls.append(request)
        return await svc.query(request=request, name=name or "", select="", limit=15, sort="", top=0)
    return m, calls


class TestReview705Round2(Base):
    """The second independent review of #705 (head 033ab13) and 159 run 43903967205: each finding by its sentences,
    with the neighbours that must not move. Every test here failed on 033ab13."""

    def vm_in(self, copy=True, **kw):
        # A VM called ks-vcs7 in the demo inventory (shared by every vCenter of the lab); with copy=False, ks-vcs7's own
        # vCenter says it has none -- the VCSA is a VM of VCF's management cluster, as on 159.
        if not any(v["name"] == "ks-vcs7" for v in VC_DEMO.VMS):
            VC_DEMO.VMS.append(dict(VC_DEMO.VMS[10], moid="vm-9999", name="ks-vcs7"))
        self.addCleanup(lambda: VC_DEMO.VMS.__setitem__(slice(None), [v for v in VC_DEMO.VMS if v["moid"] != "vm-9999"]))
        if not copy:
            kw["vc7"] = vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", probe="no")
        return Lab(**kw)

    # ---- R705r2-1: whether the name is a VM's is asked of the inventories, not read from the words
    def test_r2_1_no_vm_of_that_name_the_name_goes(self):
        # A single-VM shape: asked of both inventories with the probe, and of nothing else; none has it, the name goes.
        for q, name, sent in (("ks-vcs7 VM 상세 정보", "", ("VM 상세 정보", "")),
                              ("VM 상태 보여줘", "ks-vcs7", ("VM 상태 보여줘", ""))):
            with self.subTest(q=q, name=name):
                lab = Lab()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] "), head(out))
                self.assertEqual(asked(lab.vc7), [sent])
                self.assertEqual(lab.vc7.calls[0], ("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7"))
                self.assertEqual(lab.vc9.calls, [("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7")])
                self.assertEqual(out["used"]["vm_check"], {"legacy/ks-vcs7": "no", "default": "no"})
        # Any other shape asks the copy alone (R705r3-1, R705r4-1): it has no such VM, the name goes; no line, no vm_check.
        for q, name, sent in (("ks-vcs7 VM 디스크 type 보여줘", "", ("VM 디스크 type 보여줘", "")),
                              ("ks-vcs7 VM 하드웨어 버전", "", ("VM 하드웨어 버전", "")),
                              ("ks-vcs7 VM 이 올라간 호스트", "", ("VM 이 올라간 호스트", "")),
                              ("VM 스냅샷 있어?", "ks-vcs7", ("VM 스냅샷 있어?", ""))):
            with self.subTest(q=q, name=name):
                lab = Lab()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertNotEqual(out.get("error"), "not_found", head(out))
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] "), head(out))
                self.assertEqual(lab.vc7.calls, [("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7"), sent])
                self.assertEqual(lab.vc9.calls, [])
                self.assertNotIn("vm_check", out.get("used") or {})

    def test_r2_1_a_list_is_asked_without_the_name_and_no_probe(self):
        for q, name, sent in (("ks-vcs7 VM 스냅샷 목록", "", ("VM 스냅샷 목록", "")),
                              ("ks-vcs7 의 VM 스냅샷 목록", "", ("VM 스냅샷 목록", "")),
                              ("VM 스냅샷 목록", "ks-vcs7", ("VM 스냅샷 목록", "")),
                              ("ks-vcs7 VM 목록 20개 보여줘", "", ("VM 목록 20개 보여줘", ""))):
            with self.subTest(q=q, name=name):
                lab = Lab()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertNotEqual(out.get("error"), "not_found", head(out))
                self.assertEqual(lab.vc7.calls, [sent])
                self.assertEqual(lab.vc9.calls, [])

    def test_r2_1_the_vm_alarms_are_its_vcenters_again(self):
        # 033ab13 kept the name, the copy handed "ks-vcs7 VM 알람" to Operations and the reply was the legacy refusal.
        lab = Lab()
        out = lab.ask("vcenter_query", "ks-vcs7 VM 알람")
        self.assertNotIn("error", out, str(out)[:200])
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] vCenter 에 트리거된 VM 알람"), head(out))
        self.assertEqual(asked(lab.vc7), [("VM 알람", "")])
        self.assertEqual(lab.asked_elsewhere(), [])

    def test_r2_1_a_vm_in_its_own_vcenter_keeps_the_name(self):
        for q, name, sent in (("ks-vcs7 VM 상세 정보", "", ("ks-vcs7 VM 상세 정보", "")),
                              ("VM 상태 보여줘", "ks-vcs7", ("VM 상태 보여줘", "ks-vcs7")),
                              ("VM ks-vcs7 정보", "", ("VM ks-vcs7 정보", ""))):
            with self.subTest(q=q, name=name):
                lab = self.vm_in()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertEqual(asked(lab.vc7), [sent])
                self.assertEqual(asked(lab.vc9), [])
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] ks-vcs7"), head(out))

    def test_r2_1_a_vm_in_the_default_vcenter_is_asked_there_and_says_so(self):
        # 159 run 43903967205: "ks-vcs7 VM 상세 정보" was not_found -- the VCSA is in VCF's management cluster.
        lab = self.vm_in(copy=False)
        out = lab.ask("vcenter_query", "ks-vcs7 VM 상세 정보")
        self.assertNotEqual(out.get("error"), "not_found", head(out))
        self.assertTrue(head(out).startswith("[기본 vCenter(ks-vcs9-mgmt.rainbow.lab) 의 VM] ks-vcs7:"), head(out))
        self.assertEqual(asked(lab.vc9), [("ks-vcs7 VM 상세 정보", "")])
        self.assertEqual(asked(lab.vc7), [])
        self.assertEqual(out["used"]["vm_in"], "default")
        self.assertNotIn("target", out)
        # Not a single-VM shape: ks-vcs7's own VMs, asked of its copy without the name -- the copy says it has no VM
        # ks-vcs7, and the default vCenter is not asked (R705r3-1 -- 481b806 asked it about its VM ks-vcs7).
        lab = self.vm_in(copy=False)
        lab.ask("vcenter_query", "ks-vcs7 VM 스냅샷 있어?")
        self.assertEqual(lab.vc9.calls, [])
        self.assertEqual(asked(lab.vc7), [("VM 스냅샷 있어?", "")])

    def test_r2_1_a_probe_out_of_time_takes_the_name_out_and_says_so(self):
        import time
        os.environ["BRCM_TARGET_VM_TIMEOUT"] = "0.3"
        self.addCleanup(os.environ.pop, "BRCM_TARGET_VM_TIMEOUT", None)
        lab = Lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", probe="slow"))
        began = time.perf_counter()
        out = lab.ask("vcenter_query", "ks-vcs7 VM 상세 정보")
        self.assertLess(time.perf_counter() - began, 2.5)
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] 'ks-vcs7' 이 VM 인지 확인하지 못해(시간 초과) "
                                             "이름을 떼고 ks-vcs7 의 vCenter 에 물었습니다."), head(out)[:160])
        self.assertEqual(asked(lab.vc7), [("VM 상세 정보", "")])
        self.assertEqual(out["used"]["vm_check"], {"legacy/ks-vcs7": "timeout", "default": "no"})

    def test_r2_1_a_copys_vm_chip_names_its_vcenter_not_a_vm(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        self.assertEqual(T.chip_for(t7, "VM 디스크 type 보여줘"), "ks-vcs7 의 VM 디스크 type 보여줘")
        self.assertEqual(T.chip_for(t7, "가상머신 전원 상태"), "ks-vcs7 의 가상머신 전원 상태")
        self.assertEqual(T.chip_for(t7, "꺼져 있는 VM만 보여줘"), "ks-vcs7 꺼져 있는 VM만 보여줘")
        # Pressed where a VM ks-vcs7 exists, the chip is still the copy's VMs: no probe, no name.
        lab = self.vm_in()
        lab.ask("vcenter_query", T.chip_for(lab.targets[0], "VM 디스크 type 보여줘"))
        self.assertEqual(lab.vc7.calls, [("VM 디스크 type 보여줘", "")])

    def test_r2_1_the_probe_changes_nothing_the_user_continues(self):
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        lab.ask("vcenter_query", "ks-vcs7 VM 하드웨어 버전")                 # probes both, then the copy's own list
        out = lab.ask("vcenter_query", "나머지 보여줘")
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] VM 이어서: 전체 188대 중 16~30번째"), head(out))

    # ---- R705r2-2: a how-to is asked, and only a document answer stands
    def test_r2_2_a_how_to_answered_with_a_value_is_refused(self):
        for tool, q in (("ops_query", "ks-vcs7 심각 알림 어떻게 확인해?"), ("ops_query", "ks-vcs7 vSAN 상태 어떻게 확인해?"),
                        ("logs_query", "ks-vcs7 로그인 실패 기록 어떻게 봐?"), ("vcenter_query", "ks-vcs7 vSAN 상태 확인 방법")):
            with self.subTest(tool=tool, q=q):
                lab = Lab()                                                  # the stand-ins answer with VCF values
                out = lab.ask(tool, q)
                self.assertEqual(out.get("error"), "legacy_vcenter_only", str(out)[:200])
                self.assertNotIn("VCF 9 Operations:", json.dumps(out, ensure_ascii=False))
                self.assertNotIn("VCF Logs:", json.dumps(out, ensure_ascii=False))
                self.assertEqual(out["next"], CHIPS7)

    def test_r2_2_a_document_or_a_hand_off_to_the_documents_passes(self):
        for answer in (DOC_ANSWER, DOC_HANDOFF):
            for tool, q in (("ops_query", "ks-vcs7 vSAN 상태 어떻게 확인해?"), ("logs_query", "ks-vcs7 로그인 실패 기록 어떻게 봐?"),
                            ("ops_query", "ks-vcs7 CPU 사용률 확인하는 방법")):
                with self.subTest(answer=answer.get("headline") or answer.get("topic"), q=q):
                    lab = Lab(ops=answer, logs=answer)
                    out = lab.ask(tool, q)
                    self.assertNotEqual(out.get("error"), "legacy_vcenter_only", str(out)[:200])

    def test_r2_2_a_value_question_is_still_refused_without_asking(self):
        lab = Lab(ops=DOC_ANSWER)
        out = lab.ask("ops_query", "ks-vcs7 심각 알림 보여줘")
        self.assertEqual(out["error"], "legacy_vcenter_only")
        self.assertEqual(lab.ops.calls, [])

    def test_r2_2_through_the_real_operations_product(self):
        # servers/vcf-ops-mcp's ToolService on its offline fake (test_fix1026), mounted as ops_query: what Operations
        # really answers each sentence decides, not a stand-in.
        from fastmcp import FastMCP
        from product_mcp import paging
        from brcm_mcp.handover import make_middleware
        for q, refused in (("ks-vcs7 심각 알림 어떻게 확인해?", True),        # Operations answers VCF's alerts
                           ("ks-vcs7 vSAN 상태 어떻게 확인해?", True),        # not_found about the name: Operations' reading
                           ("ks-vcs7 CPU 사용률 확인하는 방법", False),        # a hand-off: moved to ks-vcs7's vCenter
                           ("ks-vcs7 을 VCF Operations 에 vCenter 어댑터로 추가하는 방법", False)):
            with self.subTest(q=q):
                lab = Lab()
                paging.clear()
                ops_m, calls = real_ops(TI.OPS_T.service(TI.OpsFake(), cap=2800))
                parent = FastMCP("brcm")
                for m in (lab.vc9, ops_m, lab.logs, lab.nsx):
                    parent.mount(m)
                parent.add_middleware(make_middleware({"vcenter_query", "ops_query", "logs_query", "nsx_query"}))
                parent.add_middleware(T.make_all_targets_middleware(lab.targets))
                parent.add_middleware(fleet.make_fleet_middleware(lab.targets))
                out = json.loads(G.call_tool(parent, "ops_query", {"request": q}))
                self.assertEqual(calls, [q])                                 # asked first, judged by its answer
                self.assertEqual(out.get("error") == "legacy_vcenter_only", refused, str(out)[:300])
                if refused:
                    self.assertNotIn("CRITICAL", out["reply"])

    # ---- R705r2-3: "나머지" after the gateway's own questions to the copy
    def test_r2_3_the_list_continues_after_the_infrastructure_summary(self):
        for second, third in (("ks-vcs7 상태 보여줘", "나머지 보여줘"), ("ks-vcs7 상세 정보", "ks-vcs7 나머지 보여줘"),
                              ("ks-vcs7 인프라 현황 보여줘", "나머지 보여줘")):
            with self.subTest(second=second, third=third):
                lab = Lab()
                lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
                summary = lab.ask("vcenter_query", second)
                self.assertIn("ks-vcs7.rainbow.lab 인프라 현황", summary["reply"])     # read from the copy (side calls)
                self.assertIn("**ks-vcs7.rainbow.lab 인프라 토폴로지**", summary["reply"])  # three more side calls, replayed past
                out = lab.ask("vcenter_query", third)
                self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] VM 이어서: 전체 188대 중 16~30번째"), head(out))
                self.assertEqual(lab.nsx.calls, [])
                self.assertEqual(lab.vc9.calls[-1:], [("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7")]
                                 if second != "ks-vcs7 인프라 현황 보여줘" else [])

    def test_r2_3_nothing_left_on_a_legacy_copy_is_not_vcfs_nsx(self):
        # The VM answer is a turn on the copy: its list is gone there. The hand-over moved "나머지" to nsx_query, and the
        # router answered VCF's segments (base too). Now it says there is nothing to continue.
        lab = self.vm_in()
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        lab.ask("vcenter_query", "ks-vcs7 상태 보여줘")
        out = lab.ask("vcenter_query", "나머지 보여줘")
        self.assertEqual(lab.nsx.calls, [])
        self.assertEqual(out.get("error"), "nothing_to_continue", str(out)[:200])
        self.assertTrue(out["reply"].startswith("'ks-vcs7' 에서 이어서 보여줄 내용이 없습니다"), out["reply"])
        self.assertEqual(out["next"][0], "ks-vcs7 VM 상태 보여줘")
        self.assertNotIn("VCF 9 NSX", json.dumps(out, ensure_ascii=False))
        # The user asked vcenter_query: no product the model did not ask is named (demo 11-19, B3: "VCF 의 NSX 목록").
        self.assertNotIn("NSX", out["reply"])
        self.assertIn("다른 환경(VCF)의 목록을 그 뒤로 잇지 않았습니다", out["reply"])

    def test_r2_3_the_reply_names_no_product_whichever_tool_the_model_picked(self):
        # The bug path itself (A's note on #742): the model picked nsx_query (or ops/logs) for "나머지" and the reply
        # named that product under a vCenter list. Called directly with each tool name.
        Lab()                                     # registers the fleet's targets
        target = next(t for t in targets.configured() if t.domain.key == "legacy/ks-vcs7")
        for tool in ("nsx_query", "ops_query", "logs_query", "vcenter_query"):
            out = targets.nothing_to_continue(target, tool, "ks-vcs7 VM 목록 보여줘")
            for product in ("NSX", "Operations", "Logs"):
                self.assertNotIn(product, out["reply"], (tool, product))

    def test_r2_3_too_deep_to_replay_is_said(self):
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        for _ in range(fleet.REPLAY_PAGES):
            lab.ask("vcenter_query", "나머지 보여줘")
        lab.ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
        out = lab.ask("vcenter_query", "나머지 보여줘")
        self.assertEqual(out.get("error"), "nothing_to_continue", str(out)[:200])
        self.assertIn("다시 펼칠 수 있는 쪽보다 깊습니다", out["reply"])
        self.assertEqual(out["next"][0], "ks-vcs7 의 VM 목록 보여줘")
        self.assertEqual(lab.nsx.calls, [])

    # ---- Q7 of the mutation run: the default vCenter's probe keeps what the user continues
    def test_q7_a_probe_of_the_default_vcenter_keeps_last(self):
        from fastmcp import FastMCP
        lab = Lab()
        parent = FastMCP("router-only")
        parent.mount(lab.vc9)
        parent.add_middleware(fleet.make_fleet_middleware(lab.targets))
        G.call_tool(parent, "vcenter_query", {"request": "ks-vcs7 VM 목록 보여줘"})
        G.call_tool(parent, "vcenter_query", {"request": "ks-vcs7 VM 토폴로지 [vm-topology-only] [default-vcenter-only]",
                                              "name": "ks-vcs7"})
        out = json.loads(G.call_tool(parent, "vcenter_query", {"request": "나머지 보여줘"}))
        self.assertTrue(head(out).startswith("[대상(target): legacy/ks-vcs7] VM 이어서: 전체 188대 중 16~30번째"), head(out))
        self.assertEqual(lab.vc9.calls, [("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7")])


class TestReview705Round3(Base):
    """The third independent review of #705 (head 481b806), in the estate of 159: ks-vcs7's own vCenter is connected and
    its VCSA, the VM "ks-vcs7", is in the DEFAULT vCenter's inventory only (each vCenter its own inventory here). Every
    test here failed on 481b806."""

    BASE_HEAD = "[대상(target): legacy/ks-vcs7] "

    def lab159(self, **kw):
        kw.setdefault("vc9", vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0", vcsa="ks-vcs7"))
        kw.setdefault("vc7", vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", vcsa=False))
        return Lab(**kw)

    # ---- R705r3-1: the default vCenter's VM for the single-VM shapes only
    def test_r3_1_the_allowlist(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        for q, name in (("ks-vcs7 VM 상세 정보", ""), ("ks-vcs7 VM 상세정보 보여줘", ""), ("ks-vcs7 VM 정보", ""),
                        ("ks-vcs7 가상머신 상세 정보 알려줘", ""),
                        ("VM ks-vcs7 상세 정보", ""), ("VM ks-vcs7 정보", ""), ("가상머신 ks-vcs7 정보", ""),
                        ("VM ks-vcs7 의 상세 정보", ""), ("VM 상세 정보", "ks-vcs7"), ("VM 상태 보여줘", "ks-vcs7"),
                        ("VM 정보", "ks-vcs7")):
            with self.subTest(q=q, name=name):
                self.assertEqual(fleet.vm_candidate(t7, q, name), "ks-vcs7")
        for q, name in (("ks-vcs7 VM 몇 대야?", ""), ("ks-vcs7 VM 중 꺼져 있는 것", ""), ("ks-vcs7 VM 전원 상태별 개수", ""),
                        ("ks-vcs7 가상머신 전원 상태", ""), ("ks-vcs7 VM 현황", ""), ("ks-vcs7 VM 상태 요약", ""),
                        ("ks-vcs7 VM 이 몇 개야", ""), ("VM ks-vcs7 상태", ""), ("ks-vcs7 VM 알람", ""),
                        ("ks-vcs7 VM 상태", ""), ("ks-vcs7 VM 상태 보여줘", ""), ("ks-vcs7 VM 현황 보여줘", ""),
                        ("ks-vcs7 VM 목록 보여줘", ""), ("ks-vcs7 에 VM 몇 대?", ""), ("ks-vcs7 VM 스냅샷 있어?", ""),
                        ("ks-vcs7 VM 하드웨어 버전", ""), ("ks-vcs7 의 VM 상세 정보", ""), ("ks-vcs7 VMs powered off", ""),
                        ("ks-vcs7 VM CPU 사용량", ""), ("ks-vcs7 의 ks-vcs7 VM 상세 정보", ""), ("ks-vcs7 상세 정보", ""),
                        ("VM 현황", "ks-vcs7"), ("VM 스냅샷 있어?", "ks-vcs7"), ("VM 목록", "ks-vcs7"),
                        ("VM 상태 보여줘", "ks-vcs8"), ("ks-vcs7 VM 상세 정보 " + " " * 20000 + "x", "")):
            with self.subTest(q=q[:40], name=name):
                self.assertEqual(fleet.vm_candidate(t7, q, name), "")

    def test_r3_1_a_question_about_its_vms_is_its_copys(self):
        # Base answered each from ks-vcs7's copy (188 VMs); 481b806 asked the default vCenter (189, its VCSA among them).
        for q, sent, want in (("ks-vcs7 VM 몇 대야?", "VM 몇 대야?", "VM 188대: 켜짐 125, 꺼짐 63."),
                              ("ks-vcs7 VM 중 꺼져 있는 것", "VM 중 꺼져 있는 것", "전체 188대 중 63대가 해당합니다."),
                              ("ks-vcs7 VM 전원 상태별 개수", "VM 전원 상태별 개수", "VM 188대: 켜짐 125, 꺼짐 63."),
                              ("ks-vcs7 가상머신 전원 상태", "가상머신 전원 상태", "전체 188대 중 15대를 표시합니다."),
                              ("ks-vcs7 VM 현황", "VM 현황", "전체 188대 중 15대를 표시합니다."),
                              ("ks-vcs7 VM 상태 요약", "VM 상태 요약", "전체 188대 중 15대를 표시합니다."),
                              ("ks-vcs7 VM 이 몇 개야", "VM 이 몇 개야", "VM 188대: 켜짐 125, 꺼짐 63."),
                              ("VM ks-vcs7 상태", "VM 상태", "전체 188대 중 15대를 표시합니다."),
                              ("ks-vcs7 VMs powered off", "VMs powered off", "전체 188대 중 63대가 해당합니다."),
                              ("ks-vcs7 의 VM 전원 상태별 개수", "VM 전원 상태별 개수", "VM 188대: 켜짐 125, 꺼짐 63."),
                              ("ks-vcs7 VM 알람", "VM 알람", "vCenter 에 트리거된 VM 알람"),
                              ("ks-vcs7 VM 상태 보여줘", "VM 상태 보여줘", "전체 188대 중 15대를 표시합니다."),
                              ("ks-vcs7 VM 하드웨어 버전", "VM 하드웨어 버전", "전체 188대 중 15대를 표시합니다.")):
            with self.subTest(q=q):
                lab = self.lab159()
                out = lab.ask("vcenter_query", q)
                self.assertTrue(head(out).startswith(self.BASE_HEAD + want), head(out)[:160])
                # A VM word beside the name: the copy alone is asked whether it holds a VM ks-vcs7 (R705r4-1); it does
                # not, the name goes. ("ks-vcs7 의 VM …" has none beside it: no probe at all.)
                self.assertEqual(asked(lab.vc7), [(sent, "")])
                self.assertEqual(len(lab.vc7.calls), 1 if " 의 " in q else 2)
                self.assertEqual(lab.vc9.calls, [])
                self.assertNotIn("vm_in", out.get("used") or {})
                self.assertNotIn("확인하지 못해", head(out))
        # The number confirmed after it is not the default vCenter's (QA r1 of #1186, P2-2).
        for flow, said in ((("VM 몇 대야?", "ks-vcs7 VM 몇 대야?"), 'ks-vcs7 VM 188대 맞아?'), (("VM 몇 대야?", "전체 환경 VM 몇 대야?"), "맞아?")):
            lab = self.lab159()
            for q in flow:
                lab.ask("vcenter_query", q)
            for _ in range(2):                                  # asked back, and asked back again
                out = lab.ask("vcenter_query", "총 188대 맞지?")
                self.assertIn("이 vCenter 만의 수가 아닙니다", head(out))
                self.assertIn(said, head(out))
            out = lab.ask("vcenter_query", "총 몇 대야?")
            self.assertIn("이 vCenter 만의 수가 아닙니다", head(out))
            self.assertIn("VM 몇 대야?", head(out))
        lab = self.lab159()
        for q, want in (("ks-vcs7 VM 몇 대야?", "188대"), ("ks-vcs7 VM 이 188대 맞아?", "네, VM 188대입니다"), ("VM 몇 대야?", "VM 189대"),
                        ("총 189대 맞지?", "네, VM 189대입니다")):
            self.assertIn(want, head(lab.ask("vcenter_query", q)), q)
        # The example asks what was counted there, and another product's answer between them changes nothing (QA r2, P3).
        for flow, said in ((("VM 몇 대야?", "ks-vcs7 호스트 몇 대야?"), "ks-vcs7 호스트 4대 맞아?"), (("ks-vcs7 데이터스토어 몇 개야?",), "ks-vcs7 데이터스토어 4개 맞아?"),
                           (("VM 몇 대야?", "ks-vcs7 VM 몇 대야?", None), "ks-vcs7 VM 4대 맞아?")):
            lab = self.lab159()
            for q in flow:
                lab.ask(*(("vcenter_query", q) if q else ("nsx_query", "세그먼트 목록 보여줘")))
            out = head(lab.ask("vcenter_query", "총 4대 맞지?"))
            self.assertIn("이 vCenter 만의 수가 아닙니다", out, flow)
            self.assertIn(said, out, flow)
        lab = self.lab159()
        for tool, q, want in (("vcenter_query", "VM 몇 대야?", "VM 189대"), ("nsx_query", "세그먼트 목록 보여줘", ""), ("vcenter_query", "총 189대 맞지?", "네, VM 189대입니다")):
            self.assertIn(want, head(lab.ask(tool, q)), q)
        # Nor is "꺼진 것만" under ks-vcs7's list the default's of that kind.
        lab = self.lab159()
        for q in ("리눅스 VM 목록", "ks-vcs7 리눅스 VM 목록"):
            lab.ask("vcenter_query", q)
        self.assertTrue(head(lab.ask("vcenter_query", "꺼진 것만 보여줘")).startswith("전체 189대 중 63대가 해당합니다."))
        # "메모리 32GB 이상인 것만" under ks-vcs7's list is not asked of the default one (QA r1 of #1207).
        lab = self.lab159()
        for q in ("VM 목록", "ks-vcs7 VM 목록"):
            lab.ask("vcenter_query", q)
        self.assertNotIn("해당합니다", head(lab.ask("vcenter_query", "메모리 32GB 이상인 것만")))
        # A workload domain's VCSA, the same (review R705r3-1).
        lab = self.lab159(sddc=True, vc9=vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0", vcsa="ks-wld01-vc01"))
        out = lab.ask("vcenter_query", "ks-wld01-vc01 VM 몇 대야?")
        self.assertTrue(head(out).startswith("[대상(target): sddc-a/ks-wld01] VM 188대:"), head(out)[:160])
        self.assertEqual(asked(lab.wld), [("VM 몇 대야?", "")])
        self.assertEqual(lab.vc9.calls, [])

    def test_r3_1_a_single_vm_shape_is_the_default_vcenters_vm(self):
        # The admin's decision (3): 159's "ks-vcs7 VM 상세 정보" is the VCSA, a VM of VCF's default vCenter.
        for q, name in (("ks-vcs7 VM 상세 정보", ""), ("ks-vcs7 VM 정보", ""), ("VM ks-vcs7 상세 정보", ""),
                        ("가상머신 ks-vcs7 정보", ""), ("VM 상태 보여줘", "ks-vcs7")):
            with self.subTest(q=q, name=name):
                lab = self.lab159()
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertTrue(head(out).startswith("[기본 vCenter(ks-vcs9-mgmt.rainbow.lab) 의 VM] ks-vcs7:"), head(out))
                self.assertEqual(out["used"]["vm_in"], "default")
                self.assertEqual(asked(lab.vc9), [(q, name)])
                self.assertEqual(asked(lab.vc7), [])
        # The admin's decision (1): the bare name and "<name> 상세 정보/상태 보여줘", through the hand-over.
        for q in ("ks-vcs7", "ks-vcs7 상세 정보", "ks-vcs7 상태 보여줘"):
            with self.subTest(q=q):
                out = self.lab159().ask("vcenter_query", q)
                self.assertTrue(head(out).startswith("[기본 vCenter(ks-vcs9-mgmt.rainbow.lab) 의 VM] ks-vcs7:"), head(out))
                self.assertEqual(out["next"][0], "ks-vcs7 인프라 현황 보여줘")
        out = self.lab159().ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
        self.assertEqual(out["used"]["infra"], "ks-vcs7.rainbow.lab")

    # ---- R705r3-2: one VM's answer from the default vCenter keeps the copy's list
    def test_r3_2_the_list_continues_after_the_default_vcenters_vm(self):
        for second, name in (("ks-vcs7 VM 상세 정보", ""), ("ks-vcs7 상태 보여줘", ""), ("ks-vcs7 상세 정보", ""),
                             ("VM 상태 보여줘", "ks-vcs7")):
            with self.subTest(second=second, name=name):
                lab = self.lab159()
                lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
                vm = lab.ask("vcenter_query", second, **({"name": name} if name else {}))
                self.assertEqual(vm["used"]["vm_in"], "default")
                out = lab.ask("vcenter_query", "나머지 보여줘")
                self.assertTrue(head(out).startswith(self.BASE_HEAD + "VM 이어서: 전체 188대 중 16~30번째를 표시합니다."), head(out))
                self.assertEqual(asked(lab.vc7)[-1], ("나머지 보여줘", ""))
                self.assertEqual(lab.nsx.calls, [])

    # ---- the replay's pages (mutation run M13, M14)
    def test_r3_the_replay_pages_to_where_the_user_was_and_only_when_needed(self):
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        lab.ask("vcenter_query", "나머지 보여줘")
        # Nothing of the gateway's in between: one call for "나머지", no list asked again (M14).
        self.assertEqual(lab.vc7.calls, [("VM 목록 보여줘", ""), ("나머지 보여줘", "")])
        lab.ask("vcenter_query", "ks-vcs7 인프라 현황 보여줘")
        out = lab.ask("vcenter_query", "나머지 보여줘")
        # The list asked again and paged past the 16-30 the user saw (M13).
        self.assertTrue(head(out).startswith(self.BASE_HEAD + "VM 이어서: 전체 188대 중 31~45번째를 표시합니다."), head(out))

    # ---- R705r3-3: a refused how-to leaves nothing of VCF's to continue
    def test_r3_3_after_a_refused_how_to_nothing_of_vcfs_is_continued(self):
        for tool, q in (("ops_query", "ks-vcs7 심각 알림 어떻게 확인해?"), ("ops_query", "ks-vcs7 vSAN 상태 어떻게 확인해?"),
                        ("logs_query", "ks-vcs7 로그인 실패 기록 어떻게 봐?")):
            with self.subTest(q=q):
                lab = Lab()                                                  # the stand-ins answer with VCF values
                self.assertEqual(lab.ask(tool, q)["error"], "legacy_vcenter_only")
                out = lab.ask(tool, "나머지 보여줘")
                self.assertEqual(out.get("error"), "nothing_to_continue", str(out)[:200])
                self.assertEqual(lab.asked_elsewhere(), [(q, "")])           # the how-to only
                self.assertNotIn("VCF 9 Operations", json.dumps(out, ensure_ascii=False))

    def test_r3_3_a_vcf_question_after_a_legacy_answer_continues_on_vcf(self):
        # The neighbour (mutation run M21): once Operations answered the user, its "나머지" is Operations' again.
        lab = Lab()
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        lab.ask("ops_query", "심각 알림 보여줘")
        out = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotEqual(out.get("error"), "nothing_to_continue", str(out)[:200])
        self.assertEqual(lab.ops.calls[-1], ("나머지 보여줘", ""))


class TestReview705Round4(Base):
    """The focused re-check of #705 (head 1c6c6f1), R705r4-1: where ks-vcs7's VCSA is a VM of its OWN inventory (a
    self-managed VCSA, the most common layout), 1c6c6f1 took the name out of every sentence outside the single-VM
    allowlist and answered the copy's VM list; main sent the sentence whole and answered about that VM. Two checks now:
    the copy alone for any sentence with a VM word beside the name, the default vCenter for the allowlist alone."""

    BASE_HEAD = "[대상(target): legacy/ks-vcs7] "
    PROBE = ("ks-vcs7 VM 토폴로지 [vm-topology-only]", "ks-vcs7")
    # The reviewer's repros (N139, N138/N218 and the rest), none of them a shape of the allowlist but the last.
    REPROS = (("ks-vcs7 VM CPU 사용량", ""), ("ks-vcs7 VM 스냅샷 있어?", ""), ("ks-vcs7 VM 상세", ""),
              ("ks-vcs7 VM의 상세 정보", ""), ("ks-vcs7 VM 의 상세정보", ""), ("ks-vcs7 VM details", ""),
              ("'ks-vcs7' VM 상세 정보", ""), ("VM 현황", "ks-vcs7"), ("VM 상태 요약", "ks-vcs7"),
              ("legacy/ks-vcs7 VM 상세 정보", ""))

    def lab(self, copy, default, **kw):
        kw.setdefault("vc9", vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0", vcsa="ks-vcs7" if default else False))
        kw.setdefault("vc7", vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800",
                                     vcsa="ks-vcs7" if copy else False))
        return Lab(**kw)

    def as_main(self, q, name):
        """What main answered: the sentence whole, to ks-vcs7's own vCenter (a lab of its own, nothing remembered)."""
        lab = self.lab(copy=True, default=False)
        return head(json.loads(G.call_tool(lab.vc7, "vcenter_query", dict({"name": name} if name else {}, request=q))))

    def test_r4_1_a_vm_in_its_own_inventory_is_answered_as_main_did(self):
        for q, name in self.REPROS:
            with self.subTest(q=q, name=name):
                lab = self.lab(copy=True, default=False)
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertEqual(head(out), self.BASE_HEAD + self.as_main(q, name))
                self.assertNotIn("15대를 표시", head(out))                    # not the copy's VM list
                self.assertEqual(lab.vc7.calls, [self.PROBE, (q, name)])
                self.assertEqual(asked(lab.vc9), [])
                if not fleet.vm_candidate(lab.targets[0], q, name):
                    self.assertEqual(lab.vc9.calls, [])                   # the default vCenter is not even probed
                self.assertNotIn("vm_in", out.get("used") or {})

    def test_r4_1_the_mirror_does_not_come_back_on_159(self):
        # 159's layout (the VCSA in the default vCenter only): the same sentences are ks-vcs7's VMs, from its copy.
        for q, name in self.REPROS[:-1] + (("ks-vcs7 VM 몇 대야?", ""), ("VM ks-vcs7 상태", "")):
            with self.subTest(q=q, name=name):
                lab = self.lab(copy=False, default=True)
                out = lab.ask("vcenter_query", q, **({"name": name} if name else {}))
                self.assertTrue(head(out).startswith(self.BASE_HEAD), head(out)[:160])
                self.assertEqual(lab.vc9.calls, [])
                self.assertEqual(lab.vc7.calls[0], self.PROBE)
                self.assertEqual(len(lab.vc7.calls), 2)
                sent = lab.vc7.calls[1]
                self.assertNotIn("ks-vcs7", sent[0] + sent[1])             # the name out, from the sentence or `name`
                self.assertNotIn("확인하지 못해", head(out))

    def test_r4_1_the_allowlist_still_asks_both_and_the_copy_first(self):
        for copy, default, want in ((True, False, "copy"), (True, True, "copy"), (False, True, "default")):
            with self.subTest(copy=copy, default=default):
                lab = self.lab(copy=copy, default=default)
                out = lab.ask("vcenter_query", "ks-vcs7 VM 상세 정보")
                self.assertEqual(lab.vc9.calls[0], self.PROBE)
                self.assertEqual(lab.vc7.calls[0], self.PROBE)
                if want == "copy":
                    self.assertEqual(head(out), self.BASE_HEAD + self.as_main("ks-vcs7 VM 상세 정보", ""))
                    self.assertEqual(asked(lab.vc9), [])
                else:
                    self.assertTrue(head(out).startswith("[기본 vCenter(ks-vcs9-mgmt.rainbow.lab) 의 VM] ks-vcs7:"))
                    self.assertEqual(asked(lab.vc7), [])
        # A list asks no inventory at all, wherever the VM is.
        lab = self.lab(copy=True, default=False)
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        self.assertEqual((lab.vc7.calls, lab.vc9.calls), ([("VM 목록 보여줘", "")], []))

    def test_r4_1_a_copy_probe_out_of_time_takes_the_name_out_as_1c6c6f1_did(self):
        import time
        os.environ["BRCM_TARGET_VM_TIMEOUT"] = "0.3"
        self.addCleanup(os.environ.pop, "BRCM_TARGET_VM_TIMEOUT", None)
        lab = Lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", probe="slow"))
        began = time.perf_counter()
        out = lab.ask("vcenter_query", "ks-vcs7 VM 스냅샷 있어?")
        self.assertLess(time.perf_counter() - began, 2.5)
        self.assertEqual(asked(lab.vc7), [("VM 스냅샷 있어?", "")])
        self.assertEqual(lab.vc9.calls, [])
        self.assertTrue(head(out).startswith(self.BASE_HEAD) and "확인하지 못해" not in head(out), head(out)[:160])

    def test_r4_1_what_is_beside_the_name(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        for q, name, want in (("'ks-vcs7' VM 상세 정보", "", "ks-vcs7"), ("(ks-vcs7) VM 스냅샷", "", "ks-vcs7"),
                              ("VM 'ks-vcs7' 상태", "", "ks-vcs7"), ("legacy/ks-vcs7 VM 상세 정보", "", "legacy/ks-vcs7"),
                              ("ks-vcs7 VMs 정보", "", "ks-vcs7"), ("VM 현황", "ks-vcs7", "ks-vcs7"),
                              ("ks-vcs7's VM 상세 정보", "", ""), ("ks-vcs7 의 VM 상세 정보", "", ""),
                              ("ks-vcs7 VM 목록", "", ""), ("ks-vcs7 의 ks-vcs7 VM 상태", "", ""),
                              ("VM 목록", "ks-vcs7", ""), ("ks-vcs7 스냅샷 있어?", "", ""),
                              ("호스트 상태", "ks-vcs7", ""), ("ks-vcs7 VM 이 ks-vcs7 에 있어?", "", "")):
            with self.subTest(q=q, name=name):
                self.assertEqual(fleet.copy_vm_candidate(t7, q, name), want)
        self.assertEqual(fleet.vm_probe_name(t7, "legacy/ks-vcs7"), "ks-vcs7")
        self.assertEqual(fleet.vm_probe_name(t7, "KS-VCS7"), "KS-VCS7")

    # ---- R705r4-2 and the surviving mutants (M3, M10)
    def test_r4_2_a_plural_is_no_single_vm(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        for q, name in (("ks-vcs7 VMs 정보", ""), ("ks-vcs7 virtual machines 정보", ""), ("VMs ks-vcs7 상세 정보", ""),
                        ("VMs 정보", "ks-vcs7"), ("virtual machines 상세 정보", "ks-vcs7")):
            with self.subTest(q=q, name=name):
                self.assertEqual(fleet.vm_candidate(t7, q, name), "")
        self.assertEqual(fleet.vm_candidate(t7, "ks-vcs7 virtual machine 정보"), "ks-vcs7")
        self.assertEqual(fleet.vm_candidate(t7, "VM 정보", "ks-vcs7"), "ks-vcs7")
        lab = self.lab(copy=False, default=True)
        out = lab.ask("vcenter_query", "ks-vcs7 VMs 정보")
        self.assertEqual(lab.vc9.calls, [])
        self.assertTrue(head(out).startswith(self.BASE_HEAD + "전체 188대"), head(out)[:160])

    def test_m3_words_before_the_name_are_no_single_vm_shape(self):
        t7 = legacy("ks-vcs7.rainbow.lab")
        for q in ("어제 ks-vcs7 VM 정보", "지난주 ks-vcs7 VM 상세 정보", "꺼진 ks-vcs7 VM 정보"):
            with self.subTest(q=q):
                self.assertEqual(fleet.vm_candidate(t7, q), "")
                lab = self.lab(copy=False, default=True)
                out = lab.ask("vcenter_query", q)
                self.assertEqual(lab.vc9.calls, [])
                self.assertNotIn("vm_in", out.get("used") or {})
                self.assertTrue(head(out).startswith(self.BASE_HEAD), head(out)[:160])

    def test_m10_after_a_document_how_to_operations_continues(self):
        # The how-to's document is what the user read: its "나머지" is Operations' again, not "nothing of ks-vcs7".
        lab = Lab(ops=DOC_ANSWER)
        lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
        self.assertNotEqual(lab.ask("ops_query", "ks-vcs7 CPU 사용률 확인하는 방법").get("error"), "legacy_vcenter_only")
        out = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotEqual(out.get("error"), "nothing_to_continue", str(out)[:200])
        self.assertEqual(lab.ops.calls[-1], ("나머지 보여줘", ""))


class TestLongInput(unittest.TestCase):
    """The new sentence tests stay linear on the long inputs of #640 (the hand-over folds blanks, the router may not)."""

    def test_the_patterns_stay_linear(self):
        import time
        t7 = legacy("ks-vcs7.rainbow.lab")
        n = 100_000
        for text in ("ks-vcs7" + " " * n + "상세", "상세" + " " * n + "x", "전체 환경" + " " * n + "x",
                     "ks-vcs7 " * (n // 8), "상태 " * (n // 3), "vCenter" + " " * n + "별",
                     "ks-vcs7 VM" + " 상세 정보" * (n // 6), "VM " * (n // 3) + "ks-vcs7 정보"):
            began = time.process_time()
            T.summary_only(fleet.without_target_name(t7, text)), T.asks_all(text), T.plain_question(text)
            fleet.names_target(t7, text), fleet.vm_candidate(t7, text), fleet.vm_candidate(t7, text, "ks-vcs7")
            fleet.copy_vm_candidate(t7, text), fleet.copy_vm_candidate(t7, text, "ks-vcs7"), fleet.names_an_object(t7, text)
            self.assertLess(time.process_time() - began, 1.0, text[:20])


class TestMerge(unittest.TestCase):

    def test_a_refusal_of_one_target_is_said_not_dropped(self):
        out = T.merge(ALL_Q, [T.Asked("a", "", {"ok": True, "status": "ok", "headline": "클러스터 1개",
                                                 "data": {"table": "| x |"}}),
                              T.Asked("b", "b", {"error": "no_match", "detail": "모르는 질문"}, version="vSphere 7.0"),
                              T.Asked("c", "c", None, "연결 실패(ConnectionError)")], 2800)
        self.assertIn("[대상(target): a] 클러스터 1개", out["reply"])
        self.assertIn("[대상(target): b · vSphere 7.0] 답하지 못함(not answered): 모르는 질문", out["reply"])
        self.assertIn("[대상(target): c] 응답 없음(no answer): 연결 실패(ConnectionError)", out["reply"])
        self.assertEqual(out["used"]["asked"], ["a", "b", "c"])

    def test_nobody_answered_is_not_ok(self):
        out = T.merge(ALL_Q, [T.Asked("a", "", None, "timeout"), T.Asked("b", "b", None, "timeout")], 2800)
        self.assertFalse(out["ok"])
        self.assertIn("0곳이 답함", out["reply"])

    def test_a_reply_with_its_table_keeps_the_headline_when_the_table_goes(self):
        table = "\n".join(f"| h{i} | x |" for i in range(80))
        out = T.merge(ALL_Q, [T.Asked("a", "", {"headline": "호스트 80대", "reply": "호스트 80대\n\n" + table})], 600)
        self.assertIn("[대상(target): a] 호스트 80대", out["reply"])
        self.assertNotIn("| h79 |", out["reply"])


class TestLegacyCauseIsUpgradeGuidance(Base):
    """The admin, 2026-11-17 18:41: a cause analysis of a legacy vCenter is not done -- Operations and Logs are not
    connected for it -- and the answer says so, recommends VCF 9 and lists the upgrade documents the loaded KB holds,
    with chips that open them (targets.upgrade_reply). Every vCenter here runs the real product over the repository's
    kb/vcenter, so the documents are the ones the document search really finds."""

    KB = None
    # The admin, 11-17 21:39: only part of the analysis can be done, and the vCenter's own alarms are shown.
    LEAD7 = "ks-vcs7(vSphere 7.0)은 vCenter 정보만 연결돼 있어 원인 분석은 일부만 가능합니다."
    TABLE = "| 알람 | 대상 | 상태 | 시각 | 확인 |"
    
    DOCS = ["KB 440630 Upgrade Paths to VCF 9.1. 보여줘",
            "Supported Components and Scenarios to Converge to VCF (p.2517) 보여줘",
            "Upgrading to VCF Operations 9.1 (p.2540) 보여줘"]
    HEADS = ["KB 440630 · Upgrade Paths to VCF 9.1.",
             "VCF 9.1 문서 p.2517 · Supported Components and Scenarios to Converge to VCF",
             "VCF 9.1 문서 p.2540 · Upgrading to VCF Operations 9.1"]
    CAUSES = ["ks-vcs7 응답없음 원인 분석", "ks-vcs7 뭐가 문제야 원인 분석해줘", "ks-vcs7 왜 빨간색이야", "ks-vcs7 느려졌어",
              "ks-vcs7 장애 원인 알려줘", "ks-vcs7 무슨 일이야", "ks-vcs7 의 ks-esx7-01 응답없음 원인 분석",
              "ks-vcs7 vMotion 실패 원인"]        # the last: logs_incident's cause route, taken from the query tools only
    # A legacy vCenter's other sentences and the VCF objects' cause analysis: the answer main gives, byte for byte.
    NEIGHBOURS = [("ops_query", "ks-vcs7 vSAN 상태 보여줘"), ("vcenter_query", "ks-vcs7 vSAN 상태 보여줘"),
                  ("vcenter_query", "ks-vcs7 인프라 현황 보여줘"), ("vcenter_query", "ks-vcs7 호스트 목록 보여줘"),
                  ("ops_query", "ks-vcs7 원인 분석 방법"), ("vcenter_query", "ks-vcs7 원인 분석 방법 알려줘"),
                  ("ops_query", "ks-vcs7 CPU 사용률 보여줘"), ("vcenter_query", "ks-vcs7 VM 상세 정보"),
                  ("ops_query", "ks-vcs70 응답없음 원인 분석"), ("ops_query", "ks-vcs7 과 ks-vcs8 응답없음 원인 분석"),
                  ("ops_query", "esx11 응답없음 원인 분석"), ("vcenter_query", "esx11 응답없음 원인 분석"),
                  ("logs_query", "ks-vcs7 최근 로그인 실패 기록 보여줘"), ("ops_query", "ks-vcs7 NTP 알림 왜 떠?"),
                  ("vcenter_query", "ks-vcs7 트리거된 알람 보여줘"), ("nsx_query", "ks-vcs8 세그먼트 목록"),
                  ("vcenter_query", "전체 환경 클러스터 목록 보여줘")]

    @classmethod
    def setUpClass(cls):
        kb = os.path.join(G.ROOT, "kb", "vcenter")
        if not os.path.isfile(os.path.join(kb, "kb-vcf91-vcenter-20261006.tar")):
            raise unittest.SkipTest("kb/vcenter not in this checkout")
        from vcenter_mcp.kb import KnowledgeBase
        cls.KB = KnowledgeBase(source=kb).load()

    def setUp(self):
        super().setUp()
        self._build = VC_DEMO.build
        VC_DEMO.build = self.with_kb

    def tearDown(self):
        VC_DEMO.build = self._build
        super().tearDown()

    def with_kb(self, cap=1000):
        svc = self._build(cap)
        if self.KB is not None:
            svc.kb = self.KB
        return svc

    def warm(self, lab):
        lab.ask("vcenter_query", "VMware 인프라 현황 보여줘")       # reads each vcenter_server_info: the version is known

    def guided(self, out, lead=LEAD7, name="ks-vcs7", docs=None):
        self.assertEqual(out.get("error"), "legacy_cause_upgrade", str(out)[:300])
        self.assertEqual(out["used"]["source"], "gateway-legacy-upgrade")
        self.assertTrue(out["reply"].startswith(lead + " "), out["reply"])
        self.assertEqual(out["next"], (self.DOCS if docs is None else docs) + [f"{name} 트리거된 알람 보여줘"])

    def test_the_admins_sentence_from_every_tool(self):
        for tool in ("vcenter_query", "ops_query", "logs_query", "nsx_query"):
            with self.subTest(tool=tool):
                lab = Lab()
                self.warm(lab)
                before = len(asked(lab.vc9))
                out = lab.ask(tool, "ks-vcs7 응답없음 원인 분석")
                self.guided(out)
                for line in self.HEADS[:2]:
                    self.assertIn(line, out["reply"])
                self.assertIn("vCenter 로만 연결돼 있어(Operations·Logs 없음)", out["reply"])
                self.assertIn(" 아래는 vCenter 가 띄운 트리거된 알람이고, 원인을 단정하지 않습니다.\n" + self.TABLE, out["reply"])
                self.assertIn("| Host connection and power state | vc7-esx11.rainbow.lab | red |", out["reply"])
                self.assertIn("전체 원인 분석(지표·로그 상관)은 VCF 9 으로 업그레이드하면 가능합니다.", out["reply"])
                self.assertEqual(lab.asked_elsewhere(), [])
                self.assertEqual(len(asked(lab.vc9)), before)                 # the mounted vCenter is not asked
                # Its alarms and the document search, side by side (any order), from ks-vcs7's own copy.
                self.assertEqual(sorted(q for q, _ in asked(lab.vc7)[-3:]),
                                 sorted([T.ALARM_QUESTION] + list(T.UPGRADE_QUESTIONS)))

    def test_ks_vcs8_says_its_own_version(self):
        lab = Lab()
        self.warm(lab)
        out = lab.ask("vcenter_query", "ks-vcs8 뭐가 문제야 원인 분석해줘")
        self.guided(out, lead=self.LEAD7.replace("ks-vcs7(vSphere 7.0)", "ks-vcs8(vSphere 8.0)"), name="ks-vcs8")

    def test_an_unread_version_is_not_said(self):
        out = Lab().ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"))

    def test_the_cause_shapes_and_the_name_argument(self):
        lab = Lab()
        self.warm(lab)
        for q in self.CAUSES:
            for tool in ("vcenter_query", "ops_query", "logs_query"):
                with self.subTest(q=q, tool=tool):
                    self.guided(lab.ask(tool, q))
        self.guided(lab.ask("ops_query", "응답없음 원인 분석해줘", name="ks-vcs7"))
        self.assertEqual(lab.asked_elsewhere(), [])

    def test_every_chip_opens_its_document(self):
        lab = Lab(ops=DOC_HANDOFF)
        out = lab.ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"))
        for chip, want in zip(out["next"], self.HEADS):
            self.assertNotIn("ks-vcs", chip)                     # the gate would refuse a chip that names it
            # vCenter's own documents, and Operations' documentation hand-off (its real reply shape) moved there.
            for tool in ("vcenter_query", "ops_query"):
                with self.subTest(chip=chip, tool=tool):
                    got = lab.ask(tool, chip)
                    self.assertEqual(got.get("headline"), want, str(got)[:300])
                    self.assertEqual(got.get("source"), "kb")
        alarms = lab.ask("vcenter_query", out["next"][-1])
        self.assertTrue(head(alarms).startswith("[대상(target): legacy/ks-vcs7]"), head(alarms))

    def test_the_chips_from_nsx_query_with_the_real_nsx_product(self):
        nsx_kb = os.path.join(G.ROOT, "kb", "nsx")
        if not os.path.isdir(nsx_kb):
            self.skipTest("kb/nsx not in this checkout")
        import importlib.util
        from fastmcp import FastMCP
        from nsx_mcp.config import Config as NsxConfig
        from nsx_mcp.spec_index import ApiIndex as NsxIndex
        from nsx_mcp.tools import ToolService as NsxService, slim_result as nsx_slim
        spec = importlib.util.spec_from_file_location("upgrade_nsx_demo", os.path.join(G.SERVERS, "nsx-mcp", "tests",
                                                                                       "demo_dryrun.py"))
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)
        svc = NsxService(NsxConfig(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                                   lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=nsx_kb),
                         NsxIndex(), demo.FakeNsx())
        nsx = FastMCP("nsx")

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            return nsx_slim(await svc.query(request=request, limit=15))
        lab = Lab(nsx=nsx)
        out = lab.ask("nsx_query", "ks-vcs7 장애 원인")
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"))
        for chip in out["next"][:-1]:
            with self.subTest(chip=chip):
                got = lab.ask("nsx_query", chip)
                self.assertEqual(got.get("source"), "kb", str(got)[:300])
                self.assertTrue(str(got.get("headline") or "").startswith(chip.split(" (p.")[0][:9]) or
                                any(h == got.get("headline") for h in self.HEADS), got.get("headline"))

    def test_within_the_cap_at_every_cap(self):
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                os.environ["BRCM_LEGACY_UPGRADE_CHARS"] = str(cap)
                lab = Lab()
                self.warm(lab)
                raw = lab.raw("ops_query", "ks-vcs7 응답없음 원인 분석")
                out = json.loads(raw)
                self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)), cap)
                self.assertTrue(out["reply"].startswith(self.LEAD7), out["reply"])
                self.assertEqual(out["next"][-1], "ks-vcs7 트리거된 알람 보여줘")
                shown = out["used"]["shown"]
                self.assertEqual(out["next"][:-1], self.DOCS[:shown])
                # The titles and documents go before the alarm rows; at 1,000 the first document, its chip and the
                # alarms' count stay.
                self.assertEqual((shown, out["used"]["alarms_shown"]), {2800: (3, 2), 1500: (3, 2), 1000: (1, 0)}[cap])
                if cap == 1000:
                    self.assertIn("트리거된 알람 2개(red 1, yellow 1 — vCenter 전체)", out["reply"])
                else:
                    self.assertIn("| Host connection and power state |", out["reply"])

    def test_no_kb_says_none_was_found(self):
        self.KB, keep = None, self.KB
        try:
            VC_DEMO.build = self._build
            out = Lab().ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        finally:
            self.KB = keep
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"), docs=[])
        self.assertIn("적재된 KB 에서 업그레이드 문서를 찾지 못했습니다.", out["reply"])

    def test_the_reply_points_below_only_at_what_a_chip_asks(self):
        # "(아래 질문)" beside host and cluster lists sent the reader to chips that are not there (review R721-1).
        out = Lab().ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        self.assertNotIn("목록(아래 질문)", out["reply"])
        self.assertIn("ks-vcs7 트리거된 알람 보여줘", out["next"])

    def test_the_named_object_gets_its_own_alarms(self):
        # "vc7-esx11" is the host the table names "vc7-esx11.rainbow.lab" (the product's own match, its first label).
        lab = Lab()
        out = lab.ask("ops_query", "ks-vcs7 의 vc7-esx11 응답없음 원인 분석")
        self.assertIn("아래는 vCenter 가 'vc7-esx11.rainbow.lab' 에 띄운 트리거된 알람이고", out["reply"])
        self.assertIn("| Host connection and power state | vc7-esx11.rainbow.lab |", out["reply"])
        self.assertNotIn("Consolidation Needed", out["reply"])
        self.assertEqual(out["used"]["alarms"]["of_object"], 1)
        self.assertEqual(lab.asked_elsewhere(), [])
        # Words the vCenter does not take for one of its objects are not named (review R721c-2): the whole table.
        for q in ("ks-vcs7 의 ks-esx7-01 응답없음 원인 분석", "ks-vcs7 vSphere-HA 장애 원인", "ks-vcs7 CVE-2024-37079 장애 원인",
                  "ks-vcs7 Host-connection 장애 원인"):
            with self.subTest(q=q):
                out = lab.ask("ops_query", q)
                self.assertTrue(out["reply"].startswith(self.LEAD7.replace("vSphere 7.0", "레거시 vCenter")
                                                        + " 아래는 vCenter 가 띄운 트리거된 알람이고"), out["reply"][:160])
                self.assertNotIn("object", out["used"]["alarms"])
                self.assertIn("Consolidation Needed", out["reply"])

    def test_a_named_host_past_the_cut_table_is_found(self):
        # 40 alarms: the copy cuts its table to its cap, and a host with a red alarm past the cut read as "no alarm"
        # when its rows were picked from that table (review R721c-1). The copy is asked by name and picks them itself.
        rows = [{"alarm": f"Host hardware sensor status alarm number {i}", "entity": f"esx{i:02d}.rainbow.lab",
                 "entity_type": "vim.HostSystem", "status": "red" if i % 2 else "yellow",
                 "time": f"2026-11-17 10:{i:02d}:00", "acknowledged": False} for i in range(40)]
        build = VC_DEMO.build

        def many(cap=1000):
            svc = build(cap)

            async def triggered():
                return [dict(r) for r in rows]
            svc.vim.collect_triggered_alarms = triggered
            return svc
        VC_DEMO.build = many
        try:
            lab = Lab()
        finally:
            VC_DEMO.build = build
        whole = lab.ask("vcenter_query", "ks-vcs7 트리거된 알람 보여줘")
        self.assertNotIn("vc7-esx01.rainbow.lab |", json.dumps(whole, ensure_ascii=False))   # past the copy's cut
        out = lab.ask("ops_query", "ks-vcs7 의 vc7-esx01 응답없음 원인 분석")
        self.assertIn("아래는 vCenter 가 'vc7-esx01.rainbow.lab' 에 띄운 트리거된 알람이고", out["reply"])
        self.assertIn("| Host hardware sensor status alarm number 1 | vc7-esx01.rainbow.lab | red |", out["reply"])
        self.assertNotIn("걸린 트리거된 알람은 없고", out["reply"])

    def test_a_slow_named_read_keeps_the_whole_table(self):
        # Only the named read is slow: the whole table stands and no object is named (review R721d-1).
        from fastmcp import FastMCP
        lab = Lab()
        inner = lab.targets[0].servers["vcenter"]
        slow = FastMCP("slow-named")

        @slow.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            from fastmcp import Client
            from brcm_mcp.handover import result_payload
            if name:
                await asyncio.sleep(5)
            async with Client(inner) as client:
                return result_payload(await client.call_tool("vcenter_query", {"request": request, "name": name},
                                                             raise_on_error=False))
        lab.targets[0].servers["vcenter"] = slow
        # Three seconds, not one: on a loaded CI runner the read that is NOT slow took over a second too and the
        # test failed on the clock, not on the code (run of #1081, 2026-12-15 -- the suite took 887 s that time).
        os.environ["BRCM_LEGACY_UPGRADE_TIMEOUT"] = "3"
        out = lab.ask("ops_query", "ks-vcs7 의 vc7-esx11 응답없음 원인 분석")
        self.assertTrue(out["reply"].startswith(self.LEAD7.replace("vSphere 7.0", "레거시 vCenter")
                                                + " 아래는 vCenter 가 띄운 트리거된 알람이고"), out["reply"][:200])
        self.assertIn("Consolidation Needed", out["reply"])
        self.assertNotIn("not_read", out["used"]["alarms"])

    def test_a_long_object_name_with_many_alarms_stays_within_1000(self):
        t7 = Lab().targets[0]
        rows = [{"alarm": f"Alarm {i}", "entity": "e", "status": "red", "time": "t", "acknowledged": "예"} for i in range(15)]
        long = "a-very-long-virtual-machine-name-for-the-test." + "x" * 34
        for mine in (rows, []):
            with self.subTest(rows=len(mine)):
                named = T.Alarms(mine, len(mine), len(mine), 0, resolved=long)
                out = T.upgrade_reply(t7, "ops_query", [], "", limit=1000, alarms=T.Alarms(rows, 40, 30, 10, named=named),
                                      obj="x")
                self.assertLessEqual(T._wire_len(out), 1000)
                self.assertIn(long[:39] + "…", out["reply"].split("\n")[0])

    def test_an_object_of_that_vcenter_with_no_alarm_is_said_so(self):
        t7 = Lab().targets[0]
        rows = [{"alarm": "a", "entity": "esx11.lab", "status": "red", "time": "t", "acknowledged": "예"}]
        named = T.Alarms([], 0, 0, 0, resolved="esx05.lab")
        out = T.upgrade_reply(t7, "ops_query", [], "", alarms=T.Alarms(rows, 1, 1, 0, named=named), obj="esx05")
        self.assertIn("'esx05.lab' 에 걸린 트리거된 알람은 없고(이 vCenter 전체 1개), 아래는 vCenter 전체 알람입니다", out["reply"])
        self.assertEqual(out["used"]["alarms"]["of_object"], 0)
        # A long name is cut in the first sentence: the 1,000 cap holds (review R721c-3).
        named = T.Alarms([], 0, 0, 0, resolved="x" * 40 + ".very-long-domain.example.lab")
        out = T.upgrade_reply(t7, "ops_query", [], "", limit=1000, alarms=T.Alarms(rows, 1, 1, 0, named=named), obj="x")
        self.assertLessEqual(T._wire_len(out), 1000)

    def test_no_alarms_and_unread_alarms_are_said_as_they_are(self):
        t7 = Lab().targets[0]
        out = T.upgrade_reply(t7, "ops_query", [], "", alarms=T.Alarms([], 0, 0, 0))
        self.assertIn("이 vCenter 에 트리거된 알람은 없습니다 — 문제가 없다는 뜻은 아니며", out["reply"])
        self.assertNotIn(self.TABLE, out["reply"])
        out = T.upgrade_reply(t7, "ops_query", [], "", alarms=T.Alarms([], 0, 0, 0, "시간 초과"))
        self.assertIn("vCenter 의 트리거된 알람도 읽지 못했습니다(시간 초과)", out["reply"])
        self.assertEqual(out["used"]["alarms"]["not_read"], "시간 초과")
        # The product's own count when it sent fewer rows than it counted (its cap): the rest is a line and a chip.
        rows = [{"alarm": f"a{i}", "entity": f"h{i}", "status": "red", "time": "t", "acknowledged": "예"} for i in range(3)]
        out = T.upgrade_reply(t7, "ops_query", [], "", alarms=T.Alarms(rows, 20, 12, 8))
        self.assertIn("표에 없는 알람 17개 더(red 12, yellow 8 — vCenter 전체) — 전체는 아래 질문 \"ks-vcs7 트리거된 알람 보여줘\".",
                      out["reply"])

    def test_many_alarms_stay_within_the_cap_with_the_first_sentence(self):
        t7 = Lab().targets[0]
        rows = [{"alarm": f"Alarm {i} with a long name", "entity": f"esx{i:02d}.rainbow.lab", "status": "red",
                 "time": "2026-10-27 10:12 KST", "acknowledged": "예"} for i in range(15)]
        docs = [T.Doc(h, c, f"k{i}") for i, (h, c) in enumerate(zip(self.HEADS, self.DOCS))]
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                out = T.upgrade_reply(t7, "ops_query", docs, "", limit=cap, alarms=T.Alarms(rows, 15, 15, 0))
                self.assertLessEqual(T._wire_len(out), cap)
                self.assertTrue(out["reply"].startswith("ks-vcs7(레거시 vCenter)은 vCenter 정보만 연결돼 있어 원인 분석은 "
                                                        "일부만 가능합니다. 아래는"), out["reply"][:120])
                self.assertEqual(out["next"][-1], "ks-vcs7 트리거된 알람 보여줘")
                self.assertLessEqual(out["used"]["alarms_shown"], T.ALARM_ROWS[0])
                self.assertIn("알람", out["reply"].split("\n")[1])

    def test_a_failed_alarm_read_is_said_in_the_first_sentence(self):
        lab = Lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", broken=RuntimeError("down")))
        out = lab.ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        first = out["reply"].split("\n")[0]
        self.assertIn("vCenter 의 트리거된 알람도 읽지 못했습니다(", first)
        self.assertNotIn(self.TABLE, out["reply"])

    def test_a_guidance_that_raised_is_mains_refusal_and_asks_nothing_elsewhere(self):
        # The hand-over gates the call again without the cause judgement (rule 3): main's answer, not Ops/Logs/NSX.
        keep = T.upgrade_reply

        def boom(*args, **kwargs):
            raise RuntimeError("broken guidance")
        T.upgrade_reply = boom
        try:
            for tool in ("ops_query", "logs_query", "nsx_query"):
                with self.subTest(tool=tool):
                    lab = Lab()
                    out = lab.ask(tool, "ks-vcs7 응답없음 원인 분석")
                    self.assertEqual(out.get("error"), "legacy_vcenter_only", str(out)[:300])
                    self.assertEqual(lab.asked_elsewhere(), [])
        finally:
            T.upgrade_reply = keep

    def test_a_failed_or_slow_search_says_why(self):
        lab = Lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", broken=RuntimeError("down")))
        out = lab.ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"), docs=[])
        self.assertIn("업그레이드 관련 문서를 찾지 못했습니다(문서 검색 실패", out["reply"])
        os.environ["BRCM_LEGACY_UPGRADE_TIMEOUT"] = "0.3"
        lab = Lab(vc7=vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", slow=1.0))
        out = lab.ask("logs_query", "ks-vcs7 응답없음 원인 분석")
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"), docs=[])
        self.assertIn("업그레이드 관련 문서를 찾지 못했습니다(시간 초과).", out["reply"])

    def test_the_rest_after_it_is_still_the_users_list(self):
        # The document questions went to ks-vcs7's copy outside the router: its next "나머지" is the user's list again
        # (fleet's replay), the same page as with no guidance in between.
        def pages(between):
            lab = Lab()
            first = lab.ask("vcenter_query", "ks-vcs7 VM 목록 보여줘")
            if between:
                self.guided(lab.ask("ops_query", "ks-vcs7 응답없음 원인 분석"),
                            lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"))
            return first, lab.raw("vcenter_query", "나머지 보여줘")
        first, plain = pages(False)
        self.assertIn("나머지 보여줘", "".join(x for x in first.get("next") or [] if isinstance(x, str)))
        _, guided = pages(True)
        self.assertEqual(guided, plain)
        self.assertTrue(head(json.loads(guided)).startswith("[대상(target): legacy/ks-vcs7]"), guided[:200])

    def test_neighbours_are_byte_identical_to_the_guidance_off(self):
        for tool, q in self.NEIGHBOURS:
            with self.subTest(tool=tool, q=q):
                os.environ["BRCM_LEGACY_UPGRADE"] = "off"
                off = Lab().raw(tool, q)
                os.environ["BRCM_LEGACY_UPGRADE"] = "on"
                on = Lab().raw(tool, q)
                self.assertEqual(still(on), still(off))
                self.assertNotIn("legacy_cause_upgrade", on)

    def test_off_is_the_refusal(self):
        os.environ["BRCM_LEGACY_UPGRADE"] = "off"
        lab = Lab()
        out = lab.ask("ops_query", "ks-vcs7 응답없음 원인 분석")
        self.assertEqual(out.get("error"), "legacy_vcenter_only")
        self.assertEqual(asked(lab.vc7), [])

    def test_the_decision_does_not_depend_on_what_is_mounted(self):
        # A gateway with vCenter alone and the legacy vCenters beside it: the same sentence is the same guidance.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        lab = Lab()
        parent = FastMCP("vc-only")
        parent.mount(lab.vc9)
        parent.add_middleware(make_middleware({"vcenter_query"}))
        parent.add_middleware(T.make_all_targets_middleware(lab.targets))
        parent.add_middleware(fleet.make_fleet_middleware(lab.targets))
        out = json.loads(G.call_tool(parent, "vcenter_query", {"request": "ks-vcs7 왜 빨간색이야"}))
        self.guided(out, lead=self.LEAD7.replace("vSphere 7.0", "레거시 vCenter"))

    def test_with_no_legacy_target_nothing_changes(self):
        # One infrastructure (no fleet): the gate has no target, the VCF object's analysis is as on main.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        outs = []
        for switch in ("off", "on"):
            os.environ["BRCM_LEGACY_UPGRADE"] = switch
            T.configure([])
            infra.configure([])
            vc = vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0")
            parent = FastMCP("one")
            for m in (vc, stand_in("ops_query", "ops"), stand_in("logs_query", "logs")):
                parent.mount(m)
            parent.add_middleware(make_middleware({"vcenter_query", "ops_query", "logs_query"}))
            outs.append([G.call_tool(parent, t, {"request": q}) for t, q in
                         (("ops_query", "esx11 응답없음 원인 분석"), ("ops_query", "ks-vcs7 응답없음 원인 분석"),
                          ("vcenter_query", "ks-vcs7 왜 빨간색이야"))])
        self.assertEqual(outs[0], outs[1])


class TestTheLedgersVmIsNotPutIntoAnotherSubject(Base):
    """159, 12-23 (run 51067254959): behind the gateway the ledger tells vCenter which VM the user last saw. With the real
    spec's VM hardware paths "물리 NIC 링크 상태 보여줘" took that VM and was `no host named 'bvx-mcp'`."""

    def test_the_hosts_nics_after_a_vm(self):
        paths = VC_DEMO.SPEC["paths"]
        one = next(p for p in paths if p.endswith("/vm/{vm}"))
        item = deepcopy(paths[one])
        item["get"].update(operationId="Vm_hardware_ethernet", summary="List the hardware ethernet of the virtual machine")
        with mock.patch.dict(paths, {f"{one}/hardware/ethernet": item}):
            for first in ("bvx-testvm01 VM 상태 알려줘", "bvx-testvm01 VM 정보"):
                for q, vm in (("물리 NIC 링크 상태 보여줘", None), ("이 VM 스냅샷", "bvx-testvm01"), ("NIC 보여줘", "bvx-testvm01")):
                    ledger.reset()
                    lab = Lab()
                    lab.ask("vcenter_query", first)
                    out = lab.ask("vcenter_query", q)
                    self.assertIsNone(out.get("error"), (first, q))
                    self.assertEqual(out.get("resolved_name"), vm, (first, q))
        ledger.reset()


class TestAShortQuestionGoesOnFromTheVmJustShown(Base):
    """"IP 주소는?" after one VM's answer is that VM's (vCenter's vm_detail.short_ask), read from the ledger's follow. Any
    other answer in between ends it: another vCenter's, another product's, an error, one of the gateway's own (S1 of the first
    QA). With the follow off or only watched there is nothing to go on from, and it is asked as a first question."""

    def talk(self, follow, *chat):
        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW": follow} if follow else {}):
            if not follow:
                os.environ.pop("BRCM_LEDGER_FOLLOW", None)
            ledger.reset()
            self.addCleanup(ledger.reset)
            lab = Lab()
            for tool, q in chat:
                out = lab.ask(tool, q)
            return out

    def test_it_goes_on(self):
        for follow in ("", "read"):
            for first in ("bvx-testvm01 VM 상태", "bvx-testvm01 스냅샷 있어?", "bvx-testvm01 토폴로지 보여줘"):
                for q in ("IP 주소는?", "스냅샷은?"):
                    out = self.talk(follow, ("vcenter_query", first), ("vcenter_query", q))
                    self.assertEqual(out.get("resolved_name"), "bvx-testvm01", (follow, first, q))

    def test_another_answer_in_between(self):
        for tool, between in (("vcenter_query", "ks-vcs7 VM 목록 보여줘"), ("ops_query", "CPU 사용률 보여줘"), ("vcenter_query", "esx99 상태"),
                              ("vcenter_query", "등록된 인프라 목록 보여줘"), ("ops_query", "주요 이슈 정리해줘"), ("vcenter_query", "상태 어때?"),
                              ("vcenter_query", "호스트 목록 보여줘")):
            out = self.talk("", ("vcenter_query", "bvx-testvm01 VM 상태"), (tool, between), ("vcenter_query", "스냅샷은?"))
            self.assertIsNone(out.get("resolved_name"), between)

    def test_with_the_follow_not_read_it_is_a_first_question(self):
        for follow in ("off", "on", "shadow"):
            out = self.talk(follow, ("vcenter_query", "bvx-testvm01 VM 상태"), ("vcenter_query", "스냅샷은?"))
            self.assertIsNone(out.get("resolved_name"), follow)

    def test_operations_is_asked_of_the_vm_just_shown(self):
        # 158, 12-29: "이 VM CPU 사용률은?" right after a VM's answer was asked back.
        first, back = ("vcenter_query", "bvx-testvm01 VM 상태"), "어느 VM 인지 이름을 붙여"

        def named(follow, *chat):
            seen = []
            real = handover.vm_just_shown

            def spy(*a):
                seen.append(real(*a))
                return seen[-1]
            with mock.patch.object(handover, "vm_just_shown", spy):
                out = self.talk(follow, *chat)
            return seen[-1], json.dumps(out, ensure_ascii=False)
        for q in ("이 VM CPU 사용률은?", "이 VM 메모리 사용률 추이", "어제 그 VM CPU 어때?"):
            for follow in ("", "read"):
                got, out = named(follow, first, ("ops_query", q))
                self.assertEqual(got, "bvx-testvm01", (follow, q))
                self.assertNotIn(back, out)
                self.assertIn(vc_tools._ASSUMED_VM.format("bvx-testvm01"), out, q)      # one conversation for every user: which VM is always said
            for follow in ("off", "on", "shadow"):
                self.assertEqual(named(follow, first, ("ops_query", q))[0], "", (follow, q))
        self.assertEqual(vc_tools._ASSUMED_VM, handover.ASSUMED_VM)
        self.assertNotIn("직전에 다룬", named("", first, ("ops_query", "bvx-testvm01 CPU 사용률은?"))[1])
        # Another vCenter's VM, the object group not read, and a ledger that rests: asked back.
        turn = handover.Turn()
        args = ("ops_query", "이 VM CPU 사용률은?", {})
        turn.one_vm, turn.follow = ("", "a-vm"), {"": {"ts": time.time(), "slot": {}}}
        self.assertEqual(handover.vm_just_shown(turn, *args), "a-vm")
        self.assertEqual(handover.vm_just_shown(turn, "vcenter_query", *args[1:]), "")
        with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest"}):
            self.assertEqual(handover.vm_just_shown(turn, *args), "")
        turn.unread = time.monotonic()
        self.assertEqual(handover.vm_just_shown(turn, *args), "")
        turn.unread, turn.one_vm = None, ("legacy/ks-vcs7", "a-vm")
        self.assertEqual(handover.vm_just_shown(turn, *args), "")
        self.assertEqual(named("", ("vcenter_query", "ks-vcs7 bvx-testvm01 VM 상태"), ("ops_query", "이 VM CPU 사용률은?"))[0], "")
        for between in (("vcenter_query", "호스트 목록 보여줘"), ("vcenter_query", "esx99 상태"), ("ops_query", "알림 보여줘"), ("vcenter_query", "ks-vcs7 VM 목록 보여줘")):
            got, out = named("", first, between, ("ops_query", "이 VM CPU 사용률은?"))
            self.assertEqual(got, "", between)
        self.assertEqual(named("", ("ops_query", "이 VM CPU 사용률은?"))[0], "")
        for q in ("이 VM 들 CPU 사용률은?", "이 호스트 CPU 사용률은?", "bvx-testvm02 CPU 사용률은?", "이 VM 말고 CPU 사용률", "VM CPU 사용률은?"):
            self.assertEqual(named("", first, ("ops_query", q))[0], "", q)
        with mock.patch.dict(os.environ, {"VC_TURN_MEMORY_TTL": "-1"}):
            self.assertEqual(named("", first, ("ops_query", "이 VM CPU 사용률은?"))[0], "")

    def test_this_host_and_what_came_between(self):
        # "이 호스트" is the one host just shown (vCenter's pointing.py). What another product, another vCenter or a failure said
        # since is the gateway's to tell (turn_memory.Boundary), with the follow off as well. "이 VM" goes on as it did.
        host, back, h8 = ("vcenter_query", "esx08 하드웨어 정보"), "no_previous_object", "esx08.rainbow.lab"
        vm = ("vcenter_query", "bvx-testvm01 VM 정보")
        for follow in ("", "off"):
            for chat, q, want in (((vm, host), "이 VM 상태", "bvx-testvm01"), ((vm, host), "이 호스트 상태", h8),
                                  ((host, ("vcenter_query", "bvx-testvm02 토폴로지 보여줘")), "이 VM 상태", "bvx-testvm02"),
                                  ((host, ("vcenter_query", "bvx-testvm02 토폴로지 보여줘")), "이 호스트 상태", "esx10.rainbow.lab"),
                                  ((host, ("ops_query", "esx10 CPU 사용률")), "이 호스트 상태", back),
                                  ((host, ("ops_query", "esx08 CPU 사용률")), "이 호스트 상태", h8),
                                  ((host, ("ops_query", "알림 보여줘")), "이 호스트 상태", h8),
                                  ((host, ("vcenter_query", "ks-vcs7 호스트 목록 보여줘")), "이 호스트 상태", back),
                                  ((host, ("vcenter_query", "등록된 인프라 목록 보여줘")), "이 호스트 상태", h8),
                                  ((host, ("vcenter_query", "esx99 상태")), "이 호스트 상태", back),
                                  ((("vcenter_query", "ks-vcs7 esx08 하드웨어 정보"),), "이 호스트 상태", back),
                                  ((vm, ("ops_query", "esx10 CPU 사용률")), "이 VM 상태", "bvx-testvm01"),
                                  ((vm, ("vcenter_query", "이 호스트 상태")), "이 VM 상태", "bvx-testvm01"),
                                  # another one asked about by name, whatever is asked of it (admin's QA, third round)
                                  ((("vcenter_query", "pg-vlan-101 쓰는 VM"), ("nsx_query", "pg-vlan-102 세그먼트 상태")), "이 네트워크 쓰는 VM", back),
                                  ((("vcenter_query", "pg-vlan-101 쓰는 VM"), ("vcenter_query", "pg-vlan-102 상태")), "이 네트워크 쓰는 VM", back),
                                  ((("vcenter_query", "rainbow-sr01-ds-01 데이터스토어 용량"), ("vcenter_query", "rainbow-sr02-ds-02 알람")),
                                   "이 데이터스토어 쓰는 VM", back),
                                  ((vm, ("vcenter_query", "mgmt-cluster VM 목록")), "이 클러스터 HA 상태", back),
                                  ((("vcenter_query", "rainbow-sr01-ds-01 데이터스토어 용량"), ("vcenter_query", "datastore1 알람")),
                                   "이 데이터스토어 쓰는 VM", back),
                                  ((("vcenter_query", "esx09 상태 보여줘"),), "이 호스트에 있는 VM 목록 보여줘", "esx09.rainbow.lab")):
                out = self.talk(follow, *chat, ("vcenter_query", q))
                self.assertEqual(out.get("error") or out.get("resolved_name"), want, (follow, chat, q))

    def test_this_host_and_a_count(self):
        # Both read the answer before them (#1190 and #1186): neither takes the other's.
        host = ("vcenter_query", "esx08 하드웨어 정보")
        for chat, want in (((host, "VM 몇 대야?", "총 188대 맞지?"), "네, VM 188대입니다"), ((host, "이 호스트에 있는 VM 목록 보여줘", "총 47대 맞지?"), "무엇의 수인지"),
                           (("VM 몇 대야?", host, "총 188대 맞지?"), "무엇의 수인지"), (("리눅스 VM 몇 대야?", "메모리 32GB 이상인 것만 이름순으로", "나머지 보여줘"), "메모리 32GB 이상인")):
            out = self.talk("", *(q if isinstance(q, tuple) else ("vcenter_query", q) for q in chat))
            self.assertIn(want, head(out), chat)
        for between in ("VM 몇 대야?", "총 188대 맞지?", "호스트 4대 맞지?", "윈도우 VM 목록"):
            out = self.talk("", host, ("vcenter_query", between), ("vcenter_query", "이 호스트 상태"))
            self.assertEqual(out.get("resolved_name"), "esx08.rainbow.lab", between)

    def test_this_host_after_a_short_question(self):
        # A's review of #1185, P2-1. With the follow off a short question is no VM's ("호스트는?" lists every host): asked back.
        state, back = ("vcenter_query", "bvx-testvm01 VM 상태"), "no_previous_object"
        for short, q, want, off in (("호스트는?", "이 호스트에 있는 VM 목록", "esx09.rainbow.lab", back), ("호스트는?", "이 호스트 버전은?", "esx09.rainbow.lab", back),
                                    ("호스트는?", "그 호스트 상태는?", "esx09.rainbow.lab", back),
                                    ("데이터스토어는?", "이 데이터스토어 여유 공간은?", "rainbow-sr01-ds-01", back)):
            for follow, meant in (("", want), ("off", off)):
                out = self.talk(follow, state, ("vcenter_query", short), ("vcenter_query", q))
                self.assertEqual(out.get("error") or out.get("resolved_name"), meant, (follow, short, q))

    def test_a_vcenter_that_has_no_boundary(self):
        # An older vcenter_mcp beside this gateway: the pointer loses what came between, the call does not fail.
        cls = handover.backends.turn_context()[1]
        with mock.patch.object(cls, "Boundary", None):
            out = self.talk("", ("vcenter_query", "esx08 하드웨어 정보"), ("vcenter_query", "이 호스트 상태"))
        self.assertEqual(out.get("resolved_name"), "esx08.rainbow.lab")

    def test_what_operations_answer_shows_counts(self):
        ops = {"ok": True, "status": 200, "headline": "CPU 최고 esx10.rainbow.lab 91%"}
        for question, want in (("CPU 제일 바쁜 곳", "no_previous_object"),):
            ledger.reset()
            self.addCleanup(ledger.reset)
            lab = Lab(ops=ops)
            lab.ask("vcenter_query", "esx08 하드웨어 정보")
            lab.ask("ops_query", question)
            self.assertEqual(lab.ask("vcenter_query", "이 호스트 상태").get("error"), want)

    def test_a_call_that_ends_in_an_exception(self):
        for first, between, q, key, want in (
                ("bvx-testvm01 VM 상태", "호스트 목록 보여줘", "스냅샷은?", "resolved_name", None),
                ("esx08 하드웨어 정보", "esx10 CPU 사용률", "이 호스트 상태", "error", "no_previous_object")):
            ledger.reset()
            self.addCleanup(ledger.reset)
            lab = Lab()
            lab.ask("vcenter_query", first)
            with mock.patch.object(handover.infraline, "headed", side_effect=RuntimeError("no answer")):
                with self.assertRaises(Exception):
                    lab.ask("vcenter_query", between)
            self.assertEqual(lab.ask("vcenter_query", q).get(key), want, q)

    def test_a_question_the_gateway_asks_itself(self):
        # A sentence that came to another tool is handed to vCenter in a box of its own: it reads the VM too, and what
        # vCenter answered there is the answer's only when the user got vCenter's.
        var, box_of = handover.backends.turn_context()
        outer = box_of(read=("object",))
        outer.last_vm = ("", "bvx-testvm01")
        token = var.set(outer)
        self.addCleanup(var.reset, token)
        with handover.follow_call("vcenter_query"):
            self.assertEqual(var.get().last_vm, ("", "bvx-testvm01"))
            var.get().one_vm = ("", "bvx-testvm02")
            var.get().answered.add("legacy/ks-vcs7")
        with handover.follow_call("vcenter_query"):
            pass                                                    # a look-up that is no answer
        with handover.follow_call("ops_query"):
            var.get().one_vm = ("", "x")
        self.assertEqual(handover.vm_shown(outer, "vcenter"), ("", "bvx-testvm02"))
        self.assertEqual(outer.answered, {"legacy/ks-vcs7"})
        for answered_by in (None, "ops"):
            self.assertIsNone(handover.vm_shown(outer, answered_by), answered_by)
        self.assertIsNone(handover.vm_shown(None, "vcenter"))

    def test_the_vm_of_a_legacy_vcenter_is_not_looked_for_in_the_default_one(self):
        legacy_vm = ("vcenter_query", "ks-vcs7 bvx-testvm01 VM 정보")
        for chat in ((legacy_vm,), (("vcenter_query", "bvx-testvm01 VM 상태"), legacy_vm)):        # the same name in both, too
            out = self.talk("", *chat, ("vcenter_query", "스냅샷은?"))
            self.assertIsNone(out.get("resolved_name"), chat)


class TestComposeWiresIt(G.EnvCase):
    """server.compose installs the gate, the fan-out and the router with the fleet's targets."""

    def tearDown(self):
        super().tearDown()
        infra.configure([])
        T.configure([])

    def test_a_legacy_vcenter_asked_of_operations_through_the_real_compose(self):
        from brcm_mcp.server import build_all, compose
        backends = build_all()
        t7 = legacy("ks-vcs7.rainbow.lab", vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800"))
        mcp = compose(backends, [t7])
        text = G.call_tool(mcp, "ops_query", {"request": "ks-vcs7 CPU 사용률 보여줘"})
        self.assertTrue(text.startswith("'ks-vcs7' 은 레거시 vCenter 로 등록돼 있어 vCenter 도구로만 조회합니다."), text[:200])
        self.assertIn("- ks-vcs7 클러스터 목록 보여줘", text)

    def test_a_legacy_cause_analysis_through_the_real_compose_is_the_guidance(self):
        # The default configuration (no BRCM_LEGACY_UPGRADE): the guidance, as plain text through the server's order.
        from brcm_mcp.server import build_all, compose
        backends = build_all()
        t7 = legacy("ks-vcs7.rainbow.lab", vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800"))
        mcp = compose(backends, [t7])
        text = G.call_tool(mcp, "ops_query", {"request": "ks-vcs7 응답없음 원인 분석"})
        self.assertTrue(text.startswith("ks-vcs7(레거시 vCenter)은 vCenter 정보만 연결돼 있어 원인 분석은 일부만 가능합니다. "
                                        "아래는 vCenter 가 띄운 트리거된 알람이고, 원인을 단정하지 않습니다."), text[:300])
        self.assertIn("- ks-vcs7 트리거된 알람 보여줘", text)


class TestWhyItIsRed(Base):
    """#1144: "red 는 왜그런거야?" right after an answer with one RED object is about that object (notgreen.py)."""

    RUN = ("상태 주의(not GREEN): vSAN 클러스터 vSAN Cluster (ks-mgmt-cl01) -- RED; 호스트 esx11.rainbow.lab -- ORANGE; "
           "vCenter ks-vcs9-mgmt.rainbow.lab -- ORANGE. 읽은 객체 중 GREEN 25개.")
    LIST = ("상태 주의(not GREEN)\n- RED: vSAN 클러스터 vSAN Cluster (ks-mgmt-cl01)\n- ORANGE: 호스트 esx11.rainbow.lab\n"
            "- ORANGE: vCenter ks-vcs9-mgmt.rainbow.lab\n\n읽은 객체 중 GREEN 25개.")
    STATUS = {"ok": True, "status": 200, "reply": f"플릿 구성도\n\n{RUN}"}
    WHY = "'vSAN Cluster (ks-mgmt-cl01)' 이 왜 RED 상태야?"

    def setUp(self):
        super().setUp()
        ledger.reset()
        self.addCleanup(ledger.reset)

    def after_the_list(self, tool, q, later=0, between=None, **more):
        """What Operations was asked for `q`, and the answer."""
        ledger.reset()
        lab, real = Lab(ops=self.STATUS), time.monotonic
        lab.ask("ops_query", "플릿 구성도 보여줘")
        if between:
            lab.ask(*between)
        lab.ops.calls.clear()
        with mock.patch.object(handover.time, "monotonic", lambda: real() + later):
            out = lab.ask(tool, q, **more)
        return [c[0] for c in lab.ops.calls], out

    def test_the_red_of_the_answer_before(self):
        for tool in ("vcenter_query", "ops_query", "logs_query"):
            self.assertEqual(self.after_the_list(tool, "red 는 왜그런거야?")[0], [self.WHY], tool)
        # The arguments of the call stay behind: they are not Operations'.
        for more in ({"limit": 5, "top": 3, "sort": "name", "select": "name"}, {"name": ""}):
            asked_, out = self.after_the_list("vcenter_query", "red 는 왜그런거야?", **more)
            self.assertEqual((asked_, out.get("error")), ([self.WHY], None), more)

    def test_only_right_after_it(self):
        self.assertEqual(self.after_the_list("vcenter_query", "red 는 왜그런거야?", later=14 * 60)[0], [self.WHY])
        for how in ({"later": 16 * 60}, {"between": ("vcenter_query", "호스트 목록 보여줘")}, {"name": "ks-mgmt-cl01"}):
            self.assertNotIn(self.WHY, self.after_the_list("vcenter_query", "red 는 왜그런거야?", **how)[0], how)
        with mock.patch.dict(os.environ, {"BRCM_NOT_GREEN": "off"}):
            self.assertEqual(self.after_the_list("vcenter_query", "red 는 왜그런거야?")[0], [])
        self.assertEqual(Lab(ops=self.STATUS).ask("vcenter_query", "red 는 왜그런거야?").get("error"), "no_match")

    def test_several_are_asked_back(self):
        asked_, out = self.after_the_list("vcenter_query", "orange 는 왜 그런거야?")
        self.assertEqual((asked_, out["used"]["source"]), ([], notgreen.ASK_SOURCE))
        self.assertIn("ORANGE 로 보인 대상은 호스트 esx11.rainbow.lab, vCenter ks-vcs9-mgmt.rainbow.lab입니다. 어느 것의", out["reply"])
        self.assertEqual(out["next"][0], "'esx11.rainbow.lab' 이 왜 ORANGE 상태야?")

    def test_the_sentences(self):
        for text in (self.RUN, self.LIST):
            shown = notgreen.read({"ok": True, "reply": text})
            self.assertEqual([c for c, _ in shown.colours], ["RED", "ORANGE", "ORANGE"])
            for q in ("red 는 왜그런거야?", "RED는 왜 그래?", "빨간색은 왜 그런 거야?", "왜 RED야?", "레드인 이유가 뭐야?", "red 원인이 뭐야", "why is it red?", "그럼 RED 상태는 왜 그런거야?",
                      "red 는 왜?", "red는 왜?", "RED 왜?", "빨간 건 왜?", "빨간 건 왜 그래?", "3) red 는 왜 그래?", "2. RED 왜?"):
                self.assertEqual(notgreen.follow(q, "", shown).request, self.WHY, q)
            for q in ("yellow 는 왜 그런거야?", "red 말고 다른 건 왜 그래?", "red 알람 보여줘", "esx11 은 왜 red 야?", "어제 red 는 왜 그랬어?", "red 가 아닌 이유가 뭐야?", "red 는 뭐야?", "왜 그런거야?",
                      "red 로 바뀌면 어떻게 돼?", "red 는 왜 그런거야? 해결 방법도",
                      "빨간 불은 왜?", "red hat 은 왜?", "red 는 왜 아니야?", "red 가 왜 없어?", "왜?", "vSAN 은 왜?"):
                self.assertIsNone(notgreen.follow(q, "", shown), q)

    def test_a_name_that_is_the_colour_or_the_sentence(self):
        shown = notgreen.read({"reply": self.RUN})
        for name in ("red", "RED", "빨간색", "red 는 왜그런거야?"):
            self.assertEqual(notgreen.follow("red 는 왜그런거야?", name, shown).request, self.WHY, name)
            self.assertEqual(self.after_the_list("vcenter_query", "red 는 왜그런거야?", name=name)[0], [self.WHY], name)
        self.assertIsNone(notgreen.follow("red 는 왜그런거야?", "esx08", shown))

    def test_operations_reads_the_name_it_is_asked_with(self):
        # Operations' own reading of whom a colour question is about: a word that is not shaped like a name only in quotes.
        from product_mcp.tools import ToolService
        svc = ToolService.__new__(ToolService)
        for kind, name in (("데이터스토어", "vsanDatastore"), ("클러스터", "mgmt-cluster"), ("호스트", "esx11.rainbow.lab"), ("클러스터", "ks-mgmt-cl01"),
                           ("vSAN 클러스터", "vSAN Cluster (ks-mgmt-cl01)")):
            shown = notgreen.read({"reply": f"상태 주의(not GREEN): {kind} {name} -- RED. 읽은 객체 중 GREEN 2개."})
            asked_ = notgreen.follow("red 는 왜그런거야?", "", shown).request
            self.assertTrue(svc._asks_health_reason(asked_), asked_)
            self.assertEqual(svc._health_reason_target(asked_, ""), ("name", name), asked_)
        self.assertNotEqual(svc._health_reason_target("vsanDatastore 이 왜 RED 상태야?", ""), ("name", "vsanDatastore"))

    def test_every_kind_operations_writes_before_a_name(self):
        from product_mcp import topology
        from brcm_mcp import backends
        self.assertEqual(set(backends.ops_kind_words()), {*topology.KIND_WORD.values(), "단독 호스트"})
        for kind in backends.ops_kind_words():
            shown = notgreen.read({"reply": f"상태 주의(not GREEN): {kind} ks-x01 -- RED. 읽은 객체 중 GREEN 2개."})
            self.assertEqual(notgreen.follow("red 는 왜 그래?", "", shown).request, "'ks-x01' 이 왜 RED 상태야?", kind)

    def test_the_list_under_an_item(self):
        # infrafleet._status_items: Operations' relation answer has the objects one step in, and its next item is not one of them.
        shown = notgreen.read({"reply": "- 상태 주의(not GREEN)\n  - RED: 호스트 esx10.rainbow.lab\n  - ORANGE: vCenter ks-vcs9-mgmt\n- 자식 클러스터 외 3개\n- 읽은 객체 중 GREEN 25개."})
        self.assertEqual((shown.colours, shown.folded), ([("RED", "호스트 esx10.rainbow.lab"), ("ORANGE", "vCenter ks-vcs9-mgmt")], False))
        # As 159 writes it (#1199).
        two = notgreen.read({"reply": "상태 주의(not GREEN)\n- RED: 호스트 esx10.rainbow.lab\n- RED: vSAN 클러스터 vSAN Cluster(ks-mgmt-cl01)\n\n읽은 객체 중 GREEN 25개."})
        self.assertEqual(notgreen.follow("red 는 왜?", "", two).ask["next"], ["'esx10.rainbow.lab' 이 왜 RED 상태야?", "'vSAN Cluster(ks-mgmt-cl01)' 이 왜 RED 상태야?"])

    def test_objects_left_out_of_the_list(self):
        folded = notgreen.read({"reply": "상태 주의(not GREEN): 호스트 esx11 -- RED 외 3개. 읽은 객체 중 GREEN 2개."})
        self.assertIn("줄인 대상 중에 더 있을 수 있습니다", notgreen.follow("red 는 왜 그래?", "", folded).ask["reply"])
        milder = notgreen.read({"reply": "상태 주의(not GREEN): 호스트 esx11 -- RED; 호스트 esx08 -- YELLOW 외 3개."})
        self.assertEqual(notgreen.follow("red 는 왜 그래?", "", milder).request, "'esx11' 이 왜 RED 상태야?")
        for none in ({"reply": "상태 주의(not GREEN): 없음(none) -- 그림의 객체가 모두 GREEN."}, {"reply": "VM 188대"}, {"error": "x", "reply": self.RUN}, None):
            self.assertIsNone(notgreen.read(none))

class TestAVCenterSaidByItsVersion(Base):
    """"8.0 vCenter 에 VM 몇 대 있어" (159 sweep, 12-29) was the 9.x vCenter's VMs: nothing read the version as the choice of a vCenter."""

    def test_the_one_of_that_version_is_asked(self):
        for q, want, sent in (("8.0 vCenter 에 VM 몇 대 있어", "vc8", "VM 몇 대 있어"), ("7.0 vCenter 호스트 몇 대", "vc7", "호스트 몇 대"),
                              ("vcenter 8 클러스터 목록", "vc8", "클러스터 목록"), ("vCenter 8.0 의 데이터스토어 목록 보여줘", "vc8", "데이터스토어 목록 보여줘"),
                              ("8.0 vCenter에 있는 VM 목록", "vc8", "VM 목록"), ("7.x vCenter VM 목록", "vc7", "VM 목록"), ("8버전 vCenter 호스트 목록", "vc8", "호스트 목록")):
            lab = Lab()
            lab.ask("vcenter_query", q)
            self.assertEqual({k: asked(getattr(lab, k)) for k in ("vc9", "vc8", "vc7")},
                             {k: [(sent, "")] if k == want else [] for k in ("vc9", "vc8", "vc7")}, q)

    def test_the_rest_goes_on_there(self):
        lab = Lab()
        lab.ask("vcenter_query", "8.0 vCenter VM 목록")
        lab.ask("vcenter_query", "나머지 보여줘")
        self.assertEqual((len(asked(lab.vc8)), asked(lab.vc9)), (2, []))

    def test_what_may_be_another_thing_is_only_told_whose_it_is(self):
        for q, name in (("vSphere 8.0 VM 목록", "8.0 vCenter 는 ks-vcs8 이니"), ("8.0 호스트 목록", "8.0 vCenter 는 ks-vcs8 이니"),
                        ("vSphere 7 데이터스토어 용량", "7.x vCenter 는 ks-vcs7 이니"), ("레거시 vCenter VM 몇 대", "레거시 vCenter 는 ks-vcs7, ks-vcs8 이니")):
            lab = Lab()
            out = lab.ask("vcenter_query", q)
            self.assertEqual((asked(lab.vc9), asked(lab.vc8), asked(lab.vc7)), ([(q, "")], [], []), q)
            self.assertIn(name, head(out), q)
            self.assertIn("의 값입니다", head(out), q)

    def test_a_version_not_read_or_of_two_is_not_chosen(self):
        lab = Lab(vc7=vcenter("vc7", [("c", 1, "green")], "7.0.3", broken=RuntimeError("down")))
        self.assertIn("ks-vcs8 이니", head(lab.ask("vcenter_query", "8.0 vCenter VM 목록")))
        self.assertEqual(asked(lab.vc8), [])
        infra._RELEASES.clear()
        lab = Lab(vc7=vcenter("vc7", [("c", 1, "green")], "8.0.2"))
        self.assertIn("ks-vcs7, ks-vcs8 이니", head(lab.ask("vcenter_query", "8.0 vCenter VM 목록")))
        self.assertEqual((asked(lab.vc8), asked(lab.vc7)), ([], []))

    def test_one_legacy_vcenter_is_the_legacy_one(self):
        lab = Lab()
        with mock.patch.object(T, "_TARGETS", lab.targets[1:]), mock.patch.object(infra, "_TARGETS", lab.targets[1:]):
            lab.ask("vcenter_query", "레거시 vCenter VM 몇 대")
        self.assertEqual((asked(lab.vc9), asked(lab.vc8)), ([], [("VM 몇 대", "")]))

    def test_any_other_sentence_is_not_this(self):
        for q in ("vSphere 8 업그레이드", "vSphere 8 업그레이드 방법", "8.0 에서 9.0 으로", "vCenter 8.0 에서 9.0 으로 올리는 방법", "8.0 vCenter 업그레이드 방법",
                  "8.0 vCenter 지원 종료일", "8.0 vCenter 말고 VM 목록", "8.0 vCenter 빼고 VM 몇 대", "8.0 vCenter VM 목록 어제", "8.0 vCenter 에 VM 추가 방법",
                  "8.0 vCenter 에도 VM 있어?", "8.0 vCenter 와 7.0 vCenter VM 몇 대", "8.0 vCenter 가 아닌 VM 목록", "8.0 vCenter VM 목록 이력", "vSphere 8.0 새 기능",
                  "vCenter 8 환경 보여줘", "vCenter 8 VM 최대 개수", "vCenter VM 8개 목록", "ESXi 8.0 호스트 목록", "ks-vcs7 8.0 vCenter VM 몇 대", "VM 몇 대", "vCenter 버전",
                  "8.0 vCenter 알람 보여줘", "전체 환경 VM 몇 대", "나머지 보여줘", "", " " * 100000, "8.0 " * 20000):
            self.assertIsNone(infra.vcenter_by_version(q), q[:60])

    def test_a_version_no_vcenter_has_and_the_mounted_ones_are_as_before(self):
        for q in ("9.1 vCenter VM 몇 대", "6.7 vCenter VM 몇 대"):
            lab = Lab()
            out = lab.ask("vcenter_query", q)
            self.assertEqual((asked(lab.vc9), asked(lab.vc8), asked(lab.vc7)), ([(q, "")], [], []), q)
            self.assertNotIn("의 값입니다", head(out), q)

    def test_no_vcenter_of_that_version_is_said(self):
        """"8.0 vCenter VM 보여줘" with none of 8.0 was the 9.x vCenter's VMs with no word of it (sweep of 12-29)."""
        def seven():
            return vcenter("vc8", [("c", 1, "green")], "7.0.3")
        for q in ("8.0 vCenter VM 보여줘", "vCenter 8.0 VM 목록", "8.0 버전 vCenter 의 VM 알려줘", "8.0 vCenter 에 VM 몇 대 있어", "8.0 vCenter 에 있는 호스트 보여줘", "vSphere 8.0 VM 목록"):
            infra._RELEASES.clear()
            lab = Lab(vc8=seven())
            out = lab.ask("vcenter_query", q)
            self.assertTrue(head(out).startswith("8.0 vCenter 는 등록돼 있지 않습니다(등록된 vCenter: ks-vcs9-mgmt 9.1, ks-vcs7 7.0, ks-vcs8 7.0). 아래는 기본 vCenter 에서 읽은 것입니다."), (q, head(out)))
            self.assertEqual((asked(lab.vc9), asked(lab.vc8), asked(lab.vc7)), ([(q, "")], [], []), q)
        for q in ("8.0 호스트 목록", "9.1 vCenter VM 보여줘", "8.0 vCenter 말고 VM 보여줘", "8.0 vCenter VM 보여줘도 돼?", "VM 보여줘"):      # the hosts' own version, the one there is, and other sentences
            self.assertNotIn("등록돼 있지 않", head(Lab(vc8=seven()).ask("vcenter_query", q)), q)
        infra._RELEASES.clear()
        lab = Lab(vc8=vcenter("vc8", [("c", 1, "green")], "8.0.3", broken=RuntimeError("down")))
        self.assertIn("버전을 읽은 vCenter(ks-vcs9-mgmt 9.1, ks-vcs7 7.0) 가운데 8.0 은(는) 없고, 버전을 읽지 못한 vCenter 가 있습니다.", head(lab.ask("vcenter_query", "8.0 vCenter VM 보여줘")))

    def test_a_sum_and_a_version_of_three_parts(self):
        for q, sent in (("8.0 vCenter VM 총 메모리", "VM 총 메모리"), ("8.0.3 vCenter VM 목록", "VM 목록"), ("vCenter 8.0.3 의 호스트 메모리 합계 알려줘", "호스트 메모리 합계 알려줘")):
            infra._RELEASES.clear()
            lab = Lab()
            lab.ask("vcenter_query", q)
            self.assertEqual((asked(lab.vc9), asked(lab.vc8), asked(lab.vc7)), ([], [(sent, "")], []), q)
        self.assertIn("레거시 vCenter 는 ks-vcs7, ks-vcs8 이니", head(Lab().ask("vcenter_query", "레거시 vCenter VM 총 메모리")))
        out = head(Lab().ask("vcenter_query", "8.0.2 vCenter VM 목록"))
        self.assertTrue(out.startswith("8.0.2 vCenter 는 등록돼 있지 않습니다(등록된 vCenter: ks-vcs9-mgmt 9.1.1, ks-vcs7 7.0.3, ks-vcs8 8.0.3)."), out)
        infra._RELEASES.clear()
        out = head(Lab(vc8=vcenter("vc8", [("c", 1, "green")], "7.0.3")).ask("vcenter_query", "8.0 vCenter VM 총 메모리"))
        self.assertTrue(out.startswith("8.0 vCenter 는 등록돼 있지 않습니다"), out)
        for q in ("8.0.3 vCenter 업그레이드 방법", "8.0.3 에서 9.0 으로", "8.0 vCenter VM 총 메모리 사용률", "8.0 vCenter VM 총 메모리 말고", "8.0.3.1 vCenter VM 목록"):
            self.assertIsNone(infra.vcenter_by_version(q), q)

    def test_no_version_read_at_all_says_nothing(self):
        site = types.SimpleNamespace(host="ks-vcs9-mgmt.rainbow.lab")
        estate = [types.SimpleNamespace(sites=[site])]
        self.assertEqual(infra.none_of_version(infra.ByVersion("8.0", "VM 보여줘", True), estate, False), "")
        infra._RELEASES["ks-vcs9-mgmt.rainbow.lab"] = "9.1.1.0"
        self.assertIn("8.0 vCenter 는 등록돼 있지 않습니다", infra.none_of_version(infra.ByVersion("8.0", "VM 보여줘", True), estate, True))

    def test_shown_and_not_only_listed(self):
        for q, sent in (("8.0 vCenter VM 보여줘", "VM 보여줘"), ("vCenter 8.0 의 클러스터를 알려 주세요", "클러스터를 알려 주세요")):
            lab = Lab()
            lab.ask("vcenter_query", q)
            self.assertEqual((asked(lab.vc9), asked(lab.vc8)), ([], [(sent, "")]), q)

    def test_with_no_legacy_vcenter_at_all(self):
        lab = Lab()
        with mock.patch.object(T, "_TARGETS", []), mock.patch.object(infra, "_TARGETS", []):
            for q, said in (("8.0 vCenter VM 보여줘", "8.0"), ("레거시 vCenter VM 목록", "레거시")):
                self.assertTrue(head(lab.ask("vcenter_query", q)).startswith(f"{said} vCenter 는 등록돼 있지 않습니다(등록된 vCenter: ks-vcs9-mgmt 9.1)."), q)

    def test_the_accounts_of_an_operations_node_are_operations(self):
        for tool in ("ops_query", "vcenter_query"):
            for q in ("ks-ops root 비밀번호 만료일", "ks-ops.rainbow.lab root 비밀번호 만료 언제야", "ks-ops의 root 비밀번호 만료일"):
                lab = Lab()
                lab.ask(tool, q)
                self.assertEqual((lab.ops.calls, lab.nsx.calls), ([(q, "")], []), (tool, q))
        for q in ("root 비밀번호 만료일", "ks-nsx9-edge-01 root 비밀번호 만료일", "ks-ops NSX root 비밀번호 만료일", "admin 계정 비밀번호 정책", "topspin-01 root 비밀번호 만료일"):
            lab = Lab()
            lab.ask("ops_query", q)
            self.assertEqual((lab.ops.calls, len(lab.nsx.calls)), ([], 1), q)


if __name__ == "__main__":
    unittest.main()
