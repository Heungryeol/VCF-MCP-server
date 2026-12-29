"""A VM that is called like a host (159·158, 2026-12-28): "esx09-holodeck-911b 상세 정보 보여줘" said that no host has the name, of a VM that is there."""
import asyncio
import json
import unittest
from unittest import mock

import demo_dryrun
from vcenter_mcp import vmnamed as N

ESX, KR, TAGGED, DOTTED = "esx09-holodeck-911b", "ks-holodeck-911b", "[260905] esx09a-esx-07a", "esx05.vcf.lab"
ASKED = ("{} VM 상세 보여줘", "{} 상세 정보 보여줘", "{} VM 정보", "{} VM 상태", "{}의 VM 상태 알려줘", "{} VM 스냅샷", "{} 스냅샷 있어?", "{} 스냅샷 목록", "{} 의 사양 알려줘", "{} 전원 상태", "{} VM 디스크", "{} vm details")
NOT_ASKED = ("{} 말고 VM 상태", "{} 빼고 VM 목록", "{} 호스트 정보", "{} 에 있는 VM", "{} VM 목록", "{} VM 꺼줘", "{} VM 재부팅해줘", "{} 와 bvx-testvm01 VM 상태", "{} 상태 확인 방법", "{} 꺼지면 어떻게 돼?", "{} 안 켜져", "{}2 VM 상태",
             "어제 {} VM 스냅샷", "power off {} vm", "{} 최근 만든 VM")
HOSTS = ("esx08 VM 목록", "esx08 의 VM 상태", "esx08 상세", "esx08 상세 정보 보여줘", "esx08 VM 정보", "esx08.rainbow.lab 상태", "esx08 VM 스냅샷", "esx99 상세 정보", "esx08 하드웨어 정보")


def ask(text, name="", vm="", also=None):
    """`vm`: what the eighth VM is called. `also`: what is patched into the client."""
    with mock.patch.dict(demo_dryrun.VMS[7], {"name": vm} if vm else {}):
        svc = demo_dryrun.build(2800)
        for key, value in (also or {}).items():
            setattr(svc.vim, key, value)
        return asyncio.run(svc.query(request=text, name=name, limit=20))


def said(out, vm=""):
    text = json.dumps(out, ensure_ascii=False, sort_keys=True, default=str)
    return text.replace(vm, "<vm>") if vm else text


class TestTheAnswer(unittest.TestCase):
    def test_the_same_as_any_other_vm(self):
        for form in ASKED:
            want = said(ask(form.format(KR), KR, KR), KR)
            for vm in (ESX, DOTTED):
                for name in ("", vm):
                    self.assertEqual(said(ask(form.format(vm), name, vm), vm), want, (form, vm, name))

    def test_first_lines(self):
        for vm in (ESX, TAGGED, DOTTED):
            for text, name in ((f"{vm} VM 상세 보여줘", ""), (f"{vm} 상세 정보 보여줘", vm), (f"{vm.upper()} 상세 정보", ""), ("상세 정보 보여줘", vm)):
                self.assertTrue(ask(text, name, vm)["headline"].startswith(f"{vm}: 켜짐"), (text, name))
            self.assertEqual(ask(f"{vm} VM 스냅샷", "", vm)["resolved_name"], vm)

    def test_left_as_it_was(self):
        off = mock.patch("vcenter_mcp.vmnamed.host_like_asked", return_value="")
        for text, vm in [(f.format(ESX), ESX) for f in NOT_ASKED] + [(t, "") for t in HOSTS] + [(f"{TAGGED} VM 네트워크", TAGGED), (f"{ESX} 상세 정보", "")]:
            now = said(ask(text, "", vm))
            with off:
                self.assertEqual(now, said(ask(text, "", vm)), text)

    def test_a_host_of_the_name_or_lists_not_read(self):
        """The host keeps it, by its first label too; and so does every sentence where one of the lists was not read."""
        off = mock.patch("vcenter_mcp.vmnamed.host_like_asked", return_value="")
        for vm in ("esx08", "esx08.rainbow.lab"):
            for form in ASKED[:7]:
                now = said(ask(form.format(vm), "", vm))
                with off:
                    self.assertEqual(now, said(ask(form.format(vm), "", vm)), (form, vm))
        real = demo_dryrun.build(2800).vim.collect_map
        for kind in ("HostSystem", "VirtualMachine"):
            async def unread(of, *a, **k):
                if kind in str(of):
                    raise RuntimeError("not read")
                return await real(of, *a, **k)
            for text in (f"{ESX} 상세 정보 보여줘", f"{ESX} VM 스냅샷"):
                now = said(ask(text, "", ESX, {"collect_map": unread}))
                with off:
                    self.assertEqual(now, said(ask(text, "", ESX, {"collect_map": unread})), (kind, text))
                self.assertNotIn(f"{ESX}: 켜짐", now)

    def test_the_datastore_of_one(self):
        """With the name sent it was that VM's row, and as a VM's name the sentence listed every VM without it (QA 12-28)."""
        off = mock.patch("vcenter_mcp.vmnamed.host_like_asked", return_value="")
        for form in ("{} 데이터스토어", "{} 데이터스토어 알려줘", "{} 의 데이터스토어는?", "{} 데이터스토어 용량", "{} datastore", "show {} datastore"):
            now = ask(form.format(ESX), ESX, ESX)
            self.assertIn(ESX, said(now), form)
            with off:
                self.assertEqual(said(now), said(ask(form.format(ESX), ESX, ESX)), form)
        self.assertTrue(ask(f"{ESX} 데이터스토어", "", ESX)["headline"].startswith(f"{ESX} 데이터스토어: "))

    def test_two_vms_of_the_name(self):
        off = mock.patch("vcenter_mcp.vmnamed.host_like_asked", return_value="")
        with mock.patch.dict(demo_dryrun.VMS[9], {"name": ESX}):
            for form in ASKED:
                now = said(ask(form.format(ESX), "", ESX))
                with off:
                    self.assertEqual(now, said(ask(form.format(ESX), "", ESX)), form)
            self.assertIn("2대가 해당", ask(f"{ESX} VM 상세 보여줘", "", ESX)["headline"])

    def taken(self, text, vm, hosts=None):
        """(the VM read, which lists were read for it), with the hosts' names as `hosts`."""
        with mock.patch.dict(demo_dryrun.VMS[7], {"name": vm}):
            svc, read = demo_dryrun.build(2800), []
            real = svc.vim.collect_map

            async def counted(of, *a, **k):
                kind = "host" if "HostSystem" in str(of) else "vm"
                read.append(kind)
                return {str(i): {"name": n} for i, n in enumerate(hosts)} if kind == "host" and hosts is not None else await real(of, *a, **k)
            svc.vim.collect_map = counted
            return asyncio.run(svc._vm_called_like_a_host(text, "")), read

    def test_what_is_read_for_it(self):
        self.assertEqual(self.taken(f"{ESX} 상세", ESX), (ESX, ["host", "vm"]))
        for text in ("esx08 상세", "esx08.rainbow.lab VM 상태", "esx08 VM 목록", "esx08 esx09 상태"):
            self.assertEqual(self.taken(text, ESX), ("", ["host"]), text)
        for text in ("esxi 상태", "ESX 정보", "bvx-testvm01 VM 상태", "호스트 상태"):
            self.assertEqual(self.taken(text, "esxi"), ("", []), text)
        self.assertEqual(self.taken("[260905] esx08 상세", "[260905] esx08")[0], "[260905] esx08")
        self.assertEqual(self.taken("[esx08] 상세", "esx08")[0], "")            # brackets of the sentence's own: the host has the name

    def test_hosts_that_are_not_known(self):
        """No host at all, or one without a name: whether a host has the name is not known."""
        self.assertEqual(self.taken(f"{ESX} 상세", ESX, ["esx08.rainbow.lab"])[0], ESX)
        for hosts in ([], [""], ["esx08.rainbow.lab", ""]):
            self.assertEqual(self.taken(f"{ESX} 상세", ESX, hosts), ("", ["host"]), hosts)


class TestWhichSentences(unittest.TestCase):
    def test_read(self):
        names = [ESX, "bvx-testvm01", TAGGED, "esx09-holodeck"]
        for form in ASKED:
            for vm in (ESX, TAGGED, "esx09-holodeck"):
                text = form.format(vm)
                self.assertEqual(N.called_like_a_host(names, N.host_like_asked(text), ""), vm, text)
        for form in NOT_ASKED:
            text = N.host_like_asked(form.format(ESX))
            self.assertFalse(text and N.called_like_a_host(names, text), form)
        self.assertEqual(N.called_like_a_host(names, f"{ESX} 상세", "esx09"), "")               # the model's name is another
        self.assertEqual(N.host_like_asked("bvx-testvm01 VM 상태"), "")                           # nothing is read for it
        self.assertEqual(N.host_like_asked("호스트 상태"), "")


if __name__ == "__main__":
    unittest.main()
