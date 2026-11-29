"""The vSAN maintenance-mode pre-check vcenter_query answers (vsan/).

Moved with the code from the retired vsan-mcp module (2026-10-15); the
Operations parts of those tests went to vcf-ops-mcp's test_vsan_groups.py.
Fakes stand in for vCenter; TestPyVmomiShapes uses the real pyVmomi types.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp.config import Config as VcConfig                     # noqa: E402
from vcenter_mcp.vsan.precheck import GB, Settings, VsanPrecheck, wire_len   # noqa: E402

Config = Settings          # the moved tests build the pre-check's settings directly

PRECHECK = {
    "found": True, "host": "esx08.rainbow.lab", "cluster": "ks-mgmt-cl01",
    "mode": "ensureObjectAccessibility", "state": "fresh", "age_minutes": 0.0,
    "status": "green", "timestamp": "2026-10-15 05:10:00",
    "data_to_move": 120 * GB, "data_to_resync": 0, "inaccessible": 0, "noncompliant": 3,
    "messages": ["Enough capacity on the remaining hosts"], "health": "green",
    "fault_domains": [{"name": "", "hosts": [
        {"name": f"esx{n:02d}.rainbow.lab", "capacity": 4000 * GB, "usedCapacity": 1500 * GB,
         "postOperationCapacity": 4000 * GB, "postOperationUsedCapacity": 1540 * GB,
         "additionalRequiredCapacity": 0} for n in (9, 10, 11)]}],
}


class FakeVc:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.calls = result, exc, []

    async def precheck(self, name, mode):
        self.calls.append((name, mode))
        if self.exc:
            raise self.exc
        return dict(self.result, mode=mode)

    async def clusters(self):
        return {"clusters": [{"cluster": "ks-mgmt-cl01", "vsan": True, "hosts": ["esx08.rainbow.lab"]}]}


class Client:
    def __init__(self, vc=None):
        self.vc = vc or FakeVc(PRECHECK)


def svc(client=None, **cfg):
    return VsanPrecheck(Settings(vc_host="vc", vc_user="u", vc_password="p", **cfg), (client or Client()).vc)


class TestPrecheck(unittest.TestCase):
    def test_data_to_move_and_capacity_after_in_one_reply(self):
        out = asyncio.run(svc().precheck("esx08 유지보수 모드 데이터 이동량"))
        reply = out["reply"]
        self.assertIn("'esx08.rainbow.lab' 유지보수 모드(접근성 보장(Ensure accessibility))", reply)
        self.assertIn("옮길 데이터(data to move) 120.0 GB", reply)
        self.assertIn("| esx09.rainbow.lab | 1500.0 / 4000.0 | 1540.0 / 4000.0 | 0.0 |", reply)
        self.assertIn("정책 위반이 될 객체(non-compliant): 3개", reply)
        self.assertLessEqual(wire_len(out), 2800)

    def test_no_duration_is_invented(self):
        out = asyncio.run(svc().precheck("esx08 유지보수 모드 소요 시간"))
        self.assertIn("소요 시간(duration): vSAN 이 제공하지 않음", out["reply"])
        # The speed is a settings field (read once from the environment).
        out = asyncio.run(svc(assumed_resync_mbps=200).precheck("esx08 유지보수 모드 소요 시간"))
        self.assertIn("추정 약 10분(가정 속도 200 MB/s 기준, estimate)", out["reply"])

    def test_the_mode_comes_from_the_sentence_or_the_argument(self):
        vc = FakeVc(PRECHECK)
        s = svc(Client(vc=vc))
        asyncio.run(s.precheck("esx08 전체 데이터 이동으로 유지보수 모드"))
        asyncio.run(s.precheck("", name="esx08", mode="noAction"))
        asyncio.run(s.precheck("esx08 유지보수"))
        self.assertEqual([m for _, m in vc.calls], ["evacuateAllData", "noAction", "ensureObjectAccessibility"])

    def test_a_failure_is_a_failure_not_zero_gb(self):
        out = asyncio.run(svc(Client(vc=FakeVc(exc=ConnectionError("vc down")))).precheck("esx08 유지보수"))
        self.assertEqual(out["error"], "query_failed")
        self.assertNotIn("0.0 GB", out["suggested_reply"])

    def test_unknown_host_lists_the_hosts(self):
        vc = FakeVc({"found": False, "hosts": ["esx08.rainbow.lab", "esx09.rainbow.lab"]})
        out = asyncio.run(svc(Client(vc=vc)).precheck("esx99 유지보수"))
        self.assertIn("'esx99' 를 vCenter 에서 찾지 못함", out["suggested_reply"])

    def test_a_running_check_says_so_and_how_to_read_it(self):
        vc = FakeVc({"found": True, "host": "esx08.rainbow.lab", "cluster": "c", "state": "running", "task": "task-9"})
        out = asyncio.run(svc(Client(vc=vc)).precheck("esx08 유지보수"))
        self.assertIn("진행 중(running)", out["reply"])
        self.assertIn("task-9", out["reply"])

    def test_without_a_host_name_it_asks_for_one(self):
        out = asyncio.run(svc().precheck("호스트 1대를 유지보수 모드로 넣으면 데이터 이동량은?"))
        self.assertIn("이름이 필요", out["suggested_reply"])

    def test_a_stored_result_says_how_old_it_is(self):
        vc = FakeVc(dict(PRECHECK, state="reused", age_minutes=7.5))
        out = asyncio.run(svc(Client(vc=vc)).precheck("esx08 유지보수"))
        self.assertIn("7.5분 전 결과(stored result)", out["reply"])


class TestPyVmomiShapes(unittest.TestCase):
    """The spec and result readers against the real pyVmomi 8.0.3 types (no network)."""

    def setUp(self):
        from vcenter_mcp.vsan import vc
        if not vc.AVAILABLE:
            self.skipTest("pyvmomi>=8.0.3 not installed")
        self.vc = vc

    def test_the_spec_asks_enter_maintenance_mode_for_the_node_uuid(self):
        class Host:
            class configManager:
                class vsanSystem:
                    class config:
                        class clusterInfo:
                            nodeUuid = "5f-uuid"
        spec = self.vc.VsanVc._spec(Host, "evacuateAllData")
        self.assertEqual(spec.operation, "EnterMaintenanceMode")
        self.assertEqual(list(spec.entities), ["5f-uuid"])
        self.assertEqual(spec.maintenanceSpec.vsanMode.objectAction, "evacuateAllData")

    def test_the_api_version_has_the_resource_check_methods(self):
        # version3 (vsanapiutils' default) answered MethodNotFound on vCenter 9.1.1.
        from pyVmomi import VmomiSupport
        version = self.vc.VsanVc.api_version()
        needed = self.vc.vim.vsan.VsanResourceCheckSystem._methodInfo["GetResourceCheckStatus"].version
        self.assertTrue(VmomiSupport.IsChildVersion(version, needed), (version, needed))

    def test_a_result_object_becomes_plain_numbers(self):
        v = self.vc.vim.vsan
        res = v.ResourceCheckResult(status="green", dataToMove=5 * GB, inaccessibleObjects=["a", "b"],
                                    faultDomains=[v.FaultDomainResourceCheckResult(
                                        name="fd1", hosts=[v.HostResourceCheckResult(
                                            name="esx09", capacity=10, postOperationCapacity=10)])])
        got = self.vc.VsanVc._result(res)
        self.assertEqual((got["data_to_move"], got["inaccessible"]), (5 * GB, 2))
        self.assertEqual(got["fault_domains"][0]["hosts"][0]["name"], "esx09")


class TestPrecheckDecision(unittest.TestCase):
    """_precheck_blocking against a fake ResourceCheckSystem (QA 2026-10-15)."""

    def setUp(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        from vcenter_mcp.vsan import vc as vcmod
        self.NS, self.vcmod = NS, vcmod

        class Cluster:
            name = "ks-mgmt-cl01"
        self.Cluster = Cluster
        node = NS(configManager=NS(vsanSystem=NS(config=NS(clusterInfo=NS(nodeUuid="uuid-08")))))
        self.host = NS(name="esx08.rainbow.lab", _moId="host-8", parent=Cluster(),
                       configManager=node.configManager)
        patcher = mock.patch.object(vcmod, "vim", NS(ClusterComputeResource=Cluster))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.performed = []

    def run_with(self, status, allow_run=True):
        vcmod, NS = self.vcmod, self.NS
        test = self

        class Rcs:
            def GetResourceCheckStatus(self, spec, cluster):
                return status

            def PerformResourceCheck(self, spec, cluster):
                test.performed.append(spec)
                return "vsan-task"
        v = vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p"))
        v._find_host = lambda si, name: (self.host, [self.host.name])
        v._mos = lambda si: {"vsan-cluster-resource-check-system": Rcs()}
        v._spec = staticmethod(lambda host, mode: "spec")
        v._result = staticmethod(lambda r: {"data_to_move": 1})
        done = NS(info=NS(state="success"), _moId="task-1")
        from unittest import mock
        with mock.patch.object(vcmod, "vsanapiutils", NS(ConvertVsanTaskToVcTask=lambda t, s: done), create=True):
            return v._precheck_blocking(NS(_stub=None), "esx08", "ensureObjectAccessibility", 5, 15, allow_run)

    def details(self, uuid="uuid-08", action="ensureObjectAccessibility"):
        NS = self.NS
        return NS(hostUuid=uuid, host=None, task=NS(_moId="task-77"),
                  maintenanceSpec=NS(vsanMode=NS(objectAction=action)))

    def fresh(self):
        from datetime import datetime, timezone
        return self.NS(timestamp=datetime.now(timezone.utc))

    def test_resource_check_running_is_read_not_restarted(self):
        out = self.run_with(self.NS(status="resourceCheckRunning", result=None, task=self.details()))
        self.assertEqual((out["state"], out["task"]), ("running", "task-77"))
        self.assertEqual(self.performed, [])

    def test_another_hosts_running_check_is_busy(self):
        out = self.run_with(self.NS(status="resourceCheckRunning", result=None, task=self.details("uuid-09")))
        self.assertEqual(out["state"], "busy")
        self.assertEqual(self.performed, [])

    def test_a_failed_check_with_a_recent_result_is_not_reused(self):
        out = self.run_with(self.NS(status="resourceCheckFailed", result=self.fresh(), task=self.details()))
        self.assertEqual(out["state"], "fresh")
        self.assertEqual(len(self.performed), 1)

    def test_another_modes_result_is_not_reused(self):
        out = self.run_with(self.NS(status="resourceCheckCompleted", result=self.fresh(),
                                    task=self.details(action="evacuateAllData")))
        self.assertEqual(out["state"], "fresh")
        self.assertEqual(len(self.performed), 1)

    def test_the_same_recent_result_is_reused(self):
        out = self.run_with(self.NS(status="resourceCheckCompleted", result=self.fresh(), task=self.details()))
        self.assertEqual(out["state"], "reused")
        self.assertEqual(self.performed, [])

    def test_disabled_says_the_last_check_failed(self):
        out = self.run_with(self.NS(status="resourceCheckFailed", result=None, task=self.details()),
                            allow_run=False)
        self.assertEqual((out["state"], out["last_failed"]), ("disabled", True))

    def test_not_supported_is_a_failure(self):
        out = self.run_with(self.NS(status="resourceCheckNotSupported", result=None, task=None))
        self.assertEqual(out["state"], "failed")


class TestVcPinned(unittest.TestCase):
    """Pins vc.py's reading, polling and probe output before the structure
    changes of the 2026-10-15 refactor (they must not change any of it)."""

    def setUp(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        from vcenter_mcp.vsan import vc as vcmod
        self.NS, self.vcmod, self.mock = NS, vcmod, mock

        class Cluster:
            name = "ks-mgmt-cl01"
        self.Cluster = Cluster
        self.cluster = Cluster()
        self.host = NS(name="esx08.rainbow.lab", _moId="host-8", parent=self.cluster,
                       configManager=NS(vsanSystem=NS(config=NS(clusterInfo=NS(nodeUuid="uuid-08")))))
        patcher = mock.patch.object(vcmod, "vim", NS(ClusterComputeResource=Cluster, HostSystem=object))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = []

    def vsan(self, statuses, task_states=("success",), task_error=None):
        """A VsanVc whose vCenter answers GetResourceCheckStatus with `statuses`
        in turn and whose task reports `task_states` in turn (last one repeats)."""
        NS, test = self.NS, self
        statuses = list(statuses)

        class Rcs:
            def GetResourceCheckStatus(self, spec, cluster):
                test.calls.append(("GetResourceCheckStatus", spec, cluster.name))
                return statuses.pop(0) if len(statuses) > 1 else statuses[0]

            def PerformResourceCheck(self, spec, cluster):
                test.calls.append(("PerformResourceCheck", spec, cluster.name))
                return "vsan-task"
        states = list(task_states)

        class Info:
            error = task_error

            @property
            def state(self):
                return states.pop(0) if len(states) > 1 else states[0]
        self.task = NS(info=Info(), _moId="task-5")
        v = self.vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p"))
        self.si = NS(_stub="stub")
        v._find_host = lambda si, name: (self.host, [self.host.name])
        v._mos = lambda si: {"vsan-cluster-resource-check-system": Rcs()}
        v._spec = staticmethod(lambda host, mode: f"spec:{mode}")
        v._result = staticmethod(lambda r: {"data_to_move": getattr(r, "dataToMove", None)})
        return v

    def precheck(self, v, wait=5, reuse=15, allow_run=True):
        clock = iter(range(0, 10_000))
        fake_time = self.NS(monotonic=lambda: next(clock), sleep=lambda s: None)
        utils = self.NS(ConvertVsanTaskToVcTask=lambda t, stub: self.task if (t, stub) == ("vsan-task", "stub") else None)
        with self.mock.patch.object(self.vcmod, "time", fake_time), \
                self.mock.patch.object(self.vcmod, "vsanapiutils", utils, create=True):
            return v._precheck_blocking(self.si, "esx08", "ensureObjectAccessibility", wait, reuse, allow_run)

    def status(self, kind, result=None, details=None):
        return self.NS(status=kind, result=result, task=details)

    def test_same_check_reads_the_host_moid_when_there_is_no_uuid(self):
        NS, same = self.NS, self.vcmod.VsanVc._same_check
        spec = NS(maintenanceSpec=NS(vsanMode=NS(objectAction="ensureObjectAccessibility")))
        mine = NS(hostUuid=None, host=NS(_moId="host-8"), **vars(spec))
        other = NS(hostUuid=None, host=NS(_moId="host-9"), **vars(spec))
        self.assertIs(same(NS(task=mine), self.host, "ensureObjectAccessibility"), True)
        self.assertIs(same(NS(task=other), self.host, "ensureObjectAccessibility"), False)
        self.assertIs(same(NS(task=mine), self.host, "evacuateAllData"), False)
        self.assertIsNone(same(NS(task=None), self.host, "noAction"))
        self.assertIsNone(same(NS(task=NS(hostUuid=None, host=None, maintenanceSpec=None)), self.host, "noAction"))
        self.assertIs(same(NS(task=NS(hostUuid="", host=None, maintenanceSpec=spec.maintenanceSpec)),
                           self.host, "ensureObjectAccessibility"), True)

    def test_a_running_check_of_another_host_by_moid_is_busy_with_its_name(self):
        NS = self.NS
        details = NS(hostUuid=None, host=NS(_moId="host-9", name="esx09.rainbow.lab"), task=NS(_moId="task-9"),
                     maintenanceSpec=NS(vsanMode=NS(objectAction="evacuateAllData")))
        out = self.precheck(self.vsan([self.status("resourceCheckRunning", details=details)]))
        self.assertEqual(out, {"found": True, "host": "esx08.rainbow.lab", "cluster": "ks-mgmt-cl01",
                               "mode": "ensureObjectAccessibility", "state": "busy",
                               "other": "esx09.rainbow.lab (evacuateAllData)"})
        self.assertEqual([c[0] for c in self.calls], ["GetResourceCheckStatus"])

    def test_a_finished_check_reads_the_status_again_once(self):
        before = self.status("resourceCheckNoRecentValue")
        after = self.status("resourceCheckCompleted", result=self.NS(dataToMove=7, timestamp=None))
        out = self.precheck(self.vsan([before, after], task_states=("running", "running", "success")))
        self.assertEqual(out, {"found": True, "host": "esx08.rainbow.lab", "cluster": "ks-mgmt-cl01",
                               "mode": "ensureObjectAccessibility", "state": "fresh", "age_minutes": 0.0,
                               "data_to_move": 7})
        self.assertEqual(self.calls, [
            ("GetResourceCheckStatus", "spec:ensureObjectAccessibility", "ks-mgmt-cl01"),
            ("PerformResourceCheck", "spec:ensureObjectAccessibility", "ks-mgmt-cl01"),
            ("GetResourceCheckStatus", "spec:ensureObjectAccessibility", "ks-mgmt-cl01")])

    def test_a_task_error_is_a_failure_with_its_message(self):
        out = self.precheck(self.vsan([self.status("resourceCheckNoRecentValue")],
                                      task_states=("running", "error"), task_error=self.NS(msg="disk group offline")))
        self.assertEqual((out["state"], out["error"]), ("failed", "disk group offline"))
        self.assertEqual([c[0] for c in self.calls], ["GetResourceCheckStatus", "PerformResourceCheck"])

    def test_a_task_error_without_msg_shows_the_error(self):
        out = self.precheck(self.vsan([self.status("resourceCheckNoRecentValue")],
                                      task_states=("error",), task_error="Fault()"))
        self.assertEqual((out["state"], out["error"]), ("failed", "Fault()"))

    def test_past_the_wait_it_is_running_with_the_vc_task(self):
        out = self.precheck(self.vsan([self.status("resourceCheckNoRecentValue")], task_states=("running",)),
                            wait=5)
        self.assertEqual((out["state"], out["task"]), ("running", "task-5"))
        self.assertEqual([c[0] for c in self.calls], ["GetResourceCheckStatus", "PerformResourceCheck"])

    def test_a_finished_check_without_a_result_is_a_failure(self):
        out = self.precheck(self.vsan([self.status("resourceCheckNoRecentValue")]))
        self.assertEqual((out["state"], out["error"]), ("failed", "the check finished without a result"))

    def test_no_host_and_no_cluster(self):
        v = self.vsan([self.status("resourceCheckNoRecentValue")])
        v._find_host = lambda si, name: (None, ["a", "b"])
        self.assertEqual(self.precheck(v), {"found": False, "hosts": ["a", "b"]})
        v._find_host = lambda si, name: (self.NS(name="esx09", parent=object()), ["esx09"])
        self.assertEqual(self.precheck(v), {"found": True, "host": "esx09", "error": "host is not in a cluster"})
        self.assertEqual(self.calls, [])

    def test_a_stale_result_when_running_is_off(self):
        from datetime import datetime, timedelta, timezone
        old = self.NS(dataToMove=3, timestamp=datetime.now(timezone.utc) - timedelta(minutes=30))
        out = self.precheck(self.vsan([self.status("resourceCheckCompleted", result=old)]), allow_run=False)
        self.assertEqual((out["state"], round(out["age_minutes"])), ("stale", 30))
        out = self.precheck(self.vsan([self.status("resourceCheckCompleted", result=self.NS(dataToMove=3))]),
                            allow_run=False)
        self.assertEqual((out["state"], out["age_minutes"]), ("stale", None))

    def test_the_decision_needs_no_vcenter(self):
        from datetime import datetime, timezone
        NS = self.NS
        v = self.vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p"))
        v._result = staticmethod(lambda r: {"data_to_move": r.dataToMove})
        mine = NS(hostUuid="uuid-08", host=None, task=NS(_moId="task-77"),
                  maintenanceSpec=NS(vsanMode=NS(objectAction="noAction")))
        now = NS(dataToMove=4, timestamp=datetime.now(timezone.utc))
        decide = v._decide
        self.assertIsNone(decide(self.status("resourceCheckNoRecentValue"), self.host, "noAction", 15, True))
        self.assertEqual(decide(self.status("resourceCheckCompleted", now, mine), self.host, "noAction", 15, True),
                         {"state": "reused", "age_minutes": 0.0, "data_to_move": 4})
        self.assertIsNone(decide(self.status("resourceCheckCompleted", now, mine), self.host, "evacuateAllData",
                                 15, True))
        self.assertEqual(decide(self.status("resourceCheckRunning", None, mine), self.host, "noAction", 15, True),
                         {"state": "running", "task": "task-77"})
        self.assertEqual(decide(self.status("resourceCheckCancelled"), self.host, "noAction", 15, False),
                         {"state": "disabled", "last_failed": True})

    def fake_inventory(self, v):
        NS = self.NS
        h8 = NS(name="esx08.rainbow.lab",
                configManager=NS(vsanSystem=NS(config=NS(clusterInfo=NS(nodeUuid="uuid-08")))))
        h9 = NS(name="esx09.rainbow.lab", configManager=None)
        on = NS(name="cl-vsan", host=[h9, h8], configurationEx=NS(vsanConfigInfo=NS(enabled=True)))
        off = NS(name="cl-plain", host=[], configurationEx=NS(vsanConfigInfo=None))
        v._all = lambda si, kind: [on, off]
        return on, off

    def test_the_cluster_list(self):
        v = self.vsan([None])
        self.fake_inventory(v)
        self.assertEqual(v._host_list_blocking(self.si), {"clusters": [
            {"cluster": "cl-vsan", "vsan": True, "hosts": ["esx08.rainbow.lab", "esx09.rainbow.lab"]},
            {"cluster": "cl-plain", "vsan": False, "hosts": []}]})

    def test_the_probe_output(self):
        NS = self.NS
        v = self.vsan([None])
        self.fake_inventory(v)
        v.api_version = lambda: "vsan.version.test"
        self.si.content = NS(about=NS(fullName="VMware vCenter Server 9.1.1"))
        details = NS(host=NS(name="esx08.rainbow.lab"), hostUuid="uuid-08",
                     maintenanceSpec=NS(vsanMode=NS(objectAction="noAction")))
        res = NS(timestamp="2026-10-15 05:10:00", dataToMove=9,
                 faultDomains=[NS(hosts=[NS(name="esx08"), NS(name="esx09")])])

        class Rcs:
            def GetResourceCheckStatus(self, spec, cluster):
                return NS(status="resourceCheckCompleted", result=res, task=details)
        v._mos = lambda si: {"vsan-cluster-resource-check-system": Rcs()}
        out = v._probe_blocking(self.si)
        self.assertEqual(out["vcenter"], "VMware vCenter Server 9.1.1")
        self.assertEqual(out["api_version"], "vsan.version.test")
        self.assertEqual(out["clusters"][1], {"cluster": "cl-plain", "vsan": False, "hosts": []})
        row = out["clusters"][0]
        self.assertEqual(row["node_uuids"], {"esx09.rainbow.lab": "? (AttributeError)",
                                             "esx08.rainbow.lab": "uuid-08"})
        self.assertEqual(row["last_check"], {"status": "resourceCheckCompleted", "timestamp": "2026-10-15 05:10:00",
                                             "data_to_move": 9, "host": "esx08.rainbow.lab", "hostUuid": "uuid-08",
                                             "objectAction": "noAction", "entities": ["esx08", "esx09"]})

        class Broken:
            def GetResourceCheckStatus(self, spec, cluster):
                exc = RuntimeError("dump")
                exc.method, exc.msg = "GetResourceCheckStatus", "not found"
                raise exc
        v._mos = lambda si: {"vsan-cluster-resource-check-system": Broken()}
        self.assertEqual(v._probe_blocking(self.si)["clusters"][0]["last_check"],
                         {"error": "RuntimeError (GetResourceCheckStatus): not found"})


class TestVcSession(unittest.TestCase):
    def test_each_call_runs_on_the_session_it_opened(self):
        from types import SimpleNamespace as NS
        from vcenter_mcp.vsan import vc as vcmod
        v = vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p", precheck_wait=7,
                                precheck_reuse_minutes=3, allow_precheck=False))
        si = NS(name="session-1")

        async def session():
            return si
        v._session = session
        v._host_list_blocking = lambda s: ("clusters", s)
        v._precheck_blocking = lambda *a: ("precheck",) + a
        v._probe_blocking = lambda s: ("probe", s)
        self.assertEqual(asyncio.run(v.clusters()), ("clusters", si))
        self.assertEqual(asyncio.run(v.precheck("esx08", "noAction")),
                         ("precheck", si, "esx08", "noAction", 7, 3, False))
        self.assertEqual(asyncio.run(v.probe()), ("probe", si))


class TestProbeEnvFile(unittest.TestCase):
    def test_the_probe_reads_the_env_file_like_the_service(self):
        import tempfile
        from unittest import mock
        from vcenter_mcp.vsan import probe
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "brcm-mcp.env")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# comment=1\n\nVSAN_T_PW=\"it's \\$x\"\nVSAN_T_SET=from-file\n"
                         "  VSAN_T_SPACED = plain  \nnot a pair\n"
                         # systemd reads ";" lines as comments too (the probe's own copy did not)
                         "; VSAN_T_SEMI=1\n;VSAN_T_SEMI2=2\n")
            with mock.patch.dict(os.environ, {"VSAN_T_SET": "already"}):
                with mock.patch.object(probe, "_run", lambda: asyncio.sleep(0, result=0)):
                    self.assertEqual(probe.main(["--env-file", path]), 0)
                got = {k: os.environ.get(k) for k in ("VSAN_T_PW", "VSAN_T_SET", "VSAN_T_SPACED", "# comment",
                                                     "; VSAN_T_SEMI", ";VSAN_T_SEMI2")}
        self.assertEqual(got, {"VSAN_T_PW": "it's $x", "VSAN_T_SET": "already", "VSAN_T_SPACED": "plain",
                               "# comment": None, "; VSAN_T_SEMI": None, ";VSAN_T_SEMI2": None})


class TestReviewFixes(unittest.TestCase):
    """Full review 2026-10-15: each test failed before its fix."""

    def test_a_bad_speed_setting_is_no_estimate_not_a_crash(self):
        old = os.environ.get("VSAN_ASSUMED_RESYNC_MBPS")
        os.environ["VSAN_ASSUMED_RESYNC_MBPS"] = "200MB"
        try:
            cfg = Settings.from_vcenter(VcConfig.from_env())
        finally:
            if old is None:
                del os.environ["VSAN_ASSUMED_RESYNC_MBPS"]
            else:
                os.environ["VSAN_ASSUMED_RESYNC_MBPS"] = old
        self.assertEqual(cfg.assumed_resync_mbps, 0.0)

    def test_the_host_is_the_one_named(self):
        from types import SimpleNamespace as NS
        from vcenter_mcp.vsan.vc import VsanVc
        hosts = [NS(name=n) for n in ("10.0.0.1", "10.0.0.2", "esx01.a.lab", "esx01.b.lab",
                                      "esx08.rainbow.lab", "esx10.rainbow.lab")]
        pick = lambda n: getattr(VsanVc._match_host(hosts, n), "name", None)  # noqa: E731
        self.assertEqual(pick("10.0.0.2"), "10.0.0.2")
        self.assertEqual(pick("esx01.b.lab"), "esx01.b.lab")
        self.assertIsNone(pick("esx01"))                 # two domains: list the hosts instead
        self.assertEqual(pick("esx08"), "esx08.rainbow.lab")
        self.assertIsNone(pick("esx1"))
        self.assertIsNone(pick("10"))

    def test_the_host_token_skips_the_cluster_and_the_model(self):
        from vcenter_mcp.vsan.precheck import _host_token
        self.assertEqual(_host_token("ks-mgmt-cl01 에서 esx08 유지보수 모드 데이터 이동량"), "esx08")
        self.assertEqual(_host_token("R760 서버 esx08 유지보수"), "esx08")
        self.assertEqual(_host_token("10.1.1.8 유지보수 데이터 이동량"), "10.1.1.8")
        self.assertEqual(_host_token("node7 유지보수"), "node7")

    def test_an_unknown_age_is_not_zero_minutes(self):
        vc = FakeVc(dict(PRECHECK, state="stale", age_minutes=None))
        out = asyncio.run(svc(Client(vc=vc)).precheck("esx08 유지보수"))
        self.assertIn("시각을 알 수 없는 저장된 결과", out["reply"])
        self.assertNotIn("0분 전", out["reply"])

    def test_long_messages_are_cut_to_the_cap(self):
        hosts = [{"name": f"esx{n:02d}.rainbow.lab", "capacity": GB, "usedCapacity": GB,
                  "postOperationCapacity": GB, "postOperationUsedCapacity": GB,
                  "additionalRequiredCapacity": 0} for n in range(32)]
        got = dict(PRECHECK, fault_domains=[{"name": "", "hosts": hosts}], messages=["x" * 440] * 5)
        out = asyncio.run(svc(Client(vc=FakeVc(got))).precheck("esx08 유지보수"))
        self.assertLessEqual(wire_len(out), 2800)
        self.assertIn("일부 생략(cut)", out["reply"])
        self.assertIn("옮길 데이터(data to move)", out["reply"])

    def test_busy_reply_names_the_other_check(self):
        vc = FakeVc({"found": True, "host": "esx08.rainbow.lab", "cluster": "c", "state": "busy",
                     "other": "uuid-09 (evacuateAllData)"})
        out = asyncio.run(svc(Client(vc=vc)).precheck("esx08 유지보수"))
        text = out.get("reply", "") + out.get("suggested_reply", "")
        self.assertIn("다른 점검 진행 중", text)
        self.assertIn("uuid-09 (evacuateAllData)", text)


class TestQaRecheck(unittest.TestCase):
    def test_an_ip_is_the_host_and_an_fqdn_finds_a_short_registration(self):
        from types import SimpleNamespace as NS
        from vcenter_mcp.vsan.precheck import _host_token
        from vcenter_mcp.vsan.vc import VsanVc
        self.assertEqual(_host_token("ks-vcf01 의 10.0.0.5 호스트 유지보수 데이터 이동량"), "10.0.0.5")
        self.assertEqual(VsanVc._match_host([NS(name="esx01")], "esx01.rainbow.lab").name, "esx01")

    def test_the_speed_setting_is_read_from_the_environment(self):
        old = os.environ.get("VSAN_ASSUMED_RESYNC_MBPS")
        os.environ["VSAN_ASSUMED_RESYNC_MBPS"] = "200"
        try:
            self.assertEqual(Settings.from_vcenter(VcConfig.from_env()).assumed_resync_mbps, 200.0)
        finally:
            if old is None:
                del os.environ["VSAN_ASSUMED_RESYNC_MBPS"]
            else:
                os.environ["VSAN_ASSUMED_RESYNC_MBPS"] = old


class TestApproved(unittest.TestCase):
    """B-grade items approved 2026-10-15."""

    def test_used_names_the_calls_that_made_the_answer(self):
        fresh = asyncio.run(svc().precheck("esx08 유지보수"))["used"]["vcenter"]
        reused = asyncio.run(svc(Client(vc=FakeVc(dict(PRECHECK, state="reused", age_minutes=3))))
                             .precheck("esx08 유지보수"))["used"]["vcenter"]
        self.assertIn("PerformResourceCheck", fresh)
        self.assertEqual(reused, "VsanResourceCheckSystem.GetResourceCheckStatus")

    def test_vcenter_connect_has_the_timeout(self):
        from unittest import mock
        from vcenter_mcp.vsan import vc as vcmod
        if not vcmod.AVAILABLE:
            self.skipTest("pyvmomi not installed")
        seen = {}
        with mock.patch.object(vcmod, "SmartConnect", lambda **kw: seen.update(kw)):
            vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p", timeout=30))._connect_blocking()
        self.assertEqual(seen["httpConnectionTimeout"], 30)

    def test_the_vsan_stub_has_the_timeout_too(self):
        import ssl
        from vcenter_mcp.vsan import vc as vcmod
        if not vcmod.AVAILABLE:
            self.skipTest("pyvmomi not installed")
        from types import SimpleNamespace as NS
        from pyVmomi import SoapStubAdapter
        stub = SoapStubAdapter(host="vc.example", port=443, version="vim.version.version11",
                               sslContext=ssl._create_unverified_context())
        stub.cookie = "x"
        v = vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p", vc_verify_ssl=False, timeout=30))
        rcs = v._mos(NS(_stub=stub))["vsan-cluster-resource-check-system"]
        self.assertEqual(rcs._stub.schemeArgs["timeout"], 30)

    def test_the_whole_pre_check_has_a_limit(self):
        import time as _time
        from vcenter_mcp.vsan import vc as vcmod
        v = vcmod.VsanVc(Config(vc_host="vc", vc_user="u", vc_password="p", timeout=0.1, precheck_wait=0))

        async def session():
            return object()
        v._session = session
        v._precheck_blocking = lambda *a: _time.sleep(1)
        with self.assertRaises(vcmod.VsanError):
            asyncio.run(v.precheck("esx08", "ensureObjectAccessibility"))




class FakePrecheck:
    def __init__(self):
        self.calls = []

    async def precheck(self, request, name=""):
        self.calls.append((request, name))
        return {"status": "ok", "ok": True, "reply": "pre-check reply", "used": {"source": "vsan pre-check"}}


class TestVcenterQueryHook(unittest.TestCase):
    """vcenter_query answers the pre-check with one call and leaves the rest
    of its sentences alone (the move from vsan-mcp, 2026-10-15)."""

    def setUp(self):
        import shutil
        import tempfile
        import demo_dryrun
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = VcConfig(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                       enable_vim=True, lean_tools=True, turn_memory="global", handoff_dir=self.dir)
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.svc.vsan = self.fake = FakePrecheck()

    def ask(self, sentence, **kw):
        return asyncio.run(self.svc.query(request=sentence, **kw))

    def test_the_pre_check_is_answered_in_one_call(self):
        for q in ("esx08 유지보수 모드로 넣으면 데이터 이동량은?",
                  "esx08 전체 데이터 이동(evacuate all data)으로 유지보수 들어가도 남는 용량 충분해?",
                  "esx08 vSAN 데이터 이동량 알려줘", "esx08 data migration pre-check 돌려줘",
                  "esx08 resync 포함 데이터 이동량 사전 점검", "esx08 데이터 이동량 재동기화 포함해서 사전 점검",
                  "esx08 유지보수 모드 evacuate 옵션 데이터 이동량"):
            with self.subTest(q=q):
                self.fake.calls.clear()
                out = self.ask(q)
                self.assertEqual(out["reply"], "pre-check reply")
                self.assertEqual([r for r, _ in self.fake.calls], [q])

    def test_the_host_argument_reaches_the_pre_check(self):
        self.ask("유지보수 모드 데이터 이동량", name="esx08.rainbow.lab")
        self.assertEqual(self.fake.calls, [("유지보수 모드 데이터 이동량", "esx08.rainbow.lab")])

    def test_other_vcenter_sentences_do_not_run_it(self):
        for q in ("VM 목록 보여줘", "esx08 유지보수 모드 들어가면 VM 어디로 옮겨져?",
                  "유지보수 모드인 호스트 목록", "vCenter 백업 사전 점검", "esx08 업그레이드 사전 점검",
                  "vSAN 재동기화 데이터 이동량", "esx08 데이터 이동 실패했어",
                  "esx08 유지보수 모드 resync 끝났어?",
                  # QA V1: every vCenter question passes here, not only vSAN ones.
                  "esx08 데이터 이동량 알려줘", "esx08 호스트 이미지 사전 점검",
                  "esx08 호스트 compliance pre-check", "esx08 호스트 사전 점검 결과",
                  "datastore pre-check 결과 보여줘", "데이터스토어 사전 점검", "esx08 VM evacuate 해줘",
                  "esx08 에서 VM 전부 evacuate 하면 어디로 가?", "ds01 에서 ds02 로 데이터 이동량",
                  "데이터스토어 간 데이터 이동량", "esx08 의 VM 데이터 이동량 지난주", "VM 데이터 이동 기록",
                  "HCX data migration esx08", "esx08 vmnic 데이터 이동량",
                  "esx08 유지보수 모드 데이터 이동량 지난주", "esx08 유지보수 모드 이미지 사전 점검",
                  # Refactor review [1]: sentences vCenter answered before the move.
                  "VM 데이터 다른 데이터스토어로 옮기려면?", "데이터스토어 데이터 이동 얼마나 걸려?",
                  "ESXi 호스트 사전 점검 체크리스트", "vSphere HA 호스트 사전 점검", "콘텐츠 라이브러리 데이터 이동",
                  "esx08 펌웨어 업데이트 사전 점검", "esx08 디스크 교체 전 사전 점검",
                  # vsan_query-era sentences: now explicit vSAN words are needed, and state stays out.
                  "esx08 evacuate 하면 옮길 데이터", "esx08 점검 모드 들어가면 이동량",
                  "vSAN 클러스터 데이터 이동 얼마나 되고 있어?", "vSAN 데이터 이동 중인 객체 수",
                  "vSAN 재동기화 남은 데이터 이동량 상태"):
            with self.subTest(q=q):
                self.fake.calls.clear()
                self.ask(q)
                self.assertEqual(self.fake.calls, [])

    def test_the_rest_after_a_pre_check_is_not_the_list_before_it(self):
        # QA V3: "VM 목록" -> pre-check -> "나머지 보여줘" continued the VM list.
        self.ask("VM 목록 보여줘")
        self.ask("esx08 유지보수 모드로 넣으면 데이터 이동량은?")
        rest = self.ask("나머지 보여줘")
        self.assertIn("한 번에 끝납니다(no paging)", rest.get("reply", ""))
        self.ask("VM 목록 보여줘")
        self.assertNotIn("reply", self.ask("나머지 보여줘"))

    def test_a_structured_query_is_not_a_pre_check(self):
        self.ask("esx08 유지보수 모드 데이터 이동량", query={"names": ["esx08"]})
        self.assertEqual(self.fake.calls, [])


if __name__ == "__main__":
    unittest.main()
