"""VM lists whose condition was dropped, turned round or said not to be applied where it was (#1195: GPU, T-07, T-17, T-22, T-23, T-25, T-26, T-29, K-14 of 12-28).
Each list is held against the lab's own VMs."""
import asyncio
import os
import unittest
from unittest import mock

import demo_dryrun as D
from labdays import FULL
from labdays import made
from test_applied_1195 import NOT, page
from test_beside_pool_and_version_1228 import of
from test_older_rules_1226 import names, named
from test_period_scope_1195 import ask, head, rows
from test_templates_1195 import ask as with_templates, build
from vcenter_mcp import vm_conditions

GPU = {"ks-llmtest3win", "ks-llmtest4win", "ks-llmtest5win"}
ALL = {v["name"] for v in D.VMS}
KBDIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "vcenter"))


def service(max_chars, kb_chars):
    """The service with the repository's documents. Here and not of test_doc_middle_page_chip: that file is not in the public snapshot."""
    from vcenter_mcp.config import Config
    from vcenter_mcp.spec_index import ApiIndex
    from vcenter_mcp.tools import ToolService
    D.build(max_chars)
    index = ApiIndex()
    index.add_spec(D.SPEC, "vcenter")
    svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=max_chars, enable_vim=True, lean_tools=True, turn_memory="global",
                             kb_source=KBDIR, kb_response_chars=kb_chars, kb_translate="all"), index, D.Rest())
    svc.vim = D.Vim()
    return svc


class TestWithoutAGpuInOtherWords(unittest.TestCase):
    def test_the_same_vms(self):
        for q in ("GPU 빼고 VM 목록", "전체 VM 중 GPU 없는 것", "GPU 가 붙어 있지 않은 VM", "VM 중에서 GPU 안 붙은 거 보여줘", "GPU 를 사용하고 있지 않은 VM 목록", "GPU VM 제외하고 나머지 VM 보여줘", "GPU 달린 VM 빼고 전체 VM 목록",
                  "GPU 안 쓰는 VM 이 몇 대인지 알려줘", "VMs that have no GPU", "how many VMs without GPU?", "which VMs don't have a GPU?", "non-GPU VMs"):
            out = ask(q)
            self.assertLessEqual(set(names(out)), ALL - GPU, q)
            self.assertIn("전체 188대 중 185대가 해당합니다", head(out), q)
            self.assertIn("GPU 가 붙지 않은 VM", head(out), q)

    def test_of_a_place(self):
        for q in ("esx08 의 GPU 없는 VM", "esx08 GPU 없는 VM", "esx08 호스트에 있는 GPU 없는 VM", "esx08 의 VM 중 GPU 없는 것", "VMs on esx08 without a GPU"):
            out = ask(q)
            self.assertEqual(set(names(out)), of(host="esx08") - GPU, q)
            self.assertIn("esx08.rainbow.lab 호스트 조건도 함께 적용했습니다", head(out), q)
        self.assertEqual(set(names(named("esx08 의 GPU 없는 VM", "esx08"))), of(host="esx08") - GPU)
        self.assertEqual(set(names(ask("esx08 의 GPU 없는 꺼진 VM"))), of(host="esx08", off=True) - GPU)
        self.assertEqual(set(names(ask("rainbow-cluster 의 GPU 없는 VM"))), ALL - GPU)
        for q in ("esx99 의 GPU 없는 VM", "web-01 의 GPU 없는 VM"):
            self.assertFalse(names(ask(q)), q)

    def test_what_comes_next_is_of_them(self):
        for first, those in (("GPU 빼고 VM 목록", ALL - GPU), ("esx08 의 GPU 없는 VM", of(host="esx08") - GPU)):
            for then in ("5개만", "메모리 큰 순으로"):
                got = set(names(ask(first, then)))
                self.assertTrue(got and got <= those, (first, then))
            self.assertTrue(page(first, "나머지").startswith("GPU 없는 VM 이어서"), first)
        self.assertIn("esx08.rainbow.lab 호스트 조건도 함께 적용했습니다", page("esx08 의 GPU 없는 VM", "나머지"))

    def test_any_other_sentence_is_as_it_was(self):
        for q in ("GPU VM", "GPU VM 목록", "esx08 의 GPU VM", "GPU 없는 VM", "GPU 없는 VM 과 있는 VM", "GPU 없는 호스트", "GPU 빼고 VM 만드는 방법", "GPU 가 붙어 있지 않은 VM 에 GPU 추가하는 방법", "GPU 빼고 VM 정보", "GPU 말고 CPU 많은 VM",
                  "GPU 없는 Windows VM", "GPU 드라이버 없는 VM", "GPU 빼고 VM 백업해도 돼?", "bvx-testvm01 GPU 없는 VM 이야?", "VMs with GPU", "VMs without GPU drivers", "VM 중 GPU 있는 것", "GPU 안 쓰는 VM 삭제해줘"):
            self.assertEqual(vm_conditions.as_without_gpu(q), "", q)


class TestThePoolThatIsNamed(unittest.TestCase):
    """T-25, T-07."""
    NEW = [{"moid": "resgroup-7", "name": "prod2"}, {"moid": "resgroup-8", "name": "empty-01"}]

    ASKED = ("prod2 리소스 풀의 VM 목록", "prod2 풀의 VM", "리소스 풀 prod2 의 VM", "리소스 풀이 prod2 인 VM", "VMs in the prod2 resource pool", "prod2 리소스 풀의 vmx-15 VM", f"prod2 리소스 풀의 {FULL} 만든 VM")

    def test_one_with_no_vm_is_not_another_with_the_start_of_its_name(self):
        with mock.patch.object(D, "POOLS", D.POOLS + self.NEW):
            for turns in [(q,) for q in self.ASKED] + [("dev 리소스 풀의 VM", "prod2 풀의 VM", then) for then in ("5개만", "꺼진 것만")]:
                out = ask(*turns)
                self.assertFalse(names(out), turns)
                self.assertTrue(head(out).startswith("'prod2' 리소스 풀에 있는 VM 을 찾지 못했습니다"), (turns, head(out)))

    def test_a_name_that_is_no_pool_here(self):
        for turns in [(q,) for q in self.ASKED[1:]] + [("dev 리소스 풀의 VM", "prod2 풀의 VM", then) for then in ("5개만", "꺼진 것만")]:
            out = ask(*turns)
            self.assertEqual(head(out).count(NOT), 1, (turns, head(out)))
            self.assertIn("prod2", head(out), turns)
            if "15" not in turns[-1] and len(turns) == 1:              # the VMs of vmx-15 are in prod, all of them, and so are those that are off
                self.assertTrue(set(names(out)) - of(pools={"prod"}), turns)

    def test_more_than_one(self):
        self.assertEqual(set(names(ask("prod 와 dev 리소스 풀의 VM"))), of(pools={"prod", "dev"}))
        with mock.patch.object(D, "POOLS", D.POOLS + self.NEW):
            for turns in (("prod 와 empty-01 리소스 풀의 VM",), ("prod 와 empty-01 리소스 풀의 VM", "5개만")):
                out = ask(*turns)
                self.assertLessEqual(set(names(out)), of(pools={"prod"}))
                self.assertIn("'empty-01' 리소스 풀에 있는 VM 을 찾지 못했습니다", head(out))

    def test_a_name_in_a_sentence_not_read_whole(self):
        out = ask("prod2 풀의 VM 중 백업 안 된 것")
        self.assertEqual(set(names(out)), ALL)
        self.assertIn(f"'prod2' 은(는) 조건으로 {NOT}", head(out))
        self.assertNotIn(NOT, head(ask("prod 풀 VM 들의 전원 상태")))

    def test_applied_is_not_said_to_be_left_out(self):
        for q in (f"리소스 풀 prod 의 {FULL} 만든 VM", f"prod 리소스 풀 안의 {FULL} 만든 VM", f"리소스 풀 prod 에 있는 {FULL} 만든 VM", f"prod 리소스 풀의 {FULL} 만든 VM"):
            out = ask(q)
            self.assertLessEqual(set(names(out)), of(pools={"prod"}), q)
            self.assertNotIn(NOT, head(out), q)

    def test_the_names_were_not_read(self):
        svc = D.build(60000)
        read = svc.vim.collect_map

        async def collect_map(kind, props):
            return {} if kind == "ResourcePool" else await read(kind, props)
        svc.vim.collect_map = collect_map
        line = head(asyncio.run(svc.query(request="prod 풀의 VM", limit=300)))
        self.assertIn(f"'prod' 은(는) 조건으로 {NOT}", line)
        self.assertNotIn("없습니다", line)

    def test_what_names_no_pool(self):
        for q in ("리소스 풀별 VM 목록", "모든 리소스 풀의 VM", "IP pool 의 VM", "리소스 풀에 있는 VM 목록", "VM 리소스 풀 보여줘", "Resources 풀의 VM", "dev 리소스 풀을 제외한 VM", "dev 리소스 풀의 VM 이 뭐야?", "dev 리소스 풀의 VM 삭제해줘"):
            self.assertEqual(vm_conditions.pools_named(q), [], q)


class TestAfterAPoolOfTemplatesAlone(unittest.TestCase):
    """T-26."""
    def test_what_comes_next_is_of_that_pool(self):
        for first in ("tmplpool 리소스 풀의 VM", f"tmplpool 리소스 풀의 {FULL} 만든 VM"):
            for then in ("5개만", "꺼진 것만"):
                out = with_templates(first, then)
                self.assertFalse(names(out), (first, then))
                self.assertIn("템플릿 2개(only-1, only-2)", head(out), (first, then))
                self.assertNotIn(NOT, head(out))


class TestTheHostsBesideAVersion(unittest.TestCase):
    """T-29: another word order, more than one host, and all but one."""
    TWO = of(host="esx08", hw="vmx-15") | of(host="esx09", hw="vmx-15")
    BUT = of(hw="vmx-15") - of(host="esx08")

    def test_all_but_one(self):
        for q in ("esx08 말고 vmx-15 VM", "esx08 빼고 vmx-15 VM 목록", "esx08 을 제외하고 하드웨어 버전 15 인 VM", "vmx-15 인 VM 중 esx08 빼고", "esx08 말고 다른 호스트의 vmx-15 VM", "esx08 이 아닌 vmx-15 VM"):
            out = ask(q)
            self.assertEqual(set(names(out)), self.BUT, q)
            self.assertIn("esx08.rainbow.lab 호스트 제외 조건도 함께 적용했습니다", head(out), q)
            self.assertNotIn("빼지 못한", head(out), q)
        self.assertEqual(set(names(named("esx08 말고 vmx-15 VM", "esx08"))), self.BUT)
        self.assertEqual(set(names(ask("esx08 말고 vmx-15 메모리 16GB 이상 VM"))), self.BUT & of(memory=16))
        self.assertEqual(set(names(ask("esx08 말고 vmx-15 VM", "꺼진 것만"))), self.BUT & of(off=True))
        self.assertIn("esx08.rainbow.lab 호스트 제외", page("esx08 말고 vmx-21 VM", "나머지"))

    def test_more_than_one(self):
        for q in ("esx08 과 esx09 의 vmx-15 VM", "esx08, esx09 호스트에 있는 하드웨어 버전 15 VM", "esx08 또는 esx09 의 vmx-15 VM", "vmx-15 VMs on esx08 and esx09"):
            out = ask(q)
            self.assertEqual(set(names(out)), self.TWO, q)
            self.assertNotIn(NOT, head(out), q)
        got = set(names(ask("esx08 과 esx09 의 vmx-15 VM", "5개만")))
        self.assertTrue(got and got <= self.TWO)

    def test_in_english(self):
        for q in ("vmx-15 VMs on esx08", "vmx-15 VM on esx08", "VMs on esx08 with hardware version 15", "hardware version 15 VMs on esx08", "how many vmx-15 VMs on esx08?"):
            self.assertEqual(set(names(ask(q))), of(host="esx08", hw="vmx-15"), q)
        for q in ("VMs on esx08", "VMs on esx08 with 16GB memory", "upgrade vmx-15 VMs on esx08 to vmx-21", "esx08 의 vmx-15 VM", "esx08 말고 VM 목록", "vmx-15 VM"):
            self.assertEqual(vm_conditions.as_placed_version(q), "", q)

    def test_what_is_not_there_is_said(self):
        self.assertIn("빼지 못한 이름: esx99", head(ask("esx99 말고 vmx-15 VM")))
        self.assertIn("빼지 못한 이름: esx08", head(ask("esx08 말고 백업 안 된 vmx-15 VM")))
        self.assertIn(f"'esx08, esx09' 은(는) 조건으로 {NOT}", head(ask("esx08 과 esx09 의 백업 안 된 vmx-15 VM")))
        out = ask("esx08 과 esx99 의 vmx-15 VM")
        self.assertEqual(set(names(out)), of(host="esx08", hw="vmx-15"))
        self.assertIn(f"'esx99' 은(는) 조건으로 {NOT}", head(out))

    def test_another_named_in_its_place_is_as_it_was(self):
        self.assertEqual(set(names(ask("esx08 말고 esx09 의 vmx-15 VM"))), of(host="esx09", hw="vmx-15"))
        self.assertEqual(set(names(ask("esx08 의 vmx-15 말고 VM"))), of(host="esx08") - of(hw="vmx-15"))


def with_snapshots(who=("photon-5-v1.34-00", "only-1"), vms=True):
    """The lab with templates that have a snapshot."""
    svc = build()
    read = svc.vim.collect

    async def collect(kind, props):
        rows = await read(kind, props)
        if kind != "VirtualMachine" or "snapshot" not in props:
            return rows
        one = next(r["snapshot"] for r in rows if r.get("snapshot"))
        return [dict(r, snapshot=one if r.get("name") in who else r.get("snapshot") if vms else None) for r in rows]
    svc.vim.collect = collect
    return svc


class TestTheVmsWithASnapshot(unittest.TestCase):
    """T-17."""
    def test_a_template_is_none_of_them(self):
        for q in ("스냅샷 있는 VM", "스냅샷 있는 VM 목록 보여줘", "스냅샷 있는 VM 몇 대야?", "VMs with snapshots"):
            out = asyncio.run(with_snapshots().query(request=q, limit=300))
            self.assertRegex(head(out), r"스냅샷 18개", q)
            self.assertIn("템플릿 2개(only-1, photon-5-v1.34-00)의 스냅샷은 넣지 않았습니다", head(out), q)
        line = head(asyncio.run(with_snapshots(vms=False).query(request="스냅샷 있는 VM")))
        self.assertEqual(line, "스냅샷이 있는 VM 은 없습니다. 스냅샷은 템플릿 2개(only-1, photon-5-v1.34-00)에 있습니다.")

    def test_the_snapshots_themselves_are_as_they_were(self):
        for q in ("스냅샷 목록", "템플릿 스냅샷 보여줘", "템플릿 포함 스냅샷 있는 VM", "오래된 스냅샷"):
            self.assertIn("스냅샷 20개", head(asyncio.run(with_snapshots().query(request=q, limit=300))), q)
        self.assertNotIn("템플릿", head(with_templates("스냅샷 있는 VM")))


def without_power(which=lambda name: True):
    """The lab where vCenter gave the VMs with no power state, as for an account that may not read it."""
    svc = build()
    read, gone = svc.vim.collect, {v["name"] for v in D.VMS}

    async def collect(kind, props):
        rows = await read(kind, props)
        return [dict(r, **{"runtime.powerState": None}) if r.get("name") in gone and which(r["name"]) and "runtime.powerState" in r else r for r in rows]
    svc.vim.collect = collect
    return svc


class TestThePowerThatWasNotRead(unittest.TestCase):
    """T-22, T-23."""
    @staticmethod
    def line(q, svc=None):
        return head(asyncio.run((svc or without_power()).query(request=q, limit=300)))

    def test_where_they_are_was_read(self):
        for q in ("tds-only-01 데이터스토어의 VM", "pg-tmpl-only 네트워크에 붙은 VM", "pg-tmpl-only 네트워크에 붙은 꺼진 VM", "esx12 의 켜진 VM 목록", "tmplpool 리소스 풀의 켜진 VM"):
            self.assertNotRegex(self.line(q), "읽지 못", q)
            self.assertIn("0대이고, 템플릿 2개(only-1, only-2)가 있습니다", self.line(q), q)
        self.assertIn("VM 38대 모두 전원 상태를 읽지 못했습니다", self.line("pg-vlan-100 네트워크의 꺼진 VM"))

    def test_none_is_not_said_without_them(self):
        for q, many in (("esx09 의 켜진 VM 목록", 47), ("esx08 의 켜진 VM 목록", 47), ("dev 리소스 풀의 켜진 VM", len(of(pools={"dev"}))), ("vmx-15 인 켜진 VM", len(of(hw="vmx-15")))):
            self.assertIn(f"전원 상태를 읽지 못한 VM {many}대는 넣지 않았습니다", self.line(q), q)
            self.assertNotIn("조건에 맞는 템플릿", self.line(q), q)

    def test_where_it_was_read_nothing_is_added(self):
        for q in ("esx09 의 켜진 VM 목록", "dev 리소스 풀의 켜진 VM", "pg-vlan-100 네트워크의 꺼진 VM", "esx09 의 VM 목록"):
            self.assertNotIn("전원 상태를 읽지 못한", self.line(q, build()), q)
        self.assertNotIn("전원 상태를 읽지 못한", self.line("esx09 의 VM 목록"))
        few = self.line("esx09 의 켜진 VM 목록", without_power(lambda name: name in of(host="esx09", hw="vmx-15")))
        self.assertIn(f"전원 상태를 읽지 못한 VM {len(of(host='esx09', hw='vmx-15'))}대는 넣지 않았습니다", few)




class TestTheVmsAfterAPageOfTheTools(unittest.TestCase):
    """K-14."""
    def test_which_sentences(self):
        for q in ("Tools 버전 올려야 하는 VM", "VMware Tools 버전 올려야 하는 VM 있어?", "Tools 업그레이드해야 하는 VM 목록", "Tools 업데이트 필요한 VM 몇 대야?", "Tools 오래된 VM"):
            self.assertTrue(vm_conditions.by_tools(q), q)
        for q in ("Tools 버전 올려야 하는 이유", "Tools 버전 올려야 하는 VM 업그레이드 방법", "Tools 업그레이드", "Upgrading VMware Tools", "Tools 오래된 VM 문제점", "Tools 업그레이드 필요한 호스트", "list VMs", "Tools 없는 VM 에 설치하는 방법"):
            self.assertFalse(vm_conditions.by_tools(q), q)

    @unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)), "the documents are not in this checkout")
    def test_it_is_asked_of_the_vms(self):
        svc = service(2800, 2400)

        async def after(first, then):
            self.assertEqual((await svc.query(request=first, limit=15)).get("source"), "kb", first)
            return await svc.query(request=then, limit=15)
        for q in ("Tools 버전 올려야 하는 VM", "Tools 오래된 VM"):
            self.assertEqual((asyncio.run(after("VMware Tools 버전 올리는 방법", q)).get("used") or {}).get("query"), "vm_tools", q)
        self.assertEqual(asyncio.run(after("VMware Tools 버전 올리는 방법", "VMware Tools Configuration File")).get("source"), "kb")


class TestTheFirstReview(unittest.TestCase):
    """What the independent QA of 12-28 found in the above."""
    def test_a_pool_whose_name_has_a_space(self):
        for name in ("Workload RP", "Prod Pool 01"):
            with mock.patch.dict(D.POOLS[0], name=name):
                for q in (f"{name} 풀의 VM", f"{name} 리소스 풀의 꺼진 VM", f"리소스 풀 {name} 의 VM", f"{name} 풀 VM 들의 전원 상태", f"{name} 리소스 풀의 {FULL} 만든 VM"):
                    out = ask(q)
                    self.assertTrue(names(out) and set(names(out)) <= of(pools={"prod"}), q)
                    self.assertNotIn(NOT, head(out), q)
                self.assertIn("'prod2' 이라는 이름의 리소스 풀을 찾지 못했습니다", head(ask(f"{name} 와 prod2 리소스 풀의 VM")))

    def test_a_host_with_no_vm_of_a_gpu_is_no_vm(self):
        for q in ("GPU 켜진 VM", "꺼진 GPU VM 있어?"):
            self.assertNotIn("읽지 못한", head(ask(q)), q)
        self.assertIn("전원 상태를 읽지 못한 VM 3대", head(asyncio.run(without_power().query(request="켜진 GPU VM", limit=300))))

    def test_the_snapshots_of_the_vms_go_on(self):
        def after(*turns, svc=None, limit=300):
            svc = svc or with_snapshots()

            async def run():
                for q in turns:
                    out = await svc.query(request=q, limit=limit)
                return head(out)
            return asyncio.run(run())
        for turns in (("5개만",), ("오래된 순으로",), ("5개만", "오래된 순으로")):
            line = after("스냅샷 있는 VM", *turns)
            self.assertIn("스냅샷 18개", line, turns)
            self.assertIn("템플릿 2개(only-1, photon-5-v1.34-00)의 스냅샷은 넣지 않았습니다", line, turns)
        self.assertIn("스냅샷 18개", after("스냅샷 있는 VM", "오래된 순으로", "나머지", limit=10))
        for turns in (("스냅샷 목록", "5개만"), ("스냅샷 있는 VM", "스냅샷 목록", "5개만"), ("스냅샷 있는 VM", "VM 목록", "스냅샷 보여줘")):
            self.assertIn("스냅샷 20개", after(*turns), turns)
        self.assertIn("스냅샷이 있는 VM 은 없습니다", after("스냅샷 있는 VM", "5개만", svc=with_snapshots(vms=False)))

    def test_how_many_in_a_pool(self):
        self.assertIn(f"'prod2' 은(는) 조건으로 {NOT}", head(ask("how many VMs in the prod2 pool?")))
        self.assertIn("전체 188대 중 63대", head(ask("how many VMs are in the dev resource pool?")))

    def test_a_version_turned_down_is_no_name(self):
        for q in ("vmx-15 말고 vmx-21 VM", "vmx-15 말고 VM 목록", "vmx-15 빼고 나머지 VM"):
            out = ask(q)
            self.assertEqual(set(names(out)), of(hw="vmx-21"), q)
            self.assertNotIn("빼지 못한", head(out), q)
        self.assertIn("빼지 못한 이름: vmx-15", head(ask("vmx-15 말고 호스트 목록")))

    def test_a_version_that_nothing_reads_is_said_not_to_be_left_out(self):
        for q, many in (("vmx-15 말고 스냅샷 있는 VM", 18), ("vmx-15 제외하고 스냅샷 오래된 VM", 18), ("vmx-15 말고 스냅샷 없는 VM", 170), ("vmx-15 빼고 VM 메모리 큰 순으로", 188), ("vmx-15 빼고 백업 안 된 VM", 188),
                        (f"vmx-15 빼고 {FULL} 만든 VM", made(FULL))):
            out = ask(q)
            self.assertEqual(len({r.get("name") or r.get("vm") for r in rows(out)}), many, (q, head(out)))
            self.assertIn("빼지 못한 이름: vmx-15", head(out), q)

    def test_the_rest_beside_a_version(self):
        for q, want in (("vmx-15 빼고 나머지 VM 5개", dict(hw="vmx-21")), ("vmx-15 제외 나머지 VM", dict(hw="vmx-21")), ("vmx-15 빼고 나머지 켜진 VM", dict(hw="vmx-21", off=False)), ("vmx-15 말고 꺼진 VM 목록", dict(hw="vmx-21", off=True)),
                        ("vmx-15 빼고 esx08 의 VM", dict(hw="vmx-21", host="esx08"))):
            got = set(names(ask(q)))
            self.assertEqual(got if "5개" not in q else len(got), of(**want) if "5개" not in q else 5, q)
            self.assertLessEqual(got, of(**want), q)

    def test_without_a_gpu_in_four_more_ways(self):
        for q in ("GPU 말고 VM 목록", "GPU 제외 VM 목록"):
            self.assertEqual(set(names(ask(q))), ALL - GPU, q)
        self.assertEqual(set(names(ask("VMs without GPU on esx08"))), of(host="esx08") - GPU)
        rest = ALL - GPU - of(host="esx08")
        self.assertEqual(set(names(ask("esx08 말고 GPU 없는 VM"))), rest)
        self.assertLess(set(names(ask("esx08 말고 GPU 없는 VM", "5개만"))), rest)
        for q in ("GPU 말고 CPU 많은 VM", "GPU 말고도 VM 목록", "GPU 제외 방법"):
            self.assertEqual(vm_conditions.as_without_gpu(q), "", q)

    def test_a_place_that_was_not_read_is_neither_in_nor_out(self):
        svc = D.build(60000)
        read, lost = svc.vim.collect, set(sorted(of(hw="vmx-15"))[:3])

        async def collect(kind, props):
            return [dict(r, **{"runtime.host": None}) if r.get("name") in lost and "runtime.host" in r else r for r in await read(kind, props)]
        svc.vim.collect = collect
        out = asyncio.run(svc.query(request="esx08 말고 vmx-15 VM", limit=300))
        self.assertEqual(set(names(out)), of(hw="vmx-15") - of(host="esx08") - lost)
        self.assertIn("3대는 어느 호스트에 있는지 읽지 못했습니다", head(out))

    def test_what_comes_after_those_of_a_cluster(self):
        out = ask("rainbow-cluster 의 GPU 없는 VM", "5개만")
        self.assertEqual(len(names(out)), 5)
        self.assertFalse(set(names(out)) & GPU)
        self.assertIn("rainbow-cluster 클러스터 조건도 함께 적용했습니다", head(out))


if __name__ == "__main__":
    unittest.main()
