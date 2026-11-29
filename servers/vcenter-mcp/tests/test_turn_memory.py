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
from vcenter_mcp.turn_memory import (TurnMemory, asks_about_everything,  # noqa: E402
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
