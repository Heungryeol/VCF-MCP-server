"""A name that exists nowhere (BACKLOG #97, 2026-10-19).

On 159 the lab had no bvx-testvm01: "bvx-testvm01 정보 전부 알려줘" came
back as the Supervisor cluster size table, the next "디스크 목록 보여줘"
as the appliance's local accounts, and "bvx-testvm01 스냅샷 있어?" as
"스냅샷이 없습니다" -- a confident answer about a VM that is not there.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp.tools import slim_result                       # noqa: E402


def ask(svc, q, **kw):
    return slim_result(asyncio.run(svc.query(request=q, limit=15, **kw)))


class TestMissingVm(unittest.TestCase):
    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_details_of_a_missing_vm_are_not_some_other_list(self):
        out = ask(self.svc, "no-such-vm01 정보 전부 알려줘")
        self.assertIn(out.get("error"), ("not_found", "no_match"), out)
        self.assertNotIn("data", out)

    def test_a_sub_resource_with_nothing_remembered_asks_for_the_vm(self):
        ask(self.svc, "no-such-vm01 정보 전부 알려줘")
        out = ask(self.svc, "디스크 목록 보여줘")
        self.assertEqual(out.get("error"), "needs_identifiers", out)
        self.assertIn("이름을 함께", out["suggested_reply"])

    def test_snapshots_of_a_missing_vm_is_not_found(self):
        out = ask(self.svc, "no-such-vm01 스냅샷 있어?")
        self.assertEqual(out.get("error"), "not_found", out)
        # ...while a VM that exists and has none still gets its answer.
        out = ask(self.svc, "bvx-testvm01 스냅샷 있어?")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("스냅샷이 없습니다", out["headline"])


if __name__ == "__main__":
    unittest.main()


class TestNamedVmSubresource(unittest.TestCase):
    """"bvx-mcp 디스크 목록 보여줘" answered "VM 1대를 표시합니다" with a
    one-cell table reading 2000 -- the /hardware/disk list is ids only
    (2026-10-19). The disks come off the VM detail now."""

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_disk_list_shows_label_size_and_datastore(self):
        out = ask(self.svc, "bvx-testvm01 디스크 목록 보여줘")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("디스크 1개", out["headline"])
        # With the SDK the list also carries provisioning and mode: a disk
        # list without them is how "Thin" got made up on 159 (QA2 on #42).
        self.assertEqual(sorted(out["data"][0]),
                         ["capacity_GB", "datastore", "label", "mode", "provisioning"])
        self.assertEqual(out["data"][0]["provisioning"], "thin")

    def test_a_named_vm_is_not_swept_with_the_fleet(self):
        out = ask(self.svc, "bvx-testvm01 네트워크 어댑터 보여줘")
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(out["headline"].startswith("bvx-testvm01"), out["headline"])


class TestWithTheRealCatalogue(unittest.TestCase):
    """The two #97 cases that stayed broken on 159 (4f23ef1) with green tests:
    the demo SPEC has no namespace-management endpoint, and the demo REST
    ignores `names` on hosts and datastores. Both are put back here."""

    EXTRA = {
        "/api/vcenter/namespace-management/cluster-size-info":
            "Get information about the default values associated with various sizes.",
        "/api/appliance/local-accounts": "Get a list of the local user accounts.",
    }

    def setUp(self):
        import copy
        self._paths = dict(demo_dryrun.SPEC["paths"])
        self._vms = list(demo_dryrun.VMS)
        self._send = demo_dryrun.Rest.send
        for path, summary in self.EXTRA.items():
            demo_dryrun.SPEC["paths"][path] = {"get": {
                "operationId": "list", "summary": summary, "description": summary,
                "parameters": [], "responses": {"200": {"description": "ok"}}}}
        # A VM named like a word, no digit: the lab's bvx-mcp.
        vm = copy.deepcopy(next(v for v in demo_dryrun.VMS if v["name"] == "bvx-testvm01"))
        vm.update(name="bvx-mcp", moid="vm-777")
        demo_dryrun.VMS.append(vm)
        send = self._send

        async def filtered(rest, prepared):
            status, body, headers = await send(rest, prepared)
            names = (getattr(prepared, "query", None) or {}).get("names")
            names = [names] if isinstance(names, str) else names
            if names and isinstance(body, list) and body and isinstance(body[0], dict) and "name" in body[0]:
                body = [r for r in body if r.get("name") in names]
            return status, body, headers
        demo_dryrun.Rest.send = filtered
        self.svc = demo_dryrun.build(cap=2800)

    def tearDown(self):
        demo_dryrun.SPEC["paths"].clear()
        demo_dryrun.SPEC["paths"].update(self._paths)
        demo_dryrun.VMS[:] = self._vms
        demo_dryrun.Rest.send = self._send

    def test_a_missing_vm_with_vm_in_its_name_is_not_the_supervisor_sizes(self):
        # "vm" inside "no-such-vm01" read as the VM collection, so the name
        # was never lifted and the bare search won.
        out = ask(self.svc, "no-such-vm01 정보 전부 알려줘")
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertNotIn("cluster_size_info", str(out.get("used")))

    def test_a_named_vm_without_a_digit_gets_its_disks(self):
        out = ask(self.svc, "bvx-mcp 디스크 목록 보여줘")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("bvx-mcp 디스크 1개", out["headline"])

    def test_a_named_vm_without_a_digit_that_is_missing_is_not_found(self):
        demo_dryrun.VMS[:] = self._vms
        out = ask(self.svc, "bvx-mcp 디스크 목록 보여줘")
        self.assertEqual(out.get("error"), "not_found", out)
