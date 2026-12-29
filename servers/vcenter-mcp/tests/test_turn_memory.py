"""이름 없이 가리키는 말을 서버가 직전 객체로 푸는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_turn_memory
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                       # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                 # noqa: E402
from vcenter_mcp.tools import ToolService                   # noqa: E402
from vcenter_mcp import turn_memory                         # noqa: E402
from vcenter_mcp.turn_memory import (CONTEXT_BOX, ContextBox, FOLLOW_FIELDS,  # noqa: E402
                                     Remembered, TurnMemory,
                                     asks_about_everything,
                                     is_pointer, mentions_a_name,
                                     names_the_collection, points_back,
                                     resolve_pointer)

SPEC = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://vc.example.com"}],
    "paths": {
        "/api/vcenter/vm": {"get": {
            "operationId": "list_vm", "summary": "List virtual machines",
            "parameters": [{"name": "names", "in": "query",
                            "schema": {"type": "array",
                                       "items": {"type": "string"}}}],
            "responses": {"200": {"description": "ok"}}}},
        "/api/vcenter/vm/{vm}": {"get": {
            "operationId": "get_vm", "summary": "Virtual machine details",
            "parameters": [{"name": "vm", "in": "path", "required": True,
                            "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok"}}}},
        "/api/vcenter/vm/{vm}/hardware/disk": {"get": {
            "operationId": "list_vm_disk", "summary": "List virtual disks",
            "parameters": [{"name": "vm", "in": "path", "required": True,
                            "schema": {"type": "string"}}],
            "responses": {"200": {"description": "ok"}}}},
    },
}


class Client:
    """이름으로 거른 목록에는 한 대, 그 밖에는 상세를 돌려주는 최소 대역."""

    def __init__(self):
        self.sent = []

    async def send(self, prepared):
        self.sent.append(prepared.describe())
        path = prepared.url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0]
        if path.endswith("/hardware/disk"):
            return 200, [{"label": "Hard disk 1", "capacity": 42}], {}
        if path == "api/vcenter/vm":
            return 200, [{"vm": "vm-25051", "name": "bvx-testvm01"}], {}
        return 200, {"name": "bvx-testvm01", "power_state": "POWERED_OFF"}, {}


def service(mode="global"):
    index = ApiIndex()
    index.add_spec(SPEC, "vcenter")
    client = Client()
    config = Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                    max_response_chars=8000, turn_memory=mode)
    return ToolService(config, index, client), client


class TestPointerDetection(unittest.TestCase):
    def test_pointers_are_recognised(self):
        for text in ("이 VM", "그 vm", "해당 장비", "this vm", "that one",
                     "the same host", "이 서버", "위 VM"):
            self.assertTrue(is_pointer(text), text)

    def test_real_names_are_not_pointers(self):
        for text in ("bvx-testvm01", "esxi-01.lab.local", "vm-web-01",
                     "Cluster-A", "그린-서버-01"):
            self.assertFalse(is_pointer(text), text)

    def test_sentences_that_point_back(self):
        for text in ("이 VM 디스크 목록 보여줘", "그 호스트 버전 알려줘",
                     "이vm의 기본 정보 모두 알려줘", "show disks for that vm",
                     "해당 VM 스냅샷", "동일한 장비 CPU"):
            self.assertTrue(points_back(text), text)

    def test_a_reference_inside_the_same_sentence_is_not_a_back_reference(self):
        # "메모리 큰 VM 5개와 그 호스트" 의 '그 호스트' 는 직전 턴이 아니라
        # 같은 문장의 VM 을 가리킨다. 여기서 직전 객체를 끌어오면 엉뚱한 답이 된다.
        for text in ("CPU 사용률이 높은 VM 상위 5개와 그 호스트",
                     "메모리 큰 VM 5개와 그 호스트 알려줘",
                     "스냅샷 있는 VM 과 그 VM 이 올라간 호스트를 보여줘",
                     # 조사가 붙어 오면 토큰 규칙이 못 잡고 뒤의 글자 검사로
                     # 넘어가, 위치를 안 보고 참이 됐다. Playground 에서 이
                     # 문장이 no_previous_object 로 죽었다.
                     "디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어",
                     "메모리를 많이 쓰는 VM 과 그 VM들이 올라간 호스트"):
            self.assertFalse(points_back(text), text)

    def test_ordinary_questions_do_not(self):
        # 이 줄들이 무너지면 멀쩡한 목록 질의가 "어떤 VM 말씀이신가요" 로 돌아온다.
        for text in ("전원이 꺼진 VM 목록 알려줘", "VM 목록",
                     "list virtual machines", "데이터스토어 용량 보여줘",
                     "list the VMs that are powered off",
                     "which virtual machines are power-off",
                     "ESXi 호스트 목록이랑 연결 상태 보여줘"):
            self.assertFalse(points_back(text), text)


class TestMemoryIsolation(unittest.TestCase):
    def test_no_conversation_key_means_no_memory(self):
        memory = TurnMemory(mode="session", ttl=60)
        memory.remember("bvx-testvm01", "/api/vcenter/vm")
        self.assertIsNone(memory.recall())

    def test_each_conversation_key_has_its_own_slot(self):
        memory = TurnMemory(mode="global", ttl=60)
        memory.remember("bvx-testvm01", "/api/vcenter/vm")
        self.assertEqual(memory.recall().name, "bvx-testvm01")
        # 다른 대화의 키로 들어오면 아무것도 보이지 않아야 한다.
        memory._slots["mcp-session-id:other"] = memory._slots.pop("global")
        self.assertIsNone(memory.recall())

    def test_global_mode_ignores_the_per_turn_session_header(self):
        # PAIS opens a new MCP session every turn, so mcp-session-id changes
        # every turn. In global mode that header must not become the key --
        # the log read "turn memory global, key mcp-session-id" and
        # "나머지 보여줘" found nothing to continue.
        memory = TurnMemory(mode="global", ttl=60)
        memory._headers = lambda: {"mcp-session-id": "turn-1"}
        memory.remember_rest_page({"op_id": "x", "shown": 3})
        memory._headers = lambda: {"mcp-session-id": "turn-2"}
        self.assertEqual(memory.recall_rest_page().get("shown"), 3)
        self.assertEqual(memory.session_key(), "global")

    def test_expiry(self):
        memory = TurnMemory(mode="global", ttl=0.0)
        memory.remember("bvx-testvm01", "/api/vcenter/vm")
        self.assertIsNone(memory.recall())

    def test_off_remembers_nothing(self):
        memory = TurnMemory(mode="off", ttl=60)
        memory.remember("bvx-testvm01", "/api/vcenter/vm")
        self.assertIsNone(memory.recall())

    def test_resolve_leaves_a_real_name_alone(self):
        memory = TurnMemory(mode="global", ttl=60)
        memory.remember("bvx-testvm01", "/api/vcenter/vm")
        self.assertEqual(resolve_pointer(memory, "vm-web-01", "디스크 목록"),
                         ("vm-web-01", None, False))


class TestTwoTurnSequence(unittest.TestCase):
    def test_second_turn_reaches_the_same_vm(self):
        svc, client = service()
        first = asyncio.run(svc.query(request="virtual machines",
                                      name="bvx-testvm01"))
        self.assertEqual(first.get("resolved_name"), "bvx-testvm01")

        second = asyncio.run(svc.query(request="이 VM 디스크 목록 보여줘"))
        self.assertTrue(second.get("ok"), second)
        self.assertIn("bvx-testvm01", str(second.get("assumed", "")))
        self.assertTrue(any("/hardware/disk" in call for call in client.sent),
                        client.sent)

    def test_pointer_passed_as_name_works_too(self):
        svc, _ = service()
        asyncio.run(svc.query(request="virtual machines", name="bvx-testvm01"))
        out = asyncio.run(svc.query(request="disk list", name="이 VM"))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01")

    def test_nothing_remembered_yet_says_so(self):
        svc, client = service()
        out = asyncio.run(svc.query(request="이 VM 디스크 목록 보여줘"))
        self.assertEqual(out.get("error"), "no_previous_object")
        self.assertTrue(out.get("suggested_reply"))
        self.assertEqual(client.sent, [])

    def test_a_failed_lookup_is_not_remembered(self):
        svc, _ = service()

        async def empty(prepared):
            return 200, [], {}

        svc.client.send = empty
        asyncio.run(svc.query(request="virtual machines", name="no-such-vm"))
        svc.client.send = Client().send
        out = asyncio.run(svc.query(request="이 VM 디스크 목록 보여줘"))
        self.assertEqual(out.get("error"), "no_previous_object")

    def test_ordinary_list_query_is_untouched(self):
        svc, client = service()
        asyncio.run(svc.query(request="virtual machines", name="bvx-testvm01"))
        client.sent.clear()
        out = asyncio.run(svc.query(request="list virtual machines"))
        self.assertTrue(out.get("ok"), out)
        self.assertNotIn("assumed", out)
        self.assertTrue(client.sent[0].endswith("/api/vcenter/vm"), client.sent)


class TestRepeatedGuidance(unittest.TestCase):
    """같은 안내 문구를 턴마다 다시 실어 보내면 대화가 그만큼 빨리 불어난다."""

    def test_the_hint_is_given_once_per_conversation(self):
        svc, _ = service()
        first = asyncio.run(svc.query(request="list virtual machines"))
        second = asyncio.run(svc.query(request="list virtual machines"))
        self.assertIn("refine_hint", first)
        self.assertNotIn("refine_hint", second)
        # 필터 이름 자체는 컬렉션마다 다르므로 계속 준다.
        self.assertIn("available_filters", second)

    def test_without_a_conversation_key_it_is_always_given(self):
        svc, _ = service(mode="off")
        first = asyncio.run(svc.query(request="list virtual machines"))
        second = asyncio.run(svc.query(request="list virtual machines"))
        self.assertIn("refine_hint", first)
        self.assertIn("refine_hint", second)


class TestSessionWeightWarning(unittest.TestCase):
    """대화가 무거워지면 데모 도중에 죽기 전에 미리 말해준다."""

    def test_the_warning_appears_once_after_the_threshold(self):
        svc, _ = service()
        svc.config.session_warn_chars = 1_500
        svc.config.session_warn_turns = 0
        seen = [asyncio.run(svc.query(request="list virtual machines"))
                for _ in range(6)]
        warned = [out for out in seen if "session_note" in out]
        self.assertEqual(len(warned), 1, [list(o) for o in seen])
        self.assertIn("새 세션", warned[0]["session_note"])

    def test_one_question_per_session_mode_says_so_from_the_first_answer(self):
        # 빨간 오류 배너는 플랫폼 것이라 우리가 바꿀 수 없다. 대신 답이 나온
        # 자리에서 미리 안내한다.
        svc, _ = service()
        svc.config.session_warn_chars = 0
        svc.config.session_warn_turns = 1
        out = asyncio.run(svc.query(request="list virtual machines"))
        self.assertIn("NEW SESSION", out["session_note"])

    def test_the_turn_count_warns_before_the_wall(self):
        # 고객이 즉석에서 묻는 자리에서는 대본을 못 짠다. 서버가 벽에 부딪히기
        # 전에 알려주는 것이 유일한 방법이다. 실환경에서 다섯에서 여섯 턴째에
        # 죽는 것을 반복해서 봤다.
        svc, _ = service()
        svc.config.session_warn_chars = 0
        svc.config.session_warn_turns = 4
        seen = [asyncio.run(svc.query(request="list virtual machines"))
                for _ in range(6)]
        warned = [i for i, out in enumerate(seen) if "session_note" in out]
        self.assertEqual(warned, [3])          # 네 번째 턴, 벽 한 턴 전

    def test_it_can_be_turned_off(self):
        svc, _ = service()
        svc.config.session_warn_chars = 0
        svc.config.session_warn_turns = 0
        for _ in range(6):
            out = asyncio.run(svc.query(request="list virtual machines"))
            self.assertNotIn("session_note", out)


class TestFollowUpWithoutAPronoun(unittest.TestCase):
    """지시어조차 없이 이어 묻는 경우. "디스크 목록 보여줘" 한 줄."""

    def _after_first_turn(self):
        svc, client = service()
        asyncio.run(svc.query(request="virtual machines", name="bvx-testvm01"))
        client.sent.clear()
        return svc, client

    def test_bare_subresource_question_reuses_the_last_vm(self):
        svc, client = self._after_first_turn()
        out = asyncio.run(svc.query(request="디스크 목록 보여줘"))
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01")
        self.assertIn("bvx-testvm01", str(out.get("assumed", "")))
        self.assertTrue(any("/hardware/disk" in c for c in client.sent),
                        client.sent)

    def test_a_collection_question_is_not_hijacked(self):
        # 이 줄이 무너지면 "VM 목록 보여줘" 가 VM 한 대의 상세로 바뀐다.
        svc, client = self._after_first_turn()
        out = asyncio.run(svc.query(request="VM 목록 보여줘"))
        self.assertNotIn("assumed", out)
        self.assertNotIn("resolved_name", out)
        self.assertTrue(client.sent[0].endswith("/api/vcenter/vm"), client.sent)

    def test_a_named_object_in_the_sentence_wins(self):
        svc, _ = self._after_first_turn()
        out = asyncio.run(svc.query(request="vm-web-01 디스크 목록"))
        self.assertNotIn("assumed", out)

    def test_a_fleet_question_is_not_hijacked(self):
        svc, _ = self._after_first_turn()
        out = asyncio.run(svc.query(request="전체 VM 디스크 목록"))
        self.assertNotIn("assumed", out)

    def test_nothing_remembered_leaves_the_query_alone(self):
        svc, _ = service()
        out = asyncio.run(svc.query(request="디스크 목록 보여줘"))
        self.assertNotIn("assumed", out)
        self.assertNotIn("resolved_name", out)

    def test_a_filtered_collection_question_is_not_hijacked(self):
        # "켜져 있는 VM만 골라서" 는 하위 항목 단어(cpu)를 갖고 있지만
        # 한 대의 이야기가 아니다. 이 줄이 무너지면 목록이 상세로 바뀐다.
        svc, _ = self._after_first_turn()
        out = asyncio.run(svc.query(
            request="켜져 있는 VM만 골라서 이름이랑 CPU 개수를 표로 정리해줘"))
        self.assertNotIn("assumed", out)

    def test_collection_naming(self):
        for text in ("VM 목록 보여줘", "켜져 있는 VM만 골라줘",
                     "list virtual machines", "가상머신 목록",
                     "메모리를 가장 많이 할당받은 VM 5개는?"):
            self.assertTrue(names_the_collection(text, "vm"), text)
        for text in ("VMware Tools 상태는?", "디스크 목록 보여줘",
                     "네트워크 어댑터 설정", "전원 상태 알려줘", "IP 주소 알려줘"):
            self.assertFalse(names_the_collection(text, "vm"), text)

    def test_helpers(self):
        self.assertTrue(mentions_a_name("bvx-testvm01의 전원 상태"))
        self.assertFalse(mentions_a_name("디스크 목록 보여줘"))
        self.assertTrue(asks_about_everything("전체 VM 디스크"))
        self.assertFalse(asks_about_everything("디스크 목록 보여줘"))


if __name__ == "__main__":
    unittest.main()


class TestASubjectLessConditionContinuesTheList(unittest.TestCase):
    """주어 없이 조건만 말한 후속 질문이 직전 목록에 걸린다.

    "데이터스토어 여유 공간 보여줘" 다음의 "여유 공간이 80% 미만인 게 있어?"
    에는 무엇을 볼지가 없어서 아무 오퍼레이션에도 안 걸렸고, no_match 로
    끝났다. 모델은 앞 턴의 표를 보고 스스로 "없습니다" 라고 답했다 -- 20%,
    40%, 80% 어느 상한에도 0개였다. 비율 열이 그 표에 없었으니 판단할
    근거조차 없었다.
    """

    def setUp(self):
        import demo_dryrun as D
        self.svc = D.build()

    def _ask(self, request):
        from vcenter_mcp.tools import slim_result
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def _rows(self, out):
        table = (out.get("data") or {}).get("table") or ""
        return [line for line in table.split("\n")[2:] if line.strip()]

    def test_the_follow_up_answers_from_the_same_collection(self):
        self._ask("데이터스토어 여유 공간 보여줘")
        out = self._ask("여유 공간이 20% 미만인 게 있어?")
        self.assertNotIn("error", out, out)
        self.assertIn("free_pct", (out.get("data") or {}).get("columns") or [])

    def test_a_tighter_bound_keeps_fewer_rows(self):
        self._ask("데이터스토어 여유 공간 보여줘")
        loose = self._rows(self._ask("여유 공간이 80% 미만인 게 있어?"))
        self._ask("데이터스토어 여유 공간 보여줘")
        tight = self._rows(self._ask("여유 공간이 20% 미만인 게 있어?"))
        self.assertGreater(len(loose), len(tight),
                           "상한을 낮췄는데 행 수가 줄지 않았다")

    def test_an_unrelated_sentence_is_not_sent_to_the_last_list(self):
        # 조건을 말하는 문장일 때만 되살린다.
        self._ask("데이터스토어 여유 공간 보여줘")
        out = self._ask("오늘 날씨 어때?")
        self.assertIn("error", out, out)


class TestTheContextBox(unittest.TestCase):
    """W-779 step 2: what the memory wrote goes to the box the gateway set around the call (turn_memory.ContextBox); with no
    box the memory behaves as it did."""

    def setUp(self):
        self.mem = TurnMemory(mode="global")
        self.box = ContextBox()
        self.token = CONTEXT_BOX.set(self.box)

    def tearDown(self):
        CONTEXT_BOX.reset(self.token)

    def slot(self, target=""):
        return self.box.out[target]

    def test_the_fields_are_the_remembered_ones(self):
        # A field added to Remembered and left out of FOLLOW_FIELDS would never reach the ledger: this fails first.
        import dataclasses
        self.assertEqual({f.name for f in dataclasses.fields(Remembered)} - {"at"}, set(FOLLOW_FIELDS))
        self.assertEqual(len(FOLLOW_FIELDS), 22)                  # rest_aside: #982 F-4, named: #1178
        self.assertEqual(len(set(FOLLOW_FIELDS)), 22)

    def test_every_writer_hands_its_slot_over(self):
        # The twelve methods that write the memory, each from an empty box.
        mem = self.mem
        writers = (
            ("remember", lambda: mem.remember("esx08", "/api/vcenter/host", "host-8"), ("name", "esx08")),
            ("said_before", lambda: mem.said_before("tag-1"), ("said", ["tag-1"])),
            ("remember_fleet", lambda: mem.remember_fleet("vm_tools", 15), ("fleet_shown", 15)),
            ("remember_unpaged", lambda: mem.remember_unpaged("좁혀 물어 주세요"), ("no_more_hint", "좁혀 물어 주세요")),
            ("remember_kb", lambda: mem.remember_kb("376425", {"kb_id": "376425", "section": 2}), ("last_kb", "376425")),
            ("forget_kb_page", lambda: mem.forget_kb_page("문서의 끝이 아닙니다"), ("no_more_hint", "문서의 끝이 아닙니다")),
            ("remember_fleet_request", lambda: mem.remember_fleet_request("Tools 가 안 도는", {"top": 5}),
             ("fleet_request", "Tools 가 안 도는")),
            ("remember_rest_page", lambda: mem.remember_rest_page({"op_id": "list_vm", "shown": 15}),
             ("rest_page", {"op_id": "list_vm", "shown": 15})),
            ("remember_last_list", lambda: mem.remember_last_list("list_datastore"), ("last_list", "list_datastore")),
            ("account", lambda: mem.account(1200), ("sent_chars", 1200)),
            ("forget_kb", lambda: mem.forget_kb(), ("last_kb", "")),
            ("remember_question", lambda: mem.remember_question("VM 목록 보여줘", 1000.0, "없음", "원인"),
             ("last_question", "VM 목록 보여줘")),
        )
        for name, write, (field, value) in writers:
            with self.subTest(name):
                self.box.out.clear()
                write()
                self.assertIn("", self.box.out, f"{name} did not publish")
                self.assertEqual(self.slot()[field], value)
                self.assertEqual(set(self.slot()), set(FOLLOW_FIELDS))

    def test_a_slot_is_a_copy_and_plain_data(self):
        import json
        self.mem.remember_kb("376425", {"kb_id": "376425", "section": 2})
        self.mem.said_before("a")
        published = self.slot()
        json.dumps(published)                                  # the ledger stores it as JSON
        self.mem.remember_kb("500001", {"kb_id": "500001", "section": 9})
        self.mem.said_before("b")
        self.assertEqual(published["kb_page"], {"kb_id": "376425", "section": 2})   # not changed by the next write
        self.assertEqual(published["said"], ["a"])
        self.assertEqual(self.slot()["said"], ["a", "b"])                           # a set, sorted, as a list

    def test_a_copy_publishes_under_its_own_target(self):
        copy = TurnMemory(mode="global", target="ks-vcs7")
        copy.remember_kb("111111")
        self.mem.remember_kb("222222")
        self.assertEqual(self.box.out["ks-vcs7"]["last_kb"], "111111")
        self.assertEqual(self.box.out[""]["last_kb"], "222222")

    def test_no_box_changes_nothing(self):
        CONTEXT_BOX.reset(self.token)
        try:
            mem = TurnMemory(mode="global")
            mem.remember_kb("376425")
            mem.remember_rest_page({"op_id": "list_vm"})
            mem.account(10)
            self.assertEqual(mem.recall_kb(), "376425")
            self.assertEqual(mem.recall_rest_page(), {"op_id": "list_vm"})
            self.assertEqual(self.box.out, {})                  # the box of this case was not set meanwhile
            self.assertIsNone(CONTEXT_BOX.get())
        finally:
            self.token = CONTEXT_BOX.set(self.box)

    def test_a_box_that_fails_does_not_fail_the_answer(self):
        from unittest import mock
        with mock.patch.object(Remembered, "follow", side_effect=RuntimeError("boom")):
            self.mem.remember_kb("376425")
        self.assertEqual(self.mem.recall_kb(), "376425")
        self.assertEqual(self.box.out, {})

    def test_off_mode_and_no_key_publish_nothing(self):
        TurnMemory(mode="off").remember_kb("376425")
        TurnMemory(mode="session").remember_kb("376425")        # no per-conversation header: nothing stored
        self.assertEqual(self.box.out, {})

    def test_the_box_is_seen_inside_a_task_and_an_in_memory_client(self):
        # The gateway sets the box before it calls; a task started inside the call copies the context and still points at
        # the same box object (the design's 7th point: it must be visible through the in-memory transport too).
        from fastmcp import Client, FastMCP
        server = FastMCP("probe")
        mem = TurnMemory(mode="global", target="copy")

        @server.tool
        async def ask(request: str) -> str:
            mem.remember_kb("333333")
            return "ok"

        async def go():
            async with Client(server) as client:
                await client.call_tool("ask", {"request": "q"})
        asyncio.run(go())
        self.assertEqual(self.box.out["copy"]["last_kb"], "333333")



class TestTheShadowComparison(unittest.TestCase):
    """W-779 step 3: with a shadow box the read methods compare what they return with what the ledger holds (the seed) and
    leave the result in box.compared. What they return does not change."""

    READS = (
        ("doc", "recall_kb", lambda m: m.recall_kb()),
        ("doc", "recall_kb_page", lambda m: m.recall_kb_page()),
        ("doc", "finished_document", lambda m: m.finished_document()),
        ("rest", "recall_rest_page", lambda m: m.recall_rest_page()),
        ("rest", "recall_last_list", lambda m: m.recall_last_list()),
        ("rest", "recall_no_more_hint", lambda m: m.recall_no_more_hint()),
        ("fleet", "recall_fleet", lambda m: m.recall_fleet()),
        ("fleet", "recall_fleet_shown", lambda m: m.recall_fleet_shown()),
        ("fleet", "recall_fleet_request", lambda m: m.recall_fleet_request()),
        ("fleet", "recall_fleet_args", lambda m: m.recall_fleet_args()),
        ("notes", "turns_so_far", lambda m: m.turns_so_far()),
        ("question", "recall_question", lambda m: m.recall_question()),
        ("object", "recall", lambda m: (lambda r: (r.name, r.collection, r.identifier) if r else None)(m.recall())),
    )

    def setUp(self):
        self.tokens = []

    def tearDown(self):
        for token in reversed(self.tokens):
            CONTEXT_BOX.reset(token)

    def box(self, seed=None, shadow=True):
        box = ContextBox(seed, shadow=shadow)
        self.tokens.append(CONTEXT_BOX.set(box))
        return box

    def written(self, mem):
        """What the ledger would hold after the calls that wrote mem: the follow of its slot, with a time."""
        import time
        box = self.box()
        mem.remember("esx08", "/api/vcenter/host", "host-8")
        mem.remember_kb("376425", {"kb_id": "376425", "section": 2})
        mem.remember_fleet("vm_tools", 15)
        mem.remember_fleet_request("Tools 가 안 도는", {"top": 5})
        mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
        mem.remember_last_list("list_vm")
        mem.account(1200)
        mem.remember_question("VM 목록 보여줘", 1000.0, "", "")
        CONTEXT_BOX.reset(self.tokens.pop())
        return {t: {"ts": time.time(), "slot": slot} for t, slot in box.out.items()}

    def read_all(self, mem):
        return [(method, read(mem)) for _, method, read in self.READS]

    def test_what_the_reads_return_does_not_change(self):
        mem = TurnMemory(mode="global")
        seed = self.written(mem)
        plain = self.read_all(mem)                              # no box
        self.box(seed, shadow=True)
        self.assertEqual(self.read_all(mem), plain)
        self.box({}, shadow=True)                               # a seed that disagrees with everything
        self.assertEqual(self.read_all(mem), plain)

    def test_a_ledger_that_follows_agrees_on_every_read(self):
        mem = TurnMemory(mode="global")
        seed = self.written(mem)
        box = self.box(seed)
        self.read_all(mem)
        self.assertEqual(len(box.compared), len(self.READS))
        self.assertEqual([c for c in box.compared if not c[3]], [])
        self.assertEqual({(c[1], c[2]) for c in box.compared}, {(g, m) for g, m, _ in self.READS})
        self.assertEqual({c[0] for c in box.compared}, {""})

    def test_the_thirteen_reads_are_in_six_groups(self):
        self.assertEqual({g for g, _, _ in self.READS}, set(turn_memory.SHADOW_GROUPS))
        fields = [f for names in turn_memory.SHADOW_GROUPS.values() for f in names]
        self.assertEqual(sorted(fields), sorted(FOLLOW_FIELDS))     # every field of a slot is in one group

    def test_a_ledger_without_a_row_is_a_difference_for_what_the_product_holds(self):
        mem = TurnMemory(mode="global")
        self.written(mem)
        box = self.box({})
        mem.recall_kb()
        mem.recall_fleet_shown()
        mem.recall()
        found = {c[2]: c for c in box.compared}
        self.assertFalse(found["recall_kb"][3])
        self.assertEqual((found["recall_kb"][4], found["recall_kb"][5]), ("376425", ""))
        self.assertEqual(found["recall_kb"][6], None)           # no row: no age
        self.assertEqual((found["recall_fleet_shown"][4], found["recall_fleet_shown"][5]), (mem.recall_fleet_shown(), 0))
        self.assertFalse(found["recall"][3])

    def test_an_answer_the_user_never_got_shows_as_a_difference(self):
        # The gateway dropped the answer that wrote last_kb: the ledger kept the row of the one before.
        mem = TurnMemory(mode="global")
        seed = self.written(mem)
        seed[""]["slot"] = dict(seed[""]["slot"], last_kb="111111")
        box = self.box(seed)
        mem.recall_kb()
        mem.recall_last_list()
        by = {c[2]: c for c in box.compared}
        self.assertFalse(by["recall_kb"][3])
        self.assertEqual((by["recall_kb"][4], by["recall_kb"][5]), ("376425", "111111"))
        self.assertTrue(by["recall_last_list"][3])

    def test_a_row_older_than_the_ttl_counts_as_nothing(self):
        import time
        mem = TurnMemory(mode="global", ttl=600)
        seed = self.written(mem)
        seed[""]["ts"] = time.time() - 700
        with mem._lock:
            for slot in mem._slots.values():
                slot.at = time.time() - 700                     # the product's own memory is as old
        box = self.box(seed)
        self.assertEqual(mem.recall_kb(), "")
        self.assertTrue(box.compared[0][3])                     # both empty: they agree
        self.assertIsNone(box.compared[0][6])

    def test_an_old_row_is_still_compared_by_the_readers_that_do_not_expire(self):
        # QA P2-1 of #985: the readers of a list page do not drop an old slot, so an old row is not "nothing" for them.
        import time
        mem = TurnMemory(mode="global", ttl=600)
        seed = self.written(mem)
        for entry in seed.values():
            entry["ts"] = time.time() - 700
        with mem._lock:
            for held in mem._slots.values():
                held.at = time.time() - 700
        box = self.box(seed)
        self.assertEqual(mem.recall_rest_page(), {"op_id": "list_vm", "shown": 15})
        self.assertEqual(mem.recall_kb(), "")                   # this reader drops the old slot first
        by = {c[2]: c for c in box.compared}
        self.assertTrue(by["recall_rest_page"][3])
        self.assertIsNotNone(by["recall_rest_page"][6])         # the row was taken, whatever its age
        self.assertTrue(by["recall_kb"][3])
        self.assertIsNone(by["recall_kb"][6])                   # for this one an old row is nothing

    def test_a_write_in_the_same_call_ends_the_comparing(self):
        mem = TurnMemory(mode="global")
        box = self.box({})
        mem.recall_kb()
        self.assertEqual(len(box.compared), 1)
        mem.remember_kb("376425")
        mem.recall_kb()
        mem.recall_fleet()
        self.assertEqual(len(box.compared), 1)                  # what the call wrote differs from the seed by itself

    def test_nothing_is_compared_without_the_shadow(self):
        mem = TurnMemory(mode="global")
        seed = self.written(mem)
        box = self.box(seed, shadow=False)
        self.read_all(mem)
        self.assertEqual(box.compared, [])
        CONTEXT_BOX.reset(self.tokens.pop())
        self.assertEqual(self.read_all(mem)[0][0], "recall_kb")   # no box at all: reads as before

    def test_each_target_compares_with_its_own_row(self):
        main, copy = TurnMemory(mode="global"), TurnMemory(mode="global", target="ks-vcs7")
        box = self.box()
        main.remember_kb("222222")
        copy.remember_kb("111111")
        import time
        seed = {t: {"ts": time.time(), "slot": s} for t, s in box.out.items()}
        CONTEXT_BOX.reset(self.tokens.pop())
        box = self.box(seed)
        main.recall_kb()
        copy.recall_kb()
        self.assertEqual([(c[0], c[3]) for c in box.compared], [("", True), ("ks-vcs7", True)])

    def test_a_comparison_that_fails_does_not_fail_the_read(self):
        mem = TurnMemory(mode="global")
        self.written(mem)
        plain_page = mem.recall_kb_page()
        box = self.box({"": {"ts": "not a time", "slot": 5}})
        self.assertEqual(mem.recall_kb(), "376425")
        self.assertEqual(mem.recall_kb_page(), plain_page)
        self.assertEqual(box.compared, [])


class LedgerReadCase(unittest.TestCase):
    """Helpers of the cases that read a group from the ledger: a box with a seed row, and a seed row."""

    def setUp(self):
        self.tokens = []

    def tearDown(self):
        for token in reversed(self.tokens):
            CONTEXT_BOX.reset(token)

    def box(self, seed=None, read=("doc",), shadow=False):
        box = ContextBox(seed, shadow=shadow, read=read)
        self.tokens.append(CONTEXT_BOX.set(box))
        return box

    def row(self, ts=None, **fields):
        import time
        base = {"name": "", "collection": "", "identifier": "", "last_list": "", "said": [], "sent_chars": 0, "turns": 0,
                "last_kb": "", "last_was_kb": False, "kb_page": {}, "last_fleet": "", "fleet_shown": 0,
                "fleet_request": "", "fleet_args": {}, "rest_page": {}, "no_more_hint": "",
                "last_question": "", "question_at": 0.0, "solution_reply": "", "why_reply": ""}
        base.update(fields)
        return {"": {"ts": time.time() if ts is None else ts, "slot": base}}


class TestReadingTheDocumentGroupFromTheLedger(LedgerReadCase):
    """W-779 step 4, group doc: with a box that reads the group, the product answers from what the ledger holds -- what the
    user was shown -- not from its own slot. What an answer wrote that never reached the user is gone on the next call."""

    def test_the_ledgers_document_is_what_the_product_reads(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")                                 # an answer the user never got
        self.box(self.row(last_kb="376425", last_was_kb=True, kb_page={"kb_id": "376425", "section": 2}))
        self.assertEqual(mem.recall_kb(), "376425")
        self.assertEqual(mem.recall_kb_page(), {"kb_id": "376425", "section": 2})
        self.assertEqual(mem.finished_document(), "")             # a page is open: not a finished document

    def test_a_product_that_started_again_reads_the_ledgers_document(self):
        mem = TurnMemory(mode="global")                           # nothing of its own
        self.box(self.row(last_kb="376425", last_was_kb=True))
        self.assertEqual(mem.recall_kb(), "376425")
        self.assertEqual(mem.finished_document(), "376425")

    def test_no_row_means_no_document(self):
        mem = TurnMemory(mode="global", ttl=600)
        mem.remember_kb("500009", {"kb_id": "500009", "section": 1})
        self.box({})
        self.assertEqual((mem.recall_kb(), mem.recall_kb_page(), mem.finished_document()), ("", {}, ""))

    def test_an_old_row_is_read_the_way_the_product_reads_an_old_slot_of_its_own(self):
        # QA P2-1 of #986: "나머지" after 700 s continued with the switch off and ended with it on. The product's TTL is not
        # applied to the row: recall_kb drops what is older, the readers of the page and of a finished document do not.
        import time
        page = {"kb_id": "376425", "section": 2}
        own = TurnMemory(mode="global", ttl=600)
        own.remember_kb("376425", page)
        with own._lock:
            for held in own._slots.values():
                held.at -= 700
        expected = (own.recall_kb_page(), own.finished_document(), own.recall_kb())
        self.assertEqual(expected, (page, "", ""))
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 700, last_kb="376425", last_was_kb=True, kb_page=page))
        self.assertEqual((mem.recall_kb_page(), mem.finished_document(), mem.recall_kb()), expected)

    def test_what_is_read_is_a_copy_of_the_row(self):
        mem = TurnMemory(mode="global")
        box = self.box(self.row(last_kb="376425", last_was_kb=True, kb_page={"kb_id": "376425", "parts": [1]}))
        mem.recall_kb()
        with mem._lock:
            mem._slots["global"].kb_page["parts"].append(2)
        self.assertEqual(box.seed[""]["slot"]["kb_page"]["parts"], [1])

    def test_the_groups_not_asked_for_keep_the_products_own_values(self):
        mem = TurnMemory(mode="global")
        mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
        mem.remember_fleet("vm_tools", 15)
        mem.remember("esx08", "/api/vcenter/host", "host-8")
        mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
        self.box(self.row(last_kb="376425", rest_page={"op_id": "other"}))
        self.assertEqual(mem.recall_kb(), "376425")
        self.assertEqual(mem.recall_rest_page(), {"op_id": "list_vm", "shown": 15})   # rest is not read from the ledger
        self.assertEqual(mem.recall().name, "esx08")

    def test_what_this_call_writes_is_read_back_and_handed_over(self):
        mem = TurnMemory(mode="global")
        box = self.box(self.row(last_kb="376425", last_was_kb=True))
        self.assertEqual(mem.recall_kb(), "376425")
        mem.remember_kb("500009")
        self.assertEqual(mem.recall_kb(), "500009")               # the same call reads its own write, not the seed again
        self.assertEqual(box.out[""]["last_kb"], "500009")

    def test_a_question_of_the_gateways_own_is_read_over_again_afterwards(self):
        mem = TurnMemory(mode="global")
        box = self.box(self.row(last_kb="111111", last_was_kb=True))
        mem.remember_kb("222222")                                 # the call's own write: in the box, and in the slot
        self.assertEqual(mem.recall_kb(), "222222")
        inner = ContextBox(box.seed, read=("doc",))               # the gateway's own question has a box of its own
        token = CONTEXT_BOX.set(inner)
        mem.remember_kb("999999")                                 # ... and what it wrote to the slot is dropped
        CONTEXT_BOX.reset(token)
        box.epoch += 1                                            # follow_call ended
        self.assertEqual(mem.recall_kb(), "222222")               # the call's own writes, not the dropped one

    def test_the_shadow_leaves_out_what_is_read(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        mem.remember_rest_page({"op_id": "list_vm"})
        box = self.box(self.row(last_kb="376425"), shadow=True)
        mem.recall_kb()
        mem.recall_rest_page()
        self.assertEqual([c[2] for c in box.compared], ["recall_rest_page"])

    def test_no_group_to_read_leaves_the_product_alone(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        self.box(self.row(last_kb="376425"), read=())
        self.assertEqual(mem.recall_kb(), "500009")

    def test_a_box_that_cannot_be_read_does_not_fail_the_answer(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        self.box({"": {"ts": "x", "slot": 5}})
        self.assertEqual(mem.recall_kb(), "500009")               # the row cannot be read: the product answers as it did
        self.box({"": None})
        self.assertEqual(mem.recall_kb(), "")                     # no row at all: the ledger has nothing

    def test_a_copy_reads_its_own_row(self):
        main, copy = TurnMemory(mode="global"), TurnMemory(mode="global", target="ks-vcs7")
        seed = self.row(last_kb="222222")
        seed["ks-vcs7"] = self.row(last_kb="111111")[""]
        self.box(seed)
        self.assertEqual((main.recall_kb(), copy.recall_kb()), ("222222", "111111"))


class TestReadingTheRestGroupFromTheLedger(LedgerReadCase):
    """Group rest: rest_page, last_list and no_more_hint come from the ledger; the other groups stay the product's own."""

    def box(self, seed=None, read=("rest",), shadow=False):
        return super().box(seed, read, shadow)

    def test_the_ledgers_list_is_what_the_product_continues(self):
        mem = TurnMemory(mode="global")
        mem.remember_rest_page({"op_id": "list_dropped", "shown": 5})         # a page the user never saw
        mem.remember_last_list("list_dropped")
        self.box(self.row(rest_page={"op_id": "list_vm", "shown": 15}, last_list="list_vm", no_more_hint=""))
        self.assertEqual(mem.recall_rest_page(), {"op_id": "list_vm", "shown": 15})
        self.assertEqual(mem.recall_last_list(), "list_vm")
        self.assertEqual(mem.recall_no_more_hint(), "")

    def test_a_product_that_started_again_reads_the_ledgers_hint(self):
        mem = TurnMemory(mode="global")
        self.box(self.row(no_more_hint="좁혀 물어 주세요"))
        self.assertEqual(mem.recall_no_more_hint(), "좁혀 물어 주세요")

    def test_no_row_means_no_list(self):
        mem = TurnMemory(mode="global", ttl=600)
        mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
        mem.remember_last_list("list_vm")
        self.box({})
        self.assertEqual((mem.recall_rest_page(), mem.recall_last_list(), mem.recall_no_more_hint()), ({}, "", ""))

    def test_an_old_row_is_read_the_way_the_product_reads_an_old_slot_of_its_own(self):
        import time
        page = {"op_id": "list_vm", "shown": 15}
        own = TurnMemory(mode="global", ttl=600)
        own.remember_rest_page(page)
        own.remember_last_list("list_vm")
        with own._lock:
            for held in own._slots.values():
                held.at -= 700
        expected = (own.recall_rest_page(), own.recall_last_list(), own.recall_no_more_hint())
        self.assertEqual(expected, (page, "list_vm", ""))              # nothing in the product expires a list on reading
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 700, rest_page=page, last_list="list_vm"))
        self.assertEqual((mem.recall_rest_page(), mem.recall_last_list(), mem.recall_no_more_hint()), expected)

    def test_the_document_group_is_not_read_from_the_ledger_here(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
        self.box(self.row(last_kb="376425", rest_page={"op_id": "other"}))
        self.assertEqual(mem.recall_kb(), "500009")
        self.assertEqual(mem.recall_rest_page(), {"op_id": "other"})

    def test_the_groups_together(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        mem.remember_rest_page({"op_id": "dropped"})
        self.box(self.row(last_kb="376425", rest_page={"op_id": "other"}), read=("doc", "rest"))
        self.assertEqual((mem.recall_kb(), mem.recall_rest_page()), ("376425", {"op_id": "other"}))


class TestReadingTheFleetGroupFromTheLedger(LedgerReadCase):
    """Group fleet: last_fleet, fleet_shown, fleet_request and fleet_args -- the whole-environment table "나머지" and "정렬해서
    20개만" continue -- come from the ledger; the other groups stay the product's own."""

    ARGS = {"sort": "memory_size_MiB:desc", "select": "name,power_state", "top": 20, "also": "", "skip": []}

    def box(self, seed=None, read=("fleet",), shadow=False):
        return super().box(seed, read, shadow)

    def own(self, key="vm_all", shown=15, request="전체 VM 보여줘", args=None):
        mem = TurnMemory(mode="global")
        mem.remember_fleet(key)
        mem.remember_fleet_request(request, self.ARGS if args is None else args)
        mem.remember_fleet(key, shown=shown)
        return mem

    def test_the_ledgers_table_is_what_the_product_continues(self):
        mem = self.own("vm_dropped", 5, "버린 표")                    # a table the user never saw
        self.box(self.row(last_fleet="vm_all", fleet_shown=15, fleet_request="전체 VM 보여줘", fleet_args=self.ARGS))
        self.assertEqual((mem.recall_fleet_shown(), mem.recall_fleet_request(), mem.recall_fleet_args()),
                         (15, "전체 VM 보여줘", self.ARGS))
        self.assertEqual(mem.recall_fleet(), "vm_all")

    def test_a_product_that_started_again_reads_the_ledgers_table(self):
        mem = TurnMemory(mode="global")
        self.box(self.row(last_fleet="vm_all", fleet_shown=15, fleet_request="전체 VM 보여줘", fleet_args=self.ARGS))
        self.assertEqual((mem.recall_fleet(), mem.recall_fleet_shown(), mem.recall_fleet_args()), ("vm_all", 15, self.ARGS))

    def test_no_row_means_no_table(self):
        mem = self.own()
        self.box({})
        self.assertEqual((mem.recall_fleet(), mem.recall_fleet_shown(), mem.recall_fleet_request(), mem.recall_fleet_args()),
                         ("", 0, "", {}))

    def test_an_old_row_is_read_the_way_the_product_reads_an_old_slot_of_its_own(self):
        # recall_fleet drops a slot older than the TTL before it reads; the others read what is there. Same order, same answers.
        import time

        def ask(mem):
            return (mem.recall_fleet_shown(), mem.recall_fleet_request(), mem.recall_fleet(), mem.recall_fleet_shown(),
                    mem.recall_fleet_request())

        own = TurnMemory(mode="global", ttl=600)
        own.remember_fleet("vm_all")
        own.remember_fleet_request("전체 VM 보여줘", self.ARGS)
        own.remember_fleet("vm_all", shown=15)
        with own._lock:
            for held in own._slots.values():
                held.at -= 700
        expected = ask(own)
        self.assertEqual(expected, (15, "전체 VM 보여줘", "", 0, ""))
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 700, last_fleet="vm_all", fleet_shown=15, fleet_request="전체 VM 보여줘",
                          fleet_args=self.ARGS))
        self.assertEqual(ask(mem), expected)

    def test_the_other_groups_are_not_read_from_the_ledger_here(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
        self.box(self.row(last_kb="376425", rest_page={"op_id": "other"}, last_fleet="vm_all", fleet_shown=15))
        self.assertEqual(mem.recall_kb(), "500009")
        self.assertEqual(mem.recall_rest_page(), {"op_id": "list_vm", "shown": 15})
        self.assertEqual(mem.recall_fleet_shown(), 15)

    def test_a_list_page_the_user_never_saw_does_not_reset_the_table_page(self):
        # remember_rest_page of a dropped answer sets fleet_shown to 0 in the product's slot; the table the user was shown
        # is still at 15 in the ledger row.
        mem = self.own("vm_all", 15)
        mem.remember_rest_page({"op_id": "list_dropped", "shown": 5})
        self.assertEqual(mem.recall_fleet_shown(), 0)                       # as the product alone remembers it
        self.box(self.row(last_fleet="vm_all", fleet_shown=15, fleet_request="전체 VM 보여줘"))
        self.assertEqual(mem.recall_fleet_shown(), 15)
        self.assertEqual(mem.recall_rest_page(), {"op_id": "list_dropped", "shown": 5})    # rest is not read here

    def test_the_groups_together(self):
        mem = self.own("vm_dropped", 5)
        mem.remember_kb("500009")
        mem.remember_rest_page({"op_id": "dropped"})
        self.box(self.row(last_kb="376425", rest_page={"op_id": "other"}, last_fleet="vm_all", fleet_shown=15),
                 read=("doc", "rest", "fleet"))
        self.assertEqual((mem.recall_kb(), mem.recall_rest_page(), mem.recall_fleet_shown()),
                         ("376425", {"op_id": "other"}, 15))

    def test_what_this_call_writes_is_read_back(self):
        mem = TurnMemory(mode="global")
        box = self.box(self.row(last_fleet="vm_old", fleet_shown=3))
        mem.remember_fleet("vm_all")
        mem.remember_fleet("vm_all", shown=15)
        self.assertEqual((mem.recall_fleet(), mem.recall_fleet_shown()), ("vm_all", 15))
        self.assertEqual(box.out[""]["fleet_shown"], 15)

    def test_a_copy_reads_its_own_row(self):
        mem, copy = TurnMemory(mode="global"), TurnMemory(mode="global", target="ks-vcs7")
        seed = self.row(last_fleet="vm_all", fleet_shown=15)
        seed["ks-vcs7"] = {"ts": seed[""]["ts"], "slot": {**seed[""]["slot"], "fleet_shown": 40}}
        self.box(seed)
        self.assertEqual((mem.recall_fleet_shown(), copy.recall_fleet_shown()), (15, 40))


class TestReadingTheObjectGroupFromTheLedger(LedgerReadCase):
    """Group object: name, collection and identifier -- the VM "이 VM 사양" and "그 VM" point at -- come from the ledger; the
    other groups stay the product's own."""

    VM = "/api/vcenter/vm"

    def box(self, seed=None, read=("object",), shadow=False):
        return super().box(seed, read, shadow)

    def test_the_ledgers_object_is_what_the_product_recalls(self):
        mem = TurnMemory(mode="global")
        mem.remember("vm-dropped", self.VM, "vm-9")                           # an object the user never saw
        self.box(self.row(name="bvx-testvm01", collection=self.VM, identifier="vm-1"))
        found = mem.recall()
        self.assertEqual((found.name, found.collection, found.identifier), ("bvx-testvm01", self.VM, "vm-1"))

    def test_a_product_that_started_again_reads_the_ledgers_object(self):
        mem = TurnMemory(mode="global")
        self.box(self.row(name="bvx-testvm01", collection=self.VM, identifier="vm-1"))
        self.assertEqual(mem.recall().name, "bvx-testvm01")

    def test_no_row_means_no_object(self):
        mem = TurnMemory(mode="global")
        mem.remember("bvx-testvm01", self.VM, "vm-1")
        self.box({})
        self.assertIsNone(mem.recall())

    def test_a_row_without_an_object_means_none(self):
        mem = TurnMemory(mode="global")
        mem.remember("vm-dropped", self.VM, "vm-9")
        self.box(self.row(last_kb="376425"))                                 # the user's last answer named no object
        self.assertIsNone(mem.recall())

    def test_an_old_row_is_read_the_way_the_product_reads_an_old_slot_of_its_own(self):
        import time
        own = TurnMemory(mode="global", ttl=600)
        own.remember("bvx-testvm01", self.VM, "vm-1")
        with own._lock:
            for held in own._slots.values():
                held.at -= 700
        self.assertIsNone(own.recall())                                      # recall drops a slot older than the TTL
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 700, name="bvx-testvm01", collection=self.VM, identifier="vm-1"))
        self.assertIsNone(mem.recall())

    def test_a_row_inside_the_ttl_is_read(self):
        import time
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 300, name="bvx-testvm01", collection=self.VM, identifier="vm-1"))
        self.assertEqual(mem.recall().name, "bvx-testvm01")

    def test_the_other_groups_are_not_read_from_the_ledger_here(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        self.box(self.row(last_kb="376425", name="bvx-testvm01", collection=self.VM, identifier="vm-1"))
        self.assertEqual(mem.recall_kb(), "500009")
        self.assertEqual(mem.recall().name, "bvx-testvm01")

    def test_an_object_remembered_in_a_dropped_answer_is_not_the_one_pointed_at(self):
        # The product alone would point "이 VM" at the dropped answer's VM; the ledger row has the one the user saw.
        mem = TurnMemory(mode="global")
        mem.remember("bvx-testvm01", self.VM, "vm-1")
        mem.remember("vm-dropped", self.VM, "vm-9")
        self.assertEqual(mem.recall().name, "vm-dropped")
        self.box(self.row(name="bvx-testvm01", collection=self.VM, identifier="vm-1"))
        self.assertEqual(mem.recall().name, "bvx-testvm01")

    def test_remember_still_clears_the_groups_that_are_not_read(self):
        # remember() makes the slot again, as in the product alone: what the groups not read held is gone. Reading them
        # from the row brings them back.
        for read, expected in ((("object",), ""), (("object", "doc"), "376425")):
            with self.subTest(read):
                mem = TurnMemory(mode="global")
                mem.remember_kb("376425")
                mem.remember("vm-dropped", self.VM, "vm-9")
                self.box(self.row(last_kb="376425", name="bvx-testvm01", collection=self.VM, identifier="vm-1"), read=read)
                self.assertEqual(mem.recall_kb(), expected)

    def test_what_this_call_writes_is_read_back(self):
        mem = TurnMemory(mode="global")
        box = self.box(self.row(name="old-vm", collection=self.VM, identifier="vm-0"))
        mem.remember("bvx-testvm01", self.VM, "vm-1")
        self.assertEqual(mem.recall().name, "bvx-testvm01")
        self.assertEqual(box.out[""]["name"], "bvx-testvm01")

    def test_a_copy_reads_its_own_row(self):
        mem, copy = TurnMemory(mode="global"), TurnMemory(mode="global", target="ks-vcs7")
        seed = self.row(name="bvx-testvm01", collection=self.VM, identifier="vm-1")
        seed["ks-vcs7"] = {"ts": seed[""]["ts"], "slot": {**seed[""]["slot"], "name": "ks-copy-vm"}}
        self.box(seed)
        self.assertEqual((mem.recall().name, copy.recall().name), ("bvx-testvm01", "ks-copy-vm"))


class TestReadingTheNotesGroupFromTheLedger(LedgerReadCase):
    """Group notes: the notes already sent (said), the characters sent so far and the turns accounted for come from the
    ledger, which holds what reached the user; the other groups stay the product's own."""

    VM = "/api/vcenter/vm"

    def box(self, seed=None, read=("notes",), shadow=False):
        return super().box(seed, read, shadow)

    def test_the_counters_go_on_from_the_ledgers_row(self):
        mem = TurnMemory(mode="global")
        mem.account(500)                                                       # an answer the user never got
        mem.account(500)
        self.box(self.row(sent_chars=1200, turns=3))
        self.assertEqual(mem.turns_so_far(), 3)
        self.assertEqual(mem.account(100), 1300)
        self.assertEqual(mem.turns_so_far(), 4)

    def test_a_product_that_started_again_goes_on_from_the_ledgers_counters(self):
        mem = TurnMemory(mode="global")
        self.box(self.row(sent_chars=1200, turns=3))
        self.assertEqual(mem.account(100), 1300)

    def test_no_row_means_nothing_sent(self):
        mem = TurnMemory(mode="global")
        mem.account(500)
        self.box({})
        self.assertEqual(mem.turns_so_far(), 0)
        self.assertEqual(mem.account(100), 100)

    def test_a_note_the_user_never_got_is_still_to_be_said(self):
        mem = TurnMemory(mode="global")
        self.assertFalse(mem.said_before("refine_hint"))                       # a dropped answer put it on the slot
        self.box(self.row(said=[]))
        self.assertFalse(mem.said_before("refine_hint"))

    def test_a_note_the_user_got_is_not_said_again(self):
        mem = TurnMemory(mode="global")
        self.box(self.row(said=["refine_hint"]))
        self.assertTrue(mem.said_before("refine_hint"))
        self.assertFalse(mem.said_before("other_hint"))

    def test_a_row_without_notes_means_none(self):
        mem = TurnMemory(mode="global")
        mem.account(500)
        self.box(self.row(last_kb="376425"))
        self.assertEqual(mem.turns_so_far(), 0)

    def test_an_old_row_is_read_the_way_the_product_reads_an_old_slot_of_its_own(self):
        # account() and said_before() run the expiry first, so a slot older than the TTL is gone before it is counted on
        # -- for the product's own slot and for one made from a row alike.
        import time
        own = TurnMemory(mode="global", ttl=600)
        own.account(500)
        with own._lock:
            for held in own._slots.values():
                held.at -= 700
        self.assertEqual(own.account(100), 100)
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 700, sent_chars=1200, turns=3))
        self.assertEqual(mem.account(100), 100)

    def test_a_row_inside_the_ttl_is_read(self):
        import time
        mem = TurnMemory(mode="global", ttl=600)
        self.box(self.row(ts=time.time() - 300, sent_chars=1200, turns=3))
        self.assertEqual(mem.account(100), 1300)

    def test_the_other_groups_are_not_read_from_the_ledger_here(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        self.box(self.row(last_kb="376425", sent_chars=1200, turns=3))
        self.assertEqual(mem.recall_kb(), "500009")
        self.assertEqual(mem.turns_so_far(), 3)

    def test_what_this_call_writes_is_read_back(self):
        mem = TurnMemory(mode="global")
        box = self.box(self.row(sent_chars=1200, turns=3, said=["a"]))
        self.assertEqual(mem.account(100), 1300)
        self.assertFalse(mem.said_before("b"))
        self.assertEqual(mem.turns_so_far(), 4)
        self.assertEqual(box.out[""]["sent_chars"], 1300)
        self.assertEqual(sorted(box.out[""]["said"]), ["a", "b"])

    def test_a_copy_reads_its_own_row(self):
        mem, copy = TurnMemory(mode="global"), TurnMemory(mode="global", target="ks-vcs7")
        seed = self.row(turns=3)
        seed["ks-vcs7"] = {"ts": seed[""]["ts"], "slot": {**seed[""]["slot"], "turns": 7}}
        self.box(seed)
        self.assertEqual((mem.turns_so_far(), copy.turns_so_far()), (3, 7))


class TestWhatTheProductForgotStaysForgotten(LedgerReadCase):
    """QA of #987, P2-A: a slot the product dropped when its TTL passed is not made again from a ledger row the next call.
    Each case runs the same calls of one process twice -- the groups read from the ledger, and not -- and the answers
    are the same; the ledger rows are kept as the gateway keeps them (a row for every call that wrote)."""

    def replay(self, steps, read):
        import copy
        from unittest import mock
        clock = [1_000_000.0]
        mem = TurnMemory(mode="global", ttl=600)
        seed, results = {}, []
        with mock.patch("vcenter_mcp.turn_memory.time.time", lambda: clock[0]):
            for gap, step in steps:
                clock[0] += gap
                box = ContextBox(copy.deepcopy(seed), read=read)
                token = CONTEXT_BOX.set(box)
                try:
                    results.append(step(mem))
                finally:
                    CONTEXT_BOX.reset(token)
                for target, slot in box.out.items():
                    seed[target] = {"ts": clock[0], "slot": slot}
        return results

    def same(self, steps):
        off, read = self.replay(steps, ()), self.replay(steps, ("doc", "rest"))
        self.assertEqual(read, off)
        return off

    def same_with_all(self, steps):
        off, read = self.replay(steps, ()), self.replay(steps, ("doc", "rest", "fleet", "object", "notes"))
        self.assertEqual(read, off)
        return off

    def same_with_fleet(self, steps):
        off, read = self.replay(steps, ()), self.replay(steps, ("doc", "rest", "fleet"))
        self.assertEqual(read, off)
        return off

    PAGE = {"kb_id": "376425", "section": 2}

    def test_a_document_the_product_forgot_is_not_continued(self):
        for gap in (700, 3 * 3600):
            with self.subTest(gap):
                got = self.same([(0, lambda m: m.remember_kb("376425", self.PAGE)),
                                 (gap, lambda m: m.recall_kb()),             # "더 자세히": the slot is old, recall_kb drops it
                                 (1, lambda m: m.recall_kb_page())])         # "나머지 보여줘"
                self.assertEqual(got[1:], ["", {}])

    def test_a_document_forgotten_by_another_question_is_not_continued(self):
        got = self.same([(0, lambda m: m.remember_kb("376425", self.PAGE)),
                         (700, lambda m: m.remember("vm-1", "/api/vcenter/vm", "vm-1")),   # "그 VM 상태 알려줘"
                         (1, lambda m: m.recall_kb_page())])
        self.assertEqual(got[2], {})

    def test_a_list_the_product_forgot_is_not_continued(self):
        got = self.same([(0, lambda m: (m.remember_rest_page({"op_id": "list_vm", "shown": 15}), m.remember_last_list("list_vm"))),
                         (700, lambda m: m.recall_kb()),
                         (1, lambda m: m.recall_rest_page())])
        self.assertEqual(got[2], {})

    def test_a_table_the_product_forgot_is_not_continued(self):
        def table(m):
            m.remember_fleet("vm_all")
            m.remember_fleet_request("전체 VM 보여줘", {"sort": "", "top": 0})
            m.remember_fleet("vm_all", shown=15)
        for gap in (700, 3 * 3600):
            with self.subTest(gap):
                got = self.same_with_fleet([(0, table),
                                            (gap, lambda m: m.recall_fleet()),          # "정렬해서 20개만": the slot is old, dropped
                                            (1, lambda m: (m.recall_fleet_shown(), m.recall_fleet_request()))])
                self.assertEqual(got[2], (0, ""))

    def test_an_object_the_product_forgot_is_not_pointed_at(self):
        for gap in (700, 3 * 3600):
            with self.subTest(gap):
                got = self.same_with_all([(0, lambda m: m.remember("bvx-testvm01", "/api/vcenter/vm", "vm-1")),
                                          (gap, lambda m: m.recall()),             # "이 VM 사양": the slot is old, dropped
                                          (1, lambda m: m.recall())])
                self.assertEqual(got[1:], [None, None])

    def test_the_object_the_product_still_holds_is_pointed_at(self):
        got = self.same_with_all([(0, lambda m: m.remember("bvx-testvm01", "/api/vcenter/vm", "vm-1")),
                                  (100, lambda m: m.recall().name)])
        self.assertEqual(got[1], "bvx-testvm01")

    def test_a_count_the_product_forgot_starts_again(self):
        for gap in (700, 3 * 3600):
            with self.subTest(gap):
                got = self.same_with_all([(0, lambda m: (m.account(500), m.said_before("refine_hint"))),
                                          (gap, lambda m: (m.account(100), m.said_before("refine_hint"))),   # the slot is old, dropped
                                          (1, lambda m: m.turns_so_far())])
                self.assertEqual(got[1], (100, False))
                self.assertEqual(got[2], 1)

    def test_a_count_the_product_still_holds_goes_on(self):
        got = self.same_with_all([(0, lambda m: (m.account(500), m.said_before("refine_hint"))),
                                  (100, lambda m: (m.account(100), m.said_before("refine_hint"))),
                                  (1, lambda m: m.turns_so_far())])
        self.assertEqual(got[1], (600, True))
        self.assertEqual(got[2], 2)

    def test_what_the_product_still_holds_is_continued(self):
        got = self.same([(0, lambda m: m.remember_kb("376425", self.PAGE)),
                         (100, lambda m: m.recall_kb()),
                         (100, lambda m: m.recall_kb_page())])
        self.assertEqual(got[2], self.PAGE)

    def test_a_restart_still_recovers_what_the_ledger_holds(self):
        import time
        mem = TurnMemory(mode="global", ttl=600)                 # a new process: nothing dropped, nothing held
        self.box(self.row(ts=time.time() - 3 * 3600, last_kb="376425", last_was_kb=True, kb_page=self.PAGE))
        self.assertEqual(mem.recall_kb_page(), self.PAGE)

    def test_a_row_does_not_make_an_old_slot_of_the_products_younger(self):
        # The row is of now, the product's slot is old: recall_kb drops it as it would without the ledger.
        mem = TurnMemory(mode="global", ttl=600)
        mem.remember_kb("500009")
        with mem._lock:
            for held in mem._slots.values():
                held.at -= 700
        self.box(self.row(last_kb="376425", last_was_kb=True))
        self.assertEqual(mem.recall_kb(), "")

    def test_the_memory_of_what_was_dropped_is_bounded(self):
        from unittest import mock
        import vcenter_mcp.turn_memory as tm
        mem = TurnMemory(mode="global", ttl=0.0)
        with mock.patch.object(tm, "DROPPED_KEPT", 10):
            with mem._lock:
                for i in range(25):
                    mem._slots[f"k{i}"] = tm.Remembered(name="x", collection="", at=0.0)
                    mem._expire(float(i + 1))
        self.assertLessEqual(len(mem._dropped), 10)
        self.assertIn("k24", mem._dropped)                       # the newest are the ones kept
        self.assertTrue({f"k{i}" for i in range(20, 25)} <= set(mem._dropped))     # not only the one just added
        self.assertNotIn("k0", mem._dropped)                     # and the oldest are the ones that went

    def test_a_slot_made_again_after_the_drop_does_not_read_the_old_row(self):
        # The row is older than the drop; a call the ledger has no row for (one of the gateway's own, thrown away) makes the
        # slot again; the next call reads that slot against the same old row: the row is not what the slot is overwritten
        # with (QA of #1001, P3-1: the check is not only for making a slot).
        from unittest import mock
        clock = [1_000_000.0]
        mem = TurnMemory(mode="global", ttl=600)
        row = {"": {"ts": clock[0], "slot": {"rest_page": {"op_id": "list_vm", "shown": 15}, "last_list": "list_vm"}}}

        def call(gap, step):
            clock[0] += gap
            token = CONTEXT_BOX.set(ContextBox(dict(row), read=("rest",)))
            try:
                return step()
            finally:
                CONTEXT_BOX.reset(token)

        with mock.patch("vcenter_mcp.turn_memory.time.time", lambda: clock[0]):
            self.assertEqual(call(0, mem.recall_last_list), "list_vm")        # a row made into a slot
            call(700, mem.recall_kb)                                          # the slot is old: dropped
            call(1, lambda: mem.remember_last_list("thrown away"))            # made again, no row for it
            self.assertEqual(call(1, mem.recall_last_list), "")


class TestReadingTheQuestionGroupFromTheLedger(LedgerReadCase):
    """Group question (W-779 step 5): the last question a "해결 방법 알려줘" follows up, and the two replies that answer may
    have carried, come from the ledger -- what reached the user -- not from the service's own attributes."""

    ASKED = dict(last_question="VM 목록 보여줘", question_at=1000.0, solution_reply="이 답은 해결 방법이 없는 표입니다",
                 why_reply="실패 원인은 ...")

    def box(self, seed=None, read=("question",), shadow=False):
        return super().box(seed, read, shadow)

    def test_it_is_read_only_when_the_group_is_asked_for(self):
        mem = TurnMemory(mode="global")
        self.assertFalse(mem.reads_question())                                 # no box
        super().box({}, ("doc",))
        self.assertFalse(mem.reads_question())                                 # a box that reads another group
        self.box({})
        self.assertTrue(mem.reads_question())
        self.assertFalse(TurnMemory(mode="off").reads_question())

    def test_the_ledgers_question_is_what_the_product_reads(self):
        mem = TurnMemory(mode="global")
        self.box(self.row(**self.ASKED))
        self.assertEqual(mem.recall_question(),
                         ("VM 목록 보여줘", 1000.0, "이 답은 해결 방법이 없는 표입니다", "실패 원인은 ..."))

    def test_a_question_the_gateway_asked_and_dropped_is_not_read(self):
        mem = TurnMemory(mode="global")
        self.box({})                                                            # the call that wrote it
        mem.remember_question("로그 파티션 정리 문서 찾아줘", 2000.0, "", "")
        self.box(self.row(**self.ASKED))                                        # the next call: the row of what the user saw
        self.assertEqual(mem.recall_question()[0], "VM 목록 보여줘")

    def test_no_row_means_no_question(self):
        mem = TurnMemory(mode="global")
        self.box({})
        mem.remember_question("로그 파티션 정리 문서 찾아줘", 2000.0, "", "")
        self.box({})
        self.assertEqual(mem.recall_question(), ("", 0.0, "", ""))

    def test_a_product_that_started_again_reads_the_ledgers_question(self):
        mem = TurnMemory(mode="global")                                         # nothing of its own
        self.box(self.row(**self.ASKED))
        self.assertEqual(mem.recall_question()[0], "VM 목록 보여줘")

    def test_the_other_groups_stay_the_products_own_when_only_the_question_is_read(self):
        mem = TurnMemory(mode="global")
        mem.remember_kb("500009")
        self.box(self.row(**self.ASKED))
        self.assertEqual(mem.recall_kb(), "500009")

    def test_a_row_without_a_question_means_none(self):
        mem = TurnMemory(mode="global")
        self.box({})
        mem.remember_question("VM 목록 보여줘", 1000.0, "x", "y")
        self.box(self.row(last_kb="376425"))
        self.assertEqual(mem.recall_question(), ("", 0.0, "", ""))

    def test_forgetting_a_question_forgets_its_replies(self):
        mem = TurnMemory(mode="global")
        self.box({})
        mem.remember_question("VM 목록 보여줘", 1000.0, "x", "y")
        mem.remember_question("", 0.0)
        self.assertEqual(mem.recall_question(), ("", 0.0, "", ""))

    def test_without_a_box_nothing_is_written(self):
        mem = TurnMemory(mode="global")                                         # a standalone server, the ledger off
        mem.remember_question("VM 목록 보여줘", 1000.0, "x", "y")
        self.assertEqual(mem._slots, {})
        self.assertEqual(mem.recall_question(), ("", 0.0, "", ""))

    def test_a_question_does_not_make_the_object_live_longer(self):
        mem = TurnMemory(mode="global", ttl=600)
        mem.remember("esx08", "/api/vcenter/host", "host-8")
        with mem._lock:
            for held in mem._slots.values():
                held.at -= 500
            before = [held.at for held in mem._slots.values()]
        self.box({})
        mem.remember_question("VM 목록 보여줘", 1000.0, "", "")
        with mem._lock:
            self.assertEqual([held.at for held in mem._slots.values()], before)

    def test_a_new_object_does_not_make_the_service_forget_what_it_was_asked(self):
        mem = TurnMemory(mode="global")
        self.box({})
        mem.remember_question("VM 목록 보여줘", 1000.0, "x", "y")
        mem.remember("esx08", "/api/vcenter/host", "host-8")
        slot = self.tokens and CONTEXT_BOX.get().out[""]
        self.assertEqual((slot["last_question"], slot["question_at"], slot["solution_reply"], slot["why_reply"]),
                         ("VM 목록 보여줘", 1000.0, "x", "y"))

