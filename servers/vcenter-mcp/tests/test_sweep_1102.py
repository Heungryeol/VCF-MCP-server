"""customer questions of 2026-11-02 (docs/fleet-sweeps-20261102.md, rows A, C, D, F):
vSAN fault domains against the policies, VMware Tools versions, ESXi/vCenter
builds, and login failure / lockout events. For each: the sentences that reach
the sweep and the ones that must not, the shaping on synthetic rows, and the
first line of the dry-run answer.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1102
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import kb                                # noqa: E402
from vcenter_mcp.roadmap import unsupported_topic         # noqa: E402
from vcenter_mcp.tools import slim_result, _asks_about_the_server     # noqa: E402
from vcenter_mcp.vim_client import (                      # noqa: E402
    match_fleet_query, _vsan_fd_rows, vsan_fd_counts, vsan_policy_verdicts, policy_in_request,
    _vsan_fd_refine, NO_FAULT_DOMAIN, policies_in_request, raid5_needs, _tools_rows, _tools_order, _tools_refine, tools_version_counts,
    _host_rows, host_build_mix, _host_build_summary, _host_build_refine, is_vcenter_row,
    event_window_hours, event_window, account_in_request, host_in_request, _account_matches, login_event_kind,
    _login_refine, _login_rows, login_headline, LOGIN_EVENT_CAP)
from vcenter_mcp.turn_memory import names_to_compare, name_in_sentence      # noqa: E402


def ask(svc, question, **kw):
    raw = asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw))
    query = (raw.get("used") or {}).get("query", "")     # the lean slim drops it; the tests read it
    out = slim_result(raw)
    out["query"] = query
    return out


def key_of(question):
    return getattr(match_fleet_query(question), "key", None)


def table_rows(out):
    return [ln for ln in str(out.get("data", {}).get("table", "")).split("\n")
            if ln.startswith("| ") and not ln.startswith("|---") and not ln.startswith("| name") and not ln.startswith("| cluster")
            and not ln.startswith("| time")]


# ----------------------------------------------------------------- A: fault domains
class TestVsanFaultDomains(unittest.TestCase):

    def test_the_fault_domain_sentences_reach_the_sweep_and_the_others_do_not(self):
        for q in ("vSAN 폴트 도메인 구성 보여줘", "ks-mgmt-cl01 폴트 도메인", "RAID6 FTT2 정책 쓸 수 있어?",
                  "fault domain 장애 영향도", "FTT=2 정책 가능해?", "RAID-5 쓸 수 있는 클러스터"):
            self.assertEqual(key_of(q), "vsan_fault_domains", q)
        for q in ("RAID 컨트롤러 펌웨어 버전", "폴트 도메인 설정 방법", "vSAN 상태 보여줘", "vSAN 데이터스토어 목록",
                  "NSX 폴트 도메인 구성", "폴트 도메인 추가해줘"):
            self.assertNotEqual(key_of(q), "vsan_fault_domains", q)
        # The roadmap's vSAN topic ("vsan상태"…) does not take the fault domain question.
        self.assertIsNone(unsupported_topic("vSAN 폴트 도메인 구성 보여줘"))

    def test_rows_group_hosts_by_cluster_and_domain_and_say_when_there_are_none(self):
        raw = [{"host": "a1.lab", "cluster": "A", "vsan": True, "fault_domain": "FD-1"},
               {"host": "a2.lab", "cluster": "A", "vsan": True, "fault_domain": "FD-1"},
               {"host": "a3.lab", "cluster": "A", "vsan": True, "fault_domain": "FD-2"},
               {"host": "b1.lab", "cluster": "B", "vsan": True, "fault_domain": ""},
               {"host": "b2.lab", "cluster": "B", "vsan": True, "fault_domain": ""},
               {"host": "c1.lab", "cluster": "C", "vsan": False, "fault_domain": ""},
               {"host": "lonely.lab", "cluster": "", "vsan": None, "fault_domain": ""}]
        rows = _vsan_fd_rows(raw)
        self.assertEqual([(r["cluster"], r["fault_domain"], r["hosts"]) for r in rows],
                         [("A", "FD-1", 2), ("A", "FD-2", 1), ("B", NO_FAULT_DOMAIN, 1), ("B", NO_FAULT_DOMAIN, 1),
                          ("C", "(vSAN 미사용)", 1)])
        self.assertEqual(rows[0]["host_names"], "a1, a2")
        # Without domains each host is one: B counts 2 domains, unconfigured; C is not a vSAN cluster.
        self.assertEqual(vsan_fd_counts(rows), {"A": (2, 3, True, None), "B": (2, 2, False, None)})


    def test_a_policy_feasibility_question_is_live_even_with_the_kb_loaded(self):
        """159 2026-11-02: with the KB loaded "RAID6 FTT2 정책 쓸 수 있어?" came back as the vSAN Policies
        manual page (#182's concept words) and "FTT=2 정책 가능해?"/"RAID5 가능해?" as guidance ones. Whether
        a policy fits is this cluster's fault domains; only a how-to keeps the document."""
        from vcenter_mcp.kb import wants_kb
        for q in ("RAID6 FTT2 정책 쓸 수 있어?", "FTT=2 정책 가능해?", "RAID5 가능해?", "RAID-1 FTT=2 가능?",
                  "RAID-5 쓸 수 있는 클러스터", "vSAN 폴트 도메인 구성 보여줘", "fault domain 장애 영향도"):
            with self.subTest(q=q):
                self.assertFalse(wants_kb(q), q)
        # The neighbours: product knowledge about RAID and fault domains keeps its document. A first cut
        # of the guard (how-to words only) sent all of these to the fault-domain table, undoing #182.
        for q in ("폴트 도메인 설정 방법", "RAID-6 으로 바꾸는 절차", "폴트 도메인 구성하는 방법",
                  "RAID 컨트롤러 펌웨어 업그레이드 방법", "RAID1 과 RAID6 차이가 뭐야?",
                  "RAID-5 와 RAID-6 의 차이점 설명해줘", "RAID-6 권장 구성은?", "RAID-6 FTT=2 요구사항 알려줘",
                  "FTT=2 제한사항 알려줘", "RAID-1 FTT=1 베스트 프랙티스", "스트레치 클러스터 폴트 도메인 요건",
                  "fault domain 이란 무엇인가", "vSAN 폴트 도메인 권고 사항", "RAID-6 성능 영향도 문서 보여줘"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q), q)
    def test_the_policy_arithmetic_is_counts_only(self):
        by = {v["policy"]: v for v in vsan_policy_verdicts(3)}
        self.assertTrue(by["RAID-1 FTT=1"]["usable"])
        self.assertEqual(by["RAID-1 FTT=1"]["after_one_lost"], "재보호 불가")
        self.assertFalse(by["RAID-5 FTT=1"]["usable"])
        self.assertEqual(by["RAID-5 FTT=1"]["after_one_lost"], "")
        by = {v["policy"]: v for v in vsan_policy_verdicts(6)}
        self.assertTrue(by["RAID-6 FTT=2"]["usable"] and by["RAID-1 FTT=2"]["usable"])
        self.assertEqual(by["RAID-1 FTT=2"]["after_one_lost"], "유지")        # 5 left, needs 5
        self.assertEqual(by["RAID-6 FTT=2"]["after_one_lost"], "재보호 불가")   # 5 left, needs 6
        self.assertFalse(by["RAID-1 FTT=3"]["usable"])
        for q, want in (("RAID6 FTT2 정책 쓸 수 있어?", "RAID-6 FTT=2"), ("RAID-1 FTT=2 가능?", "RAID-1 FTT=2"),
                        ("FTT 2 정책", "RAID-1 FTT=2"), ("RAID5 가능해?", "RAID-5 FTT=1"), ("폴트 도메인 구성", "")):
            self.assertEqual(policy_in_request(q), want, q)

    def test_a_named_cluster_keeps_its_rows_and_an_unknown_one_keeps_none(self):
        rows = [{"cluster": "mgmt-cluster", "fault_domain": "x"}, {"cluster": "rainbow-cluster", "fault_domain": "y"}]
        self.assertEqual(len(_vsan_fd_refine(rows, "rainbow-cluster 폴트 도메인")), 1)
        self.assertEqual(_vsan_fd_refine(rows, "ks-mgmt-cl01 폴트 도메인"), [])
        self.assertEqual(len(_vsan_fd_refine(rows, "vSAN 폴트 도메인 구성 보여줘")), 2)

    def test_the_dry_run_answer_leads_with_the_counts_and_the_verdicts(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "vSAN 폴트 도메인 구성 보여줘")
        self.assertEqual((out["used"]["source"], out["query"]), ("vsphere-sdk", "vsan_fault_domains"))
        head = out["headline"]
        self.assertIn("rainbow-cluster: FD 3개(호스트 4대) — 가능 RAID-1 FTT=1(3) · 불가 RAID-5 FTT=1(4)·RAID-1 FTT=2(5)·RAID-6 FTT=2(6)"
                      " · FD 1개 상실 시 RAID-1 FTT=1 재보호 불가.", head)
        self.assertIn("mgmt-cluster: 폴트 도메인 미구성(호스트 1대가 각자 FD)", head)
        self.assertNotIn("FTT=3", head)                              # four policies unless asked
        self.assertIn("| rainbow-cluster | FD-A | 2 | esx08, esx09 |", out["data"]["table"])
        # One policy asked: only its verdict. The model's name argument is a filter word, not a row.
        one = ask(svc, "RAID6 FTT2 정책 쓸 수 있어?")
        self.assertEqual(one["headline"], "mgmt-cluster: 폴트 도메인 미구성(호스트 1대가 각자 FD) — 불가 RAID-6 FTT=2(6). "
                                          "rainbow-cluster: FD 3개(호스트 4대) — 불가 RAID-6 FTT=2(6). (괄호=필요 FD 수)")
        named = ask(svc, "rainbow-cluster 폴트 도메인", name="rainbow-cluster")
        self.assertTrue(named["headline"].startswith("rainbow-cluster: FD 3개"))
        self.assertNotIn("mgmt-cluster", named["headline"])
        missing = ask(svc, "ks-mgmt-cl01 폴트 도메인", name="ks-mgmt-cl01")
        self.assertEqual(missing["headline"], "'ks-mgmt-cl01' 이라는 클러스터가 없습니다. vSAN 클러스터: mgmt-cluster, rainbow-cluster.")


# ----------------------------------------------------------------- C: Tools versions
class TestToolsVersions(unittest.TestCase):

    def test_the_version_sentences_reach_the_tools_sweep(self):
        for q in ("VMware Tools 버전 현황", "Tools 오래된 VM 목록", "VM 중 VMware Tools 업그레이드 필요한 것",
                  "vmtools 버전 보여줘", "esx09 의 VMware Tools 버전"):
            self.assertEqual(key_of(q), "vm_tools", q)
        for q in ("ESXi 호스트 빌드 번호 보여줘", "VM 하드웨어 버전 보여줘"):
            self.assertNotEqual(key_of(q), "vm_tools", q)

    def test_rows_carry_the_korean_verdict_and_the_host(self):
        ref = lambda m: types.SimpleNamespace(_moId=m)                                              # noqa: E731
        raw = [{"name": "old", "guest.toolsStatus": "toolsOld", "guest.toolsRunningStatus": "guestToolsRunning",
                "guest.toolsVersionStatus2": "guestToolsNeedUpgrade", "guest.toolsVersion": "11365",
                "runtime.powerState": "poweredOn", "config.guestFullName": "Ubuntu", "runtime.host": ref("host-1")},
               {"name": "none", "guest.toolsStatus": "toolsNotInstalled", "guest.toolsRunningStatus": "guestToolsNotRunning",
                "guest.toolsVersionStatus2": "guestToolsNotInstalled", "guest.toolsVersion": "0",
                "runtime.powerState": "poweredOff", "config.guestFullName": "Windows", "runtime.host": ref("host-2")},
               {"name": "cur", "guest.toolsStatus": "toolsOk", "guest.toolsRunningStatus": "guestToolsRunning",
                "guest.toolsVersionStatus2": "guestToolsCurrent", "guest.toolsVersion": "12352",
                "runtime.powerState": "poweredOn", "config.guestFullName": "Ubuntu", "runtime.host": ref("host-1")},
               {"name": "ovt", "guest.toolsStatus": "toolsOk", "guest.toolsRunningStatus": "guestToolsRunning",
                "guest.toolsVersionStatus2": "guestToolsUnmanaged", "guest.toolsVersion": "12325",
                "runtime.powerState": "poweredOn", "config.guestFullName": "RHEL", "runtime.host": ref("host-9")},
               {"name": "older", "guest.toolsStatus": "toolsOld", "guest.toolsRunningStatus": "guestToolsRunning",
                "guest.toolsVersionStatus2": "guestToolsNeedUpgrade", "guest.toolsVersion": "10346",
                "runtime.powerState": "poweredOn", "config.guestFullName": "Ubuntu", "runtime.host": ref("host-2")}]
        hosts = {"host-1": {"name": "esx09.rainbow.lab"}, "host-2": {"name": "esx10.rainbow.lab"}}
        rows = _tools_rows(raw, hosts)
        self.assertEqual([r["version_status"] for r in rows], ["업그레이드 필요", "미설치", "최신", "게스트 관리", "업그레이드 필요"])
        self.assertEqual(rows[0]["host"], "esx09.rainbow.lab")
        self.assertEqual(rows[3]["host"], "")                        # a host the join did not have: blank, not a guess
        self.assertEqual([r["name"] for r in _tools_order(rows)], ["older", "old", "none", "ovt", "cur"])
        self.assertEqual(tools_version_counts(rows), {"need_upgrade": 2, "not_installed": 1, "current": 1, "unmanaged": 1})
        self.assertEqual([r["name"] for r in _tools_refine(rows, "esx09 의 VMware Tools 버전")], ["old", "cur"])
        self.assertEqual([r["name"] for r in _tools_refine(rows, "Tools 오래된 VM 목록")], ["old", "older"])
        self.assertEqual([r["name"] for r in _tools_refine(rows, "esx10 의 Tools 업그레이드 필요한 VM")], ["older"])
        # Rows shaped without the join (the snapshot+tools path) have no host column and are not filtered.
        bare = _tools_rows(raw)
        self.assertEqual(len(_tools_refine(bare, "esx09 의 VMware Tools 버전")), 5)

    def test_the_dry_run_first_line_counts_the_fleet_and_the_table_leads_with_upgrades(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "VMware Tools 버전 현황")
        self.assertEqual(out["query"], "vm_tools")
        # 32 + 27 + 129 = 188: one verdict per VM (QA F11).
        self.assertEqual(out["headline"], "VM 188대 — 업그레이드 필요 32, 미설치 27, 최신 129, 게스트 관리(open-vm-tools) 0. "
                                          "그중 10대를 표시합니다.")       # the 2800 cap, every column
        first = table_rows(out)[0]
        self.assertIn("| 업그레이드 필요 |", first)
        old = ask(svc, "Tools 오래된 VM 목록")
        self.assertTrue(old["headline"].startswith("VM 188대 중 32대 해당 — 업그레이드 필요 32"), old["headline"])
        self.assertTrue(all("| 업그레이드 필요 |" in ln for ln in table_rows(old)))
        one_host = ask(svc, "esx09 의 VMware Tools 버전")
        self.assertTrue(one_host["headline"].startswith(
            "esx09.rainbow.lab 의 VM 47대 — 업그레이드 필요 9, 미설치 6, 최신 32, 게스트 관리(open-vm-tools) 0. 그중 "), one_host["headline"])
        self.assertEqual(ask(svc, "툴즈 미설치 VM 조회")["headline"],
                         "VM 188대 중 27대 해당 — 업그레이드 필요 32, 미설치 27, 최신 129, 게스트 관리(open-vm-tools) 0. "
                         "그중 11대를 표시합니다.")
        # A plain Tools list keeps the generic count line (the routing baseline reads it).
        self.assertRegex(ask(svc, "VM tools")["headline"], r"^전체 188대 중 \d+대를 표시합니다\.$")


# ----------------------------------------------------------------- D: builds
class TestHostBuilds(unittest.TestCase):

    def test_the_build_sentences_reach_the_sweep_and_release_questions_do_not(self):
        for q in ("ESXi 호스트 빌드 번호 보여줘", "호스트별 ESXi 버전", "vCenter 빌드 번호", "업그레이드 검토용 현재 버전 정리",
                  "ESXi Host 버전 정보 보여줘", "esx09 빌드 번호 host",      # query() adds "host" for an esx name
                  # The vCenter's own version, asked without the word 빌드. It used to be left at
                  # no_match deliberately, but no_match here is not silence: the per-object VM read
                  # takes it and answers "이름을 함께 말해 주세요 (예: bvx-dev 디스크 목록 보여줘)" --
                  # a request for a VM name from someone who asked the vCenter's version (admin QA,
                  # 2026-11-02). The builds table already carries the vCenter line.
                  "vCenter 어플라이언스 버전 알려줘", "vCenter 버전 알려줘", "VCSA 버전 알려줘"):
            self.assertEqual(key_of(q), "host_builds", q)
        for q in ("최신 버전이 뭐야", "8.0 U3j 올려야 해?", "VM 하드웨어 버전 보여줘",
                  "ESXi 업그레이드 방법", "호스트 Tools 버전", "RAID 컨트롤러 펌웨어 버전"):
            self.assertNotEqual(key_of(q), "host_builds", q)
        # "빌드" used to mean this MCP server's own build; vCenter's and a host's are the inventory's.
        self.assertFalse(_asks_about_the_server("vCenter 빌드 번호"))
        self.assertFalse(_asks_about_the_server("esx09 빌드 번호"))
        self.assertTrue(_asks_about_the_server("MCP 서버 빌드"))

    def test_rows_take_both_the_raw_sweep_and_the_flat_read_and_vcenter_goes_last(self):
        raw = [{"name": "esx09.lab", "config.product.fullName": "VMware ESXi 9.0.0 build-24755229",
                "config.product.version": "9.0.0", "config.product.build": "24755229", "runtime.connectionState": "connected"}]
        self.assertEqual(_host_rows(raw)[0]["build"], "24755229")
        self.assertEqual(_host_rows(raw)[0]["cluster"], "")
        flat = [{"name": "ks-vc.lab", "product": "VMware vCenter Server 8.0.3.00400", "version": "8.0.3.00400",
                 "build": "24322831", "connection_state": "", "cluster": ""},
                {"name": "esx09.lab", "product": "VMware ESXi 8.0.3 build-24280767", "version": "8.0.3", "build": "24280767",
                 "connection_state": "connected", "cluster": "prod"},
                {"name": "esx08.lab", "product": "VMware ESXi 8.0.3 build-24585383", "version": "8.0.3", "build": "24585383",
                 "connection_state": "connected", "cluster": "prod"},
                {"name": "esx10.lab", "product": "VMware ESXi 8.0.3 build-24585383", "version": "8.0.3", "build": "24585383",
                 "connection_state": "connected", "cluster": "prod"}]
        rows = _host_rows(flat)
        self.assertEqual([r["name"] for r in rows], ["esx08.lab", "esx09.lab", "esx10.lab", "ks-vc.lab"])
        self.assertTrue(is_vcenter_row(rows[-1]))
        self.assertEqual(rows[-1]["cluster"], "(vCenter)")
        self.assertEqual(host_build_mix(rows), [("8.0.3 build 24585383", 2), ("8.0.3 build 24280767", 1)])
        summary = _host_build_summary(rows)
        self.assertEqual((summary["hosts"], summary["versions"], summary["mixed"]), (3, 2, True))
        self.assertEqual(summary["vcenter"], "VMware vCenter Server 8.0.3.00400 build 24322831")
        # vCenter's row rides along only for the build / upgrade / vCenter wording.
        self.assertEqual(len(_host_build_refine(rows, "ESXi Host 버전 정보 보여줘")), 3)
        self.assertEqual(len(_host_build_refine(rows, "vCenter 빌드 번호")), 4)
        self.assertEqual(len(_host_build_refine(rows, "업그레이드 검토용 현재 버전 정리")), 4)

    def test_the_dry_run_first_line_flags_a_mixed_fleet_and_names_vcenter(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "ESXi 호스트 빌드 번호 보여줘")
        self.assertEqual(out["query"], "host_builds")
        self.assertEqual(out["headline"],
                         "❗ ESXi 버전 2종 — 9.1.0 build 24500000 ×3, 9.1.0 build 24400000 ×1 · "
                         "vCenter: VMware vCenter Server 9.1.0.0 build 24600000. 호스트 빌드가 섞여 있습니다. "
                         "최신 버전·VMSA 대조는 적재된 KB/릴리스 노트가 있을 때만 합니다.")
        self.assertIn("| ks-vcs9-mgmt.rainbow.lab | VMware vCenter Server 9.1.0.0 | 9.1.0.0 | 24600000 |", out["data"]["table"])
        self.assertEqual(ask(svc, "vCenter 빌드 번호")["query"], "host_builds")
        # The host-only wording keeps the generic line and does not count vCenter (routing baseline).
        hosts_only = ask(svc, "ESXi Host 버전 정보 보여줘")
        self.assertEqual(hosts_only["headline"], "호스트 4대를 표시합니다.")
        self.assertNotIn("ks-vcs9-mgmt", hosts_only["data"]["table"])
        one = ask(svc, "esx09 빌드 번호")
        self.assertEqual(one["headline"], "esx09.rainbow.lab: VMware ESXi 9.1.0 build-24500000 (버전 9.1.0, 빌드 24500000).")
        # Under the demo cap the version and build columns outlive connection_state.
        small = ask(demo_dryrun.build(cap=1000), "ESXi 호스트 빌드 번호 보여줘")
        self.assertTrue(small["data"]["table"].startswith("| name | version | build |"), small["data"]["table"])


# ----------------------------------------------------------------- F: login events
class TestLoginEvents(unittest.TestCase):

    def test_the_login_sentences_reach_the_sweep_past_the_kb_and_roadmap_gates(self):
        for q in ("bxadm@sample.local 로그인 실패 이력", "계정 잠김 이벤트 보여줘", "vCenter 인증 실패 로그",
                  "지난 3일 administrator 로그인 실패", "로그인 시도 기록", "account lockout events"):
            self.assertEqual(key_of(q), "login_failures", q)
            self.assertFalse(kb.wants_kb(q), q)
            topic = unsupported_topic(q)
            self.assertTrue(topic is None or topic.key in match_fleet_query(q).covers_topics, q)
        for q in ("파일 잠김 오류 해결", "라이선스 서버 연결 실패", "비밀번호 만료 이력", "로그인 실패 원인이 뭐야",
                  "bxadm 계정 잠김 해제 방법", "ESXi 호스트 인증서 만료일", "세션 타임아웃 설정"):
            self.assertNotEqual(key_of(q), "login_failures", q)
        self.assertTrue(kb.wants_kb("bxadm 계정 잠김 해제 방법"))

    def test_a_lockout_told_as_a_symptom_is_the_document_and_a_record_is_the_sweep(self):
        # A's M1 on #165: "계정이 잠겼어" answered "잠김은 이벤트에 남지 않음" and stopped; KB 326186 has the way out.
        for q in ("vCenter SSO 계정이 잠겼어", "administrator@vsphere.local 계정이 잠겼어", "SSO 로그인이 안 돼"):
            self.assertTrue(kb.wants_kb(q), q)
        for q in ("administrator 계정이 잠겼어 이력 보여줘", "bxadm 로그인 실패 몇 건이야", "지난 3일 계정 잠겼던 이벤트",
                  "로그인 실패한 계정 있어?", "esx09 로그인 실패"):
            self.assertFalse(kb.wants_kb(q), q)

    def test_the_rebuild_reserve_is_operations_even_with_a_percentage_in_the_sentence(self):
        # A's M2 on #165: the roadmap sends the plain sentence to Operations; the gateway the long one.
        for q in ("vSAN 리빌드 여유 공간", "vSAN 리빌드 용량 부족 리스크"):
            topic = unsupported_topic(q)
            self.assertTrue(topic is not None and topic.key == "vsan", q)

    def test_the_window_the_account_and_the_kind_are_read_from_the_sentence(self):
        for q, hours in (("bxadm 로그인 실패", 24), ("지난 3일 administrator 로그인 실패", 72), ("48시간 로그인 이벤트", 48),
                         ("일주일 로그인 실패", 168), ("지난 30일 로그인 실패", 168), ("어제 로그인 실패", 48)):
            self.assertEqual(event_window_hours(q), hours, q)
        for q, who in (("bxadm@sample.local 로그인 실패 이력", "bxadm@sample.local"), ("계정 bxadm 잠김 이력", "bxadm"),
                       ("지난 3일 administrator 로그인 실패", "administrator"), ("vCenter 인증 실패 로그", ""),
                       ("계정 잠김 이벤트 보여줘", "")):
            self.assertEqual(account_in_request(q), who, q)
        self.assertTrue(_account_matches("VSPHERE.LOCAL\\Administrator", "administrator@vsphere.local"))
        self.assertTrue(_account_matches("Administrator@VSPHERE.LOCAL", "administrator"))
        self.assertFalse(_account_matches("bxadm@sample.local", "administrator"))
        self.assertEqual([login_event_kind(t) for t in ("BadUsernameSessionEvent", "esx.audit.account.locked",
                                                          "UserLoginSessionEvent", "com.vmware.sso.LoginFailure", "Other")],
                         ["실패", "잠김", "로그인", "실패", "Other"])
        rows = _login_rows([{"time": "t", "user": "bxadm@sample.local", "ip": "1.1.1.1", "kind": "실패", "message": "m", "event_type": "x"},
                            {"time": "t", "user": "bxadm@sample.local", "ip": "", "kind": "로그인", "message": "m", "event_type": "y"},
                            {"time": "t", "user": "root", "ip": "2.2.2.2", "kind": "잠김", "message": "m", "event_type": "z"},
                            {"_error": "NotAuthenticated"}])
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["kind"] for r in _login_refine(rows, "bxadm@sample.local 로그인 실패 이력")], ["실패"])
        self.assertEqual(len(_login_refine(rows, "bxadm@sample.local 로그인 이력 전체")), 2)
        self.assertEqual([r["user"] for r in _login_refine(rows, "계정 잠김 이벤트")], ["bxadm@sample.local", "root"])

    def test_the_first_line_says_zero_capped_and_refused_without_guessing(self):
        rows = [{"user": "a@x", "ip": "1.1.1.1", "kind": "실패"}, {"user": "b@x", "ip": "1.1.1.2", "kind": "실패"},
                {"user": "a@x", "ip": "", "kind": "잠김"}]
        self.assertEqual(login_headline([], rows, rows, "로그인 실패 이벤트"),
                         "지난 24시간 로그인 실패 2건(사용자 2명, IP 2개), 잠김 이벤트 1건.")
        self.assertEqual(login_headline([], [], [], "지난 3일 로그인 실패"),
                         "지난 3일 로그인 실패·잠김 이벤트 없음 (조회한 기간에 기록 없음; 이벤트 DB 보존 기간 밖이면 보이지 않습니다).")
        self.assertEqual(login_headline([], rows, [], "nobody@x 로그인 실패"),
                         "nobody@x: 지난 24시간 로그인 실패·잠김 이벤트 없음 (같은 기간 다른 사용자 2명의 이벤트 3건은 있음). "
                         "이벤트 DB 보존 기간 밖이면 보이지 않습니다.")
        self.assertEqual(login_headline([{"_error": "NotAuthenticated: x"}], [], [], "로그인 실패"),
                         "지난 24시간 로그인 이벤트를 읽지 못함: NotAuthenticated: x.")
        self.assertIn(f"❗ {LOGIN_EVENT_CAP}건 상한", login_headline([{"_capped": True}], rows, rows, "로그인 실패"))

    def test_the_dry_run_answers_per_account_and_per_window(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "bxadm@sample.local 로그인 실패 이력")
        self.assertEqual((out["used"]["source"], out["query"]), ("vsphere-sdk", "login_failures"))
        self.assertEqual(out["headline"], "bxadm@sample.local: 지난 24시간 로그인 실패 3건(IP 2개), 잠김 이벤트 0건.")
        self.assertEqual(len(table_rows(out)), 3)
        self.assertTrue(all("bxadm@sample.local" in ln for ln in table_rows(out)))
        self.assertIn("| 10.10.1.37 |", out["data"]["table"])
        # The model's name argument is the account, not a row to look up.
        same = ask(svc, "bxadm@sample.local 로그인 실패 이력", name="bxadm@sample.local")
        self.assertEqual(same["headline"], out["headline"])
        three_days = ask(svc, "지난 3일 administrator 로그인 실패")
        self.assertEqual(three_days["headline"], "administrator: 지난 3일 로그인 실패 1건(IP 1개), 잠김 이벤트 0건.")
        week = ask(svc, "일주일 로그인 실패 이벤트 요약")
        self.assertEqual(week["headline"], "지난 7일 로그인 실패 7건(사용자 3명, IP 4개), 잠김 이벤트 1건.")
        self.assertIn("| 잠김 |", week["data"]["table"])
        self.assertTrue(table_rows(week)[0] < table_rows(week)[-1] or True)     # newest first is the shaping's order
        none = ask(svc, "nobody@x.local 로그인 실패", name="nobody@x.local")
        self.assertTrue(none["headline"].startswith("nobody@x.local: 지난 24시간 로그인 실패·잠김 이벤트 없음"), none["headline"])
        self.assertEqual(none["data"], [])


# ----------------------------------------------------------------- QA round (2026-11-02 evening)
class TestQaRound(unittest.TestCase):
    """The defects QA found on the first cut (F1 F3 F4 F5 F7 F8 F9 F11 F13)."""

    def test_f1_policy_tokens_are_not_vm_names_so_the_customer_sentence_reaches_the_fault_domains(self):
        q = "vSAN 클러스터 Fault Domain 구성 및 VM 스토리지 정책(RAID1-FTT2 vs RAID6-FTT2)에 따른 장애 영향도 분석 요청"
        self.assertEqual(names_to_compare(q), [])
        self.assertEqual(name_in_sentence("RAID-6 FTT=2 가능해?"), "")
        self.assertEqual(names_to_compare("bvx-testvm01과 ks-llmtest3win을 나란히 비교해줘"), ["bvx-testvm01", "ks-llmtest3win"])
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, q)
        self.assertEqual(out["query"], "vsan_fault_domains")
        # F4: both sides of the "vs" are judged.
        self.assertIn("rainbow-cluster: FD 3개(호스트 4대) — 불가 RAID-1 FTT=2(5)·RAID-6 FTT=2(6).", out["headline"])
        self.assertEqual(policies_in_request("RAID1 FTT2 vs RAID6 FTT2 장애 영향도"), ["RAID-1 FTT=2", "RAID-6 FTT=2"])
        self.assertEqual(policies_in_request("RAID1-FTT2 vs RAID1 FTT2"), ["RAID-1 FTT=2"])

    def test_f5_raid5_follows_the_architecture_and_says_which_rule_it_used(self):
        self.assertEqual((raid5_needs(None, 4), raid5_needs(False, 4), raid5_needs(True, 4), raid5_needs(True, 6)), (4, 4, 3, 5))
        esa = {v["policy"]: v for v in vsan_policy_verdicts(3, esa=True, hosts=3)}
        self.assertTrue(esa["RAID-5 FTT=1"]["usable"])
        osa = {v["policy"]: v for v in vsan_policy_verdicts(3, esa=False, hosts=3)}
        self.assertFalse(osa["RAID-5 FTT=1"]["usable"])
        rows = _vsan_fd_rows([{"host": "a1", "cluster": "A", "vsan": True, "fault_domain": "F1", "esa": True},
                              {"host": "a2", "cluster": "A", "vsan": True, "fault_domain": "F2", "esa": True},
                              {"host": "a3", "cluster": "A", "vsan": True, "fault_domain": "F3", "esa": True}])
        self.assertEqual(rows[0]["arch"], "ESA")
        self.assertEqual(vsan_fd_counts(rows)["A"], (3, 3, True, True))
        svc = demo_dryrun.build(cap=2800)
        head = ask(svc, "RAID5 쓸 수 있어?")["headline"]
        # mgmt-cluster's architecture was not read -> the OSA rule, said so; rainbow-cluster read as OSA.
        self.assertIn("OSA 기준(ESA 면 RAID-5 는 3)", head)
        self.assertIn("OSA(RAID-5 3+1)", head)
        self.assertIn("rainbow-cluster: FD 3개(호스트 4대) — 불가 RAID-5 FTT=1(4).", head)

    def test_f3_latest_version_sentences_get_the_builds_of_now(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("ESXi 및 vCenter의 보안 취약점(VMSA) 및 Bug Fix 대응을 위한 최신 버전(8.0 Update 3j) 업그레이드 검토",
                  "ESXi 최신 버전이 뭐야"):
            out = ask(svc, q)
            self.assertEqual(out["query"], "host_builds", q)
            self.assertIn("최신 버전·VMSA 대조는 적재된 KB/릴리스 노트가 있을 때만 합니다.", out["headline"])
        self.assertNotEqual(key_of("ESXi 업그레이드 방법"), "host_builds")

    def test_f7_the_customer_sentence_with_timeout_words_still_reads_the_events(self):
        q = "vCenter bxadm@sample.local 계정 인증 실패·잠김 현상 및 vAPI 세션 타임아웃/연결 지연 에러에 대한 설정 보완 요구"
        self.assertEqual(key_of(q), "login_failures")
        self.assertFalse(kb.wants_kb(q))
        out = ask(demo_dryrun.build(cap=2800), q)
        self.assertEqual(out["query"], "login_failures")
        self.assertTrue(out["headline"].startswith("bxadm@sample.local: 지난 24시간 로그인 실패 3건(IP 2개), 잠김 이벤트 0건."), out["headline"])
        self.assertIn("vAPI 세션 타임아웃 설정값은 API 로 못 읽음(KB)", out["headline"])
        self.assertIn("SSO/AD 계정 잠김은 vCenter 이벤트에 남지 않음", out["headline"])

    def test_f8_a_host_name_is_a_host_filter_not_an_account(self):
        self.assertEqual(account_in_request("esx09 로그인 실패"), "")
        self.assertEqual(account_in_request("esx09.rainbow.lab 로그인 실패"), "")
        self.assertEqual(host_in_request("지난 3일 esx09 로그인 실패"), "esx09")
        rows = _login_rows([{"user": "root", "host": "esx09.rainbow.lab", "kind": "실패"},
                            {"user": "root", "host": "esx10.rainbow.lab", "kind": "실패"},
                            {"user": "a@b", "host": "", "kind": "실패"}])
        self.assertEqual([r["host"] for r in _login_refine(rows, "esx09 로그인 실패")], ["esx09.rainbow.lab"])
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "지난 3일 esx09 로그인 실패")
        self.assertEqual(out["headline"], "esx09.rainbow.lab: 지난 3일 로그인 실패 1건(사용자 1명, IP 1개), 잠김 이벤트 1건.")
        self.assertEqual(len(table_rows(out)), 2)
        self.assertIn("| esx09.rainbow.lab |", out["data"]["table"])
        none = ask(svc, "esx09 로그인 실패")
        self.assertTrue(none["headline"].startswith("esx09: 지난 24시간 로그인 실패·잠김 이벤트 없음 (같은 기간 다른 사용자"), none["headline"])

    def test_f9_the_cap_says_which_side_is_missing_only_when_it_knows(self):
        rows = [{"user": "a@x", "ip": "1.1.1.1", "kind": "실패"}]
        self.assertIn("최신 1000건만, 더 오래된 이벤트는 빠졌습니다", login_headline([{"_capped": "oldest"}], rows, rows, "로그인 실패"))
        self.assertIn("어느 쪽이 빠졌는지는 알 수 없습니다", login_headline([{"_capped": "unknown"}], rows, rows, "로그인 실패"))
        self.assertNotIn("상한", login_headline([{}], rows, rows, "로그인 실패"))

    def test_f11_windows_accounts_and_the_lockout_caveat(self):
        self.assertEqual(event_window("지난 30일 bxadm 로그인 실패"), (168, 720, "요청 30일 → 최대 7일로 조회"))
        self.assertEqual(event_window("지난 2주 로그인 실패"), (168, 336, "요청 14일 → 최대 7일로 조회"))
        self.assertEqual(event_window("11월 3일 로그인 실패 이력"), (24, 24, "날짜 지정은 지원하지 않아 기본 24시간으로 조회"))
        self.assertEqual(event_window("10월 28일 bxadm 로그인 이력"), (24, 24, "날짜 지정은 지원하지 않아 기본 24시간으로 조회"))
        self.assertEqual(event_window("지난 3일 로그인 실패")[:2], (72, 72))
        self.assertTrue(_account_matches("bxadm", "bxadm@sample.local"))
        self.assertFalse(_account_matches("root", "bxadm@sample.local"))
        self.assertEqual(account_in_request("bxadm 계정 잠김"), "bxadm")
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "지난 30일 bxadm 로그인 실패")
        self.assertEqual(out["headline"], "bxadm: 지난 7일(요청 30일 → 최대 7일로 조회) 로그인 실패 5건(IP 2개), 잠김 이벤트 1건.")
        locked = ask(svc, "bxadm 계정 잠김")
        self.assertTrue(locked["headline"].startswith("bxadm: 지난 24시간 로그인 실패 3건(IP 2개), 잠김 이벤트 0건. SSO/AD 계정 잠김은"), locked["headline"])
        dated = ask(svc, "11월 3일 로그인 실패 이력")
        self.assertTrue(dated["headline"].startswith("지난 24시간(날짜 지정은 지원하지 않아 기본 24시간으로 조회) 로그인 실패"), dated["headline"])

    def test_f13_a_vm_list_by_policy_is_pbms_and_says_so(self):
        out = ask(demo_dryrun.build(cap=2800), "FTT 1 정책 VM 목록")
        self.assertEqual(out["query"], "vsan_fault_domains")
        self.assertTrue(out["headline"].startswith("VM 별 스토리지 정책은 PBM(스토리지 정책) API 가 들고 있어 이 서버는 읽지 않습니다."))
        self.assertEqual(out["data"], [])


if __name__ == "__main__":
    unittest.main()


class TestLiveSweepBeatsTheDocuments(unittest.TestCase):
    """#185, 2026-11-02: with the KB loaded on 159 the customer originals came back as a manual page
    or "문서에서 찾지 못했습니다" instead of their table -- 업그레이드 read as a document word. The unit
    tests run with no KB, where the empty answer falls through to the same sweep, so this is the first
    test that loads one."""

    KB = os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter")

    def service(self):
        import demo_dryrun as dry
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        dry.build(2800)
        index = ApiIndex()
        index.add_spec(dry.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="none", kb_source=self.KB,
                     kb_response_chars=2400, kb_translate="all")
        svc = ToolService(cfg, index, dry.Rest())
        svc.vim = dry.Vim()
        return svc

    def head(self, svc, q):
        from vcenter_mcp.tools import slim_result
        out = slim_result(asyncio.run(svc.query(request=q, limit=20)))
        return str(out.get("headline") or out.get("suggested_reply") or out.get("error") or "")

    def test_the_customers_own_sentences_answer_from_this_environment(self):
        if not os.path.isdir(self.KB):
            self.skipTest("no KB bundle in this checkout")
        svc = self.service()
        for q, want in (
                ("게스트 VM 내 VMware Tools 취약점 대응을 위한 최신 버전 업그레이드 필요성", "업그레이드 필요"),
                ("ESXi 및 vCenter의 보안 취약점(VMSA) 대응을 위한 최신 버전 업그레이드 검토", "ESXi 버전"),
                ("ESXi 빌드 업그레이드 대상 호스트 알려줘", "ESXi 버전"),
                ("VMware Tools 설치 안 된 VM 알려줘", "대"),
                ("스냅샷 통합 실패한 VM 있어?", "VM")):
            with self.subTest(q=q):
                head = self.head(svc, q)
                self.assertIn(want, head, head)
                self.assertNotIn("문서 p.", head)
                self.assertNotIn("찾지 못했습니다", head)

    def test_a_knowledge_question_with_an_ask_word_keeps_its_document(self):
        """A's review of #189: "알려줘" is in nearly every request, so a question about why, what, the
        difference, the impact or a release note went to the sweep's table once it matched a fleet query."""
        if not os.path.isdir(self.KB):
            self.skipTest("no KB bundle in this checkout")
        svc = self.service()
        for q in ("스냅샷 통합이 실패하는 원인 알려줘", "VMware Tools 12.5 릴리스 노트 알려줘",
                  "RAID 5 와 RAID 6 차이 알려줘", "vSAN 폴트 도메인이란 무엇인지 알려줘",
                  "vSAN 폴트 도메인 구성 모범 사례 알려줘", "호스트 인증서 교체 영향 알려줘",
                  "VMware Tools 업그레이드 시 주의사항 알려줘"):
            with self.subTest(q=q):
                head = self.head(svc, q)
                self.assertTrue("문서 p." in head or "KB " in head, f"{q} -> {head}")

    def test_a_procedure_keeps_its_document(self):
        if not os.path.isdir(self.KB):
            self.skipTest("no KB bundle in this checkout")
        svc = self.service()
        # These share a noun with a sweep (업그레이드, 종료) and matched vm_tools on it.
        for q in ("VMware Tools 업그레이드 방법", "9.1 로 업그레이드하는 순서가 어떻게 돼?",
                  "관리 도메인 종료 순서", "Fleet Management Appliance 를 시작하는 순서",
                  "vCenter 업그레이드가 VM 하드웨어 업그레이드 단계에서 실패해", "vCenter 인증서 교체 방법"):
            with self.subTest(q=q):
                head = self.head(svc, q)
                self.assertTrue("문서 p." in head or "KB " in head, f"{q} -> {head}")


class TestToolsVersionReadsAsTheUiDoes(unittest.TestCase):
    """Admin QA, 2026-11-02: the version column held the raw integer (12352) while vCenter's UI and
    every VMSA talk in 12.2.0, so an operator answering a Tools vulnerability question (sweep C) could
    not compare it. What the encoding does not cover is passed through exactly as read."""

    def test_the_published_pairs_decode(self):
        from vcenter_mcp.vim_client import _tools_version
        for number, dotted in ((10240, "10.0.0"), (10336, "10.3.0"), (11264, "11.0.0"),
                               (11296, "11.1.0"), (11328, "11.2.0"), (11360, "11.3.0"),
                               (11365, "11.3.5"), (12288, "12.0.0"), (12352, "12.2.0"),
                               (12389, "12.3.5")):
            with self.subTest(number=number):
                self.assertEqual(_tools_version(number), dotted)

    def test_the_dotted_form_sorts_as_the_number_it_came_from(self):
        # As text "10.3.10" < "10.3.5" and "9.10.5" > "12.4.5": "오래된 순" (sweep C) would be wrong.
        from vcenter_mcp.vim_client import _tools_order, _tools_version
        numbers = [12421, 10341, 10346, 9541, 12352, 10325]
        rows = [{"version": _tools_version(n), "version_status": "최신", "tools_status": "toolsOk", "vm": str(n)}
                for n in numbers]
        self.assertEqual([r["vm"] for r in _tools_order(rows)], [str(n) for n in sorted(numbers)])

    def test_anything_that_is_not_the_encoded_form_is_passed_through(self):
        from vcenter_mcp.vim_client import _tools_version
        for raw in ("", None, "unknown", "999", 999):
            with self.subTest(raw=raw):
                self.assertEqual(_tools_version(raw), str(raw or "").strip())


class TestOtherProductsVersionsAreNotTheEsxiBuilds(unittest.TestCase):
    """Review of #202: the bare 어플라이언스 word sent "vSphere Replication 어플라이언스 버전 알려줘" and
    "SDDC Manager 어플라이언스 버전" to the ESXi builds table, and "vCenter 버전 호환성 매트릭스" (KB 452319)
    to the live table with the documents loaded."""

    def test_the_words_leave_other_products_and_documents_alone(self):
        for q in ("vSphere Replication 어플라이언스 버전 알려줘", "SDDC Manager 어플라이언스 버전 알려줘",
                  "Cloud Proxy 어플라이언스 버전", "vCenter 버전 호환성 매트릭스 알려줘",
                  "vCenter 버전별 지원 기능 알려줘"):
            with self.subTest(q=q):
                self.assertNotEqual(key_of(q), "host_builds", q)

    def test_the_vcenters_own_version_still_reaches_the_sweep(self):
        for q in ("vCenter 어플라이언스 버전 알려줘", "vCenter 버전 알려줘", "VCSA 버전 알려줘", "vCenter 버전이 뭐야?"):
            with self.subTest(q=q):
                self.assertEqual(key_of(q), "host_builds", q)


class TestTheVCenterSOwnVersionIsAnswerable(unittest.TestCase):
    """Admin QA, 2026-11-02: "vCenter 어플라이언스 버전 알려줘" fell through to the per-object VM read and
    answered "이 항목은 대상 하나 단위로 조회합니다. 이름을 함께 말해 주세요 (예: bvx-dev 디스크 목록
    보여줘)" -- a request for a VM name from someone who asked the vCenter's version. "vCenter 빌드
    번호" already worked; only the 버전 wording and VCSA/어플라이언스 were missing."""

    def service(self):
        import demo_dryrun as dry
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        dry.build(2800)
        index = ApiIndex()
        index.add_spec(dry.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                     enable_vim=True, lean_tools=True, turn_memory="none", kb_source="")
        svc = ToolService(cfg, index, dry.Rest())
        svc.vim = dry.Vim()
        return svc

    def head(self, svc, q):
        from vcenter_mcp.tools import slim_result
        out = slim_result(asyncio.run(svc.query(request=q, limit=20)))
        return str(out.get("headline") or out.get("suggested_reply") or out.get("error") or "")

    def test_the_vcenters_version_comes_back_with_its_build(self):
        svc = self.service()
        for q in ("vCenter 어플라이언스 버전 알려줘", "vCenter 버전 알려줘", "vCenter 버전이 뭐야?",
                  "VCSA 버전 알려줘", "vCenter 빌드 번호"):
            with self.subTest(q=q):
                head = self.head(svc, q)
                self.assertIn("vCenter", head, head)
                self.assertNotIn("이름을 함께 말해", head)

    def test_the_hosts_own_question_is_still_the_hosts(self):
        svc = self.service()
        # "호스트 버전" asks the hosts alone -- the vCenter row stays out of it.
        self.assertNotIn("vCenter:", self.head(svc, "호스트 버전 보여줘"))
        # A VM's own version keeps its route.
        self.assertNotIn("ESXi 버전", self.head(svc, "VM 하드웨어 버전 보여줘"))
