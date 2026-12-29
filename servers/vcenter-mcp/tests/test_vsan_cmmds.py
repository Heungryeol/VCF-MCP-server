"""vSAN CMMDS roles (admin, 159 2026-11-19): "vSAN CMMDS 마스터 누구야" -- which host is master, backup and
agent in each vSAN cluster, from each host's own HostVsanSystem.QueryHostStatus().

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vsan_cmmds
"""
from __future__ import annotations

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from test_sweep_1102 import ask, key_of                     # noqa: E402
from vcenter_mcp import vim_client                        # noqa: E402
from vcenter_mcp.tools import vsan_cmmds_headline         # noqa: E402
from vcenter_mcp.vim_client import _vsan_cmmds_refine, _vsan_cmmds_rows     # noqa: E402


def raw(host, cluster, role="", members=(), error="", state="connected", uuid=None):
    row = {"host": host, "cluster": cluster, "node_uuid": uuid if uuid is not None else f"u-{host}",
           "connection_state": state, "role": role, "health": "healthy" if role else "", "members": list(members)}
    if error:
        row["error"] = error
    return row


class TestTheSentences(unittest.TestCase):

    def test_cmmds_and_vsan_role_sentences_reach_the_sweep(self):
        for q in ("vSAN CMMDS 마스터 누구야", "CMMDS 조회해줘", "vsan 마스터 노드 어디야", "ks-mgmt-cl01 vSAN 백업 노드",
                  "esx09 가 vSAN 마스터야?", "vSAN master node", "vSAN 클러스터 노드 역할 보여줘", "vSAN 서브클러스터 멤버",
                  "vSAN backup node", "vSAN agent node", "vSAN node role", "vSAN sub-cluster member",
                  "esxcli vsan cluster get 결과 보여줘", "esx10 vSAN 역할 뭐야",
                  # Review R2: mixed forms and the yes/no questions about the other roles.
                  "vSAN backup 노드 누구야", "vSAN agent 노드 목록", "esx09 가 vSAN 백업이야?", "esx10 이 vSAN 에이전트야?",
                  # A on #737: "지정된" asks who the master is.
                  "vSAN 마스터로 지정된 호스트 알려줘", "esx10 vSAN 역할 뭐야", "who is the vSAN master"):
            with self.subTest(q=q):
                self.assertEqual(key_of(q), "vsan_cmmds")

    def test_master_without_vsan_and_the_how_tos_do_not(self):
        for q in ("vSAN 상태 보여줘", "vSAN 노드 상태", "마스터 이미지 목록", "SDDC Manager 마스터", "vSAN 마스터 변경 방법",
                  "CMMDS 마스터 선출 절차", "NSX 마스터 노드", "vSAN 폴트 도메인 구성 보여줘", "vSAN 백업 정책",
                  "CMMDS 오류 로그 보여줘", "vSAN 마스터 노드 알람", "CMMDS error logs", "CMMDS 로그",
                  # Review R1: when/why/what-if, metrics, VMs, keys, documents and tools stay where they went.
                  "vSAN 마스터 노드 failover 원인", "vSAN 마스터 노드 바뀐 시간", "vSAN 클러스터 마스터 노드 언제 바뀌었어",
                  "vSAN 마스터 노드 바뀐 이력", "vSAN 마스터 노드 장애 시 영향", "vSAN 마스터 노드 재부팅 해도 돼?",
                  "vSAN 마스터 노드 CPU 사용률", "vSAN 마스터 호스트 메모리 사용량 추이", "vSAN 암호화 마스터 키 확인",
                  "vSAN 마스터 노드 KB 문서", "cmmds-tool 사용법 알려줘", "vsanDatastore 에 있는 마스터 VM 목록",
                  "vsanDatastore 의 master VM 스냅샷 보여줘", "vSAN 클러스터의 마스터 VM 전원 상태",
                  "vsan-cl01 에 있는 k8s master VM 상태", "vSAN 마스터 노드가 하는 일이 뭐야", "vSAN 역할 기반 권한",
                  # Review R2-N1: a role that is a permission or a service's.
                  "vSAN 관리자 역할 있어?", "vSAN 관리자 역할 보여줘", "vSAN admin role 보여줘", "vSAN Health Service 역할", "vSAN 파일 서비스 역할",
                  "vSAN witness 어플라이언스 역할이 뭐야", "vSAN 스토리지 정책 역할", "vCenter 역할 목록",
                  # A on #737: another thing's role, and what CMMDS is.
                  "vSAN 캐시 디스크 역할은 뭐야", "vSAN 디스크 그룹의 캐시 티어 역할 알려줘", "vSAN ESA 스토리지 풀 역할 알려줘",
                  "vSAN 네트워크 역할 알려줘", "vSAN CMMDS 가 뭐야", "vSAN witness 역할은 뭐야", "vSAN 관리 역할 보여줘",
                  "vSAN 마스터 지정 방법"):
            with self.subTest(q=q):
                self.assertNotEqual(key_of(q), "vsan_cmmds")


class TestTheRows(unittest.TestCase):

    def test_master_first_and_every_other_host_says_whether_the_master_sees_it(self):
        rows = _vsan_cmmds_rows([
            raw("b.lab", "C1", "agent"), raw("a.lab", "C1", "backup"),
            raw("m.lab", "C1", "master", members=["u-m.lab", "u-a.lab"]),
            raw("x.lab", "C1", error="vCenter 연결 notResponding", state="notResponding")])
        self.assertEqual([(r["host"], r["cmmds_role"], r["members_seen"]) for r in rows],
                         [("m.lab", "마스터", "2/4 (안 보임: b, x)"), ("a.lab", "백업", "마스터에 보임"),
                          ("b.lab", "에이전트", "마스터에 안 보임"),
                          ("x.lab", "확인 못 함 (vCenter 연결 notResponding)", "마스터에 안 보임")])

    def test_two_masters_give_no_single_member_list_to_compare_with(self):
        rows = _vsan_cmmds_rows([raw("p.lab", "C", "master", members=["u-p.lab"]),
                                 raw("q.lab", "C", "master", members=["u-q.lab"])])
        self.assertEqual([r["members_seen"] for r in rows], ["", ""])
        head = vsan_cmmds_headline(rows)
        self.assertIn("C: 마스터 p, q — 마스터가 2개: 호스트끼리 나뉜(파티션) 것으로 보임.", head)

    def test_no_master_is_said_and_no_role_is_made_up(self):
        rows = _vsan_cmmds_rows([raw("a.lab", "C", error="HostNotConnected"), raw("b.lab", "C", "agent")])
        head = vsan_cmmds_headline(rows)
        self.assertIn("C: 에이전트 1대 · 확인 못 함 1대(a — HostNotConnected) — 마스터를 확인하지 못함.", head)
        self.assertNotIn("마스터 a", head)

    def test_a_host_vcenter_lost_that_the_master_still_lists_is_said_in_so_many_words(self):
        rows = _vsan_cmmds_rows([raw("m.lab", "C", "master", members=["u-m.lab", "u-x.lab"]),
                                 raw("x.lab", "C", error="vCenter 연결 notResponding", state="notResponding")])
        head = vsan_cmmds_headline(rows)
        self.assertIn("마스터가 보는 멤버 2/2 — vCenter 와 끊긴 x 도 vSAN 멤버로는 보임", head)
        # Not listed by the master: the short count is what is said, not "still a member".
        rows = _vsan_cmmds_rows([raw("m.lab", "C", "master", members=["u-m.lab"]),
                                 raw("x.lab", "C", error="vCenter 연결 notResponding", state="notResponding")])
        head = vsan_cmmds_headline(rows)
        self.assertIn("마스터가 보는 멤버 1/2 (안 보임: x)", head)
        self.assertNotIn("멤버로는 보임", head)

    def test_a_host_without_a_node_uuid_is_not_claimed_either_way(self):
        rows = _vsan_cmmds_rows([raw("m.lab", "C", "master", members=["u-m.lab"]),
                                 raw("x.lab", "C", error="vCenter 연결 disconnected", state="disconnected", uuid="")])
        self.assertEqual(rows[1]["members_seen"], "")
        self.assertNotIn("멤버로는 보임", vsan_cmmds_headline(rows))

    def test_a_state_that_is_no_role_is_said_as_that_state_not_as_an_agent(self):
        """R1-5: decommissioning and the maintenance states vanished from the first line."""
        rows = _vsan_cmmds_rows([raw("m.lab", "C", "master", members=["u-m.lab", "u-d.lab", "u-e.lab"]),
                                 raw("d.lab", "C", "decommissioning"), raw("e.lab", "C", "enteringMaintenanceMode"),
                                 raw("z.lab", "C", "somethingNew")])
        cells = {r["host"]: r["cmmds_role"] for r in rows}
        self.assertEqual(cells["d.lab"], "해체 중 (decommissioning)")
        self.assertEqual(cells["z.lab"], "somethingNew (somethingNew)")
        head = vsan_cmmds_headline(rows)
        self.assertIn("그 밖의 상태 3대(d(해체 중), e(유지보수 모드 진입 중), z(somethingNew))", head)
        self.assertNotIn("에이전트", head)

    def test_a_witness_outside_the_cluster_is_named_apart_and_not_a_missing_master(self):
        """R1-6: the stretched cluster's witness was counted in ("4/3") and its own line said "no master"."""
        rows = _vsan_cmmds_rows([raw("a.lab", "C", "master", members=["u-a.lab", "u-b.lab", "u-c.lab", "u-w.lab"]),
                                 raw("b.lab", "C", "backup"), raw("c.lab", "C", "agent"), raw("w.lab", "", "agent")])
        master = next(r for r in rows if r["cmmds_role"] == "마스터")
        self.assertEqual(master["members_seen"], "3/3 (+ 이 클러스터 밖 1개: w — witness 일 수 있음)")
        head = vsan_cmmds_headline(rows)
        self.assertIn("마스터가 보는 멤버 3/3 (+ 이 클러스터 밖 1개: w — witness 일 수 있음)", head)
        self.assertIn("(클러스터 밖 vSAN 호스트): 에이전트 1대 (w) — 어느 클러스터에도 속하지 않은 vSAN 호스트(witness 일 수 있음).", head)
        self.assertNotIn("마스터를 확인하지 못함", head)
        # An outsider vCenter does not know is named by its UUID's start.
        rows = _vsan_cmmds_rows([raw("a.lab", "C", "master", members=["u-a.lab", "abcdef0123456789"])])
        self.assertIn("이 클러스터 밖 1개: abcdef01", rows[0]["members_seen"])

    def test_the_master_view_is_said_once(self):
        rows = _vsan_cmmds_rows([raw("m.lab", "C", "master", members=["u-m.lab", "u-x.lab"]), raw("b.lab", "C", "agent"),
                                 raw("x.lab", "C", error="vCenter 연결 notResponding", state="notResponding")])
        self.assertEqual(vsan_cmmds_headline(rows).count("마스터가 보는 멤버"), 1)

    def test_a_large_fleet_stays_under_the_cap_with_the_role_column(self):
        """R1-3: every agent spelled out took 8 x 32 hosts to 5,107 characters."""
        import asyncio
        from vcenter_mcp.tools import slim_result
        svc = demo_dryrun.build(cap=2800)
        fleet = []
        for c in range(8):
            uuids = [f"u-{c}-{h}" for h in range(32)]
            for h in range(32):
                fleet.append({"host": f"esx{c:02d}{h:02d}.rainbow.lab", "cluster": f"cl{c:02d}", "node_uuid": uuids[h],
                              "connection_state": "connected", "role": "master" if h == 0 else "backup" if h == 1 else "agent",
                              "health": "healthy", "members": uuids if h == 0 else []})

        async def many():
            return fleet
        svc.vim.collect_vsan_cmmds = many
        raw_out = asyncio.run(svc.query(request="vSAN CMMDS 마스터 누구야", limit=20))
        from vcenter_mcp.tools import wire_len
        self.assertLessEqual(wire_len(raw_out), 2800)
        out = slim_result(raw_out)
        self.assertIn("cl07: 마스터 esx0700 · 백업 esx0701 · 에이전트 30대.", out["headline"])
        header = out["data"]["table"].split("\n")[0]
        self.assertTrue("cmmds_role" in header or "CMMDS 역할" in header, header)

    def test_short_host_names_do_not_take_each_others_cluster(self):
        rows = [{"cluster": "A", "host": "esx1.lab"}, {"cluster": "B", "host": "esx10.lab"}]
        self.assertEqual([r["cluster"] for r in _vsan_cmmds_refine(rows, "esx1 vSAN 역할")], ["A"])
        self.assertEqual([r["cluster"] for r in _vsan_cmmds_refine(rows, "esx10 vSAN 역할")], ["B"])
        self.assertEqual(_vsan_cmmds_refine(rows, "esx99 vSAN 마스터야?"), [])

    def test_a_named_agent_comes_first_and_the_first_line_says_its_role(self):
        """R2-N2: agents are counted, and with 33 hosts the table is cut -- esx10 was nowhere in the answer."""
        raws = [raw("esx08.lab", "C", "master", members=[f"u-esx{n:02d}.lab" for n in range(8, 41)]),
                raw("esx09.lab", "C", "backup")] + [raw(f"esx{n:02d}.lab", "C", "agent") for n in range(10, 41)]
        rows = _vsan_cmmds_rows(raws)
        kept = _vsan_cmmds_refine(rows, "esx10 vSAN 역할 뭐야")
        self.assertEqual(kept[0]["host"], "esx10.lab")
        self.assertEqual(len(kept), 33)
        self.assertTrue(vsan_cmmds_headline(kept, "esx10 vSAN 역할 뭐야").startswith("esx10: 에이전트 — C. C: 마스터 esx08"))

    def test_cmmds_words_and_versions_are_not_names(self):
        """R2-L2: "sub-cluster" read as a cluster name and "ESXi8.0" as a host."""
        rows = [{"cluster": "C", "host": "esx08.lab"}]
        self.assertEqual(len(_vsan_cmmds_refine(rows, "vSAN sub-cluster member 보여줘")), 1)
        self.assertEqual(len(_vsan_cmmds_refine(rows, "ESXi8.0 vSAN 마스터")), 1)
        self.assertEqual(_vsan_cmmds_refine(rows, "esx99 vSAN 마스터야?"), [])

    def test_a_witness_and_a_lost_host_are_both_said(self):
        """R2-L3: with a witness in the master's list the lost-host line went missing -- 159's esx11 case
        in a stretched cluster."""
        rows = _vsan_cmmds_rows([raw("a.lab", "C", "master", members=["u-a.lab", "u-x.lab", "u-w.lab"]),
                                 raw("x.lab", "C", error="vCenter 연결 notResponding", state="notResponding"),
                                 raw("w.lab", "", "agent")])
        head = vsan_cmmds_headline(rows)
        self.assertIn("마스터가 보는 멤버 2/2 (+ 이 클러스터 밖 1개: w — witness 일 수 있음) — vCenter 와 끊긴 x 도 "
                      "vSAN 멤버로는 보임.", head)
        self.assertIn("(클러스터 밖 vSAN 호스트): 에이전트 1대 (w)", head)

    def test_a_named_cluster_or_host_keeps_its_whole_cluster(self):
        rows = [{"cluster": "mgmt-cluster", "host": "esx12.rainbow.lab"},
                {"cluster": "rainbow-cluster", "host": "esx08.rainbow.lab"},
                {"cluster": "rainbow-cluster", "host": "esx09.rainbow.lab"}]
        self.assertEqual(len(_vsan_cmmds_refine(rows, "rainbow-cluster vSAN 마스터")), 2)
        self.assertEqual(len(_vsan_cmmds_refine(rows, "esx09 가 vSAN 마스터야?")), 2)
        self.assertEqual(_vsan_cmmds_refine(rows, "ks-mgmt-cl01 vSAN 마스터"), [])
        self.assertEqual(len(_vsan_cmmds_refine(rows, "vSAN 마스터 누구야")), 3)


class TestTheCollector(unittest.TestCase):
    """The blocking read with fake vSphere objects: who is asked, side by side under one deadline, and what
    a failure or a missing config leaves."""

    def run_collector(self, props, clusters=None, budget=None):
        client = vim_client.VimClient.__new__(vim_client.VimClient)
        cl = clusters if clusters is not None else [
            {"_moid": "domain-c1", "name": "C",
             "configurationEx": types.SimpleNamespace(vsanConfigInfo=types.SimpleNamespace(enabled=True))}]

        def collect(si, kind, properties):
            return cl if kind == "cluster" else props
        client._collect_blocking = collect
        patches = [mock.patch.object(vim_client, "vim", types.SimpleNamespace(HostSystem="host",
                                                                               ClusterComputeResource="cluster"))]
        if budget is not None:
            patches.append(mock.patch.object(vim_client, "CMMDS_BUDGET", budget))
        with patches[0], (patches[1] if len(patches) > 1 else mock.patch.object(vim_client, "CMMDS_WORKERS", 5)):
            return client._vsan_cmmds_blocking(object())

    def system(self, answer, calls, name, wait=0.0):
        def query():
            calls.append(name)
            if wait:
                import time
                time.sleep(wait)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return types.SimpleNamespace(QueryHostStatus=query)

    def host(self, name, state="connected", enabled=True, uuid="", system=None, cluster="domain-c1"):
        cfg = None if enabled is None else types.SimpleNamespace(
            enabled=enabled, clusterInfo=types.SimpleNamespace(nodeUuid=uuid))
        return {"_moid": name, "name": f"{name}.lab", "parent": types.SimpleNamespace(_moId=cluster),
                "runtime.connectionState": state, "config.vsanHostConfig": cfg, "configManager.vsanSystem": system}

    def test_only_connected_vsan_hosts_are_asked_and_a_failure_keeps_its_row(self):
        status = types.SimpleNamespace(nodeState=types.SimpleNamespace(state="master"), health="healthy",
                                       memberUuid=["n1", "n3"], nodeUuid="n1")
        calls = []
        rows = self.run_collector([
            self.host("h1", uuid="n1", system=self.system(status, calls, "h1")),
            self.host("h2", system=self.system(RuntimeError("boom"), calls, "h2")),
            self.host("h3", state="notResponding", uuid="n3", system=self.system(status, calls, "h3")),
            self.host("h4", enabled=False, system=self.system(status, calls, "h4"))])
        self.assertEqual([r["host"] for r in rows], ["h1.lab", "h2.lab", "h3.lab"])     # h4: vSAN off
        self.assertEqual(sorted(calls), ["h1", "h2"])                                   # h3: not reachable, not asked
        self.assertEqual((rows[0]["role"], rows[0]["members"], rows[0]["cluster"]), ("master", ["n1", "n3"], "C"))
        self.assertEqual(rows[1]["error"], "boom")
        self.assertEqual((rows[2]["error"], rows[2]["node_uuid"]), ("vCenter 연결 notResponding", "n3"))

    def test_a_host_without_its_vsan_config_in_a_vsan_cluster_keeps_a_row_and_is_not_asked(self):
        """R1-8: a disconnected host may come back without vsanHostConfig; dropping it left the master's
        entry for it an unnamed UUID. Outside a vSAN cluster such a host is no vSAN host (R1 M7)."""
        calls = []
        rows = self.run_collector([self.host("h5", enabled=None, system=self.system(None, calls, "h5")),
                                   self.host("h6", enabled=None, cluster="domain-c2",
                                             system=self.system(None, calls, "h6"))],
                                  clusters=[{"_moid": "domain-c1", "name": "C", "configurationEx": types.SimpleNamespace(
                                      vsanConfigInfo=types.SimpleNamespace(enabled=True))},
                                            {"_moid": "domain-c2", "name": "D", "configurationEx": types.SimpleNamespace(
                                                vsanConfigInfo=types.SimpleNamespace(enabled=False))}])
        self.assertEqual([(r["host"], r.get("error")) for r in rows], [("h5.lab", "vSAN 설정을 읽지 못함")])
        self.assertEqual(calls, [])

    def test_the_hosts_are_asked_side_by_side_and_a_hung_one_times_out(self):
        """R1-7: one by one, a hung hostd held the whole answer; now the deadline answers for it."""
        import time
        status = types.SimpleNamespace(nodeState=types.SimpleNamespace(state="agent"), health="healthy",
                                       memberUuid=[], nodeUuid="")
        calls = []
        props = [self.host(f"h{i}", system=self.system(status, calls, f"h{i}", wait=0.3)) for i in range(5)]
        props.append(self.host("hung", system=self.system(status, calls, "hung", wait=3)))
        start = time.monotonic()
        rows = self.run_collector(props, budget=1.0)
        took = time.monotonic() - start
        # Budget 1 s + load margin: the full suite on 4 CPUs measured 2.07 s here. One by one, the hung
        # 3 s host would take 4.5 s, so 3.0 s still tells the two apart.
        self.assertLess(took, 3.0)                     # five 0.3 s hosts at once, the hung one cut at 1 s
        by = {r["host"]: r for r in rows}
        self.assertEqual(by["hung.lab"]["error"], "1초 안에 답 없음")
        self.assertEqual(sum(1 for r in rows if r.get("role") == "agent"), 5)


class TestTheAsksAreDaemons(TestTheCollector):

    def test_the_asking_threads_are_daemons_and_the_workers_never_zero(self):
        """A on #737: executor workers are joined at exit -- a hung hostd held `systemctl restart`."""
        import threading
        seen = []
        status = types.SimpleNamespace(nodeState=types.SimpleNamespace(state="agent"), health="", memberUuid=[], nodeUuid="")

        def query():
            seen.append(threading.current_thread().daemon)
            return status
        props = [self.host("h1", system=types.SimpleNamespace(QueryHostStatus=query))]
        self.run_collector(props)
        self.assertEqual(seen, [True])
        import inspect
        with mock.patch.dict(os.environ, {"VC_CMMDS_WORKERS": "0.5"}):
            self.assertEqual(max(1, int(vim_client._env_number("VC_CMMDS_WORKERS", 5))), 1)
        self.assertIn('CMMDS_WORKERS = max(1, int(_env_number("VC_CMMDS_WORKERS", 5)))', inspect.getsource(vim_client))


class TestCallsNeverMade(TestTheCollector):

    def test_a_call_queued_behind_hung_ones_is_not_called_unanswered(self):
        """R2-N3: five hung hosts filled the workers; the healthy ones behind them were said to give no answer."""
        status = types.SimpleNamespace(nodeState=types.SimpleNamespace(state="agent"), health="healthy",
                                       memberUuid=[], nodeUuid="")
        calls = []
        props = [self.host(f"hung{i}", system=self.system(status, calls, f"hung{i}", wait=3)) for i in range(5)]
        props += [self.host(f"ok{i}", system=self.system(status, calls, f"ok{i}")) for i in range(3)]
        rows = self.run_collector(props, budget=0.5)
        by = {r["host"]: r.get("error") for r in rows}
        self.assertEqual({by[f"hung{i}.lab"] for i in range(5)}, {"0.5초 안에 답 없음"})
        self.assertEqual({by[f"ok{i}.lab"] for i in range(3)}, {"시간이 다 돼 묻지 못함"})


class TestTheDryRunAnswer(unittest.TestCase):

    def test_the_answer_names_the_roles_per_cluster(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "vSAN CMMDS 마스터 누구야")
        self.assertEqual((out["used"]["source"], out["query"]), ("vsphere-sdk", "vsan_cmmds"))
        self.assertIn("rainbow-cluster: 마스터 esx08 · 백업 esx09 · 에이전트 1대 · 확인 못 함 1대(esx11 — vCenter 연결 "
                      "notResponding) · 마스터가 보는 멤버 4/4 — vCenter 와 끊긴 esx11 도 vSAN 멤버로는 보임.", out["headline"])
        self.assertIn("mgmt-cluster: 마스터 esx12.", out["headline"])
        self.assertIn("| rainbow-cluster | esx08.rainbow.lab | 마스터 | 4/4 |", out["data"]["table"])

    def test_a_name_narrows_and_an_unknown_cluster_says_which_there_are(self):
        svc = demo_dryrun.build(cap=2800)
        one = ask(svc, "mgmt-cluster vSAN 마스터", name="mgmt-cluster")
        self.assertTrue(one["headline"].startswith("mgmt-cluster: 마스터 esx12."))
        self.assertNotIn("rainbow-cluster", one["headline"])
        missing = ask(svc, "ks-mgmt-cl01 vSAN 백업 노드", name="ks-mgmt-cl01")
        self.assertEqual(missing["headline"], "'ks-mgmt-cl01' 이라는 클러스터가 없습니다. vSAN 클러스터: mgmt-cluster, rainbow-cluster.")
        nohost = ask(svc, "esx99 vSAN 마스터야?")
        self.assertEqual(nohost["headline"], "'esx99' 라는 vSAN 호스트가 없습니다. vSAN 클러스터: mgmt-cluster, rainbow-cluster.")

    def test_a_vcenter_without_vsan_says_there_is_no_cmmds(self):
        import asyncio
        svc = demo_dryrun.build(cap=2800)

        async def none():
            return []
        svc.vim.collect_vsan_cmmds = none
        out = ask(svc, "vSAN CMMDS 마스터 누구야")
        self.assertEqual(out["headline"], "이 vCenter 에는 vSAN 을 쓰는 호스트가 없어 CMMDS 역할(마스터·백업·에이전트)이 없습니다.")


if __name__ == "__main__":
    unittest.main()
