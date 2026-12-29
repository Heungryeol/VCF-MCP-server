"""Three ways a sentence was answered as if its deciding word had not been said: "안 켜진 VM 목록" opened a KB article (159, 12-24),
"클러스터 목록 말고 데이터스토어 용량" listed the clusters (#1213), "데이터스토어 삭제해줘" was a table with no word on the order (#1214).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vc_negate_1213
"""
import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun as D                                          # noqa: E402
from vcenter_mcp import change_orders as O, tools as T, vm_conditions as C       # noqa: E402
from vcenter_mcp.tools import slim_result, wants_kb, wire_len    # noqa: E402

KB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "vcenter")
_LOADED = {}


def ask(q, name="", cap=2800, change=None):
    svc = D.build(cap)
    if change:
        change(svc)
    return slim_result(asyncio.run(svc.query(request=q, name=name, limit=15)))


def ask_with_kb(q):
    """As the server on 159 answers: the documents loaded. The suite's own service has none, and never saw the first of the three."""
    if not _LOADED:
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        D.build(2800)
        index = ApiIndex()
        index.add_spec(D.SPEC, "vcenter")
        _LOADED["config"] = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                                   turn_memory="global", kb_source=KB_DIR, kb_response_chars=2400, kb_translate="all")
        _LOADED["service"] = T.ToolService(_LOADED["config"], index, D.Rest())
        _LOADED["service"].vim = D.Vim()
    return slim_result(asyncio.run(_LOADED["service"].query(request=q, limit=15)))


def source(out):
    return (out.get("used") or {}).get("source") or out.get("source")


OFF = ("안 켜진 VM 목록", "안 켜진 VM 보여줘", "안켜진 VM 목록", "안 켜진 VM", "안 켜진 VM 있어?", "안 켜져 있는 VM 목록", "전원이 안 켜진 VM 목록", "안 켜진 가상 머신 목록", "켜지지 않은 VM 목록",
       "켜져 있지 않은 VM 목록", "실행 중이 아닌 VM 목록", "안 켜진 VM 이름만 알려줘", "안 켜진 VM 용량", "안 켜진 VM들 보여줘")
ON = ("안 꺼진 VM 목록", "안꺼진 VM 목록", "꺼지지 않은 VM 목록", "꺼져 있지 않은 VM 목록")
SYMPTOM = ("VM 이 안 켜져", "VM 이 안 켜져 있어", "VM 이 안 켜졌어", "안 켜지는 VM 원인", "안 켜지는 VM", "VM 전원이 안 켜진다", "전원이 켜지지 않는 VM", "안 꺼지는 VM", "안 켜진 VM 원인 알려줘", "안 켜진 VM 왜 그래?",
           "안 켜진 VM 켜는 방법", "안 켜진 VM 조치 방법 알려줘", "안 켜진 호스트 목록", "VM 안 켜짐", "안 켜진 VM이 뭐야?")


class TestNotOnIsAState(unittest.TestCase):
    def test_the_gate(self):
        for q in OFF + ON + ("esx08 의 안 켜진 VM", "esx08 호스트의 안 켜진 VM 목록"):
            self.assertFalse(wants_kb(q), q)
        for q in SYMPTOM:
            self.assertTrue(wants_kb(q), q)
        # A cluster there is not read by the list and would be dropped without a word: left where it was.
        self.assertTrue(wants_kb("mgmt-cluster 에서 안 켜진 VM 목록"))

    @unittest.skipUnless(os.path.isdir(KB_DIR), "no KB bundles")
    def test_with_the_documents_loaded(self):
        for sentences, n in ((OFF, 63), (ON, 125)):
            for q in sentences:
                out = ask_with_kb(q)
                self.assertNotEqual(source(out), "kb", q)
                self.assertIn(f"전체 188대 중 {n}대가 해당합니다", out["headline"], q)
        self.assertIn("esx08.rainbow.lab 의 VM 47대 — 47대 중 16대가 해당합니다", ask_with_kb("esx08 의 안 켜진 VM")["headline"])
        for q in SYMPTOM:
            self.assertEqual(source(ask_with_kb(q)), "kb", q)


FORMS = ("{a} 말고 {b} 보여줘", "{a} 빼고 {b} 보여줘", "{a} 아니라 {b} 보여줘", "{a} 대신 {b} 보여줘")
PAIRS = (("VM 목록", "호스트 목록"), ("호스트 목록", "클러스터 목록"), ("클러스터 목록", "데이터스토어 용량"), ("데이터스토어 용량", "네트워크 목록"), ("네트워크 목록", "데이터센터 목록"), ("데이터센터 목록", "VM 목록"))
INSTEAD = {"VM 말고 호스트 보여줘": "호스트 보여줘", "VM이 아니라 호스트 목록 보여줘": "호스트 목록 보여줘", "클러스터가 아니라 데이터스토어 알려줘": "데이터스토어 알려줘", "호스트 목록은 말고 클러스터 목록": "클러스터 목록",
           "클러스터, 호스트 말고 데이터스토어 보여줘": "데이터스토어 보여줘", "VM 목록 말고 호스트 목록 말고 클러스터 목록 보여줘": "클러스터 목록 보여줘", "클러스터 목록 제외하고 데이터스토어 용량 보여줘": "데이터스토어 용량 보여줘",
           "스냅샷 말고 VM 목록 보여줘": "VM 목록 보여줘", "분산 스위치 말고 포트 그룹 보여줘": "포트 그룹 보여줘", "호스트 목록 말고 꺼진 VM 보여줘": "꺼진 VM 보여줘", "클러스터 말고 호스트 몇 대야?": "호스트 몇 대야?"}
NOT_INSTEAD = ("클러스터 목록 말고도 데이터스토어 보여줘", "클러스터 목록 말고", "꺼진 VM 말고 켜진 VM 보여줘", "VM 목록 말고 꺼진 VM 보여줘", "esx08 말고 esx09 정보 보여줘", "esx08 빼고 VM 목록", "클러스터 목록 말고 esx08 정보 보여줘",
               "삭제 방법 말고 생성 방법", "스냅샷 만드는 방법 말고 삭제 방법 알려줘", "데이터스토어 말고 네트워크 만드는 방법", "목록 말고 표로 보여줘", "데이터스토어 용량 말고 이름만 보여줘", "CPU 말고 메모리 많이 쓰는 호스트",
               "클러스터 대신 호스트 별 VM 수 보여줘", "클러스터 목록 말고 데이터스토어랑 네트워크 보여줘", "표준 스위치 대신 분산 스위치 쓰는 방법", "네트워크 빼고 VM 정보 보여줘", "데이터스토어가 아닌 네트워크 목록 보여줘",
               "클러스터 말고 호스트 삭제해줘", "호스트 목록 보여줘", "VM 목록 말고 VM 목록", "")


class TestTheOtherKind(unittest.TestCase):
    def test_the_answer_is_the_second_kinds(self):
        for a, b in PAIRS:
            alone = ask(f"{b} 보여줘")["headline"]
            for form in FORMS:
                q = form.format(a=a, b=b)
                self.assertEqual(ask(q)["headline"], alone, q)

    def test_the_forms(self):
        for q, second in INSTEAD.items():
            self.assertEqual(C.instead_of(q), second, q)
            self.assertEqual(ask(q).get("headline"), ask(second).get("headline"), q)
        for q in NOT_INSTEAD:
            self.assertEqual(C.instead_of(q), "", q)


class TestTheDirectorsSentences(unittest.TestCase):
    """The sentences of dev-A Moon's own fix of #1213 (PR #1215, b18e4ac7, closed for this one): ISSUE and ALSO answer as their second half
    alone does, NOT as before."""
    ISSUE = {"VM 목록 아니라 호스트 목록 보여줘": "호스트 목록 보여줘", "호스트 목록 아니라 클러스터 목록 보여줘": "클러스터 목록 보여줘", "클러스터 목록 말고 데이터스토어 용량 보여줘": "데이터스토어 용량 보여줘",
             "클러스터 목록 빼고 데이터스토어 용량 보여줘": "데이터스토어 용량 보여줘", "클러스터 목록 아니라 데이터스토어 용량 보여줘": "데이터스토어 용량 보여줘", "클러스터 목록 대신 데이터스토어 용량 보여줘": "데이터스토어 용량 보여줘",
             "데이터스토어 용량 말고 네트워크 목록 보여줘": "네트워크 목록 보여줘", "데이터스토어 용량 빼고 네트워크 목록 보여줘": "네트워크 목록 보여줘", "데이터스토어 용량 아니라 네트워크 목록 보여줘": "네트워크 목록 보여줘",
             "데이터스토어 용량 대신 네트워크 목록 보여줘": "네트워크 목록 보여줘", "네트워크 목록 아니라 데이터센터 목록 보여줘": "데이터센터 목록 보여줘"}
    ALSO = {"클러스터 목록 말고 데이터스토어 여유 공간 적은 순으로 보여줘": "데이터스토어 여유 공간 적은 순으로 보여줘", "VM 목록 말고 호스트별 VM 수 보여줘": "호스트별 VM 수 보여줘", "VM 목록 말고 호스트별 VM 목록 보여줘": "호스트별 VM 목록 보여줘",
            "호스트 말고 VM 중 꺼진 것만 보여줘": "VM 중 꺼진 것만 보여줘", "아니 호스트 목록 말고 VM 목록 보여줘": "VM 목록 보여줘", "VM 스냅샷 말고 VM 목록 보여줘": "VM 목록 보여줘", "호스트 목록 말고 호스트 버전 보여줘": "호스트 버전 보여줘",
            "데이터스토어 용량이 아니라 클러스터 상태가 궁금해요": "클러스터 상태가 궁금해요", "VM들 말고 호스트들 몇 대야?": "호스트들 몇 대야?", "호스트 정보 말고요, 데이터스토어 뭐가 있어?": "데이터스토어 뭐가 있어?",
            "데이터스토어 용량 보여줘, 클러스터 목록 말고": "데이터스토어 용량 보여줘", "네트워크 목록 보여줘 VM 목록 말고요": "네트워크 목록 보여줘", "VM 말고 네트워크": "네트워크", "vm 목록 말구 host 목록 보여줘": "host 목록 보여줘",
            "클러스터 현황은 안 봐도 되고 데이터스토어 현황 알려줘": "데이터스토어 현황 알려줘", "클러스터목록말고 데이터스토어용량 보여줘": "데이터스토어용량 보여줘", "클러스터  목록 말고   VM 목록 보여줘": "VM 목록 보여줘",
            "VM 목록 말고 호스트 목록 말고 데이터스토어 목록 보여줘": "데이터스토어 목록 보여줘", "VM 목록 말고 VM 스냅샷 목록 보여줘": "VM 스냅샷 목록 보여줘", "VM 목록 말고 VM별 네트워크 목록 보여줘": "VM별 네트워크 목록 보여줘",
            "스냅샷 말고 알람 보여줘": "알람 보여줘", "VM 목록 말고 이 호스트 VM 목록 보여줘": "이 호스트 VM 목록 보여줘", "show me the datastores instead of the clusters": "show me the datastores",
            "instead of hosts, show VMs": "show VMs", "show datastores, not clusters": "show datastores"}
    NOT = ("VM 목록 말고도 호스트 목록 보여줘", "VM 목록 말고 이름만 보여줘", "VM 목록 말고 개수만 알려줘", "호스트 목록 대신 VM 목록이 나와", "호스트 목록 대신 VM 목록이 나오는데 왜 그래?", "VM 목록 말고 호스트 목록을 왜 보여줘?", "VM 목록 말고 VM 보여줘",
           "VM 빼고 VM 목록 보여줘", "VM 목록 말고 VM 목록 보여줘", "VM 말고 VM 목록 보여줘", "꺼진 VM 말고 켜진 VM 보여줘", "esx08 빼고 VM 목록", "esx08 말고 esx09 VM 목록", "유지보수 모드 호스트 말고 호스트 목록", "템플릿 빼고 VM 목록 보여줘",
           "스냅샷 제외하고 VM 목록", "템플릿 아닌 VM 목록", "VM 목록 보여줘 템플릿 제외", "네트워크 대신할 VM 보여줘", "윈도우 VM 말고 리눅스 VM 보여줘", "스냅샷 있는 VM 빼고 VM 목록", "VM 말고 다른 거 보여줘", "스냅샷 말고", "",
           "데이터스토어 용량 대신 뭘 봐야 해?", "호스트 삭제 방법 말고 호스트 추가 방법 알려줘", "사용률 높은 호스트 말고 VM 목록 보여줘", "VM 이 아니라 호스트에서 에러가 나", "VM 목록 보여줘, 꺼진 VM 말고", "show VMs not on esx08",
           "list VMs without snapshots", "클러스터 목록 말고 " + "데이터스토어 " * 20 + "보여줘")

    def test_the_answer_is_the_one_of_the_other(self):
        for q, plain in {**self.ISSUE, **self.ALSO}.items():
            if "이 호스트" not in q:
                self.assertEqual(ask(q), ask(plain), q)
        for turned in ("말고", "말고,", "빼고", "아니라", "아니고", "대신", "대신에", "제외하고", "은 됐고", "은 필요 없고", "이 아니라"):
            self.assertEqual(ask(f"VM 목록{'' if turned[0] in '은이' else ' '}{turned} 호스트 버전 보여줘"), ask("호스트 버전 보여줘"), turned)

    def test_the_ones_left_as_they_were(self):
        for q in self.NOT:
            self.assertEqual(C.instead_of(q), "", q)

    def test_with_a_pointer_and_a_next_page(self):
        def last(*chat):
            svc = D.build(2800)
            for q in chat:
                out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
            return out
        for q, plain in (("VM 목록 말고 이 호스트 VM 목록 보여줘", "이 호스트 VM 목록 보여줘"), ("VM 목록 말고 이 호스트 버전 보여줘", "이 호스트 버전 보여줘")):
            self.assertEqual(last("esx10 호스트 정보", q), last("esx10 호스트 정보", plain), q)
            self.assertIn("esx10", last("esx10 호스트 정보", q)["headline"])
        self.assertIn("16~30번째", last("클러스터 목록 말고 VM 목록 보여줘", "나머지 보여줘")["headline"])


NOTICE = T._READ_ONLY_ANY
ORDERS = ("VM 스냅샷 삭제해줘", "데이터스토어 삭제해 주세요", "네트워크 삭제해줘", "VM 삭제해줘", "스냅샷 생성해줘", "호스트 추가해 주세요", "호스트 제거해줘", "데이터스토어 확장해줘", "클러스터 생성해줘", "클러스터 만들어줘",
          "스토리지 정책 만들어 주세요", "VM 하나 만들어줘", "VM 스냅샷 지워줘", "30일 넘은 스냅샷 삭제해줘", "꺼진 VM 삭제해줘", "네트워크 이름 변경해줘", "VM 옮겨줘", "클러스터 DRS 설정 바꿔줘", "VM 삭제 부탁드립니다", "VM 삭제해",
          "스냅샷 다 지워 주실 수 있나요?", "스냅샷 확인하고 삭제해줘", "데이터스토어 용량 늘려줘", "리소스 풀 만들어줘", "web-01 삭제해줘", "web-01 을 esx09 로 옮겨줘", "web-01 메모리 16GB로 늘려줘", "VM 이름 web-02로 바꿔줘",
          "esx08 에 데이터스토어 추가해줘", "rainbow-cluster 클러스터에 호스트 추가해줘", "분산 포트 그룹 추가해줘", "web-01 CPU 4개로 줄여줘", "bvx-testvm00 을 esx09 로 옮겨줘",
          "데이터스토어 rainbow-sr01-ds-01 유지보수 모드로 바꿔줘", "bvx-testvm01 에 디스크 추가해줘", "esx08 NTP 서버 변경해줘", "Please delete the datastore", "delete the snapshots", "create a cluster")
NO_ORDER = ("VM 삭제하는 방법", "VM 삭제 방법 알려줘", "삭제된 VM 보여줘", "최근 삭제된 VM", "표로 만들어줘", "VM 목록 표로 만들어줘", "VM 목록 차트로 만들어줘", "데이터스토어 보고서 만들어줘", "VM 목록 정렬 바꿔줘", "정렬 기준 바꿔줘",
            "용량 단위를 TB로 바꿔줘", "클러스터 목록 만들어줘", "토폴로지 만들어줘", "새로 만든 VM 보여줘", "데이터스토어 삭제해도 돼?", "스냅샷 삭제해도 될까?", "VM 만들어 줘도 돼?", "VM 삭제해?", "삭제할 스냅샷 보여줘", "스냅샷 삭제하지 마",
            "스냅샷 삭제해줘 하면 되나?", "VM 목록에서 꺼진 VM 제거해줘", "목록에서 템플릿 빼줘", "이름 순으로 바꿔줘", "VM 이름으로 바꿔줘", "클러스터별로 바꿔줘", "영어로 바꿔줘", "esx09 로 바꿔줘", "이름 바꿔줘", "VM 메모리 추가해줘",
            "스냅샷 확인해줘", "클러스터 정리해줘", "인증서 갱신해줘", "VM 현황 만들어줘", "유지보수 모드 호스트 빼줘", "유지보수 모드 아닌 호스트 보여줘", "esx08 유지보수 모드 확인해줘", "esx08 유지보수 모드야?", "유지보수 모드로 바꾸는 방법", "esx08 유지보수 모드로 바꿔줘. 안 되면 해결 방법 알려줘",
            "결과에 데이터스토어 추가해줘", "VM 이름이랑 호스트 추가해줘", "VM 보여주고 데이터스토어도 추가해줘", "답에 호스트도 추가해줘", "옆에 호스트도 추가해줘", "데이터스토어 3개로 줄여줘", "클러스터 1개로 줄여줘",
            "esx08 유지보수 모드로 바꿔도 돼?", "how to put esx08 in maintenance mode", "which hosts are in maintenance mode", "create a table of vms", "show deleted vms", "")


class TestAnOrderToChange(unittest.TestCase):
    def test_the_sentences(self):
        for q in ORDERS:
            self.assertTrue(O.ordered(q), q)
        for q in NO_ORDER:
            self.assertFalse(O.ordered(q), q)
            self.assertNotIn("읽기 전용", str(ask(q).get("headline") or ""), q)
        self.assertTrue(O.ordered("삭제해줘", "web-01"))
        self.assertFalse(O.ordered("삭제해줘"))

    def test_the_notice_heads_the_same_table(self):
        for q, plain in (("데이터스토어 삭제해줘", "데이터스토어 6개를 표시합니다."), ("클러스터 만들어줘", "클러스터 2개를 표시합니다."), ("VM 스냅샷 삭제해줘", "전체 스냅샷 18개 중 15개를 표시합니다."),
                         ("꺼진 VM 삭제해줘", "전체 188대 중 63대가 해당합니다. 그중 15대를 표시합니다.")):
            out = ask(q)
            self.assertEqual(out["headline"], f"{NOTICE} {plain}", q)
            self.assertIn("|---", str(out.get("data")), q)
        for q in ORDERS:
            self.assertTrue(str(ask(q).get("headline")).startswith(NOTICE), q)

    def test_no_vm_of_that_name_is_still_said(self):
        self.assertEqual(ask("web-01 스냅샷 찍어줘")["headline"], f"{NOTICE} 'web-01' 이라는 이름의 VM 을 찾지 못했습니다.")

    def test_whether_the_named_object_is_there(self):
        for q, said in (("bvx-testvm00 삭제해줘", "bvx-testvm00: 이 vCenter 에 있는 VM 입니다."), ("bvx-testvm00 을 esx09 로 옮겨줘", "bvx-testvm00: 이 vCenter 에 있는 VM 입니다."),
                        ("rainbow-sr01-ds-01 삭제해줘", "rainbow-sr01-ds-01: 이 vCenter 에 있는 데이터스토어입니다."), ("web-99 삭제해줘", "'web-99' 이라는 이름은 이 vCenter 에서 찾지 못했습니다.")):
            self.assertEqual(ask(q)["headline"], f"{NOTICE} {said}", q)

        def unread(svc):
            async def collect_map(*a, **k):
                raise RuntimeError("no session")
            svc.vim.collect_map = collect_map
        self.assertIn("목록을 읽지 못해 있는지 확인하지 못했습니다", ask("web-99 삭제해줘", change=unread)["headline"])

    def test_under_a_small_cap(self):
        for cap in (800, 1000, 1500, 2800):
            for q in ("VM 스냅샷 삭제해줘", "VM 삭제해줘", "데이터스토어 삭제해줘", "esx08 유지보수 모드로 바꿔줘"):
                out = ask(q, cap=cap)
                self.assertTrue(out["headline"].startswith(NOTICE), (cap, q))
                self.assertLessEqual(wire_len(out), cap, (cap, q))


class TestMaintenanceMode(unittest.TestCase):
    def test_the_hosts_state_and_not_a_filter(self):
        for q in ("esx08 유지보수 모드로 바꿔줘", "esx08 유지보수 모드로 전환해 주세요", "esx08 유지보수 모드 해제해줘", "esx08 을 유지보수 모드에서 빼줘", "esx08 유지보수 모드 켜줘", "put esx08 in maintenance mode"):
            out = ask(q)
            self.assertEqual(out["headline"], f"{NOTICE} esx08.rainbow.lab: 지금 유지보수 모드가 아닙니다(연결됨).", q)
            self.assertEqual([r["name"] for r in out["data"]], ["esx08.rainbow.lab"], q)
        self.assertIn("esx08.rainbow.lab: ", ask("유지보수 모드로 바꿔줘", name="esx08")["headline"])

    def _with(self, value):
        def change(svc):
            read = svc.vim.collect

            async def collect(kind, props, *a, **k):
                rows = await read(kind, props, *a, **k)
                return [dict(r, **{"runtime.inMaintenanceMode": value}) if "runtime.inMaintenanceMode" in props else r for r in rows]
            svc.vim.collect = collect
        return change

    def test_in_it_or_not_read(self):
        self.assertIn("esx08.rainbow.lab: 지금 유지보수 모드입니다", ask("esx08 유지보수 모드로 바꿔줘", change=self._with(True))["headline"])
        self.assertIn("esx08.rainbow.lab: 지금 유지보수 모드인지 읽지 못했습니다", ask("esx08 유지보수 모드로 바꿔줘", change=self._with(None))["headline"])
        self.assertIn("0대입니다(4대는 읽지 못함)", ask("호스트 유지보수 모드로 바꿔줘", change=self._with(None))["headline"])

        def broken(svc):
            async def collect(*a, **k):
                raise RuntimeError("no session")
            svc.vim.collect = collect
        self.assertEqual(ask("esx08 유지보수 모드로 바꿔줘", change=broken)["headline"], f"{NOTICE} 호스트의 지금 상태는 읽지 못했습니다.")

    def test_a_pre_check_asked_beside_the_order_is_the_answer(self):
        # The order took the sentence before the vSAN pre-check could read it, and nothing said so (QA of #1213, P2).
        from test_vsan_precheck import Client, FakeVc, PRECHECK, svc as checker

        def change(service):
            service.vsan = checker(Client(vc=FakeVc(PRECHECK)))
        for q in ("esx08 사전 점검하고 유지보수 모드로 전환해줘", "esx08 유지보수 모드로 전환해줘. 사전 점검부터 해줘", "esx08 유지보수 모드로 전환해줘. vSAN 사전 점검 먼저 보여줘",
                  "esx08 vSAN 데이터 이동 필요한지 보고 유지보수 모드로 바꿔줘"):
            out = ask(q, change=change)
            self.assertTrue(out["reply"].startswith(f"{NOTICE} 'esx08.rainbow.lab' 유지보수 모드("), (q, out))
            self.assertIn("옮길 데이터(data to move) 120.0 GB", out["reply"], q)
        plain = ask("esx08 유지보수 모드 vSAN 사전 점검해줘", change=change)["reply"]
        self.assertTrue(plain.startswith("'esx08.rainbow.lab' 유지보수 모드("), plain)
        failed = ask("esx08 사전 점검하고 유지보수 모드로 전환해줘", change=lambda s: setattr(s, "vsan", checker(Client(vc=FakeVc(exc=ConnectionError("down"))))))
        self.assertTrue(failed["suggested_reply"].startswith(f"{NOTICE} vSAN 사전 점검 실패"), failed)

    def test_what_is_asked_beside_the_order_is_not_dropped(self):
        for q, left in (("esx08 유지보수 모드로 바꿔줘, 영향받는 VM 알려줘", "영향받는 VM 알려줘"), ("esx08 유지보수 모드로 바꿔줘. 그리고 VM 목록 보여줘", "VM 목록 보여줘"),
                        ("esx08 VM 목록 보여주고 유지보수 모드로 바꿔줘", "esx08 VM 목록 보여주고")):
            out = ask(q)["headline"]
            self.assertTrue(out.startswith(f"{NOTICE} esx08.rainbow.lab: "), (q, out))
            self.assertIn(f"함께 물으신 '{left}' 은(는) 답하지 않았습니다", out, q)
        for q in ("esx08 유지보수 모드로 바꿔줘", "esx08, esx09 유지보수 모드로 전환 부탁해", "vSAN 데이터 유지하면서 esx08 유지보수 모드로 바꿔줘"):
            self.assertNotIn("답하지 않았습니다", ask(q)["headline"], q)

    def test_the_turn_after_it(self):
        svc = D.build(2800)

        def say(q):
            return slim_result(asyncio.run(svc.query(request=q, limit=15)))
        self.assertIn("나머지 보여줘", say("VM 목록 보여줘")["next"])
        out = say("esx08 유지보수 모드로 바꿔줘")
        self.assertEqual(out["resolved_name"], "esx08.rainbow.lab")
        # The list before it is not continued, and "이 호스트" is the host it showed.
        self.assertNotIn("|---", str(say("나머지 보여줘").get("data")))
        say("esx08 유지보수 모드로 바꿔줘")
        self.assertEqual(say("이 호스트 전원 상태").get("resolved_name"), "esx08.rainbow.lab")
        self.assertNotIn("resolved_name", ask("esx08, esx09 유지보수 모드로 전환해줘"))

    def test_the_names_that_are_hosts(self):
        hosts = ("10.0.0.5", "esx09.rainbow.lab", "esx08.rainbow.lab")
        for q, found, unknown in (("10분 뒤에 esx09 유지보수 모드로 바꿔줘", ["esx09.rainbow.lab"], []), ("10.0.0.5 유지보수 모드로 바꿔줘", ["10.0.0.5"], []),
                                  ("vMotion 으로 VM 옮기고 esx08 유지보수 모드로 바꿔줘", ["esx08.rainbow.lab"], []), ("vCLS 끄고 esx08 유지보수 모드로 바꿔줘", ["esx08.rainbow.lab"], []),
                                  ("ESXi 9.1 호스트 esx08 유지보수 모드로 바꿔줘", ["esx08.rainbow.lab"], []), ("vsan 유지보수 모드로 바꿔줘", [], []),
                                  ("esx08 이랑 esx99 유지보수 모드로 바꿔줘", ["esx08.rainbow.lab"], ["esx99"])):
            self.assertEqual(O.hosts_named(hosts, q), (found, unknown), q)
        both = ask("esx08 이랑 esx99 유지보수 모드로 바꿔줘")
        self.assertIn("esx08.rainbow.lab: 지금 유지보수 모드가 아닙니다(연결됨). 'esx99' 라는 이름의 호스트는 찾지 못했습니다.", both["headline"])
        self.assertNotIn("resolved_name", both)

    def test_a_datastores_own_mode(self):
        q = "데이터스토어 rainbow-sr01-ds-01 유지보수 모드로 바꿔줘"
        self.assertFalse(O.maintenance(q))
        out = ask(q)["headline"]
        self.assertTrue(out.startswith(f"{NOTICE} rainbow-sr01-ds-01: 전체 "), out)
        self.assertEqual(ask("rainbow-sr01-ds-01 유지보수 모드로 바꿔줘")["headline"], f"{NOTICE} 'rainbow-sr01-ds-01' 은(는) 호스트가 아니라 데이터스토어입니다.")

        def no_clusters(svc):
            read = svc.vim.collect

            async def collect(kind, props):
                if kind == "ClusterComputeResource":
                    raise RuntimeError("no permission")
                return await read(kind, props)
            svc.vim.collect = collect
        said = ask("rainbow-cluster 유지보수 모드로 바꿔줘", change=no_clusters)["headline"]
        self.assertIn("클러스터 목록은 읽지 못했습니다", said)

    def test_which_hosts(self):
        self.assertIn("esx08.rainbow.lab: 지금", ask("vSAN 데이터 유지하면서 esx08 유지보수 모드로 바꿔줘")["headline"])
        self.assertNotIn("찾지 못했습니다", ask("vSAN 데이터 유지하면서 esx08 유지보수 모드로 바꿔줘")["headline"])
        self.assertIn("rainbow-cluster 클러스터의 호스트 4대 중", ask("rainbow-cluster 호스트들 유지보수 모드로 바꿔줘")["headline"])
        self.assertIn("'apollo' 라는 이름의 호스트는 찾지 못했습니다", ask("apollo 유지보수 모드로 바꿔줘")["headline"])
        self.assertIn("'esx99' 라는 이름의 호스트는 찾지 못했습니다", ask("esx99 유지보수 모드로 바꿔줘")["headline"])
        self.assertEqual(len(ask("esx08, esx09 유지보수 모드로 전환해줘")["data"]), 2)
        self.assertIn("호스트 4대 중 지금 유지보수 모드인 호스트는 0대입니다.", ask("호스트 유지보수 모드로 바꿔줘")["headline"])


class TestLongSentences(unittest.TestCase):
    def test_no_reader_runs_away(self):
        import time
        for q in ("VM 목록 " * 20, "VM 목록" + " " * 300 + "말고", "VM 목록 말고 호스트 " + "가 나 " * 25, "show " + "hosts " * 18, "VM 목록 상태 용량 정보 말고 호스트 " * 4, "데이터스토어 여유 공간 " * 8 + "보여줘 VM 목록 말고",
                  "VM 목록 말고 " * 60, "a-1" * 200 + " 삭제해줘", "클러스터, " * 60 + "말고 호스트", "esx-" * 100 + " 유지보수 모드로 바꿔줘", "안 켜진 VM " * 60, "esx" + "_.-1" * 90 + " 의 안 켜진 VM"):
            start = time.perf_counter()
            O.ordered(q[:300]), C.instead_of(q[:120]), wants_kb(q)
            self.assertLess(time.perf_counter() - start, 1.0, re.sub(r"\s+", " ", q)[:40])


if __name__ == "__main__":
    unittest.main()
