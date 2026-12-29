"""159 스위프 12-29 의 Ops 물음들: 조건을 말없이 버리거나 다른 지표로 답하던 것(#1195). 가짜 환경은 그날 답의 열과 값의 모양이다.
The Ops questions of the 159 sweep (12-29) whose condition was dropped in silence or which another metric answered (#1195)."""
import asyncio
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_capacity_trend as lab  # noqa: E402
import test_ds_followups as F  # noqa: E402
from product_mcp import asked_shapes as shapes  # noqa: E402
from product_mcp import paging, server  # noqa: E402
from product_mcp.tools import ToolService, wire_len  # noqa: E402

DAY, NOW = 86_400_000, int(time.time() * 1000)
NAMES = ["0.Bastion", "0.jump", "BVX-runner", "bvx-mcp", "ks-cam", "nested-esx-02a", "nested-esx-04a"]
VMS = [lab.res(f"v{i}", n, "VirtualMachine") for i, n in enumerate(NAMES)]
HOSTS = [lab.res(f"h{n}", f"esx{n:02d}.lab.example", "HostSystem") for n in (8, 9, 10, 11)]


def nsx(i, name, kind):
    return {"identifier": i, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": "NSXTAdapter"}}


OTHERS = [nsx("n1", "seg-test", "LogicalSwitch"), nsx("n2", "ks-external-gw", "LogicalRouter"), lab.res("a1", "ks-nsx9-mgr-01", "NotificationEvent"),
          lab.res("d9", "sc-nfs01-ds", "Datastore")]
# (alert, level, resource, status, days ago)
ALERTS = [("VM experiencing CPU contention", "CRITICAL", "v6", "ACTIVE", 1), ("VM experiencing CPU contention", "IMMEDIATE", "v5", "ACTIVE", 2),
          ("VM disk is filling", "WARNING", "v3", "ACTIVE", 3), ("ESXi host CPU utilization has reached a critical level", "CRITICAL", "h10", "ACTIVE", 1),
          ("ESX Host is Violating the Security Configuration Guide", "CRITICAL", "h9", "ACTIVE", 20), ("ESX Host is Violating the Security Configuration Guide", "CRITICAL", "h10", "ACTIVE", 20),
          ("NSX Logical Switch is violating the Audit Guide", "CRITICAL", "n1", "ACTIVE", 13), ("Edge interface throughput", "WARNING", "n2", "ACTIVE", 9),
          ("Notification event-NSX alarm locked", "WARNING", "a1", "ACTIVE", 2), ("Datastore is running out of disk space", "WARNING", "d9", "ACTIVE", 50),
          ("GPU temperature is high", "INFORMATION", "h8", "CANCELED", 4)]
STATS = [("cpu|readyPct", "CPU|Ready", "%"), ("virtualDisk:Aggregate of all instances|numberReadAveraged_average", "Virtual Disk:Aggregate of all instances|Read IOPS", ""),
         ("virtualDisk:Aggregate of all instances|numberWriteAveraged_average", "Virtual Disk:Aggregate of all instances|Write IOPS", ""),
         ("gpu|power.used_latest", "GPU|Power Used", "Watt"), ("mem|usage_average", "Memory|Usage", "%"), ("diskspace|workload", "Disk Space|Workload", "%")]
READ, WRITE = STATS[1][0], STATS[2][0]


class Lab(F.PctClient):
    KINDS = {"VirtualMachine": VMS, "HostSystem": HOSTS, "ClusterComputeResource": [lab.res("c1", "ks-mgmt-cl01", "ClusterComputeResource")],
             "Datastore": [OTHERS[3]], "Datacenter": [lab.res("dc", "DC", "Datacenter")]}
    LATEST = {"cpu|readyPct": dict(zip([f"v{i}" for i in range(7)], (0.03, 0.29, 0.02, 0.5, 1.2, 8.29, 9.31))),
              "cpu|usage_average": dict(zip([f"v{i}" for i in range(7)], (1.0, 62.0, 2.0, 3.0, 70.0, 42.0, 44.0))),
              READ: {"v5": 291.0, "v6": 72.0, "v3": 1.0}, WRITE: {"v5": 10.0, "v6": 400.0, "v3": 2.0},
              "virtualDisk:Aggregate of all instances|totalLatency": {"v1": 1.0, "v4": 9.0}, "mem|usage_average": {"v1": 47.0, "v3": 37.0},
              "gpu|power.used_latest": {"h8": 150.0}}
    KIND_FAILS = False
    ADAPTERS = [(f"adapter-{i:02d}", 5 if i else 3 * 24 * 60) for i in range(25)] + [("never-collected", None)]
    FULL = False

    async def send(self, prepared):
        path, q = str(prepared.url).split("?")[0], prepared.query or {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) and prepared.body else prepared.body or {}
        if path.endswith("/alerts/query"):
            rng = body.get("startTimeRange") or {"startTime": 0, "endTime": NOW + DAY}
            rows = [{"alertId": f"a{n}", "resourceId": r, "alertDefinitionName": a, "alertLevel": lv, "status": st, "startTimeUTC": NOW - d * DAY}
                    for n, (a, lv, r, st, d) in enumerate(ALERTS) if (st == "ACTIVE" or not body.get("activeOnly")) and rng["startTime"] <= NOW - d * DAY <= rng["endTime"]
                    and lv in (body.get("alertCriticality") or [lv])]
            return 200, {"alerts": rows * (200 if self.FULL else 1)}, {}
        if path.endswith("/adapters"):
            return 200, {"adapterInstancesInfoDto": [{"resourceKey": {"name": n, "adapterKindKey": "VMWARE", "resourceKindKey": "Instance"}, "id": "x" * 36, "description": "d" * 300,
                                                      "monitoringInterval": 5, "messageFromAdapterInstance": "", **({"lastCollected": int(time.time() * 1000) - m * 60_000} if m is not None else {})}
                                                     for n, m in self.ADAPTERS]}, {}
        if path.endswith("/versions/current"):
            return 200, {"releaseName": "VCF Operations 9.1.1", "major": 9, "minor": 1, "minorMinor": 1, "buildNumber": 25700000}, {}
        if path.endswith("/node/status"):
            return 200, {"status": "ONLINE", "systemTime": NOW}, {}
        if "rightsize/resources" in path:
            rows = [{"name": n, "allocatedCpu": 8, "reclaimableCpu": 4, "allocatedMemory": 32.0, "reclaimableMemory": 8.0} for n in ("ks-cam", "0.jump")]
            return 200, {"pageInfo": {"totalCount": 2, "page": 0}, "reclaimRightsizeResources": rows}, {}
        if "certificates" in path.lower():
            def cert(kind, fqdn, days):
                return {"displayApplianceType": kind, "applianceFqdn": fqdn, "daysToExpire": days, "expiryDate": NOW + days * DAY, "displayStatus": "Active", "category": "TLS_CERT"}
            return 200, {"vcfCertificateModels": [cert("Supervisor", "192.168.130.3", 275), cert("vCenter", "ks-vcs9-mgmt.lab.example", 627), cert("SDDC Manager", "ks-sddc9.lab.example", 294)]}, {}
        if prepared.method == "GET" and path.endswith("/resources"):
            ids, names, kind = q.get("resourceId"), q.get("name"), q.get("resourceKind")
            kind = kind[0] if isinstance(kind, list) else kind
            rows = [r for k, rs in self.KINDS.items() if kind in (None, k) for r in rs] + ([] if kind else OTHERS[:3])
            if ids:
                if self.KIND_FAILS:
                    return 503, {"message": "unavailable"}, {}
                rows = [r for r in rows if r["identifier"] in ids]
            if names:
                names = names if isinstance(names, list) else [names]
                rows = [r for r in rows if any(n.lower() in r["resourceKey"]["name"].lower() for n in names)]
            return 200, {"resourceList": rows}, {}
        if prepared.method == "GET":
            return 200, {}, {}
        if body.get("begin"):
            vals = self.LATEST.get(body["statKey"][0], {})
            ends = [body["end"] - DAY * i for i in range(6, -1, -1)]
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": body["statKey"][0]}, "timestamps": ends, "data": [vals[r]] * 7}]}}
                                    for r in body["resourceId"] if r in vals]}, {}
        return await super().send(prepared)


async def _items(self, kind):
    return [dict(zip(("key", "name", "unit"), s), type="stat") for s in STATS]


def ask(q, name="", tool="", client=Lab, cap=0, **args):
    svc = F.dv.service()
    svc.client = client()
    if cap:
        svc.config = type(svc.config)(**dict(vars(svc.config), max_response_chars=cap))
    paging.clear()
    with mock.patch.object(ToolService, "_catalog_for", _items):
        if not tool:
            return asyncio.run(svc.query(request=q, name=name))
        out = asyncio.run(asyncio.run(server.build_server(svc.config, svc.index, svc.client).get_tools())[tool].fn(request=q, **args))
    return out if isinstance(out, dict) else json.loads(out)


def said(out):
    return str(out.get("reply") or out.get("suggested_reply") or out)


def first(out):
    return said(out).splitlines()[0]


def column(out, n=1):
    """The n-th cell of each row of the table. / 표의 n 번째 칸."""
    return [[c.strip() for c in ln.strip("| ").split(" | ")][n - 1] for ln in said(out).splitlines() if ln.startswith("| ")][1:]


class TestRankings(unittest.TestCase):
    def test_cpu_ready_is_ranked(self):
        for q in ("CPU ready 높은 VM 5개", "CPU ready 심한 VM 5개", "CPU 레디가 높은 가상 머신 5개 보여줘", "CPU Ready 가장 높은 VM 5대"):
            for out in (ask(q), ask(q, tool="ops_top_n"), ask(q, tool="ops_top_n", kind="VirtualMachine", metric="CPU ready"), ask(q, "VM")):
                self.assertEqual(column(out), ["nested-esx-04a", "nested-esx-02a", "ks-cam", "bvx-mcp", "0.jump"], q)
        self.assertIn("지난 7일", first(ask("지난 7일 CPU ready 심한 VM 3개")))

    def test_iops_is_ranked_by_reads_and_writes(self):
        for q in ("IOPS 높은 VM 5개", "IOPS 가장 많은 VM 5개", "VM IOPS 상위 5개", "IOPS 상위 5개 VM"):
            for out in (ask(q), ask(q, tool="ops_top_n"), ask(q, "VM")):
                self.assertEqual((column(out), column(out, 2)), (["nested-esx-04a", "nested-esx-02a", "bvx-mcp"], ["472.0", "301.0", "3.0"]), q)
                self.assertIn("값이 있는 3개 (전체 7개)", first(out))
        self.assertIn("요청한 기간('지난 7일')은 이 답에 쓰지 않았습니다", first(ask("지난 7일 IOPS 가장 많은 VM 5개")))
        self.assertEqual(column(ask("쓰기 IOPS 높은 VM 5개")), ["nested-esx-04a", "nested-esx-02a", "bvx-mcp"])

    def test_latency_is_ranked(self):
        self.assertEqual(column(ask("디스크 지연 심한 VM 5개")), ["ks-cam", "0.jump"])

    def test_the_disk_given_is_vcenters(self):
        for q in ("VM 디스크 할당 용량 상위 5개", "디스크 큰 VM 5개", "디스크 할당 용량 큰 VM 상위 5개", "프로비저닝 용량 큰 VM 5개", "디스크 할당 큰 VM 5개"):
            for tool in ("", "ops_top_n"):
                out = ask(q, tool=tool)
                self.assertEqual((out.get("other_tool"), out.get("owned_by")), ("vcenter_query", "vCenter"), q)
                self.assertNotIn("CPU 사용률", said(out))

    def test_another_sentence_is_not_taken(self):
        for q in ("CPU ready 높은 VM 5개 이상", "CPU ready 높은 VM 5개 빼고", "CPU ready 높은 VM 5개 추이", "CPU ready 5% 이상인 VM 5개", "esx08 에서 CPU ready 높은 VM 5개", "CPU ready 낮은 VM 5개", "CPU ready 높은 이유",
                  "CPU ready 높은 호스트 3개", "네트워크 지연 심한 VM 5개", "쓰기 IOPS 높은 호스트 5개", "CPU ready 상위 5개 VM"):
            self.assertEqual(shapes.ranking(q), q)
        for q in ("IOPS 낮은 VM 5개", "IOPS 1000 넘는 VM 5개", "IOPS 추이", "IOPS 높은 데이터스토어 5개", "IOPS 높은 VM 5개 추이"):
            self.assertEqual(shapes.iops_rank(q), 0, q)
        for q in ("디스크 사용량 큰 VM 5개", "VM 디스크 사용량 상위 5개", "디스크 큰 데이터스토어 5개", "디스크 여유 큰 VM 5개", "디스크 큰 VM 5개 추이", "디스크 높은 VM", "VM 디스크 상위 5개", "디스크 상위 5개 VM", "디스크 용량 상위 5개", "할당 큰 VM 5개", "디스크 큰 VM 5개 이상"):
            self.assertFalse(shapes.disk_allocation(q), q)

    def test_the_number_of_vms_over_time_is_not_the_cpu(self):
        for q in ("지난달 VM 개수 변화 추이", "지난 7일 VM 수 추이", "지난달 VM 몇 대 늘었어?", "이번 주에 VM 몇 대 줄었나요?", "VM 수가 얼마나 늘었어?"):
            out = ask(q)
            self.assertIn("이 서버가 읽지 않습니다", said(out), q)
            self.assertNotIn("%", said(out), q)
        for q in ("VM 몇 대야?", "vCPU 수 추이", "VM CPU 수 추이", "호스트 수 변화 추이", "VM 수가 많은 호스트", "지난달 VM CPU 추이", "지난달 꺼진 VM 수 변화"):
            self.assertFalse(shapes.vm_count_over_time(q), q)


class TestAlerts(unittest.TestCase):
    def test_one_kind_left_out(self):
        for q in ("VM 알림 빼고 보여줘", "VM 빼고 알림", "VM 제외한 알림 목록", "VM 알림 말고 다른 알림", "VM 외 알림 보여줘", "알림 중 VM 빼고"):
            for name in ("", "VM"):
                out = ask(q, name)
                self.assertRegex(first(out), r"^VM\(VirtualMachine\) 외 객체의 알람 7건\(진행 중 7건, 해소 0건\)이 있습니다 -- CRITICAL 4, WARNING 3\..* VM 알림 3건은 뺐습니다", (q, name))
                self.assertNotIn("nested-esx", said(out))
        self.assertIn("호스트(HostSystem) 외 객체의 알람 7건", first(ask("호스트 알림 빼고")))
        self.assertIn("VM·호스트(VirtualMachine, HostSystem) 외 객체의 알람 4건", first(ask("VM, 호스트 알림 빼고")))
        self.assertTrue(first(ask("NSX 알림 빼고")).startswith("NSX 외 객체의 알람 7건"))
        self.assertTrue(first(ask("호스트 알림 말고 VM 알림")).startswith("VM(VirtualMachine) 객체의 알람 3건"))
        self.assertIn("외 객체의 알람 4건(진행 중 4건, 해소 0건)이 있습니다 -- CRITICAL 4.", first(ask("VM 알림 빼고 critical 알림")))
        self.assertIn("해소 1건", first(ask("지난 7일 VM 알림 빼고 보여줘")))

    def test_the_rest_goes_on(self):
        svc = F.dv.service()
        svc.client = Lab()
        paging.clear()
        asyncio.run(svc.query("VM 알림 빼고 보여줘"))
        out = asyncio.run(svc.query("나머지 보여줘"))
        self.assertIn("Datastore is running out", said(out))
        self.assertNotIn("VM disk is filling", said(out))

    def test_kept_in_or_another_word_is_not_taken(self):
        for q in ("VM 알림 보여줘", "VM 알림 빼지 말고 보여줘", "VM 알림 말고도 다 보여줘", "VM 알림 제외하지 말고 보여줘", "VM 알림 빼고 CPU 사용률 보여줘", "VM 알림 빼는 방법", "esx09 알림 빼고 보여줘", "bvx-mcp VM 알림 빼고",
                  "NSX 알림 규칙 만드는 방법", "NSX 알림 원인", "NSX 매니저 알림", "NSX 엣지 알림 있어?", "vSAN 알림 있어?"):
            self.assertIsNone(shapes.alert_pick(q), q)

    def test_nsx(self):
        for q in ("NSX 관련 알림 있어?", "NSX 알림 보여줘", "NSX 경보 현황", "NSX alerts", "NSX 알림 요약해줘"):
            for name in ("", "NSX"):
                out = ask(q, name)
                self.assertIn("알람 3건(진행 중 3건, 해소 0건)이 있습니다 -- CRITICAL 1, WARNING 2.", first(out), (q, name))
                self.assertIn("그 밖의 알림 7건은 뺐습니다", first(out))
                self.assertNotIn("ESXi", said(out))
        for q, word in (("Edge 알림 있어?", "엣지(edge)"), ("NSX 엣지 알림 있어?", "NSX·엣지(edge)")):
            self.assertIn(f"질문의 {word} 조건은 거르지 않았습니다(filter not applied).", first(ask(q)))

    def test_none_and_not_read_are_told_apart(self):
        quiet = type("Quiet", (Lab,), {})
        with mock.patch.object(sys.modules[__name__], "ALERTS", [a for a in ALERTS if a[2].startswith("v")]):
            self.assertRegex(first(ask("VM 알림 빼고 보여줘", client=quiet)), r"0건입니다\(다른 종류 객체의 알림 3건은 제외")
            self.assertRegex(first(ask("NSX 알림", client=quiet)), r"0건입니다\(다른 종류 객체의 알림 3건은 제외")
        broken = type("Broken", (Lab,), {"KIND_FAILS": True})
        for q in ("VM 알림 빼고 보여줘", "NSX 알림"):
            self.assertIn("객체 종류 조회 실패", first(ask(q, client=broken)))
            self.assertIn("거르지 못한 전체 알림", first(ask(q, client=broken)))
        self.assertIn("1,000건", first(ask("VM 알림 빼고 보여줘", client=type("Full", (Lab,), {"FULL": True}))))

    def test_counted_by_object(self):
        out = ask("알림이 가장 많은 객체 5개")
        self.assertEqual((column(out)[0], column(out, 2)[0], len(column(out))), ("esx10.lab.example", "2", 5))
        self.assertIn("상위 5개(대상 9개 중)", first(out))
        for q in ("알림 많은 호스트 상위 3개", "경보 제일 많은 호스트는?"):
            self.assertEqual(column(ask(q)), ["esx10.lab.example", "esx09.lab.example"], q)
        for q in ("알림이 가장 많은 날", "알림 많은 이유", "알림 적은 호스트 3개", "알림이 많은 VM 5개 추이", "가장 많이 발생한 알림"):
            self.assertIsNone(shapes.alerts_by_object(q), q)

    def test_two_periods_are_counted(self):
        for q in ("지난주보다 알림 늘었어?", "지난주에 비해 이번 주 알림 많아졌어?"):
            self.assertTrue(first(ask(q)).startswith("최근 7일에 시작한 알림은 6건, 그 앞 7일은 2건으로 4건 늘었습니다"), q)
        self.assertIn("단정하지 않습니다", first(ask("지난주보다 알림 늘었어?", client=type("Full", (Lab,), {"FULL": True}))))
        for q in ("지난주 알림 보여줘", "지난주보다 CPU 늘었어?", "지난주보다 critical 알림 늘었어?", "알림 늘었어?"):
            self.assertEqual(shapes.alerts_than(q), 0, q)

    def test_the_cause_of_an_objects_alert_is_that_alert(self):
        for name in ("", "esx09"):
            self.assertTrue(first(ask("esx09 critical 알림 원인이 뭐야?", name)).startswith("대상(object) 'esx09' 알람 1건"), name)
        for q in ("esx09 알림 원인 해결 방법", "esx09 critical 알림 원인 문서", "CPU contention 알림 원인이 뭐야?", "esx09 장애 원인이 뭐야?", "어제 esx09 알림 원인이 뭐야?"):
            self.assertEqual(shapes.alert_cause(q), q)


class TestWhatTheReviewFound(unittest.TestCase):
    """8b5bd0b7 의 독립 QA: 빼라는 것만, 조건의 반만 냈다. / Only what was to be left out, or half of what was asked."""

    def test_a_certificate_to_leave_out_is_not_the_answer(self):
        for q in ("ks-vcs9-mgmt 빼고 인증서 만료일", "ks-vcs9-mgmt 말고 다른 인증서 만료일", "ks-vcs9-mgmt 제외하고 인증서 만료일"):
            self.assertEqual(len(column(ask(q))), 3, q)
            self.assertIn("빼지 않은 전체입니다", first(ask(q)), q)
        self.assertIn("전체 3개 가운데 'ks-vcs9-mgmt' 의 것만입니다", first(ask("ks-vcs9-mgmt 인증서 만료일")))
        self.assertIn("'ks-vcs9-dev' (으)로 거르지 않은 전체입니다", first(ask("ks-vcs9-dev 인증서 곧 만료돼?")))
        for q in ("MACHINE_SSL 인증서 만료일", "VCF9 인증서 만료일", "인증서 만료일"):
            self.assertNotIn("거르지 않은", first(ask(q)), q)

    def test_expired_or_soon_to_is_not_only_the_expired(self):
        for q in ("만료됐거나 곧 만료될 인증서", "만료된 인증서나 곧 만료되는 인증서 있어?", "만료되었거나 만료 임박한 인증서 보여줘", "만료된 인증서와 만료 예정 인증서", "expired or expiring certificates", "만료된 인증서 교체 방법"):
            self.assertFalse(shapes.certificates_expired(q), q)
        for q in ("만료됐거나 곧 만료될 인증서", "expired or expiring certificates"):
            self.assertTrue(first(ask(q)).startswith("30일 이내 만료되는 인증서"), q)
        for q in ("만료된 인증서 몇 개야?", "이미 만료된 인증서 있어?", "expired certificates"):
            self.assertTrue(first(ask(q)).startswith("이미 만료된 인증서"), q)

    def test_the_day_of_expiry(self):
        def certs(days, at):
            class Due(Lab):
                async def send(self, prepared):
                    if "certificates" in str(prepared.url).lower():
                        return 200, {"vcfCertificateModels": [{"displayApplianceType": "vCenter", "applianceFqdn": "ks-vcs9-mgmt.lab.example", "daysToExpire": days, "expiryDate": NOW + at, "displayStatus": "Active"}]}, {}
                    return await super().send(prepared)
            return Due
        for days, at, n, words in ((0, 3_600_000, 0, "(오늘 만료(today))."), (0, -3_600_000, 1, "(이미 만료(expired))."), (-3, -3 * DAY, 1, "(3일 전, 이미 만료(expired))."), (1, DAY, 0, "(1일 후).")):
            self.assertTrue(first(ask("만료된 인증서 몇 개야?", client=certs(days, at))).startswith(f"이미 만료된 인증서 {n}개"), days)
            line = first(ask("ks-vcs9-mgmt 인증서 만료일", client=certs(days, at)))
            self.assertTrue(line.startswith("ks-vcs9-mgmt.lab.example 인증서 1개 중 가장 빠른 만료일은 "), line)
            self.assertIn(words, line)

    def test_warnings_only(self):
        for q in ("NSX 경고", "VM 빼고 경고 보여줘", "VM 알림 빼고 경고만", "VM 알림 빼고 경고만 보여줘", "NSX 경고만 보여줘"):
            self.assertIn("WARNING 단계", first(ask(q)), q)
        self.assertIn("CRITICAL 단계", first(ask("VM 경고 빼고 알림")))

    def test_all_alerts_with_or_without_the_vms(self):
        for q in ("VM 빼고 전체 알림", "호스트 빼고 모든 알림", "NSX 빼고 전체 알림 보여줘"):
            self.assertIn("외 객체의 알람 7건", first(ask(q)), q)
        for q in ("VM 포함 전체 알림", "VM 포함해서 전체 알림 보여줘"):
            self.assertTrue(first(ask(q)).startswith("알림(Alerts) 진행 중(ACTIVE) 10건"), q)

    def test_an_overcommitted_datastore_is_no_vm_to_resize(self):
        for q in ("과다 프로비저닝된 디스크", "과대 프로비저닝된 데이터스토어", "과대 할당된 호스트", "과다 프로비저닝 데이터스토어 있어?", "과대 할당된 VM 말고", "과대 할당 안 된 VM", "과대 할당된 VM 빼고 보여줘", "과대 할당 뜻이 뭐야?"):
            self.assertNotIn("Rightsizing", said(ask(q)), q)

    def test_a_late_adapter_goes_by_its_interval(self):
        # Minutes before the asking, not before NOW: that is of the import, and a slow server's suite gets here ten minutes later (the snapshot run, 12-29).
        slow = type("Slow", (Lab,), {"ADAPTERS": [("a", 5), ("b", 40)]})
        self.assertIn("3배 넘게 지난 것 1개", first(ask("수집 안 되는 어댑터 있어?", client=slow)))


class TestTheRest(unittest.TestCase):
    def test_oversized(self):
        for q in ("과대 할당된 VM 상위 5개", "과대 프로비저닝된 VM"):
            self.assertIn("Rightsizing OVERSIZED VM 2개", first(ask(q)), q)
        for name in ("", "ks-cam"):
            self.assertEqual(column(ask("ks-cam 메모리 줄여도 돼?", name)), ["ks-cam"])
        for name in ("", "bvx-mcp"):
            self.assertTrue(first(ask("bvx-mcp 메모리 얼마나 줄여도 돼?", name)).startswith("bvx-mcp 은(는) Operations 가 줄일 여유가 있다고 본 VM(Rightsizing OVERSIZED) 2개에 없습니다"), name)
        self.assertIn("'nosuch-vm01' 로 거르지 않은 전체", first(ask("nosuch-vm01 메모리 줄여도 돼?")))
        self.assertIn("OVERSIZED VM 2개", first(ask("ks-cam 빼고 과다 할당 VM")))

    def test_a_hosts_power_is_not_its_gpus(self):
        for q in ("호스트 전력 사용량 합계", "호스트 전력 사용량"):
            self.assertNotIn("150", said(ask(q)), q)

    def test_a_total_is_said_or_said_not_to_be_one(self):
        self.assertIn("합계가 아니라 객체마다의 값입니다", first(ask("전체 VM 메모리 할당 합계랑 실제 사용량 합계")))
        with mock.patch.object(sys.modules[__name__], "STATS", STATS + [("power|power_average", "Power|Power", "Watt")]), \
                mock.patch.dict(Lab.LATEST, {"power|power_average": {"h8": 300.0, "h9": 200.5}}):
            self.assertIn("합계(total) 500.5 Watt -- 값이 있는 2개의 합입니다.", first(ask("호스트 전력 사용량 합계")))

    def test_a_named_certificate(self):
        for q in ("ks-vcs9-mgmt 인증서 만료일", "ks-vcs9-mgmt 인증서 언제 만료돼?"):
            self.assertTrue(first(ask(q)).startswith("ks-vcs9-mgmt.lab.example 인증서 1개 중 가장 빠른 만료일은"), q)
            self.assertEqual(column(ask(q), 4), ["ks-vcs9-mgmt.lab.example"])
        self.assertIn("'ks-nosuch1' 이름의 인증서는 이 목록에 없어", first(ask("ks-nosuch1 인증서 만료일")))
        self.assertTrue(first(ask("만료된 인증서 몇 개야?")).startswith("이미 만료된 인증서 0개입니다"))
        self.assertTrue(first(ask("30일 이내 만료되는 인증서는?")).startswith("30일 이내"))

    def test_operations_itself(self):
        out = said(ask("VCF Operations 버전이랑 노드 상태"))
        self.assertIn("9.1.1 (build 25700000)", out)
        self.assertIn("ONLINE", out)
        for q in ("VCF Operations 최신 버전", "VCF Operations 버전 업그레이드 방법", "VCF Operations 호환 버전", "vCenter 버전", "VCF 버전 알려줘"):
            self.assertFalse(shapes.own_version(q), q)

    def test_adapters_by_their_last_collection(self):
        for q in ("수집 안 되는 어댑터 있어?", "수집 실패한 어댑터 있어?"):
            out = ask(q)
            self.assertTrue(first(out).startswith("어댑터(Adapters) 26개 중 마지막 수집이 수집 주기의 3배 넘게 지난 것 1개, 수집 시각 기록이 없는 것 1개입니다"), q)
            self.assertEqual(column(out)[:2], ["never-collected", "adapter-00"])
        for q in ("어댑터 추가 방법", "수집 안 되는 VM 있어?", "어댑터 목록 보여줘"):
            self.assertFalse(shapes.adapters(q), q)

    def test_the_cap(self):
        for q in ("VM 알림 빼고 보여줘", "NSX 알림", "알림이 가장 많은 객체 5개", "지난주보다 알림 늘었어?", "수집 안 되는 어댑터 있어?", "IOPS 높은 VM 5개", "ks-vcs9-mgmt 인증서 만료일"):
            for cap in (1500, 2000):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (q, cap))


if __name__ == "__main__":
    unittest.main()
