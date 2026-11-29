"""분산 스위치·분산 포트그룹 조회. REST 에 없어 SDK 로 간다 (2026-10-06).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_distributed_switch
"""
from __future__ import annotations

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.vim_client import (match_fleet_query, match_fleet_queries,  # noqa: E402
                                    _dvs_rows, _dvpg_rows, _dvpg_refine,
                                    _vlan_text)
from vcenter_mcp import suggest                            # noqa: E402


class Ref:
    def __init__(self, moid):
        self._moId = moid


class TestTheSentencesThatReachTheSwitches(unittest.TestCase):

    def test_korean_and_english_switch_words(self):
        for q in ("분산 스위치 정보 보여줘", "분산스위치 목록", "DVS 목록 보여줘",
                  "Distributed Switch?", "vds 버전 알려줘"):
            fleet = match_fleet_query(q)
            self.assertIsNotNone(fleet, q)
            self.assertEqual(fleet.key, "dvs_list", q)

    def test_port_group_words(self):
        for q in ("분산 포트 그룹 정보 보여줘", "분산 포트그룹 목록 보여줘",
                  "distributed port groups with VLAN"):
            fleet = match_fleet_query(q)
            self.assertIsNotNone(fleet, q)
            self.assertEqual(fleet.key, "dvportgroup_list", q)

    def test_plain_port_group_questions_stay_on_rest(self):
        # "포트그룹 목록" is the REST network list; only "분산" opens the SDK path.
        self.assertEqual([q.key for q in match_fleet_queries("포트그룹 목록 보여줘")], [])
        self.assertEqual([q.key for q in match_fleet_queries("네트워크 목록 보여줘")], [])

    def test_subjects_are_known_to_the_suggestions(self):
        self.assertEqual(suggest.subject_of(request="분산 스위치 목록"), "dvs")
        self.assertEqual(suggest.subject_of(columns=["name", "switch", "vlan"]),
                         "dvportgroup")
        self.assertIn("dvs", suggest.SUBJECTS)


class TestTheRows(unittest.TestCase):

    def test_switch_rows(self):
        raw = [{"name": "vds01",
                "summary.productInfo": types.SimpleNamespace(version="9.0.0"),
                "summary.numHosts": 4, "summary.numPorts": 128,
                "summary.portgroupName": ["a", "b", "c"],
                "summary.uuid": "50 2a", "config": types.SimpleNamespace(maxMtu=9000),
                "_moid": "dvs-1"}]
        row = _dvs_rows(raw)[0]
        self.assertEqual(row["version"], "9.0.0")
        self.assertEqual(row["hosts"], 4)
        self.assertEqual(row["portgroups"], 3)
        self.assertEqual(row["mtu"], 9000)

    def test_port_group_rows_name_their_switch_and_vlan(self):
        raw = [{"name": "mgmt-pg", "config.distributedVirtualSwitch": Ref("dvs-1"),
                "config.numPorts": 8, "config.type": "earlyBinding",
                "config.defaultPortConfig": types.SimpleNamespace(
                    vlan=types.SimpleNamespace(vlanId=10)),
                "config.uplink": False, "vm": [Ref("vm-1"), Ref("vm-2")]},
               {"name": "vds01-DVUplinks", "config.distributedVirtualSwitch": Ref("dvs-1"),
                "config.numPorts": 8, "config.type": "earlyBinding",
                "config.defaultPortConfig": types.SimpleNamespace(
                    vlan=types.SimpleNamespace(vlanId=[types.SimpleNamespace(start=0, end=4094)])),
                "config.uplink": True, "vm": []}]
        rows = _dvpg_rows(raw, {"dvs-1": {"name": "vds01"}})
        self.assertEqual(rows[0]["switch"], "vds01")
        self.assertEqual(rows[0]["vlan"], "10")
        self.assertEqual(rows[0]["vms"], 2)
        self.assertEqual(rows[1]["vlan"], "trunk 0-4094")
        # Uplink port groups are noise unless asked for.
        self.assertEqual([r["name"] for r in _dvpg_refine(rows, "분산 포트그룹 목록")],
                         ["mgmt-pg"])
        self.assertEqual(len(_dvpg_refine(rows, "업링크 포함 분산 포트그룹")), 2)

    def test_vlan_text_covers_the_three_specs(self):
        self.assertEqual(_vlan_text(types.SimpleNamespace(vlan=types.SimpleNamespace(pvlanId=5))),
                         "pvlan 5")
        self.assertEqual(_vlan_text(types.SimpleNamespace(vlan=None)), "")
        self.assertEqual(_vlan_text(None), "")


if __name__ == "__main__":
    unittest.main()


class TestAnUnknownPropertyIsDroppedNotFatal(unittest.TestCase):
    """vCenter 가 모르는 속성 하나 때문에 질문 전체가 죽지 않는다."""

    def test_retry_without_the_named_property(self):
        import asyncio
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        from vcenter_mcp.vim_client import FLEET_QUERIES

        class InvalidProperty(Exception):
            def __init__(self, name):
                super().__init__(name)
                self.name = name

        calls = []

        class Vim:
            async def collect(self, kind, properties):
                calls.append(list(properties))
                if "config" in properties:
                    raise InvalidProperty("config")
                return [{"name": "vds01", "summary.numHosts": 2, "_moid": "dvs-1"}]

            async def collect_map(self, kind, properties):
                return {}

        fleet = next(q for q in FLEET_QUERIES if q.key == "dvs_list")
        fleet._type = staticmethod(lambda name: name)
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", enable_vim=True)
        svc = ToolService(cfg, ApiIndex(), None)
        svc.vim = Vim()
        out = asyncio.run(svc._collect_tolerant(fleet))
        self.assertEqual(len(calls), 2)
        self.assertNotIn("config", calls[1])
        self.assertEqual(out[0]["name"], "vds01")


class TestANamedPortGroupMeansTheVmsOnIt(unittest.TestCase):
    """"VDS-ESX09-PG 를 사용하는 VM 목록" 은 스위치 목록도, VM 전체 목록도 아니다."""

    def test_the_switch_word_must_be_a_whole_word(self):
        self.assertEqual([q.key for q in match_fleet_queries("VDS-ESX09-PG 를 사용하는 VM 목록 알려줘")],
                         [])
        self.assertEqual(match_fleet_query("vds 목록").key, "dvs_list")
        self.assertEqual(match_fleet_query("DVS 목록 보여줘").key, "dvs_list")

    def test_vms_on_the_named_port_group(self):
        import asyncio
        sys.path.insert(0, os.path.dirname(__file__))
        import demo_dryrun
        from vcenter_mcp.tools import slim_result
        svc = demo_dryrun.build(2800)
        out = slim_result(asyncio.run(svc.query(request="VDS-ESX09-PG 를 사용하는 VM 목록 알려줘", limit=15)))
        self.assertEqual(out.get("resolved_name"), "VDS-ESX09-PG")
        self.assertIn("VDS-ESX09-PG", out["data"]["table"])
        self.assertTrue(str(out.get("matched", "")).endswith("of 188"))
        self.assertNotEqual(out.get("matched"), "188 of 188")

    def test_a_named_datastore_lists_its_own_vms_not_the_port_group_lookup(self):
        # The port-group lookup must not take a datastore name. Until
        # 2026-10-26 this sentence went to the REST VM list, which has no
        # datastore-name filter, and listed all 188 VMs (159); the datastore
        # sweep answers it now.
        import asyncio
        sys.path.insert(0, os.path.dirname(__file__))
        import demo_dryrun
        from vcenter_mcp.tools import slim_result
        svc = demo_dryrun.build(2800)
        out = slim_result(asyncio.run(svc.query(request="rainbow-sr01-ds-01 에 있는 VM 목록", limit=15)))
        self.assertEqual(out.get("resolved_name"), "rainbow-sr01-ds-01")
        self.assertEqual(out.get("matched"), "32 of 188")
