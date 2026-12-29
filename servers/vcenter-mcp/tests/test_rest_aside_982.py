"""A cut REST list that a fleet answer took the place of goes on when the continuation names its kind (#982 F-4).

#1093 QA r1 F-4, the first reproduction: "VM 목록 보여줘" (cut at 15) -> "NSX Edge 배포 방법" -> "지난 60일 esx10 vmnic
dropped 있어?" (a host_pnics table, whole) -> "VM 나머지 보여줘" said there was nothing to go on with, in every setting and on
main. remember_fleet emptied rest_page ("one list is paged at a time"). The cut list is now set aside (Remembered.rest_aside,
group rest), and only a continuation that names its collection takes it up again; a bare "나머지" is read as before.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_rest_aside_982
"""
from __future__ import annotations

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.tools import ToolService                      # noqa: E402
from vcenter_mcp.turn_memory import (CONTEXT_BOX, ContextBox,  # noqa: E402
                                     SHADOW_GROUPS, TurnMemory, asks_for_rest)

VMS = {"op_id": "get_api_vcenter_vm", "query": None, "select": "", "sort": "", "top": 0, "limit": 15,
       "request": "VM 목록 보여줘", "shown": 15}


class TestTheMemory(unittest.TestCase):
    def test_a_fleet_answer_sets_the_cut_list_aside(self):
        mem = TurnMemory(mode="global")
        mem.remember_rest_page(dict(VMS))
        mem.remember_fleet("host_pnics")
        self.assertEqual(mem.recall_rest_page(), {})                    # still one list paged at a time
        self.assertEqual(mem.recall_rest_aside(), VMS)
        mem.remember_fleet("host_vmk")                                  # a second fleet answer keeps it
        self.assertEqual(mem.recall_rest_aside(), VMS)
        mem.remember_fleet("host_vmk", shown=15)                        # ... and so does its paging
        self.assertEqual(mem.recall_rest_aside(), VMS)

    def test_no_cut_list_nothing_set_aside(self):
        mem = TurnMemory(mode="global")
        mem.remember_rest_page(None)
        mem.remember_fleet("host_pnics")
        self.assertEqual(mem.recall_rest_aside(), {})

    def test_what_ends_it(self):
        ends = {
            "another cut REST list": lambda m: m.remember_rest_page({"op_id": "get_api_vcenter_host", "shown": 15}),
            "a REST list answered whole (or the aside's last page)": lambda m: m.remember_rest_page(None),
            "a document page": lambda m: m.remember_kb("500009", {"kb_id": "500009", "section": 0, "offset": 100}),
            "a live answer with no next page": lambda m: m.remember_unpaged("좁혀 물어 주세요"),
        }
        for why, end in ends.items():
            with self.subTest(why):
                mem = TurnMemory(mode="global")
                mem.remember_rest_page(dict(VMS))
                mem.remember_fleet("host_pnics")
                end(mem)
                self.assertEqual(mem.recall_rest_aside(), {})
        mem = TurnMemory(mode="global")                                 # a whole document is not a page: it stays
        mem.remember_rest_page(dict(VMS))
        mem.remember_fleet("host_pnics")
        mem.remember_kb("500009")
        self.assertEqual(mem.recall_rest_aside(), VMS)

    def test_off_holds_nothing(self):
        mem = TurnMemory(mode="off")
        mem.remember_rest_page(dict(VMS))
        mem.remember_fleet("host_pnics")
        self.assertEqual(mem.recall_rest_aside(), {})

    def test_it_is_handed_over_and_read_with_the_rest_group(self):
        import time
        self.assertIn("rest_aside", SHADOW_GROUPS["rest"])
        mem = TurnMemory(mode="global")
        box = ContextBox()
        token = CONTEXT_BOX.set(box)
        try:
            mem.remember_rest_page(dict(VMS))
            mem.remember_fleet("host_pnics")
        finally:
            CONTEXT_BOX.reset(token)
        self.assertEqual(box.out[""]["rest_aside"], VMS)
        # A product that started again reads it from the ledger's row (the rest group).
        fresh = TurnMemory(mode="global")
        box = ContextBox(seed={"": {"ts": time.time(), "slot": dict(box.out[""])}}, read=("rest",))
        token = CONTEXT_BOX.set(box)
        try:
            self.assertEqual(fresh.recall_rest_aside(), VMS)
        finally:
            CONTEXT_BOX.reset(token)


class TestTheSentenceThatTakesItUp(unittest.TestCase):
    """ToolService._named_rest_aside: the aside only for a continuation that names its collection, and not over a list of
    that kind still open."""

    # The whole sentence is the list's word and the continuation (#1129 QA r1 R1: the word anywhere took the rest).
    TAKES = ("VM 나머지 보여줘", "vm 나머지", "vm나머지", "VM 목록 나머지 보여줘", "VM 목록 나머지 보여주세요", "VM들 나머지 보여줘",
             "나머지 VM 보여줘", "나머지 VM들 보여줘", "가상머신 나머지 보여줘", "가상 머신 나머지 보여줘", "VM 나머지도 보여줘",
             "VM 나머지 다 보여줘", "VM 더 보여줘", "VM 리스트 나머지 보여줘요", "show me the rest of the VMs",
             # #1129 QA r2 N1: the checklist's form 3 at once -- 좀, 수 있어, 주실래요 -- and 더/전부/목록 after 나머지
             "VM 나머지 좀 보여줘", "VM 나머지 보여줄 수 있어?", "VM 나머지 보여 주실래요?", "VM 나머지 보여 주시겠어요?",
             "VM 나머지 보여줄 수 있나요?", "VM 나머지 알려줄래?", "VM 나머지 좀", "VM 나머지 줘", "나머지 VM 좀 보여줘",
             "VM 나머지 더 보여줘", "VM 나머지 전부 보여줘", "VM 나머지 목록 보여줘", "나머지 VM 전부 보여줘", "VM 더 보여줘요",
             "아까 VM 목록 나머지 보여줘", "방금 본 VM 목록 나머지 보여줘",                       # pointing back
             "show me the rest of VMs", "the rest of the VM list", "show me the rest of the VMs please",
             "show me the remaining VMs",
             # #1133 QA Q1: one of every alternative the rule lists, so dropping any one of them fails here -- _REST_ASK
             # (줄래요, 줄 수 있어요/있을까, 주실 수 있어요/있나요/있을까요, 주세요 alone), _REST_BACK (앞서, 이전에, 봤던,
             # 보던, 보여 준, 나온), _REST_MORE (모두, 리스트), the particles (의, 만), "list" and the English verbs.
             "VM 나머지 보여줄래요?", "VM 나머지 보여줄 수 있어요?", "VM 나머지 보여줄 수 있을까?", "VM 나머지 보여 주실 수 있어요?",
             "VM 나머지 보여 주실 수 있나요?", "VM 나머지 알려 주실 수 있을까요?", "VM 나머지 주세요", "앞서 본 VM 목록 나머지 보여줘",
             "이전에 봤던 VM 나머지", "아까 보던 VM 나머지 보여줘", "방금 보여 준 VM 목록 나머지", "아까 나온 VM 나머지 보여줘",
             "VM 나머지 모두 보여줘", "나머지 VM 모두 보여줘", "VM 나머지 리스트 보여줘", "VM list 나머지 보여줘", "VM 의 나머지 보여줘",
             "VM 나머지만 보여줘", "give me the rest of the VMs", "list the remaining VMs",
             "show me the rest of the virtual machines")                     # #1139 QA r1 Q-3
    KEEPS_MAIN = (
        "나머지 보여줘", "나머지",                                                        # bare
        "호스트 나머지 보여줘", "데이터스토어 나머지 보여줘", "VM 호스트 나머지 보여줘",          # another collection
        "VM 말고 나머지 보여줘", "VM 이 아니라 나머지 보여줘", "VM 빼고 나머지", "VM 제외하고 나머지",  # set aside
        "VM 은 됐고 나머지", "VM 나머지는 필요 없어", "VM 나머지 안 보여줘도 돼",                  # turned down
        "가상 스위치 나머지 보여줘", "가상 NIC 나머지", "virtual switch 나머지", "가상 나머지 보여줘",  # 가상/virtual alone
        "ks-vm-01 나머지 보여줘", "vm-web-01 나머지 보여줘", "VMware 나머지 보여줘",             # vm inside a name
        "꺼진 VM 나머지", "esx10 VM 나머지",                                              # narrowed: main's
        # #1129 QA r2: a word set aside or turned down after the continuation, a tail after the English or 나머지-first
        # form, and "VM 은 나머지" (N3)
        "VM 나머지 말고 보여줘", "VM 나머지 말고 호스트 보여줘", "VM 나머지 빼고 보여줘", "VM 나머지 보여주지 마",
        "나머지 VM 말고 호스트", "나머지 VM 보여주고 호스트도", "show me the rest of the VMs and hosts",
        "show me the rest of the VMs except web", "the rest of the VMs on esx10", "VM 은 나머지",
        # #1133 QA r1 Q1: a verb that is not "show" (before a write that powers VMs off comes in), a tail after the English,
        # and a turned-down question after the ask
        "VM 나머지 다 지워줘", "나머지 VM 전부 꺼줘", "VM 나머지 좀 지워줘", "VM 나머지 전부 삭제해줘", "나머지 VM 다 재시작해줘",
        "remaining VMs on esx10", "the remaining VMs are fine", "don't show me the remaining VMs",
        "VM 나머지 보여줄 수 있어? 아니 됐어", "나머지 VM 좀 보여줘 말고 호스트")
    # #1129 QA r2 N2: vCenter does not read these as a continuation at all (turn_memory.asks_for_rest) -- they are a new VM
    # list, its first page, whatever this says; taking them here only claimed what the paging never asks.
    NOT_ASKED = ("남은 VM 보여줘", "VM 남은 거 보여줘", "VM 더 줘", "rest of the VMs", "rest of vms")
    PATHS = {"get_api_vcenter_vm": "/api/vcenter/vm", "get_api_vcenter_host": "/api/vcenter/host",
             "get_api_vcenter_cluster": "/api/vcenter/cluster", "get_api_vcenter_datastore": "/api/vcenter/datastore"}

    def ask(self, mem, request, page=None, fleet_shown=0):
        index = types.SimpleNamespace(get=lambda op: types.SimpleNamespace(full_path=self.PATHS[op]) if op in self.PATHS
                                      else None)
        owner = types.SimpleNamespace(turns=mem, index=index)
        return ToolService._named_rest_aside(owner, request, page or {}, fleet_shown)

    def set_aside(self, fleet="host_pnics", shown=0, cut=None):
        mem = TurnMemory(mode="global")
        mem.remember_rest_page(dict(cut or VMS))
        mem.remember_fleet(fleet)
        if shown:
            mem.remember_fleet(fleet, shown=shown)
        return mem

    def test_named_and_bare(self):
        mem = self.set_aside()
        for said in self.TAKES:
            with self.subTest(said=said):
                self.assertEqual(self.ask(mem, said), VMS)
        for said in self.KEEPS_MAIN:
            with self.subTest(said=said):
                self.assertEqual(self.ask(mem, said), {})

    def test_what_vcenter_does_not_ask_as_a_continuation_is_not_taken(self):
        mem = self.set_aside()
        for said in self.TAKES:
            with self.subTest(said=said):
                self.assertTrue(asks_for_rest(said))          # every form taken is one the paging asks this of
        for said in self.NOT_ASKED:
            with self.subTest(said=said):
                self.assertFalse(asks_for_rest(said))
                self.assertEqual(self.ask(mem, said), {})

    def test_a_list_still_open_wins(self):
        mem = self.set_aside()
        self.assertEqual(self.ask(mem, "VM 나머지 보여줘", page={"op_id": "get_api_vcenter_vm", "shown": 30}), {})

    def test_a_fleet_table_of_the_same_kind_keeps_main_and_another_kind_does_not(self):
        # admin's note on #982 F-4: "VM 목록 -> a cut host table -> VM 나머지" -- the fleet table's page would win there.
        # #1129 QA r1 R2: a VM table since, cut or whole ("vGPU 쓰는 VM"), and which VMs cannot be told: main's reading.
        self.assertEqual(self.ask(self.set_aside("vm_tools", shown=15), "VM 나머지 보여줘", fleet_shown=15), {})
        self.assertEqual(self.ask(self.set_aside("vm_tools"), "VM 나머지 보여줘"), {})
        self.assertEqual(self.ask(self.set_aside("host_vmk", shown=15), "VM 나머지 보여줘", fleet_shown=15), VMS)
        self.assertEqual(self.ask(self.set_aside("host_vmk", shown=15), "나머지 보여줘", fleet_shown=15), {})

    def test_each_kind_takes_its_own_words_and_no_other(self):
        # #1133 QA r1 Q1: the forms taken, for every list that can be set aside, and not for another kind's list.
        lists = {"vm": (VMS, ("VM 나머지 보여줘", "가상 머신 나머지 좀 보여줘", "나머지 VM 보여줄 수 있어?",
                              "show me the rest of the VMs", "show me the remaining VMs")),
                 "host": (dict(VMS, op_id="get_api_vcenter_host"),
                          ("호스트 나머지 보여줘", "ESXi 나머지 좀 보여줘", "나머지 호스트 보여줄 수 있어?",
                           "show me the rest of the hosts", "the remaining hosts")),
                 "cluster": (dict(VMS, op_id="get_api_vcenter_cluster"),
                             ("클러스터 나머지 보여줘", "클러스터 목록 나머지 보여 주실래요?", "나머지 클러스터 전부 보여줘",
                              "show me the rest of the clusters", "remaining clusters")),
                 "datastore": (dict(VMS, op_id="get_api_vcenter_datastore"),
                               ("데이터스토어 나머지 보여줘", "데이터 스토어 나머지 좀", "나머지 데이터스토어 보여줘",
                                "show me the rest of the datastores", "the remaining datastores"))}
        for kind, (cut, _forms) in lists.items():
            for other, (_cut, forms) in lists.items():
                for said in forms:
                    with self.subTest(kind=kind, said=said):
                        self.assertEqual(self.ask(self.set_aside("dvs_list", cut=cut), said), cut if other == kind else {})

    def test_the_same_kind_rule_for_hosts_and_clusters_and_datastores(self):
        # #1129 QA r2 gap: R2 held only for VMs. A host list set aside: a host table since (host_vmk, cluster_hosts) keeps
        # main's reading, a VM table does not; a cluster list and the clusters table alike. No fleet table is of
        # datastores, but vm_datastore shows them as its joined column (#1133 QA r1 Q3): after it, main's reading; after
        # a table that shows none (host_storage_paths, host_pnics), the list set aside. So for hosts: a VM table that
        # joins its host in (vm_tools, vm_placement) keeps main's reading, one that does not (vm_snapshots) does not.
        hosts = dict(VMS, op_id="get_api_vcenter_host", request="호스트 목록 보여줘")
        clusters = dict(VMS, op_id="get_api_vcenter_cluster", request="클러스터 목록 보여줘")
        stores = dict(VMS, op_id="get_api_vcenter_datastore", request="데이터스토어 목록 보여줘")
        for fleet in ("host_vmk", "cluster_hosts", "host_pnics"):
            for shown in (0, 15):
                with self.subTest(fleet=fleet, shown=shown):
                    self.assertEqual(self.ask(self.set_aside(fleet, shown, hosts), "호스트 나머지 보여줘", fleet_shown=shown), {})
        self.assertEqual(self.ask(self.set_aside("vm_snapshots", 15, hosts), "호스트 나머지 보여줘", fleet_shown=15), hosts)
        for said in ("ESXi 나머지 보여줘", "나머지 호스트 좀 보여줘", "show me the rest of the hosts"):
            with self.subTest(said=said):
                self.assertEqual(self.ask(self.set_aside("vm_snapshots", cut=hosts), said), hosts)
        self.assertEqual(self.ask(self.set_aside("vm_snapshots", cut=hosts), "VM 나머지 보여줘"), {})
        for fleet in ("vm_tools", "vm_placement", "vm_uptime", "vm_vgpu"):          # the host joined in as a column
            for shown in (0, 15):
                with self.subTest(fleet=fleet, shown=shown):
                    self.assertEqual(self.ask(self.set_aside(fleet, shown, hosts), "호스트 나머지 보여줘", fleet_shown=shown), {})
        # #1139 QA r1 Q-1: "clusters" reads the hosts to count VMs and shows only how many -- not a host column.
        for shown in (0, 15):
            with self.subTest(fleet="clusters", shown=shown):
                self.assertEqual(self.ask(self.set_aside("clusters", shown, hosts), "호스트 나머지 보여줘", fleet_shown=shown), hosts)
        self.assertEqual(self.ask(self.set_aside("clusters", cut=clusters), "클러스터 나머지 보여줘"), {})
        self.assertEqual(self.ask(self.set_aside("clusters", 15, clusters), "클러스터 목록 나머지", fleet_shown=15), {})
        self.assertEqual(self.ask(self.set_aside("host_pnics", cut=clusters), "클러스터 목록 나머지"), clusters)
        for fleet in ("host_pnics", "vm_storage", "host_certs"):
            with self.subTest(fleet=fleet):
                self.assertEqual(self.ask(self.set_aside(fleet, cut=stores), "데이터스토어 나머지 좀 보여줘"), stores)
        # #1139 QA r1 Q-2: a column with no join counts too -- host_storage_paths names each path's datastore; the
        # cluster column of cluster_hosts, host_builds, vm_placement and the vSAN tables. Not the host of a
        # login failure: no failure has one, and the answer drops the empty column (#1148 QA r1 R1).
        for shown in (0, 15):
            with self.subTest(fleet="host_storage_paths", shown=shown):
                self.assertEqual(self.ask(self.set_aside("host_storage_paths", shown, stores), "데이터스토어 나머지 좀 보여줘",
                                          fleet_shown=shown), {})
        for fleet in ("cluster_hosts", "host_builds", "vm_placement", "vsan_cmmds", "vsan_fault_domains"):
            with self.subTest(fleet=fleet):
                self.assertEqual(self.ask(self.set_aside(fleet, 15, clusters), "클러스터 나머지 보여줘", fleet_shown=15), {})
        for fleet in ("vm_tools", "host_storage_paths", "dvportgroup_list"):
            with self.subTest(fleet=fleet):
                self.assertEqual(self.ask(self.set_aside(fleet, cut=clusters), "클러스터 나머지 보여줘"), clusters)
        self.assertEqual(self.ask(self.set_aside("login_failures", cut=hosts), "호스트 나머지 보여줘"), hosts)
        for shown in (0, 15):                                                      # Q3: vm_datastore joins them in
            with self.subTest(shown=shown):
                self.assertEqual(self.ask(self.set_aside("vm_datastore", shown, stores), "데이터스토어 나머지 좀 보여줘",
                                          fleet_shown=shown), {})
        self.assertEqual(self.ask(self.set_aside("vm_datastore", 15, VMS), "VM 나머지 보여줘", fleet_shown=15), {})
        for shown in (0, 15):                                                      # Q-3: vm_vgpu is a VM table too
            with self.subTest(fleet="vm_vgpu", shown=shown):
                self.assertEqual(self.ask(self.set_aside("vm_vgpu", shown, VMS), "VM 나머지 보여줘", fleet_shown=shown), {})

    def test_what_each_fleet_table_shows_is_what_its_rows_carry(self):
        # #1139 QA r2 R2-1: _FLEET_SHOWS is checked against the rows each table really gives -- every fleet query run on
        # the demo vCenter (demo_dryrun) the way ToolService does (_collect_tolerant, the join, the shape) -- not
        # against the source text, which a comment can keep after the column is gone. A column of names of a kind is that
        # kind; a column of counts ("hosts" of clusters, "vms" of a port group) is not, nor a column the answer drops
        # because every row leaves it empty (drop_empty_columns: the host of a login failure, #1148 QA r1 R1).
        import asyncio
        import demo_dryrun
        from vcenter_mcp import tools, vim_client
        from vcenter_mcp.vc_client import drop_empty_columns
        saved = (vim_client.AVAILABLE, getattr(vim_client, "vim", None), tools.VIM_AVAILABLE)

        def restore():
            vim_client.AVAILABLE, vim_client.vim, tools.VIM_AVAILABLE = saved
        self.addCleanup(restore)
        svc = demo_dryrun.build(2800)
        columns = {"host": "host", "host_names": "host", "cluster": "cluster", "datastore": "datastore",
                   "datastores": "datastore", "networks": "network", "resource_pool": "resource-pool", "vm": "vm"}
        # #1148 QA r1 R2: every other column the tables give, named here as no kind of _FLEET_LEAF -- a new column (a host
        # column called "esxi", say) fails below until it is put in one of the two, so the map cannot miss it unseen.
        # Counts: hosts, vms, ports, portgroups, members_seen, paths. "hostname" is the guest's own name, "switch" a
        # distributed switch, "portgroup" (host_vmk) a port group -- neither a kind a list set aside is of here.
        not_kinds = {
            "_age_hours", "_guest_seconds", "_on_seconds", "active", "age_days", "arch", "binding", "bios", "build",
            "cmmds_role", "connection", "connection_state", "consolidation_needed", "cores", "cpu", "cpu_GHz", "cpu_count",
            "created", "days_left", "dead", "description", "device", "driver", "drs", "evc", "event_type", "expires",
            "fault_domain", "gpus", "guest_OS", "guest_os", "guest_restarted", "guest_uptime", "ha", "hardware_version",
            "hostname", "hosts", "ip", "issuer", "kind", "link", "maintenance_mode", "mask", "members_seen", "memory_GB",
            "memory_GiB", "memory_gb", "message", "model", "mtu", "name", "netstack", "not_yet_used_GB", "nvidia_driver",
            "oldest_snapshot_days", "on_for", "paths", "port_label", "portgroup", "portgroups", "ports", "power_state",
            "powered_on", "product", "protocol", "provisioned_GB", "running", "rx_drops", "rx_errors", "serial", "services",
            "snapshot", "snapshots", "sockets", "standby", "status", "subject", "switch", "switch_model", "switch_os",
            "switch_port", "time", "tools_status", "tx_drops", "tx_errors", "uplink", "used_GB", "user", "uuid", "vds_mtu",
            "vendor", "version", "version_status", "vgpu_profile", "vlan", "vmk", "vmnic", "vms", "vsan_health", "vswitch"}
        self.assertFalse(set(columns) & not_kinds)

        async def rows_of(fleet):
            raw = await svc._collect_tolerant(fleet, "")
            if fleet.key == "vm_templates":                # the demo has none: its VMs, as templates
                raw = [dict(r, **{"config.template": True}) for r in raw]
            joined = (await svc.vim.collect_map(fleet.join_kind(), fleet.join_properties)
                      if fleet.join_kind_name else None)
            return fleet.shape(raw, joined) if joined is not None else fleet.shape(raw)

        self.assertEqual(set(tools._FLEET_SHOWS), {f.key for f in tools.FLEET_QUERIES})
        for fleet in tools.FLEET_QUERIES:
            with self.subTest(fleet=fleet.key):
                rows = asyncio.run(rows_of(fleet))
                self.assertTrue(rows, "the demo gives no rows to check")
                every = {k for row in rows for k in row}
                self.assertFalse(every - set(columns) - not_kinds, "a column neither a kind nor named as none")
                keys = {k for row in drop_empty_columns(rows) for k in row}       # the columns the answer keeps
                shown = {columns[k] for k in keys if k in columns}
                if fleet.kind_name in tools._FLEET_LEAF:
                    shown.add(tools._FLEET_LEAF[fleet.kind_name])
                self.assertEqual(shown, set(tools._FLEET_SHOWS[fleet.key]))

if __name__ == "__main__":
    unittest.main()
