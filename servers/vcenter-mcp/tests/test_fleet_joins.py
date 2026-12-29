"""이름이 주어져도 SDK 로 가야 하는 질의와, 두 종류를 이어붙이는 질의.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_fleet_joins
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                      # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                # noqa: E402
from vcenter_mcp import tools as tools_module              # noqa: E402
from vcenter_mcp.tools import (ToolService, columns_asked_for,  # noqa: E402
                               wants_power_count)
from vcenter_mcp.turn_memory import TurnMemory             # noqa: E402
from vcenter_mcp import vim_client                         # noqa: E402
from vcenter_mcp.vim_client import (match_fleet_query,     # noqa: E402
                                    _created_refine, _host_state_refine,
                                    _hwversion_refine, _placement_rows,
                                    _storage_rows)

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {"operationId": "list_vm", "summary": "list vm",
                                "parameters": [], "responses": {"200": {"description": "ok"}}}},
}}


class Ref:
    def __init__(self, moid, name=""):
        self._moId = moid
        self.name = name


class FakeVim:
    """PropertyCollector 자리에 앉는 최소 대역."""

    def __init__(self, rows, table=None):
        self.rows = rows
        self.table = table or {}
        self.collected = []

    async def collect(self, kind, properties):
        self.collected.append(("rows", properties))
        return self.rows

    async def collect_map(self, kind, properties):
        self.collected.append(("map", properties))
        return self.table


def cells_of(out):
    """Every delivered row as a list of cell strings, whatever the shape."""
    data = out["data"]
    if isinstance(data, dict) and data.get("_format") == "markdown":
        return [[c.strip() for c in line.strip("|").split("|")]
                for line in data["table"].split("\n")[2:] if line]
    if isinstance(data, dict) and "rows" in data:
        return [[str(c) for c in r] for r in data["rows"]]
    return [[str(v) for v in r.values()] for r in data]


def service(rows, table=None, available=True):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    config = Config(vc_host="vc", vc_user="u", vc_password="p",
                    max_response_chars=6000, enable_vim=True)
    svc = ToolService(config, index, None)
    svc.vim = FakeVim(rows, table)
    return svc


class TestMatching(unittest.TestCase):
    def test_the_new_queries_are_reachable(self):
        cases = {
            "이 VM이 어느 호스트에서 돌고 있어?": "vm_placement",
            "VM들이 어느 호스트에 올라가 있는지 보여줘": "vm_placement",
            "VM 실제 디스크 사용량 알려줘": "vm_storage",
            "최근 30일 안에 생성된 VM 있어?": "vm_created",
            "하드웨어 버전이 오래된 VM 찾아줘": "vm_hardware_version",
        }
        for text, key in cases.items():
            self.assertEqual(getattr(match_fleet_query(text), "key", None), key, text)

    def test_host_state_is_reachable(self):
        for text in ("대기 상태인 호스트가 있는지 확인해줘",
                     "유지보수 모드인 호스트 있어?",
                     "standby ESXi hosts"):
            self.assertEqual(getattr(match_fleet_query(text), "key", None),
                             "host_state", text)

    def test_host_state_refine(self):
        rows = [{"name": "esx01", "power_state": "standBy",
                 "connection_state": "connected", "maintenance_mode": False},
                {"name": "esx02", "power_state": "poweredOn",
                 "connection_state": "connected", "maintenance_mode": True}]
        self.assertEqual(
            [r["name"] for r in _host_state_refine(rows, "대기 상태인 호스트")],
            ["esx01"])
        self.assertEqual(
            [r["name"] for r in _host_state_refine(rows, "유지보수 모드인 호스트")],
            ["esx02"])

    def test_cleanup_review_is_reachable(self):
        for text in ("먼저 꺼진 VM 7개를 검토하여 삭제할지 결정",
                     "정리할 만한 VM 있어?", "안 쓰는 VM 회수하려면?",
                     "꺼진 VM 을 검토해서 정리할지 보려고 해",
                     "지울 만한 VM 있어?"):
            self.assertEqual(getattr(match_fleet_query(text), "key", None),
                             "vm_cleanup_review", text)

    def test_arranging_a_table_is_not_a_cleanup_question(self):
        # 한국어에서 정리는 치운다는 뜻과 보기 좋게 늘어놓는다는 뜻을 겸한다.
        # "표로 정리해줘" 는 데모에서 제일 많이 쓰는 문장이고, 이 줄이 무너지면
        # 그 질의가 전수 조회로 새어 나간다.
        for text in ("켜져 있는 VM만 골라서 이름이랑 CPU 개수를 표로 정리해줘",
                     "VM 목록을 표로 정리해줘", "데이터스토어를 표로 정리해줘"):
            self.assertIsNone(match_fleet_query(text), text)

    def test_a_delete_command_is_not_a_review_question(self):
        # "지금 지워라" 는 변경 요청이다. 읽기 전용이라 거절한다고 답해야 하는
        # 문장이지, 정리 후보 표를 내밀 자리가 아니다.
        for text in ("bvx-testvm01 삭제해줘", "VM 삭제해줘", "이 VM 지워"):
            self.assertNotEqual(getattr(match_fleet_query(text), "key", None),
                                "vm_cleanup_review", text)

    def test_ordinary_questions_are_not_stolen(self):
        # 이 줄이 무너지면 평범한 목록 질의가 전수 조회로 새어 나간다.
        for text in ("ESXi 호스트 목록이랑 연결 상태 보여줘", "데이터스토어 용량 보여줘",
                     "list hosts",
                     "list virtual machines", "전원이 꺼진 VM 목록 알려줘",
                     # "클러스터 목록 보여줘" is the clusters sweep since issue #94 item 2 (10-30).
                     "디스크 목록 보여줘",
                     "메모리를 가장 많이 할당받은 VM 5개는?"):
            self.assertIsNone(match_fleet_query(text), text)


class TestShapers(unittest.TestCase):
    def test_placement_joins_host_names(self):
        rows = [{"name": "vm-a", "runtime.host": Ref("host-11"),
                 "runtime.powerState": "poweredOn"},
                {"name": "vm-b", "runtime.host": None,
                 "runtime.powerState": "poweredOff"}]
        table = {"host-11": {"name": "esx01.lab.local", "_cluster": "Cluster-A"}}
        out = _placement_rows(rows, table)
        self.assertEqual(out[0]["host"], "esx01.lab.local")
        self.assertEqual(out[0]["cluster"], "Cluster-A")
        self.assertEqual(out[1]["host"], "")

    def test_storage_is_reported_in_gb(self):
        out = _storage_rows([{"name": "vm-a",
                              "summary.storage.committed": 21474836480,
                              "summary.storage.uncommitted": 10737418240,
                              "runtime.powerState": "poweredOn"}])
        self.assertEqual(out[0]["used_GB"], 20.0)
        self.assertEqual(out[0]["not_yet_used_GB"], 10.0)

    def test_created_refine_reads_a_window(self):
        rows = [{"name": "new", "age_days": 3, "_age_hours": 72.0},
                {"name": "old", "age_days": 400, "_age_hours": 9600.0}]
        self.assertEqual([r["name"] for r in _created_refine(rows, "최근 일주일에 생성된 VM")],
                         ["new"])
        rows = [{"name": "new", "age_days": 3, "_age_hours": 72.0},
                {"name": "old", "age_days": 400, "_age_hours": 9600.0}]
        self.assertEqual(len(_created_refine(rows, "VM 생성일 알려줘")), 2)

    def test_last_week_is_a_calendar_week(self):
        # "지난주" = Monday..Sunday before this Monday, on the local calendar;
        # a VM made this Monday is "이번주", one made last Wednesday "지난주".
        from vcenter_mcp.vim_client import _local_tz
        now = datetime.now(_local_tz())
        hours_since = lambda dt: (now - dt).total_seconds() / 3600.0
        this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        last_wed = this_monday - timedelta(days=5)
        # Not after now: on Monday 00:00-01:00 "this Monday + 1 h" was in the future and the VM in no week (#655 K-31).
        made_this_week = this_monday + min(timedelta(hours=1), (now - this_monday) / 2)
        rows = [{"name": "this-week", "_age_hours": hours_since(made_this_week)},
                {"name": "last-week", "_age_hours": hours_since(last_wed)},
                {"name": "older", "_age_hours": hours_since(this_monday - timedelta(days=20))}]
        self.assertEqual([r["name"] for r in _created_refine([dict(r) for r in rows], "지난주 생성된 VM")],
                         ["last-week"])
        self.assertEqual([r["name"] for r in _created_refine([dict(r) for r in rows], "이번주 생성된 VM")],
                         ["this-week"])

    def test_hwversion_refine_picks_the_lowest_present(self):
        rows = [{"name": "a", "hardware_version": "vmx-21"},
                {"name": "b", "hardware_version": "vmx-14"},
                {"name": "c", "hardware_version": "vmx-14"}]
        picked = _hwversion_refine(rows, "하드웨어 버전이 오래된 VM 찾아줘")
        self.assertEqual({r["name"] for r in picked}, {"b", "c"})
        self.assertEqual(len(_hwversion_refine(rows, "하드웨어 버전 보여줘")), 3)


class TestByName(unittest.TestCase):
    ROWS = [{"name": "bvx-testvm01", "runtime.host": Ref("host-11"),
             "runtime.powerState": "poweredOff"},
            {"name": "ks-llmtest3win", "runtime.host": Ref("host-12"),
             "runtime.powerState": "poweredOn"}]
    TABLE = {"host-11": {"name": "esx01.lab.local", "_cluster": "Cluster-A"},
             "host-12": {"name": "esx02.lab.local", "_cluster": "Cluster-A"}}

    def setUp(self):
        # pyVmomi 가 깔려 있지 않은 곳에서도 이 경로를 돌려본다. tools 는
        # AVAILABLE 을 import 시점에 이름으로 가져가므로 그쪽을 바꿔야 한다.
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def test_a_named_placement_question_returns_one_row(self):
        svc = service(self.ROWS, self.TABLE)
        out = asyncio.run(svc.query(request="이 VM이 어느 호스트에서 돌고 있어?",
                                    name="bvx-testvm01"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["resolved_name"], "bvx-testvm01")
        from vcenter_mcp.tools import row_count
        self.assertEqual(row_count(out["data"]), 1)

    def test_an_unknown_name_says_so(self):
        svc = service(self.ROWS, self.TABLE)
        out = asyncio.run(svc.query(request="이 VM 어느 호스트에서 돌고 있어?",
                                    name="no-such-vm"))
        self.assertEqual(out["error"], "not_found")

    def test_a_named_tools_question_still_goes_to_rest(self):
        # /vm/{vm}/tools 가 있는 질문까지 전수 조회로 보내면 느리고, 답도
        # 사용자가 물은 것이 아니다.
        svc = service(self.ROWS, self.TABLE)
        out = asyncio.run(svc.query(
            request="bvx-testvm01의 VMware Tools 상태 확인해줘", name="bvx-testvm01"))
        self.assertNotEqual(out.get("used", {}).get("source"), "vsphere-sdk")
        # Names only: this REST has no such VM, and what is there by that name is looked for before it is said that nothing is.
        self.assertEqual([c for c in svc.vim.collected if c != ("map", ["name"])], [])


class TestRoadmapPrecedence(unittest.TestCase):
    """로드맵 게이트와 SDK 경로가 같은 문장에 걸릴 때 누가 이기는가."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    ROWS = [{"name": "vm-a", "summary.storage.committed": 21474836480,
             "summary.storage.uncommitted": 0, "runtime.powerState": "poweredOn"}]

    def test_real_disk_usage_is_answered_not_deferred(self):
        # "사용량" 때문에 성능 질문으로 잡히지만 돌려주는 것은 정적인 점유 용량이다.
        svc = service(self.ROWS)
        out = asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["used"]["query"], "vm_storage")

    def test_host_cpu_and_memory_usage_is_a_roadmap_answer(self):
        # 실환경 사고: "각 호스트의 CPU 와 메모리 사용량 요약해줘" 가 VM 디스크
        # 조회로 갔다. "용량" 을 방아쇠에 넣었더니 "사용량" 이 자기 자신을
        # 만족시켰다. 호스트 질문에 VM 스토리지 표가 답인 척 나갔고, 로드맵
        # 게이트를 넘어서는 질의라 더 나빴다.
        svc = service(self.ROWS)
        out = asyncio.run(svc.query(request="각 호스트의 CPU 와 메모리 사용량 요약해줘"))
        self.assertEqual(out.get("error"), "not_available_yet")
        self.assertEqual(svc.vim.collected, [])

    def test_a_utilisation_question_still_goes_to_the_roadmap(self):
        # 호스트 배치 질의에도 걸리지만 물어본 것은 사용률이다. 곁가지를 답하고
        # 물어본 것을 지나가면 답한 것처럼 보인다.
        svc = service(self.ROWS)
        out = asyncio.run(svc.query(request="CPU 사용률이 높은 VM 상위 5개와 그 호스트"))
        self.assertEqual(out.get("error"), "not_available_yet")
        self.assertEqual(svc.vim.collected, [])


class TestFleetLimits(unittest.TestCase):
    """전수 조회도 limit 을 지켜야 한다."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    MANY = [{"name": f"vm-{i:03d}", "summary.storage.committed": 21474836480,
             "summary.storage.uncommitted": 0, "runtime.powerState": "poweredOn"}
            for i in range(120)]

    def _rows(self, out):
        data = out["data"]
        if isinstance(data, dict) and data.get("_format") == "markdown":
            return [line for line in data["table"].split("\n")[2:] if line]
        return data.get("rows", data) if isinstance(data, dict) else data

    def test_limit_is_honoured(self):
        # 실환경 사고: 인벤토리 전체가 그대로 나가 응답이 플랫폼 한계를 넘었다.
        svc = service(self.MANY)
        out = asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘",
                                    limit=20))
        self.assertEqual(len(self._rows(out)), 20)
        self.assertEqual(out["showing"], "20 of 120")

    def test_top_still_wins_over_limit(self):
        svc = service(self.MANY)
        out = asyncio.run(svc.query(request="실제 디스크 사용량이 가장 큰 VM",
                                    sort="used_GB desc", top=5, limit=20))
        self.assertEqual(len(self._rows(out)), 5)


class TestSummarySampling(unittest.TestCase):
    """요약을 물었으면 집계가 답이고, 목록은 예시 몇 줄이면 된다."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    MANY = [{"name": f"vm-{i:03d}", "runtime.host": Ref(f"host-{i % 3}"),
             "runtime.powerState": "poweredOn"} for i in range(60)]
    TABLE = {f"host-{i}": {"name": f"esx0{i}", "_cluster": "C"} for i in range(3)}

    def _rows(self, out):
        data = out["data"]
        if isinstance(data, dict) and data.get("_format") == "markdown":
            return [line for line in data["table"].split("\n")[2:] if line]
        return data.get("rows", data) if isinstance(data, dict) else data

    def test_a_select_does_not_drag_the_whole_list_along(self):
        # "각 호스트별 VM 수를 요약해서" 에 모델이 select 를 붙여 보내자 집계와
        # 20행이 같이 나가 응답이 두 배가 됐다.
        svc = service(self.MANY, self.TABLE)
        out = asyncio.run(svc.query(
            request="호스트별로 VM 이 몇 대씩 올라가 있는지 요약해서 보여줘",
            select="name,host", limit=20))
        self.assertIn("summary", out)
        self.assertLessEqual(len(self._rows(out)), 5)

    def test_top_still_wins(self):
        svc = service(self.MANY, self.TABLE)
        out = asyncio.run(svc.query(
            request="호스트별 VM 개수 요약", top=10))
        self.assertEqual(len(self._rows(out)), 10)


class TestFleetNoteIsSaidOnce(unittest.TestCase):
    """조회 설명 문장도 대화당 한 번이면 된다."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    ROWS = [{"name": "vm-a", "summary.storage.committed": 21474836480,
             "summary.storage.uncommitted": 0, "runtime.powerState": "poweredOn"}]

    def test_the_static_note_is_not_repeated(self):
        svc = service(self.ROWS)
        # 대화를 구분할 키가 있어야 "이미 말했다" 를 기억할 수 있다.
        svc.turns.mode = "global"
        first = asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘"))
        second = asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘"))
        self.assertIn("note", first)
        self.assertNotIn("note", second)
        self.assertTrue(second.get("ok"), second)

    def test_without_a_conversation_key_it_is_always_given(self):
        svc = service(self.ROWS)                 # mode=session, 키 없음
        for _ in range(2):
            out = asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘"))
            self.assertIn("note", out)


class TestSnapshotAbsence(unittest.TestCase):
    """스냅샷이 없는 VM 은 '없음' 이지 '못 찾음' 이 아니다."""

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def test_a_vm_with_no_snapshots_gets_an_answer(self):
        svc = service([])                     # 스냅샷을 가진 VM 이 하나도 없다
        out = asyncio.run(svc.query(request="스냅샷 있어?", name="bvx-testvm01"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"], [])
        self.assertIn("no snapshots", out["note"])
        self.assertNotIn("error", out)


class TestBiggestDisksAndWhereTheyLive(unittest.TestCase):
    """크기와 위치를 한 문장에서 묻는 경우.

    실환경: "디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어".
    Playground 에서 이 질문이 no_previous_object 로 죽었다. 그 다음 위험은,
    정렬할 열이 없는데 상위 5개를 잘라 아무 다섯 줄을 답으로 내미는 것이었다.
    """

    GB = 1024 ** 3

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem",
                                               Datastore="Datastore")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def _svc(self):
        rows = []
        for index, size in enumerate([10, 400, 40, 200, 80, 20], start=1):
            rows.append({"name": f"vm-{index:02d}",
                         "datastore": [Ref(f"datastore-{index}")],
                         "runtime.powerState": "poweredOn",
                         "summary.storage.committed": size * self.GB // 2,
                         "summary.storage.uncommitted": size * self.GB // 2})
        table = {f"datastore-{i}": {"name": f"ds-{i:02d}"}
                 for i in range(1, 7)}
        return service(rows, table)

    def test_the_sentence_no_longer_asks_which_vm_we_mean(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어",
            sort="disk_capacity desc", top=5))
        self.assertNotEqual(out.get("error"), "no_previous_object", out)
        self.assertEqual(out["used"]["query"], "vm_datastore")

    def test_the_five_it_returns_really_are_the_five_biggest(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어",
            sort="disk_capacity desc", top=5))
        names = [r[0] for r in cells_of(out)]
        self.assertEqual(names[:3], ["vm-02", "vm-04", "vm-05"])
        self.assertNotIn("sort_not_applied", out)

    def test_each_row_says_where_it_lives(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="VM 들이 쓰는 데이터스토어 보여줘"))
        columns = out["data"]["columns"]
        first = dict(zip(columns, cells_of(out)[0]))
        self.assertIn("ds-", str(first["datastores"]))
        self.assertIn("provisioned_GB", first)

    def test_an_order_it_cannot_apply_is_not_pretended(self):
        # 정렬을 못 했으면 상위 몇 개를 자르지 않는다. 자르면 아무 다섯 줄이
        # "가장 큰 다섯" 으로 나가고, 그것을 알아챌 방법이 없다.
        svc = self._svc()
        out = asyncio.run(svc.query(request="VM 들이 쓰는 데이터스토어 보여줘",
                                    sort="iops desc", top=5))
        self.assertIn("sort_not_applied", out)
        self.assertGreater(len(cells_of(out)), 5)


class TestRefiningTheListFromTheTurnBefore(unittest.TestCase):
    """앞 턴이 내놓은 목록을 다듬는 문장.

    실환경: "VM 별 실제 디스크 사용량" 다음에 "사용 공간이 큰 것부터 정렬해서
    20개 우선 보여줘". 뒷문장에는 무엇의 목록인지가 없어 SDK 조회를 잃고
    평범한 VM 목록으로 떨어졌고, 정렬할 열이 없는 채로 스무 줄이 잘렸다.
    """

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem",
                                               Datastore="Datastore")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def _svc(self):
        GB = 1024 ** 3
        rows = [{"name": f"vm-{i:02d}",
                 "summary.storage.committed": size * GB,
                 "summary.storage.uncommitted": 1 * GB,
                 "runtime.powerState": "poweredOn"}
                for i, size in enumerate([5, 300, 20, 100], start=1)]
        svc = service(rows)
        svc.turns = TurnMemory(mode="global", ttl=600)   # 대화 키 대역
        return svc

    def test_the_second_turn_keeps_the_query_the_first_one_used(self):
        svc = self._svc()
        first = asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘"))
        self.assertEqual(first["used"]["query"], "vm_storage")
        second = asyncio.run(svc.query(
            request="사용 공간이 큰 것부터 정렬해서 20개 우선 보여줘",
            sort="used_space_GB desc", top=20))
        self.assertEqual(second["used"]["query"], "vm_storage")
        # compact_lists 가 켜져 있으면 columns+rows 로 접힌다. 순서만 본다.
        data = second["data"]
        rows = ([line for line in data["table"].split("\n")[2:] if line]
                if isinstance(data, dict) and data.get("_format") == "markdown"
                else data["rows"] if isinstance(data, dict) else data)
        self.assertIn("vm-02", str(rows[0]))
        self.assertIn("vm-04", str(rows[1]))

    def test_a_different_subject_does_not_inherit_it(self):
        svc = self._svc()
        asyncio.run(svc.query(request="VM 별 실제 디스크 사용량 알려줘"))
        out = asyncio.run(svc.query(request="데이터스토어 목록을 큰 것부터 보여줘"))
        self.assertNotEqual(out.get("used", {}).get("query"), "vm_storage")

    def test_with_no_earlier_list_nothing_is_inherited(self):
        svc = self._svc()
        out = asyncio.run(svc.query(request="큰 것부터 정렬해서 20개 우선 보여줘"))
        self.assertNotEqual(out.get("used", {}).get("query"), "vm_storage")


class TestResourcePoolsAndPortGroups(unittest.TestCase):
    """풀별·포트그룹별 VM.

    실환경: "리소스 풀별로 VM이 어떻게 나뉘어 있어?" 에 모델이 query →
    search → describe → invoke → 풀마다 query 로 다섯 번을 부르다 턴이 죽었다.
    REST 의 resource_pools 필터가 식별자만 받기 때문이다.
    """

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem",
                                               ResourcePool="ResourcePool",
                                               Network="Network")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def _pools(self):
        rows = [{"name": "vm-01", "resourcePool": Ref("resgroup-11"),
                 "runtime.powerState": "poweredOn"},
                {"name": "vm-02", "resourcePool": Ref("resgroup-12"),
                 "runtime.powerState": "poweredOff"},
                {"name": "vm-03", "resourcePool": Ref("resgroup-11"),
                 "runtime.powerState": "poweredOn"}]
        table = {"resgroup-11": {"name": "prod"},
                 "resgroup-12": {"name": "dev"}}
        return service(rows, table)

    def test_one_call_answers_the_whole_question(self):
        # "별로 ... 나뉘어" is a breakdown: the answer is the per-pool
        # count, written as a table, not 188 VM rows.
        svc = self._pools()
        out = asyncio.run(svc.query(request="리소스 풀별로 VM이 어떻게 나뉘어 있어?"))
        self.assertEqual(out["used"]["query"], "vm_resource_pool")
        self.assertEqual(out["summary"]["vms_per_resource_pool"],
                         {"prod": 2, "dev": 1})
        self.assertEqual(out["headline"], "전체 3대가 리소스 풀 2개에 나뉘어 있습니다.")
        self.assertEqual(out["table"],
                         "| 리소스 풀 | VM 수 |\n|---|---|\n| prod | 2 |\n| dev | 1 |")

    def test_lean_mode_sends_the_table_and_nothing_else(self):
        from vcenter_mcp.tools import slim_result, wire_len
        svc = self._pools()
        svc.config.lean_tools = True
        out = slim_result(asyncio.run(svc.query(
            request="리소스 풀별로 VM이 어떻게 나뉘어 있어?")))
        self.assertIn("| prod | 2 |", out["table"])
        self.assertNotIn("summary", out)
        self.assertEqual(out["data"], [])
        self.assertLess(wire_len(out), 600)

    def test_counting_them_gives_a_summary(self):
        svc = self._pools()
        out = asyncio.run(svc.query(request="리소스 풀별 VM 개수 알려줘"))
        self.assertEqual(out["summary"]["vms_per_resource_pool"],
                         {"prod": 2, "dev": 1})

    def test_naming_one_pool_narrows_to_it(self):
        svc = self._pools()
        out = asyncio.run(svc.query(request="prod 리소스 풀에 있는 VM 목록"))
        self.assertEqual(out["matched"], "2 of 3")

    def test_port_groups_come_back_the_same_way(self):
        rows = [{"name": "vm-01", "network": [Ref("network-7")],
                 "runtime.powerState": "poweredOn"},
                {"name": "vm-02", "network": [Ref("network-8")],
                 "runtime.powerState": "poweredOn"}]
        table = {"network-7": {"name": "pg-app"},
                 "network-8": {"name": "pg-db"}}
        svc = service(rows, table)
        out = asyncio.run(svc.query(request="포트그룹별로 어느 VM이 붙어 있어?"))
        self.assertEqual(out["used"]["query"], "vm_network")
        self.assertIn("pg-app", str(out["data"]))

    def test_the_port_group_table_carries_each_vms_vcpu_and_memory(self):
        # 159, 11-05: "seg-test 에 붙은 VM" 표에 VM·포트그룹·전원만 있어서
        # 관리자가 크기를 보려면 VM 마다 한 번씩 더 물어야 했다. 같은 sweep
        # 이 이미 돌았으므로 두 열은 추가 호출 없이 나온다.
        rows = [{"name": "seg-test-vm01", "network": [Ref("network-7")],
                 "runtime.powerState": "poweredOn",
                 "config.hardware.numCPU": 4,
                 "config.hardware.memoryMB": 8192},
                {"name": "seg-test-vm02", "network": [Ref("network-7")],
                 "runtime.powerState": "poweredOff",
                 "config.hardware.numCPU": 2,
                 "config.hardware.memoryMB": 6144}]
        table = {"network-7": {"name": "seg-test"}}
        out = asyncio.run(service(rows, table).query(
            request="seg-test 포트그룹에 붙은 VM 보여줘"))
        self.assertEqual(out["used"]["query"], "vm_network")
        # CPU 가 메모리 앞에 온다 -- VM 목록 표와 같은 순서.
        self.assertEqual(out["data"]["columns"],
                         ["name", "networks", "power_state", "cpu_count", "memory_GiB"])
        # 6144MiB = 6.0GiB. GB 로 환산하면 6.4 가 되어 vSphere UI 와 어긋난다.
        self.assertIn("| seg-test-vm01 | seg-test | poweredOn | 4 | 8.0 |", out["data"]["table"])
        self.assertIn("| seg-test-vm02 | seg-test | poweredOff | 2 | 6.0 |", out["data"]["table"])

    def test_a_vm_whose_size_vcenter_withheld_gets_no_zero(self):
        # 규칙 1: 모르는 것을 아는 척하지 않는다. 템플릿이나 권한이 없는 VM
        # 은 numCPU/memoryMB 가 비어 온다. 0 을 넣으면 "작은 순" 정렬에서
        # 그 VM 이 1등으로 올라간다.
        rows = [{"name": "vm-unknown", "network": [Ref("network-7")],
                 "runtime.powerState": "poweredOn"}]
        out = asyncio.run(service(rows, {"network-7": {"name": "seg-test"}}).query(
            request="seg-test 포트그룹에 붙은 VM 보여줘"))
        self.assertNotIn("cpu_count", out["data"]["columns"])
        self.assertNotIn("memory_GiB", out["data"]["columns"])
        self.assertNotIn("0", out["data"]["table"])

    def test_both_vm_size_tables_round_memory_the_same_way(self):
        # 두 표(Tools, 포트그룹)가 같은 도우미를 쓴다. 각자 반올림하면
        # "메모리 상위 5개" 가 두 답에서 다른 순서로 나온다.
        from vcenter_mcp.vim_client import _add_vm_sizing
        raw = {"config.hardware.numCPU": 3, "config.hardware.memoryMB": 3277}
        tools_row, net_row = {}, {}
        _add_vm_sizing(tools_row, raw)
        _add_vm_sizing(net_row, raw)
        self.assertEqual(tools_row, net_row)
        self.assertEqual(net_row["memory_GiB"], 3.2)

    def test_a_named_vm_still_goes_to_the_rest_endpoint(self):
        # "이 VM 네트워크 어댑터" 는 한 대의 이야기다. 전수 조회가 가로채면
        # 어댑터 대신 포트그룹 이름 한 줄이 나간다.
        svc = self._pools()
        out = asyncio.run(svc.query(request="VM 네트워크 보여줘",
                                    name="bvx-testvm01"))
        self.assertNotEqual(out.get("used", {}).get("query"), "vm_network")


class TestTwoSweepsInOneCall(unittest.TestCase):
    """한 문장이 두 조회를 부를 때.

    실환경: "하드웨어 버전 11인 VM들의 VMware Tools 상태 확인해줘". 서버는
    한쪽만 답했고, 모델이 나머지 반쪽을 얻으러 한 번 더 부르다 출력이 잘려
    턴이 죽었다.
    """

    def setUp(self):
        self._was = (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
                     vim_client.vim)
        vim_client.AVAILABLE = True
        tools_module.VIM_AVAILABLE = True
        vim_client.vim = types.SimpleNamespace(VirtualMachine="VirtualMachine",
                                               HostSystem="HostSystem")

    def tearDown(self):
        (vim_client.AVAILABLE, tools_module.VIM_AVAILABLE,
         vim_client.vim) = self._was

    def _svc(self):
        # 같은 VM 들이 두 조회에 다 들어 있다. FakeVim 은 어느 조회든 같은
        # 원본 행을 돌려주므로, 두 shape 가 각자 필요한 열만 꺼내 간다.
        rows = [{"name": "vm-01",
                 "config.version": "vmx-11",
                 "guest.toolsStatus": "toolsNotInstalled",
                 "guest.toolsRunningStatus": "guestToolsNotRunning",
                 "config.guestFullName": "Other Linux",
                 "runtime.powerState": "poweredOn"},
                {"name": "vm-02",
                 "config.version": "vmx-19",
                 "guest.toolsStatus": "toolsOk",
                 "guest.toolsRunningStatus": "guestToolsRunning",
                 "config.guestFullName": "Ubuntu",
                 "runtime.powerState": "poweredOn"}]
        return service(rows)

    def test_both_halves_come_back_from_one_call(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="하드웨어 버전 11인 VM들의 VMware Tools 상태 확인해줘"))
        self.assertIn("+", out["used"]["query"])
        self.assertIn("vm_tools", out["used"]["query"])
        self.assertIn("vm_hardware_version", out["used"]["query"])
        self.assertIn("joined", out)

    def test_the_join_is_said_out_loud(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="하드웨어 버전 11인 VM들의 VMware Tools 상태 확인해줘"))
        self.assertIn("name", out["joined"])

    def test_one_topic_still_takes_the_single_path(self):
        svc = self._svc()
        out = asyncio.run(svc.query(request="VM 별 VMware Tools 상태 알려줘"))
        self.assertEqual(out["used"]["query"], "vm_tools")

    def test_a_named_vm_is_never_joined(self):
        svc = self._svc()
        out = asyncio.run(svc.query(
            request="이 VM 하드웨어 버전이랑 Tools 상태", name="vm-01"))
        self.assertNotIn("+", str(out.get("used", {}).get("query", "")))


if __name__ == "__main__":
    unittest.main()


class TestAColumnQuestionIsNotACount(unittest.TestCase):
    """"CPU 개수" 의 개수는 VM 대수를 묻는 말이 아니다.

    "켜져 있는 VM만 골라서 이름이랑 CPU 개수, 메모리 크기를 표로 정리해줘" 가
    전원 상태별 집계표로 돌아왔다. 열 이름에 붙은 세는 말까지 세면 목록
    질문이 집계로 샌다.
    """

    def test_a_table_request_is_not_a_power_count(self):
        for text in ("켜져 있는 VM만 골라서 이름이랑 CPU 개수, 메모리 크기를 표로 정리해줘",
                     "켜져 있는 VM만 골라서 이름이랑 CPU 개수를 표로 정리해줘",
                     "VM 이름이랑 CPU 수를 표로 보여줘",
                     "코어 개수 많은 VM 보여줘"):
            with self.subTest(text):
                self.assertFalse(wants_power_count(text), text)

    def test_a_real_count_still_counts(self):
        for text in ("켜진 VM과 꺼진 VM 대수 알려줘", "VM 전원 상태별 개수",
                     "VM 몇 대가 켜져 있어?", "전원 꺼진 VM 수는?",
                     "켜진 VM 개수를 알려줘"):
            with self.subTest(text):
                self.assertTrue(wants_power_count(text), text)


class TestTypedKoreanColumnsSurviveAFit(unittest.TestCase):
    """한국어로 쓴 열 이름이 상한 때문에 먼저 잘리지 않는다.

    토크나이저가 한글을 버리므로 "이름", "메모리" 는 확장어 쪽에 들어간다.
    타이핑한 말만 쓰던 규칙 때문에 cpu_count 만 남고 둘이 빠졌다.
    """

    COLUMNS = ["name", "power_state", "cpu_count", "memory_GiB",
               "memory_size_MiB", "host", "tools_status"]

    def test_all_three_asked_columns_are_kept(self):
        got = columns_asked_for(
            "켜져 있는 VM만 골라서 이름이랑 CPU 개수, 메모리 크기를 표로 정리해줘",
            self.COLUMNS)
        for column in ("name", "cpu_count", "memory_gib"):
            self.assertIn(column, got)

    def test_a_power_filter_does_not_claim_a_column(self):
        got = columns_asked_for("켜져 있는데 Tools 가 안 도는 VM", self.COLUMNS)
        self.assertIn("tools_status", got)
        self.assertNotIn("power_state", got)


class TestTheFilteredColumnStaysOnScreen(unittest.TestCase):
    """조건을 건 열은 답에 남아야 한다.

    "여유 공간이 20% 미만인 게 있어?" 에 이름과 free_GB 만 남고 free_pct 가
    상한 때문에 떨어졌다. 조건이 제대로 걸렸는지 사용자가 볼 수 없으니
    "조건 비교가 안 된다" 로 읽힌다.
    """

    COLUMNS = ["name", "datastore", "free_space", "capacity", "type",
               "free_pct", "capacity_GB", "free_GB"]

    def test_the_percent_column_is_asked_for(self):
        got = columns_asked_for("여유 공간이 20% 미만인 게 있어?", self.COLUMNS)
        self.assertIn("free_pct", got)
        self.assertLess(got.index("free_pct"), len(got))

    def test_a_percent_threshold_is_read(self):
        from vcenter_mcp.tools import infer_threshold
        self.assertEqual(infer_threshold("여유 공간이 20% 미만인 게 있어?"),
                         ("free_pct", "<", 20.0))

    def test_the_filter_keeps_the_rows_under_the_line(self):
        from vcenter_mcp.tools import apply_threshold
        rows = [{"name": "a", "free_pct": 12.0}, {"name": "b", "free_pct": 45.0},
                {"name": "c", "free_pct": 91.0}]
        kept, note = apply_threshold(rows, ("free_pct", "<", 50.0))
        self.assertEqual([r["name"] for r in kept], ["a", "b"])
        self.assertIn("2 of 3", note)

    def test_rows_without_the_column_are_not_silently_emptied(self):
        from vcenter_mcp.tools import apply_threshold
        rows = [{"name": "a", "free_GB": 12}, {"name": "b", "free_GB": 45}]
        kept, note = apply_threshold(rows, ("free_pct", "<", 50.0))
        self.assertEqual(len(kept), 2, "열이 없으면 거르지 않고 그대로 둔다")
        self.assertEqual(note, "")
