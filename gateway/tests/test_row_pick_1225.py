"""A row of the last answer's table by its number (159 12-24): "메모리를 가장 많이 쓰는 VM 5개 보여줘" (Operations), then "1번 VM 상세 보여줘" --
"'1번 VM' 이라는 이름의 객체가 없습니다". The real products behind the hand-over, on test_incident's lab."""
import json
import os
import re
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_incident as TI  # noqa: E402
import test_legacy_targets as TL  # noqa: E402

from brcm_mcp import halfanswer as HA  # noqa: E402
from brcm_mcp import rowpick as R  # noqa: E402

V, O = "vcenter_query", "ops_query"
VMS = ("bvx-testvm02", "bvx-testvm01", "ks-llmtest4win", "[260905] esx09a-esx-07a", "bvx-testvm00")
TOP = {"status": "ok", "ok": True, "reply": "VM 메모리 사용률 현재(current) 상위 5개입니다. — 대상: VM 188개\n\n| 이름(Name) | 현재(current) | 단위(unit) |\n|---|---|---|\n"
       + "\n".join(f"| {n} | {90 - i}.0 | % |" for i, n in enumerate(VMS)),
       "used": {"op_id": "post_suite_api_api_resources_stats_latest_query", "resourceKind": "VirtualMachine"}, "next": []}

ROWS = ("1번 VM 상세 보여줘", "1번 VM 상세", "1번 vm 자세히 알려줘", "1번째 VM 정보", "1번 가상머신 상태", "첫 번째 VM 상세 보여줘", "첫번째 거 상세", "맨 위 VM 상세", "맨 위에 있는 VM 스냅샷 있어?", "제일 위 거 자세히",
        "1번 거 상세 보여줘", "1위 VM 상세 정보", "1번 상세 보여줘", "1번 VM 은 어느 호스트에 있어?", "1번 VM 의 스냅샷", "1번 VM CPU 메모리 사용량 추이", "1번 VM IP 뭐야?", "1번 VM 디스크랑 네트워크 보여줘",
        "앞 표의 1번 VM 상세", "위 목록에서 1번 VM 정보", "그 중 1번 VM 상세", "그럼 1번 VM 상세 보여줘", "1번 서버 상태", "1번 VM 괜찮아?", "1번 VM 최근 24시간 이벤트", "1번 VM", "details of the first one",
        "show me details of the first VM")
NOT_ROWS = ("1번 VM 말고 다른 VM", "1번 VM 빼고 상세", "1번 VM 이랑 2번 VM 비교", "1번 VM 과 bvx-testvm00 비교", "1번 더 보여줘", "한 번 더 보여줘", "1번", "1번 알림 상세", "2번 문서 보여줘", "3번 펼쳐줘", "2번 스냅샷 상세", "1번 디스크 정보", "VM 1번 재부팅한 적 있어?",
            "VM 10개 상세 보여줘", "1번 VM 이 왜 느린지 원인 분석", "1번 VM 꺼줘", "1번 VM 지워줘", "vmk1번 상태", "10.0.0.1번 VM 상세", "1번 VM 이면 어떻게 돼?", "1번 VM 상세 보여주고 2번도", "마지막 VM 상세", "VM 목록 보여줘",
            "첫 번째로 만든 VM 상세", "1번 VM 이었어?", "1번 VM 백업하는 방법")


class Lab(TI.Lab):
    """TI.Lab, and what the products were asked without the VM probe."""

    def asked(self):
        return [c for c in self.calls if "[vm-topology-only]" not in c[1]]


def lab(top=TOP):
    real = TI.OPS_T.service

    def service(client, cap=2800):
        svc = real(client, cap=cap)
        query = svc.query

        async def answer(request, **more):
            return dict(top) if request.startswith("메모리를 가장") else await query(request=request, **more)
        svc.query = answer
        return svc
    with mock.patch.object(TI.OPS_T, "service", service):
        return Lab()


def first(out):
    return str(out.get("reply") or out.get("suggested_reply") or out.get("headline") or "")


class TestTheSentence(unittest.TestCase):
    def test_which_sentences(self):
        for text in ROWS:
            got = R.said(text)
            self.assertIsNotNone(got, text)
            self.assertEqual(got.number, 1, text)
        for text in NOT_ROWS:
            self.assertIsNone(R.said(text), text)

    def test_the_number(self):
        for text, number in (("2번 VM 상세", 2), ("두 번째 VM 상세", 2), ("열 번째 VM 상세", 10), ("16번 VM 상세", 16), ("맨 아래 VM 상세", -1), ("details of the third host", 3)):
            self.assertEqual(R.said(text).number, number, text)

    def test_the_rows_words_in_name(self):
        for name in ("1번 VM", "1번", "첫 번째 VM", "1번 VM 상세 보여줘"):
            self.assertIsNotNone(R.said("1번 VM 상세 보여줘", name), name)
        self.assertEqual(R.said("상세 보여줘", "1번 VM").rest, " 상세 보여줘")
        for name in ("bvx-testvm00", "ks-mgmt-cl01"):
            self.assertIsNone(R.said("1번 VM 상세 보여줘", name), name)


    def test_a_piece_of_the_rows_words_in_name(self):
        for text, name in (("1번 VM 상세", "VM"), ("2번 호스트 상세 보여줘", "2"), ("2번 호스트 상세 보여줘", "2번"), ("1번 VM 상세", "vm")):
            self.assertIsNotNone(R.said(text, name), (text, name))
        for text, name in (("1번 VM 상세", "2"), ("1번 VM 상세", "esx08"), ("VM 상세", "VM")):
            self.assertIsNone(R.said(text, name), (text, name))

    def test_a_long_sentence_costs_nothing(self):
        import re
        import time
        began = time.monotonic()
        words = re.findall(r"[가-힣a-z]+", R._OF_IT) + ["어디에", "상세히", "이름이", "데이터 스토어", "사용률", "지난 7일"]
        for w in words:
            for joint in (" ", "", "에 ", "이", " 이랑 "):
                R.said(("1번 VM " + (w + joint) * 60)[:118] + "!x")
        self.assertLess(time.monotonic() - began, 5)


class TestTheTable(unittest.TestCase):
    def test_a_long_rule_costs_nothing(self):
        import time
        began = time.monotonic()
        for rule in ("-" * 400 + "+---", "| " + "- " * 400 + "+", "|" + ":-" * 400 + "x", "|" * 400 + "-x"):
            self.assertIsNone(R.read({"ok": True, "reply": f"| 이름 | x |\n{rule}\n| a | 1 |"}), rule[:20])
        self.assertFalse(R.drew({"ok": True, "reply": "```mermaid\nflowchart LR\n" + "n1[(" * 5000}))
        self.assertLess(time.monotonic() - began, 2)
        for rule in ("|---|---|", "| :--- | ---: |", "|-|-|", "---|---"):
            self.assertEqual(R.read({"ok": True, "reply": f"| 이름 | x |\n{rule}\n| a | 1 |"}).names, ["a"], rule)

    def table(self, head, rows, **more):
        text = "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(r) + " |" for r in rows])
        return R.read({"ok": True, "reply": f"제목\n\n{text}", **more})

    def test_a_table_of_names(self):
        got = R.read(TOP)
        self.assertEqual((got.names, got.kind, got.first), (list(VMS), "vm", 1))
        self.assertEqual(self.table(["순위", "VM", "통신량"], [["1", "a", "3"], ["2", "b", "1"]]).names, ["a", "b"])
        self.assertEqual(R.read({"ok": True, "data": {"_format": "columns+rows", "columns": ["name", "x"], "rows": [["a", 1], ["b", 2]]}, "used": {"op_id": "get_api_vcenter_vm"}}).kind, "vm")
        self.assertEqual(R.read({"ok": True, "data": [{"name": "h1"}, {"name": "h2"}], "used": {"op_id": "get_api_vcenter_host"}}).names, ["h1", "h2"])

    def test_what_is_none(self):
        self.assertIsNone(self.table(["항목", "값"], [["CPU", "4"]]))
        self.assertIsNone(self.table(["알림", "대상"], [["Host has lost connection", "esx11"]]))
        self.assertIsNone(self.table(["이름", "값"], [["a", "1"]], error="not_found"))
        self.assertIsNone(self.table(["이름", "값"], [["a", "1"]], used={"source": "gateway-issues"}))
        two = "| 이름 | x |\n|---|---|\n| a | 1 |\n\n| 이름 | x |\n|---|---|\n| b | 1 |"
        self.assertIsNone(R.read({"ok": True, "reply": two}))
        for payload in (None, "x", {}, {"ok": True, "reply": "표 없음"}, {"ok": True, "data": []}):
            self.assertIsNone(R.read(payload), payload)

    def test_what_is_no_name_is_no_row(self):
        got = self.table(["VM", "호스트"], [["(할당 없음)", "h1"], ["a", "h2"], ["b", "h2"], ["외 10대", ""], ["합계", "9"]])
        self.assertEqual(got.names, ["", "a", "b"])                                  # the rows after it keep their numbers
        self.assertIn("이름을 다 읽지 못했습니다", R.pick(got, R.said("1번 VM 상세"))[1])
        self.assertEqual(R.pick(got, R.said("맨 아래 VM 상세"))[0].name, "b")
        self.assertEqual(self.table(["VM", "x"], [["web\\|01", "1"], ["web|02", "1"], ["b", "2"]]).names, ["", "", "b"])
        self.assertIsNone(self.table(["VM", "x"], [["합계", "9"]]))

    def test_a_rank_that_does_not_start_at_one(self):
        rows = self.table(["순위", "VM", "x"], [[str(i), f"v{i}", "1"] for i in (6, 7, 8)])
        self.assertEqual(R.pick(rows, R.said("7번 VM 상세"))[0].name, "v7")
        self.assertEqual(R.pick(rows, R.said("맨 위 VM 상세"))[0].name, "v6")

    def test_a_table_of_an_unknown_kind(self):
        rows = self.table(["이름", "switch", "vlan"], [["mgmt-pg", "s", "1"], ["vmotion-pg", "s", "2"]])
        self.assertEqual(rows.kind, "")
        for text in ("2번 VM 상세", "2번 호스트 상세"):
            self.assertIn("표인지 알 수 없어", R.pick(rows, R.said(text))[1])
        for text in ("2번 상세", "2번상세", "2번 거 상세"):
            self.assertEqual(R.pick(rows, R.said(text))[0].request, "vmotion-pg 상세", text)
        self.assertEqual(self.table(["name", "ip", "power_state"], [["a", "1", "on"]]).kind, "vm")

    def test_a_name_cut_short_and_a_page(self):
        rows = R.read({"ok": True, "headline": "전체 188대 중 16~18번째를 표시합니다.", "data": {"table": "| name |\n|---|\n| a |\n| b… |\n| c |"}, "used": {"op_id": "get_api_vcenter_vm"}})
        self.assertEqual(rows.first, 16)
        for text, want in (("16번 VM 상세", "a"), ("18번 VM 상세", "c"), ("1번 VM 상세", "a"), ("맨 위 VM 상세", "a"), ("맨 아래 VM 상세", "c")):
            self.assertEqual(R.pick(rows, R.said(text))[0].name, want, text)
        self.assertIn("이름을 다 읽지 못했습니다", R.pick(rows, R.said("17번 VM 상세"))[1])
        self.assertIn("16~18번째 줄이라 '9번 VM' 이(가) 없습니다", R.pick(rows, R.said("9번 VM 상세"))[1])
        rows.names, rows.first = [str(i) for i in range(20)], 11                     # rows 11 to 30: "12번" is the second and the twelfth
        self.assertIn("분명하지 않습니다", R.pick(rows, R.said("12번 VM 상세"))[1])


class TestThroughTheGateway(unittest.TestCase):
    def test_the_case_of_159(self):
        for tool, request, more in ((V, "1번 VM 상세 보여줘", {"name": "1번 VM"}), (V, "1번 VM 상세 보여줘", {}), (V, "상세 보여줘", {"name": "1번 VM"}), (V, "맨 위 VM 상세 보여줘", {}),
                                    (V, "첫 번째 거 상세 보여줘", {})):
            with self.subTest(request=request, more=more):
                box = lab()
                box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
                out = box.ask(tool, request, **more)
                self.assertEqual(box.asked()[-1], (V, "bvx-testvm02 VM 상세 보여줘", "bvx-testvm02"))
                self.assertRegex(first(out), r"^앞 표의 (?:맨 위|1번째) 줄은 bvx-testvm02 입니다\. bvx-testvm02: 켜짐")

    def test_the_details_sent_to_operations_are_vcenters(self):
        # 158 12-28, five times in five: the model sent "1번 VM 상세 보여줘" to ops_query, which has no "상세" of a VM: "상세 정보를 찾을 수 없습니다".
        for request in ("1번 VM 상세 보여줘", "1번 VM 상세", "1번 VM 정보", "1번 VM 자세히 알려줘", "1번 VM 상세 정보 보여줘", "1번 상세 보여줘", "1번 VM 사양"):
            with self.subTest(request=request):
                box = lab()
                box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
                out = box.ask(O, request, metric="mem|usage_average")
                self.assertEqual((box.asked()[-1][0], box.asked()[-1][2]), (V, "bvx-testvm02"))
                self.assertRegex(first(out), r"^앞 표의 1번째 줄은 bvx-testvm02 입니다\. bvx-testvm02: 켜짐")

    def test_the_configuration_and_the_other_endings_are_vcenters_too(self):
        # #1195: sent to ops_query these had no route there, or no data.
        for request in ("1번 VM 구성", "1번 VM 설정", "1번 VM 구성 정보 알려줘", "1번 VM 상세 정보 있어?", "1번 VM 정보 있나요?", "1번 VM 사양이 뭐야?", "1번 VM 사양이 어떻게 돼?", "1번 VM 스펙 어떻게 되나요?", "details of the first VM",
                        "show me the info about the first vm"):
            with self.subTest(request=request):
                box = lab()
                box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
                out = box.ask(O, request)
                self.assertEqual((box.asked()[-1][0], box.asked()[-1][2]), (V, "bvx-testvm02"))
                self.assertRegex(first(out), r"^앞 표의 (?:맨 위|1번째) 줄은 bvx-testvm02 입니다\. bvx-testvm02: (?:켜짐|POWERED_ON)")
        for request, sent in (("2번 호스트 구성", "esx09.rainbow.lab 호스트 정보"), ("2번 호스트 사양이 어떻게 돼?", "esx09.rainbow.lab 호스트 정보")):
            box = lab()
            box.ask(V, "호스트 목록 보여줘")
            box.ask(O, request)
            self.assertEqual(box.asked()[-1][:2], (V, sent))
        for request in ("1번 VM 이면 어떻게 돼?", "1번 VM 상태가 어떻게 돼?", "1번 VM 말고 사양이 어떻게 돼?", "1번 VM 사양 변경하면 어떻게 돼?", "1번 VM 설정 변경 방법"):
            self.assertIsNone(R.said(request), request)
        for kind, request in (("vm", "1번 VM 구성도"), ("vm", "1번 VM 설정 있어?"), ("vm", "1번 VM 설정 이벤트"), ("vm", "status of the first VM"), ("datastore", "1번 데이터스토어 구성"), ("network", "1번 네트워크 설정")):
            self.assertEqual(R.pick(R.Rows(["x"], 1, kind, ""), R.said(request), O)[0].tool, "", request)

    def test_the_address_is_in_the_first_line(self):
        # T-04 of #1195: "앞 표의 1번째 줄은 … 입니다." and nothing more.
        for request in ("1번 VM IP 주소", "1번 VM IP 뭐야?", "1번 VM 아이피 알려줘", "1번 VM 의 IP 주소는?"):
            box = lab()
            box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
            self.assertRegex(first(box.ask(V, request)), r"^앞 표의 1번째 줄은 bvx-testvm02 입니다\. IP 주소: 10\.0\.0\.5 \(게스트 보고\)\.", request)
        rows = R.Rows(["a"], 1, "vm", "")
        row = R.pick(rows, R.said("1번 VM IP 주소"), V)[0]
        for payload in ({"error": "not_found", "data": {"ip_address": "10.0.0.5"}}, {"ok": True, "data": {"ip_address": None}}, {"ok": True, "data": [{"ip_address": "10.0.0.5"}]},
                        {"ok": True, "reply": "이름: a", "data": {"ip_address": "10.0.0.5"}}, {"ok": True, "headline": "a IP: 10.0.0.5", "data": {"ip_address": "10.0.0.5"}}, "x"):
            self.assertIs(R.with_address(payload, row), payload)
        for request in ("1번 VM IP 주소랑 디스크", "1번 VM 네트워크", "1번 VM 상세"):
            self.assertFalse(R.pick(rows, R.said(request), V)[0].address, request)
        self.assertFalse(R.pick(R.Rows(["a"], 1, "host", ""), R.said("1번 호스트 IP 주소"), V)[0].address)

    def test_the_details_of_every_kind(self):
        for kind in ("vm", "host", "datastore", "cluster", "network"):
            self.assertEqual(R.pick(R.Rows(["x"], 1, kind, ""), R.said("1번 상세"), O)[0].tool, V, kind)
        box = lab()
        box.ask(O, "호스트 목록")
        box.ask(O, "2번 호스트 상세 보여줘")
        self.assertEqual((box.asked()[-1][0], box.asked()[-1][2]), (V, "esx09.rainbow.lab"))

    def test_a_row_that_vcenter_does_not_have(self):
        for name in ("ghost-old-vm77", "esx09-holodeck-911b"):
            with self.subTest(name=name):
                box = lab(dict(TOP, reply=TOP["reply"].replace("bvx-testvm02", name)))
                box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
                out = box.ask(O, "1번 VM 상세 보여줘")
                self.assertEqual(out["error"], "not_found")
                self.assertEqual(out["headline"], f"앞 표의 1번째 줄은 {name} 입니다. {name} VM 은(는) 앞 표에는 있으나 이 vCenter 에서 찾지 못했습니다. "
                                                  "지워졌거나 다른 vCenter 의 것일 수 있습니다.")

    def test_what_operations_answers_stays_there(self):
        rows = R.Rows(["a-vm"], 1, "vm", "")
        for request in ("1번 VM 상태", "1번 VM CPU 메모리 사용량 추이", "1번 VM 알림", "1번 VM 최근 24시간 CPU", "1번 VM 업타임", "1번 VM 괜찮아?", "1번 VM 상세 알림", "1번 VM 정보와 CPU 추이"):
            said = R.said(request)
            if said is not None:
                self.assertEqual(R.pick(rows, said, O)[0].tool, "", request)
        self.assertEqual(R.pick(rows, R.said("1번 VM 상세"), V)[0].tool, "")
        self.assertEqual(R.pick(R.Rows(["x"], 1, "", ""), R.said("1번 상세"), O)[0].tool, "")          # not known what it is
        box = Lab(mounted=("ops", "logs"))                                                                # and without vCenter
        box.ask(O, "호스트 목록")
        box.ask(O, "2번 호스트 상세")
        self.assertEqual(box.asked()[-1][0], O)

    def test_the_answer_is_the_one_the_name_gets(self):
        box, other = lab(), lab()
        box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
        out, want = box.ask(V, "3번 VM 스냅샷 있어?"), other.ask(V, "ks-llmtest4win VM 스냅샷 있어?", name="ks-llmtest4win")
        self.assertEqual(first(out), "앞 표의 3번째 줄은 ks-llmtest4win 입니다. " + first(want))
        self.assertEqual(out.get("data"), want.get("data"))

    def test_the_next_row_and_this_vm(self):
        box = lab()
        for tool, text in ((O, "메모리를 가장 많이 쓰는 VM 5개 보여줘"), (V, "1번 VM 상세 보여줘"), (V, "4번 VM 상세 보여줘")):
            out = box.ask(tool, text)
        self.assertIn("4번째 줄은 [260905] esx09a-esx-07a 입니다", first(out))
        self.assertIn("[260905] esx09a-esx-07a", str(box.ask(V, "이 VM 스냅샷")))

    def test_after_vcenters_own_list_and_its_next_page(self):
        box = lab()
        box.ask(V, "VM 목록 보여줘")
        self.assertIn("15줄이라 '16번 VM' 이(가) 없습니다", first(box.ask(V, "16번 VM 상세 보여줘")))      # and the list goes on after it
        page = box.ask(V, "나머지 보여줘")
        self.assertIn("16~30번째", str(page))
        self.assertIn("16번째 줄은 [260905] esx09a-esx-15a 입니다", first(box.ask(V, "16번 VM 상세 보여줘")))
        box = lab()
        box.ask(V, "VM 목록 보여줘")
        self.assertIn("1번째 줄은 bvx-testvm00", first(box.ask(V, "1번 VM 상세 보여줘")))

    def test_there_is_no_such_row(self):
        for before, text, want in (((), "1번 VM 상세 보여줘", "이름이 있는 표가 없어 '1번 VM' 이(가) 무엇인지 알 수 없습니다"),
                                   (((O, "메모리를 가장 많이 쓰는 VM 5개 보여줘"),), "7번 VM 상세", "5줄이라 '7번 VM' 이(가) 없습니다"),
                                   (((O, "메모리를 가장 많이 쓰는 VM 5개 보여줘"),), "1번 호스트 상세", "VM 의 표라 '1번 호스트' 이(가) 없습니다"),
                                   (((V, "VM 목록 보여줘"), (O, "알림 보여줘")), "1번 VM 상세", "이름이 있는 표가 없어")):
            with self.subTest(text, before=before):
                box = lab()
                for tool, q in before:
                    box.ask(tool, q)
                count = len(box.asked())
                out = box.ask(V, text)
                self.assertIn(want, first(out))
                self.assertEqual(len(box.asked()), count)                   # no product was asked, and no list stood in
                self.assertTrue(out["next"])
                if "7번" in text:                                            # and the table is still the one before
                    self.assertIn("2번째 줄은 bvx-testvm01", first(box.ask(V, "2번 VM 상세")))

    def test_an_object_really_called_that_goes_first(self):
        box = lab()
        with mock.patch.dict(TI.VC_DEMO.VMS[7], {"name": "1번 VM"}):
            box.ask(O, "메모리를 가장 많이 쓰는 VM 5개 보여줘")
            out = box.ask(V, "1번 VM 상세 보여줘")
        self.assertEqual(box.asked()[-1], (V, "1번 VM 상세 보여줘", "1번 VM"))
        self.assertNotIn("앞 표의", first(out))

    def test_a_pictures_number_is_vcenters(self):
        for picture in ("구성도 보여줘", "rainbow-cluster 구성도", "호스트 토폴로지"):
            for text, want in (("3번 호스트 정보", "esx08"), ("3번 정보", "esx08"), ("6번 호스트 상세 보여줘", "esx09"), ("4번 VM 상세", "esx09a-esx-08a")):
                with self.subTest(picture, text=text):
                    box = lab()
                    box.ask(V, "VM 목록 보여줘")                                      # and not a row of the list before it
                    box.ask(V, picture)
                    out = box.ask(V, text)
                    self.assertEqual(box.asked()[-1][1], text)                      # as it was said
                    self.assertIn(want, first(out))
                    self.assertNotIn("앞 표의", first(out))

    def test_a_picture_drawn_for_a_row_takes_the_tables_place(self):
        turn = types.SimpleNamespace(rows=R.Rows(["a", "b"], 1, "host", ""), drawn_at=None)
        R.after(turn, True, {"ok": True, "reply": "```mermaid\n---\ntitle: x\n---\nflowchart LR\nn1[① 호스트: a]\n```\n\n| 클러스터 | 호스트 |\n|---|---|\n| c | a |"})
        self.assertIsNone(turn.rows)
        self.assertIsNotNone(turn.drawn_at)
        for text in ("```mermaid\npie title ① x\n```", "```mermaid\n---\ntitle: x\n---\nflowchart LR\nn1[호스트: a]\n```\n① 설명", "flowchart LR\nn1[① a]"):
            self.assertFalse(R.drew({"ok": True, "reply": text}), text)

    def test_a_row_answered_with_a_list_leaves_the_table(self):
        for listing, row, text, want in (("호스트 목록 보여줘", "1번 호스트 nic 상태", "2번 호스트 상세", "esx09.rainbow.lab"),
                                         ("클러스터 목록 보여줘", "2번 클러스터 호스트", "1번 클러스터 상태", "mgmt-cluster"),
                                         ("데이터스토어 목록 보여줘", "1번 데이터스토어 상세", "2번 데이터스토어 상세", "rainbow-sr02-ds-02")):
            with self.subTest(row):
                box = lab()
                box.ask(V, listing)
                box.ask(V, row)
                self.assertIn(f"줄은 {want} 입니다", first(box.ask(V, text)))
        # The VMs of that datastore are on the screen too: a row said as a VM's is theirs.
        box = lab()
        box.ask(V, "데이터스토어 목록 보여줘")
        shown = R.read(box.ask(V, "1번 데이터스토어 상세"))
        self.assertIn(f"2번째 줄은 {shown.names[1]} 입니다", first(box.ask(V, "2번 VM 상세")))
        self.assertIn("2번째 줄은 rainbow-sr02-ds-02", first(box.ask(V, "2번 상세")))

    def test_a_short_question_leaves_the_table(self):
        box = lab()
        for tool, text in ((O, "메모리를 가장 많이 쓰는 VM 5개 보여줘"), (V, "1번 VM 상세"), (V, "디스크는?")):
            box.ask(tool, text)
        self.assertIn("2번째 줄은 bvx-testvm01", first(box.ask(V, "2번 VM 상세")))
        box.ask(V, "bvx-testvm00 상세 보여줘", name="bvx-testvm00")                    # by its name, one of the table's too
        self.assertIn("2번째 줄은 bvx-testvm01", first(box.ask(V, "2번 VM 상세")))
        box.ask(V, "rainbow-mgmt-vcf-workload-033 상세 보여줘", name="rainbow-mgmt-vcf-workload-033")      # one that is not
        self.assertIn("이름이 있는 표가 없어", first(box.ask(V, "2번 VM 상세")))

    def test_the_other_sentences_and_the_switch(self):
        box = lab()
        box.ask(V, "VM 목록 보여줘")
        for text in ("1번 VM 말고 다른 VM", "1번 VM 꺼줘", "3번 정보 말고"):
            box.ask(V, text)
            self.assertEqual(box.asked()[-1][1], text)
        with mock.patch.dict(os.environ, {"BRCM_ROW_PICK": "off"}):
            box.ask(V, "VM 목록 보여줘")
            box.ask(V, "1번 VM 상세 보여줘")
            self.assertEqual(box.asked()[-1][1], "1번 VM 상세 보여줘")

    def test_a_row_really_called_that_and_the_time_it_is_kept(self):
        box = lab()
        with mock.patch.dict(TI.VC_DEMO.VMS[3], {"name": "1번 VM"}):
            box.ask(V, "VM 목록 보여줘")
            box.ask(V, "1번 VM 상세 보여줘")
            self.assertEqual(box.calls[-1][1], "1번 VM 상세 보여줘")                   # the name on the screen, not the first row; no probe either
            for text in ("1번 VM 말고 다른 VM", "1번 VM 빼고 VM 목록"):                          # neither that VM nor the first row
                box.ask(V, "VM 목록 보여줘")
                out = box.ask(V, text)
                self.assertEqual(box.calls[-1][1], text)
                self.assertNotIn("앞 표의", first(out))
        for passed, want in ((-5, "1번째 줄은 bvx-testvm00"), (5, "이름이 있는 표가 없어")):
            box = lab()
            box.ask(V, "VM 목록 보여줘")
            now = R.time.monotonic()
            with mock.patch.object(R, "time", types.SimpleNamespace(monotonic=lambda: now + R.askback.ttl() + passed)):
                self.assertIn(want, first(box.ask(V, "1번 VM 상세 보여줘")))
        turn = types.SimpleNamespace(rows=None, drawn_at=R.time.monotonic() - R.askback.ttl() - 5)
        R.expire(turn)
        self.assertIsNone(turn.drawn_at)

    def test_a_registered_copys_table_is_asked_of_that_copy(self):
        import test_legacy_targets as L
        from brcm_mcp import infra, targets
        self.addCleanup(infra.configure, [])
        self.addCleanup(targets.configure, [])
        box = L.Lab()
        turn_rows = R.Rows(["old-vm-01"], 1, "vm", "legacy/ks-vcs7")
        with mock.patch.object(R, "read", return_value=turn_rows):
            box.ask(V, "ks-vcs7 VM 목록 보여줘")
        before = len(L.asked(box.vc9))
        box.ask(V, "1번 VM 상세 보여줘")
        self.assertIn("old-vm-01", str(L.asked(box.vc7)[-1]))
        self.assertEqual(len(L.asked(box.vc9)), before)

    def test_the_line_is_never_left_out(self):
        line, cap = "앞 표의 1번째 줄은 a 입니다.", R.infraline.cap("vcenter")
        size = next(n for n in range(200) if R.wire_len({"ok": True, "headline": "VM 58대", "data": {"table": f"| vm-000 | {'y' * 30} |\n" * (n + 1)}}) > cap - 20)
        table = "| name | x |\n|---|---|\n" + "\n".join(f"| vm-{i:03} | {'y' * 30} |" for i in range(size))
        for payload in ({"ok": True, "headline": "VM 58대", "data": {"table": table}}, {"ok": True, "reply": f"VM 58대\n\n{table}"},
                        {"ok": True, "headline": "VM", "data": [{"name": f"vm-{i:03}", "x": "y" * 30} for i in range(35)]},
                        {"ok": True, "headline": "x" * (cap - 60), "next": ["가" * 20]}, {"ok": True, "headline": "x" * (cap - 40)}):
            with self.subTest(str(payload)[:60]):
                self.assertLessEqual(R.wire_len(payload), cap + 300)
                out = R.headed(payload, line, "vcenter")
                self.assertTrue(first(out).startswith(line))
                self.assertLessEqual(R.wire_len(out), cap)
        out = R.headed({"ok": True, "headline": "VM 58대", "data": {"table": table}}, line, "vcenter")
        self.assertRegex(out["headline"], r"표의 끝 \d+줄은 뺐습니다\(vm-\d{3}")
        self.assertIn("vm-000", out["data"]["table"])


class TestWhatDoesNotFit(unittest.TestCase):
    """QA round 2 of fdf8c2aa."""

    def test_a_long_text_loses_its_end_and_not_everything(self):
        line, cap = "앞 표의 1번째 줄은 a 입니다.", R.infraline.cap("logs")
        text = "로그 요약\n" + "\n".join(f"{i}번째 줄 오류 내용" for i in range(400))
        for payload in ({"ok": True, "reply": text[:cap - 60]}, {"ok": True, "reply": text[:cap // 2], "suggested_reply": text[:cap // 2 - 60]}, {"ok": True, "headline": text}):
            with self.subTest(str(payload)[:40]):
                out = R.headed(payload, line, "logs")
                self.assertTrue(first(out).startswith(f"{line} 로그 요약\n0번째 줄"))
                self.assertIn("뒷부분은 잘랐습니다", first(out))
                self.assertTrue(cap * 0.8 < R.wire_len(out) <= cap, R.wire_len(out))
        drawn = "설명입니다.\n\n```mermaid\nflowchart LR\n" + "n1[a]-->n2[b]\n" * 200 + "```"
        out = R.headed({"ok": True, "reply": drawn}, line, "vcenter")
        self.assertNotIn("```", out["reply"])                                          # no half of a picture
        self.assertIn("설명입니다.", out["reply"])

    def test_the_rows_left_out_are_named(self):
        # "나머지 보여줘" goes on behind the page as the product cut it: the rows this line took were in neither.
        box = lab()
        with mock.patch.dict(os.environ, {"VC_MAX_RESPONSE_CHARS": "1500"}):
            box.ask(V, "데이터스토어 목록 보여줘")
            full = lab().ask(V, "rainbow-sr01-ds-01 데이터스토어 상세", name="rainbow-sr01-ds-01")
            out = box.ask(V, "1번 데이터스토어 상세")
            rest = R.read(box.ask(V, "나머지 보여줘")).names
        whole, shown = R.read(full).names, R.read(out).names
        gone = [n for n in whole if n not in shown and n not in rest]
        self.assertTrue(gone)
        for name in gone:
            self.assertIn(name, first(out))

    def test_the_last_row_is_the_last_one_shown(self):
        box = lab()
        with mock.patch.dict(os.environ, {"VC_MAX_RESPONSE_CHARS": "1500"}):
            box.ask(V, "데이터스토어 목록 보여줘")
            shown = R.read(box.ask(V, "1번 데이터스토어 상세")).names
            self.assertIn(f"맨 아래 줄은 {shown[-1]} 입니다", first(box.ask(V, "맨 아래 VM 상세")))
            self.assertIn("맨 아래 줄은 rainbow-sr03-ds-03 입니다", first(box.ask(V, "맨 아래 거 상세")))


class TestWhatIsAskedOfARowAndNotRead(unittest.TestCase):

    def test_it_goes_to_the_product_as_it_was_asked(self):
        # Refused with "번호로 물으면 읽지 못합니다", "2번 호스트 시리얼 번호" lost a table that had the answer in it (QA of 5b96a776): so where the product does not cut to
        # a name, and where there is no such row.
        for listed, asked in (("호스트 목록 보여줘", "2번 호스트 연결 상태"), ("호스트 목록 보여줘", "9번 호스트 시리얼 번호"), ("VM 목록 보여줘", "2번 호스트 시리얼 번호"), ("클러스터 목록", "9번 클러스터 HA 상태"), ("VM 목록 보여줘", "2번 데이터스토어 여유 공간")):
            box = lab()
            box.ask(V, listed)
            out = box.ask(V, asked)
            self.assertNotIn("읽지 못합니다", first(out), asked)
            self.assertEqual(box.asked()[-1][1], asked)
            self.assertFalse(out.get("error"), asked)

    def test_that_host_of_a_vm_after_another_host(self):
        box = lab()
        box.ask(V, "esx08 버전")
        out = box.ask(V, "bvx-testvm01 돌고 있는 그 호스트 뭐야?")
        self.assertIn("호스트 esx09.rainbow.lab 에 있습니다", str(out.get("headline")))
        self.assertFalse(out.get("error"))

    def test_the_vms_of_a_network_are_as_they_were(self):
        # By the network's name no VM came at all.
        box = lab()
        box.ask(V, "네트워크 목록")
        self.assertNotIn("줄은", first(box.ask(V, "1번 네트워크 VM 목록")))
        self.assertEqual(box.asked()[-1][1], "1번 네트워크 VM 목록")

    def test_by_the_rows_name(self):
        # Every host's row and no word on the number; "2번 VM 켜져 있어?" was the 125 that are on.
        for listed, asked, name, holds in (
                ("호스트 목록 보여줘", "2번 호스트 시리얼 번호", "esx09.rainbow.lab", "J30AB101"), ("호스트 목록 보여줘", "2번 호스트 ESXi 버전은?", "esx09.rainbow.lab", "9.1.0"), ("호스트 목록 보여줘", "2번 호스트 VM 몇 대야?", "esx09.rainbow.lab", "47대"),
                ("호스트 목록 보여줘", "2번 호스트 유지보수 모드야?", "esx09.rainbow.lab", "유지보수 모드가 아닙니다"), ("데이터스토어 목록 보여줘", "1번 데이터스토어 여유 공간 알려줘", "rainbow-sr01-ds-01", "남은 508 GB"),
                ("데이터스토어 목록 보여줘", "1번 데이터스토어 VM 몇 대야?", "rainbow-sr01-ds-01", "32대"), ("데이터스토어 목록 보여줘", "1번 데이터스토어에 어떤 VM 이 있어?", "rainbow-sr01-ds-01", "32대"),
                ("클러스터 목록", "2번 클러스터 HA 상태", "rainbow-cluster", "HA on"), ("클러스터 목록", "1번 클러스터 DRS 꺼져 있어?", "mgmt-cluster", "DRS off"), ("클러스터 목록", "2번 클러스터 호스트 목록", "rainbow-cluster", "esx08"),
                ("VM 목록 보여줘", "2번 VM 생성일", "bvx-testvm01", "created"), ("VM 목록 보여줘", "2번 VM은 언제 만들었어?", "bvx-testvm01", "created"), ("VM 목록 보여줘", "2번 VM 켜져 있어?", "bvx-testvm01", "POWERED_ON")):
            box = lab()
            box.ask(V, listed)
            out = box.ask(V, asked)
            with self.subTest(asked):
                self.assertIn(f"줄은 {name} 입니다.", first(out))
                self.assertIn(holds, json.dumps(out, ensure_ascii=False))
        for state in ("꺼진", "켜진", "꺼져 있는", "켜져 있는", "전원이 꺼진"):
            self.assertEqual(R.said(f"2번 호스트의 {state} VM 목록").rest, f"의 {state} VM 목록")
        for q in ("2번 호스트 말고 모델", "2번 호스트 왜 느려?", "2번 호스트랑 3번 호스트 시리얼 번호", "2번 알람 시리얼 번호", "2번 VM 켜줘", "2번 VM 왜 꺼져 있어?"):
            self.assertIsNone(R.said(q), q)

    # What is asked, in the words people ask it in, and the one form it is sent in (rowpick._ASKED_OF).
    FORMS = (("데이터스토어", " 여유 공간", ("여유 공간", "의 여유 공간은?", "남은 용량이 얼마나 돼요?", "빈 공간 얼마야?", "전체 용량", "총 용량 알려줘", "여유 공간 얼마나 남았나요?", "얼마나 남았어?", "얼마나 남았어요?", "얼마나 남았지?")),
             ("데이터스토어", " VM 몇 대야?", ("VM 몇 대야?", "에 VM 이 몇 개 있어?")), ("데이터스토어", " VM 목록", ("에 어떤 VM 이 있어?", "에 무슨 VM들이 있나요?")),
             ("클러스터", " HA 켜져 있어?", ("HA 상태", "HA는 켜져 있어?")), ("클러스터", " DRS 켜져 있어?", ("DRS 상태 알려줘", "DRS 꺼져 있나요?")), ("클러스터", " 호스트 목록", ("호스트 목록", "의 호스트 목록 보여줘")),
             ("클러스터", " 호스트 몇 대야?", ("호스트 몇 대야?", "호스트는 몇 대 있어요?")), ("클러스터", " VM 몇 대야?", ("VM 몇 대야?", "에 VM 이 몇 대 있어?")),
             ("호스트", " 모델", ("모델", "모델명은?")), ("호스트", " 시리얼 번호", ("시리얼", "의 시리얼 넘버는?")), ("호스트", " 제조사", ("제조사", "제조사는?")), ("호스트", " 유지보수 모드야?", ("유지보수 모드야?", "유지 보수 모드 상태")),
             ("호스트", " ESXi 버전", ("ESXi 버전", "esxi 버전은?")), ("호스트", " VM 몇 대야?", ("VM 몇 대야?", "에 VM 이 몇 대 있어?")), ("VM", " 생성일", ("생성일", "은 언제 만들었어?", "언제 생성됐나요?")), ("VM", " 켜져 있어?", ("켜져 있어?", "은 꺼져 있나요?")))

    def test_each_question_is_sent_in_its_one_form(self):
        # As it was written "얼마나 남았지?" was a list of VMs under a line about the datastore (F2, QA of 32089eaf).
        for thing, sent, asks in self.FORMS:
            for ask in asks:
                got = R.said(f"2번 {thing}{'' if ask[0] in '의에은' else ' '}{ask}")
                self.assertEqual((got and got.number, got and got.rest, got and got.tool), (2, sent, V), (thing, ask))

    def test_and_to_vcenter_whichever_tool_it_came_to(self):
        # "ops_query" had no such datastore, and the table that was there before the number was read went (F3).
        for listed, asked, sent, holds in (("데이터스토어 목록 보여줘", "1번 데이터스토어 얼마나 남았지?", "rainbow-sr01-ds-01 데이터스토어 여유 공간", "남은 508 GB"), ("호스트 목록 보여줘", "2번 호스트 시리얼 번호", "esx09.rainbow.lab 호스트 시리얼 번호", "J30AB101")):
            for tool in (V, O):
                box = lab()
                box.ask(V, listed)
                out = box.ask(tool, asked)
                self.assertEqual(box.asked()[-1][:2], (V, sent), tool)
                self.assertIn(holds, json.dumps(out, ensure_ascii=False), tool)
        box = lab()
        box.ask(V, "호스트 목록 보여줘")
        box.ask(O, "2번 호스트 CPU 사용률")
        self.assertEqual(box.asked()[-1][:2], (O, "esx09.rainbow.lab 호스트 CPU 사용률"))

    HOSTS = ("클러스터 목록", "2번 클러스터 호스트 목록")

    def test_the_tables_a_list_was_opened_from_are_kept(self):
        # Only one list was kept under a table: the hosts of a cluster went for the VMs of one of them (G1, QA of 61d86af2), or for its one line (F1).
        for turns, line in (
                ((*self.HOSTS, "2번 호스트 VM 목록", "3번 호스트 상세"), "3번째 줄은 esx10.rainbow.lab 입니다."), ((*self.HOSTS, "2번 호스트 VM 목록", "3번 호스트 VM 목록"), "3번째 줄은 esx10.rainbow.lab 입니다."),
                ((*self.HOSTS, "2번 호스트 VM 목록", "1번 VM 상세", "3번 호스트 상세"), "3번째 줄은 esx10.rainbow.lab 입니다."), ((*self.HOSTS, "2번 호스트 시리얼 번호", "esx10 상세", "1번 호스트 상세"), "1번째 줄은 esx08.rainbow.lab 입니다."),
                ((*self.HOSTS, "2번 호스트 시리얼 번호", "이 호스트들 업타임"), "앞 표의 호스트 4대("), ((*self.HOSTS, "2번 호스트 VM 목록", "이 호스트들 업타임"), "앞 표의 호스트 4대("),
                ((*self.HOSTS, "2번 호스트 시리얼 번호", "1번 호스트 상세"), "1번째 줄은 esx08.rainbow.lab 입니다."), ((*self.HOSTS, "2번 호스트 VM 목록", "2번 클러스터 HA 상태"), "2번째 줄은 rainbow-cluster 입니다."),
                ((*self.HOSTS, "2번 상세"), "2번째 줄은 esx09.rainbow.lab 입니다."), (("데이터스토어 목록", "1번 데이터스토어 VM 목록", "2번 상세"), "2번째 줄은 rainbow-sr02-ds-02 입니다.")):
            box = lab()
            for q in turns:
                out = box.ask(V, q)
            self.assertIn(line, first(out), turns)

    def test_a_number_is_of_the_list_opened_last(self):
        for turns, on in (((*self.HOSTS, "2번 호스트 VM 목록", "1번 VM 상세"), "esx09.rainbow.lab"), ((*self.HOSTS, "2번 호스트 VM 목록", "3번 호스트 VM 목록", "1번 VM 상세"), "esx10.rainbow.lab")):
            box = lab()
            for q in turns:
                out = box.ask(V, q)
            self.assertRegex(first(out), rf"1번째 줄은 (.+) 입니다\. \1: \S+, {re.escape(on)} ", turns)
        box = lab()
        for q in ("데이터스토어 목록", "1번 데이터스토어 VM 목록", "2번 데이터스토어 VM 목록"):
            out = box.ask(V, q)
        self.assertIn(f"1번째 줄은 {R.read(out).names[0]} 입니다.", first(box.ask(V, "1번 VM 상세")))

    def test_a_list_with_nothing_in_it_ends_the_one_before(self):
        # "1번 VM 상세" after the none that are off on the second datastore was the first of the first one's (G3).
        for listed in ("1번 데이터스토어 VM 목록", "1번 데이터스토어에 어떤 VM 이 있어?"):
            box = lab()
            for q in ("데이터스토어 목록", listed, "1번 데이터스토어의 꺼진 VM"):
                out = box.ask(V, q)
            self.assertIn("0대가 해당합니다", first(out))
            self.assertIn("데이터스토어 의 표라 '1번 VM' 이(가) 없습니다", first(box.ask(V, "1번 VM 상세")), listed)
            self.assertIn("2번째 줄은 rainbow-sr02-ds-02 입니다.", first(box.ask(V, "2번 데이터스토어 상세")), listed)

    def test_where_a_list_goes(self):
        def listing(line, column, *names, target=""):
            return dict({"ok": True, "headline": line, "data": [{"name": n, column: "x"} for n in names], "used": {"source": "vsphere-sdk"}}, **({"target": target} if target else {}))

        def vms(*names):
            return listing(f"전체 145대 중 {len(names)}대가 해당합니다.", "power_state", *names)

        def ask(q):
            return R.pick(turn.rows, R.said(q))[0]
        turn = types.SimpleNamespace(rows=None, drawn_at=None)
        R.after(turn, False, listing("데이터스토어 2개를 표시합니다.", "type", "a-ds", "b-ds", target="vc7"))
        R.after(turn, True, vms("vm-a", "vm-b"), ask("1번 데이터스토어 VM 목록"))
        self.assertEqual((ask("2번 VM 상세").name, ask("2번 VM 상세").table.target), ("vm-b", "vc7"))                # whose the rows are goes with them
        R.after(turn, True, vms("vm-b"), ask("2번 VM 생성일"))                                                       # the row itself
        self.assertEqual(ask("1번 VM 상세").name, "vm-a")
        R.after(turn, True, vms("vm-b"), ask("2번 데이터스토어 VM 목록"))                                            # on two datastores, and alone on this one
        self.assertEqual(ask("1번 VM 상세").name, "vm-b")
        R.after(turn, True, {"ok": True, "headline": "b-ds: 남은 5 GB."}, ask("2번 데이터스토어 여유 공간"))
        self.assertEqual(ask("1번 VM 상세").name, "vm-b")                                                            # no list was asked for
        R.after(turn, True, vms("vm-b", "vm-b"), ask("1번 VM 상세"))                                                 # its snapshots, a row each: no list of VMs to pick from
        self.assertEqual((ask("1번 VM 상세").name, ask("2번 상세").name), ("vm-b", "b-ds"))
        # A list of a third kind, opened from the list under the table: the three stay.
        R.after(turn, True, listing("호스트 2대를 표시합니다.", "connection_state", "h-1", "h-2"), ask("1번 VM 상세"))
        self.assertEqual([ask(q).name for q in ("2번 호스트 상세", "1번 VM 상세", "2번 데이터스토어 상세")], ["h-2", "vm-b", "b-ds"])
        # Of a row of the table below, what was opened from the other row goes.
        R.after(turn, True, vms("vm-c", "vm-d"), ask("1번 데이터스토어 VM 목록"))
        self.assertEqual((ask("2번 VM 상세").name, ask("2번 상세").name, ask("1번 호스트 상세")), ("vm-d", "b-ds", None))
        # Of two tables of one kind the nearer, and whose its rows are is its own word, not that of the table in front.
        R.after(turn, True, dict(listing("호스트 2대를 표시합니다.", "connection_state", "h-3", "h-4"), target="vc9"), ask("1번 VM 상세"))
        R.after(turn, True, vms("vm-e", "vm-f"), ask("2번 호스트 VM 목록"))
        self.assertEqual((ask("2번 VM 상세").name, ask("2번 VM 상세").table.target), ("vm-f", "vc9"))
        self.assertEqual((ask("1번 호스트 상세").name, ask("1번 데이터스토어 상세").table.target), ("h-3", "vc7"))
        R.after(turn, True, listing("네트워크 2개를 표시합니다.", "vlan", "n-1", "n-2"), ask("1번 데이터스토어 상세"))
        self.assertEqual(turn.rows.given.target, "vc7")

    def test_the_lists_that_one_row_gave_stay(self):
        # "2번 클러스터 VM 목록" after "2번 클러스터 호스트 목록" took the hosts away, and "3번 호스트 상세" had no table (G4 of #1238).
        for turns, line in (((*self.HOSTS, "2번 클러스터 VM 목록", "3번 호스트 상세"), "3번째 줄은 esx10.rainbow.lab 입니다."),
                            ((*self.HOSTS, "2번 클러스터 VM 목록", "3번 VM 상세"), "3번째 줄은"), ((*self.HOSTS, "2번 클러스터 VM 목록", "2번 클러스터 HA 상태"), "2번째 줄은 rainbow-cluster 입니다."),
                            ((*self.HOSTS, "1번 호스트 VM 목록", "2번 클러스터 VM 목록", "3번 호스트 상세"), "3번째 줄은 esx10.rainbow.lab 입니다.")):
            box = lab()
            for q in turns:
                out = box.ask(V, q)
            self.assertIn(line, first(out), turns)

    def test_what_was_opened_from_a_list_that_stays_stays(self):
        def listed(*names, column="connection_state"):
            return {"ok": True, "headline": "표시합니다.", "data": [{"name": n, column: "x"} for n in names], "used": {"op_id": {"h": "get_api_vcenter_host", "v": "get_api_vcenter_vm", "c": "get_api_vcenter_cluster", "d": "get_api_vcenter_datastore"}[names[0][0]]}}

        def ask(q):
            return R.pick(turn.rows, R.said(q))[0]
        turn = types.SimpleNamespace(rows=None, drawn_at=None)
        R.after(turn, False, listed("c1", "c2", column="drs"))
        for q, names in (("2번 클러스터 호스트 목록", ("h1", "h2")), ("1번 호스트 VM 목록", ("v1", "v2")), ("2번 클러스터 상세", ("d1", "d2"))):
            R.after(turn, True, listed(*names, column="connection_state" if names[0][0] == "h" else "power_state" if names[0][0] == "v" else "type"), ask(q))
        self.assertEqual([ask(q).name for q in ("2번 상세", "2번 클러스터 상세", "2번 데이터스토어 상세", "2번 호스트 상세", "2번 VM 상세")], ["c2", "c2", "d2", "h2", "v2"])
        R.after(turn, True, {"ok": True, "headline": "전체 9대 중 0대가 해당합니다."}, ask("1번 호스트의 꺼진 VM"))       # none, and the one before it is over
        self.assertEqual([getattr(ask(q), "name", "") for q in ("2번 데이터스토어 상세", "2번 호스트 상세", "2번 VM 상세")], ["d2", "h2", ""])
        def tidy():
            tables = R._all(turn.rows)
            self.assertEqual((len({id(t) for t in tables}), [t for t in tables[1:] if t.inner is not None]), (len(tables), []))        # each once, and nothing left behind
            return len(tables)
        kept = tidy()
        R.after(turn, True, listed("d2", "d1", column="type"), ask("2번 클러스터 상세"))
        self.assertEqual((ask("1번 데이터스토어 상세").name, tidy()), ("d2", kept))                              # the same list again takes the place of its own
        turn.rows.given.names = ["d2"]
        held, front = turn.rows.given, turn.rows
        R.only_shown(turn, {"ok": True, "reply": "길어서 표를 뺐습니다."})                                         # none of its rows on the screen: the lists before it are
        self.assertEqual((turn.rows, ask("1번 데이터스토어 상세"), ask("2번 호스트 상세").name, tidy()), (front, None, "h2", kept - 1))
        held.names, front.inner = ["d2", "d1"], held
        R.after(turn, True, listed("v3", "v4", column="power_state"), ask("1번 데이터스토어 VM 목록"))           # of a list inside the table in front
        self.assertEqual((ask("1번 VM 상세").name, ask("1번 데이터스토어 상세").name, ask("1번 클러스터 상세").name), ("v3", "d2", "c1"))
        tidy()
        R.after(turn, True, listed("d3", "d4", column="type"), ask("1번 클러스터 상세"))
        tidy()
        self.assertEqual([getattr(ask(q), "name", "") for q in ("2번 데이터스토어 상세", "2번 호스트 상세")], ["d4", ""])
        turn = types.SimpleNamespace(rows=None, drawn_at=None)
        R.after(turn, False, listed("c1", "c2", column="drs"))
        for q, names, column, stay in (
                ("2번 클러스터 상세", ("d1", "d2"), "type", ["d1"]), ("2번 클러스터 호스트 목록", ("h1", "h2"), "connection_state", ["h1", "d1"]), ("1번 호스트 상세", ("v1", "v2"), "power_state", ["d1", "h1", "v1"]),
                ("2번 클러스터 상세", ("d3", "d4"), "type", ["d3", "h1", "v1"]), ("1번 클러스터 VM 목록", ("v3", "v4"), "power_state", ["v3"])):       # of another row: what the second one gave goes
            R.after(turn, True, listed(*names, column=column), ask(q))
            tidy()
            self.assertEqual(sorted(t.names[0] for t in R._all(turn.rows)), sorted(["c1", *stay]), q)

    def test_the_number_goes_before_another_rows_name(self):
        # The chat's model filled in the first row's name beside "99번 데이터스토어 상세" (159, 12-27): the card of the first one, for a row that is not there.
        box = lab()
        first_ds = R.read(box.ask(V, "데이터스토어 목록 보여줘")).names[0]
        for asked in ("99번 데이터스토어 상세", "99번 데이터스토어 여유 공간"):
            self.assertIn("'99번 데이터스토어' 이(가) 없습니다", first(box.ask(V, asked, name=first_ds)), asked)
        for asked in ("2번 데이터스토어 상세", "2번 데이터스토어 여유 공간"):
            self.assertIn("2번째 줄은 rainbow-sr02-ds-02 입니다.", first(box.ask(V, asked, name=first_ds)), asked)
        for name in (first_ds.upper(), f" {first_ds} "):
            self.assertIn("2번째 줄은 rainbow-sr02-ds-02 입니다.", first(box.ask(V, "2번 데이터스토어 상세", name=name)), name)
        for name, asked in (("rainbow-sr99-ds-99", "2번 데이터스토어 상세"), (first_ds, "2번 상세"), ("esx08.rainbow.lab", "2번 데이터스토어 상세")):         # not in the table, or a number of nothing said: as it came
            box.ask(V, asked, name=name)
            self.assertEqual(box.asked()[-1][1:], (asked, name))

    def test_a_hosts_short_name_is_the_row_too(self):
        box = lab()
        self.assertEqual(R.read(box.ask(V, "호스트 목록 보여줘")).names[0], "esx08.rainbow.lab")
        for name in ("esx08", "ESX08", "esx08.rainbow.lab"):
            self.assertIn("'99번 호스트' 이(가) 없습니다", first(box.ask(V, "99번 호스트 상세", name=name)), name)
            self.assertIn("2번째 줄은 esx09.rainbow.lab 입니다.", first(box.ask(V, "2번 호스트 상세", name=name)), name)
        box.ask(V, "2번 호스트 상세", name="esx77")
        self.assertEqual(box.asked()[-1][1:], ("2번 호스트 상세", "esx77"))
        self.assertIsNone(R.another_rows_name("2번 VM 상세", "web", R.Rows(["web.v1", "db.v2"], 1, "vm", "")))                      # no FQDN: a name with a dot in it

    def test_a_row_that_is_not_there_ends_no_list(self):
        # "그런 줄이 없습니다" was an answer in between, and "2개만" after it had no list to be of.
        for turns, holds in ((("esx08 의 최근 90일에 만든 VM", "99번 VM 상세", "2개만"), r"그중 2대를 표시합니다\. 최근 90일"), (("최근 90일에 만든 VM", "9번 데이터스토어 상세", "꺼진 것만"), r"최근 90일.*만든 VM만 골랐습니다")):
            box = lab()
            for q in turns:
                said = first(box.ask(V, q))
                if q == turns[1]:
                    self.assertIn("없습니다", said)
            self.assertRegex(said, holds, turns)
        box = lab()
        for tool, q in ((V, "esx08 의 최근 90일에 만든 VM"), (O, "알림 목록 보여줘"), (V, "99번 VM 상세"), (V, "2개만")):
            said = first(box.ask(tool, q))
        self.assertNotRegex(said, r"최근 90일.*골랐습니다")                                                   # Operations did answer

    def test_the_first_line_has_the_answer(self):
        # "앞 표의 2번째 줄은 … 입니다." and nothing more: the value was in `data` alone (G2; "2번 VM 메모리" on 159).
        for listed, name, asks in (
                ("클러스터 목록", "rainbow-cluster", (("HA 상태", "HA on"), ("HA 켜져 있어?", "HA on"), ("DRS 꺼져 있어?", "DRS on"), ("상세", "DRS on"), ("상태 알려줘", "상태 green"), ("메모리", "메모리 1536 GB"), ("CPU 용량", "CPU 172.8 GHz"))),
                ("호스트 목록 보여줘", "esx09.rainbow.lab", (("메모리", "메모리 30%"), ("설정", "CPU 40%"), ("CPU 얼마야?", "CPU 40%"), ("상태", "VM 47대(켜짐 32)"), ("는?", "CPU 40%"), ("는 상태 어때?", "CPU 40%"), ("자세히", "CPU 40%"), ("NIC", "물리 NIC"))),
                ("VM 목록 보여줘", "bvx-testvm01", (("메모리", "메모리 8 GiB"), ("메모리 얼마야?", "메모리 8 GiB"), ("CPU 개수", "CPU 4"), ("전원", "POWERED_ON"), ("전원 상태 알려줘", "POWERED_ON"), ("Tools 상태", "Tools RUNNING")))):
            box = lab()
            box.ask(V, listed)
            for ask, holds in asks:
                self.assertRegex(first(box.ask(V, f"2번 {listed.split()[0]}{'' if ask[0] == '는' else ' '}{ask}")), rf"^앞 표의 2번째 줄은 {re.escape(name)} 입니다\. [^\n]*{re.escape(holds)}", ask)
        for rest in (" 메모리 사용률", " 메모리 추이", " IP 주소", " 스냅샷"):
            table = R.Rows(["a", "b"], 1, "vm", "")
            self.assertEqual(R.pick(table, R.said(f"2번 VM{rest}"), V)[0].request, f"b VM{rest}")
        for kind, word in (("host", "호스트"), ("cluster", "클러스터")):                                    # a picture, and not "구성" with a particle
            for rest in (" 구성도", " 메모리 사용률", " 네트워크"):
                self.assertEqual(R.pick(R.Rows(["a", "b"], 1, kind, ""), R.said(f"2번 {word}{rest}"), V)[0].request, f"b {word}{rest}")
        self.assertEqual(R.pick(R.Rows(["a", "b"], 1, "host", ""), R.said("2번 호스트 메모리"), O)[0].request, "b 호스트 메모리")            # of Operations it is what they use

    def test_a_table_that_is_not_in_front(self):
        def tables(front, under):
            rows = R.Rows(["a", "b"], 1, front, "")
            rows.under = R.Rows(["c", "d"], 1, under, "")
            return types.SimpleNamespace(rows=rows, drawn_at=None)
        self.assertIn("호스트 2대(c, d)", R.these_hosts("이 호스트들 업타임", tables("vm", "host").rows).line)
        turn = tables("vm", "host")
        R.after(turn, False, {"ok": True, "headline": "d: 켜짐.", "resolved_name": "d"})                    # one of them by its name, and they are kept
        self.assertEqual(R.pick(turn.rows, R.said("1번 호스트 상세"))[0].name, "c")
        turn = tables("host", "vm")
        R.after(turn, True, {"ok": True, "headline": "전체 145대 중 0대가 해당합니다."}, R.pick(turn.rows, R.said("2번 호스트의 꺼진 VM"))[0])
        self.assertIsNone(R.pick(turn.rows, R.said("1번 VM 상세"))[0])
        self.assertEqual(R.pick(turn.rows, R.said("1번 호스트 상세"))[0].name, "a")

    def test_a_list_asked_for_before_the_one_in_front(self):
        # T-05 of #1195: "호스트 목록", "VM 목록", then "3번 호스트 상세" was refused.
        def ask(*turns):
            box = lab()
            for q in turns:
                out = box.ask(O if q.startswith(("메모리를", "알림", "이 ")) else V, q)
            return first(out)
        hosts, vms = "호스트 목록 보여줘", "VM 목록 보여줘"
        for turns, line in (((hosts, vms, "3번 호스트 상세"), "앞서 본 호스트 표의 3번째 줄은 esx10.rainbow.lab 입니다."), ((vms, hosts, "3번 VM 상세"), "앞서 본 VM 표의 3번째 줄은 bvx-testvm02 입니다."),
                            ((hosts, "메모리를 가장 많이 쓰는 VM 5개 보여줘", "2번 호스트 시리얼 번호"), "앞서 본 호스트 표의 2번째 줄은 esx09.rainbow.lab 입니다."),
                            (("클러스터 목록 보여줘", hosts, vms, "나머지 보여줘", "2번 클러스터 HA 상태"), "앞서 본 클러스터 표의 2번째 줄은 rainbow-cluster 입니다."),
                            ((hosts, vms, "3번 호스트 상세", "2번 상세"), "앞 표의 2번째 줄은 bvx-testvm01 입니다."),                # a number of nothing said is of the one in front
                            ((hosts, vms, "3번 호스트 VM 목록", "2번 VM 상세"), "앞 표의 2번째 줄은 [260905] esx09a-esx-10a 입니다."),
                            ((hosts, vms, "9번 호스트 상세"), "앞서 본 호스트 표는 4줄이라 '9번 호스트' 이(가) 없습니다."), ((hosts, vms, "1번 데이터스토어 상세"), "바로 앞의 표는 VM 의 표라 '1번 데이터스토어' 이(가) 없습니다."),
                            ((hosts, vms, "알림 보여줘", "3번 호스트 상세"), "이름이 있는 표가 없어"), ((hosts, vms, "이 호스트들 업타임"), "바로 앞의 답에 호스트 표가 없어"),
                            ((hosts, vms, "bvx-testvm00 상세 보여줘", "3번 호스트 상세"), "앞서 본 호스트 표의 3번째 줄은"), ((hosts, vms, "esx08 상세 보여줘", "2번 상세"), None)):
            self.assertIn(line, ask(*turns), turns) if line else self.assertNotIn("앞 표의", ask(*turns), turns)
        turn = types.SimpleNamespace(rows=R.Rows(["h1", "h2"], 1, "host", ""), drawn_at=None)
        for kind, target, kept in (("vm", "", True), ("vm", "legacy/ks-vcs7", False), ("", "", False)):              # of another vCenter, or of nobody knows what
            self.assertEqual(R._over(R.Rows(["h1", "h2"], 1, "host", ""), R.Rows(["x"], 1, kind, target)).under is not None, kept, (kind, target))
        for i in range(30):                                                                                           # one of each kind at most
            R.after(turn, False, {"ok": True, "headline": "x", "data": [{"name": f"n{i}"}], "used": {"op_id": f"get_api_vcenter_{('vm', 'host', 'datastore', 'cluster')[i % 4]}"}})
        self.assertEqual(sorted(t.kind for t in R._all(turn.rows)), ["cluster", "datastore", "host", "vm"])

    def test_none_of_a_place_ends_the_vms_before(self):
        # T-03 of #1195: the VMs of the first host, then those of another that has none: "1번 VM" was the first host's.
        for turns in (("호스트 목록 보여줘", "1번 호스트 VM 목록", "esx11 의 일시중지된 VM"), ("VM 목록 보여줘", "호스트 목록 보여줘", "esx11 의 일시중지된 VM"), ("VM 목록 보여줘", "클러스터 목록 보여줘", "mgmt-cluster 의 꺼진 VM")):
            box = lab()
            for q in turns:
                box.ask(V, q)
            self.assertIn("'1번 VM' 이(가) 없습니다", first(box.ask(V, "1번 VM 상세")), turns)
            self.assertIn("앞 표의 2번째 줄은", first(box.ask(V, f"2번 {'클러스터' if '클러스터' in turns[1] else '호스트'} 상세")), turns)
        for line, none in (("esx11.rainbow.lab: Lenovo — CPU 1%, VM 0대(켜짐 0).", False), ("esx11 의 VM 47대 — 47대 중 10대가 해당합니다.", False), ("[대상(target): legacy/ks-vcs7] esx11 의 VM 47대 — 47대 중 0대가 해당합니다.", True),
                           ("mgmt-cluster 클러스터에 VM 이 없습니다(VM 188대 확인).", True), (FROM + "esx11 호스트의 VM 47대 — 47대 중 0대가 해당합니다.", True)):
            self.assertEqual(R._no_vms({"ok": True, "headline": line, "data": []}), none, line)

    def test_the_lists_of_one_row_whatever_their_order(self):
        clock = [1000.0]

        def tick():
            clock[0] += 1
            return clock[0]

        def after(steps):
            turn = types.SimpleNamespace(rows=None, drawn_at=None)
            for q, names, column in steps:
                said = {"ok": True, "headline": "표시합니다.", "data": [{"name": n, column: "x"} for n in names], "used": {"op_id": OPS[column]}} if names else {"ok": True, "headline": "전체 9대 중 0대가 해당합니다."}
                R.after(turn, bool(q), said, *([R.pick(turn.rows, R.said(q))[0]] if q else []))
            return [getattr((R.pick(turn.rows, R.said(q)) or [None])[0], "name", "") for q in ("2번 호스트 상세", "2번 VM 상세", "2번 데이터스토어 상세")]
        OPS = {"connection_state": "get_api_vcenter_host", "power_state": "get_api_vcenter_vm", "drs": "get_api_vcenter_cluster", "type": "get_api_vcenter_datastore"}
        with mock.patch.object(R.time, "time", tick), mock.patch.object(R.time, "monotonic", tick):
            # The hosts of a cluster that the first row gave stay under the VMs of that row: the cluster is read before what was opened from it.
            self.assertEqual(after((("", ("d1", "d2"), "type"), ("1번 데이터스토어 상세", ("c1", "c2"), "drs"), ("1번 클러스터 호스트 목록", ("h1", "h2"), "connection_state"),
                                    ("1번 데이터스토어 VM 목록", ("v1", "v2"), "power_state"))), ["h2", "v2", "d2"])
            # None of the first row's are off: the second row's VMs, under the table in front, are over.
            self.assertEqual(after((("", ("d1", "d2"), "type"), ("2번 데이터스토어 VM 목록", ("v1", "v2"), "power_state"), ("1번 데이터스토어의 꺼진 VM", (), ""))), ["", "", "d2"])

    def test_what_was_opened_long_ago_is_forgotten_from_below(self):
        turn = types.SimpleNamespace(rows=R.Rows(["esx08"], 1, "host", ""), drawn_at=None)
        turn.rows.under = R.Rows(["cl01"], 1, "cluster", "")
        turn.rows.under.at -= R.askback.ttl() + 1
        R.expire(turn)
        self.assertEqual((turn.rows.names, turn.rows.under), (["esx08"], None))

    def test_the_call_keeps_nothing_of_the_other_tools(self):
        # `metric` is Operations' argument; and without vCenter there the question stays where the model sent it.
        box = lab()
        box.ask(V, "호스트 목록 보여줘")
        self.assertIn("J30AB101", json.dumps(box.ask(O, "2번 호스트 시리얼 번호", metric="cpu|usage_average"), ensure_ascii=False))
        self.assertEqual(R.said("2번 VM 언제 만들어졌어?").rest, " 생성일")
        box = Lab(mounted=("ops", "logs"))
        box.ask(O, "호스트 목록")
        box.ask(O, "2번 호스트 시리얼 번호")
        self.assertEqual(box.asked()[-1][:2], (O, "esx09.rainbow.lab 호스트 시리얼 번호"))

    def test_the_next_row_of_the_vms_of_a_row(self):
        box = lab()
        for q in ("데이터스토어 목록 보여줘", "1번 데이터스토어 VM 목록", "2번 VM 상세"):
            box.ask(V, q)
        self.assertRegex(first(box.ask(V, "3번 VM 상세")), r"3번째 줄은 .*esx09a")

    def test_the_vms_of_a_place_by_its_number(self):
        box = lab()
        for listed, asked, name in (("데이터스토어 목록 보여줘", "1번 데이터스토어 VM 목록", "rainbow-sr01-ds-01"), ("호스트 목록 보여줘", "2번 호스트의 VM 보여줘", "esx09.rainbow.lab"), ("호스트 목록 보여줘", "2번 호스트에 있는 VM", "esx09.rainbow.lab"),
                                    ("호스트 목록 보여줘", "2번 호스트의 꺼진 VM", "esx09.rainbow.lab"), ("호스트 목록 보여줘", "2번 호스트에 있는 켜진 VM 목록", "esx09.rainbow.lab")):
            box.ask(V, listed)
            self.assertIn(f"줄은 {name} 입니다.", first(box.ask(V, asked)), asked)
            self.assertIn(name, box.asked()[-1][1])
            picked = first(box.ask(V, "3번 VM 상세"))                                             # of the list just given
            self.assertRegex(picked, r"3번째 줄은 .*esx09a" if "꺼진" not in asked else r"3번째 줄은 (\S+) 입니다\. \1: 꺼짐, esx09\.rainbow\.lab", asked)


class TestTheVmsOfAPeriodBefore(unittest.TestCase):
    def test_what_operations_or_logs_answered_since_is_not_them(self):
        # The products' hand-off files are off in here: vCenter has it from the conversation's answers (turn_memory.Boundary).
        for tool, asked in (("ops_query", "현재 알림"), ("logs_query", "오류 로그")):
            for q in ("몇 개야?", "몇 대야?", "꺼진 것만"):
                box = lab()
                box.ask(V, "작년에 만든 VM")
                box.ask(tool, asked)
                with self.subTest(asked=asked, then=q):
                    self.assertNotIn("작년", first(box.ask(V, q)))
        box = lab()
        box.ask("ops_query", "현재 알림")
        box.ask(V, "작년에 만든 VM")
        n = len(TI.VC_DEMO.made("작년"))                            # counted from today, as the lab's VMs are: another number every day
        self.assertIn(f"188대 중 {n}대입니다", first(box.ask(V, "몇 대야?")))

    def test_the_questions_of_an_answer_put_together_are_no_list_of_the_users(self):
        # The cause analysis asks vCenter three things itself; "3개만" after it was every VM, with no word on "작년". It shows no list, so the one before it
        # goes on (test_a_cause_analysis_ends_no_list); "주요 이슈 정리해줘" shows its own, so there the period is said not to be applied.
        for between, said in (("esx11 응답없음 에러 원인 분석해줘", f"{len(TI.VC_DEMO.made('작년'))}대가 해당합니다. 그중 3대를 표시합니다. 작년({TI.VC_DEMO.period_days()['작년'][0]}~{TI.VC_DEMO.period_days()['작년'][1]})에 만든 VM만 골랐습니다."),
                              ("주요 이슈 정리해줘", "앞에서 보던 '작년' 은(는) 조건으로 적용하지 않았습니다")):
            for before, q, want in (("작년에 만든 VM", "3개만", said), ("esx08 의 VM 목록", "꺼진 것만", "esx08.rainbow.lab 의 VM 47대")):
                box = lab()
                box.ask(V, before)
                box.ask("logs_query", between)
                with self.subTest(between=between, then=q):
                    self.assertIn(want, first(box.ask(V, q)))

    def test_a_cause_analysis_ends_no_list(self):
        # It shows none: "3개만" after it was three of all 188, or every VM of the period before it.
        off = len(TI.VC_DEMO.made("작년", lambda v: v["power"] == "POWERED_OFF"))
        shown = " 그중 15대를 표시합니다." if off > 15 else ""              # how many a year holds moves with the day: from January it is more than a page
        for tool, asked in (("logs_incident", "esx11 원인 분석해줘"), (V, "esx11 왜 응답없음이야? 원인 분석해줘")):
            for q, said in (("3개만", "그중 3대를 표시합니다. 작년("), ("꺼진 것만", f"{off}대가 해당합니다.{shown} 작년(")):
                box = lab()
                box.ask(V, "작년에 만든 VM")
                box.ask(tool, asked)
                self.assertIn(said, first(box.ask(V, q)), (tool, q))

    def test_one_that_did_not_answer_ends_nothing(self):
        for asked, how in (("양자 얽힘 상태 알려줘", {}), ("현재 알림", {"ops": "down"})):
            box = Lab(**how)
            box.ask(V, "작년에 만든 VM")
            box.text("ops_query", asked)
            with self.subTest(asked=asked, **how):
                self.assertIn(f"188대 중 {len(TI.VC_DEMO.made('작년'))}대입니다", first(box.ask(V, "몇 대야?")))


FROM = "**ks-sddc9-mgr.rainbow.lab**(vCenter ks-vcs9-mgmt) 에서 조회한 결과입니다. "


class TestTheTablesOf159(unittest.TestCase):
    """159 has VC_TABLE_LABELS=ko: under "전원" for power_state no table but the plain list was known to be of VMs ("ks-mgmt-cl01 VM 목록 > 1번 VM 상세")."""

    def test_every_table_of_vms(self):
        for first in (("rainbow-cluster VM 목록",), ("esx08 의 VM 목록",), ("이번 달 VM 생성 현황",), ("올해 만든 VM", "꺼진 것만"), ("192.168.110.10 에 있는 VM",), ("192.168.110.10 에 있는 VM 5개만",), ("VM IP 목록",), ("VM 목록", "나머지 보여줘")):
            box = Lab()
            box.vc_svc.config.table_labels = True
            for q in first:
                out = box.ask(V, q)
            with self.subTest(first=first):
                self.assertNotIn("power_state", str(out.get("data")))
                name = R.read(out).names[0]
                self.assertIn(f"1번째 줄은 {name} 입니다", self.first_of(box))

    def first_of(self, box):
        return first(box.ask(V, "1번 VM 상세"))

    def test_the_one_vm_of_a_datastore(self):
        # "1번 데이터스토어 VM 목록" of a datastore with one VM, then "2번 VM 상세": "바로 앞의 표는 데이터스토어 의 표라" of a table of a VM.
        def table(head, *rows):
            return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(r) + " |" for r in rows])
        for name, power in (("이름", "전원"), ("name", "power_state")):
            stores = {"ok": True, "headline": "데이터스토어 2개를 표시합니다.", "data": {"table": table([name, "type"], ["sc-nfs01-ds", "NFS"], ["b-ds", "VMFS"])}, "used": {"source": "vsphere-sdk"}}
            turn = types.SimpleNamespace(rows=None, drawn_at=None)
            R.after(turn, False, stores)
            R.after(turn, True, {"ok": True, "headline": "전체 145대 중 1대가 해당합니다.", "resolved_name": "sc-nfs01-ds", "data": {"table": table([name, power], ["sc-fill01", "poweredOn"])}, "used": {"source": "vsphere-sdk"}})
            self.assertEqual(R.pick(turn.rows, R.said("1번 VM 상세"))[0].name, "sc-fill01")
            self.assertIn("1줄이라 '2번 VM' 이(가) 없습니다", R.pick(turn.rows, R.said("2번 VM 상세"))[1])
            self.assertEqual(R.pick(turn.rows, R.said("2번 데이터스토어 상세"))[0].name, "b-ds")
            # A row's own one row of the same kind is no list.
            R.after(turn, True, {"ok": True, "headline": "데이터스토어 1개를 표시합니다.", "data": {"table": table([name, "type"], ["b-ds", "VMFS"])}, "used": {"op_id": "get_api_vcenter_datastore"}})
            self.assertEqual(R.pick(turn.rows, R.said("1번 VM 상세"))[0].name, "sc-fill01")

    def test_a_table_of_hosts_is_not(self):
        for q in ("호스트 목록", "호스트 연결 상태"):
            box = Lab()
            box.vc_svc.config.table_labels = True
            box.ask(V, q)
            self.assertIn("호스트 의 표라", self.first_of(box), q)

    def test_the_first_line_of_159_alone(self):
        table = "| 이름 | CPU(개) |\n|---|---|\n| a-vm | 4 |"
        for line, kind in (("ks-mgmt-cl01 클러스터의 VM 133대 — 133대 중 15대를 표시합니다.", "vm"), ("ks-mgmt-cl01 클러스터의 템플릿 제외 VM 133대, 템플릿 12개 — 133대 중 15대를 표시합니다.", "vm"),
                           ("ks-mgmt-cl01 클러스터의 템플릿 제외 VM 133대 — 133대 중 22대가 해당합니다. 해당하는 템플릿 5개.", "vm"), ("템플릿 제외 VM 133대, 템플릿 12개 — VM 15대를 표시합니다.", "vm"), ("esx08.rainbow.lab 호스트의 VM 39대 — 39대 중 15대를 표시합니다.", "vm"), ("esx08.rainbow.lab 의 VM 39대 — 39대 중 5대를 표시합니다.", "vm"),
                           ("VM 이어서: 전체 133대 중 해당 16대의 16번째를 표시합니다.", "vm"), ("호스트 4대 — CPU 평균 25%, VM 188대(켜짐 125).", "host"), ("전체 145대 중 16대가 해당합니다.", ""), ("esx08 호스트의 물리 NIC 4개 — VM 39대가 씁니다.", "")):
            for before in ("", FROM, "**ks-sddc9-mgr**(VCF 9.x, vCenter ks-vcs9-mgmt) 에서 조회한 결과입니다. "):
                self.assertEqual(R.read({"ok": True, "headline": before + line, "data": {"table": table}, "used": {"source": "vsphere-sdk"}}).kind, kind, before + line)

    def test_a_later_page_of_the_templates(self):
        # "17번 VM 상세" was refused: the page said how many had been shown, and not which (#1235 r7).
        table = "| 이름 | 게스트 OS |\n|---|---|\n" + "\n".join(f"| tpl-{i} | Linux |" for i in range(16, 31))
        rows = R.read({"ok": True, "headline": FROM + "VM 템플릿 34개 중 16~30번째를 표시합니다.", "data": {"table": table}, "used": {"source": "vsphere-sdk"}})
        self.assertEqual((rows.first, rows.kind, R.pick(rows, R.said("17번 VM 상세"))[0].name), (16, "vm", "tpl-17"))

    def test_the_labels_are_the_products(self):
        from vcenter_mcp.tabledeco import LABELS
        for label, column in R._COLUMN_OF.items():
            self.assertEqual(LABELS[column][0], label)


# After the uplink table folded in two (a small cap), "1번 호스트 상세 보여줘" is not a host called "esx08.rainbow.lab vmnic2" (QA 12-28).
_NS = types.SimpleNamespace
_SWITCH = {2: "corelab-mainsw.corelab.local", 6: "corelab-dc1", 7: "corelab-dc2"}


async def _hints():
    return [{"host": f"esx{h:02d}.rainbow.lab", "pnic": _NS(device=f"vmnic{n}", linkSpeed=_NS(speedMb=10000)),
             "hint": _NS(lldpInfo=_NS(chassisId="x", portId=f"Ethernet{h}", parameter=[
                 _NS(key="System Name", value=_SWITCH[n]),
                 _NS(key="System Description", value="Arista Networks EOS version 4.22.7M running on an Arista Networks DCS-7050SX2-72Q")]))
             if n in _SWITCH else None} for h in (8, 9, 10, 11) for n in range(8)]


class TestUplinkRows(TL.Base):
    def test_the_numbered_host_after_the_folded_table(self):
        lab = TL.Lab()
        lab.vc9.svc.config.max_response_chars = 1000          # folds whatever the first line takes
        lab.vc9.svc.vim.collect_network_hints = _hints
        table = lab.ask("vcenter_query", "vmnic2가 어느 스위치에 연결돼 있어?")
        self.assertIn("| host·vmnic | switch·port |", json.dumps(table, ensure_ascii=False))
        self.assertIsNone(R.read(table))
        out = json.dumps(lab.ask("vcenter_query", "1번 호스트 상세 보여줘"), ensure_ascii=False)
        self.assertNotIn("vmnic2'", out)
        self.assertNotIn("not_found", out)


class TestTheOneOfTheTable(unittest.TestCase):
    """"3번째 거 VM 몇 대야?" after a table of hosts: "거" is what the table is of (158 sweep, 12-29: every VM was counted). "1등" is a number too."""

    def test_after_hosts_and_datastores(self):
        for listed, cases in (("호스트 목록 보여줘", (("3번째 거 VM 몇 대야?", "esx10.rainbow.lab 호스트 VM 몇 대야?"), ("2번 거 VM 목록", "esx09.rainbow.lab 호스트 VM 목록"), ("1번 거에 있는 VM", "esx08.rainbow.lab 호스트 에 있는 VM"),
                                                ("2등 호스트 정보", "esx09.rainbow.lab 호스트 정보"))),
                              ("데이터스토어 목록 보여줘", (("1번 거 VM 목록", "rainbow-sr01-ds-01 데이터스토어 VM 목록"), ("2번째 것 VM 몇 대야?", "rainbow-sr02-ds-02 데이터스토어 VM 몇 대야?"),
                                                   ("1번 거 얼마나 남았어?", "rainbow-sr01-ds-01 데이터스토어 여유 공간")))):
            real = Lab()
            real.ask(V, listed)
            for q, sent in cases:
                with self.subTest(q):
                    out = real.ask(V, q)
                    self.assertEqual(real.asked()[-1][1], sent)
                    self.assertTrue(first(out).startswith("앞 표의 "), first(out))

    def test_past_the_rows_it_is_said(self):
        real = Lab()
        real.ask(V, "호스트 목록 보여줘")
        before = len(real.calls)
        self.assertIn("4줄이라", first(real.ask(V, "9번 거 VM 몇 대야?")))
        self.assertEqual(len(real.calls), before)

    def test_what_is_left(self):
        hosts = R.Rows(["h1", "h2", "h3"], 1, "host", "")
        for q in ("1번 거 말고 VM 목록", "3번째 거 VM 중 꺼진 거 몇 대야?", "이런 거 VM 몇 대야?", "1번 거 VM 꺼줘", "1번 거랑 2번 거 VM 목록", "1번 거 VM 끄는 방법", "꺼진 거 VM 목록"):
            self.assertIsNone(R.said_of_it(q, "", hosts), q)
        self.assertIsNone(R.said_of_it("1번 거 VM 목록", "", None))
        self.assertIsNone(R.said_of_it("1번 거 VM 목록", "", R.Rows(["v1"], 1, "vm", "")))
        self.assertIsNone(R.said_of_it("1번 거 VM 목록", "", R.Rows(["x"], 1, "", "")))
        self.assertIsNone(R.said_of_it("1번 거 VM 목록", "esx08", hosts))
        self.assertIsNotNone(R.said_of_it("1번 거 VM 목록", "1번 거", hosts))

    def test_the_first_of_a_ranking(self):
        self.assertEqual(R.said("1등 VM 어느 호스트야?").number, 1)
        for q in ("1등", "VM 3대 등 상태", "esx08, 09 등 호스트 상태"):
            self.assertIsNone(R.said(q), q)


class TestHalfOfTheQuestion(unittest.TestCase):
    """"CPU 높은 VM 이랑 메모리 높은 VM 알려줘" got the memory ranking alone (halfanswer.py, 158 sweep 12-29)."""

    def test_the_rankings(self):
        self.assertEqual(HA.line("CPU 높은 VM 이랑 메모리 높은 VM 알려줘", TOP)[0], "'메모리 높은 VM' 만 답했습니다. 'CPU 높은 VM' 은(는) 따로 물어 주세요.")
        self.assertEqual(HA.line("CPU 사용률이랑 메모리 사용률 높은 VM 5개씩", TOP)[0], "'메모리 사용률 높은 VM' 만 답했습니다. 'CPU 사용률 높은 VM' 은(는) 따로 물어 주세요.")
        both = dict(TOP, reply=TOP["reply"] + "\n\nVM CPU 사용률 상위 5개")
        self.assertEqual(HA.line("CPU 높은 VM 이랑 메모리 높은 VM 알려줘", both), ("", ""))
        self.assertEqual(HA.line("CPU 높은 VM 이랑 디스크 많이 쓰는 VM 알려줘", TOP), ("", ""))                  # neither
        self.assertEqual(HA.line("CPU 높은 VM 이랑 메모리 높은 VM 알려줘", {"error": "no_match", "suggested_reply": "메모리 상위 5개"}), ("", ""))
        told = dict(TOP, reply="'메모리 높은 VM' 만 답했습니다. " + TOP["reply"])
        self.assertEqual(HA.line("CPU 높은 VM 이랑 메모리 높은 VM 알려줘", told), ("", ""))                # vCenter has said it

    def test_the_lists(self):
        real = Lab()
        for q, line in (("호스트 목록이랑 데이터스토어 목록 보여줘", "'호스트 목록' 만 답했습니다. '데이터스토어 목록' 은(는) 따로 물어 주세요."), ("데이터스토어 목록하고 네트워크 목록", "'데이터스토어 목록' 만 답했습니다. '네트워크 목록' 은(는) 따로 물어 주세요."),
                        ("클러스터 목록이랑 호스트 목록", ""), ("호스트 목록 보여줘", "")):
            got = first(real.ask(V, q))
            self.assertTrue(got.startswith(line), got) if line else self.assertNotIn("만 답했습니다", got)

    def test_which_sentences(self):
        for q in ("메모리 많이 쓰는 VM 이랑 호스트 알려줘", "CPU 랑 메모리 높은 VM", "VM 이랑 호스트 목록", "클러스터랑 호스트 목록 보여줘", "esx08 VM 목록이랑 메모리 사용률", "클러스터 목록이랑 각 클러스터에 호스트가 몇 대인지",
                  "CPU 사용률이 높은 VM 상위 5개와 그 호스트", "호스트 목록이랑 호스트 목록", "호스트 목록 말고 데이터스토어 목록", "CPU 높은 VM 이랑 메모리 높은 호스트", "호스트 목록이랑 데이터스토어 목록 비교", "esx08 이랑 esx09 정보", ""):
            self.assertIsNone(HA.asked(q), q)


if __name__ == "__main__":
    unittest.main()
