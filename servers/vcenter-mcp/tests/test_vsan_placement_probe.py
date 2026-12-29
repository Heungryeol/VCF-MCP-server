"""brcm-setup vsan-placement: the component tree of a VM's vSAN objects is printed as the API gives it (no leg is named
by the probe), the VM list without --vm, a VM that is not there, and a method the vCenter does not know.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vsan_placement_probe
"""
from __future__ import annotations

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.vsan import placement_probe as pp        # noqa: E402

NS = types.SimpleNamespace


class FakeCluster:
    pass


class FakeVm:
    pass


def comp(type_, children=(), host=None, state="ACTIVE", cache=None, cap=None):
    info = NS(hostName=host, componentState=state, faultDomainName="fd-1", faultDomainUuid="u",
              # vim.vsan.DiskInfo has diskName / diskUuid / isSsd (pyVmomi 9.1.1) -- not name (admin QA #884 P2).
              cacheDiskInfo=NS(diskName=cache, diskUuid="u-c", isSsd=True) if cache else None,
              capacityDiskInfo=NS(diskName=cap, diskUuid="u-p", isSsd=True) if cap else None) if host else None
    return NS(type=type_, children=list(children), basicInfo=info)


def fake_world(placements):
    cluster = NS(name="ks-mgmt-cl01", configurationEx=NS(vsanConfigInfo=NS(enabled=True)))
    vm = NS(name="app-01", runtime=NS(host=NS(parent=cluster)))
    cluster.host = [NS(vm=[vm, NS(name="db-01")])]
    objsys = mock.Mock()
    objsys.QueryPhysicalPlacements.return_value = placements
    vc = mock.Mock()
    vc._all.side_effect = lambda si, kind: [cluster] if kind is FakeCluster else [vm, NS(name="db-01")]
    vc._mos.return_value = {"vsan-cluster-object-system": objsys}
    spec = mock.Mock()
    fake_vim = NS(ClusterComputeResource=FakeCluster, VirtualMachine=FakeVm,
                  cluster=NS(VsanQueryPhysicalPlacementSpecs=spec))
    return vc, objsys, fake_vim


class TestPlacementProbe(unittest.TestCase):

    def test_the_tree_is_printed_with_the_apis_own_type_names_and_hosts(self):
        tree = comp("RAID_1", [comp("Performance", [comp("Component", host="esx09.rainbow.lab", cache="nvme0")]),
                               comp("Capacity", [comp("Component", host="esx10.rainbow.lab", cap="nvme1")])])
        detail = NS(name="app-01.vmdk", type="vdisk", uuid="o-1", spbmProfileName="ESA RAID-5", healthState="healthy",
                    components=[tree])
        vc, objsys, fake_vim = fake_world([NS(details=[detail])])
        with mock.patch.object(pp, "vim", fake_vim):
            lines = pp._blocking(vc, None, "app-01", raw=False)
        text = "\n".join(lines)
        self.assertIn("VM app-01 on cluster ks-mgmt-cl01", text)
        self.assertIn("object app-01.vmdk · type vdisk · uuid o-1 · policy ESA RAID-5 · health healthy", text)
        self.assertIn("[Performance]", text)
        self.assertIn("[Capacity]", text)
        self.assertIn("host esx09.rainbow.lab · state ACTIVE · fault domain fd-1 · cache disk nvme0", text)
        self.assertIn("host esx10.rainbow.lab · state ACTIVE · fault domain fd-1 · capacity disk nvme1", text)
        # The children are indented under their node.
        self.assertTrue(any(l.startswith("        [Performance]") for l in lines), lines)
        self.assertNotIn("raw:", text)

    def test_raw_adds_the_reply_and_says_how_much(self):
        vc, _, fake_vim = fake_world([NS(details=[])])
        with mock.patch.object(pp, "vim", fake_vim):
            lines = pp._blocking(vc, None, "app-01", raw=True)
        i = next(i for i, l in enumerate(lines) if l.startswith("raw ("))
        self.assertIn(" of ", lines[i])
        self.assertIn("namespace(details=[])", lines[i + 1])        # the body itself, not only its header (P3-a)

    def test_a_disk_without_a_name_falls_back_to_its_uuid(self):
        out = []
        pp._tree(NS(type="Component", children=[], basicInfo=NS(hostName="h", componentState="ACTIVE", faultDomainName="fd",
                                                                cacheDiskInfo=NS(diskName=None, diskUuid="52-aa"),
                                                                capacityDiskInfo=None)), 0, out)
        self.assertIn("cache disk 52-aa", out[0])
        out = []
        pp._tree(NS(type="Component", children=[], basicInfo=NS(hostName=None, componentState=None, faultDomainName=None,
                                                                faultDomainUuid=None, cacheDiskInfo=None, capacityDiskInfo=None)), 0, out)
        self.assertNotIn("None", out[0])

    def test_without_a_vm_name_the_vms_of_each_vsan_cluster_are_listed(self):
        vc, objsys, fake_vim = fake_world([])
        with mock.patch.object(pp, "vim", fake_vim):
            lines = pp._blocking(vc, None, "", raw=False)
        self.assertEqual(lines[0], "cluster ks-mgmt-cl01: 2 VMs")
        self.assertIn("      app-01", lines)
        objsys.QueryPhysicalPlacements.assert_not_called()

    def test_a_vm_that_is_not_there_is_a_failure(self):
        vc, _, fake_vim = fake_world([])
        with mock.patch.object(pp, "vim", fake_vim):
            with self.assertRaisesRegex(LookupError, "no VM named 'nope'"):
                pp._blocking(vc, None, "nope", raw=False)

    def test_a_refused_call_is_a_failure_with_its_reason_and_tried_once(self):
        # pyVmomi binds QueryPhysicalPlacements and VsanQueryPhysicalPlacements to one call: no second try (P3-1).
        vc, objsys, fake_vim = fake_world([])
        objsys.QueryPhysicalPlacements.side_effect = AttributeError("no such method")
        with mock.patch.object(pp, "vim", fake_vim):
            with self.assertRaisesRegex(RuntimeError, "(?s)VM app-01 on cluster ks-mgmt-cl01.*QueryPhysicalPlacements: AttributeError"):
                pp._blocking(vc, None, "app-01", raw=False)
        objsys.VsanQueryPhysicalPlacements.assert_not_called()


class TestRun(unittest.TestCase):
    """_run: the exit code says whether the probe got an answer, and the session is closed either way (P3-2, P3-4)."""

    def run_with(self, blocking):
        import asyncio
        vc = mock.Mock()
        vc._session = mock.AsyncMock(return_value="si")
        vc.close = mock.AsyncMock()
        settings = NS(vc_host="vc.example", timeout=30)
        with mock.patch.object(pp, "VsanVc", return_value=vc), \
                mock.patch.object(pp, "Settings", NS(from_vcenter=lambda c: settings)), \
                mock.patch.object(pp, "Config", NS(from_env=lambda: None)), \
                mock.patch.object(pp, "_blocking", blocking), \
                mock.patch("builtins.print"):
            code = asyncio.run(pp._run("app-01", False))
        return code, vc

    def test_success_is_zero_and_closes(self):
        code, vc = self.run_with(lambda *a: ["ok"])
        self.assertEqual(code, 0)
        vc.close.assert_awaited_once()

    def test_failure_is_one_and_still_closes(self):
        def boom(*a):
            raise LookupError("no VM named 'x'")
        code, vc = self.run_with(boom)
        self.assertEqual(code, 1)
        vc.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
