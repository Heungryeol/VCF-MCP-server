"""A sentence about "나머지" that does not ask to see it (restaside.py, QA of #1173, P3): the rest turned down, something ordered done
to it, and another question behind it.

Run with:  cd gateway/tests && PYTHONPATH=../src:.:<the products' src> python3 -m unittest test_rest_aside_words
"""
import asyncio
import json
import time
import unittest
from unittest import mock

import test_cover_dropped as CD
from brcm_mcp import helpask as H
from brcm_mcp import readonlyask as RO
from brcm_mcp import restaside as R

V, N = "vcenter_query", "nsx_query"


class TestTheSentences(unittest.TestCase):
    DECLINED = ("나머지는 필요 없어", "나머지는 필요없어요.", "나머진 필요 없습니다", "VM 나머지는 필요 없어", "나머지 VM 은 필요 없어요", "나머지 목록은 볼 필요 없어", "그 나머지는 필요 없음",
                "응, 나머지는 필요 없어", "나머지는 됐어", "나머지는 이제 됐어요", "나머지는 됐어요!", "나머지 안 보여줘도 돼", "나머지는 안 봐도 돼요", "나머지는 보여주지 마", "나머지는 보여주지 않아도 돼",
                "나머지는 알려주지 말아 줘", "나머지는 생략해줘", "나머지는 생략해도 돼", "나머지는 패스", "나머지는 넘어가자", "나머지는 그만 보여줘", "나머지는 나중에 볼게",
                "나머지는 이따 볼게요", "나머지 말고", "나머지 말고요", "VM 나머지 말고", "나머지는 됐고", "나머지는 됐고요.", "나머지는 됐고...",
                "응 나머지는 됐고", "나머지는 됐으니까", "나머지는 필요 없고", "don't show me the rest", "skip the rest please", "no need for the rest", "I don't need the rest")
    ORDERED = ("나머지만 삭제해줘", "나머지 전부 꺼줘", "나머지 VM 전부 꺼줘", "VM 나머지 다 지워줘", "나머지도 재시작해 주세요", "나머지 VM 다 종료시켜줘",
               "스냅샷 나머지 삭제해줘", "나머지 전원 꺼줘", "나머지 VM 전원 꺼줘", "나머지 VM 전원도 꺼줘", "나머지 싹 지워버려줘", "나머지 삭제해 줄 수 있어?", "나머지를 옮겨줘", "나머지 비활성화해줘",
               "delete the rest", "power off all the rest", "please remove the rest of the snapshots")
    LEFT = ("나머지 보여줘", "나머지", "나머지만 보여줘", "나머지 다 보여줘", "나머지는?", "VM 나머지 보여줘", "다음 페이지",
            "나머지는 필요 없어?", "나머지는 됐어?", "나머지는 괜찮아?", "나머지는 괜찮아", "나머지 호스트 괜찮아", "백업 나머지 됐어", "나머지 지워도 돼?", "나머지 VM 꺼도 돼?",
            "나머지만 정렬해줘", "나머지 정리해줘", "나머지도 추가해줘", "나머지 요약해줘", "나머지 삭제 방법 알려줘", "나머지 삭제해 주는 방법", "나머지 삭제 이력 보여줘",
            "나머지 꺼진 VM 보여줘", "나머지는 필요 없어 보이는 VM", "나머지는 켜져 있어?", "필요 없는 VM 보여줘", "VM 삭제해줘", "알림 꺼줘", "show the rest", "the rest",
            "나머지 말고?", "나머지 말고도", "호스트 말고 나머지", "백업 나머지 됐고",
            "나머지는 필요 없고 호스트 목록 보여줘", "나머지는 언제 삭제해줘?", "")
    BEHIND = (("나머지는 필요 없고 호스트 목록 보여줘", "호스트 목록 보여줘"), ("나머지는 됐고, 데이터스토어 목록 보여줘", "데이터스토어 목록 보여줘"),
              ("나머지 말고 호스트 목록 보여줘", "호스트 목록 보여줘"), ("나머지는 필요 없어. 호스트 상태 알려줘", "호스트 상태 알려줘"),
              ("나머지는 안 봐도 되니까 esx08 정보 보여줘", "esx08 정보 보여줘"), ("나머지는 생략하고 알림 보여줘", "알림 보여줘"), ("응 나머지는 됐으니 알림 보여줘", "알림 보여줘"),
              ("나머지는 두고 클러스터 목록", "클러스터 목록"), ("나머진 됐고 알림 보여줘", "알림 보여줘"))
    NOT_BEHIND = ("나머지 말고?", "나머지는 됐고 !", "나머지 말고 보여줘", "나머지 말고 다시 보여줘", "나머지는 필요 없어", "나머지 말고도 보여줘", "나머지는 됐고 그 나머지 보여줘", "나머지 보여줘", "호스트 말고 나머지 보여줘",
                  "440685 말고 나머지 보여줘", "나머지는 보여주고 호스트도 보여줘", "나머지는 필요 없는 VM 보여줘", "")

    def test_what_each_says(self):
        for sentences, want in ((self.DECLINED, R.DECLINED), (self.ORDERED, R.ORDERED), (self.LEFT, "")):
            for q in sentences:
                with self.subTest(q):
                    self.assertEqual(R.read(q), want)
        for q in self.DECLINED + self.ORDERED:
            with self.subTest(q, behind="nothing"):
                self.assertEqual(R.asked_behind(q), "")

    def test_the_question_behind(self):
        for q, want in self.BEHIND:
            with self.subTest(q):
                self.assertEqual(R.asked_behind(q), want)
        for q in self.NOT_BEHIND:
            with self.subTest(q, behind="nothing"):
                self.assertEqual(R.asked_behind(q), "")

    def test_a_long_sentence_costs_nothing(self):
        for q in ("나머지는 " + "가 " * 5000 + "필요 없어", "a " * 5000 + "나머지는 필요 없어", "나머지" * 5000, "가" * 300 + " 나머지는 필요 없어", "나머지는 됐고 " + "x" * 20000):
            start = time.process_time()
            self.assertEqual((R.read(q), R.asked_behind(q)), ("", ""))
            self.assertLess(time.process_time() - start, 0.5)
        start = time.process_time()
        for q in ("a" * 199, "가 " * 99 + "나", "나머지 " + "가" * 190, "나머지는 " + "- " * 90):
            R.read(q), R.asked_behind(q)
        self.assertLess(time.process_time() - start, 0.5)


class TestAboutTheAssistant(unittest.TestCase):
    """A greeting or "뭘 할 수 있어?" is answered by the gateway (helpask.py, 158 sweep 12-29): Logs analysed the whole day's lines under "안녕하세요"."""
    HELP = ("뭘 할 수 있어?", "뭐 할 수 있어", "무엇을 할 수 있나요?", "너 뭐 할 줄 알아?", "이 챗봇은 뭘 할 수 있어?", "뭐 도와줄 수 있어?", "뭘 물어볼 수 있어?", "뭐부터 물어보면 돼?", "할 수 있는 게 뭐야?",
            "도움말", "도움말 보여줘", "사용법", "사용법 알려줘", "챗봇 사용법", "너 누구야?", "안녕하세요, 뭘 할 수 있어요?", "너는 뭐하는 애야?", "기능 알려줘", "What can you do?", "What can this do?", "Who are you?", "help", "what can I ask?")
    HELLO = ("안녕하세요 반갑습니다", "안녕", "안녕하세요", "안녕하세요!", "hello", "Hi")
    LEFT = ("vCenter 에서 뭘 할 수 있어?", "NSX 도움말", "esx08 도움말", "esxcli 사용법 알려줘", "이 VM 으로 뭘 할 수 있어?", "안녕하세요 VM 목록 보여줘", "안녕하세요, 알림 보여줘", "누가 껐어?", "누구야?",
            "그 계정 누구야?", "뭘 할 수 없어?", "뭘 해야 돼?", "뭐부터 봐야 해?", "뭐가 문제야?", "이거 어떻게 써?", "사용량 알려줘", "이 서버는 뭘 할 수 있어?", "hello-world VM", "help desk VM",
            "도움말 말고 VM 목록", "뭐야?", "해결 방법", "What can you tell me about esx08?", "DRS 사용법", "나머지", "")

    def test_which_sentences(self):
        for sentences, want in ((self.HELP, "help"), (self.HELLO, "hello"), (self.LEFT, "")):
            for q in sentences:
                with self.subTest(q):
                    self.assertEqual(H.asked(q, {"request": q, "name": "", "limit": 10}), want)
        self.assertEqual(H.asked("도움말", {"request": "도움말", "name": "esx08"}), "")
        with mock.patch.dict("os.environ", {"BRCM_HELP": "off"}):
            self.assertEqual(H.asked("도움말", {}), "")

    def test_only_what_is_mounted(self):
        got = H.answer("help", {"nsx_query", "avi_query"})
        self.assertIn("읽기 전용", got["reply"])
        self.assertNotIn("vCenter", got["reply"])
        self.assertEqual(got["next"][:2], ["세그먼트 목록 보여줘", "Avi 가상 서비스 목록 보여줘"])
        every = {f"{p}_query" for p in ("vcenter", "nsx", "ops", "logs", "avi", "ni", "vdefend")}
        self.assertEqual(len(set(H.examples(every))), 6)
        english = H.answer("help", every, True)
        self.assertIn("Read-only", english["reply"])
        self.assertTrue(english["next"] and all(q.isascii() for q in english["next"]), english["next"])

    def test_no_product_is_asked_and_the_list_goes_on(self):
        import test_incident as TI
        lab = TI.Lab()
        lab.ask("ops_query", "알림 보여줘")
        asked = len(lab.calls)
        for tool in ("vcenter_query", "ops_query", "logs_query"):
            for q in ("도움말", "안녕하세요", "What can you do?"):
                self.assertEqual(lab.ask(tool, q)["used"]["source"], H.SOURCE)
        self.assertEqual(len(lab.calls), asked)
        self.assertIn("이어서(continued)", lab.ask("ops_query", "나머지 보여줘")["reply"])


class Fakes:
    """The hand-over in front of NSX, Avi and NI that answer with a fixed payload each."""
    TABLE = "| name | state |\n|---|---|\n| web | UP |\n| db | UP |"
    SAID = {"nsx_query": {"ok": True, "headline": "전체 2개입니다.", "data": {"table": TABLE}}, "avi_query": {"ok": True, "reply": "Avi 가상 서비스 2개 — 모두 UP\n\n" + TABLE},
            "ni_query": {"error": "no_match", "suggested_reply": "이 질문은 답하는 항목에 없습니다."}, "ops_query": {"ok": True, "redirect": "nsx_query", "note": "ask nsx_query"}}

    def __init__(self, **said):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        self.mcp = FastMCP("fakes")
        for name, payload in {**self.SAID, **said}.items():
            self.tool(name, payload)
        self.mcp.add_middleware(make_middleware({*self.SAID, *said}))

    def tool(self, name, payload):
        @self.mcp.tool(name=name)
        async def answer(request: str, name: str = ""):
            return dict(payload)

    def ask(self, tool, request, **more):
        from fastmcp import Client

        async def run():
            async with Client(self.mcp) as client:
                return json.loads((await client.call_tool(tool, {"request": request, **more}, raise_on_error=False)).content[0].text)
        return asyncio.run(run())


class TestAnOrderToChangeSomething(unittest.TestCase):
    """"critical 알림 전부 취소해줘" was the alerts' table and no word that nothing was done (readonlyask.py, 158 sweep 12-29)."""
    ORDERS = ("critical 알림 전부 취소해줘", "esx09 알림 꺼줘", "이 알림 무시해줘", "알림 좀 꺼줄래?", "알림 규칙 하나 추가해줘", "admin 비밀번호 바꿔줘", "비밀번호 변경 부탁드립니다", "규칙 추가해줘",
              "22번 포트 막는 방화벽 규칙 추가해줘", "VS 꺼줘", "VS 하나 비활성화해줘", "가상 서비스 삭제해줘", "풀 멤버 하나 빼줘", "seg-test 세그먼트 지워줘", "web 용 세그먼트 새로 만들어줘", "sc-showcase 정책 비활성화해줘",
              "sc-deny-http 규칙 꺼줘", "보안 그룹 하나 삭제해줘", "BGP 이웃 추가해줘", "알람 해제해줘", "오래된 로그 지워줘", "syslog 설정 바꿔줘", "인증서 갱신해줘", "유휴 VM 다 지워줘", "bvx-mcp 재부팅해줘",
              "유지보수 모드로 바꿔줘 esx08", "만료된 인증서 삭제해줄 수 있어?", "delete the segment seg-test please", "please cancel all critical alerts")
    NONE = ("알림 끄는 방법", "알림 끄는 방법 알려줘", "꺼진 VM", "꺼진 VM 보여줘", "누가 껐어?", "알림 꺼도 돼?", "알림 꺼져 있어?", "알림 꺼줘야 해?", "취소된 알림 보여줘", "해제된 알람 목록", "삭제된 세그먼트 있어?",
            "비밀번호 바꾸는 방법", "비밀번호 변경 이력", "비활성화된 규칙 보여줘", "표에서 로그는 지워줘", "차트 꺼줘", "지난주 알림 정리해줘", "로그 분석해줘", "알림 빼줘", "목록에서 알림 지워줘", "알림 말고 로그 보여줘",
            "info 알림은 지워줘", "중복된 알림 제거해줘", "중복된 로그 제거해줘", "audit 로그는 제거해줘", "로그 기간 바꿔줘", "호스트 추가해줘", "네트워크 추가해줘", "esx09 추가해줘", "세그먼트 추가해줘",
            "VIP 추가해줘", "인증서도 추가해줘", "VM 이름이랑 IP 추가해줘", "정렬 바꿔줘", "기간 바꿔줘", "esx09 로 바꿔줘", "규칙 추가하려면?", "인증서 갱신해야 돼?", "알림 끄지 마", "알림은 지우지 말아줘",
            "최근 추가된 규칙", "로그 지워졌어?", "VS 꺼졌어?", "세그먼트 상태 확인해줘", "한 줄로 바꿔줘", "how to delete a segment", "list disabled rules", "disabled rules", "clear text passwords", "critical alerts", "")

    def test_which_sentences(self):
        for q in self.ORDERS:
            with self.subTest(q):
                self.assertIn("읽기 전용", RO.line(q))
        for q in self.NONE:
            with self.subTest(q):
                self.assertEqual(RO.line(q), "")
        with mock.patch.dict("os.environ", {"BRCM_READ_ONLY_LINE": "off"}):
            self.assertEqual(RO.line("VS 꺼줘"), "")

    def test_the_number_or_the_name_behind_the_thing(self):
        # "규칙 1005 삭제해줘" (159 sweep, 12-29): the list took the thing right before the verb alone, and the answer said nothing of the order.
        for q in ("규칙 1005 삭제해줘", "DFW 규칙 1005 비활성화해줘", "규칙 ID 1005 삭제해 주세요", "규칙 #1005 지워줘", "규칙 1005번을 삭제해줘", "규칙 1005 삭제 부탁해요", "NAT 규칙 12 수정해줘", "규칙 1005 허용으로 바꿔줘", "알림 ID 12 닫아줘",
                  "인증서 web-cert 갱신해줘", "BGP 이웃 10.0.0.1 삭제해줘", "rule 1005 삭제해줘", "delete rule 1005", "please disable firewall rule #1005", "포트 22 막아줘", "22번 포트 열어줘", "10.0.0.5 차단해줘", "IP 10.0.0.0/24 허용해줄래?", "규칙 1005, 1006 삭제해줘", "규칙 1005와 1006번 삭제해줘", "규칙 1005,1006,1007 꺼줘"):
            self.assertEqual(RO.line(q, "", "nsx"), RO.LINE, q)
        for q in ("규칙 1005 삭제 방법", "규칙 1005 삭제하는 방법 알려줘", "규칙 1005 보여줘", "규칙 1005 삭제해도 돼?", "규칙 1005 삭제됐어?", "규칙 1005 누가 삭제했어", "규칙 1005 삭제하면 어떻게 돼?", "규칙 1005 말고 1006 보여줘", "규칙 1005 삭제 이력",
                  "규칙 1005 삭제하지 마", "표에서 규칙 1005 지워줘", "삭제된 VM 목록", "삭제된 규칙 1005 있어?", "포트 22 열려 있어?", "포트 22 막혔어?", "포트 22 여는 방법", "포트 22 열어줘야 돼?", "10.0.0.5 차단됐어?", "10.0.0.5 막지 마", "규칙 1005 허용이야?",
                  "규칙 1005 보여줘, 1006 삭제해줘", "규칙 1005, 1006 보여줘", "규칙 1005, 삭제해줘", "규칙 page 바꿔줘", "규칙 name 변경해줘", "how to delete rule 1005", "rule 1005"):
            self.assertEqual(RO.line(q, "", "nsx"), "", q)

    def test_three_numbers_behind_the_thing(self):
        for q in ("규칙 1005, 1006, 1007 삭제해줘", "규칙 1005와 1006과 1007번 삭제해줘"):
            self.assertEqual(RO.line(q, "", "nsx"), RO.LINE, q)
        self.assertEqual(RO.line("규칙 1005, 1006, 1007 보여줘", "", "nsx"), "")

    def test_vcenter_that_has_no_answer_to_the_order(self):
        none = {"error": "no_match", "detail": "nothing matched"}
        self.assertEqual(Fakes(vcenter_query=none).ask("vcenter_query", "규칙 1005 삭제해줘")["headline"], RO.LINE)
        self.assertNotIn("headline", Fakes(vcenter_query=none).ask("vcenter_query", "규칙 1005 보여줘"))

    def test_a_service_is_not_powered(self):
        self.assertEqual((RO.line("web-vs 꺼줘", "", "avi"), RO.line("web-vs 꺼줘"), RO.line("새 세그먼트 하나 추가해줘")), (RO.LINE,) * 3)
        self.assertIn("전원", RO.line("bvx-mcp 꺼줘"))

    def test_a_long_sentence_costs_nothing(self):
        start = time.process_time()
        for q in ("알림 " * 40, "규칙 전부 " * 24, "가 " * 60, "a " * 60, "delete " + "a " * 55, "방화벽" * 40):
            RO.line(q[:120])
        self.assertLess(time.process_time() - start, 0.5)

    def test_the_line_and_the_table_under_it(self):
        for tool, q in (("nsx_query", "seg-test 세그먼트 지워줘"), ("avi_query", "VS 꺼줘")):
            got = Fakes().ask(tool, q)
            self.assertTrue(str(got.get("reply") or got.get("headline")).startswith(RO.LINE), got)
            self.assertIn(Fakes.TABLE, json.dumps(got, ensure_ascii=False).replace("\\n", "\n"))
        self.assertTrue(Fakes().ask("ni_query", "방화벽 규칙 추가해줘")["suggested_reply"].startswith(RO.LINE))
        for tool, q in (("nsx_query", "세그먼트 목록 보여줘"), ("avi_query", "꺼진 VS 보여줘")):
            self.assertEqual({k: v for k, v in Fakes().ask(tool, q).items() if k in ("reply", "headline", "data")}, {k: v for k, v in Fakes.SAID[tool].items() if k != "ok"})

    def test_a_full_answer_keeps_every_row(self):
        """Chips go first, then the line is said shorter, then not at all; never a row, whose place "나머지" would then skip."""
        from brcm_mcp import rowpick
        from brcm_mcp.vmtopo import wire_len
        rows = "\n".join(f"| vm-{i:02d} | UP |" for i in range(20))
        full = {"ok": True, "reply": "전체 40대 중 20대입니다.\n\n| name | state |\n|---|---|\n" + rows, "next": ["나머지 보여줘", "A 보여줘", "B 보여줘"]}
        said = set()
        for product, env in (("vcenter", "VC_"), ("nsx", "NSX_"), ("ops", "OPS_"), ("logs", "LOGS_"), ("avi", "AVI_"), ("ni", "NI_")):
            for room in range(-80, 90):
                with mock.patch.dict("os.environ", {env + "MAX_RESPONSE_CHARS": str(wire_len(full) + room)}):
                    got = rowpick.led(full, RO.LINE, RO.SHORT, product)
                    self.assertIn(full["reply"], got["reply"])
                    self.assertTrue(got == full or wire_len(got) <= wire_len(full) + room, (product, room))
                    said.add((got["reply"][:len(RO.LINE)] == RO.LINE, got["reply"].startswith(RO.SHORT), len(got["next"])))
        self.assertTrue({(True, False, 3), (True, False, 0), (False, True, 0), (False, False, 3)} <= said, said)

    def test_said_once(self):
        said = {"ok": True, "reply": "이 도구는 읽기 전용이라 VKS 를 지우지 않습니다."}
        self.assertEqual(Fakes(avi_query=said).ask("avi_query", "VS 꺼줘")["reply"], said["reply"])

    def test_of_operations_and_not_twice_of_vcenter(self):
        import test_incident as TI
        lab = TI.Lab()
        for tool in ("ops_query", "vcenter_query"):
            got = lab.ask(tool, "critical 알림 전부 취소해줘")["reply"]
            self.assertTrue(got.startswith(RO.LINE), got)
            self.assertIn("CRITICAL 3건 중 3건", got)
        self.assertEqual(lab.ask("vcenter_query", "VM 스냅샷 삭제해줘")["headline"].count("읽기 전용"), 1)


class TestThroughTheGateway(unittest.TestCase):
    setUpClass = classmethod(lambda cls: CD.TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    ask_in_turn = CD.TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn
    run_case = CD.TestWhatTheUserIsAnsweredAfterADroppedAnswer.run_case
    LISTS = (((V, "VM 목록 보여줘"), "188대 중 16~30번째"), ((N, "세그먼트 목록 보여줘"), "19개 중 16~19번째"))

    def answer(self, *questions, mode="default"):
        text = self.run_case(list(questions), True, mode)
        return json.loads(text) if text.lstrip().startswith("{") else {"reply": text}      # a finished answer comes as its text

    def test_the_rest_turned_down_or_ordered_about_is_not_shown_and_still_there(self):
        for listed, page in self.LISTS:
            for tool in (V, N):
                for q, said in (("나머지는 필요 없어", "나머지는 보여 드리지 않겠습니다."), ("나머지 말고", "나머지는 보여 드리지 않겠습니다."),
                                ("나머지는 됐고", "나머지는 보여 드리지 않겠습니다."), ("나머지만 삭제해줘", "이 서버는 읽기 전용이라 나머지에 아무 작업도 하지 않았습니다.")):
                    with self.subTest(q, listed=listed[1], tool=tool):
                        got = self.answer(listed, (tool, q))
                        self.assertTrue(got["reply"].startswith(said), got["reply"])
                        self.assertIn("'나머지 보여줘'", got["reply"])
                        self.assertNotIn("번째", json.dumps(got, ensure_ascii=False))
                        self.assertIn(page, str(self.answer(listed, (tool, q), (tool, "나머지 보여줘"))))
        # With the products' own memory (the follow off) it is there as well.
        self.assertIn("16~30번째", str(self.answer(self.LISTS[0][0], (V, "나머지는 됐어"), (V, "나머지 보여줘"), mode="off")))

    def test_the_rows_and_the_rest_are_the_same_with_a_line_in_front(self):
        """At caps the answers fill (QA 12-29): "나머지" began behind rows that the line had pushed off the page."""
        import inspect
        import textwrap
        source = textwrap.dedent(inspect.getsource(CD.TG.TestTheLifecycleTableIsADocumentAnswer.ask_in_turn))
        self.assertIn("max_response_chars=2800", source)

        def names(got):
            text = str(got.get("reply") or "") + "\n" + str((got.get("data") or {}).get("table") or "" if isinstance(got.get("data"), dict) else "")
            return [r.split("|")[1].strip() for r in text.split("\n") if r.startswith("|")][2:]
        for cap in (1000, 1200, 1500, 2800):
            space = dict(vars(CD.TG))
            exec(source.replace("max_response_chars=2800", f"max_response_chars={cap}"), space)  # noqa: S102 - the same lab under another cap
            env = {"VC_MAX_RESPONSE_CHARS": str(cap), "NSX_MAX_RESPONSE_CHARS": str(cap)}
            with mock.patch.dict("os.environ", env), mock.patch.object(TestThroughTheGateway, "ask_in_turn", space["ask_in_turn"]):
                for tool, q in ((N, "세그먼트 전부 삭제해줘"), (V, "VM 목록이랑 클러스터 목록 보여줘")):
                    with self.subTest(q, cap=cap):
                        with mock.patch.dict("os.environ", {"BRCM_READ_ONLY_LINE": "off", "BRCM_HALF_ANSWER": "off"}):
                            page, rest = names(self.answer((tool, q))), names(self.answer((tool, q), (tool, "나머지 보여줘")))
                        self.assertTrue(page and rest)
                        self.assertEqual(names(self.answer((tool, q))), page)
                        self.assertEqual(names(self.answer((tool, q), (tool, "나머지 보여줘"))), rest)

    def test_how_many_documents_is_no_follow_up(self):
        """Right after an NSX document it was that document's next page (159, 12-29)."""
        before = (N, "nsx 매니저 백업을 하려면 어떻게 해?")
        for q in ("KB 문서 몇 개야?", "문서 몇 편 있어?"):
            self.assertIn("이 서버가 가진 문서", str(self.answer(before, (V, q))), q)
        from brcm_mcp.handover import _COUNTS_DOCUMENTS
        for q in ("관련 문서 몇 개야?", "해결 방법 KB 문서", "KB 문서 보여줘", "어떤 KB 봐야 해?", "해결 방법 알려줘", "VM 문서 몇 개야?"):
            self.assertIsNone(_COUNTS_DOCUMENTS.fullmatch(q), q)

    def test_the_cut_off_hosts_are_vcenters_after_any_nsx_answer(self):
        # NSX has none of its own to give, not even right after its nodes: it was a KB about something else (QA of #1178).
        for before in ((), ((N, "트랜스포트 노드 상태 보여줘"),), ((N, "Edge 노드 상태"),), ((N, "트랜스포트 노드 상태 보여줘"), (N, "나머지 보여줘")), ((N, "세그먼트 목록 보여줘"),)):
            for q in ("연결 끊긴 호스트 있어?", "연결 안 된 호스트 있어?", "응답 없는 호스트 있어?"):
                with self.subTest(q, after=[b[1] for b in before]):
                    self.assertIn("전체 4대 중 연결되지 않은 호스트 0대입니다.", str(self.answer(*before, (N, q))))

    def test_with_nothing_left_no_way_to_it_is_offered(self):
        got = self.answer((V, "호스트 목록 보여줘"), (V, "나머지는 필요 없어"))
        self.assertEqual(got["reply"].strip(), "나머지는 보여 드리지 않겠습니다.")
        got = self.answer((V, "나머지 전부 꺼줘"))
        self.assertEqual(got["reply"].strip(), "이 서버는 읽기 전용이라 나머지에 아무 작업도 하지 않았습니다.")
        self.assertEqual([R.answer(kind, more)["next"] for kind in (R.ORDERED, R.DECLINED) for more in (True, False)],
                         [["나머지 보여줘"], [], [], []])

    def test_the_question_behind_it_is_the_question(self):
        for listed, _page in self.LISTS:
            for q, alone in (("나머지는 됐고, 데이터스토어 목록 보여줘", "데이터스토어 목록 보여줘"), ("나머지는 필요 없고 호스트 목록 보여줘", "호스트 목록 보여줘")):
                with self.subTest(q, listed=listed[1]):
                    got = self.answer(listed, (V, q))
                    self.assertEqual(got, self.answer(listed, (V, alone)))
                    self.assertNotIn("번째", str(got))

    def test_a_plain_list_turned_down_beside_a_question(self):
        # K-76 of #1195: "호스트 목록은 필요 없어, 데이터스토어 용량" was answered with both.
        for q, alone in (("호스트 목록은 필요 없어, 데이터스토어 용량", "데이터스토어 용량"), ("호스트 목록은 필요없고 데이터스토어 용량 알려줘", "데이터스토어 용량 알려줘"), ("VM 목록은 안 봐도 돼, 클러스터 상태", "클러스터 상태"),
                         ("VM 리스트 필요 없어요. 데이터스토어 여유 공간", "데이터스토어 여유 공간"), ("VM 목록은 필요 없고, 클러스터별로 몇 대인지", "클러스터별로 몇 대인지"), ("VM 목록은 필요 없어. 클러스터별 총 대수", "클러스터별 총 대수"),
                         ("호스트 목록은 필요 없어, 클러스터별 대수만", "클러스터별 대수만"), ("VM 목록은 필요 없어, 호스트 몇 대야?", "호스트 몇 대야?"), ("VM 목록은 필요 없어, 호스트별 CPU 사용률", "호스트별 CPU 사용률"),
                         ("VM 목록은 필요 없어, 호스트별 데이터스토어 개수", "호스트별 데이터스토어 개수"), ("가상 머신 목록은 볼 필요 없습니다, 네트워크 목록 보여줘", "네트워크 목록 보여줘")):
            self.assertEqual(R.beside_a_declined_list(q), alone, q)
        self.assertEqual(self.answer((V, "호스트 목록은 필요 없어, 데이터스토어 용량")), self.answer((V, "데이터스토어 용량")))
        for q in ("호스트 목록은 필요 없어? 데이터스토어 용량", "호스트 목록은 필요 없어, 개수만", "VM 목록은 필요 없어, 호스트별 VM 수만", "호스트 목록은 필요 없어, 데이터스토어", "호스트 목록은 필요 없어, 호스트 CPU",
                  "VM 목록은 필요 없어, vmnic 상태", "호스트 목록 필요 없어", "호스트 목록은 필요해, 데이터스토어 용량", "호스트 목록이랑 데이터스토어 용량", "esx08 호스트 목록은 필요 없어, 데이터스토어 용량",
                  "꺼진 VM 목록은 필요 없어, 데이터스토어 용량", "호스트 목록은 필요 없어, 데이터스토어도 필요 없어", "호스트 목록은 필요 없어, 데이터스토어 말고 네트워크", "호스트 목록은 필요 없지 않아, 데이터스토어 용량",
                  "호스트 목록은 필요 없어지면, 데이터스토어 용량", "데이터스토어 용량, 호스트 목록은 필요 없어", "호스트 목록 말고 데이터스토어 용량", "",
                  # what is counted is said by the declined clause alone (QA of 11647048)
                  "VM 목록은 필요 없고 호스트마다 몇 대씩 있는지", "VM 목록은 필요 없고 호스트마다 대수만", "VM 목록은 필요 없어, 호스트당 평균 대수", "VM 목록은 필요 없어, 호스트 별로 개수만 알려줘",
                  "VM 목록은 필요 없어, 데이터스토어별 몇 대인지", "VM 리스트는 필요 없어, 네트워크별 개수", "VM 목록은 필요 없어, 호스트에 몇 대씩 있어?", "VM 목록은 필요 없어, 호스트별로 보여줘", "VM 목록은 필요 없어, 호스트 중 가장 많은 곳"):
            self.assertEqual(R.beside_a_declined_list(q), "", q)

    def test_the_hosts_cpu_and_memory_beside_a_declined_list(self):
        # The question alone was the hosts' names and power (QA of the 12-28 batch): the whole sentence has the table of their CPU and memory.
        for q in ("클러스터 목록은 필요 없고 호스트 CPU 많은 순", "클러스터 목록은 필요 없고 호스트 CPU 알려줘", "클러스터 목록은 필요 없고 호스트 메모리 부족한 것"):
            self.assertEqual(R.beside_a_declined_list(q), "", q)
            self.assertIn("CPU 평균", str(self.answer((V, q))), q)
        for alone in ("호스트 CPU 사용률", "호스트 메모리 사용률 상위 3개", "호스트 버전 알려줘", "데이터스토어 용량"):
            self.assertEqual(R.beside_a_declined_list(f"클러스터 목록은 필요 없고 {alone}"), alone)
        self.assertEqual(R.beside_a_declined_list("VM 목록은 필요 없고 호스트 메모리 알려줘"), "호스트 메모리 알려줘")      # whole, it was the VM list turned down

    def test_a_gateway_said_to_be_fine_before_the_cause_is_asked(self):
        # #1195: NSX read "게이트웨이는 정상이야" as a question about the gateway, and the sentence got a KB (345925 on 159).
        from brcm_mcp.handover import pair_clue_said
        for tool in (V, N):
            for q, sent in (("web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상이야 원인 알려줘", "web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상인데 원인 알려줘"),
                            ("sc-fill01 와 sc-mig01 핑 안 되는데 게이트웨이는 정상이야, 이유가 뭐야?", "sc-fill01 와 sc-mig01 핑 안 되는데 게이트웨이는 정상인데, 이유가 뭐야?")):
                self.assertEqual(pair_clue_said(q), sent)
                got = self.answer((tool, q))
                self.assertEqual(got, self.answer((tool, sent)), (tool, q))
                self.assertIn("분산 방화벽", str(got))
        for q in ("web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상이야? 원인 알려줘", "web-01 이랑 db-01 통신 불가인데 게이트웨이는 비정상이야 원인 알려줘", "web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상이야",
                  "web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상이 아니야 원인 알려줘", "web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상인데 원인 알려줘", "web-01 이랑 gw 통신 불가인데 게이트웨이는 정상이야 원인 알려줘",
                  "web-01 이랑 게이트웨이 통신 불가인데 게이트웨이는 정상이야 원인 알려줘", "esx08 이랑 esx09 통신 불가인데 게이트웨이는 정상이야 원인 알려줘", "web-01 이랑 db-01 통신 불가인데 DNS는 정상이야 원인 알려줘",
                  "web-01 말고 db-01 통신 불가인데 게이트웨이는 정상이야 원인 알려줘", "web-01 통신 불가인데 게이트웨이는 정상이야 원인 알려줘", "web-01 이랑 db-01 통신 가능한데 게이트웨이는 정상이야 원인 알려줘",
                  "web-01 이랑 db-01 통신 불가인데 게이트웨이는 정상이야 원인 알려주고 규칙도 보여줘", "게이트웨이는 정상이야?", "web-01 이랑 db-01 통신 불가인데 원인 알려줘"):
            self.assertEqual(pair_clue_said(q), "", q)

    def test_the_continuation_itself_is_as_it_was(self):
        for listed, page in self.LISTS:
            for q in ("나머지 보여줘", "나머지 다 보여줘", "나머지는?"):
                with self.subTest(q, listed=listed[1]):
                    self.assertIn(page, str(self.answer(listed, (listed[0], q))))


if __name__ == "__main__":
    unittest.main()
