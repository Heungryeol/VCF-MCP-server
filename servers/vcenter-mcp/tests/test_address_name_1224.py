"""A host registered by its address is named by all of it: "10" alone stood for every host of 10.x, and "최근 10일" named them too (2026-12-24).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_address_name_1224
"""
import asyncio
import unittest
from unittest import mock

import demo_dryrun
import test_physical_topology as P
from vcenter_mcp import pointing, tools
from vcenter_mcp import vim_client as VC
from vcenter_mcp.objname import first_label

HOSTS = ["10.10.10.8", "10.10.10.80", "10.10.20.8", "esx08.rainbow.lab"]


class TestAnAddressIsComparedWhole(unittest.TestCase):

    def test_the_label(self):
        for name, label in (("esx08.rainbow.lab", "esx08"), ("10.10.10.8", "10.10.10.8"), ("ESX08", "esx08"), ("", ""), (None, "")):
            self.assertEqual(first_label(name), label)

    def test_the_hosts_a_storage_question_names(self):
        for request, names in (("최근 10일 데이터스토어 경로 상태", []), ("10 데이터스토어 경로 상태", []), ("10.10.10.8 경로 상태", ["10.10.10.8"]), ("10.10.10.99 경로 상태", []),
                               ("esx08 경로 상태", ["esx08.rainbow.lab"])):
            with self.subTest(request):
                self.assertEqual(VC.storage_path_names_in(request, HOSTS), names)

    def test_the_rows_beside_a_datastore(self):
        rows = [{"host": h, "datastore": "ds-01", "device": f"naa.{i}"} for i, h in enumerate(HOSTS)]
        for request, hosts in (("최근 10일 ds-01 경로 상태", HOSTS), ("10.10.10.8 의 ds-01 경로 상태", ["10.10.10.8"]), ("esx08 의 ds-01 경로 상태", ["esx08.rainbow.lab"])):
            with self.subTest(request):
                self.assertEqual([r["host"] for r in VC.storage_path_refine(rows, request)], hosts)

    def test_whether_an_answer_is_about_it(self):
        for said, about in (("10.10.10.8 정보", True), ("10.10.10.80 정보", False), ("최근 10일 이벤트", False), ("10.10.20.8 정보", False)):
            with self.subTest(said):
                self.assertEqual(pointing.is_about({"headline": said}, "10.10.10.8"), about)
        self.assertTrue(pointing.is_about({"headline": "esx08 정보"}, "esx08.rainbow.lab"))

    def test_the_hosts_shown_with_the_physical_links(self):
        """What a following "이 호스트" may point to: that host, not every 10.x."""
        svc = demo_dryrun.build(cap=2800)
        with mock.patch.object(svc.vim, "collect_physical", new=mock.AsyncMock(return_value=[P.nic(h, "vmnic0") for h in HOSTS])), \
                mock.patch.object(tools, "show") as shown:
            for name, hosts in (("10.10.10.8", ["10.10.10.8"]), ("esx08", ["esx08.rainbow.lab"])):
                asyncio.run(svc._physical_topology("물리 연결", name))
                self.assertEqual(shown.call_args.args, ("host", hosts))


if __name__ == "__main__":
    unittest.main()
