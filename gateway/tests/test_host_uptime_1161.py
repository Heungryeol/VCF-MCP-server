"""#1161 (B, 159 12-22): a host's uptime asked of vcenter_query ended in "상세 업타임 정보는 제공되지 않습니다" ("esx08 호스트
업타임 알려줘") and "'esxi' 이라는 이름의 객체가 없습니다" ("esxi 의 업타임 시간 알려줘"), while Operations answers both with the
hosts' System Uptime (sys|uptime_latest). The gateway already kept the sentence with Operations when the model picked
ops_query (_sweep_vcenter, #741); this is the other direction."""
import unittest

import _checkout  # noqa: F401 - this checkout's sources first (#659 G-33)
from brcm_mcp import handover  # noqa: E402

MOUNTED = {"vcenter_query", "ops_query", "ops_get_metric", "ops_top_n", "nsx_query", "logs_query", "logs_incident"}
TO_OPS = [("ops_query", handover.HOST_UPTIME)]


def route(source, request, name=""):
    args = {"request": request}
    if name:
        args["name"] = name
    return handover.pre_route(source, request, args, None, MOUNTED)


class TestAHostsUptimeAskedOfVcenterGoesToOperations(unittest.TestCase):

    def test_the_two_sentences_of_159(self):
        self.assertEqual(route("vcenter_query", "esxi 의 업타임 시간 알려줘"), TO_OPS)
        self.assertEqual(route("vcenter_query", "esx08 호스트 업타임 알려줘"), TO_OPS)

    def test_other_ways_to_say_a_host(self):
        for q in ("호스트 업타임 알려줘", "ESXi 호스트 가동 시간", "esx08.rainbow.lab uptime", "esx08 업타임", "host uptime",
                  "esx 호스트들 가동 일수"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q), TO_OPS)

    def test_the_name_argument_counts(self):
        self.assertEqual(route("vcenter_query", "업타임 알려줘", name="esx08.rainbow.lab"), TO_OPS)

    def test_a_vm_question_stays_with_vcenter(self):
        for q in ("VM 업타임 보여줘", "가장 오래 켜진 VM", "esx08 호스트의 VM 업타임", "esx08-holodeck-911 업타임", "ks-cam 업타임",
                  "호스트가 언제 켜졌어", "가상 머신 가동 시간"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_sentences_that_are_not_an_uptime_question_stay(self):
        for q in ("esx08 호스트 정보", "esxi 버전 알려줘", "호스트 목록 보여줘", "호스트 업타임 확인하는 방법", "vCenter 업타임"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_asked_of_operations_it_stays_as_before(self):
        for q in ("esxi 의 업타임 시간 알려줘", "esx08 호스트 업타임 알려줘"):
            with self.subTest(sentence=q):
                self.assertEqual(route("ops_query", q), [])

    def test_without_operations_mounted_nothing_moves(self):
        got = handover.pre_route("vcenter_query", "esx08 호스트 업타임 알려줘", {"request": "esx08 호스트 업타임 알려줘"}, None,
                                 {"vcenter_query", "nsx_query"})
        self.assertNotEqual(got, TO_OPS)


class TestTheSentenceIsAnAllowList(unittest.TestCase):
    """QA r1 on #1167. F-1: the first cut moved every sentence holding a host word and an uptime word, so a sentence that
    turned the uptime down or asked for something else too lost vCenter's answer. F-2: "every vCenter" is asked of all the
    registered ones on main and must not go to the one Operations."""

    def test_uptime_turned_down_or_asked_beside_something_else_stays(self):
        for q in ("esx08 업타임 말고 상태 알려줘", "호스트 업타임 말고 버전 알려줘", "esx08 상태와 버전, 업타임", "호스트 인증서와 업타임",
                  "esx08 업타임이랑 CPU 사용률", "호스트 업타임 빼고 다 보여줘", "esx08 업타임 알림 있어?", "호스트 업타임 로그 보여줘",
                  "esx08 uptime and version"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_the_neighbours_operations_answers_still_move(self):
        for q in ("호스트별 업타임 보여줘", "업타임 긴 호스트 3대", "호스트 가동시간 100일 넘은 것",
                  "모든 호스트 업타임 알려줘", "호스트 업타임 순으로 정렬", "esx08 업타임 얼마나 돼?", "esxi 업타임 현황",
                  "show me the host uptime", "ESXi 호스트 가동 일수"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q), TO_OPS)

    def test_what_operations_does_not_answer_is_not_moved(self):
        # 158, 12-23: Operations answers "esx08 업타임 추이" with the CPU usage trend. ("가동 기간" was here too -- no_match then,
        # read as uptime since #1180: see TestTheFollowUpsOfThePostMergeReview.)
        for q in ("esx08 업타임 추이", "호스트 업타임 추세", "esx08 가동 기간 추이"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_every_vcenter_is_not_the_one_operations(self):
        for q in ("전체 환경 호스트 업타임", "모든 vCenter 호스트 업타임"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_more_host_name_shapes(self):
        for q in ("esxi01 업타임", "esxi-01.corp.local 업타임 알려줘", "ks-esx01 업타임"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q), TO_OPS)
        self.assertNotEqual(route("vcenter_query", "esx08-holodeck-911 업타임"), TO_OPS)      # a VM named after its host

    def test_a_legacy_vcenter_named_in_the_sentence_stays(self):
        from unittest import mock
        with mock.patch.object(handover.targets_mod, "legacy_named", return_value=[object()]):
            self.assertNotEqual(route("vcenter_query", "esx08 호스트 업타임 알려줘"), TO_OPS)


class TestANamedHostIsMovedOnlyWhenOperationsReadsTheName(unittest.TestCase):
    """Codex on #1167 (12-23): the gateway's allow-list is wider than Operations' own reader of "<name> 업타임"
    (product_mcp.uptime.named). A sentence that reader does not take as named was still moved, and Operations answered with
    every host instead of the one asked."""

    def test_the_sentence_of_the_review_goes_the_way_operations_reads_it(self):
        # On 12-23 Operations' reader did not take this ending and the sentence stayed. #1192 taught the reader "보여줘요": the
        # name is read, so the sentence is moved and answers that one host. The rule is the reader's word either way, so both
        # sides are held here -- this test said `uptime.named(q) == ""` and broke when the product learned the ending.
        from unittest import mock
        from product_mcp import uptime
        q = "esx08 호스트 업타임 보여줘요"
        self.assertEqual(uptime.named(q), "esx08")
        self.assertEqual(route("vcenter_query", q), TO_OPS)
        with mock.patch.object(handover.backends, "ops_uptime_named", return_value=""):       # the reader of 12-23
            self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_every_named_sentence_moved_is_one_operations_reads_as_that_name(self):
        from product_mcp import uptime
        for q in ("esx08 호스트 업타임 알려줘", "esx08 업타임", "esx08.rainbow.lab uptime", "esx08 업타임 얼마나 돼?",
                  "esxi01 업타임", "esxi-01.corp.local 업타임 알려줘", "ks-esx01 업타임", "esx08 호스트 업타임 보여줘요",
                  "esx08 업타임 좀 보여줄래", "esx08 호스트 가동 시간 확인"):
            with self.subTest(sentence=q):
                moved = route("vcenter_query", q) == TO_OPS
                name = handover.re.search(handover._HOST_NAME, q, handover.re.I).group().lower()
                if moved:
                    self.assertEqual(uptime.named(q).lower(), name, q)

    def test_sentences_without_a_name_are_not_held_back(self):
        for q in ("esxi 의 업타임 시간 알려줘", "호스트별 업타임 보여줘", "업타임 긴 호스트 3대", "호스트 업타임 보여줘요"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q), TO_OPS)

    def test_without_the_products_reader_a_named_sentence_stays(self):
        from unittest import mock
        with mock.patch.object(handover.backends, "ops_uptime_named", return_value=""):
            self.assertNotEqual(route("vcenter_query", "esx08 호스트 업타임 알려줘"), TO_OPS)
            self.assertEqual(route("vcenter_query", "호스트별 업타임 보여줘"), TO_OPS)


class TestAProductWordInTheNameArgumentIsNotSent(unittest.TestCase):
    """Codex on #1167 (12-24): the model may send "esxi 의 업타임 시간 알려줘" with name="esxi". The hand-over kept that name, so
    Operations looked for a host called "esxi" and answered not-found -- the failure this hand-over is for."""

    def test_the_sentence_is_still_moved(self):
        self.assertEqual(route("vcenter_query", "esxi 의 업타임 시간 알려줘", name="esxi"), TO_OPS)
        self.assertEqual(route("vcenter_query", "호스트 업타임 알려줘", name="ESXi"), TO_OPS)

    def test_a_product_word_does_not_travel_as_the_name(self):
        for name in ("esxi", "ESXi", " esx ", "vcenter", "vSphere"):
            with self.subTest(name=name):
                self.assertFalse(handover._sends_name(handover.HOST_UPTIME, name), name)

    def test_a_real_host_name_travels(self):
        for name in ("esx08", "esx08.rainbow.lab", "esxi01", "ks-esx01", "ks-mgmt-cl01"):
            with self.subTest(name=name):
                self.assertTrue(handover._sends_name(handover.HOST_UPTIME, name), name)

    def test_the_other_hand_overs_are_as_before(self):
        self.assertFalse(handover._sends_name("sweep vsan_cmmds", "vSAN"))          # the sweep routes dropped it already (159 11-19)
        self.assertTrue(handover._sends_name("sweep vm_tools", "ks-mgmt-cl01"))
        for why in ("alert list", "capacity", "slowdown", "health colour"):
            with self.subTest(why=why):
                self.assertTrue(handover._sends_name(why, "esxi"), why)             # only the two kinds of hand-over drop it


class TestTheFollowUpsOfThePostMergeReview(unittest.TestCase):
    """Admin's post-merge review of #1167 (P3, four items)."""

    def test_the_period_word_is_moved_again(self):
        # Operations reads "가동 기간" as uptime since #1180; the hand-over had left it out while it was no_match there.
        for q in ("esx08 가동 기간", "ESXi 호스트 가동 기간", "호스트 가동기간 알려줘", "esx08.rainbow.lab 가동 기간"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q), TO_OPS)

    def test_a_pointed_host_without_a_name_stays(self):
        # "esx08 정보" -> "이 호스트 업타임은?": moved without a name, Operations answered every host's table for the one asked.
        for q in ("이 호스트 업타임은?", "이 호스트의 업타임 알려줘", "그 호스트 업타임", "해당 호스트 업타임 알려줘", "이 esxi 업타임",
                  "그 호스트 가동 시간"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)

    def test_a_pointed_host_the_model_named_is_moved_with_any_pointer(self):
        for q in ("이 호스트 업타임은?", "그 호스트 업타임", "해당 호스트 업타임 알려줘"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q, name="esx08.rainbow.lab"), TO_OPS)
                self.assertTrue(handover._sends_name(handover.HOST_UPTIME, "esx08.rainbow.lab"))

    def test_a_pointer_with_a_name_that_is_no_host_stays(self):
        for name in ("호스트", "esxi", "bvx-testvm02", "ks-mgmt-cl01"):
            with self.subTest(name=name):
                self.assertNotEqual(route("vcenter_query", "이 호스트 업타임은?", name=name), TO_OPS)

    def test_a_server_or_a_thing_is_the_host_the_model_named(self):
        # #1195: "이 서버", "이거" + name=esx08 were no_match, "저 호스트" the host's state without its uptime, "이 장비" the VMs on it.
        for q in ("이 서버 업타임", "저 호스트 업타임 알려줘", "이거 업타임", "이 장비 업타임은?", "그 서버 가동 시간"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q, name="esx08"), TO_OPS)
                self.assertRegex(handover._said_as_host(q, "esx08"), r"^호스트(?:은)? ")            # what Operations is asked
                self.assertNotEqual(route("vcenter_query", q), TO_OPS)
                self.assertNotEqual(route("vcenter_query", q, name="bvx-testvm01"), TO_OPS)      # that VM's uptime
        for q in ("이 서버 업타임 말고 버전", "이 서버 버전", "이거 언제 켜졌어?", "이 서버의 VM 업타임"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("vcenter_query", q, name="esx08"), TO_OPS)
        self.assertEqual(handover._said_as_host("esx09 이 서버 업타임", "esx08"), "esx09 이 서버 업타임")

    def test_every_host_in_the_name_is_no_name(self):
        for name in ("모든 호스트", "전체 호스트", "호스트 전체", "전체", "all hosts"):
            with self.subTest(name=name):
                self.assertEqual(route("vcenter_query", "호스트 업타임", name=name), TO_OPS)
                self.assertFalse(handover._sends_name(handover.HOST_UPTIME, name))
                self.assertNotEqual(route("vcenter_query", "이 호스트 업타임은?", name=name), TO_OPS)

    def test_a_list_or_a_pointer_written_as_a_name(self):
        for name in ("호스트 목록", "호스트 리스트"):
            with self.subTest(name=name):
                self.assertEqual(route("vcenter_query", "호스트 업타임", name=name), TO_OPS)
                self.assertFalse(handover._sends_name(handover.HOST_UPTIME, name))
        for name in ("이호스트", "이 호스트의", "그 호스트는", "해당호스트"):
            with self.subTest(name=name):                  # which one it is, vCenter's memory knows
                self.assertNotEqual(route("vcenter_query", "이 호스트 업타임", name=name), TO_OPS)
                self.assertNotEqual(route("vcenter_query", "업타임 알려줘", name=name), TO_OPS)
        for name in ("호스트01", "esx08"):
            self.assertEqual(route("vcenter_query", "이 호스트 업타임은?", name=name), TO_OPS, name)

    def test_the_hosts_of_the_table_above(self):
        from brcm_mcp import rowpick
        table = rowpick.Rows(["esx08", "esx09", "esx10", "esx11"], 1, "host", "")
        for q in ("이 호스트들 업타임", "이 4대 호스트 업타임 알려줘", "위 호스트들의 업타임은?"):
            with self.subTest(sentence=q):
                got = rowpick.these_hosts(q, table)
                self.assertEqual((got.name, got.request), ("", "호스트 업타임 보여줘"))
                self.assertIn("호스트 4대(esx08, esx09, esx10, esx11)만 골라 볼 수 없어 전체 호스트의", got.line)
        self.assertIn("4대라 어느 3대인지 알 수 없습니다", rowpick.these_hosts("이 3대 호스트 업타임", table))
        for rows in (None, rowpick.Rows(["a"], 1, "vm", ""), rowpick.Rows(["esx1"], 16, "host", ""), rowpick.Rows(["esx1"], 1, "host", "ks-wld01")):
            self.assertIn("호스트 표가 없어 어느 3대인지", rowpick.these_hosts("이 3대 호스트 업타임", rows))
        for q in ("이 호스트 업타임", "호스트들 업타임", "이 3대 VM 업타임", "이 호스트들 버전", "이 호스트들 업타임 말고 버전", "3대 호스트 업타임"):
            self.assertIsNone(rowpick.these_hosts(q, table), q)

    def test_the_hosts_of_the_table_above_through_the_gateway(self):
        import test_incident as TI
        lab = TI.Lab()
        lab.ask("vcenter_query", "호스트 목록 보여줘")
        out = lab.ask("vcenter_query", "이 호스트들 업타임")
        self.assertEqual(lab.calls[-1][:2], ("ops_query", "호스트 업타임 보여줘"))
        self.assertTrue(str(out.get("reply")).startswith("앞 표의 호스트 4대("), out)
        count = len(lab.calls)
        self.assertIn("어느 3대인지 알 수 없습니다", lab.ask("vcenter_query", "이 3대 호스트 업타임")["reply"])
        self.assertEqual(len(lab.calls), count)

    def test_a_word_that_only_ends_like_a_pointer_is_none(self):
        # "각 호스트", "모든 호스트" are every host; "그" inside another word is no pointer.
        for q in ("각 호스트 업타임", "모든 호스트 업타임", "호스트 업타임 알려줘"):
            with self.subTest(sentence=q):
                self.assertEqual(route("vcenter_query", q), TO_OPS)

    def test_a_kind_word_does_not_travel_as_the_name(self):
        for name in ("호스트", "host", "Hosts", "esxi 호스트", "ESXi host", "호스트들"):
            with self.subTest(name=name):
                self.assertFalse(handover._sends_name(handover.HOST_UPTIME, name), name)

    def test_a_name_beside_a_kind_word_travels(self):
        for name in ("esx08 호스트", "호스트 esx08.rainbow.lab", "host-prod", "ks-esx01"):
            with self.subTest(name=name):
                self.assertTrue(handover._sends_name(handover.HOST_UPTIME, name), name)

    def test_the_kind_word_is_kept_only_on_this_hand_over(self):
        self.assertTrue(handover._sends_name("sweep vm_tools", "호스트"))             # the sweep routes are as before
        self.assertTrue(handover._sends_name("alert list", "host"))

    def test_the_sentence_says_the_kind_the_dropped_name_said(self):
        self.assertEqual(route("vcenter_query", "업타임 알려줘", name="호스트"), TO_OPS)
        self.assertEqual(handover._uptime_request("업타임 알려줘"), "호스트 업타임 알려줘")
        for q in ("호스트 업타임 알려줘", "esxi 의 업타임 시간 알려줘", "esx08 업타임"):
            with self.subTest(sentence=q):
                self.assertEqual(handover._uptime_request(q), q)                   # a host is said already


class TestAPointedHostNamedByAnyNameIsMoved(unittest.TestCase):
    """QA of #1203, U-1: the first cut took only the esx shape as the host in `name`, so a host registered by its address
    or under another name lost the uptime main answered."""

    def test_a_name_of_another_shape_is_moved_as_on_main(self):
        # An address is vCenter's own answer since 12-24 (TestAnAddressIsVcenters); a name of another shape moves as before.
        for q, name in (("이 호스트 업타임은?", "호스트01"), ("그 호스트 업타임", "호스트01"), ("해당 호스트 업타임 알려줘", "호스트01")):
            with self.subTest(sentence=q, name=name):
                self.assertEqual(route("vcenter_query", q, name=name), TO_OPS)
                self.assertTrue(handover._sends_name(handover.HOST_UPTIME, name))           # and the name travels

    def test_with_and_without_the_pointer_the_same_name_goes_the_same_way(self):
        for name in ("10.10.10.8", "호스트01", "esx08", "esx08.rainbow.lab"):
            with self.subTest(name=name):
                self.assertEqual(route("vcenter_query", "이 호스트 업타임은?", name=name),
                                 route("vcenter_query", "호스트 업타임", name=name))

    def test_the_neighbours_that_stay(self):
        self.assertNotEqual(route("vcenter_query", "이 호스트 업타임은?"), TO_OPS)                # no name
        for name in ("호스트", "이 호스트", "그 호스트", "esxi 호스트", "bvx-testvm02", "ks-mgmt-cl01"):
            with self.subTest(name=name):
                self.assertNotEqual(route("vcenter_query", "이 호스트 업타임은?", name=name), TO_OPS)

    def test_what_says_an_object(self):
        for name in ("esx08", "10.10.10.8", "호스트01", "이 호스트 esx08", "ks-esx01"):
            with self.subTest(name=name):
                self.assertTrue(handover._names_a_host(name), name)
        for name in ("", "  ", "호스트", "이 호스트", "해당 esxi", "ESXi host", "그"):
            with self.subTest(name=name):
                self.assertFalse(handover._names_a_host(name), name)


class TestAnAddressIsVcenters(unittest.TestCase):
    """Admin, 12-24: an address's owner or uptime is read from the hosts' vmks and the VMs' guests, whichever tool the model picked."""
    TO_VC = [("vcenter_query", handover.IP_OWNER)]

    def test_asked_of_operations_it_moves_and_asked_of_vcenter_it_stays(self):
        for q, name in (("192.168.201.8 업타임", ""), ("192.168.201.8 호스트 업타임", "192.168.201.8"), ("호스트 업타임", "192.168.201.8"),
                        ("이 호스트 업타임은?", "10.10.10.8"), ("해당 호스트 업타임 알려줘", "192.168.201.108"), ("192.168.201.59 는 어떤 VM이야?", ""),
                        ("192.168.201.8 언제 부팅했어?", ""), ("192.168.201.8 뭐야?", "")):
            with self.subTest(sentence=q, name=name):
                self.assertEqual(route("ops_query", q, name=name), self.TO_VC)
                self.assertEqual(route("vcenter_query", q, name=name), [])

    def test_asked_of_the_other_products_it_moves_too(self):
        """The model chose ni_query for "192.168.201.119 업타임" and NI answered that it has no uptimes (159, 12-25)."""
        tools = {"vcenter_query", "ops_query", "ni_query", "nsx_query", "avi_query", "logs_query"}
        uptime = (("192.168.201.119 업타임", ""), ("192.168.201.8 호스트 업타임", "192.168.201.8"))
        whose = (("192.168.201.59 는 어떤 VM이야?", ""), ("10.0.0.40 뭐야?", ""))
        for tool, moves, stays in (("ni_query", uptime + whose, ()), ("ops_query", uptime + whose, ()), ("nsx_query", uptime, whose),
                                   ("logs_query", uptime, whose), ("avi_query", (), uptime + whose)):      # a VIP is Avi's to know
            for asked, to_vc in ((moves, True), (stays + (("192.168.201.8 과 192.168.201.9 통신", ""),), False)):
                for q, name in asked:
                    with self.subTest(tool=tool, sentence=q):
                        self.assertEqual(handover.pre_route(tool, q, {"name": name} if name else {}, None, tools) == self.TO_VC, to_vc)

    def test_the_neighbours_are_as_they_were(self):
        for q in ("192.168.201.8 빼고 호스트 업타임", "192.168.201.8 업타임 추이", "VIP 192.168.201.8 업타임", "192.168.201.0/24 업타임", "esx99 호스트 업타임",
                  "호스트 업타임", "ESXi 9.1.1.0 호스트 업타임"):
            with self.subTest(sentence=q):
                self.assertNotEqual(route("ops_query", q), self.TO_VC)
        self.assertEqual(route("vcenter_query", "esx08 호스트 업타임 알려줘"), TO_OPS)
        self.assertNotEqual(handover.pre_route("ops_query", "192.168.201.8 업타임", {}, None, {"ops_query"}), self.TO_VC)

    def test_this_vm_after_it_through_the_gateway(self):
        import test_incident as TI
        for tool in ("ops_query", "vcenter_query"):
            lab = TI.Lab()
            lab.ask("vcenter_query", "bvx-testvm02 VM 정보")
            lab.ask(tool, "192.168.110.10 업타임 알려줘", name="192.168.110.10 업타임")
            self.assertIn("bvx-testvm02", str(lab.ask("vcenter_query", "이 VM 상태")), tool)

    def test_a_legacy_vcenter_named_beside_it_keeps_the_route_it_had(self):
        from unittest import mock
        self.assertEqual(route("ops_query", "192.168.201.8 업타임"), self.TO_VC)
        with mock.patch.object(handover.targets_mod, "legacy_named", return_value=[object()]):
            self.assertNotEqual(route("ops_query", "192.168.201.8 업타임"), self.TO_VC)

    def test_through_the_gateway(self):
        import test_incident as TI
        for tool, args in (("ops_query", {}), ("ops_query", {"name": "192.168.110.10"}), ("vcenter_query", {})):
            with self.subTest(tool=tool, args=args):
                lab = TI.Lab()
                out = lab.ask(tool, "192.168.110.10 호스트 업타임", **args)
                self.assertIn("호스트 esx08.rainbow.lab — vmk0, IP 192.168.110.10, 업타임 12일 3시간", str(out.get("headline") or out))
                self.assertEqual([c[0] for c in lab.calls if c[0] != "vcenter_query"], [])


if __name__ == "__main__":
    unittest.main()
