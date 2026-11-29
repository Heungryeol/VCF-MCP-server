"""#655 follow-up batch (vCenter rows that live outside kb.py): K-34, K-19, K-18, K-32.

  K-34  `vcenter_query("Show hosts.")` -- the model's English -- opened a KB article about NIC errors and the agent
        said it "couldn't find any hosts" (159, 11-15). The whole-sentence shape "show <kind>" is the list.
  K-19  "ESXi Host 버전 정보 보여줘" was offered "ESXi 호스트 버전 정보 보여줘" -- its own question in the other language.
  K-18  "VDS 상태 의미" is the distributed switch list and offered "분산 스위치 목록 보여줘" -- the same table again.
  K-32  "지난주 생성된 VM" put a VM made within an hour of Monday 00:00 in the other week when a daylight-saving
        change lay between then and now (VC_TZ with DST; Asia/Seoul has none).

Each judgement has its neighbours next to it: the sentences that must stay where main had them.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_followups_655_batch
"""
import asyncio
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from vcenter_mcp import suggest, tools, vim_client            # noqa: E402
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                   # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result        # noqa: E402

# The article the lab opened for "Show hosts." (KB 341594's shape: hosts, NICs, "show"), among filler.
PAGES = {
    "kb-341594.html": ("<html><head><title>ESXi hosts show NIC errors after a firmware update</title></head><body>"
                       "<h2>Resolution</h2><p>If any NICs show errors on the hosts, consult with the hardware vendor. "
                       "List the hosts' NIC statistics with esxcli network nic stats get and compare the hosts.</p>"
                       "<h2>Additional Information</h2><p>Before replacing a NIC, list the VMs and the hosts on the "
                       "affected cluster and move the VMs to other hosts. Keep the list of hosts for the vendor.</p>"
                       "</body></html>"),
}

TAKEN = {
    "Show hosts.": "list hosts", "show hosts": "list hosts", "SHOW HOSTS": "list hosts",
    "show me the hosts": "list hosts", "show all the hosts.": "list hosts", "display hosts": "list hosts",
    "please show hosts": "list hosts", "Show me all the hosts!": "list hosts",
    # R720-2: an ESXi word before hosts, and the singular, are the same list.
    "Show ESXi hosts.": "list hosts", "Show all ESXi hosts": "list hosts", "show host": "list hosts",
    "show vm": "list VMs", "show datastore": "list datastores",
    "Show VMs.": "list VMs", "show vms": "list VMs",
    "show virtual machines": "list virtual machines", "display all virtual  machines.": "list virtual machines",
    "show me all the VMs": "list virtual machines",       # an English sentence keeps its English offers
    "show clusters": "list clusters", "Show datastores.": "list datastores", "show all networks": "list networks",
}
# Every one of these keeps the sentence it came with: a filter, a name, a number, a document, a question, another verb.
NOT_TAKEN = (
    "Show hosts?", "hosts", "list hosts", "show the rest", "show hosts with errors",
    "show hosts in maintenance mode", "show host certificate renewal steps", "show me how to add hosts",
    "show hosts and vms", "show esx08 hosts", "show 10 hosts", "show hosts on rainbow-cluster",
    "show powered off VMs", "show VM sc-fill01", "show hosts 보여줘", "호스트 show", "show hosts KB",
    "show KB 318352", "show host profiles", "show distributed switches", "show alarms", "show licenses",
    "Show hosts not responding", "show datastores 20%", "show VMs created last week", "show networks MTU",
    "show me", "show", "show all", "show vms.txt", "show hosts;", "호스트 보여줘", "Show hosts. Then list VMs.",
    "why does show hosts fail", "how to show hosts in esxcli", "show hostsa", "xshow hosts", "show ghosts",
    "show me all of the hosts", "", None,
)


def _kb_dir():
    root = tempfile.mkdtemp()
    files = dict(PAGES)
    for n in range(60):
        files[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore capacity note {n}</title></head><body>"
                                      f"<h2>Resolution</h2><p>Review datastore {n} capacity and check the cluster "
                                      f"status.</p></body></html>")
    with tarfile.open(os.path.join(root, "kb.tar"), "w") as archive:
        for name, body in files.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return root


def _service(cap=2800, kb_source=""):
    demo_dryrun.build(cap)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=cap, enable_vim=True,
                 lean_tools=True, turn_memory="global", kb_source=kb_source)
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


def _ask(svc, sentence, **more):
    return asyncio.run(svc.query(request=sentence, limit=15, **more))


class TestShowKindIsTheList(unittest.TestCase):
    """K-34: the judgement itself -- an allowlist of one whole-sentence shape."""

    def test_the_asked_shape_becomes_the_list_sentence(self):
        for sentence, listed in TAKEN.items():
            self.assertEqual(tools.plain_english_list(sentence), listed, sentence)

    def test_every_other_sentence_comes_back_as_given(self):
        for sentence in NOT_TAKEN:
            self.assertIs(tools.plain_english_list(sentence), sentence, sentence)

    def test_each_kind_is_a_list_the_service_answers(self):
        # The rewrite is only as good as the "list <kind>" it lands on: every target answers, with rows.
        svc = _service()
        for listed in sorted(set(TAKEN.values())):
            out = _ask(svc, listed)
            self.assertTrue(out.get("ok") and not out.get("error"), (listed, out.get("error")))
            self.assertTrue(out.get("data") or out.get("reply"), listed)


class TestShowHostsThroughTheService(unittest.TestCase):

    def test_without_documents_it_is_the_host_list_not_no_match(self):
        svc = _service()
        shown = _ask(svc, "Show hosts.")
        listed = _ask(_service(), "list hosts")
        self.assertEqual((shown.get("used") or {}).get("query"), "host_info", shown.get("error"))
        self.assertEqual(shown.get("headline"), listed.get("headline"))
        self.assertIn("esx08", str(shown.get("reply") or shown.get("data")))

    def test_the_caps_keep_the_same_route(self):
        for cap in (1500, 1000):
            out = _ask(_service(cap), "Show hosts.")
            self.assertEqual((out.get("used") or {}).get("query"), "host_info", (cap, out.get("error")))

    def test_the_offers_stay_in_the_language_main_gave_them(self):
        english = slim_result(_ask(_service(), "show me all the VMs")).get("next") or []
        self.assertIn("show the rest", english)
        korean = slim_result(_ask(_service(), "Show VMs.")).get("next") or []
        self.assertIn("나머지 보여줘", korean)

    def test_a_name_or_a_filter_argument_leaves_the_sentence_alone(self):
        # The model's `name`/`query` say more than the sentence: the named paths decide, as on main.
        svc = _service()
        named = _ask(svc, "Show hosts.", name="esx08")
        self.assertNotEqual((named.get("used") or {}).get("query"), "host_info", named.get("headline"))

    def test_the_neighbours_keep_their_answers(self):
        svc = _service()
        self.assertEqual(_ask(svc, "show the rest").get("error"), _ask(_service(), "show the rest").get("error"))
        self.assertEqual(_ask(_service(), "hosts").get("error"), "no_match")
        self.assertEqual(_ask(_service(), "Show hosts?").get("error"), "no_match")


class TestShowHostsWithTheDocumentsLoaded(unittest.TestCase):
    """What the lab saw: with a KB loaded the sentence opened an article."""

    @classmethod
    def setUpClass(cls):
        cls.kbdir = _kb_dir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.kbdir, ignore_errors=True)

    def _svc(self):
        svc = _service(kb_source=self.kbdir)
        self.assertTrue(svc.kb.available())
        return svc

    def test_show_hosts_is_the_host_list_not_an_article(self):
        for sentence in ("Show hosts.", "show hosts", "show me the hosts"):
            out = _ask(self._svc(), sentence)
            self.assertNotEqual(out.get("source"), "kb", (sentence, out.get("headline")))
            self.assertEqual((out.get("used") or {}).get("query"), "host_info", (sentence, out.get("headline")))

    def test_show_vms_is_the_vm_list_not_a_miss(self):
        out = _ask(self._svc(), "Show VMs.")
        self.assertEqual((out.get("used") or {}).get("op_id"), "get_api_vcenter_vm", out.get("headline"))

    def test_an_open_document_does_not_swallow_the_list(self):
        # While an article is open, a short English fragment whose words are all in one of its sections reads on
        # there: a typed "list VMs" opens "Additional Information" of this page (K-14, left as it is). The bare
        # "show <kind>" asks for the inventory and is not such a fragment.
        svc = self._svc()
        self.assertEqual(_ask(svc, "KB 341594").get("source"), "kb")
        self.assertIn("Additional Information", str(_ask(svc, "list VMs").get("headline")))     # the trap is set
        self.assertEqual(_ask(svc, "KB 341594").get("source"), "kb")
        out = _ask(svc, "Show VMs.")
        self.assertEqual((out.get("used") or {}).get("op_id"), "get_api_vcenter_vm", out.get("headline"))

    def test_a_fragment_of_the_open_page_still_reads_on_in_it(self):
        svc = self._svc()
        _ask(svc, "KB 341594")
        out = _ask(svc, "NIC statistics")
        self.assertEqual(out.get("source"), "kb", out.get("headline"))
        self.assertIn("341594", str(out.get("headline")))

    def test_a_document_sentence_with_show_in_it_still_opens_the_article(self):
        # The neighbour main answered from the documents: more than the bare shape, so it is not taken.
        for sentence in ("show hosts NIC errors", "KB 341594"):
            out = _ask(self._svc(), sentence)
            self.assertEqual(out.get("source"), "kb", (sentence, out.get("error"), out.get("headline")))
            self.assertIn("341594", str(out.get("headline")), sentence)


class TestTheSameQuestionInTheOtherLanguage(unittest.TestCase):
    """K-19."""

    SAME = (("ESXi Host 버전 정보 보여줘", "ESXi 호스트 버전 정보 보여줘"), ("ESXi hosts 버전 정보 보여줘", "ESXi 호스트 버전 정보 보여줘"),
            ("가상 머신 목록 보여줘", "VM 목록 보여줘"), ("가상머신 목록 보여줘", "VM 목록 보여줘"),
            ("VMs 목록 보여줘", "VM 목록 보여줘"), ("list virtual machines", "list VMs"),
            ("list powered-off virtual machine", "list powered-off VMs"), ("Host 목록 보여줘.", "호스트 목록 보여줘"))
    # Other words that merely contain the letters, and sentences that differ in what they ask.
    DIFFERENT = (("ghost 목록 보여줘", "g호스트 목록 보여줘"), ("hostname 보여줘", "호스트name 보여줘"),
                 ("vmk 목록 보여줘", "vm 목록 보여줘"), ("vmsa 목록", "vm 목록"), ("vmsa 목록", "vma 목록"), ("Host 목록 보여줘", "VM 목록 보여줘"),
                 ("호스트 목록 보여줘", "ESXi 호스트 버전 정보 보여줘"), ("꺼져 있는 가상 머신만 보여줘", "VM 목록 보여줘"),
                 ("list hosts", "list powered-off hosts"), ("", "호스트 목록 보여줘"))

    def test_the_kind_in_either_language_is_the_same_question(self):
        for a, b in self.SAME:
            self.assertTrue(suggest._same_question(a, b), (a, b))
            self.assertTrue(suggest._same_question(b, a), (b, a))

    def test_other_words_and_other_questions_are_not(self):
        for a, b in self.DIFFERENT:
            self.assertFalse(suggest._same_question(a, b), (a, b))

    def test_the_answer_does_not_offer_its_own_question(self):
        svc = _service()
        for asked in ("ESXi Host 버전 정보 보여줘", "꺼져 있는 가상 머신만 보여줘", "list powered-off virtual machines"):
            offered = slim_result(_ask(svc, asked)).get("next") or []
            self.assertGreaterEqual(len(offered), 2, (asked, offered))
            self.assertFalse([n for n in offered if suggest._same_question(n, asked)], (asked, offered))
        self.assertNotIn("ESXi 호스트 버전 정보 보여줘", slim_result(_ask(_service(), "ESXi Host 버전 정보 보여줘"))["next"])
        self.assertNotIn("꺼져 있는 VM만 보여줘", slim_result(_ask(_service(), "꺼져 있는 가상 머신만 보여줘"))["next"])

    def test_a_different_question_keeps_the_offer(self):
        self.assertIn("ESXi 호스트 버전 정보 보여줘", slim_result(_ask(_service(), "유지보수 모드인 호스트 있어?"))["next"])
        self.assertIn("꺼져 있는 VM만 보여줘", slim_result(_ask(_service(), "VM 목록 보여줘"))["next"])


class TestAnOfferDoesNotRedrawTheTable(unittest.TestCase):
    """K-18: the bare list of the fleet query that just answered, whole, is not a next question."""

    def _next(self, sentence, **more):
        out = _ask(_service(), sentence, **more)
        return (out.get("used") or {}).get("query"), slim_result(out).get("next") or [], out

    def test_the_whole_table_does_not_offer_itself(self):
        for sentence, key, own in (("VDS 상태 의미", "dvs_list", "분산 스위치 목록 보여줘"),
                                   ("분산 스위치 상태 의미", "dvs_list", "분산 스위치 목록 보여줘"),
                                   ("분산 스위치 목록", "dvs_list", "분산 스위치 목록 보여줘"),
                                   ("클러스터 현황", "clusters", "클러스터 목록 보여줘")):
            used, offered, _ = self._next(sentence)
            self.assertEqual(used, key, sentence)
            self.assertNotIn(own, offered, sentence)
            self.assertGreaterEqual(len(offered), 2, (sentence, offered))

    def test_every_offer_left_is_another_table(self):
        # Chips lead where they say: each one answers, and none of them is the query the answer came from.
        used, offered, _ = self._next("VDS 상태 의미")
        for chip in offered:
            key, _, out = self._next(chip)
            self.assertTrue(out.get("ok") and not out.get("error"), (chip, out.get("error")))
            self.assertNotEqual(key, used, chip)

    def test_a_narrowed_answer_keeps_its_whole_list_offer(self):
        # "mgmt-cluster 상태" is one cluster's row: the whole list is a different table there, and stays offered.
        used, offered, out = self._next("포트그룹 상태 의미")
        self.assertEqual(used, "dvportgroup_list")
        self.assertTrue(out.get("matched"))
        self.assertIn("분산 포트그룹 목록 보여줘", offered)

    def test_one_cluster_by_name_keeps_the_whole_cluster_list_offer(self):
        # R720-1: a fleet answer narrowed by name carries only resolved_name; the whole list chip had gone.
        for sentence, name in (("rainbow-cluster 클러스터 현황", ""), ("클러스터 현황", "rainbow-cluster")):
            svc = _service()
            out = _ask(svc, sentence, name=name) if name else _ask(svc, sentence)
            self.assertIn("클러스터 목록 보여줘", out.get("next") or [], (sentence, name, out.get("next")))

    def test_the_skip_is_only_the_bare_list_of_the_same_whole_query(self):
        whole = {"used": {"source": "vsphere-sdk", "query": "dvs_list"}}
        skip = tools._redraws(whole)
        self.assertTrue(skip("분산 스위치 목록 보여줘"))
        self.assertFalse(skip("분산 포트그룹 목록 보여줘"))          # another query
        self.assertFalse(skip("VM 목록 보여줘"))                     # no fleet query at all
        self.assertFalse(skip("분산 스위치 MTU 9000 인 것만 보여줘"))  # not a bare list
        self.assertFalse(skip(""))
        for narrowed in ({"matched": "1 of 3"}, {"filter": "power: 1 of 3"}, {"showing": "15 of 63"}, {"more": "yes"}):
            self.assertIsNone(tools._redraws(dict(whole, **narrowed)), narrowed)
        self.assertIsNone(tools._redraws({"used": {"op_id": "get_api_vcenter_vm"}}))    # REST answers name no fleet query
        self.assertIsNone(tools._redraws({"used": "vsphere-sdk"}))
        self.assertIsNone(tools._redraws({}))

    def test_the_top_up_of_a_short_list_does_not_redraw_it_either(self):
        # An answer that reached the end with fewer than two offers is topped up by a second caller (_at_least_two):
        # the same rule there, or the table comes back by the other door.
        whole = {"ok": True, "status": 200, "used": {"source": "vsphere-sdk", "query": "dvs_list"},
                 "data": {"columns": ["name", "version", "hosts", "portgroups", "ports", "mtu", "uuid"], "rows": []},
                 "headline": "분산 스위치 1개를 표시합니다."}
        _service()._at_least_two(whole, "VDS 상태 의미")
        self.assertEqual(whole.get("next"), ["분산 포트그룹 목록 보여줘", "VM 목록 보여줘"])
        narrowed = dict(whole, matched="1 of 3")
        narrowed.pop("next")
        _service()._at_least_two(narrowed, "ks-mgmt-vds01 상태")
        self.assertIn("분산 스위치 목록 보여줘", narrowed.get("next") or [])

    def test_fill_to_two_without_a_skip_is_as_before(self):
        self.assertEqual(suggest.fill_to_two([], subject="dvs", korean=True, request="VDS 상태 의미"),
                         ["분산 스위치 목록 보여줘", "분산 포트그룹 목록 보여줘"])
        self.assertEqual(suggest.fill_to_two([], subject="dvs", korean=True, request="VDS 상태 의미",
                                             skip=lambda line: line.startswith("분산 스위치")),
                         ["분산 포트그룹 목록 보여줘", "VM 목록 보여줘"])


class _Clock(datetime):
    """datetime with a fixed now(): the product and the test read one instant (K-32, second half)."""
    FIXED = None

    @classmethod
    def now(cls, tz=None):
        return cls.FIXED.astimezone(tz) if tz is not None else cls.FIXED.replace(tzinfo=None)


def _zone(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:                                           # noqa: BLE001 -- no tzdata on this machine
        return None


class TestTheWeekAcrossADaylightSavingChange(unittest.TestCase):
    """K-32: New York left daylight saving on Sunday 2026-11-01 02:00. Seen from Tuesday 11-03 10:00 EST, a VM made
    Monday 10-26 00:30 EDT is last week's (Mon 10-26 .. Sun 11-01); wall-clock subtraction put it at Sunday 23:30."""

    def setUp(self):
        self._tz, self._datetime = os.environ.get("VC_TZ"), vim_client.datetime
        vim_client.datetime = _Clock

    def tearDown(self):
        vim_client.datetime = self._datetime
        if self._tz is None:
            os.environ.pop("VC_TZ", None)
        else:
            os.environ["VC_TZ"] = self._tz

    def _rows(self, now_utc, made_utc):
        _Clock.FIXED = now_utc
        return [{"name": name, "_age_hours": (now_utc - made).total_seconds() / 3600.0} for name, made in made_utc]

    @unittest.skipIf(_zone("America/New_York") is None, "no tzdata here")
    def test_a_vm_made_just_after_monday_midnight_is_in_that_week(self):
        os.environ["VC_TZ"] = "America/New_York"
        now = datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc)                  # Tue 10:00 EST
        made = [("monday-0030-edt", datetime(2026, 10, 26, 4, 30, tzinfo=timezone.utc)),    # Mon 10-26 00:30 EDT
                ("sunday-2330-edt", datetime(2026, 10, 26, 3, 30, tzinfo=timezone.utc)),    # Sun 10-25 23:30 EDT
                ("this-monday-0030-est", datetime(2026, 11, 2, 5, 30, tzinfo=timezone.utc))]
        last = vim_client._created_refine(self._rows(now, made), "지난주 생성된 VM")
        self.assertEqual([r["name"] for r in last], ["monday-0030-edt"])
        this = vim_client._created_refine(self._rows(now, made), "이번주 생성된 VM")
        self.assertEqual([r["name"] for r in this], ["this-monday-0030-est"])

    @unittest.skipIf(_zone("America/New_York") is None, "no tzdata here")
    def test_a_vm_made_in_the_repeated_hour_is_this_week(self):
        # R720-3: now is the second 01:13 (EST) of 11-01; a VM made at the first 01:36 (EDT), 37 minutes ago.
        os.environ["VC_TZ"] = "America/New_York"
        now = datetime(2026, 11, 1, 6, 13, tzinfo=timezone.utc)                  # Sun 01:13 EST
        made = [("first-0136-edt", datetime(2026, 11, 1, 5, 36, tzinfo=timezone.utc))]   # Sun 01:36 EDT
        this = vim_client._created_refine(self._rows(now, made), "이번주 생성된 VM")
        self.assertEqual([r["name"] for r in this], ["first-0136-edt"])

    def test_seoul_has_no_change_and_reads_the_same_weeks(self):
        os.environ["VC_TZ"] = "Asia/Seoul"
        now = datetime(2026, 11, 3, 1, 0, tzinfo=timezone.utc)                   # Tue 10:00 KST
        kst = timezone(timedelta(hours=9))
        made = [("last-monday-0030", datetime(2026, 10, 26, 0, 30, tzinfo=kst)),
                ("sunday-before-2330", datetime(2026, 10, 25, 23, 30, tzinfo=kst)),
                ("this-monday-0030", datetime(2026, 11, 2, 0, 30, tzinfo=kst))]
        last = vim_client._created_refine(self._rows(now, made), "지난주 생성된 VM")
        self.assertEqual([r["name"] for r in last], ["last-monday-0030"])
        this = vim_client._created_refine(self._rows(now, made), "이번주 생성된 VM")
        self.assertEqual([r["name"] for r in this], ["this-monday-0030"])


if __name__ == "__main__":
    unittest.main()
