"""A host name on a VM sweep narrows it to that host (157, 2026-10-20):
"esx10 에 올라간 VM 목록 보여줘" listed every VM of every host.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vms_on_a_host
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.tools import slim_result                 # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 15), **kw)))


def hosts_in(out):
    table = out.get("data", {}).get("table", "") if isinstance(out.get("data"), dict) else ""
    return {line.split("|")[2].strip() for line in table.split("\n")[2:] if line.count("|") > 3}


class TestVmsOnAHost(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(cap=2800)

    def test_the_list_is_that_hosts_only(self):
        for q in ("esx10 에 올라간 VM 목록 보여줘", "esx10.rainbow.lab 에 올라간 VM 목록", "esx10 호스트의 VM 목록"):
            out = ask(self.svc, q)
            self.assertEqual(hosts_in(out), {"esx10.rainbow.lab"}, q)
            self.assertEqual(out.get("resolved_name"), "esx10.rainbow.lab", q)
            self.assertTrue(out["headline"].startswith("esx10.rainbow.lab 의 VM 47대"), out["headline"])

    def test_the_rest_continues_within_the_host(self):
        ask(self.svc, "esx10 에 올라간 VM 목록 보여줘")
        out = ask(self.svc, "나머지 보여줘")
        self.assertEqual(hosts_in(out), {"esx10.rainbow.lab"})
        self.assertEqual(out.get("page"), "16-30 of 47")

    def test_a_power_word_still_filters_and_the_state_column_stays_on_the_16k_cap(self):
        out = ask(self.svc, "esx10 에서 꺼진 VM 목록")
        self.assertEqual(hosts_in(out), {"esx10.rainbow.lab"})
        self.assertIn("16대가 해당", out["headline"])
        self.assertIn("| power_state |", out["data"]["table"].split("\n")[0])
        # On a 1,000-char cap the constant column still goes, as before.
        out = ask(demo_dryrun.build(cap=1000), "esx10 에서 꺼진 VM 목록")
        self.assertNotIn("power_state", out["data"]["table"].split("\n")[0])

    def test_the_count_question_keeps_its_summary(self):
        out = ask(self.svc, "esx10 에 올라간 VM 몇 대야?")
        self.assertEqual(out["headline"], "호스트 esx10.rainbow.lab: 47대.")

    def test_an_unknown_host_is_not_found(self):
        out = ask(self.svc, "esx99 에 올라간 VM 목록")
        self.assertEqual(out.get("error"), "not_found")

    def test_the_per_host_breakdown_and_a_named_vm_are_unchanged(self):
        out = ask(self.svc, "호스트별로 VM이 몇 대 올라가 있어?")
        self.assertIn("호스트 4개", out["headline"])
        out = ask(self.svc, "bvx-testvm01 이 어느 호스트에서 돌고 있어?")
        self.assertEqual(hosts_in(out), {"esx09.rainbow.lab"})


if __name__ == "__main__":
    unittest.main()


class TestTheDigitsOfAHostName(unittest.TestCase):
    """QA #14 M2: "esx09 VM 목록" was read as "9 VMs" and cut the list."""

    def test_a_host_names_digits_are_not_a_count(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "esx09 VM 목록")
        self.assertTrue(out["headline"].startswith("esx09.rainbow.lab 의 VM 47대 — 47대 중 15대"), out["headline"])   # the default page, not 9
        out = ask(svc, "VM 9대 보여줘")
        self.assertIn("9대를 표시합니다", out["headline"])



class TestADatastoreNamedLikeAHost(unittest.TestCase):
    """157, 2026-10-26: "esx09-datastore-bay8 데이터스토어의 작동중인 VM 보여줘" was read
    as host esx09-datastore-bay8 and answered "이라는 이름의 호스트가 없습니다"."""

    def setUp(self):
        self.saved = demo_dryrun.STORES[0]["name"]
        demo_dryrun.STORES[0]["name"] = "esx09-datastore-bay8"
        self.svc = demo_dryrun.build(cap=2800)

    def tearDown(self):
        demo_dryrun.STORES[0]["name"] = self.saved

    def stores_in(self, out):
        table = out.get("data", {}).get("table", "") if isinstance(out.get("data"), dict) else ""
        return {line.split("|")[2].strip() for line in table.split("\n")[2:] if line.count("|") > 3}

    def test_the_vms_on_that_datastore(self):
        for q in ("esx09-datastore-bay8 데이터스토어의 VM 보여줘",
                  "esx09-datastore-bay8 데이터스토어의 꺼진 VM 보여줘",
                  "esx09-datastore-bay8 datastore VM list"):
            out = ask(self.svc, q)
            self.assertNotEqual(out.get("error"), "not_found", (q, out))
            self.assertEqual(self.stores_in(out), {"esx09-datastore-bay8"}, q)

    def test_the_datastore_also_in_name(self):
        # 157, 2026-10-26: Gemma put the datastore in `name` too, and the REST path answered
        # with the datastore's own row ("VM 목록을 찾을 수 없습니다").
        # The demo's REST datastore list ignores ?names=, so the old path also ended on the
        # sweep here; the log says which way the name went.
        with self.assertLogs("vcenter_mcp.tools", level="INFO") as logs:
            out = ask(self.svc, "esx09-datastore-bay8 데이터스토어의 VM 보여줘", name="esx09-datastore-bay8")
        # Either reading of the name answers: #80's (the sweep narrowed to the datastore) or
        # qa/rehearsal-1026's earlier hook (the datastore's own VM list), which runs first.
        self.assertTrue(any("is the datastore the sentence names" in line
                            or "named datastore" in line for line in logs.output), logs.output)
        self.assertFalse(any("names=esx09-datastore-bay8" in line for line in logs.output), logs.output)
        # The earlier hook's table carries no datastore column (every row would say the same
        # name); its resolved_name says which datastore the rows are on.
        self.assertTrue(self.stores_in(out) == {"esx09-datastore-bay8"}
                        or out.get("resolved_name") == "esx09-datastore-bay8", out)

    def test_a_vm_in_name_is_still_a_vm(self):
        out = ask(self.svc, "bvx-testvm01 VM 이 쓰는 데이터스토어 보여줘", name="bvx-testvm01")
        self.assertTrue(out["headline"].startswith("bvx-testvm01 데이터스토어: "), out["headline"])

    def test_running_is_a_power_word(self):
        # Every VM on datastore-0 of the demo is powered off.
        out = ask(self.svc, "esx09-datastore-bay8 데이터스토어의 작동중인 VM 보여줘")
        self.assertNotEqual(out.get("error"), "not_found", out)
        self.assertIn("0대", out.get("headline", ""), out)

    def test_a_host_name_is_still_a_host(self):
        out = ask(self.svc, "esx10 에 올라간 VM 목록 보여줘")
        self.assertTrue(out["headline"].startswith("esx10.rainbow.lab 의 VM 47대"), out["headline"])
