"""The sweep of 12-29 (#1195): conditions that a list was not cut by without a word, and questions answered with another thing's value.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1229_vcenter
"""
import asyncio
import types
import unittest

import demo_dryrun as D
from vcenter_mcp import asked_plainly as A
from vcenter_mcp.tools import slim_result, wire_len


def spec(*ranges):
    return types.SimpleNamespace(vlan=types.SimpleNamespace(vlanId=[types.SimpleNamespace(start=a, end=b) for a, b in ranges]))


def group(name, setting, uplink=False):
    return {"name": name, "config.distributedVirtualSwitch": D.Ref("dvs-1"), "config.numPorts": 8, "config.type": "ephemeral", "config.defaultPortConfig": setting,
            "config.uplink": uplink, "vm": [], "_moid": f"dvportgroup-{name}"}


def one(vlan):
    return types.SimpleNamespace(vlan=types.SimpleNamespace(vlanId=vlan))


class Lab(D.Vim):
    """The lab's shapes the fake had not: trunk port groups, a port group with no VLAN given, which hosts a datastore is mounted on."""
    MOUNTS = {"rainbow-sr00-ds-00": ("host-0", "host-1", "host-2", "host-3"), "rainbow-sr01-ds-01": ("host-0",), "rainbow-sr02-ds-02": ("host-1",),
              "rainbow-sr03-ds-03": ("host-0", "host-1"), "rainbow-sr04-ds-04": ("host-0",), "rainbow-sr05-ds-05": ()}
    GROUPS = [group("Edge-Interface-a", spec((0, 4094))), group("HoloPG", spec((100, 200), (300, 300))), group("mgmt-pg", one(0)), group("vmotion-pg", one(113)),
              group("odd-pg", None), group("uplinks", spec((0, 4094)), True)]

    async def collect(self, kind, properties):
        if kind == "Datastore":
            return [{"name": n, "_moid": f"datastore-{i}", "host": [types.SimpleNamespace(key=D.Ref(h)) for h in hosts]} for i, (n, hosts) in enumerate(self.MOUNTS.items())]
        if kind == "DistributedVirtualPortgroup":
            return self.GROUPS
        return await super().collect(kind, properties)


def ask(*turns, name="", vim=Lab, cap=2800, **more):
    svc = D.build(cap)
    svc.vim = vim()
    for q in turns:
        out = slim_result(asyncio.run(svc.query(request=q, name=name, limit=15, **more)))
    return out


def names(out, column=0):
    return [r.strip("| ").split("|")[column].strip() for r in out["data"]["table"].splitlines()[2:]]


class TestNotRead(unittest.TestCase):
    def test_ssh_and_ntp_of_hosts(self):
        for q in ("SSH 서비스 켜진 호스트 전부 보여줘", "SSH 켜진 ESXi 호스트 몇 대야?", "ESXi 셸 켜진 호스트 있어?", "ssh 꺼진 호스트 목록", "호스트별 SSH 상태", "SSH가 활성화된 호스트", "esx10 SSH 켜져 있어?", "esx10의 SSH 서비스 상태"):
            out = ask(q)
            self.assertIn("SSH·ESXi Shell 서비스가 켜져 있는지는 이 서버가 읽지 않아", out["headline"], q)
            self.assertEqual(out["data"], [], q)
        for q in ("호스트 중에 NTP 동기화 안 맞는 거 있어?", "NTP 안 맞는 호스트", "NTP 서버 설정 안 된 호스트 있어?", "esx09 NTP 서버 뭐로 돼 있어?", "esx08 NTP 설정", "모든 호스트의 NTP 설정 보여줘"):
            self.assertIn("NTP 서버 설정과 동기화 상태는 이 서버가 읽지 않아", ask(q)["headline"], q)
        self.assertIn("esx09 의 NTP", ask("NTP 서버 뭐로 돼 있어?", name="esx09")["headline"])
        self.assertIn("esx10", ask("esx08 정보", "esx10 SSH 켜져 있어?")["headline"])

    def test_failed_tasks_disk_groups_and_a_host_lost(self):
        for q in ("최근 24시간 실패한 작업만 보여줘", "지난 24시간 실패한 작업", "실패한 작업 보여줘", "어제 실패한 작업 있어?", "vCenter 실패한 작업 목록"):
            self.assertIn("실패한 작업이 없다는 뜻은 아닙니다", ask(q)["headline"], q)
        for q in ("vSAN 디스크 그룹이 호스트마다 몇 개야?", "호스트별 디스크 그룹 수"):
            self.assertIn("디스크 그룹 수는 이 서버가 읽지 않아", ask(q)["headline"], q)
        for q in ("esx08 한 대 빠져도 rainbow-cluster 메모리 버틸 수 있어?", "호스트 한 대 죽어도 나머지 메모리로 버틸 수 있어?", "esx08 내려가면 메모리 충분해?"):
            self.assertIn("이 서버가 계산하지 않아", ask(q)["headline"], q)

    def test_other_sentences_are_read_as_before(self):
        for q in ("esx08 SSH 켜줘", "ESXi SSH 활성화 방법", "호스트 SSH 접속이 안 돼", "SSH 켜진 VM 있어?", "vCenter SSH 켜져 있어?", "NTP 설정", "vCenter NTP 설정 보여줘", "NTP 알림 보여줘", "esx08 NTP 알림 있어?", "esx08 SSH 로그 보여줘",
                  "호스트 NTP 동기화 방법", "호스트 NTP 안 맞는 원인", "esx09-holodeck-911b SSH 켜져 있어?", "SSH 켜진 호스트 말고 보여줘", "실패한 작업 이력", "실패한 작업 원인 알려줘", "최근 24시간 vMotion 실패한 작업 보여줘", "스냅샷 실패한 작업 보여줘",
                  "esx08 빠지면 VM 어디로 가?", "esx08 메모리", "디스크 그룹 만드는 방법", ""):
            self.assertEqual(A.not_read(q), "", q)
        self.assertEqual(A.not_read("NTP 설정", "bvx-testvm01"), "")

    def test_the_appliance_is_not_the_cluster(self):
        for q, op, not_it in (("ks-cl01 메모리 여유 있나", "get_api_appliance_health_mem", False), ("esx08 메모리 위험해?", "get_api_appliance_health_mem", True), ("클러스터 메모리 괜찮은 수준?", "get_api_appliance_health_mem", True),
                              ("vCenter 메모리 상태", "get_api_appliance_health_mem", False), ("메모리 상태", "get_api_appliance_health_mem", False), ("최근 24시간 경고 요약", "get_api_appliance_system_time", True),
                              ("현재 시간", "get_api_appliance_system_time", False), ("vCenter 시간대", "get_api_appliance_system_time", False), ("esx08 메모리", "get_api_vcenter_host", False)):
            self.assertIs(A.of_the_appliance_alone(q, op), not_it, q)
        svc = D.build(2800)
        out = svc._of_what_was_asked({"ok": True, "data": "green", "used": {"op_id": "get_api_appliance_health_mem"}}, "esx08 메모리 위험해?")
        self.assertEqual(out["error"], "no_match")
        out = svc._of_what_was_asked({"ok": True, "data": [], "used": {"op_id": "get_api_appliance_recovery_backup_job"}}, "vCenter 마지막 백업 언제 성공했어?")
        self.assertIn("백업의 기록이 0건", out["headline"])


class TestReadAsAnother(unittest.TestCase):
    def test_the_disk_a_vm_was_given(self):
        first = [f"rainbow-mgmt-vcf-workload-{n}" for n in range(187, 172, -1)]
        for q, n in (("디스크 할당 용량 큰 VM 상위 5개", 5), ("디스크 할당 큰 VM 5개", 5), ("프로비저닝 용량 큰 VM 5개", 5), ("VM 디스크 할당 용량 상위 3개", 3), ("디스크 할당 용량 상위 4개 VM", 4), ("디스크 할당 용량이 가장 큰 VM", 5),
                     ("디스크 할당 용량 큰 순으로 VM 보여줘", 15)):
            self.assertEqual(names(ask(q)), first[:n], q)
        self.assertEqual(names(ask("디스크 할당 용량 큰 VM 상위 5개", sort="memory desc", top=5)), first[:5])
        self.assertEqual(names(ask("디스크 할당 용량 큰 VM 상위 2개", "나머지 보여줘"))[:2], first[2:4])
        for q in ("디스크 할당 용량 작은 VM 5개", "꺼진 VM 중 디스크 할당 용량 큰 5개", "esx08 에서 디스크 할당 용량 큰 VM 5개", "메모리 할당 용량 큰 VM 상위 5개", "CPU 할당 큰 VM 5개", "디스크 사용량 큰 VM 5개", "프로비저닝 방법 알려줘",
                  "씬 프로비저닝 VM 목록", "디스크 할당 용량 큰 VM 말고 작은 VM", "디스크 할당 용량 100GB 이상인 VM", "디스크 할당 용량 큰 데이터스토어"):
            self.assertIsNone(A.known_as(q), q)

    def test_may_a_host_go_into_maintenance(self):
        for q in ("esx08 유지보수 모드 들어가도 되는지 정비 전 점검해줘", "esx08 정비 전 점검해줘", "esx08 유지보수 모드 들어가도 돼?", "esx08을 유지 보수 모드로 넣어도 될까요?", "esx08 유지보수 모드 진입 가능해?"):
            self.assertEqual(A.known_as(q).request, "esx08 유지보수 모드 사전 점검", q)
            self.assertEqual((ask(q).get("used") or {}).get("source"), "vsan pre-check", q)
        self.assertEqual(A.known_as("유지보수 모드 들어가도 돼?", "esx08").request, "esx08 유지보수 모드 사전 점검")
        self.assertEqual(A.known_as("esx08 유지보수 모드 들어가도 돼?", "esx08.rainbow.lab").request, "esx08 유지보수 모드 사전 점검")
        self.assertIsNone(A.known_as("esx08 유지보수 모드 들어가도 돼?", "esx09"))
        for q in ("esx08 유지보수 모드야?", "esx08 유지보수 모드 넣어줘", "유지보수 모드 들어가도 돼?", "esx08 유지보수 모드 들어가면 VM 어디로 가?", "esx08 유지보수 모드 해제해도 돼?", "esx08 유지보수 모드 들어가는 방법", "esx08 점검해줘",
                  "esx08 유지보수 모드 진입 실패 원인", "유지보수 모드인 호스트 있어?", "esx08 재부팅해도 돼?", "esx09-holodeck-911b 정비 전 점검해줘"):
            self.assertIsNone(A.known_as(q), q)

    def test_port_groups_by_vlan(self):
        for q in ("VLAN 트렁크로 된 포트그룹 목록", "trunk VLAN 포트그룹 목록", "트렁크 포트 그룹 있어?"):
            out = ask(q)
            self.assertEqual(names(out), ["Edge-Interface-a", "HoloPG"], q)
            self.assertIn("트렁크(trunk)인 분산 포트그룹은 2개입니다(업링크 뺀 5개 중). 1개는 VLAN 을 읽지 못했습니다.", out["headline"], q)
        self.assertEqual(names(ask("VLAN 113 포트그룹 있어?")), ["vmotion-pg"])
        none = ask("VLAN 150 쓰는 포트그룹 있어?")
        self.assertEqual(none["data"], [])
        self.assertIn("VLAN 150 인 분산 포트그룹은 없습니다(업링크 뺀 5개 확인). VLAN 150 이 범위에 드는 트렁크 포트그룹이 2개 있습니다", none["headline"])
        self.assertIn("트렁크 포트그룹이 1개 있습니다(Edge-Interface-a)", ask("VLAN 250 포트그룹")["headline"])
        self.assertEqual(len(names(ask("분산 포트그룹 목록 보여줘"))), 5)
        for q in ("VLAN 100 아닌 포트그룹", "VLAN 트렁크 말고 포트그룹 목록", "VLAN 트렁크 설정 방법", "VLAN 10 포트그룹에 붙은 VM", "포트그룹 VLAN 변경 방법", "VLAN 9999 포트그룹"):
            self.assertEqual(A.vlan_of(q), "", q)

    def test_tools_not_put_on(self):
        want = [v["name"] for v in D.VMS if v["tools"] == "toolsNotInstalled"]
        on = [v["name"] for v in D.VMS if v["tools"] == "toolsNotInstalled" and v["power"] == "POWERED_ON"]
        for q, some in (("VMware Tools 안 깔린 VM 목록", want), ("VMware Tools 가 깔려 있지 않은 VM 목록", want), ("VMware Tools 안 깔린 VM 중 전원 켜진 것만", on)):
            out = ask(q)
            self.assertIn(f"중 {len(some)}대가 해당합니다", out["headline"], q)
            self.assertLessEqual(set(names(out)), set(some), q)
        for q in ("VMware Tools 안 깔린 VM 빼고 보여줘", "tools 버전 오래되거나 안 깔린 VM", "Tools 구버전 또는 안 깔린 VM"):
            self.assertNotIn(f"{len(want)}대가 해당", str(ask(q).get("headline")), q)
        two = ask("Tools 안 깔린 VM 이랑 꺼진 VM 목록")["headline"]             # two lists: the first one, and which was left
        self.assertTrue(two.startswith("'Tools 안 깔린 VM' 만 답했습니다. '꺼진 VM' 은(는) 따로"), two)

    def test_of_one_vm(self):
        self.assertIn("MAC: 00:50:56", ask("bvx-testvm01 MAC 주소 알려줘")["headline"])
        self.assertIn("vmxnet3", ask("bvx-testvm01 네트워크 어댑터 종류가 뭐야?")["headline"])
        self.assertIn("켜져 있습니다", ask("bvx-testvm01 부팅한 지 얼마나 됐어?")["headline"])
        self.assertIn("메모리 예약이 걸려 있지 않습니다(0 MB)", ask("bvx-testvm01 메모리 예약 걸려 있어?")["headline"])
        self.assertIn("VM 폴더 'batch-01' 에 있습니다", ask("bvx-testvm01 어느 폴더에 있어?")["headline"])
        self.assertIn("예약이 512 MB 걸려", A.reservation_line("a", "memory", {"mem_reservation_MB": 512, "mem_limit_MB": -1}))
        self.assertIn("읽지 못했습니다", A.reservation_line("a", "memory", {}))
        for q in ("bvx-testvm01 MAC 주소 바꿔줘", "bvx-testvm01 부팅 순서", "bvx-testvm01 메모리 예약 설정 방법", "메모리 예약이 걸린 VM 목록", "bvx-testvm01 폴더 옮기는 방법", "폴더 목록 보여줘", "bvx-testvm01 네트워크 상태"):
            self.assertEqual((A.page_first(q), A.reservation_of(q)[0], A.folder_of(q), A.known_as(q)), ("", "", "", None), q)

    def test_two_vms_side_by_side(self):
        out = ask("bvx-testvm01 과 bvx-testvm02 사양 비교해줘")
        self.assertEqual(names(out), ["bvx-testvm01", "bvx-testvm02"])
        self.assertIn("bvx-testvm02 쪽이 더 크게 잡혀 있습니다 (CPU 6 대 4, 메모리 12 대 8 GiB)", out["headline"])
        self.assertEqual(A.compared("VM 사양 비교"), ())
        self.assertNotIn("비교입니다", str(ask("esx08 과 esx09 사양 비교해줘")))

    def test_of_a_host_and_its_vms(self):
        vms = [v for v in D.VMS if v["host"] == "host-1"]
        out = ask("esx09 에 올라간 VM 메모리 할당 합계는?")
        self.assertIn(f"VM {len(vms)}대에 할당된 메모리 합계는 {sum(v['mem_mib'] for v in vms) / 1024:g} GiB", out["headline"])
        self.assertIn(f"{sum(v['cpu'] for v in vms)} vCPU", ask("esx09 VM vCPU 합계")["headline"])
        self.assertIn("VM 이 가장 적은 호스트는", ask("VM 이 가장 적게 올라간 호스트는?")["headline"])
        table = "| host | VM 수 |\n|---|---|\n| esx11 | 43 |\n| esx10 | 19 |"
        self.assertTrue(A.host_with(table, "fewest").startswith("VM 이 가장 적은 호스트는 esx10 입니다(19대)."))
        self.assertEqual(A.host_with(table, "most"), "VM 이 가장 많은 호스트는 esx11 입니다(43대).")

    def test_the_sum_leaves_templates_out_and_says_what_was_not_read(self):
        class Some(Lab):
            async def collect(self, kind, properties):
                rows = await super().collect(kind, properties)
                return [dict(r, **{"config.template": r["name"] == "bvx-testvm01"}) for r in rows] if "config.hardware.memoryMB" in properties else rows

        class Unread(Lab):
            async def collect(self, kind, properties):
                rows = await super().collect(kind, properties)
                return [dict(r, **{"config.hardware.memoryMB": None}) for r in rows] if "config.hardware.memoryMB" in properties else rows
        vms = [v for v in D.VMS if v["host"] == "host-1" and v["name"] != "bvx-testvm01"]
        self.assertIn(f"VM {len(vms)}대에 할당된 메모리 합계는 {sum(v['mem_mib'] for v in vms) / 1024:g} GiB", ask("esx09 VM 메모리 합계", vim=Some, name="esx09.rainbow.lab")["headline"])
        said = ask("esx09 VM 메모리 합계", vim=Unread)["headline"]
        self.assertIn("크기를 읽지 못해 합계를 낼 수 없습니다", said)
        self.assertNotIn("0 GiB", said)

    def test_a_trunk_carries_its_last_vlan(self):
        for q, n in (("VLAN 200 포트그룹", 2), ("VLAN 201 포트그룹", 1), ("VLAN 100 포트그룹", 2), ("VLAN 99 포트그룹", 1)):
            self.assertIn(f"드는 트렁크 포트그룹이 {n}개", ask(q)["headline"], q)

    def test_a_top_that_did_not_fit(self):
        out = ask("디스크 할당 용량 큰 VM 상위 10개", cap=1500)
        self.assertLess(len(names(out)), 10)
        self.assertIn(f"응답 크기 때문에 {len(names(out))}대만 표시했습니다", out["headline"])
        self.assertNotIn("뿐이라", out["headline"])

    def test_who_did_it(self):
        out = ask("오늘 전원 꺼진 VM 누가 껐어?")
        self.assertIn("'오늘' 은(는) 조건으로 적용하지 않았습니다", out["headline"])
        self.assertIn(A.WHO_LINE, out["headline"])
        self.assertIsNone(A.known_as("오늘 꺼진 VM 원인"))

    def test_read_off_the_table(self):
        for q, line in (("HA 꺼진 클러스터 있어?", "HA 가 꺼진 클러스터는 없습니다(2개 확인)."), ("DRS 꺼진 클러스터 있어?", "DRS 가 꺼진 클러스터는 mgmt-cluster 입니다(2개 중 1개)."), ("MTU 1500 인 분산 스위치 있어?", "MTU 1500 인 분산 스위치는 없습니다("),
                        ("데이터스토어 여유 공간 합계 TB 로 알려줘", "데이터스토어 6개의 여유 공간 합계는 약 23.1 TiB 입니다.")):
            self.assertTrue(ask(q)["headline"].startswith(line), q)
        self.assertEqual(A.over_the_table("ha:꺼진", "| name | ha |\n|---|---|\n| a |  |"), "")
        self.assertIn("192.168.120.10", str(ask("vMotion 용 vmkernel IP 를 호스트별로 보여줘")["data"]))


class TestTheSecondSweep(unittest.TestCase):
    """158, 12-29: what each of these said before is in docs/changes/2026-12-29-dev-b-s2-vc.md."""
    LINK = ("네트워크 연결 끊긴 VM 찾아줘", "네트워크 연결 안 된 VM 있어?", "네트워크 안 붙은 VM", "네트워크 어댑터 끊어진 VM 목록")
    TWICE = ("IP 충돌 나는 VM 있어?", "IP 중복된 VM 있어?", "같은 IP 쓰는 VM 있어?", "IP 겹치는 VM")

    def test_a_table_that_was_not_cut_says_so(self):
        for q, said in [*((q, "어댑터가 연결돼 있는지가 없습니다") for q in self.LINK), *((q, "골라내지 않았습니다") for q in self.TWICE)]:
            out = ask(q)
            self.assertIn("조건으로 적용하지 않았습니다", out["headline"], q)
            self.assertIn(said, out["headline"], q)
            self.assertEqual(len(names(out)), 15, q)                       # the list itself stays
            for cap in (1000, 1500):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, q)

    def test_no_false_note_on_a_table_that_was_cut(self):
        for q in ("pg-vlan-101 에 붙은 VM", "VM 네트워크 목록", "VM IP 목록", "IP 가 10.50.0.1 인 VM", "IP 없는 VM 목록", "네트워크 연결된 VM", "IP 안 겹치는 VM", "IP 충돌 원인", "IP 충돌 해결 방법"):
            self.assertEqual(A.over_a_list(q, "vm_guest") + A.over_a_list(q, "vm_network"), "", q)

    def test_two_lists_are_not_one_condition(self):
        for q, a, b in (("꺼진 VM 이랑 스냅샷 있는 VM", "꺼진 VM", "스냅샷 있는 VM"), ("스냅샷 있는 VM 이랑 꺼진 VM 알려줘", "스냅샷 있는 VM", "꺼진 VM"),
                        ("IP 없는 VM 이랑 꺼진 VM", "IP 없는 VM", "꺼진 VM"), ("꺼진 VM 하고 Tools 안 도는 VM", "꺼진 VM", "Tools 안 도는 VM")):
            out = ask(q)
            self.assertTrue(out["headline"].startswith(f"'{a}' 만 답했습니다. '{b}' 은(는) 따로 물어 주세요."), (q, out["headline"]))
            self.assertEqual(out["data"], ask(f"{a} 목록 보여줘")["data"], q)
            self.assertEqual(out["next"][0], f"{b} 보여줘", q)
        for q in ("스냅샷 있는 꺼진 VM", "꺼져 있고 스냅샷 있는 VM", "켜진 VM 과 꺼진 VM 몇 대야?", "꺼진 VM 이랑 호스트 목록", "꺼진 VM 말고 스냅샷 있는 VM", "꺼진 VM 과 꺼진 VM"):
            self.assertEqual(A.two_lists(q), ("", ""), q)

    def test_there_and_the_service_engines(self):
        for q in ("거기 VM 뭐 있어?", "그 안에 VM 은?", "그 안에 VM 목록"):
            out = ask("esx08 정보", q)
            self.assertIn("어디인지 정할 수 없어 전체 VM 의 목록입니다", out["headline"], q)
        self.assertIn("'SE' 은(는) 조건으로 적용하지 않았습니다", ask("SE VM 정보")["headline"])
        for q in ("여기 VM 목록", "VM 목록", "거기 호스트는?", "거기 VM 느려", "use VM 정보"):
            self.assertEqual(A.over_a_list(q, ""), "", q)

    def test_the_datastore_spelled_another_way(self):
        for q in ("데이타스토어 용량 알려주세요", "데이타스토어 목록", "데이타 스토어 목록"):
            self.assertEqual(ask(q)["data"], ask("데이터스토어 목록 보여줘")["data"], q)
        for q in ("데이타스토어-01 정보", "my-데이타스토어 정보", "데이타 확인"):
            self.assertEqual(A.spelled(q), q)

    def test_ha_and_drs_of_the_clusters(self):
        for q in ("HA 켜져 있어?", "HA 상태", "vSphere HA 켜져 있나요?"):
            self.assertTrue(ask(q)["headline"].startswith("HA 는 클러스터 2개 모두 켜져 있습니다(mgmt-cluster, rainbow-cluster)."), q)
        for q in ("DRS 상태 알려줘", "DRS 켜져 있어?"):
            self.assertTrue(ask(q)["headline"].startswith("DRS 는 rainbow-cluster 에서 켜져 있고, mgmt-cluster 에서 꺼져 있습니다."), q)
        self.assertEqual(A.cluster_state_line("ha", "| name | ha |\n|---|---|\n| a | on |\n| b |  |"), "")
        for q in ("HA 설정 방법", "HA 켜는 방법", "HA 왜 꺼져 있어?", "HA 설정", "DRS 규칙", "NSX HA 상태", "HA 꺼도 돼?", "HA 꺼진 클러스터 있어?", "DRS 이력"):
            known = A.known_as(q)
            self.assertFalse(known and known.kind.startswith("state:"), q)

    def test_where_a_vm_is(self):
        for q in ("bvx-testvm01 어디 있어?", "bvx-testvm01 어디에 있어?", "bvx-testvm01 VM 은 지금 어디 있나요?"):
            self.assertEqual(ask(q)["headline"], "bvx-testvm01 은(는) esx09.rainbow.lab 에 있습니다.", q)
        self.assertIn("esx09.rainbow.lab", ask("bvx-testvm01 위치 알려줘")["headline"])
        self.assertEqual(ask("esx08 어디 있어?").get("error"), "no_match")       # no VM: as before
        for q in ("bvx-testvm01 로그 어디 있어?", "bvx-testvm01 어디로 옮겨?", "설정 어디 있어?"):
            self.assertEqual(A.where_of(q), ("", ""), q)

    def test_what_is_not_read(self):
        for q in ("bvx-testvm01 백업 돼 있어?", "bvx-testvm01 백업 됐어?", "bvx-testvm01 백업 상태"):
            out = ask(q)
            self.assertTrue(out["headline"].startswith("백업돼 있는지는 이 서버가 읽지 않습니다"), q)
            self.assertIn("esx09.rainbow.lab", out["headline"], q)          # its sizes still
        self.assertTrue(str(ask("esx08 백업 돼 있어?").get("headline")).startswith("백업돼 있는지는 이 서버가 읽지 않습니다"))
        for q in ("vCenter 백업 설정돼 있어?", "vCenter 백업 상태", "NSX 백업 됐어?", "bvx-testvm01 백업 방법", "백업 안 된 VM", "bvx-testvm01 백업해줘"):
            self.assertEqual(A.backed_up(q), "", q)
        self.assertIn("DRS 권장 사항은 이 서버가 읽지 않아", ask("DRS 권장사항 있어?")["headline"])
        self.assertIn("주요 이슈 정리해줘", ask("일일 점검 항목 돌려줘")["headline"])
        for q in ("DRS 권장사항 적용 방법", "DRS 권장사항이 안 나와", "일일 점검 항목 알려줘", "일일 점검 방법", "esx08 점검해줘", "점검 해줘"):
            self.assertEqual(A.not_read(q), "", q)

    def test_the_memory_of_that_host(self):
        page = ask("esx08 정보")
        for q in ("그 호스트 메모리는?", "이 호스트 메모리 얼마야?", "그 호스트 CPU는?"):
            out = ask("esx08 정보", q)
            self.assertEqual(out["headline"], page["headline"], q)
            self.assertIn("직전에 다룬 esx08", out["assumed"], q)
        for q in ("그 호스트 메모리 사용률은?", "그 호스트 메모리 많이 쓰는 VM", "그 호스트 메모리 추가해줘", "그 호스트 메모리 오류"):
            self.assertFalse(A.host_size(q), q)

    def test_that_vm_after_a_list_of_several(self):
        for listed in ("VM 목록 보여줘", "esx08 VM 목록", "pg-vlan-101 에 붙은 VM"):
            for q in ("그 VM 사양", "그 VM 정보", "그 VM 스냅샷 있어?", "이 VM IP 뭐야?"):
                for cap in (1000, 1500, 2800):
                    out, plain = ask("bvx-testvm01 정보", listed, q, cap=cap), ask("bvx-testvm01 정보", q, cap=cap)
                    self.assertTrue(str(out.get("reply") or out["headline"]).startswith("앞의 목록이 아니라 그 전에 다룬 VM bvx-testvm01 (으)로 읽었습니다."), (listed, q, cap))
                    self.assertTrue(out["headline"].startswith("앞의 목록이 아니라"), (listed, q, cap))
                    self.assertEqual((out["resolved_name"], out.get("data")), ("bvx-testvm01", plain.get("data")), (listed, q, cap))
                    self.assertLessEqual(wire_len(out), max(cap, wire_len(plain)), (listed, q))
        # Said once: the VM is what is on screen from then on.
        self.assertNotIn("앞의 목록이 아니라", ask("bvx-testvm01 정보", "VM 목록 보여줘", "그 VM 사양", "그 VM 정보").get("headline", ""))

    def test_that_vm_is_still_the_one_before(self):
        whole = ask("bvx-testvm01 정보", "그 VM 사양")["headline"]
        for between in (("데이터스토어 목록 보여줘",), ("esx08 정보",), ("꺼진 VM 몇 대야?",), ("VM 목록 보여줘", "bvx-testvm01 스냅샷 있어?"), ("VM 목록 보여줘", "bvx-testvm01 정보")):
            self.assertEqual(ask("bvx-testvm01 정보", *between, "그 VM 사양")["headline"], whole, between)


class TestDatastores(unittest.TestCase):
    def test_the_order(self):
        """The id column `datastore` was what "데이터스토어 용량 큰 순으로" sorted by."""
        self.assertEqual(names(ask("데이터스토어 용량 큰 순으로 보여줘"))[0], "rainbow-sr00-ds-00")
        self.assertEqual(names(ask("데이터스토어 여유 공간 많은 순"))[:2], ["rainbow-sr00-ds-00", "rainbow-sr03-ds-03"])
        self.assertEqual(names(ask("데이터스토어 여유 적은 순"))[0], "rainbow-sr01-ds-01")

    def test_which_are_one_hosts_own(self):
        out = ask("로컬 데이터스토어 빼고 용량 큰 순으로 보여줘")
        self.assertEqual(set(names(out)), {"rainbow-sr00-ds-00", "rainbow-sr03-ds-03", "rainbow-sr05-ds-05"})
        self.assertEqual(names(out)[0], "rainbow-sr00-ds-00")
        self.assertIn("데이터스토어를 뺐습니다. 1개는 연결된 호스트를 읽지 못했습니다.", out["headline"])
        self.assertEqual(set(names(ask("esx08 에서만 쓰는 로컬 데이터스토어 목록"))), {"rainbow-sr01-ds-01", "rainbow-sr04-ds-04"})
        self.assertEqual(len(names(ask("로컬 데이터스토어 목록"))), 3)
        self.assertIn("'로컬' 은(는) 조건으로 적용하지 않았습니다", ask("로컬 데이터스토어 빼고 보여줘", vim=D.Vim)["headline"])

    def test_the_whole_sentence_says_local(self):
        every = set(Lab.MOUNTS)
        for q in ("로컬 데이터스토어 포함 전체 데이터스토어 목록", "로컬 데이터스토어랑 공유 데이터스토어 다 보여줘", "로컬 데이터스토어와 vSAN 데이터스토어 용량", "로컬 데이터스토어인지 공유인지 구분해서 데이터스토어 보여줘", "데이터스토어 목록 로컬 디스크 포함",
                  "로컬 데이터스토어도 포함해서 보여줘", "로컬 데이터스토어 말고 공유 데이터스토어 목록", "로컬 데이터스토어 안 쓰는 것 빼고", "로컬 데이터스토어 아닌지 확인해줘"):
            self.assertIsNone(A.local_asked(q), q)
            out = ask(q)
            self.assertTrue("table" not in (out.get("data") or {}) or set(names(out)) == every, q)
        for q, hosts in (("로컬 데이터스토어 사용률 높은 순", ()), ("로컬 데이터스토어 여유 적은 순 2개", ()), ("로컬 데이터스토어 몇 개야?", ()), ("로컬 데이터스토어 중 여유 100GB 이하", ()), ("esx08 esx09 로컬 데이터스토어 보여줘", ("esx08", "esx09")),
                         ("esx08이랑 esx09의 로컬 데이터스토어", ("esx08", "esx09")), ("로컬 데이터스토어를 제외하고 용량 큰 순으로 보여줘", ()), ("로컬 데이터스토어가 아닌 것만", ())):
            self.assertEqual(A.local_asked(q), A.Local("제외" in q or "아닌" in q, hosts), q)

    def test_whose_local_ones(self):
        out = ask("esx08 esx09 로컬 데이터스토어 보여줘")
        self.assertEqual(set(names(out)), {"rainbow-sr01-ds-01", "rainbow-sr02-ds-02", "rainbow-sr04-ds-04"})
        self.assertIn("esx08, esx09 의 로컬", out["headline"])
        self.assertEqual(set(Lab.MOUNTS) - set(names(ask("esx08 로컬 데이터스토어 빼고 보여줘"))), {"rainbow-sr01-ds-01", "rainbow-sr04-ds-04"})
        self.assertIn("이름이 'esx99' 인 호스트를 찾지 못했습니다(호스트 4대 확인).", ask("esx99 로컬 데이터스토어 보여줘")["headline"])
        out = ask("esx09 esx99 로컬 데이터스토어")
        self.assertEqual(names(out), ["rainbow-sr02-ds-02"])
        self.assertIn("'esx99'", out["headline"])

    def test_two_datastores_of_one_name(self):
        rows = [{"datastore": "datastore-1", "name": "ds"}, {"datastore": "datastore-2", "name": "ds"}]

        class Two(D.Vim):
            async def collect(self, kind, properties):
                return [{"name": "ds", "_moid": f"datastore-{i}", "host": [types.SimpleNamespace(key=D.Ref(h)) for h in at]} for i, at in ((1, ("host-0",)), (2, ("host-0", "host-1")))]
        svc = D.build(2800)
        svc.vim = Two()
        self.assertEqual(asyncio.run(svc._by_reach(rows, A.Local(False)))[0], rows[:1])
        self.assertEqual(asyncio.run(svc._by_reach([{"name": "ds"}], A.Local(False)))[0], [{"name": "ds"}])       # which of them is not known

    def test_the_total_is_of_all(self):
        for more in ({}, {"sort": "free_space desc", "top": 3}):
            for cap in (1500, 2800):
                out = ask("데이터스토어 여유 공간 합계 TB 로 알려줘", cap=cap, **more)
                self.assertTrue(out["headline"].startswith("데이터스토어 6개의 여유 공간 합계는 약 23.1 TiB 입니다."), (more, cap, out["headline"]))
        rows = [{"free_GB": 512.0}, {"free_space": 512 * 1024 ** 3}, {"name": "x"}]
        self.assertEqual(A.free_total(rows, "데이터스토어 여유 공간 합계"), "데이터스토어 2개의 여유 공간 합계는 약 1.0 TiB 입니다. 1개는 여유 공간을 읽지 못해 합계에 없습니다.")
        self.assertEqual(A.free_total(rows, "데이터스토어 여유 공간"), "")

    def test_the_cap(self):
        for q in ("SSH 켜진 호스트", "최근 24시간 실패한 작업만 보여줘", "로컬 데이터스토어 빼고 용량 큰 순으로 보여줘", "bvx-testvm01 과 bvx-testvm02 사양 비교해줘", "VLAN 트렁크로 된 포트그룹 목록", "esx08 한 대 빠져도 rainbow-cluster 메모리 버틸 수 있어?"):
            for cap in (1500, 2000):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (q, cap))


class TestTheHeadingsOfTheServer(unittest.TestCase):
    """The answer's table is headed "이름 · HA · DRS" where the headings are translated (159, 12-29): the readers of it looked for "name" and "ha"."""

    def test_a_translated_table_is_read(self):
        table = "| 이름 | 호스트 수 | DRS | HA | 상태 |\n|---|---|---|---|---|\n| ks-mgmt-cl01 | 4 | on | off | red |"
        self.assertEqual(A.cluster_state_line("ha", table), "HA 는 클러스터 1개 꺼져 있습니다(ks-mgmt-cl01).")
        self.assertEqual(A.cluster_state_line("drs", table), "DRS 는 클러스터 1개 켜져 있습니다(ks-mgmt-cl01).")
        self.assertIn("HA 가 꺼진 클러스터는 ks-mgmt-cl01 입니다", A.over_the_table("ha", table))
        self.assertIn("MTU 1500 인 분산 스위치는 없습니다", A.over_the_table("mtu:1500", "| 이름 | MTU |\n|---|---|\n| vds01 | 9000 |"))

    def test_a_sizing_table_is_for_a_deployment(self):
        from types import SimpleNamespace as N
        from vcenter_mcp.spec_index import a_sizing_table_unasked as unasked
        size, info = N(full_path="/api/vcenter/deployment/size"), N(full_path="/api/vcenter/namespace-management/cluster-size-info")
        for q in ("vsan01 용량", "bay8 용량", "bvxmcp 정보", "용량 정보"):
            self.assertTrue(unasked(size, q) and unasked(info, q), q)
        for q in ("vCenter 배포 크기", "deployment sizes", "Supervisor 크기 정보", "vcsa 용량", "네임스페이스 클러스터 크기"):
            self.assertFalse(unasked(size, q) or unasked(info, q), q)
        self.assertFalse(unasked(N(full_path="/api/vcenter/datastore"), "vsan01 용량"))


if __name__ == "__main__":
    unittest.main()
