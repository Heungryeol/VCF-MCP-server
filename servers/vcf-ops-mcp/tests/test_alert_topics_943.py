"""#943 3·8·9번 (B 의 12-07 158 스위프): 이름 없는 알림 문장의 vSAN·CPU·메모리 조건과 "심각도 종류별".

3. "vSAN 알림 보여줘"·"알림 중 vSAN 관련만" 이 진행 중 알림 전체(45건)로 나갔다. 158 의 vSAN Cluster 알림 4건 중 CRITICAL 둘
   ("Ping test …")은 이름에 vSAN 이 없다(12-09 B) -- 알림 이름이 아니라 객체 종류(VirtualSANDCCluster)로 고른다.
8. "메모리 부족 알림 있어?"·"CPU, 메모리 알림 있어?" 도 전체였다 -- 알림 이름의 CPU·Memory 낱말로(둘이면 둘 중 하나).
9. "심각도 종류별 알림 몇 개야" 가 알림 이름별 표였다 -- 심각도별.

#943 items 3, 8 and 9 (B's 158 sweep, 12-07): vSAN / CPU / memory filters of a nameless alert sentence, and
"심각도 종류별". The vSAN alerts are picked by object kind, since two CRITICAL ones on 158 carry no "vSAN" in the name.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402

RES = [
    {"identifier": "h8", "resourceKey": {"name": "esx08.rainbow.lab", "resourceKindKey": "HostSystem"}},
    {"identifier": "vs", "resourceKey": {"name": "vSAN Cluster(ks-mgmt-cl01)", "resourceKindKey": "VirtualSANDCCluster"}},
    {"identifier": "cl", "resourceKey": {"name": "ks-mgmt-cl01", "resourceKindKey": "ClusterComputeResource"}},
    {"identifier": "vro", "resourceKey": {"name": "ks-vro", "resourceKindKey": "VirtualMachine"}},
    {"identifier": "rq", "resourceKey": {"name": "vcfa-org_rtx-gpu", "resourceKindKey": "RegionQuota"}},
    {"identifier": "ds", "resourceKey": {"name": "sc-nfs01-ds", "resourceKindKey": "Datastore"}},
]
PING = "Ping test with large packet size between all VMKernel adapters with vMotion traffic enabled has issues."


class Lab158:
    """158 의 12-09 알림 모양(B 의 47건 목록에서 고른 9건). / The shape of 158's alerts on 12-09 (9 of B's 47)."""

    def __init__(self, vsan=True):
        self.vsan = vsan

    async def send(self, prepared):
        if prepared.method == "POST":
            alerts = [S._alert("ESXi host is violating vSphere Security Configuration Guide", "WARNING", "h8"),
                      S._alert("VM CPU utilization has reached a critical level", "CRITICAL", "vro"),
                      S._alert("Region Quota Memory usage reserved is nearing capacity", "IMMEDIATE", "rq"),
                      S._alert("Region Quota CPU usage reserved is nearing capacity", "WARNING", "rq"),
                      S._alert("Datastore is running out of disk space", "WARNING", "ds")]
            if self.vsan:
                alerts += [S._alert(PING, "CRITICAL", "vs"),
                           S._alert(PING.replace("large", "small"), "CRITICAL", "vs"),
                           S._alert("vSAN Host Maintenance Mode is not in sync with vSAN Node Decommission State.",
                                    "WARNING", "vs"),
                           S._alert("vSAN cluster compliance for optimal storage and performance has issues.",
                                    "WARNING", "vs")]
            return 200, {"alerts": alerts}, {}
        return 200, {"resourceList": RES}, {}


def first(out):
    return out["reply"].splitlines()[0]


class TestVsanAlertsAreTheVsanObjects(unittest.TestCase):
    def test_a_nameless_vsan_alert_question_counts_the_vsan_objects_alerts_including_those_without_vsan_in_the_name(self):
        for q in ("vSAN 알림 보여줘", "알림 중 vSAN 관련만", "vSAN 클러스터 경보", "vsan alerts", "vSAN 알림만", "vSAN 알림 있어?"):
            with self.subTest(q=q):
                out = S._ask(Lab158(), q)
                self.assertTrue(first(out).startswith("vSAN 객체(vSAN objects)의 알람 4건"), first(out))
                self.assertIn("CRITICAL 2", first(out))          # the two "Ping test" alerts are not dropped
                self.assertIn("Ping test", out["reply"])
                self.assertNotIn("Region Quota", out["reply"])

    def test_no_vsan_alert_is_zero_with_the_others_counted(self):
        out = S._ask(Lab158(vsan=False), "vSAN 알림 보여줘")
        self.assertIn("vSAN 객체(vSAN objects)", first(out))
        self.assertIn("0건입니다(다른 종류 객체의 알림 5건은 제외", first(out))

    def test_a_sentence_with_any_other_word_keeps_mains_list(self):
        # 허용 목록 밖 낱말이 하나라도 남으면 main 의 진행 중 목록 그대로(R977-1: 물리치는 말을 목록으로 막던 1회차가 샜다).
        # Any word outside the allow-list keeps main's active list (R977-1: round 1's turned-down word list leaked).
        for q in ("vSAN 말고 알림 보여줘", "vSAN 관련 알림 제외하고 보여줘", "vSAN 알림은 빼고", "vSAN 이외 알림",
                  "vSAN 외 알림 보여줘", "vSAN만 빼고 알림 보여줘", "vSAN 빼구 알림", "vSAN 알림 말구 다른 알림",
                  "alerts other than vsan", "non-vsan alerts", "vSAN 알림 빼지 말고 다 보여줘",
                  "vSAN 데이터스토어 알림", "vSAN 호스트 알림", "vSAN 성능 문제 있는 VM", "Supervisor vSAN 알림", "VKS vSAN 알림"):
            with self.subTest(q=q):
                out = S._ask(Lab158(), q)
                self.assertTrue(first(out).startswith("알림(Alerts) 진행 중(ACTIVE) 9건"), first(out))

    def test_a_failed_kind_lookup_says_so_and_lists_everything(self):
        # R977 P2-1: 알림은 읽었고 종류 조회만 실패 -- "알림 조회 실패" 가 아니다. / Only the kind lookup failed.
        class KindsDown(Lab158):
            async def send(self, prepared):
                if prepared.method == "POST":
                    return await super().send(prepared)
                return 503, {"message": "Service Unavailable"}, {}
        out = S._ask(KindsDown(), "vSAN 알림 보여줘")
        # 종류와 이름은 같은 호출(getResources)이라 함께 실패한다 -- 머리말은 하나(R977 P3).
        # Kinds and names are the same call and fail together: one lead, not two (R977 P3).
        self.assertTrue(first(out).startswith("객체 종류·이름 조회 실패(object kind/name lookup failed) -- vSAN 객체로 거르지 못해"),
                        first(out))
        self.assertEqual(first(out).count("조회 실패"), 1, first(out))
        self.assertIn("대상은 id 앞 8자", first(out))
        self.assertIn("알람 9건", first(out))

    def test_a_kind_lookup_that_fails_alone_keeps_its_own_lead(self):
        # 종류만 실패하고 이름은 읽었으면 대상 칸은 이름이다 -- id 안내를 붙이지 않는다.
        # Only the kinds failed and the names were read: the object column has names, so no id remark.
        class FirstGetDown(Lab158):
            gets = 0

            async def send(self, prepared):
                if prepared.method != "POST":
                    FirstGetDown.gets += 1
                    if FirstGetDown.gets == 1:
                        return 503, {"message": "Service Unavailable"}, {}
                return await super().send(prepared)
        out = S._ask(FirstGetDown(), "vSAN 알림 보여줘")
        self.assertTrue(first(out).startswith("객체 종류 조회 실패(object kind lookup failed) -- vSAN 객체로 거르지 못해"), first(out))
        self.assertNotIn("id 앞 8자", first(out))
        self.assertIn("ks-vro", out["reply"])

    def test_another_products_word_beside_vsan_is_left_as_it_was(self):
        # "NSX vSAN 알림" 은 어느 쪽인지 모른다 -- main 그대로 전체 목록. / Which product is unclear: as on main.
        out = S._ask(Lab158(), "NSX vSAN 알림")
        self.assertNotIn("vSAN 객체", first(out))

    def test_a_cluster_name_keeps_its_vsan_remark(self):
        # 이름이 있는 문장은 #619 의 안내 그대로 -- 이 조건을 쓰지 않는다. / With a name, #619's remark stays.
        out = S._ask(Lab158(), "ks-mgmt-cl01 vSAN 알림 보여줘")
        self.assertIn("vSAN 객체 'vSAN Cluster(ks-mgmt-cl01)' 에는 알람이 모두 4건", first(out))


class TestCpuAndMemoryAlertsFilterByName(unittest.TestCase):
    def test_memory_alone_is_the_memory_alerts(self):
        out = S._ask(Lab158(), "메모리 부족 알림 있어?")
        self.assertIn("알람 이름에 'memory' 포함된 알람 1건", first(out))
        self.assertNotIn("Ping test", out["reply"])

    def test_cpu_and_memory_together_is_either_one(self):
        for q in ("CPU, 메모리 알림 있어?", "CPU랑 메모리 알림 보여줘", "show cpu and memory alerts"):
            with self.subTest(q=q):
                out = S._ask(Lab158(), q)
                self.assertIn("알람 이름에 'cpu' 또는 'memory' 포함된 알람 3건", first(out))

    def test_a_kind_word_narrows_the_cpu_alerts_to_that_kind(self):
        out = S._ask(Lab158(), "VM CPU 알림")
        self.assertIn("VM(VirtualMachine) 객체의 알람 이름에 'cpu' 포함된 알람 1건", first(out))
        out = S._ask(Lab158(), "호스트 메모리 알림")
        self.assertIn("'memory' 포함된 알람 0건입니다", first(out))      # the host's security alert is not a memory one

    def test_a_sentence_with_any_other_word_keeps_mains_list(self):
        for q in ("CPU 빼고 메모리 알림", "메모리 알림 빼고 CPU 알림만", "CPU만 빼고 알림 보여줘", "alerts excluding cpu",
                  "VSAN 알림은 필요 없고 CPU 알림", "CRITICAL CPU 알림", "메모리 알림 임계값", "CPU 알림이 왜 떴어?"):
            with self.subTest(q=q):
                self.assertNotIn("포함된 알람", first(S._ask(Lab158(), q)))

    def test_a_name_beside_cpu_keeps_the_beside_word_rule(self):
        # 이름 옆 낱말(maybe)의 규칙 그대로(616-1): 0건 + 대상의 알림 수. / The beside-word rule stays (616-1).
        out = S._ask(Lab158(), "esx08 CPU 알림")
        self.assertIn("'esx08' 의 진행 중 알림은 모두 1건", first(out))


class NamesDown(Lab158):
    """알림은 읽히고 객체 조회(getResources)만 실패. / The alerts are read; only the object lookup fails."""

    async def send(self, prepared):
        if prepared.method == "POST":
            return await super().send(prepared)
        return 503, {"message": "Service Unavailable"}, {}


class TestAFailedNameLookupIsSaid(unittest.TestCase):
    def test_the_object_column_of_ids_says_they_are_ids(self):
        # R977 P3: 이름 조회가 실패하면 대상 칸에 id 앞 8자가 말없이 나갔다 -- 객체 이름처럼 읽힌다.
        # R977 P3: with the name lookup failed the object column carried id prefixes silently, read as names.
        out = S._ask(NamesDown(), "CPU, 메모리 알림 있어?")
        self.assertTrue(first(out).startswith("객체 이름 조회 실패(name lookup failed) -- 대상은 id 앞 8자"), first(out))
        self.assertIn("포함된 알람 3건", first(out))

    def test_a_table_without_an_object_column_says_nothing_of_names(self):
        out = S._ask(NamesDown(), "심각도 종류별 알림 몇 개야")
        self.assertNotIn("조회 실패", first(out))

    def test_names_read_add_no_remark(self):
        out = S._ask(Lab158(), "CPU, 메모리 알림 있어?")
        self.assertNotIn("조회 실패", first(out))


class LastIdLookupDown(Lab158):
    """이름은 찾고, 알림 요약 안의 id 조회(마지막 resourceId 호출)만 실패. / The name is found; only the summary's id lookup fails."""

    def __init__(self, fail_at):
        super().__init__()
        self.fail_at, self.seen = fail_at, 0

    async def send(self, prepared):
        if prepared.method != "POST" and "resourceId" in (prepared.query or {}):
            self.seen += 1
            if self.seen == self.fail_at:
                return 503, {"message": "Service Unavailable"}, {}
        return await super().send(prepared)


class TestTheCallersLeadIsNotRepeated(unittest.TestCase):
    def _ask_failing_last_id_lookup(self, q, **kw):
        probe = LastIdLookupDown(fail_at=0)
        S._ask(probe, q, **kw)
        return S._ask(LastIdLookupDown(fail_at=probe.seen), q, **kw)

    def test_a_colour_reason_says_its_basis_once(self):
        # R984 P2-1: 상태 색 이유 경로는 답이 머리말로 시작하지 않으면 한 번 더 붙인다 -- 안내를 앞에 두니 머리말이 두 번 나갔다.
        # R984 P2-1: the colour-reason path adds its lead again unless the answer starts with it; the remark in front doubled it.
        for q in ("esx08 이 왜 노란색이야?", "vSAN Cluster(ks-mgmt-cl01) 상태가 RED 인 이유"):
            with self.subTest(q=q):
                out = self._ask_failing_last_id_lookup(q)
                line = first(out)
                self.assertEqual(line.count("상태 색의 근거"), 1, line)
                self.assertIn("대상은 id 앞 8자", line)

    def test_a_kind_argument_says_its_lead_once(self):
        out = self._ask_failing_last_id_lookup("알림 보여줘", name="esx 호스트 web")
        line = first(out)
        self.assertEqual(line.count("이름의 객체는 없어"), 1, line)


class TestVsanBesideAMetricWordStaysAsMain(unittest.TestCase):
    def test_vsan_cpu_alerts_keep_mains_active_list(self):
        # "vSAN CPU 알림" 은 vSAN 조건도 CPU 조건도 아니다(둘 다 허용 목록 밖) -- main 의 진행 중 목록 그대로 고정(R977 P3).
        # "vSAN CPU 알림" takes neither filter (each is outside the other's allow-list): main's active list, pinned (R977 P3).
        for q in ("vSAN CPU 알림", "vSAN 메모리 알림"):
            with self.subTest(q=q):
                out = S._ask(Lab158(), q)
                self.assertTrue(first(out).startswith("알림(Alerts) 진행 중(ACTIVE) 9건"), first(out))
                self.assertIn("ks-vro", out["reply"])


class TestSeverityKindsGroupBySeverity(unittest.TestCase):
    def test_severity_kinds_is_by_severity_not_by_alert_name(self):
        out = S._ask(Lab158(), "심각도 종류별 알림 몇 개야")
        self.assertIn("심각도별(by severity) CRITICAL 3건, IMMEDIATE 1건, WARNING 5건", first(out))


if __name__ == "__main__":
    unittest.main()
