"""The host of Avi's service engines in its one-service check, read from vCenter where Avi gives none (#959 A-04,
avisehost.fill; 159 check 12-06: a VCF-integrated engine has no host_ref, so every host cell was "-").

The gateway asks vCenter "VM 호스트 배치 보여줘" with name=<engine> -- one call per engine name, at most avisehost.LOOKUP
-- and writes the host into the cell Avi left "-". A host Avi gave is never asked about; what vCenter does not give for
sure stays "-", and when nothing was filled the answer is Avi's, byte for byte.

The fixtures are this file's own: Avi's fake controller (servers/avi-mcp/tests/test_check.py) with its two engines'
host_ref taken out and their names made two of the demo vCenter's VMs, so vCenter's own code answers the lookup.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first

from brcm_mcp import avisehost  # noqa: E402
from brcm_mcp.vmtopo import wire_len  # noqa: E402

SE_HEAD = "| 가상 서비스 | 서비스 엔진 | 역할 | 상태 | 연결 | 호스트 |\n|---|---|---|---|---|---|"


def check_payload(engines, cut=0, used=True):
    """Avi's check answer as service_check writes it: the verdict, the VS table, the engine table (with Avi's own cut
    line when `cut`), the pool table, the notes; `engines` the engine rows in the table's order."""
    rows = "\n".join(f"| {vs} | {se} | {role} | UP | 예 | {host} |" for vs, se, role, host in engines)
    reply = ("Avi 'web-vs' 점검 — 확인한 항목에서는 이상이 없습니다\n\n"
             "| 가상 서비스 | 상태 | 헬스 | VIP | 포트 |\n|---|---|---|---|---|\n| web-vs | UP | 90.0 | 10.0.0.10 | 443 |\n\n"
             + SE_HEAD + "\n" + rows + (f"\n…외 {cut}개는 줄였습니다(상한)." if cut else "")
             + "\n\n| 풀 | 서버 | 이름 | 상태 | 사유 |\n|---|---|---|---|---|\n| web-pool | 10.1.1.1:80 | - | UP |  |\n\n"
             "- Avi 안쪽만 본 결과입니다 — 클라이언트에서 VIP 까지의 네트워크(NSX·물리)는 확인하지 않았습니다.")
    out = {"kind": "check", "source": "avi", "found": 1, "complete": True, "verdict": [], "verdict_count": 0,
           "members": [{"pool": "web-pool", "ip": "10.1.1.1", "state": "UP"}], "member_count": 1,
           "engines": [{"vs": vs, "se": se, "state": "UP", "host": host} for vs, se, _r, host in engines],
           "traffic": [], "next": ["Avi 알림 보여줘", "Avi 서비스 엔진 상태 보여줘"], "reply": reply}
    if used:
        out["used"] = {"version": "32.1.3", "tenant": "admin"}
    return out


def vc_placement(rows, labels=False):
    """vCenter's vm_placement answer for one name (slim_result's markdown table)."""
    head = "| 이름 | 호스트 | 클러스터 | 전원 |" if labels else "| name | host | cluster | power_state |"
    table = head + "\n|---|---|---|---|\n" + "\n".join(f"| {n} | {h} | cl01 | poweredOn |" for n, h in rows)
    return {"ok": True, "status": 200, "matched": f"{len(rows)} of 188",
            "data": {"_format": "markdown", "columns": [], "table": table}, "headline": f"전체 188대 중 {len(rows)}대가 해당합니다."}


NOT_FOUND = {"error": "not_found", "detail": "no VM named 'x'", "headline": "'x' 이라는 이름의 VM 이 없습니다."}
TWO = (("Avi-se-a", "주", "-"), ("Avi-se-b", "대기", "-"))


def fill(payload, answers, limit=None, seen=None):
    """avisehost.fill with vCenter answering `answers[name]` (a payload, or an Exception to raise)."""
    async def call(tool, arguments):
        if seen is not None:
            seen.append((tool, dict(arguments)))
        got = answers.get(arguments.get("name"), NOT_FOUND) if isinstance(answers, dict) else answers
        if isinstance(got, Exception):
            raise got
        return got
    return asyncio.run(avisehost.fill(payload, call, limit))


def se_rows(reply):
    lines = reply.split("\n")
    at = lines.index(SE_HEAD.split("\n")[0])
    out = []
    for line in lines[at + 2:]:
        if not line.startswith("|"):
            break
        out.append([c.strip() for c in line.strip()[1:-1].split("|")])
    return out


def hosts(reply):
    return [r[5] for r in se_rows(reply)]


def with_vs(engines, vs="web-vs"):
    return [(vs,) + e for e in engines]


class TestTheCells(unittest.TestCase):
    def test_two_engines_without_a_host_are_asked_one_call_each_and_filled(self):
        seen = []
        payload = check_payload(with_vs(TWO))
        before = json.dumps(payload, ensure_ascii=False)
        out, why = fill(payload, {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")]),
                                  "Avi-se-b": vc_placement([("Avi-se-b", "esx10.lab")])}, seen=seen)
        self.assertEqual(why, "")
        self.assertEqual(seen, [("vcenter_query", {"request": "VM 호스트 배치 보여줘", "name": "Avi-se-a"}),
                                ("vcenter_query", {"request": "VM 호스트 배치 보여줘", "name": "Avi-se-b"})])
        self.assertEqual(hosts(out["reply"]), ["esx09.lab", "esx10.lab"])
        self.assertEqual([e["host"] for e in out["engines"]], ["esx09.lab", "esx10.lab"])
        self.assertIn("서비스 엔진 호스트 칸 2곳은 Avi 가 배치 호스트를 주지 않아(VCF 통합 서비스 엔진) vCenter 에서 같은 이름의 "
                      "VM 이 올라 있는 호스트를 읽었습니다.", out["reply"])
        self.assertNotIn("확인 못 함", out["reply"])
        self.assertEqual(json.dumps(payload, ensure_ascii=False), before)          # Avi's payload is not changed in place

    def test_every_other_cell_table_and_field_stays_as_avi_wrote_it(self):
        payload = check_payload(with_vs(TWO))
        out, _why = fill(payload, {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])})
        self.assertEqual([r[:5] for r in se_rows(out["reply"])], [r[:5] for r in se_rows(payload["reply"])])
        for key in payload:
            if key not in ("reply", "engines", "used"):
                self.assertEqual(out[key], payload[key], key)
        self.assertEqual(set(out), set(payload))                                   # no field added
        self.assertEqual(out["used"], dict(payload["used"], se_hosts={"vcenter_se_host_1": "ok", "vcenter_se_host_2": "ok"}))
        # Every line of Avi's reply outside the engine rows is still there, in order.
        theirs = [line for line in payload["reply"].split("\n") if "| Avi-se-" not in line]
        ours = [line for line in out["reply"].split("\n") if "| Avi-se-" not in line]
        it = iter(ours)
        self.assertTrue(all(any(line == mine for mine in it) for line in theirs))   # theirs is a subsequence of ours
        self.assertEqual(len(ours), len(theirs) + 2)                                 # and only our line + a blank added
        # The sentence sits right under the engine table, after a blank line (a plain line under a table is a row).
        lines = out["reply"].split("\n")
        at = lines.index("| web-vs | Avi-se-b | 대기 | UP | 예 | - |")
        self.assertEqual(lines[at + 1], "")
        self.assertTrue(lines[at + 2].startswith("서비스 엔진 호스트 칸 1곳은"))
        self.assertEqual(lines[at + 3], "")
        self.assertTrue(lines[at + 4].startswith("| 풀 |"))

    def test_no_used_field_where_avi_sent_none(self):
        payload = check_payload(with_vs(TWO), used=False)
        out, _why = fill(payload, {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])})
        self.assertNotIn("used", out)

    def test_a_host_avi_gave_is_kept_and_not_asked(self):
        seen = []
        payload = check_payload(with_vs((("Avi-se-a", "주", "esx01.avi"), ("Avi-se-b", "대기", "-"))))
        out, _why = fill(payload, {"Avi-se-a": vc_placement([("Avi-se-a", "esx99.lab")]),
                                   "Avi-se-b": vc_placement([("Avi-se-b", "esx10.lab")])}, seen=seen)
        self.assertEqual([a["name"] for _t, a in seen], ["Avi-se-b"])
        self.assertEqual(hosts(out["reply"]), ["esx01.avi", "esx10.lab"])
        self.assertEqual(out["engines"][0]["host"], "esx01.avi")

    def test_vcenters_korean_labels_as_on_lab159(self):
        out, _why = fill(check_payload(with_vs(TWO)), {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")], labels=True),
                                                       "Avi-se-b": vc_placement([("Avi-se-b", "esx10.lab")], labels=True)})
        self.assertEqual(hosts(out["reply"]), ["esx09.lab", "esx10.lab"])

    def test_the_two_spellings_are_vcenters_own_labels(self):
        from vcenter_mcp import tabledeco
        self.assertEqual(avisehost._VC_NAME, {"name", tabledeco.label_of("name", True).lower()})
        self.assertEqual(avisehost._VC_HOST, {"host", tabledeco.label_of("host", True).lower()})

    def test_what_vcenter_does_not_give_for_sure_stays_and_nothing_read_is_avis_answer_itself(self):
        # Each case is vCenter's answer for the engine asked (`make(name)`), so each reaches the parser in its own shape --
        # handed to fill as one payload, a dict answer was read as {name: answer} and every case was "no such VM"
        # (#1101 QA r1 P3-1).
        cases = {"no such VM": lambda n: NOT_FOUND,
                 "a failure": lambda n: RuntimeError("vCenter unreachable"),
                 "a refusal": lambda n: {"ok": False, "status": 403, "headline": "권한이 없습니다."},
                 "two VMs of that name on two hosts": lambda n: vc_placement([(n, "esx09.lab"), (n, "esx10.lab")]),
                 "a row of a longer name": lambda n: vc_placement([(n + "2", "esx09.lab")]),
                 "a row of a shorter name": lambda n: vc_placement([(n[:-1], "esx09.lab")]),
                 "an empty host": lambda n: vc_placement([(n, "")]),
                 "a host of '-'": lambda n: vc_placement([(n, "-")]),
                 "another shape": lambda n: {"ok": True, "data": {"table": f"| vm | where |\n|---|---|\n| {n} | esx09.lab |"}},
                 "a list without hosts": lambda n: {"ok": True, "data": [{"name": n}]}}
        names = [se for se, _role, _host in TWO]
        for name, make in cases.items():
            with self.subTest(name):
                payload = check_payload(with_vs(TWO))
                seen = []
                out, why = fill(payload, {se: make(se) for se in names}, seen=seen)
                self.assertEqual([a["name"] for _t, a in seen], names)
                self.assertIs(out, payload)
                self.assertEqual(why, "none")
        # The control: the same answers with the host and the name right are read, so the cases above fail on the shape
        # they name and not on the harness.
        out, why = fill(check_payload(with_vs(TWO)), {se: vc_placement([(se, "esx09.lab")]) for se in names})
        self.assertEqual((why, hosts(out["reply"])), ("", ["esx09.lab", "esx09.lab"]))

    def test_the_same_vm_twice_on_one_host_is_that_host(self):
        out, _why = fill(check_payload(with_vs(TWO)), {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab"), ("avi-se-A", "esx09.lab")])})
        self.assertEqual(hosts(out["reply"]), ["esx09.lab", "-"])

    def test_one_filled_one_not_says_both(self):
        out, why = fill(check_payload(with_vs(TWO)), {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])})
        self.assertEqual(why, "")
        self.assertEqual(hosts(out["reply"]), ["esx09.lab", "-"])
        self.assertIn("서비스 엔진 호스트 칸 1곳은", out["reply"])
        self.assertIn("'-' 인 1곳은 vCenter 에서도 확인 못 함.", out["reply"])

    def test_one_engine_of_two_services_is_asked_once_and_filled_in_both_rows(self):
        seen = []
        engines = [("web-vs", "Avi-se-a", "주", "-"), ("app-vs", "Avi-se-a", "주", "-")]
        out, _why = fill(check_payload(engines), {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])}, seen=seen)
        self.assertEqual(len(seen), 1)
        self.assertEqual(hosts(out["reply"]), ["esx09.lab", "esx09.lab"])
        self.assertIn("호스트 칸 2곳은", out["reply"])

    def test_at_most_six_engines_are_asked_the_rest_said(self):
        seen = []
        engines = [(f"vs{k}", f"Avi-se-{k}", "주", "-") for k in range(8)]
        answers = {f"Avi-se-{k}": vc_placement([(f"Avi-se-{k}", f"esx{k}.lab")]) for k in range(8)}
        out, _why = fill(check_payload(engines), answers, seen=seen)
        self.assertEqual(avisehost.LOOKUP, 6)
        self.assertEqual([a["name"] for _t, a in seen], [f"Avi-se-{k}" for k in range(6)])
        self.assertEqual(hosts(out["reply"]), [f"esx{k}.lab" for k in range(6)] + ["-", "-"])
        self.assertIn("'-' 인 2곳은 vCenter 에서도 확인 못 함(서비스 엔진 2대는 묻지 않음).", out["reply"])

    def test_avis_cut_line_stays_under_its_table(self):
        out, _why = fill(check_payload(with_vs(TWO), cut=3), {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])})
        lines = out["reply"].split("\n")
        at = lines.index("…외 3개는 줄였습니다(상한).")
        self.assertTrue(lines[at - 1].startswith("| web-vs | Avi-se-b"))
        self.assertEqual(lines[at + 1], "")
        self.assertTrue(lines[at + 2].startswith("서비스 엔진 호스트 칸 1곳은"))

    def test_a_table_not_in_the_shape_read_is_left_to_avi_and_vcenter_is_not_asked(self):
        good = check_payload(with_vs(TWO))
        cases = {
            "another header": dict(good, reply=good["reply"].replace("| 호스트 |", "| ESXi |")),
            "a row less than engines": dict(good, engines=good["engines"] + [{"vs": "web-vs", "se": "Avi-se-c", "host": "-"}]),
            "another engine in a row": dict(good, engines=[dict(good["engines"][0], se="Avi-se-z"), good["engines"][1]]),
            "another host in a row": dict(good, engines=[dict(good["engines"][0], host="esx01"), good["engines"][1]]),
            "an engine entry not a dict": dict(good, engines=good["engines"] + ["x"]),
        }
        for name, payload in cases.items():
            with self.subTest(name):
                seen = []
                out, why = fill(payload, {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])}, seen=seen)
                self.assertIs(out, payload)
                self.assertEqual(why, "shape")
                self.assertEqual(seen, [])

    def test_only_a_check_with_a_host_left_out_is_this_answer(self):
        good = check_payload(with_vs(TWO))
        self.assertTrue(avisehost.is_check_answer(good))
        self.assertFalse(avisehost.is_check_answer(check_payload(with_vs((("Avi-se-a", "주", "esx01"),)))))
        self.assertFalse(avisehost.is_check_answer(dict(good, kind="members")))
        self.assertFalse(avisehost.is_check_answer(dict(good, error="x")))
        self.assertFalse(avisehost.is_check_answer(dict(good, engines=None)))
        self.assertFalse(avisehost.is_check_answer(dict(good, reply=None)))

    def test_past_the_room_avis_answer_with_one_line_or_as_it_came(self):
        payload = check_payload(with_vs(TWO))
        answers = {"Avi-se-a": vc_placement([("Avi-se-a", "esx09.lab")])}
        told = dict(payload, reply=payload["reply"] + "\n\n" + avisehost.TOO_BIG)
        out, why = fill(payload, answers, limit=wire_len(told))
        self.assertEqual(why, "room")
        self.assertEqual(out["reply"], payload["reply"] + "\n\n" + avisehost.TOO_BIG)
        self.assertEqual({k: v for k, v in out.items() if k != "reply"}, {k: v for k, v in payload.items() if k != "reply"})
        out, why = fill(payload, answers, limit=wire_len(told) - 1)
        self.assertEqual(why, "room")
        self.assertIs(out, payload)
        out, why = fill(payload, answers, limit=wire_len(payload) + 1000)
        self.assertEqual(why, "")

    def test_the_room_is_avis_cap_times_1_3_or_the_operators(self):
        keys = ("BRCM_AVI_SE_HOST_CHARS", "AVI_MAX_RESPONSE_CHARS", "BRCM_MAX_MODEL_LEN")
        with mock.patch.dict(os.environ):
            for k in keys:
                os.environ.pop(k, None)
            self.assertEqual(avisehost.cap(), 3640)
            os.environ["AVI_MAX_RESPONSE_CHARS"] = "2000"
            self.assertEqual(avisehost.cap(), 2600)
            os.environ["BRCM_AVI_SE_HOST_CHARS"] = "5000"
            self.assertEqual(avisehost.cap(), 5000)

    def test_the_switch(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("BRCM_AVI_SE_HOST", None)
            self.assertTrue(avisehost.enabled())
            for off in ("off", "OFF", "0", "false", "no"):
                os.environ["BRCM_AVI_SE_HOST"] = off
                self.assertFalse(avisehost.enabled(), off)


# ---- Through the middleware: Avi's own check code, vCenter's own placement code ----------------------------------------

class mock_env:
    """BRCM_LEDGER_FOLLOW for one flow ("default": unset) and any other variables; the rest of the keys unset."""

    @classmethod
    def with_more(cls, **more):
        return cls("default", **more)

    KEYS = ("BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_AVI_SE_HOST", "BRCM_AVI_SE_HOST_CHARS")

    def __init__(self, mode="default", **more):
        self.mode, self.more = mode, more

    def __enter__(self):
        self.old = {k: os.environ.pop(k, None) for k in set(self.KEYS) | set(self.more)}
        if self.mode != "default":
            os.environ["BRCM_LEDGER_FOLLOW"] = self.mode
        os.environ.update(self.more)

    def __exit__(self, *_exc):
        for k, v in self.old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def lab_without_host_ref(names=None, keep_host=()):
    """test_avi_lab's lab (Avi's fake controller, the demo vCenter's own code) with Avi's two engines' host_ref taken out
    -- a VCF-integrated engine's shape -- and their names two of the demo vCenter's VMs (`names`, by default the 2nd and
    3rd). `keep_host`: the indexes of the engines that keep their host_ref."""
    import copy
    import test_avi_lab as L
    import demo_dryrun as VC_DEMO
    vms = [v["name"] for v in VC_DEMO.VMS]
    names = list(names or (vms[1], vms[2]))
    answers = copy.deepcopy(dict(L.TC.ANSWERS))
    se = copy.deepcopy(L.TC.SE)
    for k, item in enumerate(se["results"]):
        item["config"]["name"] = names[k]
        if k not in keep_host:
            item["config"].pop("host_ref", None)
    answers["/api/serviceengine-inventory"] = se          # the check names an engine by its uuid's inventory entry
    real = L.TC.service
    with mock.patch.object(L.TC, "service", lambda: real(answers=answers)):
        lab = L.AviLab()
    lab.se_names = names
    return lab


CHECK = ("avi_query", "VIP 10.0.0.10 접속이 안 돼")


class in_the_rest:
    """Every Turn of `lab`'s hand-over marked as made while the ledger's file rested (Turn.unread, as handover._turn
    marks one when book.paused() -- test_turn_reread_779 makes the rest itself); shared with test_avi_members_vm."""

    def __init__(self, lab):
        self.mw = next(m for m in lab.parent.middleware if hasattr(m, "_on_call_tool"))

    def __enter__(self):
        real = self.mw._turn

        def marked(context):
            turn = real(context)
            turn.unread = {"by": set(), "wrote": None}
            return turn
        self.patch = mock.patch.object(self.mw, "_turn", marked)
        self.patch.__enter__()
        return self

    def __exit__(self, *exc):
        return self.patch.__exit__(*exc)


def vc_hosts(lab, names):
    """The host the demo vCenter places each VM on, read with its own code (not this module's parser)."""
    out = {}
    for n in names:
        r = asyncio.run(lab.vc_svc.query(request="VM 호스트 배치 보여줘", name=n, limit=15))
        table = r["data"]["table"] if isinstance(r.get("data"), dict) else ""
        row = [line for line in table.split("\n") if line.startswith(f"| {n} |")]
        out[n] = row[0].split("|")[2].strip() if row else ""
    return out


class TestThroughTheMiddleware(unittest.TestCase):
    def test_the_check_gets_the_hosts_of_its_engines_from_vcenter(self):
        for labels in (False, True):
            with self.subTest(labels=labels), mock_env():
                lab = lab_without_host_ref()
                lab.vc_svc.config.table_labels = labels
                out = lab.ask(*CHECK)
                wanted = vc_hosts(lab_without_host_ref(), lab.se_names)
                self.assertTrue(all(wanted.values()), wanted)
                self.assertEqual(out["kind"], "check")
                by_se = {r[1]: r[5] for r in se_rows(out["reply"])}
                self.assertEqual(by_se, wanted)
                self.assertEqual({e["se"]: e["host"] for e in out["engines"]}, wanted)
                self.assertEqual([(c[0], c[1], c[2]) for c in lab.calls[1:]],
                                 [("vcenter_query", "VM 호스트 배치 보여줘", n) for n in [r[1] for r in se_rows(out["reply"])]])

    def test_off_and_nothing_read_are_avis_answer_byte_for_byte(self):
        with mock_env(BRCM_AVI_SE_HOST="off"):
            lab = lab_without_host_ref()
            off = lab.text(*CHECK)
        self.assertEqual([c[0] for c in lab.calls], ["avi_query"])
        self.assertEqual(hosts(json.loads(off)["reply"]), ["-", "-"])
        # Names no VM of vCenter has: asked, nothing read -- the same bytes as off.
        with mock_env():
            lab = lab_without_host_ref(names=("Avi-se-nope1", "Avi-se-nope2"))
            none = lab.text(*CHECK)
        with mock_env(BRCM_AVI_SE_HOST="off"):
            lab_off = lab_without_host_ref(names=("Avi-se-nope1", "Avi-se-nope2"))
            none_off = lab_off.text(*CHECK)
        self.assertEqual([c[0] for c in lab.calls], ["avi_query", "vcenter_query", "vcenter_query"])
        self.assertEqual(none, none_off)
        # vCenter down: the same.
        with mock_env():
            lab = lab_without_host_ref()
            lab.vc_svc.vim.collect = _raising
            down = lab.text(*CHECK)
        self.assertEqual(json.loads(down), json.loads(off))
        self.assertEqual(down, off)

    def test_a_host_avi_gave_stays_and_is_not_asked(self):
        with mock_env():
            lab = lab_without_host_ref(keep_host=(0, 1))
            out = lab.ask(*CHECK)
        self.assertEqual([c[0] for c in lab.calls], ["avi_query"])
        self.assertEqual(sorted(hosts(out["reply"])), ["esx09.lab", "esx10.lab"])
        with mock_env():
            lab = lab_without_host_ref(keep_host=(0,))
            out = lab.ask(*CHECK)
        self.assertEqual([c[2] for c in lab.calls if c[0] == "vcenter_query"], [lab.se_names[1]])
        self.assertIn("esx09.lab", hosts(out["reply"]))

    def test_the_check_reached_from_vcenter_query_gets_them_too(self):
        # "VIP 10.0.0.10 접속이 안 돼" asked of vcenter_query goes to Avi's check (handover._avi_service): Avi's answer.
        with mock_env():
            lab = lab_without_host_ref()
            out = lab.ask("vcenter_query", "Avi VIP 10.0.0.10 접속이 안 돼")
        self.assertEqual(out.get("kind"), "check", str(out)[:300])
        self.assertNotIn("-", hosts(out["reply"]))

    def test_a_question_held_for_a_legacy_vcenter_is_not_filled(self):
        from brcm_mcp import handover
        token = handover._legacy_held.set("ks-vcs7")
        try:
            with mock_env():
                lab = lab_without_host_ref()
                out = lab.ask(*CHECK)
        finally:
            handover._legacy_held.reset(token)
        self.assertEqual([c[0] for c in lab.calls], ["avi_query"])
        self.assertEqual(hosts(out["reply"]), ["-", "-"])

    def test_an_avi_check_that_is_not_this_calls_answer_is_not_filled(self):
        # The cells are filled only for the answer this call ended with (turn.answers moved). A call that hands back Avi's
        # check without the hand-over answering it -- the turn still Avi's from the check before -- is not asked about.
        with mock_env():
            lab = lab_without_host_ref()
            first = lab.ask(*CHECK)
            self.assertNotIn("-", hosts(first["reply"]))
            mw = next(m for m in lab.parent.middleware if hasattr(m, "_on_call_tool"))

            async def straight(context, call_next):
                return await call_next(context)
            asked = len(lab.calls)
            with mock.patch.object(mw, "_on_call_tool", straight):
                again = lab.ask(*CHECK)
        self.assertEqual(again["kind"], "check")
        self.assertEqual(hosts(again["reply"]), ["-", "-"])
        self.assertEqual([c[0] for c in lab.calls[asked:]], ["avi_query"])

    # The settings of the follow and whether the cells are filled in each: only where vCenter reads every group of its
    # memory from the ledger (ledger.follow_reads_vcenter -- #1101 QA r1 P2-1: a gate of the groups measured to be
    # written missed the ones the lookup empties). Each group of the six left out once, and the measured three alone.
    FOLLOW_SETTINGS = (("default", {}, True), ("read", {}, True), ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}, True),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,notes,question"}, True),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "nsx.doc,nsx.rest"}, True),        # vCenter's six stay
                       ("off", {}, False), ("shadow", {}, False), ("on", {}, False),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc"}, False),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "fleet,notes,question"}, False),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,notes,question"}, False),   # #1092's four
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,object,notes,question"}, False),    # no doc
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,fleet,object,notes,question"}, False),     # no rest
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,object,notes,question"}, False),      # no fleet
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,notes,question"}, False),       # no object
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,question"}, False),      # no notes
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,notes"}, False))         # no question

    def test_the_lookup_never_becomes_the_users_memory(self):
        # Where the cells are filled the lookups are asked in follow_call's inner box and are not the user's; elsewhere
        # nothing is asked. Either way what follows the check is what it is with the switch off -- a "해결 방법" does not
        # follow "VM 호스트 배치 보여줘", "나머지"·"다음 페이지" do not page its table, and the page of a list seen before
        # the check is still the one "다음 페이지"·"show me the rest" go on with (#1101 QA r1 P2-1: with doc or rest in
        # vCenter's own slot the lookup's remember_fleet emptied it) -- in every setting of the follow.
        V = lambda q: ("vcenter_query", q)  # noqa: E731
        flows = {"a fix right after": [CHECK, V("해결 방법 알려줘")],
                 "the rest of the VMs": [CHECK, V("나머지 VM 보여줘")],
                 "the next page": [CHECK, V("다음 페이지")],
                 "this VM": [CHECK, V("이 VM 스냅샷 보여줘")],
                 "a list seen before, then the rest": [V("VM 목록 보여줘"), CHECK, V("나머지 보여줘")],
                 "a list seen before, then the next page": [V("VM 목록 보여줘"), CHECK, V("다음 페이지")],
                 "a list seen before, then show me the rest": [V("VM 목록 보여줘"), CHECK, V("show me the rest")]}
        for name, flow in flows.items():
            for mode, more, filled in self.FOLLOW_SETTINGS:
                with self.subTest(name, ledger=mode, **more):
                    got, labs = {}, {}
                    for switch in ("on", "off"):
                        with mock_env(mode, **more, **({} if switch == "on" else {"BRCM_AVI_SE_HOST": "off"})):
                            labs[switch] = lab = lab_without_host_ref()
                            got[switch] = [lab.ask(t, q) for t, q in flow]
                    at = flow.index(CHECK)
                    self.assertEqual("-" not in hosts(got["on"][at]["reply"]), filled)
                    self.assertEqual(any(c[1] == avisehost.REQUEST for c in labs["on"].calls), filled)
                    if not filled:
                        self.assertEqual(got["on"][at], got["off"][at])
                    self.assertEqual(got["on"][at + 1:], got["off"][at + 1:])
                    self.assertEqual(got["on"][:at], got["off"][:at])
                    for out in got["on"][at + 1:]:
                        self.assertNotIn("VM 호스트 배치", str(out))
        # The page the user saw before the check is the one continued (not only "the same as off").
        with mock_env():
            lab = lab_without_host_ref()
            outs = [lab.ask(t, q) for t, q in flows["a list seen before, then the next page"]]
        self.assertIn("16~30번째", str(outs[-1].get("headline")))

    def test_a_turn_made_while_the_ledger_rests_does_not_ask_vcenter(self):
        # A's review on #1101, P2: with #1104 a Turn made while the ledger's file rests reads no group, but the setting
        # (follow_reads_vcenter) still says it does -- the lookup's remember_fleet then emptied vCenter's own list and
        # "VM 목록 -> Avi 점검 -> 다음 페이지" was "없습니다". In that window the cells are not filled: no vCenter call, and
        # the check is Avi's answer byte for byte, in every setting that fills them outside the window.
        for mode, more, filled in self.FOLLOW_SETTINGS:
            if not filled:
                continue
            with self.subTest(ledger=mode, **more):
                with mock_env(mode, **more):
                    lab = lab_without_host_ref()
                    with in_the_rest(lab):
                        rest = lab.text(*CHECK)
                with mock_env(mode, **more, BRCM_AVI_SE_HOST="off"):
                    off = lab_without_host_ref().text(*CHECK)
                self.assertEqual([c[0] for c in lab.calls], ["avi_query"])
                self.assertEqual(rest, off)
                self.assertEqual(hosts(json.loads(rest)["reply"]), ["-", "-"])

    def test_the_writes_of_the_lookup_are_inside_the_gate(self):
        # Measured with vCenter's own code: the lookup of an engine vCenter has, and of one it has not.
        lab = lab_without_host_ref()
        written = lookup_writes(lab.vc_svc, [{"request": avisehost.REQUEST, "name": n} for n in (lab.se_names[0], "Avi-se-nope")])
        assert_inside_the_gate(self, written)


# ---- What a lookup of the gateway's own writes to vCenter's memory (shared with test_avi_members_vm) ------------------

def full_seed():
    """Every field of vCenter's follow (turn_memory.FOLLOW_FIELDS) with a value that is not its default -- so a lookup
    that empties a field is seen as well as one that sets it (#1101 QA r1 P2-1: remember_fleet empties rest_page and
    kb_page, which a measurement counting only the set fields missed)."""
    import time
    return {"name": "seed-vm", "collection": "/api/vcenter/vm", "identifier": "vm-1", "last_list": "list_vms",
            "said": ["seed-note"], "sent_chars": 1234, "turns": 3, "last_kb": "kb-1", "last_was_kb": True,
            "kb_page": {"kb": "kb-1", "section": 1, "offset": 10}, "last_fleet": "vms", "fleet_shown": 15,
            "fleet_request": "VM 목록 보여줘", "fleet_args": {"top": 15}, "rest_page": {"op_id": "list_vms", "shown": 15},
            "no_more_hint": "seed hint", "last_question": "seed question", "question_at": time.time(),
            "solution_reply": "seed fix", "why_reply": "seed why",
            "rest_aside": {"op_id": "get_api_vcenter_vm", "shown": 15, "request": "VM 목록 보여줘"}, "seen": {"vm": ["seed-vm", time.time()]}}


def lookup_writes(svc, asks):
    """The groups of vCenter's memory (SHADOW_GROUPS) one of `asks` (vcenter_query's arguments) changes from full_seed,
    asked in a context box that reads every group from that seed -- the box a deployment's default hands vCenter. Each
    ask with lean_tools on and off (notes are written only with it off)."""
    import dataclasses
    import time
    from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox, SHADOW_GROUPS
    written = set()
    for lean in (True, False):
        svc.config = dataclasses.replace(svc.config, lean_tools=lean, session_warn_chars=0 if lean else 100000)
        for args in asks:
            seed = full_seed()

            async def go():
                box = ContextBox(seed={"": {"ts": time.time(), "slot": dict(seed)}}, read=tuple(SHADOW_GROUPS))
                token = CONTEXT_BOX.set(box)
                try:
                    await svc.query(limit=15, **args)
                finally:
                    CONTEXT_BOX.reset(token)
                return box.out.get("", {})
            out = asyncio.run(go())
            changed = {f for f, v in seed.items() if f in out and out[f] != v}
            written |= {g for g, fields in SHADOW_GROUPS.items() if changed & set(fields)}
    return written


def assert_inside_the_gate(test, written):
    from brcm_mcp import ledger
    from vcenter_mcp.turn_memory import FOLLOW_FIELDS, SHADOW_GROUPS
    seed = full_seed()
    test.assertEqual(set(seed), set(FOLLOW_FIELDS))                       # a field added to the follow is seeded too
    test.assertTrue(all(seed[f] not in (None, "", [], {}, 0, False) for f in seed))
    # The gate (ledger.follow_reads_vcenter) is every group built, and that is every group of vCenter's memory.
    test.assertEqual(set(ledger.READ_GROUPS_BUILT), set(SHADOW_GROUPS))
    test.assertLessEqual(written, set(ledger.READ_GROUPS_BUILT))
    # The measurement sees the emptying writes: remember_fleet empties the list (rest) and the document page (doc).
    test.assertLessEqual({"doc", "rest"}, written)


async def _raising(*_a, **_kw):
    raise RuntimeError("vCenter unreachable")


def asked_with_a_real_rest(lab_of, flow, at, env_of):
    """The answers of `flow` with the ledger's file on (a real file) and failing from question `at` on: the conversation's
    Turn is let go first, so the one made then is made while the file rests (Turn.unread) -- book.paused(), not a mark set
    by hand (#1104 QA r1 F-3). `lab_of()` makes the lab inside the environment; `env_of(**more)` is this file's mock_env."""
    import tempfile
    from brcm_mcp import ledger
    path = os.path.join(tempfile.mkdtemp(), "ledger.db")
    with env_of(BRCM_LEDGER="on", BRCM_LEDGER_PATH=path):
        ledger.reset()
        try:
            lab = lab_of()
            made = next(m for m in lab.parent.middleware if hasattr(m, "_turns"))
            outs = []
            for i, (tool, q) in enumerate(flow):
                if i == at:
                    made._turns.clear()
                    ledger.get().failed("write", RuntimeError("the lab's"))
                outs.append(lab.ask(tool, q))
            return outs, lab
        finally:
            ledger.reset()


class TestARealRestOfTheLedger(unittest.TestCase):
    # #1104 QA r1 F-3: the rest window with the file really resting (book.paused()), not Turn.unread set by hand. In that
    # minute vCenter answers from its own slot (#1104), so the engines' hosts are not asked, and the list the user saw
    # before the check is the one "다음 페이지"·"나머지 VM 보여줘" go on with (a bare "나머지 보여줘" is Avi's, the product that
    # answered last -- the same with the file resting or not).
    def test_the_list_before_the_check_goes_on(self):
        V = lambda q: ("vcenter_query", q)  # noqa: E731
        for rest in ("다음 페이지", "나머지 VM 보여줘", "나머지 보여줘"):
            got = {}
            for resting in (False, True):
                with self.subTest(rest=rest, resting=resting):
                    outs, lab = asked_with_a_real_rest(lab_without_host_ref, [V("VM 목록 보여줘"), CHECK, V(rest)],
                                                       1 if resting else 99, mock_env.with_more)
                    self.assertEqual(any(c[1] == avisehost.REQUEST for c in lab.calls), not resting)
                    got[resting] = outs[2]
                    if rest != "나머지 보여줘":
                        self.assertIn("16~30번째", str(outs[2].get("headline")))
            self.assertEqual(got[False], got[True])


class TestTheEngineListWithItsHosts(unittest.TestCase):
    """"서비스 엔진이 어느 호스트에 떠 있어?" (159, 12-29, #1195): the list had no host column and no word of it."""

    def test_filled_from_vcenter(self):
        lab = lab_without_host_ref()
        out = lab.ask("avi_query", "서비스 엔진이 어느 호스트에 떠 있어?")
        self.assertEqual(out["kind"], "serviceengine")
        self.assertCountEqual([e["se"] for e in out["engines"]], lab.se_names)
        for e in out["engines"]:
            self.assertRegex(e["host"], r"^esx")
            self.assertIn(f"| {e['host']} |", out["reply"])
        self.assertNotIn("호스트 칸의", out["reply"])
        self.assertIn("vCenter 에서 같은 이름의 VM", out["reply"])

    def test_not_in_vcenter_stays_a_dash_and_is_said(self):
        out = lab_without_host_ref(names=("Avi-se-x", "Avi-se-y")).ask("avi_query", "서비스 엔진 호스트 보여줘")
        self.assertEqual([e["host"] for e in out["engines"]], ["-", "-"])
        self.assertIn("호스트 칸의 \"-\" 는 Avi 가 배치 호스트를 주지 않은", out["reply"])

    def test_the_words_taken_off_are_avis_own(self):
        import avi_mcp.service as AS
        self.assertEqual(avisehost._AVI_NO_HOST.strip(), AS.NO_HOST)

    def test_the_list_without_hosts_is_not_touched(self):
        lab = lab_without_host_ref()
        out = lab.ask("avi_query", "서비스 엔진 몇 대야?")
        self.assertNotIn("engines", out)
        self.assertFalse([c for c in lab.calls if c[0] == "vcenter_query"])


if __name__ == "__main__":
    unittest.main()
