"""Which host a VM is on is said also where nothing more of that host was read (QA of #1237, R1 and R4)."""
import asyncio
import types
import unittest

import demo_dryrun as D
from test_host_info import host, raw
from vcenter_mcp import host_info
from vcenter_mcp.pointing import host_of_asked
from vcenter_mcp.tools import slim_result, wire_len

VM, ON = "bvx-testvm01", "bvx-testvm01 은(는) esx09.rainbow.lab 에 있습니다."


def ask(q, cap=2800, pnic=None, info=None):
    svc = D.build(cap)
    if pnic:
        svc.vim.collect_pnic_health = pnic
    if info:
        read = svc.vim.collect_host_info

        async def changed():
            return info(await read())
        svc.vim.collect_host_info = changed
    return asyncio.run(svc.query(request=q))


class TestTheHostAlone(unittest.TestCase):
    def test_the_nics_were_not_read(self):
        async def down(*_a, **_k):
            raise RuntimeError("Connection timed out")
        for q in (f"{VM} 이 있는 호스트 NIC", f"{VM} 이 있는 호스트 NIC은?"):
            out = ask(q, pnic=down)
            self.assertEqual((out.get("ok"), out.get("error"), out.get("headline")), (True, None, f"{ON} NIC 상태는 읽지 못했습니다."), q)
        self.assertEqual(ask("esx09 NIC 상태", pnic=down).get("error"), "vim_request_failed")              # nothing of it was read

    def test_a_host_that_was_seen_is_not_said_to_be_missing(self):
        def without(got):
            return dict(got, hosts=[h for h in got["hosts"] if not h["name"].startswith("esx09")])
        for q in (f"{VM} 이 있는 호스트는?", f"{VM} 이 떠 있는 호스트 뭐야?", f"{VM} 이 있는 호스트 메모리 얼마나 남았어?"):
            out = ask(q, info=without)
            self.assertIn("esx09.rainbow.lab 에 있습니다. 그 호스트의 정보는 읽지 못했습니다.", str(out.get("headline")), q)
            self.assertNotIn("없습니다", str(out.get("headline")), q)
        self.assertEqual(ask("esx09 호스트 정보", info=without).get("error"), "not_found")

        async def then(q):
            svc = D.build(2800)
            read = svc.vim.collect_host_info

            async def changed():
                return without(await read())
            svc.vim.collect_host_info = changed
            await svc.query(request="esx08 버전")
            await svc.query(request=q)
            return await svc.query(request="그 호스트 버전")
        for q in (f"{VM} 이 있는 호스트는?", f"{VM} 이 있는 호스트 정보"):
            self.assertRegex(str(asyncio.run(then(q)).get("headline")), r"^esx09\.rainbow\.lab: ", q)

    def test_the_host_info_of_it(self):
        def without(got):
            return dict(got, hosts=[h for h in got["hosts"] if not h["name"].startswith("esx09")])
        for q in (f"{VM} 이 있는 호스트 정보", f"{VM} 이 돌고 있는 호스트 상세 정보"):
            out = ask(q, info=without)
            self.assertEqual((out.get("ok"), out.get("headline")), (True, f"{ON} 그 호스트에 대해 물으신 내용은 읽지 못했습니다."), q)

    def test_the_sdk_off_in_between_and_an_answer_that_is_another_tools(self):
        async def of(answer, *then):
            svc = D.build(2800)
            turn = svc._query_turn

            async def said(request, name="", *a, **k):
                return dict(answer) if "NIC" in request else await turn(request, name, *a, **k)
            svc._query_turn = said
            out = await svc.query(request=f"{VM} 이 있는 호스트 NIC")
            for q in then:
                out = await svc.query(request=q)
            return out
        self.assertEqual(asyncio.run(of({"error": "vim_unavailable"})).get("headline"), f"{ON} NIC 상태는 읽지 못했습니다.")
        sent = {"error": "vim_request_failed", "redirect": "other_tool", "other_tool": "ops_query"}
        self.assertEqual(asyncio.run(of(sent)).get("redirect"), "other_tool")
        # "그 호스트" and "이 VM" after it are the ones it named.
        self.assertRegex(str(asyncio.run(of({"error": "vim_request_failed"}, "그 호스트 버전")).get("headline")), r"^esx09\.rainbow\.lab: ")
        self.assertIn(VM, str(asyncio.run(of({"error": "vim_request_failed"}, "이 VM 메모리"))))

    def test_what_is_asked_of_the_nics_besides_is_not_their_state(self):
        for word, want in (("NIC", "NIC 상태"), ("nic은", "NIC 상태"), ("NIC가", "NIC 상태"), ("NIC 모델", "NIC 모델"), ("NIC 버전", "NIC 버전")):
            self.assertEqual(host_of_asked(f"{VM} 이 있는 호스트 {word}")[1], want, word)

    def test_the_line_in_front_never_takes_the_answer_past_its_cap(self):
        for cap in range(900, 1101, 5):
            out = ask(f"{VM} 이 있는 호스트는?", cap=cap)
            self.assertLessEqual(wire_len(slim_result(out)), cap)
            self.assertTrue(str(out.get("headline")).startswith(ON), cap)


class TestWhatWasNotReadIsNoNone(unittest.TestCase):
    def test_the_vms_of_a_host(self):
        hosts = [host("esx08", vms=("vm-1", "vm-2")), host("esx09")]
        hosts[1].pop("vm")
        hosts[1]["_unread"] = ["vm"]
        got = raw(*hosts, power={"vm-1": "poweredOn", "vm-2": "poweredOff"})
        rows = host_info.shape(got)
        self.assertEqual([(r["vms"], r["vms_on"]) for r in rows], [(2, 1), (None, None)])
        self.assertIn("VM 수는 읽지 못함", host_info.headline(rows[1:], named=True))
        self.assertIn("VM 2대(켜짐 1), VM 목록을 읽지 못한 호스트 1대는 뺌.", host_info.headline(rows))
        self.assertIn("| VM | 읽지 못함 |", host_info.single_table(rows[1]))
        self.assertEqual([host_info._cells(r)["VM(켜짐/전체)"] for r in rows], ["1/2", "—/—"])
        for r in rows + [None]:
            self.assertNotIn("VM 0대", host_info.headline([r] if r else rows[1:]))

    def test_a_list_only_left_out_is_empty(self):
        # Whether the collector sends an empty list for a host with no VM is not known; that it could not read one it says itself (missingSet).
        bare = host("esx09")
        bare.pop("vm")
        self.assertIn("VM 0대(켜짐 0)", host_info.headline(host_info.shape(raw(bare)), named=True))

    def test_what_the_collector_could_not_read(self):
        class Host:
            _moId = "host-1"

        class Kind:
            pass
        ns, first = types.SimpleNamespace, Host()
        spec = ns(**{k: lambda **kw: ns(**kw) for k in ("TraversalSpec", "ObjectSpec", "PropertySpec", "FilterSpec", "RetrieveOptions")})
        vim = ns(HostSystem=Host, VirtualMachine=Kind, ClusterComputeResource=type("Cluster", (), {}), view=ns(ContainerView=object), PropertyCollector=spec)
        for missing, want in (([ns(path="vm")], None), ([ns(path="config.graphicsInfo")], 0), (None, 0)):
            page = ns(token=None, objects=[ns(obj=first, propSet=[ns(name="name", val="esx08")], missingSet=missing)])
            content = ns(rootFolder=None, viewManager=ns(CreateContainerView=lambda *a: ns(Destroy=lambda: None)), propertyCollector=ns(RetrievePropertiesEx=lambda page=page, **kw: page))
            self.assertEqual(host_info.shape(host_info.collect_blocking(ns(RetrieveContent=lambda content=content: content), vim))[0]["vms"], want, missing)

    def test_the_power_of_them(self):
        rows = host_info.shape(raw(host("esx08", vms=("vm-1", "vm-2")), power={"vm-1": "poweredOn"}))
        self.assertIn("VM 2대(켜짐 읽지 못함)", host_info.headline(rows, named=True))

    def test_a_host_with_none_has_none(self):
        self.assertIn("VM 0대(켜짐 0)", host_info.headline(host_info.shape(raw(host("esx08"))), named=True))


if __name__ == "__main__":
    unittest.main()
