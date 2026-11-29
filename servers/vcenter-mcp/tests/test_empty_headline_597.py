"""#597 (admin's tests on vCenter 7.0.3 / 8.0 behind the target registry, 11-13): answers without a first line.

  - An empty list -- the VM list of a vCenter with no VM, its distributed switches, the VMs with snapshots -- came back
    as `data: []` with no headline at all; the gateway had nowhere to put the target's name and the model nothing to
    copy. korean_headline now says "<subject> 0<unit>입니다." (not on a refusal or an error that carries data: []).
  - A list of values -- "NTP 설정" -> ["time.kriss.re.kr"] -- read "1대를 표시합니다.": no subject, and a server
    address counted in 대. Now "NTP 서버 1개입니다."; the appliance's local accounts likewise ("로컬 계정 1개입니다.",
    the root list of #603).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_empty_headline_597
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.tools import korean_headline, slim_result            # noqa: E402


class TestAnEmptyList(unittest.TestCase):

    def test_says_zero_with_its_subject(self):
        cases = [
            ({"data": [], "used": {"op_id": "get_api_vcenter_vm"}}, "VM 0대입니다."),
            ({"data": [], "used": {"source": "vsphere-sdk", "query": "dvs_list"}}, "분산 스위치 0개입니다."),
            ({"data": {"_format": "columns+rows", "columns": ["name"], "rows": []},
              "used": {"source": "vsphere-sdk", "query": "vm_guest"}}, "VM 0대입니다."),
            ({"data": [], "used": {"op_id": "get_api_vcenter_datastore"}}, "데이터스토어 0개입니다."),
            ({"data": [], "used": {"op_id": "get_api_something_else"}}, "해당하는 항목이 0개입니다."),
        ]
        for result, line in cases:
            with self.subTest(line=line):
                self.assertEqual(korean_headline(result), line)

    def test_a_condition_found_none_of_them(self):
        # "스냅샷 있는 VM 있어?" with 188 VMs and no snapshot read "VM 0대입니다." -- as if there were no VM (#610 QA 610-1).
        for query, line in (("vm_snapshots", "해당하는 VM 0대입니다."), ("vm_vgpu", "해당하는 VM 0대입니다."),
                            ("vm_resource_pool", "해당하는 VM 0대입니다."), ("host_certs", "해당하는 호스트 0대입니다.")):
            with self.subTest(query=query):
                self.assertEqual(korean_headline({"data": [], "used": {"source": "vsphere-sdk", "query": query}}), line)

    def test_a_per_vm_table_counts_vms(self):
        # A vCenter with no VM but six datastores: "VM별 데이터스토어" said "데이터스토어 0개입니다." (#610 re-QA 610R-1).
        for query, line in (("vm_datastore", "VM 0대입니다."), ("vm_network", "VM 0대입니다."),
                            ("vm_storage", "VM 0대입니다."), ("host_vmk", "호스트 0대입니다."),
                            ("host_uplinks", "호스트 0대입니다.")):
            with self.subTest(query=query):
                self.assertEqual(korean_headline({"data": [], "used": {"source": "vsphere-sdk", "query": query}}), line)
        # What is not a per-VM table keeps its own subject.
        self.assertEqual(korean_headline({"data": [], "used": {"op_id": "get_api_vcenter_datastore"}}),
                         "데이터스토어 0개입니다.")
        self.assertEqual(korean_headline({"data": [], "used": {"source": "vsphere-sdk", "query": "dvs_list"}}),
                         "분산 스위치 0개입니다.")

    def test_not_on_a_hand_over(self):
        # "나머지 보여줘" with nothing left hands over with data: [] and no first line on purpose (610-2).
        self.assertEqual(korean_headline({"status": 200, "redirect": "other_tool", "data": []}), "")

    def test_slim_result_puts_it_first(self):
        out = slim_result({"status": 200, "ok": True, "data": [], "used": {"op_id": "get_api_vcenter_vm"}})
        self.assertEqual(out["headline"], "VM 0대입니다.")

    def test_not_on_a_refusal_or_an_error(self):
        self.assertEqual(korean_headline({"error": "not_available_yet", "data": []}), "")
        self.assertEqual(korean_headline({"ok": False, "data": []}), "")

    def test_not_without_a_list(self):
        self.assertEqual(korean_headline({"data": {"value": 1}, "used": {"op_id": "x"}}), "")
        self.assertEqual(korean_headline({"status": 200}), "")

    def test_counts_still_win(self):
        self.assertEqual(korean_headline({"data": [], "matched": "0 of 4", "used": {"op_id": "get_api_vcenter_host"}}),
                         "전체 4대 중 0대가 해당합니다.")


class TestAListOfValues(unittest.TestCase):

    def test_ntp_servers(self):
        self.assertEqual(korean_headline({"data": ["time.kriss.re.kr"], "used": {"op_id": "get_api_appliance_ntp"}}),
                         "NTP 서버 1개입니다.")
        self.assertEqual(korean_headline({"data": ["a.ntp", "b.ntp"], "used": {"op_id": "get_api_appliance_ntp"}}),
                         "NTP 서버 2개입니다.")

    def test_local_accounts(self):
        self.assertEqual(korean_headline({"data": ["root"], "used": {"op_id": "get_api_appliance_local_accounts"}}),
                         "로컬 계정 1개입니다.")

    def test_search_domains_are_no_servers(self):
        self.assertEqual(korean_headline({"data": ["rainbow.lab", "lab.local"],
                                          "used": {"op_id": "get_api_appliance_networking_dns_domains"}}),
                         "DNS 검색 도메인 2개입니다.")                                # 610-3
        self.assertEqual(korean_headline({"data": ["10.0.0.1"],
                                          "used": {"op_id": "get_api_appliance_networking_dns_servers"}}),
                         "DNS 서버 1개입니다.")

    def test_libraries_and_tags(self):
        self.assertEqual(korean_headline({"data": ["a", "b"], "used": {"op_id": "get_api_content_library"}}),
                         "콘텐츠 라이브러리 2개입니다.")                               # 610-5
        self.assertEqual(korean_headline({"data": ["a", "b"], "used": {"op_id": "get_api_cis_tagging_tag"}}),
                         "태그 2개입니다.")
        # A table keeps its label: "library" in an op id is not what the rows are.
        self.assertEqual(korean_headline({"data": [{"name": "x"}], "used": {"op_id": "get_api_vcenter_vm_template_library_items"}}),
                         "VM 1대를 표시합니다.")

    def test_unknown_values(self):
        self.assertEqual(korean_headline({"data": ["x"], "used": {"op_id": "get_api_something"}}), "값 1개입니다.")

    def test_a_table_is_unchanged(self):
        self.assertEqual(korean_headline({"data": [{"name": "c1"}], "used": {"op_id": "get_api_vcenter_cluster"}}),
                         "클러스터 1개를 표시합니다.")


if __name__ == "__main__":
    unittest.main()
