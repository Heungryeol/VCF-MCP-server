"""The second sweep of 12-29 on vCenter: sums that were not made, a bound in GB that was not applied, an order the wrong way round.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1229_sums
The numbers beside the sentences are docs/KOREAN-PHRASING-CHECKLIST.md's.
"""
import time
import types
import unittest

import demo_dryrun as D
from test_sweep_1229_vcenter import Lab, ask, names
from vcenter_mcp import asked_plainly as A


class Two(Lab):
    """Two clusters of two hosts, a template, a host with fewer cores and lost, and a host of no cluster where asked for."""
    AT = {"host-0": "rainbow-cluster", "host-1": "rainbow-cluster", "host-2": "mgmt-cluster", "host-3": "mgmt-cluster"}
    CORES = {"host-3": 32}
    LOST = ("host-3",)

    async def collect_map(self, kind, properties):
        got = await super().collect_map(kind, properties)
        if kind == "HostSystem" and "hardware.cpuInfo" in properties:
            for moid, h in got.items():
                h["_cluster"] = self.AT.get(moid, h["name"])
                h["hardware.cpuInfo"] = types.SimpleNamespace(numCpuCores=self.CORES.get(moid, 64))
                h["runtime.connectionState"] = "disconnected" if moid in self.LOST else "connected"
        return got

    async def collect(self, kind, properties):
        rows = await super().collect(kind, properties)
        if kind == "VirtualMachine" and "config.template" in properties:
            for r in rows:
                r["config.template"] = r["name"] == "bvx-testvm01"
        return rows


def vms(*hosts, on=False, but=("bvx-testvm01",)):
    return [v for v in D.VMS if (not hosts or v["host"] in hosts) and v["name"] not in but and (not on or v["power"] == "POWERED_ON")]


def gib(rows):
    return f"{sum(v['mem_mib'] for v in rows) / 1024:,.1f}".removesuffix(".0") + " GiB"


def cpus(rows):
    return sum(v["cpu"] for v in rows)


def said(q, **more):
    return str(ask(q, vim=Two, **more).get("headline"))


class TestSums(unittest.TestCase):
    def test_every_vm(self):
        all_, on = vms(), vms(on=True)
        for q in ("VM 총 메모리", "VM 총 메모리는 얼마야?", "전체 VM 메모리 합계", "모든 VM에 할당된 메모리 총합", "가상머신 메모리 총량 알려줘", "vCenter 의 VM 총 메모리 보여줘", "VM들 메모리 합"):      # 2, 3, 5, 9
            line = said(q)
            self.assertIn(f"전체 VM {len(all_)}대에 할당된 메모리 합계는 {gib(all_)} 입니다. 꺼진 VM 도 센 값이고, 켜진 VM {len(on)}대만은 {gib(on)} 입니다. 템플릿 1대는 뺐습니다.", line, q)
        for q in ("총 vCPU", "VM 총 vCPU", "총 vCPU 몇 개야?", "VM vCPU 합계", "VM 총 CPU"):
            self.assertIn(f"vCPU 합계는 {cpus(all_)}개입니다. 꺼진 VM 도 센 값이고, 켜진 VM {len(on)}대만은 {cpus(on)}개입니다.", said(q), q)
        self.assertIn(f"켜진 VM {len(on)}대에 할당된 메모리 합계는 {gib(on)} 입니다.", said("켜진 VM 총 메모리"))
        off = [v for v in all_ if v["power"] == "POWERED_OFF"]
        for q, line in (("꺼진 VM 메모리 합계", f"꺼진 VM {len(off)}대에 할당된 메모리 합계는 {gib(off)} 입니다."), ("꺼져 있는 VM 총 메모리", f"꺼진 VM {len(off)}대에"), ("켜져 있는 VM 총 메모리", f"켜진 VM {len(on)}대에")):
            self.assertIn(line, said(q), q)

    def test_hosts_and_clusters(self):
        for q in ("호스트 총 메모리", "모든 호스트의 물리 메모리 합계", "ESXi 호스트 총 메모리 얼마야?"):
            self.assertIn("호스트 4대의 물리 메모리 합계는 2,048 GiB 입니다.", said(q), q)
        self.assertIn("연결이 끊긴 호스트 1대도 넣은 값입니다.", said("호스트 총 메모리"))
        self.assertIn("물리 CPU 코어 합계는 224개입니다.", said("호스트 총 CPU 코어"))
        for q in ("클러스터 총 메모리", "클러스터 메모리 합계 알려줘"):
            self.assertIn("클러스터 2개의 호스트 4대의 물리 메모리 합계는 2,048 GiB 입니다 (mgmt-cluster 1,024 GiB·호스트 2대, rainbow-cluster 1,024 GiB·호스트 2대).", said(q), q)
        self.assertIn("mgmt-cluster 클러스터의 호스트 2대의 물리 메모리 합계는 1,024 GiB 입니다.", said("mgmt-cluster 총 메모리"))
        self.assertIn("mgmt-cluster 클러스터의 호스트 2대", said("mgmt-cluster 클러스터 총 메모리", name="mgmt-cluster"))
        self.assertIn("esx10.rainbow.lab 호스트의 물리 메모리", said("esx10 총 메모리"))
        here = vms("host-2", "host-3")
        self.assertIn(f"mgmt-cluster 에 있는 VM {len(here)}대에 할당된 메모리 합계는 {gib(here)}", said("mgmt-cluster VM 총 메모리"))
        self.assertIn(f"mgmt-cluster 에 있는 VM {len(here)}대에 할당된 vCPU 합계는 {cpus(here)}개", said("클러스터 총 vCPU"))

    def test_a_host_of_no_cluster_is_in_no_cluster(self):
        class Alone(Two):
            AT = {k: v for k, v in Two.AT.items() if k != "host-0"}           # vCenter gives it a compute resource of its own name
        def line(q, **more):
            return ask(q, vim=Alone, **more)["headline"]
        self.assertIn("클러스터 2개의 호스트 3대의 물리 메모리 합계는 1,536 GiB 입니다 (mgmt-cluster 1,024 GiB·호스트 2대, rainbow-cluster 512 GiB·호스트 1대).", line("클러스터 총 메모리"))
        self.assertIn("호스트 4대의 물리 메모리 합계는 2,048 GiB", line("호스트 총 메모리"))

    def test_a_name_of_two_or_of_another_is_not_summed(self):
        class Twins(Two):
            async def collect_map(self, kind, properties):
                got = await super().collect_map(kind, properties)
                if kind == "HostSystem" and "hardware.cpuInfo" in properties:
                    got["host-9"] = dict(got["host-2"], name="esx10.other.lab")
                return got
        for q in ("esx10 총 메모리", "esx10 vCPU 오버커밋 비율"):
            self.assertNotRegex(str(ask(q, vim=Twins).get("headline")), "합계|배입니다", q)
        self.assertIn("512 GiB", said("esx10 총 메모리", name="esx10.rainbow.lab"))
        self.assertNotIn("합계", said("esx10 총 메모리", name="esx09"))

    def test_more_clusters_than_are_said(self):
        class Many(Two):
            async def collect_map(self, kind, properties):
                got = await super().collect_map(kind, properties)
                if kind == "HostSystem" and "hardware.cpuInfo" in properties:
                    return {f"host-{i}": dict(got["host-2"], name=f"h{i:02d}.lab", _cluster=f"cl{i:02d}") for i in range(10)}
                return got
        for q in ("클러스터 총 vCPU", "클러스터 vCPU 합이 물리 코어 대비 몇 배"):
            line = ask(q, vim=Many)["headline"]
            self.assertIn("나머지 클러스터 2개는 이름을 붙여 물어 주세요.", line, q)
            self.assertNotIn("cl08", line, q)
        self.assertNotIn("나머지 클러스터", said("클러스터 총 vCPU"))

    def test_a_size_not_read_is_said(self):
        class Unread(Two):
            async def collect_map(self, kind, properties):
                got = await super().collect_map(kind, properties)
                for h in list(got.values())[:1] if "hardware.cpuInfo" in properties else ():
                    h.pop("hardware.memorySize"), h.pop("hardware.cpuInfo")
                return got

        line = ask("호스트 총 메모리", vim=Unread)["headline"]
        self.assertIn("1,536 GiB", line)
        self.assertIn("호스트 1대는 크기를 읽지 못해 합계에 없습니다.", line)
        self.assertIn("물리 코어 수를 읽지 못해 몇 배인지 계산할 수 없습니다", ask("클러스터 vCPU 합이 물리 코어 대비 몇 배", vim=Unread)["headline"])

    def test_vcpus_against_cores(self):
        here, on = vms("host-2"), vms("host-2", on=True)
        host = next(h["name"] for h in D.HOSTS if h["moid"] == "host-2")
        short = host.split(".")[0]
        def times(n, cores):
            return f"{n / cores:.2f}".rstrip("0").rstrip(".") + "배"
        want = f"{host} 에 있는 VM {len(here)}대의 vCPU 합계 {cpus(here)}개는 물리 코어 64개의 {times(cpus(here), 64)}입니다(켜진 VM {len(on)}대만은 {cpus(on)}개, {times(cpus(on), 64)})."
        for q in ("{} 에 있는 VM 들 vCPU 합이 물리 코어 대비 몇 배", "{} 에 있는 VM들 vCPU 합이 물리 코어의 몇 배야?", "{} vCPU 오버커밋 비율", "{} 호스트의 vCPU 오버 커밋 비율은?", "{} vCPU 대 물리 코어 비율 알려줘", "{} VM vCPU 합계가 코어 수 대비 몇 배인가요?"):
            self.assertIn(want, said(q.format(short)), q)
        self.assertIn(want, said("VM vCPU 합이 물리 코어 대비 몇 배", name=short))
        mgmt = vms("host-2", "host-3")
        line = f"mgmt-cluster 에 있는 VM {len(mgmt)}대의 vCPU 합계 {cpus(mgmt)}개는 물리 코어 96개의 {times(cpus(mgmt), 96)}입니다"
        for q in ("mgmt-cluster 클러스터에 있는 VM vCPU 합이 물리 코어 대비 몇 배", "mgmt-cluster vCPU 오버커밋 비율", "클러스터 vCPU 합이 물리 코어 대비 몇 배"):
            self.assertIn(line, said(q), q)
        self.assertIn("연결이 끊긴 호스트 1대의 코어도 넣은 값입니다.", said("mgmt-cluster vCPU 오버커밋 비율"))
        self.assertNotIn("끊긴", said("rainbow-cluster vCPU 오버커밋 비율"))
        self.assertIn("rainbow-cluster 에 있는 VM", said("클러스터 vCPU 합이 물리 코어 대비 몇 배"))

    def test_other_sentences_are_not_sums(self):
        for q in ("VM 총 메모리 말고 디스크", "켜진 VM 빼고 총 메모리", "VM 총 메모리 늘리는 방법", "VM 총 메모리 사용량", "호스트 총 메모리 사용률", "총 메모리 큰 VM", "VM 메모리", "VM 메모리 목록", "호스트 메모리",            # 1, 4, 5
                  "VM 전체 메모리 보여줘", "어제 VM 총 메모리", "지난주 호스트 총 메모리", "VM별 총 메모리", "호스트별 VM 메모리 합계", "클러스터별 총 메모리", "호스트별 vCPU 오버커밋 비율", "총 메모리", "총 메모리 100GB 이상 VM",      # 6, 7
                  "vCPU 오버커밋 설정 방법", "vCPU 오버커밋이 뭐야", "vCPU 오버커밋 권장 비율", "esx10 vCPU 줄이면 물리 코어 대비 몇 배", "esx10 이랑 esx09 총 메모리", "VM 총 몇 대야?", "VM 총 메모리랑 디스크", "리눅스 VM 총 메모리", "클러스터 총 CPU 용량", "호스트 총 CPU 용량",   # 12, 14; in GHz
                  "how much memory in total", "", None):
            self.assertIsNone(A.sum_asked(q), q)
        for q in ("bvx-testvm02 총 메모리", "no-such-01 총 메모리", "no-such-01 vCPU 오버커밋 비율"):                                                   # 8: neither a host nor a cluster
            self.assertNotIn("합계", said(q), q)

    def test_a_row_each(self):
        def rows(q, **more):
            out = ask(q, vim=more.pop("vim", Two), **more)
            return out["headline"], [[c.strip() for c in r.strip("| ").split("|")] for r in out["data"]["table"].splitlines()[2:]]
        by = {h["name"]: vms(h["moid"]) for h in D.HOSTS}
        for q in ("호스트별 vCPU 오버커밋", "호스트별 vCPU 오버커밋 비율 보여줘", "호스트별로 vCPU 합이 물리 코어 대비 몇 배"):
            line, got = rows(q)
            self.assertEqual({r[0]: (int(r[1]), int(r[2])) for r in got}, {n: (len(v), cpus(v)) for n, v in by.items()}, q)
            self.assertTrue(all(abs(float(r[4]) - int(r[2]) / int(r[3])) < 0.01 for r in got), got)
            self.assertEqual([float(r[4]) for r in got], sorted((float(r[4]) for r in got), reverse=True), q)
            self.assertIn("연결이 끊긴 호스트 1대도 넣은 값입니다.", line)
        self.assertEqual(rows("클러스터별 총 메모리")[1], [["mgmt-cluster", "2", "1,024"], ["rainbow-cluster", "2", "1,024"]])
        self.assertEqual(sorted(r[1] for r in rows("호스트별 총 CPU 코어")[1]), ["32", "64", "64", "64"])
        line, got = rows("호스트별 VM 메모리 합계")
        self.assertEqual({r[0]: r[2] + " GiB" for r in got}, {n: gib(v) for n, v in by.items()})
        self.assertNotIn("끊긴", line)                       # what its VMs were given is no figure of the host
        self.assertIn("끊긴 호스트 1대", rows("호스트별 총 메모리")[0])
        self.assertNotIn("물리 메모리", str(ask("호스트별 총 메모리", vim=Two, name="esx08").get("headline")))
        self.assertEqual({r[0]: int(r[2]) for r in rows("클러스터별 총 vCPU")[1]}, {"mgmt-cluster": cpus(vms("host-2", "host-3")), "rainbow-cluster": cpus(vms("host-0", "host-1"))})

        class Unread(Two):
            async def collect_map(self, kind, properties):
                got = await super().collect_map(kind, properties)
                if "hardware.cpuInfo" in properties:
                    got["host-0"].pop("hardware.cpuInfo")
                return got
        line, got = rows("호스트별 vCPU 오버커밋", vim=Unread)
        self.assertEqual((got[-1][3], got[-1][4]), ("-", "-"))
        self.assertIn("'-' 는 읽지 못한 값입니다(1줄).", line)
        line, got = rows("호스트별 총 메모리", cap=960)
        self.assertLess(len(got), 4)
        self.assertIn(f"길이 때문에 앞의 {len(got)}줄만 보였습니다.", line)
        for q in ("호스트별 메모리 사용률", "호스트별 총 메모리 사용량", "호스트별 VM 수", "클러스터별 메모리", "호스트별 vCPU 오버커밋 줄이는 방법", "어제 호스트별 vCPU 오버커밋", "호스트별 vCPU 오버커밋 말고 메모리", "esx08 호스트별 총 메모리", "데이터스토어별 총 용량", "VM별 총 메모리",
                  "호스트별 클러스터 총 메모리", "호스트 총 메모리", "", None):
            self.assertEqual(A.sums_by(q), ("", ""), q)

    def test_a_long_sentence_costs_nothing(self):
        start = time.process_time()
        for q in ("a" * 119, "VM " * 39, "총 " * 59, "a-" * 59, "esx10 의 " * 15, "여유 1" + "0" * 110, " " * 100000):
            A.sum_asked(q), A.room_bound(q), A.order_asked(q), A.sums_by(q), A.not_applied_line(q), A.local_asked(q)
        self.assertLess(time.process_time() - start, 1.0)


class TestDatastores(unittest.TestCase):
    MOST = ["rainbow-sr00-ds-00", "rainbow-sr03-ds-03", "rainbow-sr04-ds-04", "rainbow-sr05-ds-05", "rainbow-sr02-ds-02", "rainbow-sr01-ds-01"]

    def test_the_one_with_room_comes_first(self):
        for q in ("가장 여유 있는 데이터스토어", "제일 여유 있는 데이터스토어 알려줘", "가장 여유로운 데이터스토어", "여유 공간이 가장 넉넉한 데이터스토어", "데이터스토어 중 가장 여유 있는 곳", "가장 여유 있는 데이터 스토어", "여유 있는 데이터스토어 3개",
                  "which datastore has the most free space?"):
            got = names(ask(q))
            self.assertEqual(got, self.MOST[:len(got)], q)
        for q in ("가장 여유 부족한 데이터스토어", "가장 여유 적은 데이터스토어", "datastore with the least free space"):
            self.assertEqual(names(ask(q))[0], self.MOST[-1], q)
        self.assertEqual(names(ask("가장 여유 없는 데이터스토어"))[0], self.MOST[-1])
        for q in ("가장 여유 없는 데이터스토어", "여유 있는 데이터스토어로 옮기는 방법", "여유 있는 데이터스토어 말고", "가장 여유 있는 호스트", "사용률 있는 데이터스토어", "여유 있는 데이터스토어의 VM", "여유 있지 않은 데이터스토어", "어제 가장 여유 있는 데이터스토어"):
            self.assertEqual(A.datastore_order(q), ("", False), q)

    def test_the_local_ones_in_the_order_said(self):
        for q, want in (("가장 여유 있는 로컬 데이터스토어", ["04", "02", "01"]), ("로컬 데이터스토어 중 가장 여유 있는 것", ["04", "02", "01"]), ("로컬 데이터 스토어 중 여유가 가장 많은 곳", ["04", "02", "01"]), ("가장 여유 부족한 로컬 데이터스토어", ["01", "02", "04"]),
                        ("사용률 제일 낮은 로컬 데이터스토어", ["04", "02", "01"]), ("esx09 로컬 데이터스토어 중 가장 여유 있는 것", ["02"])):
            out = ask(q)
            self.assertEqual([n[-2:] for n in names(out)], want, q)
            self.assertIn("데이터스토어만입니다", out["headline"], q)
        for q in ("가장 여유 있는 로컬 데이터스토어 말고", "로컬 데이터스토어 말고 가장 여유 있는 것", "가장 여유 있는 로컬 데이터스토어의 VM", "어제 가장 여유 있는 로컬 데이터스토어", "로컬 데이터스토어", "가장 여유 있는 로컬 디스크", "가장 여유 없는 로컬 데이터스토어"):
            self.assertEqual(A.order_asked(q), ("", False), q)

    def test_two_bounds(self):
        for q, want in (("로컬 데이터스토어 여유 500GB 이상 2TB 이하", ["01", "02"]), ("여유 1TB 이상 2TB 이하 데이터스토어", ["05"]), ("여유 500GB 이상이고 2TB 이하인 로컬 데이터스토어", ["01", "02"]), ("데이터스토어 중 여유 520기가 초과, 1테라 미만", ["02"]),
                        ("용량 1TB 이상 여유 520GB 이하 데이터스토어", ["01"]), ("로컬 데이터스토어 여유 1TB 이상 1.5TB 이하", [])):
            out = ask(q)
            self.assertIn(f"6개 중 {len(want)}개가 해당", out["headline"], q)
            self.assertEqual([n[-2:] for n in names(out)] if want else [], want, q)
        # Not read: not one of them is applied, and it is said.
        for q, what in (("로컬 데이터스토어 여유 1TB 이상 아닌 것 말고", "로컬·용량"), ("여유 1TB 이상 아닌 것 빼고 데이터스토어", "용량"), ("여유 1TB 이상 2TB 이하 빼고 데이터스토어", "용량"), ("데이터스토어 여유 500GB~2TB 사이", "용량"),
                        ("데이터스토어 중 로컬만 여유 1TB 이상", "로컬·용량"), ("여유 1TB 이상 2TB 이하 3TB 미만 데이터스토어", "용량"),
                        ("여유 500GB 이하 2TB 이상 데이터스토어", "용량"), ("여유 1TB 초과 1TB 이하 데이터스토어", "용량")):
            line = ask(q)["headline"]
            self.assertRegex(line, f"문장의 {what} 조건은 읽지 못(?:해|했거나 함께 맞을 수 없어) 적용하지 않았습니다", q)
            self.assertNotIn("해당", line, q)
        for q in ("데이터스토어 목록", "여유 1TB 이상 데이터스토어", "여유 20% 이하 데이터스토어", "데이터스토어 여유 공간 합계 TB 로"):
            self.assertEqual(A.not_applied_line(q), "", q)

    def test_a_share_beside_the_gb(self):
        # Used %: 01 85.8, 02 85.2, 00 78.2, 05 65, 04 40, 03 0. "사용률 50% 이하" beside "여유" was read as room of 50% and less.
        for q, want in (("여유 1TB 이상이고 사용률 50% 이하 데이터스토어", ["04", "03"]), ("사용률 50% 이하이고 여유 1TB 이상인 데이터스토어", ["04", "03"]), ("데이터스토어 중 사용률 80% 이상 여유 520GB 이하", ["01"]), ("사용률 80% 이상, 여유 1TB 이상 데이터스토어", []),
                        ("여유율 30% 이상 용량 10TB 미만 데이터스토어", ["05", "04", "03"]), ("로컬 데이터스토어 중 여유 1TB 이상이고 사용률 50% 이하", ["04"]), ("사용률 80퍼센트 넘는 여유 500GB 이상 2TB 이하 데이터스토어", ["01", "02"])):
            out = ask(q)
            self.assertIn(f"6개 중 {len(want)}개가 해당", out["headline"], q)
            self.assertEqual([n[-2:] for n in names(out)] if want else [], want, q)
        for q in ("여유 1TB 이상 50% 이하 데이터스토어", "여유 1TB 이상이고 사용률 50% 이하 빼고 데이터스토어", "여유 1TB 이상 빼고 사용률 50% 이하 데이터스토어", "여유 1TB 이상이거나 사용률 50% 이하 데이터스토어", "사용률 50% 이하 여유 20% 이상 1TB 이상 데이터스토어",
                  "여유 2TB 이상 500GB 이하 사용률 50% 이하 데이터스토어"):
            line = ask(q)["headline"]
            self.assertIn("적용하지 않았습니다", line, q)
            self.assertNotIn("해당", line, q)
        for q, n in (("사용률 50% 이하 데이터스토어", 2), ("여유 20% 이하 데이터스토어", 2)):                      # one in % alone, as it was
            line = ask(q)["headline"]
            self.assertIn(f"6개 중 {n}개가 해당", line, q)
            self.assertNotIn("적용하지 않", line, q)
        self.assertIn("'로컬' 은(는) 조건으로 적용하지 않았습니다", ask("로컬 빼고 여유 20% 이하 데이터스토어")["headline"])      # beside a % that was

    def test_a_share_alone(self):
        for q, want in (("80% 이상 찬 데이터스토어", ["01", "02"]), ("80% 넘게 찬 데이터스토어 있어?", ["01", "02"]), ("80퍼센트 넘게 쓴 데이터스토어", ["01", "02"]), ("데이터스토어 중 80% 이상 사용 중인 것", ["01", "02"]), ("데이터스토어 80% 이상", ["01", "02"]),
                        ("용량이 80% 이상 찬 데이터스토어", ["01", "02"]), ("50% 이상 남은 데이터스토어", ["04", "03"]), ("사용률 80% 이상 아닌 데이터스토어", ["00", "05", "04", "03"]), ("데이터스토어 사용률 80% 이하 빼고", ["01", "02"]),
                        ("사용률 80% 이하인 데이터스토어 빼고", ["01", "02"]), ("여유 20% 이하 빼고 데이터스토어", ["00", "05", "04", "03"]), ("데이터스토어 사용률 50% 이상 80% 이하", ["00", "05"]), ("데이터스토어 여유 20% 이상 50% 이하", ["00", "05"]),
                        ("로컬 데이터스토어 중 80% 이상 찬 것", ["01", "02"]), ("로컬 데이터스토어 말고 80% 이하", ["00", "05", "03"]), ("로컬 데이터스토어 말고 사용률 50% 이하 여유 1TB 이상", ["03"]), ("로컬 데이터스토어 빼고 여유 1TB 이상이고 사용률 50% 이하", ["03"]),
                        # infer_threshold's, as they were
                        ("여유 20% 이하 데이터스토어", ["01", "02"]), ("데이터스토어 사용률 80% 이상", ["01", "02"]), ("여유율 30% 이상 데이터스토어", ["05", "04", "03"]), ("로컬 데이터스토어 말고 여유 30% 이상", ["05", "03"])):
            out = ask(q)
            self.assertIn(f"6개 중 {len(want)}개가 해당", out["headline"], q)
            self.assertEqual([n[-2:] for n in names(out)], want, q)
            self.assertEqual("%는 사용률로 읽었습니다." in out["headline"], q in ("데이터스토어 80% 이상", "로컬 데이터스토어 말고 80% 이하"), q)
        for q in ("사용률 80% 이상 아닌 것 말고 데이터스토어", "사용률 50% 이상 80% 이하 빼고 데이터스토어", "사용률 80% 이상 50% 이하 데이터스토어", "80% 이상 찬 로컬 데이터스토어 빼고", "80% 이상 찬 데이터스토어랑 NFS", "사용률 80% 이상이거나 20% 이하인 데이터스토어"):
            line = ask(q)["headline"]
            self.assertRegex(line, r"문장의 (?:로컬·)?비율\(%\) 조건은 .*적용하지 않았습니다", q)
            self.assertNotIn("해당", line, q)
        for q in ("여유 20% 이하 데이터스토어", "사용률 80% 이상 데이터스토어", "여유 공간이 있는 20% 이하 데이터스토어", "datastores with less than 20% free", "CPU 80% 이상 호스트", "데이터스토어 80%"):
            self.assertFalse(A.reads_share(q), q)

    def test_a_local_not_read_is_said(self):
        for q, what in (("esx08 에서 가장 여유 있는 로컬 데이터스토어", "esx08·로컬"), ("로컬 빼고 가장 여유 있는 데이터스토어", "로컬"), ("로컬 데이터스토어 말고 가장 여유 있는 것", "로컬")):
            self.assertIn(f"문장의 '{what}' 은(는) 조건으로 적용하지 않았습니다.", ask(q)["headline"], q)
        for q in ("로컬 포함 전체 데이터스토어", "로컬 데이터스토어와 vSAN 데이터스토어 용량", "가장 여유 있는 로컬 데이터스토어", "로컬 데이터스토어 빼고 보여줘", "가장 여유 있는 데이터스토어"):
            self.assertEqual(A.not_applied_line(q), "", q)

    def test_all_of_them_local(self):
        class AllLocal(Lab):
            MOUNTS = {n: ("host-0",) for n in Lab.MOUNTS}
        self.assertNotIn("해당", ask("로컬 데이터스토어 목록", vim=AllLocal)["headline"])      # nothing was cut

    def test_the_word_with_a_blank(self):
        for q in ("데이터 스토어", "데이터 스토어 목록", "데이터 스토어 용량 보여줘"):
            self.assertEqual(names(ask(q)), names(ask(q.replace("데이터 스토어", "데이터스토어"))), q)
        for q in ("데이터 센터 목록", "데이터 저장소", "데이터스토어 목록", "데이터 스토어ABC"):
            self.assertEqual(A.spelled(q), q)

    def test_a_bound_in_gb(self):
        for q, want in (("로컬 데이터스토어 중 여유 100GB 이하", []), ("로컬 데이터스토어 중 여유 510GB 이하", ["01"]), ("로컬 데이터스토어 중 여유 공간 0.5TB 이하인 것", ["01"]), ("여유 600GB 이하 로컬 데이터스토어", ["01", "02"]),
                        ("esx08 로컬 데이터스토어 중 여유 600GB 이하", ["01"]), ("로컬 데이터스토어 중 여유 2TB 넘는 것", ["04"]), ("데이터스토어 중 여유 1TB 미만", ["01", "02"]), ("여유 공간 1테라 이하 빼고 데이터스토어 목록", ["00", "05", "04", "03"]),
                        ("용량 10TB 이상인 데이터스토어 보여줘", ["00"]), ("사용량 3,060GB 이상 데이터스토어", ["01", "00"])):
            out = ask(q)
            self.assertIn(f"6개 중 {len(want)}개가 해당", out["headline"], q)
            self.assertEqual([n[-2:] for n in names(out)] if want else [], want, q)
        # The bound and "로컬" are read together (QA): any unit, any way to say it, a "빼고" of the one or of the other. Never the vSAN one as local.
        for q, want in (("로컬 데이터스토어 중 여유 1TB보다 많은 것", ["04"]), ("로컬 데이터스토어 중 여유 1테라 이상", ["04"]), ("로컬 데이터스토어 중 여유 1,000GB 이상", ["04"]), ("로컬 데이터스토어 중 여유 1000기가 이상", ["04"]), ("로컬 데이터스토어 중 여유 1TiB 이상", ["04"]),
                        ("로컬 데이터스토어 중 여유 1T 이상", ["04"]), ("로컬 데이터스토어 중 여유 1TB 이하 빼고", ["04"]), ("로컬 데이터스토어 중 여유 1TB 이하인 것 제외", ["04"]), ("로컬 데이터스토어 중 여유 1TB 이하 아닌 것", ["04"]),
                        ("여유 1TB 이하 빼고 로컬 데이터스토어", ["04"]), ("로컬 데이터스토어 중 여유 1TB 넘게 남은 것", ["04"]), ("로컬 데이터스토어 중 가용 용량 1TB 이상", ["04"]), ("로컬 데이터스토어 중 빈 공간 1TB 이상", ["04"]),
                        ("로컬 데이터스토어 중 사용 중인 용량 1TB 이상", ["01", "02", "04"]), ("esx09 로컬 데이터스토어 여유 공간 100기가 이상", ["02"]), ("esx09 로컬 데이터스토어 중 여유 1테라 이상", []),
                        ("로컬 데이터스토어 말고 여유 1테라 이상", ["00", "05", "03"]), ("로컬 데이터스토어 말고 여유 1TB 이하 빼고", ["00", "05", "03"]), ("로컬이 아닌 데이터스토어 중 여유 1TB 이상", ["00", "05", "03"])):
            out = ask(q)
            self.assertIn(f"6개 중 {len(want)}개가 해당합니다. ", out["headline"], q)
            self.assertIn("데이터스토어를 뺐습니다" if "말고" in q or "로컬이 아닌" in q else "데이터스토어만입니다", out["headline"], q)
            self.assertEqual([n[-2:] for n in names(out)] if want else [], want, q)
        for q in ("데이터스토어 중 로컬만 여유 1TB 이상", "로컬 빼고 데이터스토어 여유 1TB 이상", "로컬과 vSAN 데이터스토어 중 여유 1TB 이상"):      # "로컬" not read: no bound either
            self.assertEqual((A.room_bound(q), A.local_asked(q)), (None, None), q)
            self.assertNotIn("해당", ask(q)["headline"], q)
        # Not cut, and as before: a second bound, an object beside it, a way to do it, a change, a time.
        for q in ("여유 1TB 이상 2TB 이하 데이터스토어", "여유 1TB 이상인 데이터스토어의 VM", "여유 100GB 이하 데이터스토어 정리 방법", "여유 100GB 이하면 위험해? 데이터스토어", "어제 여유 100GB 이하 데이터스토어", "메모리 100GB 이상 VM", "데이터스토어 여유 20% 이하",
                  "로컬 데이터스토어", "", None):
            self.assertIsNone(A.room_bound(q), q)
        rows = [{"name": "a", "capacity": 2 * D.GIB, "free_space": D.GIB}, {"name": "lost"}, {"name": "b", "capacity": D.GIB}]
        self.assertEqual(A.within_room(rows, A.RoomBound("free", "<=", 1.0)), (rows[:1], 2))
        self.assertEqual(A.within_room(rows, A.RoomBound("size", "<", 2.0)), (rows[2:], 1))
        self.assertIn("전체 6개 중 2개가 해당", ask("로컬 데이터스토어 중 여유 20% 이하")["headline"])      # was "of 2", what the first cut had left


if __name__ == "__main__":
    unittest.main()
