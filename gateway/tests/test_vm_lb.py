""""web01 VM 이 붙은 로드밸런서 상태 알려줘" (#959 A-01): a VM's load balancer asked by the VM's name (vmlb.py).

vCenter alone knew the VM and not Avi; Avi alone had no service of that name. The two products' real payload shapes are
used here as the fake call returns them: vCenter's guest answer (`data.ip_address`, `resolved_name`) and Avi's members
answer (`kind` "members", `pools` rows of pool / vs / ip / state).
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first

from brcm_mcp import vmlb  # noqa: E402
from brcm_mcp.handover import pre_route  # noqa: E402
from brcm_mcp.vmtopo import wire_len  # noqa: E402

MOUNTED = {"vcenter_query", "nsx_query", "ops_query", "logs_query", "logs_incident", "avi_query"}
ROUTE = [(vmlb.ROUTE, "vm load balancer")]
ASKED = (("web01 VM 이 붙은 로드밸런서 상태 알려줘", "", "web01"), ("web01 VM 의 Avi 풀 멤버 상태", "", "web01"),
         ("VM web01 로드밸런서 상태", "", "web01"), ("web01 가상 머신이 어느 가상 서비스 뒤에 있어?", "", "web01"),
         ("ks-web-01 VM LB 상태", "", "ks-web-01"), ("web01VM 로드밸런서 상태", "", "web01"),
         ("이 VM 이 붙은 로드밸런서 상태", "web01", "web01"), ("which load balancer is VM web01 behind", "", "web01"),
         ("web01 VM VIP 알려줘", "", "web01"))
NOT_THIS = ("web01 VM 상태 알려줘",                               # no load-balancer word
            "로드밸런서 상태 알려줘", "Avi 풀 멤버 상태",              # no VM
            "10.9.8.7 VM 의 Avi 풀 멤버 상태", "web01 VM 10.9.8.7 풀 멤버 상태",   # an address: Avi's own members answer
            "web01 VM 로드밸런서 연결 안 되는 원인 분석", "web01 VM 이 왜 로드밸런서에서 빠졌어",   # a cause: incident.py's
            "web01 VM 을 로드밸런서 풀에 추가하는 방법", "web01 VM 을 Avi 풀에 추가해줘", "web01 VM 로드밸런서 설정 문서",
            "web01 VM 로드밸런서 로그", "VM 목록과 로드밸런서 상태", "모든 VM 의 로드밸런서 상태",
            "web01 VM 이랑 web02 VM 로드밸런서 상태", "web01, web02 VM LB 상태",          # two VMs
            "web01 VM 리소스 풀 알려줘", "web01 VM Avi 리소스 풀 알려줘", "web01 VM 토폴로지에 로드밸런서도 그려줘",
            # QA r1 P1-1: the load-balancer word is part of the VM's name, or a bare word beside "VM" is no name.
            "VM avi-se-01 상태", "VM Avi-se-kqzpr 어느 호스트에 있어?", "Avi-se-kqzpr VM 재부팅 이력", "lb-test VM 전원 상태",
            "ks-lb01 VM 스냅샷 있어?", "vip-web01 VM 스냅샷 보여줘", "web-vip01 VM 메모리",
            "Avi SE VM 상태", "NSX Manager VM 의 VIP", "supervisor control plane VM 의 VIP 알려줘", "VM load balancer status",
            "VM status behind load balancer", "lb VM CPU",
            # P1-2: NSX's own load balancer keeps its route.
            "web-01 VM LB 서버 세션테이블 보여줘", "web01 VM 의 NSX LB 풀 멤버 상태", "web01 VM 이 붙은 NSX 로드밸런서 상태",
            "NSX LB 풀 멤버 web01 VM 상태",
            # P2-1: a negation, a time, a change, an alarm, a paging word.
            "web01 VM 로드밸런서 말고 상태만 알려줘", "web01 VM 어제 로드밸런서 상태", "web01 VM 지난주 로드밸런서 상태",
            "web01 VM 내일 로드밸런서 상태", "web01 VM 을 LB 풀에서 빼도 돼?", "web01 VM 로드밸런서 관련 알람",
            "web01 VM 나머지 보여줘 LB", "web01 VM 로드밸런서 상태 다음 페이지")
# A VM whose NAME holds a load-balancer word, asked for its load balancer by a word of its own, is this answer.
ASKED += (("avi-se-01 VM 이 붙은 로드밸런서 상태", "", "avi-se-01"), ("ks-lb01 VM Avi 풀 멤버 상태", "", "ks-lb01"))
# QA r2 P3-1: the polite endings and the glued "붙어있어" are the same question.
ASKED += (("web01 VM 로드밸런서 상태 좀 알려주세요", "", "web01"), ("web01 VM 로드밸런서 상태 확인 부탁해", "", "web01"),
          ("web01 VM 로드밸런서 붙어있어?", "", "web01"), ("web01 VM 로드 밸런서 붙어 있어요?", "", "web01"))
# QA r2 P3-2: a version is no VM's name. P3-3: a condition ("있어야"), another member ("누구"), "인지" are not asked.
NOT_THIS += ("v9.1 VM 로드밸런서 상태", "vSphere8 VM 의 LB 상태", "esxi-8.0 VM LB 상태", "9.1.2 VM LB 상태",
             "web01 VM 이 LB 에 있어야", "web01 VM LB 뒤에 누구 있어?", "web01 VM 의 LB 인지 확인")


def call_with(vc, avi, seen=None):
    async def call(tool, arguments):
        if seen is not None:
            seen.append((tool, dict(arguments)))
        got = vc if tool == "vcenter_query" else avi
        if isinstance(got, Exception):
            raise got
        return got
    return call


VC_OK = {"ok": True, "status": 200, "data": {"host_name": "web01.lab", "ip_address": "10.9.8.7"}, "resolved_name": "web01"}
VC_NONE = {"ok": False, "status": 404, "error": "not_found", "headline": "'web99' 이라는 이름의 객체가 없습니다. 이름을 확인해 주세요."}
AVI_OK = {"reply": "…", "kind": "members", "source": "avi", "found": 2, "complete": True,
          "pools": [{"pool": "web-pool", "vs": "web-vs", "ip": "10.9.8.7", "state": "UP"},
                    {"pool": "api-pool", "vs": "api-vs", "ip": "10.9.8.7", "state": "DOWN"},
                    {"pool": "web-pool", "vs": "web-vs", "ip": "10.9.8.8", "state": "UP"}]}
AVI_NONE = {"reply": "Avi 에 '10.9.8.7' 를 서버로 가진 풀이 없습니다.", "kind": "members", "found": 0, "complete": True, "pools": []}


def run(vm, vc, avi, seen=None, limit=None):
    return asyncio.run(vmlb.run(vm, call_with(vc, avi, seen), limit))


class TestWhichSentences(unittest.TestCase):
    def test_one_vm_by_the_word_beside_a_load_balancer_word(self):
        for q, name, vm in ASKED:
            self.assertEqual(vmlb.asks(q, name), vm, q)
            for tool in ("vcenter_query", "avi_query"):
                self.assertEqual(pre_route(tool, q, {"name": name} if name else {}, None, MOUNTED)[:1], ROUTE, (tool, q))

    def test_everything_else_keeps_its_route(self):
        for q in NOT_THIS:
            self.assertEqual(vmlb.asks(q), "", q)
            for tool in ("vcenter_query", "avi_query"):
                self.assertNotEqual(pre_route(tool, q, {}, None, MOUNTED)[:1], ROUTE, (tool, q))

    def test_a_name_argument_that_is_another_vm_than_the_sentences_is_not_this_answer(self):
        # Two VMs in one call: which one is meant is not ours to pick (QA r2 P3-4).
        self.assertEqual(vmlb.asks("web01 VM 이 붙은 로드밸런서 상태", "bvx-testvm01"), "")
        self.assertEqual(vmlb.asks("web01 VM 이 붙은 로드밸런서 상태", "WEB01"), "web01")
        self.assertNotEqual(pre_route("vcenter_query", "web01 VM 이 붙은 로드밸런서 상태", {"name": "bvx-testvm01"}, None, MOUNTED)[:1], ROUTE)

    def test_only_where_both_products_are_mounted_and_only_from_their_tools_and_not_when_off(self):
        q = ASKED[0][0]
        for mounted in (MOUNTED - {"avi_query"}, MOUNTED - {"vcenter_query"}):
            self.assertNotEqual(pre_route("vcenter_query" if "vcenter_query" in mounted else "avi_query", q, {}, None, mounted)[:1], ROUTE)
        for tool in ("ops_query", "nsx_query", "logs_query"):
            self.assertNotEqual(pre_route(tool, q, {}, None, MOUNTED)[:1], ROUTE, tool)
        os.environ["BRCM_VM_LB"] = "off"
        try:
            self.assertNotEqual(pre_route("vcenter_query", q, {}, None, MOUNTED)[:1], ROUTE)
        finally:
            os.environ.pop("BRCM_VM_LB")


class TestTheAnswer(unittest.TestCase):
    def test_the_vms_address_then_the_pools_with_it_in_one_table(self):
        seen = []
        out = run("web01", VC_OK, AVI_OK, seen)
        self.assertEqual(seen, [("vcenter_query", {"request": "게스트 IP 보여줘", "name": "web01"}),
                                ("avi_query", {"request": "10.9.8.7 풀 멤버 상태"})])
        self.assertIn("VM 'web01'(게스트 대표 주소 10.9.8.7) — 이 주소를 서버로 가진 Avi 풀 2개, UP 아님 1곳", out["reply"])
        self.assertIn("| web-pool | web-vs | UP |", out["reply"])
        self.assertIn("| api-pool | api-vs | DOWN |", out["reply"])
        self.assertEqual(out["reply"].count("| web-pool |"), 1)      # the pool's other server (10.9.8.8) is not this VM's
        self.assertIn("포트·DOWN 사유는 'Avi 10.9.8.7 풀 멤버 상태' 로.", out["reply"])
        self.assertIn("대표 주소 하나만", out["reply"])
        self.assertEqual(out["used"]["read"], {"vcenter_guest": "ok", "avi_members": "ok"})
        self.assertEqual(out["next"][0], "Avi 가상 서비스 web-vs 점검해줘")

    def test_only_the_rows_of_the_vms_address_are_its(self):
        # A row of another address is another server -- with the filter gone it was counted as this VM's pool.
        other = dict(AVI_OK, found=1, pools=[{"pool": "other-pool", "vs": "other-vs", "ip": "10.9.8.8", "state": "DOWN"}])
        out = run("web01", VC_OK, other)
        self.assertNotIn("other-pool", out["reply"])
        self.assertIn("확인 못 함", out["reply"])

    def test_a_server_on_two_ports_is_one_line_with_the_count(self):
        # QA r1 P2-3: Avi's payload has no port, and the same line was printed twice.
        two = dict(AVI_OK, found=1, pools=[{"pool": "shop-pool", "vs": "shop-vs", "ip": "10.9.8.7", "state": "UP"}] * 2)
        out = run("web01", VC_OK, two)
        self.assertEqual(out["reply"].count("| shop-pool |"), 1)
        self.assertIn("| shop-pool | shop-vs | UP (서버 줄 2개) |", out["reply"])
        self.assertIn("포트·DOWN 사유는", out["reply"])

    def test_what_avi_found_and_what_its_answer_carried_are_two_numbers(self):
        # QA r1 P2-2: Avi reads six pools of eight and its cap cuts the server lines; "6개, 모두 UP" and, with no line
        # left, "찾지 못했습니다" were said of an answer that was cut.
        cut = dict(AVI_OK, found=8, pools=[{"pool": f"p{i}", "vs": f"v{i}", "ip": "10.9.8.7", "state": "UP"} for i in range(6)])
        out = run("web01", VC_OK, cut)
        self.assertIn("Avi 풀 8개 중 6개, 보인 것은 모두 UP", out["reply"])
        self.assertIn("나머지 풀 2개는 Avi 의 답에 실리지 않아 확인 못 함.", out["reply"])
        out = run("web01", VC_OK, dict(AVI_OK, found=3, pools=[]))
        self.assertIn("서버로 가진 Avi 풀이 3개 있습니다. 풀·가상 서비스·상태는 확인 못 함", out["reply"])
        self.assertNotIn("찾지 못했습니다", out["reply"])
        self.assertNotIn("Avi 10.9.8.7 풀 멤버 상태", out["next"])       # the same cap cuts Avi's own answer too (QA r2 P3-5)

    def test_no_pool_found_is_not_no_load_balancer(self):
        out = run("web01", VC_OK, AVI_NONE)
        self.assertIn("서버로 가진 Avi 풀을 찾지 못했습니다", out["reply"])
        self.assertIn("단정하지 않습니다", out["reply"])
        self.assertIn("NSX 자신의 로드밸런서는 여기서 보지 않았습니다", out["reply"])
        self.assertNotIn("| 풀 |", out["reply"])
        # No chip for NSX's own load balancer (QA r2 P3-6 asked for one; it was taken out again): on lab159 the agent called
        # the chip's sentence itself. The reply says NSX was not looked at, and a sentence that names NSX keeps NSX's route.
        self.assertNotIn("NSX", str(out.get("next")))
        self.assertEqual(vmlb.asks("web01 VM 이 붙은 NSX 로드밸런서 상태"), "")
        self.assertIn("do not call another tool", out["note"])          # 159: the model called the chip itself
        self.assertIn("NSX 자신의 로드밸런서는 보지 않음", run("web01", VC_OK, AVI_OK)["reply"])
        out = run("web01", VC_OK, dict(AVI_NONE, complete=False))
        self.assertIn("일부만 읽었습니다", out["reply"])

    def test_a_vm_vcenter_does_not_know_is_said_in_vcenters_words_and_avi_is_not_asked(self):
        seen = []
        out = run("web99", VC_NONE, AVI_OK, seen)
        self.assertIn("'web99' 이라는 이름의 객체가 없습니다", out["reply"])
        self.assertIn("Avi 풀 서버는 찾지 않았습니다", out["reply"])
        self.assertEqual([t for t, _a in seen], ["vcenter_query"])
        self.assertFalse(out.get("next"))
        # Another refusal of vCenter's (several of that name, no permission) keeps vCenter's own sentence (QA r1 P3-2).
        out = run("web", {"ok": False, "error": "ambiguous", "headline": "'web' 이름의 VM 이 3개입니다. 하나를 골라 주세요."}, AVI_OK)
        self.assertIn("vCenter 의 답: 'web' 이름의 VM 이 3개입니다.", out["reply"])
        out = run("web", {"ok": False, "error": "forbidden", "headline": "권한 없음"}, AVI_OK)      # a full stop between the two (QA r2 P3-5)
        self.assertIn("vCenter 의 답: 권한 없음. Avi 풀 서버는 찾지 않았습니다.", out["reply"])

    def test_an_address_not_read_or_a_product_that_failed_is_said_as_that(self):
        seen = []
        out = run("web01", dict(VC_OK, data={"host_name": "web01"}), AVI_OK, seen)
        self.assertIn("게스트 IPv4 대표 주소를 확인 못 함", out["reply"])
        self.assertEqual([t for t, _a in seen], ["vcenter_query"])
        # No cause is named for it (QA r1 P3-1), and an address that is not one IPv4 address is not sent to Avi.
        for ip in ("fe80::250:56ff:fe9a:1", "10.9.8.7, 10.9.8.9", "10.9.8.7/24"):
            seen = []
            out = run("web01", dict(VC_OK, data={"ip_address": ip}), AVI_OK, seen)
            self.assertIn("게스트 IPv4 대표 주소를 확인 못 함", out["reply"], ip)
            self.assertIn("VM 이 아니거나", out["reply"], ip)
            self.assertEqual([t for t, _a in seen], ["vcenter_query"], ip)
        out = run("web01", RuntimeError("boom"), AVI_OK)
        self.assertIn("주소를 확인 못 함 — vCenter 가", out["reply"])
        out = run("web01", VC_OK, RuntimeError("boom"))
        self.assertIn("게스트 대표 주소는 10.9.8.7 입니다. Avi 풀·가상 서비스는 확인 못 함", out["reply"])
        out = run("web01", VC_OK, {"reply": "범위 밖", "kind": "out_of_scope"})     # not the members answer: not read as one
        self.assertIn("확인 못 함", out["reply"])

    def test_the_reply_fits_the_cap_and_says_what_it_cut(self):
        many = dict(AVI_OK, found=30, pools=[{"pool": f"pool-{i:02d}", "vs": f"vs-{i:02d}", "ip": "10.9.8.7", "state": "UP"} for i in range(30)])
        for vm in ("web01", "a-very-long-virtual-machine-name-of-48-characters"):
            out = run(vm, dict(VC_OK, resolved_name=vm), many, limit=1000)
            self.assertLessEqual(wire_len(out), 1000, vm)
            self.assertIn("Avi 풀 30개, 모두 UP", out["reply"])
            self.assertRegex(out["reply"], r"…외 \d+줄은 줄였습니다")


class mock_env:
    """BRCM_LEDGER_FOLLOW for one flow: unset ("default": the ledger is read) or "off"."""

    def __init__(self, mode):
        self.mode = mode

    def __enter__(self):
        self.old = os.environ.pop("BRCM_LEDGER_FOLLOW", None)
        if self.mode == "off":
            os.environ["BRCM_LEDGER_FOLLOW"] = "off"

    def __exit__(self, *_exc):
        os.environ.pop("BRCM_LEDGER_FOLLOW", None)
        if self.old is not None:
            os.environ["BRCM_LEDGER_FOLLOW"] = self.old


class TestThroughTheMiddleware(unittest.TestCase):
    """The two products' own code behind the gateway (test_avi_lab's lab): vCenter's demo SDK, Avi over its fake controller."""

    def setUp(self):
        import test_avi_lab as L
        self.lab = L.AviLab()

    def test_from_either_tool_vcenter_is_asked_for_the_address_and_avi_for_its_pools(self):
        for tool, q in (("vcenter_query", "bvx-testvm01 VM 이 붙은 로드밸런서 상태 알려줘"), ("avi_query", "bvx-testvm01 VM 의 Avi 풀 멤버 상태")):
            before = len(self.lab.calls)
            out = self.lab.ask(tool, q)
            self.assertEqual([c[:2] for c in self.lab.calls[before:]],
                             [("vcenter_query", "게스트 IP 보여줘"), ("avi_query", "10.0.0.5 풀 멤버 상태")], tool)
            # The demo's VM has 10.0.0.5 and no pool of the fake controller holds it: said, and not as "no load balancer".
            self.assertIn("VM 'bvx-testvm01'(게스트 대표 주소 10.0.0.5)를 서버로 가진 Avi 풀을 찾지 못했습니다", out["reply"], tool)
            self.assertIn("단정하지 않습니다", out["reply"], tool)

    def test_a_pool_that_has_the_vms_address_through_avis_own_code(self):
        # The demo's VM has 10.0.0.5: a pool with that server on two ports, one of them DOWN.
        import test_avi_lab as L
        from unittest import mock
        answers = dict(L.TC.ANSWERS)
        pool = {"uuid": "pool-1", "name": "web-pool", "servers": [{"ip": {"addr": "10.0.0.5"}, "port": 80}, {"ip": {"addr": "10.0.0.5"}, "port": 443},
                                                                 {"ip": {"addr": "10.1.1.2"}, "port": 80}]}
        answers["/api/pool"] = {"count": 2, "results": [pool, L.TC.POOLS["results"][1]]}
        answers["/api/pool/pool-1"] = pool
        answers["/api/pool/pool-1/runtime/server"] = [
            {"server_ip": {"addr": "10.0.0.5"}, "port": 80, "oper_status": {"state": "OPER_UP"}},
            {"server_ip": {"addr": "10.0.0.5"}, "port": 443, "oper_status": {"state": "OPER_DOWN", "reason": ["Health monitor failed"]}},
            {"server_ip": {"addr": "10.1.1.2"}, "port": 80, "oper_status": {"state": "OPER_UP"}}]
        real = L.TC.service
        with mock.patch.object(L.TC, "service", lambda: real(answers=answers)):
            lab = L.AviLab()
        out = lab.ask("vcenter_query", "bvx-testvm01 VM 이 붙은 로드밸런서 상태 알려줘")
        self.assertIn("VM 'bvx-testvm01'(게스트 대표 주소 10.0.0.5) — 이 주소를 서버로 가진 Avi 풀 1개, UP 아님 1곳", out["reply"])
        self.assertIn("| web-pool | web-vs | UP |", out["reply"])
        self.assertIn("| web-pool | web-vs | DOWN |", out["reply"])
        # The chips: Avi's own members answer for the ports and the reason, and it is that answer when asked.
        self.assertIn("Avi 10.0.0.5 풀 멤버 상태", out["next"])
        again = lab.ask("avi_query", "Avi 10.0.0.5 풀 멤버 상태")
        self.assertIn("Health monitor failed", again["reply"])
        self.assertIn("10.0.0.5:443", again["reply"])

    def test_what_comes_after_the_answer_in_both_settings_of_the_ledger(self):
        # The answer is the gateway's (no product's memory is taken to the ledger for it: A's opinion on #959), so
        # where the ledger is read what the user saw BEFORE it is what goes on; with the follow off the product's own
        # memory, which this answer's calls changed, is. Both are pinned: a flow with an answer before or after is
        # where #1078 was missed twice.
        import test_avi_lab as L
        table = ("vcenter_query", "bvx-testvm01 VM 이 붙은 로드밸런서 상태")
        flows = {
            "a list seen before, then the rest": ([("vcenter_query", "VM 목록 보여줘"), table, ("vcenter_query", "나머지 보여줘")],
                                                {"default": "16~30번째", "off": "nothing to continue"}),
            "another VM seen before, then this VM": ([("vcenter_query", "bvx-testvm02 VM 정보"), table, ("vcenter_query", "이 VM 스냅샷 보여줘")],
                                                    {"default": "bvx-testvm01", "off": "bvx-testvm01"}),
            # #953 C-09: "이 VM" is the VM of the table the user just saw (default was the one before it), asked first
            # too (default asked for a name), from either tool; a VM vCenter does not know is not taken for one.
            "that VM right after": ([("avi_query", table[1]), ("vcenter_query", "그 VM 스냅샷 보여줘")],
                                    {"default": "bvx-testvm01", "off": "bvx-testvm01"}),
            "a list, the table, this VM": ([("vcenter_query", "VM 목록 보여줘"), table, ("vcenter_query", "이 VM 스냅샷 보여줘")],
                                           {"default": "bvx-testvm01", "off": "bvx-testvm01"}),
            "a VM that is not there": ([("vcenter_query", "bvx-testvm02 VM 정보"), ("vcenter_query", "nope-xx1 VM 로드밸런서 상태"),
                                        ("vcenter_query", "이 VM 스냅샷 보여줘")], {"default": "bvx-testvm02", "off": "bvx-testvm02"}),
            # One VM's picture is vCenter's own answer: the same, and the list before it still goes on.
            "another VM, a picture, this VM": ([("vcenter_query", "bvx-testvm02 VM 정보"), ("vcenter_query", "bvx-testvm01 VM 토폴로지"),
                                                ("vcenter_query", "이 VM 스냅샷 보여줘")], {"default": "bvx-testvm01", "off": "bvx-testvm01"}),
            "a picture asked of Operations, this VM": ([("vcenter_query", "bvx-testvm02 VM 정보"), ("ops_query", "bvx-testvm01 VM 토폴로지"),
                                                        ("vcenter_query", "이 VM 스냅샷 보여줘")],
                                                       {"default": "bvx-testvm01", "off": "bvx-testvm01"}),
            "a list, a picture, the rest": ([("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "bvx-testvm01 VM 토폴로지"),
                                             ("vcenter_query", "나머지 보여줘")], {"default": "16~30번째", "off": "16~30번째"}),
            "the rest right after": ([table, ("vcenter_query", "나머지 보여줘")],
                                     {"default": "nothing to continue", "off": "nothing to continue"}),
            "more detail right after": ([table, ("vcenter_query", "더 자세히 알려줘")], {"default": "no_match", "off": "no_match"}),
        }
        for name, (flow, wanted) in flows.items():
            for mode in ("default", "off"):
                with self.subTest(name, ledger=mode), mock_env(mode):
                    lab = L.AviLab()
                    for tool, q in flow:
                        out = lab.ask(tool, q)
                    self.assertIn(wanted[mode], str(out), str(out)[:200])
                    self.assertNotIn("로드밸런서", str(out.get("reply") or ""))       # never the table again

    def test_a_vm_shown_while_the_ledger_rested_is_in_the_file_after_it(self):
        # #1159 Codex P2: testvm02 -> (the file rests, a new Turn) testvm01 -> (the file works) another product's answer ->
        # a restart -> "이 VM" was testvm02: the slot of the resting minute reached no row. For the table, for the picture
        # and for vCenter's own answer about the VM.
        import tempfile
        import test_avi_lab as L
        import test_incident as TI
        from unittest import mock
        from brcm_mcp import ledger
        first, this = ("vcenter_query", "bvx-testvm02 VM 정보"), ("vcenter_query", "이 VM 스냅샷 보여줘")
        for shown in ("bvx-testvm01 VM 이 붙은 로드밸런서 상태", "bvx-testvm01 VM 토폴로지", "bvx-testvm01 VM 정보"):
            for new_turn in (True, False):
                made, real = [], TI.make_middleware

                def kept(names, _real=real, _made=made):
                    _made.append(_real(names))
                    return _made[-1]
                env = {"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tempfile.mkdtemp(), "l.db")}
                with self.subTest(shown, new_turn=new_turn), mock_env("default"), mock.patch.dict(os.environ, env):
                    ledger.reset()
                    try:
                        with mock.patch.object(TI, "make_middleware", kept):
                            lab = L.AviLab()
                        turns = made[-1]._turns
                        lab.ask(*first)
                        if new_turn:
                            turns.clear()
                        ledger.get().failed("write", RuntimeError("the lab's"))
                        lab.ask("vcenter_query", shown)
                        ledger.get()._paused_until = 0.0
                        lab.ask("ops_query", "알림 보여줘")
                        turns.clear()                                         # a restart: the file is all there is
                        self.assertIn("bvx-testvm01", str(lab.ask(*this)))
                    finally:
                        ledger.reset()

    def test_a_vm_shown_while_the_ledger_rested_keeps_the_time_it_was_shown(self):
        # #1159 Codex P2, second: shown -> the file rests for longer than vCenter keeps its memory -> it works again -> "이 VM":
        # laid over the row with the time of the recovery, the VM came back for ten more minutes. And written with a later
        # answer's row it is as old as it was, after a restart too. The seconds are after the table was shown.
        import tempfile
        import time
        import test_avi_lab as L
        import test_incident as TI
        from unittest import mock
        from brcm_mcp import ledger
        from vcenter_mcp.turn_memory import TurnMemory
        this, real_time, made_memory = ("vcenter_query", "이 VM 스냅샷 보여줘"), time.time, TurnMemory.__init__
        for shown in ("bvx-testvm01 VM 이 붙은 로드밸런서 상태", "bvx-testvm01 VM 토폴로지"):
            # (works again after, another product's answer then, a restart, "이 VM" asked after) -> is it still that VM?
            for works, between, restart, asked, known in ((700, False, False, 700, False), (700, True, False, 710, False),
                                                          (700, True, True, 710, False), (500, True, False, 550, True),
                                                          (500, True, True, 550, True), (500, True, True, 700, False)):
                made, real, clock, memories = [], TI.make_middleware, [0.0], []

                def remembered(memory, *args, _memories=memories, **kwargs):
                    made_memory(memory, *args, **kwargs)
                    _memories.append(memory)

                def kept(names, _real=real, _made=made):
                    _made.append(_real(names))
                    return _made[-1]
                env = {"BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tempfile.mkdtemp(), "l.db")}
                with self.subTest(shown, works=works, between=between, restart=restart, asked=asked), mock_env("default"), \
                        mock.patch.dict(os.environ, env), mock.patch.object(time, "time", lambda _c=clock: real_time() + _c[0]), \
                        mock.patch.object(TurnMemory, "__init__", remembered):
                    ledger.reset()
                    try:
                        with mock.patch.object(TI, "make_middleware", kept):
                            lab = L.AviLab()
                        turns = made[-1]._turns
                        lab.ask("vcenter_query", "bvx-testvm02 VM 정보")
                        turns.clear()
                        ledger.get().failed("write", RuntimeError("the lab's"))
                        lab.ask("vcenter_query", shown)
                        clock[0] = works
                        ledger.get()._paused_until = 0.0
                        if between:
                            lab.ask("ops_query", "알림 보여줘")
                        if restart:                                           # the products' own memory goes with the process
                            turns.clear()
                            self.assertTrue(memories)
                            for memory in memories:
                                memory._slots.clear()
                                memory._dropped.clear()
                        clock[0] = asked
                        out = str(lab.ask(*this))
                        self.assertNotIn("bvx-testvm02", out)
                        (self.assertIn if known else self.assertNotIn)("bvx-testvm01", out, out[:300])
                    finally:
                        ledger.reset()

    def test_a_vm_vcenter_does_not_know(self):
        before = len(self.lab.calls)
        out = self.lab.ask("vcenter_query", "nope-xx1 VM 로드밸런서 상태")
        self.assertIn("'nope-xx1' 이라는 이름의 객체가 없습니다", out["reply"])
        self.assertEqual([c[0] for c in self.lab.calls[before:]], ["vcenter_query"])

    def test_a_sentence_that_is_not_this_answer_is_the_products_own(self):
        before = len(self.lab.calls)
        out = self.lab.ask("avi_query", "Avi 풀 멤버 상태")
        # Avi's own members answer, not this one: no guest address asked. Since step 2 (test_avi_members_vm) that
        # answer has a VM column, asked of vCenter once by the members' addresses.
        calls = [c[:2] for c in self.lab.calls[before:]]
        self.assertEqual(calls[0], ("avi_query", "Avi 풀 멤버 상태"))
        self.assertEqual([c for c in calls[1:] if c != ("vcenter_query", "IP 가 10.1.1.2, 10.1.2.1, 10.1.1.1 인 VM")], [])
        self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-vm-load-balancer")


if __name__ == "__main__":
    unittest.main()
