"""The condition in front of "VM" a list was not cut by (#1195, the second round): answered where the sweeps have it, said where not."""
import asyncio
import unittest
from unittest import mock

import demo_dryrun
from test_backlog_1195 import ask, head
from test_this_host_1223 import WAYS, talk
from vcenter_mcp import vm_dropped as D, vm_scope
from vcenter_mcp.tools import row_count

ALL = len(demo_dryrun.VMS)


def rows(out):
    table = str((out.get("data") or {}).get("table") or "").splitlines()
    names = [c.strip() for c in table[0].strip("|").split("|")] if table else []
    return [dict(zip(names, (c.strip() for c in line.strip("|").split("|")))) for line in table[2:] if line.startswith("|")]


class TestTheDisk(unittest.TestCase):
    def test_a_bound_on_the_disk(self):
        for q, fits in (("디스크 500GB 넘는 VM", lambda gb: gb > 500), ("디스크 500GB 이상인 VM 목록", lambda gb: gb >= 500), ("디스크 용량 500GB 초과하는 VM", lambda gb: gb > 500),
                        ("디스크 1TB 이상 VM", lambda gb: gb >= 1024), ("디스크 100GB 이하인 VM 보여줘", lambda gb: gb <= 100)):
            with self.subTest(sentence=q):
                out = ask(q)
                got = [float(r["used_GB"]) for r in rows(out)]
                self.assertTrue(got and all(map(fits, got)), got[:5])
                self.assertIn("디스크는 지금 차지한 용량(used_GB)으로 골랐습니다", head(out))
                self.assertIn("대가 해당합니다", head(out))

    def test_how_many(self):
        want = int(head(ask("디스크 500GB 이상인 VM 목록")).split("대 중 ")[1].split("대")[0])
        self.assertRegex(head(ask("디스크 500GB 이상인 VM 몇 대야?")), rf"^전체 VM {ALL}대 중 {want}대입니다\. 디스크 500GB 이상")

    def test_beside_the_power_and_what_comes_after(self):
        for turns in (("디스크 500GB 이상인 꺼진 VM",), ("디스크 500GB 이상인 VM", "꺼진 것만")):
            with self.subTest(turns=turns):
                got = rows(ask(*turns))
                self.assertTrue(got)
                self.assertTrue(all(r["power_state"] == "poweredOff" and float(r["used_GB"]) >= 500 for r in got))
        got = rows(ask("디스크 500GB 넘는 VM", "나머지 보여줘"))
        self.assertTrue(got and all(float(r["used_GB"]) > 500 for r in got))

    def test_what_is_no_size_in_use(self):
        for q in ("디스크 할당 500GB 이상 VM", "디스크 여유 10GB 이하 VM", "디스크 2개 이상인 VM", "디스크 90% 넘는 VM", "디스크 500GB 넘는 web VM", "디스크 큰 VM"):
            with self.subTest(sentence=q):
                self.assertIsNone(vm_scope.by_disk(q))
                self.assertIn("조건으로 적용하지 않았습니다", head(ask(q)))


class TestNoAddress(unittest.TestCase):
    def test_the_vms_tools_reports_no_address_of(self):
        real = demo_dryrun.build(4000).vim.collect

        def service():
            svc = demo_dryrun.build(4000)
            collect = svc.vim.collect

            async def some(kind, props, *a, **k):
                got = await collect(kind, props, *a, **k)
                return [dict(r, **{"guest.ipAddress": None}) if r.get("name") in ("bvx-testvm00", "bvx-testvm01") else r for r in got] if "guest.ipAddress" in props else got
            svc.vim.collect = some
            return svc
        self.assertTrue(real)
        for q, want in (("IP 없는 VM", {"bvx-testvm00", "bvx-testvm01"}), ("IP 주소가 없는 VM 목록 보여줘", {"bvx-testvm00", "bvx-testvm01"}), ("IP 할당 안 된 VM", {"bvx-testvm00", "bvx-testvm01"}),
                        ("IP 없는 켜진 VM", {"bvx-testvm01"})):
            with self.subTest(sentence=q):
                out = asyncio.run(service().query(request=q))
                self.assertEqual({r["name"] for r in rows(out)}, want)
                self.assertIn("게스트 안에 주소가 설정돼 있는지는 알 수 없습니다", head(out))

    def test_none_is_said_and_other_sentences_stay(self):
        self.assertIn(f"IP 가 없는 VM 은 없습니다(VM {ALL}대 확인)", head(ask("IP 없는 VM 있어?")))
        for q in ("IP 없는 VM 원인", "IP 없는 VM 말고", "IP 충돌 없는 VM", "IP 없는 esx08 VM", "IP 가 10.0.0.5 인 VM", "IP 없는지 확인할 VM", "공인 IP 없는 VM"):
            with self.subTest(sentence=q):
                self.assertFalse(D.no_address(q))


class TestTheOldest(unittest.TestCase):
    def test_by_creation(self):
        for q in ("가장 오래된 VM", "오래된 VM", "제일 오래된 VM 5개", "오래된 VM 목록 보여줘", "가장 오래된 꺼진 VM"):
            with self.subTest(sentence=q):
                out = ask(q)
                got = [r["created"] for r in rows(out)]
                self.assertTrue(got)
                self.assertEqual(got, sorted(got))
                self.assertIn("생성일이 오래된 순입니다", head(out))
        self.assertEqual(len(rows(ask("제일 오래된 VM 5개"))), 5)
        for q in ("오래된 버전의 VM", "오래된 VM 정리하는 방법", "오래된 VM 삭제해줘", "오래된 VM 몇 대야?", "오래된 스냅샷 있는 VM", "가장 오래 켜진 VM", "오래된 VM 말고 최근 VM"):
            with self.subTest(sentence=q):
                self.assertEqual(D.oldest(q), "")


class TestWhatCannotBeRead(unittest.TestCase):
    def test_deleted_and_changed(self):
        for q, want in (("어제 삭제된 VM", "삭제된 VM 은 vCenter 의 지금 목록에 남지 않아"), ("최근 삭제된 VM 목록", "없다는 뜻은 아닙니다"), ("지난주에 지운 VM 보여줘", "vSphere Client 의 모니터 > 이벤트"),
                        ("어제 변경된 VM", "구성이 언제 바뀌었는지는"), ("최근 7일 이내 설정이 바뀐 VM 있어?", "없다는 뜻은 아닙니다")):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertIn(want, head(out))
                self.assertFalse(row_count(out.get("data")))
        for q in ("삭제된 VM 복구 방법", "VM 삭제 로그", "이름이 바뀐 VM", "변경된 CBT VM", "삭제된 스냅샷 있는 VM", "삭제된 VM 디스크 파일"):
            with self.subTest(sentence=q):
                self.assertEqual(D.history(q), "")

    def test_since_when_it_is_off(self):
        for q, said in (("30일 이상 꺼져 있는 VM", "30일 이상"), ("꺼진 지 30일 넘은 VM", "30일 넘은"), ("전원 꺼진 지 한 달 넘은 VM 목록", "한 달 넘은"), ("어제 꺼진 VM", "어제"), ("90일 이상 안 켜진 VM", "90일 이상"), ("3개월 동안 안 켜진 VM", "3개월 동안"),
                        ("월요일부터 금요일까지 꺼져 있는 VM", "월요일부터 금요일까지")):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertIn(f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다 — 이 목록에는 VM 이 언제 꺼졌는지가 없습니다", head(out))
                self.assertIn("63대가 해당", head(out))                             # those that are off, still
        self.assertIn("VM 업타임 보여줘", head(ask("오늘 켜진 VM")))
        for q in ("꺼진 VM 목록", "켜진 VM 5개", "안 꺼진 VM", "어제 만든 꺼진 VM"):
            with self.subTest(sentence=q):
                self.assertNotIn("적용하지 않았습니다", head(ask(q)))


class TestAnyOtherModifier(unittest.TestCase):
    def test_it_is_quoted(self):
        for q, said in (("백업 안 된 VM", "백업 안 된"), ("느린 VM", "느린"), ("CD-ROM 연결된 VM 목록", "CD-ROM 연결된"), ("개발용 VM 몇 대야?", "개발용"), ("태그 붙은 꺼진 VM", "태그 붙은"),
                        ("rainbow-cluster 의 느린 VM", "느린"), ("esx08 의 느린 VM", "느린"), ("kube 로 시작하는 VM 보여줘", "kube 로 시작하는")):
            with self.subTest(sentence=q):
                self.assertIn(f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다.", head(ask(q)))

    def test_a_list_that_was_read_says_nothing(self):
        for q in ("VM 목록", "전체 VM 보여줘", "우리 vCenter 의 VM 목록", "꺼진 VM 목록", "안 켜진 VM 이름만 알려줘", "전원 off 인 VM", "정지된 VM", "강제 종료된 VM 목록", "실행 중인 VM", "등록된 VM 목록",
                  "운영 중인 VM", "메모리가 가장 큰 VM 3개", "메모리 16GB 이상인 VM", "CPU 8개 이상인 켜진 VM", "esx08 에 있는 VM", "esx08 의 꺼진 VM", "나머지 VM", "ks-vcs7 꺼져 있는 VM만 보여줘",
                  "'ks-vcs7' 이라는 VM", "윈도우 VM", "스냅샷 있는 VM", "이름에 test 들어간 VM", "VM 이 느려요", "VM 상태 어때?"):
            with self.subTest(sentence=q):
                self.assertNotIn("문장의", head(ask(q)))

    def test_said_once(self):
        self.assertEqual(head(ask("esx08 에 있는 만든 지 90일 넘은 web VM")).count("적용하지 않았습니다"), 1)

    def test_a_number_that_is_no_date(self):
        self.assertNotIn("0.5", head(ask("esx08 은 메모리 0.5tb, 4cpu VM 몇 대 생성 가능?")))


class TestAHostOfAnyName(unittest.TestCase):
    """A host registered as "ks-host-07" or by its address: what follows its VM list was "no VM named 'ks-host-07'", or of all 188 VMs (QA of #1218)."""

    def test_what_follows_its_list(self):
        for host in ("ks-host-07", "10.20.30.8"):
            with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": host}):
                for before in (f"{host} 의 VM 목록", f"{host} 에 있는 VM", "192.168.110.10 에 있는 VM"):
                    for after, want in (("", "47대 중 15대"), ("10개만", "47대 중 10대를"), ("꺼진 것만", "47대 중 16대가"), ("이름순으로", "이름순입니다"), ("메모리 큰 순으로", "메모리가 큰 순입니다"),
                                        ("나머지 보여줘", "16~30번째"), ("스냅샷 있는 것만", "47대 중 5대가")):
                        for way in WAYS:
                            with self.subTest(before=before, after=after, way=way):
                                out = talk(before, *([after] if after else []), **way)
                                self.assertIn(want, head(out))
                                self.assertIn(f"{host} ", head(out))
                                self.assertNotIn(f"전체 {ALL}대", head(out))
                    self.assertEqual(talk(before, "이 호스트 버전").get("resolved_name"), host)

    def test_an_order_or_a_state_behind_an_address(self):
        # The agent joined "메모리 큰 순으로" to the question before it (159, 12-25): 15 of all 145 VMs, in no order.
        for rest in ("에 있는 VM 메모리 큰 순으로", "에 있는 VM CPU 많은 순", "에 있는 VM 중 꺼진 것만 보여줘", "호스트의 VM 메모리 큰 순", "에 있는 메모리 16GB 이상인 VM", "에 있는 꺼진 VM 메모리 큰 순 3개"):
            want = ask(f"esx08 {rest}")
            for host in ("esx08.rainbow.lab", "ks-host-07"):
                with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": host}):
                    for name in ("", "192.168.110.10"):
                        with self.subTest(rest=rest, host=host, name=name):
                            out = ask(f"192.168.110.10 {rest}", name=name)
                            self.assertEqual([r["name"] for r in rows(out)], [r["name"] for r in rows(want)])
                            self.assertRegex(head(out), rf"^{host} 호스트의 VM 47대")
                            self.assertIn("192.168.110.10 은(는) 이 호스트의 vmk0 주소입니다", head(out))
        self.assertIn("47대 중 5대가", head(ask("192.168.110.10 의 스냅샷 있는 VM 목록")))
        self.assertIn("16대가", head(talk("192.168.110.10 에 있는 VM 메모리 큰 순으로", "꺼진 것만")))
        self.assertIn("이 주소(10.9.9.9)의 호스트를 찾지 못했습니다", head(ask("10.9.9.9 에 있는 VM 메모리 큰 순으로")))
        for q in ("192.168.110.10 VM 메모리 큰 순으로", "9.1.1.0 의 VM 메모리 큰 순", "192.168.110.10 에 있는 VM 메모리 늘려줘", "192.168.110.10 말고 VM 메모리 큰 순으로"):
            with self.subTest(sentence=q):
                self.assertIsNone(vm_scope.on_an_address(q))
        self.assertIsNone(vm_scope.on_an_address("192.168.110.10 에 있는 VM 메모리 큰 순으로", "esx09"))

    def test_an_address_is_not_left_out_of_the_note(self):
        self.assertIn("문장의 '10.9.9.9 의 느린' 은(는)", head(ask("10.9.9.9 의 느린 VM")))


class TestAVmByItsName(unittest.TestCase):
    def test_with_no_name_sent(self):
        for q, want in (("bvx-testvm01 VM Tools 버전", "bvx-testvm01 VMware Tools:"), ("bvx-testvm01 VM 메모리 얼마야?", "bvx-testvm01 메모리: 8 GiB"), ("bvx-testvm01 VM CPU 몇 개야?", "bvx-testvm01 vCPU: 4")):
            with self.subTest(sentence=q):
                self.assertTrue(head(ask(q)).startswith(want), head(ask(q)))
        for q in ("bvx-testvm01 VM 생성일", "bvx-testvm01 생성일", "bvx-testvm01 VM 언제 만들었어?"):
            with self.subTest(sentence=q):
                self.assertEqual([r["name"] for r in rows(ask(q))], ["bvx-testvm01"])
        self.assertIn("bvx-testvm01에는 스냅샷이 없습니다", head(ask("bvx-testvm01 VM Tools 버전", "이 VM 스냅샷 있어?")))

    def test_a_name_no_vm_has_leaves_the_sentence(self):
        self.assertIn(f"VM {ALL}대", head(ask("kube VM Tools 버전")))

    def test_a_vm_named_like_a_host(self):
        with mock.patch.dict(demo_dryrun.VMS[1], {"name": "esx09-holodeck-911b"}):
            self.assertIn("esx09-holodeck-911b VMware Tools:", head(ask("esx09-holodeck-911b VM Tools 버전")))


if __name__ == "__main__":
    unittest.main()
