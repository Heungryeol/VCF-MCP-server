"""12-29 스위프에서 남은 Ops 오답(#1195): 물은 계정이 빠진 비밀번호 표, 말로 쓴 개수, 밤 12시, 관계로 센 VM 수.
What the 12-29 sweeps left (#1195): a password table without the account asked, a count in words, twelve at night, the VMs counted by relationship."""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_sweep_s1_ops_1229 as S  # noqa: E402
import test_sweep_s2_ops_1229 as S2  # noqa: E402
import test_sweep_s3_ops_1229 as S3  # noqa: E402
from product_mcp import asked_shapes as shapes  # noqa: E402
from product_mcp import asked_answers as answers, timeofday  # noqa: E402
from product_mcp.tools import wire_len  # noqa: E402

DAY = 86_400_000


def account(fqdn, user, days, kind="ESX", status="ACTIVE"):
    return {"applianceFqdn": fqdn, "userName": user, "displayApplianceType": kind, "status": status, "accountType": "SYSTEM", "expiryDate": S2.MS + days * DAY if days is not None else 0}


ACCOUNTS = [account(f"esx{n:02d}.lab.example", "root", 10 + n) for n in range(1, 8)] + [
    account("ks-ops.lab.example", "root", 300, "VCF Operations"), account("ks-ops.lab.example", "admin", 280, "VCF Operations"), account("ks-ops-logs.lab.example", "root", 200, "VCF Operations for Logs"),
    account("ks-vcs9-mgmt.lab.example", "root", None, "vCenter"), account("ks-vcs9-mgmt.lab.example", "administrator@vsphere.local", 40, "vCenter"), account("192.168.130.9", "root", 90, "NSX Edge")]


class Lab(S3.Lab):
    INTERVALS = []

    async def send(self, prepared):
        path = str(prepared.url).split("?")[0]
        if "password-management/accounts/query" in path:
            return 200, {"vcfPasswordAccounts": ACCOUNTS}, {}
        if path.endswith("/stats"):
            q = prepared.query or {}
            Lab.INTERVALS.append((q.get("intervalType"), q.get("intervalQuantifier")))
        return await super().send(prepared)


def ask(q, name="", **kw):
    return S3.ask(q, name, client=kw.pop("client", Lab), **kw)


def hours(q, name="", **kw):
    with mock.patch.object(S2, "STATS", S3.STATS):
        return S2.hours(q, name, client=Lab, **kw)


def metric_of(q, name, metric):
    """ops_get_metric 에 이름을 준 부름: (답, 조회한 구간). / A call of ops_get_metric with a name: (the answer, the spans read)."""
    lab = Lab()
    svc = S.F.dv.service()
    svc.client = lab
    with mock.patch.object(S, "STATS", S3.STATS), mock.patch.object(S.ToolService, "_catalog_for", S._items), mock.patch("time.time", return_value=S2.MS / 1000):
        tools = asyncio.run(S.server.build_server(svc.config, svc.index, svc.client).get_tools())
        out = asyncio.run(tools["ops_get_metric"].fn(request=q, name=name, metric=metric))
    return out, lab.asked


class TestPasswords(unittest.TestCase):
    def test_the_account_asked_is_the_row(self):
        for q, name in (("ks-ops root 비밀번호 만료일", ""), ("ks-ops 의 root 계정 비밀번호 언제 만료돼?", ""), ("root 비밀번호 만료일", "ks-ops"), ("KS-OPS.lab.example root 패스워드 만료일 알려줘", "")):
            out = ask(q, name)
            self.assertIn("ks-ops.lab.example root 의 비밀번호 만료일은 2027-10-25 입니다(남은 일수 300일)", S.first(out), q)
            self.assertEqual((S.column(out, 4), S.column(out, 5)), (["ks-ops.lab.example"], ["root"]), q)
        self.assertEqual(S.column(ask("ks-ops 비밀번호 만료일"), 5), ["admin", "root"])
        self.assertEqual(S.column(ask("192.168.130.9 비밀번호 만료일"), 4), ["192.168.130.9"])
        self.assertEqual(S.column(ask("ks-vcs9-mgmt administrator 비밀번호 만료일"), 5), ["administrator@vsphere.local"])
        self.assertIn("미설정(no expiry)", S.first(ask("ks-vcs9-mgmt root 비밀번호 만료일")))
        self.assertEqual(len(S.column(ask("root 비밀번호 만료일"))), 11)
        self.assertEqual(S.column(ask("esx03 이랑 ks-ops root 비밀번호 만료일"), 4), ["esx03.lab.example", "ks-ops.lab.example"])

    def test_the_login_of_a_component(self):
        self.assertEqual(S.column(ask("vCenter root 비밀번호 만료일"), 4), ["ks-vcs9-mgmt.lab.example"])
        self.assertEqual(S.column(ask("NSX root 비밀번호 만료일"), 4), ["192.168.130.9"])
        self.assertEqual(len(S.column(ask("ESXi 호스트 root 비밀번호 만료일"))), 7)
        out = ask("NSX admin 비밀번호 만료일")               # another component has an admin
        self.assertIn("nsx 의 admin 계정은", S.said(out))
        self.assertEqual(S.column(out), [])

    def test_one_not_there_is_said(self):
        self.assertIn("esx09 계정은", S.said(ask("esx09 root 비밀번호 만료일")))
        out = ask("ks-nope root 비밀번호 만료일")
        self.assertIn("ks-nope 계정은 Operations 의 Fleet 비밀번호 관리에 없습니다(not found, VCF 비밀번호 계정 13개)", S.said(out))
        self.assertEqual(S.column(out), [])
        self.assertIn("ks-ops 의 audit", S.said(ask("ks-ops audit 비밀번호 만료일")))
        self.assertIn("비슷한 이름: ks-vcs9-mgmt.lab.example", S.said(ask("ks-vcs9 root 비밀번호 만료일")))
        both = ask("esx03 이랑 ks-nope 비밀번호 만료일")
        self.assertEqual(S.column(both, 4), ["esx03.lab.example"])
        self.assertIn("ks-nope 계정은", S.first(both))

    def test_the_rest_keep_the_summary(self):
        for q in ("비밀번호 만료 임박 계정 있어?", "VCF 비밀번호 만료일", "VCF 9.1 비밀번호 만료 계정", "ESXi 비밀번호 만료일", "NSX 비밀번호 만료일", "ks-ops 빼고 비밀번호 만료일", "password expiry", "show expiring passwords in 30 days"):
            out = ask(q)
            self.assertIn("만료 임박 계정 0개, 만료된 계정 0개", S.first(out), q)
            self.assertEqual(len(S.column(out)), 5, q)

    def test_a_word_not_known_keeps_the_summary(self):
        # QA of this branch (12-29): another product's admin, a state, a period or a range was answered with the rows of what was read.
        for q in ("Avi 컨트롤러 admin 비밀번호 만료일", "NI admin 비밀번호 만료일", "HCX admin 비밀번호 만료일", "Harbor admin 계정 비밀번호 만료일", "Operations for Networks admin 비밀번호 만료일", "데이터베이스 admin 비밀번호 언제 만료돼?", "윈도우 서버 administrator 비밀번호 만료일",
                  "리눅스 VM root 비밀번호 만료일", "만료된 root 비밀번호 있어?", "30일 안에 만료되는 root 비밀번호 있어?", "root 비밀번호 만료 임박한 거", "ks-ops 만료된 비밀번호 있어?", "esx05 비밀번호 만료 임박했어?", "esx05 root 비밀번호 만료됐어?",
                  "esx01~esx05 비밀번호 만료일", "esx01 부터 esx05 까지 root 비밀번호 만료일", "D-30 비밀번호 만료 계정", "비밀번호 만료 top-5", "ks-mgmt-cl01 root 비밀번호 만료일", "ks-dc01 비밀번호 만료일", "lab.example 비밀번호 만료 계정", "vsphere.local 비밀번호 만료일",
                  "esx05 비밀번호 만료 정책", "ks-ops root 비밀번호 만료 기간 늘리는 법", "esx05 비밀번호 변경 이력", "root 비밀번호 만료 top 3", "esx05 인증서랑 root 비밀번호 만료일", "esx01-esx05 비밀번호 만료일", "esx01-05 root 비밀번호 만료일", "ks-ops NSX admin 비밀번호 만료일", "esx05 vcenter root 비밀번호 만료일", "NSX Manager admin 비밀번호 만료일", "password expired accounts", "expired password accounts", "local accounts password expiry", "service 계정 비밀번호 만료일", "모든 노드 비밀번호 만료일", "호스트 root 비밀번호 만료일"):
            self.assertIsNone(answers.accounts_asked(q, "", ACCOUNTS), q)
        for q in ("Avi admin 비밀번호 만료일", "만료된 root 비밀번호 있어?", "esx01~esx05 비밀번호 만료일"):
            self.assertRegex(S.first(ask(q)), r"만료 임박 계정 0개|만료된 계정 0개", q)
        for q in ("esx05 비밀번호 변경 이력", "ks-ops 만료된 비밀번호 있어?"):
            self.assertIsNone(answers.accounts_asked(q, "ks-ops", ACCOUNTS), q)

    def test_a_name_in_the_list_that_looks_like_a_range(self):
        there = [*ACCOUNTS, account("sc-esx-01-02.lab.example", "root", 50)]
        self.assertEqual([a["applianceFqdn"] for a in answers.accounts_asked("sc-esx-01-02 root 비밀번호 만료일", "", there).rows], ["sc-esx-01-02.lab.example"])
        self.assertEqual(len(answers.accounts_asked("esx05 ESXi root 비밀번호 만료일", "", ACCOUNTS).rows), 1)

    def test_a_node_not_there(self):
        for q, name, word in (("192.168.130.99 root 비밀번호 만료일", "", "192.168.130.99"), ("비밀번호 만료일", "192.168.130.99", "192.168.130.99"), ("esx8 root 비밀번호 만료일", "", "esx8"), ("svc-mon-01 계정 비밀번호 만료일", "", "svc-mon-01")):
            out = ask(q, name)
            self.assertIn(f"{word} 계정은 Operations 의 Fleet 비밀번호 관리에 없습니다", S.said(out), q)
            self.assertEqual(S.column(out), [], q)
        self.assertIn("비슷한 이름: esx05.lab.example", S.said(ask("esx5 root 비밀번호 만료일")))
        for q in ("ks-mgmt root 비밀번호 만료일",):         # the inventory says whether it is a cluster, whatever it is called
            with mock.patch.object(S.ToolService, "_kinds_of", mock.AsyncMock(return_value={"ClusterComputeResource"})):
                self.assertIn("만료 임박 계정 0개", S.first(ask(q)))

    def test_a_password_typed_is_not_repeated(self):
        for q in ("esx05 root 비번은 VMware1! 이야 만료일 알려줘", "esx05 root 비밀번호 VMware1! 만료일", "ks-ops root 비밀번호 passw0rd-1 만료일", "root 비번 Passw0rd1 만료일", "Passw0rd1 이 root 비밀번호야 만료일은?"):
            self.assertNotRegex(S.said(ask(q)), r"(?i)vmware1|passw0rd", q)

    def test_what_may_be_a_password_is_not_repeated_before_the_word(self):
        for q in ("summer-2026 비밀번호 만료일", "summer-2026 계정 비밀번호 만료일", "winter2026 비밀번호 만료일", "passw0rd-1 비밀번호 만료일", "hello-1234 root 비밀번호 만료일",
                  "esx01.lab.example-esx05.lab.example 비밀번호 만료일"):
            out = ask(q)
            self.assertIn("만료 임박 계정 0개", S.first(out), q)
            self.assertEqual("비밀번호 관리 목록에 없습니다(not found)" in S.first(out), "esx01" not in q, q)
            self.assertNotIn(q.split(" 비밀번호")[0].split()[-1] if "root" not in q and "계정" not in q else q.split()[0], S.said(out), q)
        self.assertTrue(S.first(ask("summer-2026 비밀번호 만료일")).startswith("말씀하신 이름은 비밀번호 관리 목록에 없습니다"))
        for q in ("ks-ops summer-2026 비밀번호 만료일", "ks-ops summer-2026 root 비밀번호 만료일"):        # the node found keeps its rows
            out = ask(q)
            self.assertIn("ks-ops", S.first(out), q)
            self.assertIn("말씀하신 다른 이름 1개의 계정은", S.first(out), q)
            self.assertNotIn("summer", str(out), q)
        self.assertTrue(S.first(ask("summer-2026 winter-2026 비밀번호 만료일")).startswith("말씀하신 이름들은 비밀번호"))
        self.assertLessEqual(wire_len(ask("summer-2026 비밀번호 만료일", cap=1000)), 1000)
        there = [*ACCOUNTS, account("web-2026.lab.example", "root", 50)]
        self.assertEqual(len(answers.accounts_asked("web-2026 root 비밀번호 만료일", "", there).rows), 1)

    def test_within_the_cap(self):
        for cap in (700, 1000):
            out = ask("root 비밀번호 만료일", cap=cap)
            self.assertLessEqual(wire_len(out), cap)
            self.assertIn("/ 전체 11개", S.first(out))


class TestRankings(unittest.TestCase):
    def test_a_count_in_words_keeps_the_side(self):
        for q in ("CPU 제일 낮은 VM 세 대", "CPU 가장 낮은 VM 세 대", "CPU 낮은 VM 세 대", "CPU 제일 낮은 VM 세 개 보여줘", "지금 CPU 제일 낮은 VM 세 대"):
            for out in (ask(q), ask(q, "VM"), ask(q, tool="ops_top_n"), ask(q, tool="ops_top_n", metric="CPU", kind="VirtualMachine")):
                self.assertEqual(S.column(out), ["0.Bastion", "BVX-runner", "bvx-mcp"], q)
        self.assertEqual(S.column(ask("CPU 제일 높은 VM 세 대")), S3.BY_CPU[:3])
        self.assertEqual(S.column(ask("CPU 제일 낮은 호스트 두 대")), ["esx08.lab.example", "esx10.lab.example"])

    def test_a_ranking_of_no_kind_is_asked_back(self):
        for q in ("CPU 탑5", "CPU 탑 5", "CPU 톱5 보여줘", "CPU top5", "메모리 탑5", "CPU 상위 5개", "CPU 사용률 탑5"):
            self.assertIn("순위를 매길 대상 종류와 지표를 함께 적어", S.said(ask(q)), q)
        for q in ("esx08 CPU 탑5", "CPU 탑5 VM", "CPU 탑5 추이", "CPU 탑5 말고 전체", "CPU 메모리 탑5", "디스크 탑5"):
            self.assertFalse(shapes.topped_without_kind(q), q)
        self.assertEqual(S.column(ask("CPU 탑5 VM")), S3.BY_CPU)


class TestTimes(unittest.TestCase):
    def setUp(self):
        # The sentences name days around the lab's now. night_twelve() called straight reads the clock, so on the real one
        # "12월 29일 밤 12시까지" was a day still to come only until that night (main's CI, 12-30, #1255).
        clock = mock.patch("time.time", return_value=S2.NOW.timestamp())
        clock.start()
        self.addCleanup(clock.stop)

    def test_twelve_at_night_is_midnight(self):
        for q in ("어제 밤 12시 esx10 CPU", "어제 밤 12시에 esx10 CPU 사용률", "어제밤 12시 esx10 CPU 사용률", "12월 28일 밤 12시에 esx10 CPU 사용률", "2026년 12월 28일 밤 12시 esx10 CPU 사용률"):
            self.assertEqual(hours(q), ("12-29 00:00", 1.0), q)
        midnight = S2.MS - 102 * 60_000
        self.assertEqual(metric_of("어제 밤 12시에 CPU", "esx10", "CPU 사용률")[1], [(midnight, midnight + 3_600_000)])
        self.assertEqual(hours("그제 밤 12시 esx10 CPU 사용률"), ("12-28 00:00", 1.0))
        self.assertEqual(hours("어제 밤 12시부터 esx10 CPU 사용률"), ("12-29 00:00", 1.7))
        self.assertEqual(hours("어제 밤 12시까지 esx10 CPU 사용률"), ("12-28 00:00", 24.0))

    def test_the_other_twelves_stay(self):
        for q, want in (("어제 12시 esx10 CPU 사용률", ("12-28 12:00", 1.0)), ("어제 오후 12시 esx10 CPU 사용률", ("12-28 12:00", 1.0)), ("어제 새벽 12시 esx10 CPU 사용률", ("12-28 00:00", 1.0)),
                        ("어제 오전 12시 esx10 CPU 사용률", ("12-28 00:00", 1.0)), ("어제 밤 11시 esx10 CPU 사용률", ("12-28 23:00", 1.0)), ("어제 밤 12시부터 2시까지 esx10 CPU 사용률", ("12-29 00:00", 1.7))):
            self.assertEqual(hours(q), want, q)
        for q in ("어제 낮 12시 esx10 CPU", "어제 정오 esx10 CPU", "오늘 밤 12시 esx10 CPU", "어젯밤 12시 esx10 CPU", "어제 밤 12시간 esx10 CPU", "어제 18시부터 어제 밤 12시까지 esx10 CPU", "13월 40일 밤 12시 esx10 CPU"):
            self.assertEqual(timeofday.night_twelve(q), q)
        self.assertEqual(timeofday.night_twelve("2026년 12월 31일 밤 12시 esx10 CPU"), "2027년 1월 1일 0시 esx10 CPU")

    def test_twelve_at_night_not_come_or_not_settled(self):
        for q in ("12월 29일 밤 12시 esx10 CPU 사용률", "2026-12-29 밤 12시 esx10 CPU 사용률"):
            self.assertEqual(S.said(ask(q)), S.said(ask("오늘 밤 12시 esx10 CPU 사용률")), q)
            self.assertIn("아직 오지 않은 때입니다", S.said(ask(q)), q)
        for q in ("어제 밤 12시 이전 esx10 CPU 사용률", "어제 밤 12시 전 esx10 CPU", "어제 밤 12시 이전까지 esx10 CPU", "어제 밤 12시 30분까지 esx10 CPU", "어제 밤 12시부터 오늘 아침까지 esx10 CPU", "12월 29일 밤 12시까지 esx10 CPU", "12월 31일 밤 12시 esx10 CPU"):
            self.assertEqual(timeofday.night_twelve(q), q)
        with mock.patch("time.time", return_value=S2.NOW.replace(year=2027, month=1, day=5).timestamp()):
            self.assertEqual(timeofday.night_twelve("12월 28일 밤 12시 esx10 CPU"), "12월 29일 0시 esx10 CPU")
            self.assertEqual(timeofday.night_twelve("1월 4일 밤 12시 esx10 CPU"), "1월 5일 0시 esx10 CPU")

    def test_a_date_with_its_year_is_as_it_was(self):
        self.assertEqual(hours("올해 1월 2일 밤 12시 esx10 CPU 사용률"), ("01-03 00:00", 1.0))
        for q in ("작년 12월 31일 밤 12시 esx10 CPU 사용률", "12월 31일 밤 12시 이전 esx10 CPU 사용률", "12월 31일 밤 12시 esx10 CPU 사용률"):
            self.assertEqual(timeofday.night_twelve(q), q)
            self.assertNotIn("오늘 밤", timeofday.as_read(q), q)

    def test_around_twelve_at_night(self):
        for q, want in (("어제 밤 12시 전후 esx10 CPU 사용률", ("12-28 23:00", 2.0)), ("그제 밤 12시 앞뒤로 esx10 CPU 사용률", ("12-27 23:00", 2.0))):
            self.assertEqual(hours(q), want, q)

    def test_a_table_that_does_not_use_it_says_so(self):
        for q in ("어제 밤 12시 VM CPU", "어제 밤 12시 호스트 CPU", "어제 밤 12시 CPU 높은 VM"):
            self.assertIn("요청한 기간('어제 밤 12시')은 이 답에 쓰지 않았습니다", S.first(ask(q)), q)
        self.assertEqual(timeofday.NIGHT_SAID.get(), "")

    def test_no_pattern_goes_back_over_blanks(self):
        for q in ("어제 밤 12시" + " " * 1000 + "x", "12월 " * 300 + "밤", "CPU 탑5" + " " * 1000 + "x"):
            for read in (timeofday.night_twelve, shapes.topped_without_kind):
                began = time.process_time()
                read(q)
                self.assertLess(time.process_time() - began, 1.0, (read.__name__, q[:12]))


class TestVmsOfAHost(unittest.TestCase):
    def test_the_count_says_where_it_is_from(self):
        gone = dict(S.lab.res("v4", "ks-cam", "VirtualMachine"), resourceStatusStates=[{"resourceState": "NOT_EXISTING"}])
        lab = type("Gone", (Lab,), {"CHILDREN": {"h10": [S.VMS[1], S.VMS[3], gone]}})
        out = ask("esx10 VM 목록이랑 메모리 사용률", client=lab)
        self.assertEqual(S.column(out), ["0.jump", "bvx-mcp"])
        self.assertIn("가상 머신 2개", S.first(out))
        self.assertIn("관계 조회로 센 것이라(없어진 객체 1개 제외) vCenter 와 다를 수 있습니다", S.first(out))
        self.assertNotIn("없어진", S.first(ask("esx10 VM 목록이랑 메모리 사용률")))
        self.assertNotIn("관계 조회", S.first(ask("VM 메모리 사용률 목록")))


if __name__ == "__main__":
    unittest.main()
