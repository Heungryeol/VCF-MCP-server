"""ESXi host information with usage, VMs, model, cores and hyper-threading.

159, 2026-10-21: "ESX 호스트 정보", "호스트 상세 정보 보여줘" and
"esx08.rainbow.lab 상세 정보 보여줘" all came back as name | connection_state |
power_state | host_uuid -- the REST host record. The admin wants CPU and
memory usage, resident VMs, model, physical cores and HT by default.
"""
import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp import host_info                               # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len             # noqa: E402

NS = types.SimpleNamespace
GIB = 1024 ** 3


def ask(svc, q, **kw):
    return asyncio.run(svc.query(request=q, limit=15, **kw))


def host(name, cpu=26880, mem=314572, ht=None, state="connected", vms=(), stats=True, cores=64,
         maintenance=False, moid=None):
    return {"name": name, "_moid": moid or name, "parent": NS(_moId="domain-c8"),
            "vm": [NS(_moId=v) for v in vms],
            "runtime.connectionState": state, "runtime.powerState": "poweredOn",
            "runtime.inMaintenanceMode": maintenance,
            "summary.quickStats": NS(overallCpuUsage=cpu, overallMemoryUsage=mem) if stats else None,
            "summary.hardware": NS(vendor="Lenovo", model="ThinkSystem SR650 V4", cpuModel="Intel(R)  Xeon(R) 6530",
                                   cpuMhz=2100, numCpuPkgs=2, numCpuCores=cores, numCpuThreads=cores * 2,
                                   memorySize=512 * GIB),
            "summary.config.product": NS(fullName="VMware ESXi 9.1.0 build-24500000", version="9.1.0",
                                         build="24500000"),
            "config.hyperThread": ht if ht is not None else NS(available=True, active=True, config=True),
            "config.graphicsInfo": []}


def raw(*hosts, power=None):
    return {"hosts": list(hosts), "vm_power": power or {}, "clusters": {"domain-c8": "ks-mgmt-cl01"}}


class TestValues(unittest.TestCase):
    def test_cpu_and_memory_percent_from_quickstats_and_hardware(self):
        r = host_info.shape(raw(host("esx08.rainbow.lab", cpu=26880, mem=314572)))[0]
        # 26880 MHz of 2100 MHz x 64 cores; 314572 MB of 512 GiB.
        self.assertAlmostEqual(r["cpu_pct"], 20.0, places=1)
        self.assertAlmostEqual(r["mem_pct"], 60.0, places=1)
        self.assertEqual(r["cluster"], "ks-mgmt-cl01")
        self.assertEqual(r["cpu_model"], "Intel(R) Xeon(R) 6530")
        self.assertEqual(r["esxi"], "9.1.0 (24500000)")

    def test_vm_count_and_powered_on_count(self):
        r = host_info.shape(raw(host("esx08", vms=("vm-1", "vm-2", "vm-3")),
                                power={"vm-1": "poweredOn", "vm-2": "poweredOff", "vm-3": "poweredOn"}))[0]
        self.assertEqual((r["vms"], r["vms_on"]), (3, 2))
        self.assertEqual(host_info._cells(r)["VM(켜짐/전체)"], "2/3")

    def test_hyperthreading_states_including_not_available(self):
        cases = [(NS(available=True, active=True, config=True), "사용"),
                 (NS(available=True, active=False, config=False), "미사용"),
                 (NS(available=True, active=False, config=True), "미사용(재부팅 후 사용)"),
                 (NS(available=False, active=False, config=False), "지원 안 함")]
        for info, want in cases:
            with self.subTest(want=want):
                self.assertEqual(host_info.shape(raw(host("h", ht=info)))[0]["ht"], want)
        no_info = host("h")
        no_info["config.hyperThread"] = None
        self.assertEqual(host_info.shape(raw(no_info))[0]["ht"], "—")

    def test_missing_quickstats_is_unknown_not_zero(self):
        rows = host_info.shape(raw(host("esx08.rainbow.lab", cpu=26880, mem=314572),
                                   host("esx09.rainbow.lab", stats=False),
                                   host("esx10.rainbow.lab", cpu=0, mem=0, state="disconnected")))
        self.assertIsNone(rows[1]["cpu_pct"])
        self.assertIsNone(rows[2]["cpu_pct"])          # a disconnected host's 0 is "not reported"
        self.assertEqual(host_info._cells(rows[1])["CPU%"], "—")
        self.assertEqual(rows[2]["state"], "연결 끊김")
        line = host_info.headline(rows)
        self.assertIn("CPU 평균 20%", line)
        self.assertIn("사용률을 보고하지 않은 호스트 2대는 평균에서 뺐습니다", line)
        one = host_info.headline(rows[1:2], named=True)
        self.assertIn("CPU —", one)
        self.assertIn("보고하지 않았습니다", one)

    def test_headline_names_the_busiest_hosts(self):
        rows = host_info.shape(raw(host("esx08.rainbow.lab", cpu=26880, mem=157286),
                                   host("esx09.rainbow.lab", cpu=53760, mem=367001)))
        line = host_info.headline(rows)
        self.assertTrue(line.startswith("호스트 2대 — CPU 평균 30%, 메모리 평균 50%"), line)
        self.assertIn("CPU 최고 esx09 40%", line)
        self.assertIn("메모리 최고 esx09 70%", line)

    def test_maintenance_mode_shows_in_the_state(self):
        r = host_info.shape(raw(host("h", maintenance=True)))[0]
        self.assertEqual(r["state"], "유지보수 모드")


class TestFolding(unittest.TestCase):
    def rows(self, n=12):
        hosts = [host(f"esx{10 + i:02d}.rainbow.lab", cpu=1000 * (i + 1), mem=10000 * (i + 1), cores=64)
                 for i in range(n)]
        return host_info.shape(raw(*hosts))

    def test_everything_fits_with_a_large_cap(self):
        out = host_info.answer(self.rows(4), "", {"ok": True}, lambda r: True)
        self.assertNotIn("folded", out)
        self.assertIn("| 호스트 | 클러스터 | 상태 | CPU% | 메모리% | VM(켜짐/전체) | 모델 | 소켓·코어·스레드 | HT | ESXi |",
                      out["reply"])

    def test_constant_columns_are_lifted_before_any_is_cut(self):
        rows = self.rows(12)
        full = host_info.answer(rows, "", {"ok": True}, lambda r: True)["reply"]
        out = host_info.answer(rows, "", {"ok": True}, lambda r: len(r["reply"]) < len(full) - 50)
        self.assertIn("공통: 클러스터 ks-mgmt-cl01", out["reply"])
        self.assertIn("모델 Lenovo ThinkSystem SR650 V4", out["reply"])
        self.assertNotIn("folded", out)                 # nothing lost
        self.assertEqual(out["reply"].count("rainbow.lab |"), 12)

    def test_columns_fold_before_rows_and_the_answer_says_so(self):
        rows = self.rows(12)
        # Different ESXi builds keep that column from being lifted.
        for i, r in enumerate(rows):
            r["esxi"] = f"9.1.0 (2450000{i % 10})"
        out = host_info.answer(rows, "", {"ok": True}, lambda r: len(r["reply"]) < 900)
        self.assertLess(len(out["reply"]), 900)
        self.assertIn("접은 열: ESXi", out["reply"])
        self.assertEqual(out["reply"].count("rainbow.lab |"), 12)   # every host still there
        tight = host_info.answer(rows, "", {"ok": True}, lambda r: len(r["reply"]) < 700)
        self.assertIn("나머지", tight["reply"])
        self.assertIn("\"<호스트> 정보\"", tight["reply"])

    def test_the_lab_answer_fits_the_demo_cap(self):
        svc = demo_dryrun.build(cap=1000)
        r = ask(svc, "ESX 호스트 정보")
        self.assertEqual(r["used"]["query"], "host_info")
        self.assertLessEqual(wire_len(slim_result(dict(r))), 1000)
        self.assertIn("esx11", r["reply"])


class TestAnswers(unittest.TestCase):
    def test_the_three_sentences_from_159(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("ESX 호스트 정보", "호스트 상세 정보 보여줘", "ESXi 호스트 목록", "호스트 스펙"):
            r = ask(svc, q)
            self.assertEqual(r["used"]["query"], "host_info", q)
            self.assertTrue(r["headline"].startswith("호스트 4대 — CPU 평균 25%, 메모리 평균 52%, VM 188대(켜짐 125)"),
                            r["headline"])
            self.assertIn("CPU 최고 esx09 40%", r["headline"])
            self.assertIn("| esx08.rainbow.lab | rainbow-cluster | 연결됨 | 20% | 60% | 31/47 | "
                          "Lenovo ThinkSystem SR650 V4 | 2·64·128 | 사용 | 9.1.0 (24500000) |", r["reply"])
        for q in ("esx08.rainbow.lab 상세 정보 보여줘", "esx08 정보", "esx08 사양"):
            r = ask(svc, q)
            self.assertEqual(r["used"]["query"], "host_info", q)
            self.assertEqual(r["resolved_name"], "esx08.rainbow.lab")
            self.assertTrue(r["headline"].startswith(
                "esx08.rainbow.lab: Lenovo ThinkSystem SR650 V4 — CPU 20%, 메모리 60%, VM 47대(켜짐 31)"), q)
            self.assertIn("| 하이퍼스레딩 | 사용 |", r["reply"])
            self.assertIn("| 소켓·코어·스레드 | 2·64·128 |", r["reply"])
            self.assertIn("| GPU | NVIDIA L40S |", r["reply"])

    def test_an_unknown_host_is_not_found(self):
        r = ask(demo_dryrun.build(cap=2800), "esx12 정보")
        self.assertEqual(r.get("error"), "not_found")

    def test_an_address_no_host_is_named_by_goes_to_the_next_route(self):
        # A's re-review of #50 (item 2): a vmk IP or any other address is not
        # "no such host"; the route main (e993e18) took answers it.
        svc = demo_dryrun.build(cap=2800)
        r = ask(svc, "192.168.120.13 호스트 정보")
        self.assertEqual(r["used"].get("op_id"), "get_api_vcenter_host")
        self.assertNotIn(host_info.SDK_GAP, r.get("headline") or "")
        r = ask(svc, "10.0.0.5 정보")
        self.assertEqual(r.get("error"), "no_match")
        self.assertNotEqual((r.get("used") or {}).get("query"), "host_info")


class TestFallback(unittest.TestCase):
    def test_sdk_off_answers_from_rest_and_says_what_is_missing(self):
        svc = demo_dryrun.build(cap=2800)
        svc.vim = None
        r = ask(svc, "ESX 호스트 정보")
        self.assertEqual(r["used"]["op_id"], "get_api_vcenter_host")
        self.assertIn("읽지 못했습니다", r["headline"])
        self.assertIn("0 이 아니라", r["headline"])

    def test_sdk_read_failure_answers_from_rest_too(self):
        svc = demo_dryrun.build(cap=2800)

        async def broken():
            raise RuntimeError("session expired")
        svc.vim.collect_host_info = broken
        r = ask(svc, "호스트 상세 정보 보여줘")
        self.assertEqual(r["used"]["op_id"], "get_api_vcenter_host")
        self.assertIn(host_info.SDK_GAP, r["headline"])
        # The gap is said once: the next question does not inherit it.
        r = ask(svc, "데이터스토어 목록")
        self.assertNotIn("SDK", r.get("headline") or "")


class TestRouting(unittest.TestCase):
    def test_host_info_sentences(self):
        for q, name in (("ESX 호스트 정보", ""), ("ESXi 호스트 목록", ""), ("호스트 상세 정보 보여줘", ""),
                        ("호스트 스펙", ""), ("esx08.rainbow.lab 상세 정보 보여줘", "esx08.rainbow.lab"),
                        ("esx08 정보", "esx08"), ("esx08 사양", "esx08"), ("show host details", "")):
            with self.subTest(q=q):
                self.assertTrue(host_info.asks_host_info(q, name))

    def test_narrower_host_questions_keep_their_routes(self):
        svc = demo_dryrun.build(cap=2800)
        cases = {"ESXi 호스트 버전 정보 보여줘": "host_builds",
                 "GPU 가 꽂힌 호스트와 모델": "host_hardware",
                 "esx08 하드웨어 정보": "host_hardware",
                 "esx11 VMkernel 어댑터 MTU 보여줘": "host_vmk",
                 "esx09 VM 목록": "vm_placement",
                 "esx09 업링크가 어느 스위치 포트에 꽂혀 있어": "host_uplinks",
                 "vSphere 구성도 그려줘": "topology",
                 "유지보수 모드 호스트 목록": "host_state"}
        for q, want in cases.items():
            with self.subTest(q=q):
                r = ask(svc, q)
                self.assertEqual((r.get("used") or {}).get("query"), want, r.get("headline"))
        for q in ("esx09 호스트 상태 알려줘", "꺼져 있는 호스트", "호스트 CPU 사용률", "bvx-testvm01 호스트 정보",
                  "esx08 관계 보여줘", "호스트별 VM 수", "esx08 CPU 추이 그래프 그려줘", "ESX 호스트 추가 방법",
                  "물리 토폴로지 보여줘"):
            with self.subTest(q=q):
                r = ask(svc, q)
                self.assertNotEqual((r.get("used") or {}).get("query"), "host_info")


class TestOneRead(unittest.TestCase):
    def test_hosts_vms_and_clusters_come_from_one_retrieve_call(self):
        class Host: pass                                            # noqa: E701
        class VM: pass                                              # noqa: E701
        class Cluster: pass                                         # noqa: E701
        calls = []
        pc = NS(
            TraversalSpec=lambda **kw: NS(**kw), ObjectSpec=lambda **kw: NS(**kw),
            PropertySpec=lambda **kw: NS(**kw), FilterSpec=lambda **kw: NS(**kw),
            RetrieveOptions=lambda: NS())
        vim = NS(HostSystem=Host, VirtualMachine=VM, ClusterComputeResource=Cluster,
                 PropertyCollector=pc, view=NS(ContainerView=object))

        def obj(cls, moid, **props):
            o = cls()
            o._moId = moid
            return NS(obj=o, propSet=[NS(name=k.replace("__", "."), val=v) for k, v in props.items()])

        def retrieve(specSet, options):
            calls.append([p.type for p in specSet[0].propSet])
            return NS(token=None, objects=[obj(Host, "host-1", name="esx08"),
                                           obj(VM, "vm-1", runtime__powerState="poweredOn"),
                                           obj(Cluster, "domain-c8", name="ks-mgmt-cl01")])
        view = NS(Destroy=lambda: None)
        content = NS(rootFolder=None, viewManager=NS(CreateContainerView=lambda *a: view),
                     propertyCollector=NS(RetrievePropertiesEx=retrieve))
        out = host_info.collect_blocking(NS(RetrieveContent=lambda: content), vim)
        self.assertEqual(calls, [[Host, VM, Cluster]])
        self.assertEqual(out["vm_power"], {"vm-1": "poweredOn"})
        self.assertEqual(out["clusters"], {"domain-c8": "ks-mgmt-cl01"})
        self.assertEqual(out["hosts"][0]["name"], "esx08")


class TestQaOn50(unittest.TestCase):
    """Independent QA on #50 (5ed140e)."""

    def test_m3_many_hosts_fit_the_cap(self):
        for n, cap in ((40, 1000), (60, 1000), (200, 2800), (400, 2800)):
            with self.subTest(hosts=n, cap=cap):
                hosts = [host(f"esx{i:03d}.rainbow.lab", cpu=1000 * (i % 30), mem=5000 * (i % 30), moid=f"h{i}")
                         for i in range(1, n + 1)]
                out = host_info.answer(host_info.shape(raw(*hosts)), "", {"ok": True},
                                       lambda r, c=cap: wire_len(slim_result(dict(r))) <= c)
                self.assertLessEqual(wire_len(slim_result(dict(out))), cap)
                self.assertIn(f"호스트 {n}대", out["reply"])

    def test_m4_the_sdk_gap_line_is_only_on_the_rest_host_list(self):
        svc = demo_dryrun.build(cap=2800)

        async def broken():
            raise RuntimeError("session expired")
        svc.vim.collect_host_info = broken
        r = ask(svc, "esx08 사양")
        self.assertEqual(r["used"]["query"], "host_hardware")       # model and cores are there
        self.assertNotIn("읽지 못했습니다", r["headline"])

    def test_qa2_sdk_off_a_named_host_gets_its_rest_record_not_no_match(self):
        svc = demo_dryrun.build(cap=2800)
        svc.vim = None
        r = ask(svc, "esx08 정보")
        self.assertNotIn("error", r)
        self.assertEqual(r["used"]["op_id"], "get_api_vcenter_host")
        self.assertIn(host_info.SDK_GAP, r["headline"])
        # SDK up but the host read failing: another sweep that answers keeps it.
        svc = demo_dryrun.build(cap=2800)

        async def broken():
            raise RuntimeError("x")
        svc.vim.collect_host_info = broken
        self.assertEqual(ask(svc, "esx08 정보")["used"]["op_id"], "get_api_vcenter_host")

    def test_m5_standby_and_powered_off_hosts_report_no_usage(self):
        standby = host("esx09.rainbow.lab", cpu=0, mem=0)
        standby["runtime.powerState"] = "standBy"
        off = host("esx10.rainbow.lab", cpu=0, mem=0)
        off["runtime.powerState"] = "poweredOff"
        rows = host_info.shape(raw(host("esx08.rainbow.lab", cpu=26880, mem=314572), standby, off))
        self.assertEqual([r["cpu_pct"] is None for r in rows], [False, True, True])
        self.assertEqual((rows[1]["state"], rows[2]["state"]), ("대기", "꺼짐"))
        line = host_info.headline(rows)
        self.assertIn("CPU 평균 20%", line)
        self.assertIn("보고하지 않은 호스트 2대", line)

    def test_l2_filtered_or_sorted_host_lists_keep_their_route(self):
        for q in ("연결 끊긴 호스트 목록", "응답 없는 호스트 목록", "list disconnected hosts", "호스트 목록 이름순",
                  "호스트 목록 CSV", "클러스터 rainbow-cluster 의 호스트 목록"):
            with self.subTest(q=q):
                from vcenter_mcp.turn_memory import name_in_sentence
                self.assertFalse(host_info.asks_host_info(q, host_info.target_name(q, "", name_in_sentence(q))))

    def test_l3_prefixed_esx_names_and_ip_addresses_are_hosts(self):
        self.assertTrue(host_info.asks_host_info("ks-mgmt-esx01.rainbow.lab 정보", "ks-mgmt-esx01.rainbow.lab"))
        q = "10.0.0.11 호스트 정보"
        self.assertEqual(host_info.target_name(q), "10.0.0.11")
        self.assertTrue(host_info.asks_host_info(q, host_info.target_name(q)))
        self.assertFalse(host_info.asks_host_info("bvx-testvm01 호스트 정보", "bvx-testvm01"))

    def test_l4_templates_are_not_counted_as_vms(self):
        rows = host_info.shape(dict(raw(host("h", vms=("vm-1", "vm-2", "tpl-1")),
                                        power={"vm-1": "poweredOn", "vm-2": "poweredOff", "tpl-1": "poweredOff"}),
                                    vm_template=["tpl-1"]))
        self.assertEqual((rows[0]["vms"], rows[0]["vms_on"]), (2, 1))

    def test_follow_ups_lead_to_the_hardware_table_and_the_busiest_host(self):
        svc = demo_dryrun.build(cap=1000)
        r = ask(svc, "esx08 사양")
        self.assertEqual(r["next"][0], "esx08 하드웨어 정보 보여줘")
        self.assertLessEqual(wire_len(slim_result(dict(r))), 1000)
        r = ask(svc, "ESX 호스트 정보")
        self.assertEqual(r["next"], ["esx09 상세 정보", "물리 토폴로지 보여줘"])     # esx09 has the top CPU
        self.assertLessEqual(wire_len(slim_result(dict(r))), 1000)
        # Each follow-up goes where it says.
        want = {"esx08 하드웨어 정보 보여줘": "host_hardware", "esx09 상세 정보": "host_info",
                "물리 토폴로지 보여줘": "physical_topology", "esx08 물리 연결": "physical_topology"}
        for q, key in want.items():
            with self.subTest(q=q):
                self.assertEqual(ask(demo_dryrun.build(cap=2800), q)["used"]["query"], key)


class TestAHostNamedAnyWay(unittest.TestCase):
    """#748 review R748b-1 (admin decision 11-19): the host is picked from the inventory, not by the shape of its name.
    "ks-host-11 호스트 정보" went to the REST name route's no_match beside a host the inventory has."""

    NEW = "ks-host-11.rainbow.lab"

    def _svc(self):
        svc = demo_dryrun.build(cap=2800)
        real = svc.vim.collect_host_info
        new = self.NEW

        async def renamed():
            got = await real()
            for r in got["hosts"]:
                if str(r["name"]).startswith("esx11"):
                    r["name"] = new
            return got
        svc.vim.collect_host_info = renamed
        svc.reads = 0
        return svc

    def test_a_host_the_inventory_has_is_answered_whatever_its_name(self):
        for q, name in (("ks-host-11 호스트 정보", "ks-host-11"), (f"{self.NEW} 호스트 정보", self.NEW),
                        ("호스트 ks-host-11 상세 정보", "ks-host-11"), ("ks-host-11 호스트 정보", "")):
            with self.subTest(q=q, name=name):
                r = ask(self._svc(), q, **({"name": name} if name else {}))
                self.assertEqual(r["used"]["query"], "host_info", r)
                self.assertEqual(r["resolved_name"], self.NEW)
                self.assertRegex(r["reply"], r"\|\s*상태\s*\|")        # the row the gateway's analysis reads

    def test_the_same_sentence_without_the_host_in_the_inventory_is_what_it_was(self):
        # main: the REST name route; the table must not appear and nothing is said about a gap.
        for q in ("ks-host-99 호스트 정보", "bvx-testvm01 호스트 정보"):
            with self.subTest(q=q):
                r = ask(self._svc(), q, name=q.split()[0])
                self.assertNotEqual((r.get("used") or {}).get("query"), "host_info", r)
                self.assertNotIn(host_info.SDK_GAP, r.get("headline") or "")

    def test_a_short_name_is_the_host_only_when_it_is_the_whole_short_name(self):
        r = ask(self._svc(), "ks-host-1 호스트 정보", name="ks-host-1")
        self.assertNotEqual((r.get("used") or {}).get("query"), "host_info", r)

    def test_sdk_off_or_failing_leaves_such_a_name_to_the_routes_below_with_no_gap_said(self):
        svc = self._svc()
        svc.vim = None
        r = ask(svc, "ks-host-11 호스트 정보", name="ks-host-11")
        self.assertNotIn(host_info.SDK_GAP, r.get("headline") or "")
        self.assertNotEqual((r.get("used") or {}).get("query"), "host_info", r)
        svc = self._svc()

        async def broken():
            raise RuntimeError("session expired")
        svc.vim.collect_host_info = broken
        r = ask(svc, "ks-host-11 호스트 정보", name="ks-host-11")
        self.assertNotIn(host_info.SDK_GAP, r.get("headline") or "")
        self.assertNotEqual((r.get("used") or {}).get("query"), "host_info", r)

    def test_a_sentence_with_no_word_for_a_host_does_not_read_the_hosts(self):
        svc = self._svc()
        calls = []
        real = svc.vim.collect_host_info

        async def counting():
            calls.append(1)
            return await real()
        svc.vim.collect_host_info = counting
        for q in ("ks-host-11 정보", "ks-host-11 호스트 상태", "ks-host-11 호스트 로그"):
            ask(svc, q, name="ks-host-11")
        self.assertEqual(calls, [])

    def test_may_name_a_host(self):
        yes = (("ks-host-07 호스트 정보", "ks-host-07"), ("node-a1 host details", "node-a1"),
               ("호스트 ks-host-07 상세 정보", "ks-host-07"),
               ("log-host-1 호스트 정보", "log-host-1"),          # "log" in the name is not a narrower question
               ("ks-host-07.rainbow.lab 호스트 정보", "ks-host-07"))
        no = (("esx08 정보", "esx08"),                     # asks_host_info's own
              ("ks-host-07 정보", "ks-host-07"),            # no word for a host
              ("ks-host-07 호스트 상태", "ks-host-07"),     # a narrower question owns it
              ("ks-host-07 호스트 로그", "ks-host-07"),
              ("10.0.0.5 호스트 정보", "10.0.0.5"),         # an address stays the old rule's
              ("호스트 정보", ""), ("ks-host-07 호스트", "ks-host-07"))
        for q, name in yes:
            with self.subTest(q=q):
                self.assertTrue(host_info.may_name_a_host(q, name))
                self.assertFalse(host_info.asks_host_info(q, name))      # only the shape kept it out
        for q, name in no:
            with self.subTest(q=q):
                self.assertFalse(host_info.may_name_a_host(q, name))


if __name__ == "__main__":
    unittest.main()
