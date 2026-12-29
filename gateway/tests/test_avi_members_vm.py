"""Avi's own pool-members answer with a VM column (#959 A-01 step 2, vmlb.with_vm_names; admin 12-15 14:54, cut 12-16
13:48 to the members Avi's answer carries).

"Avi big-pool 풀 멤버 상태" answered with the servers' addresses only; which VM each one is took a second question per
address. The gateway now asks vCenter once for the VMs of up to 15 of those addresses ("IP 가 a, b, … 인 VM", #1076) and
writes a VM column into Avi's table -- every other cell as Avi wrote it. No new sentence is taken: Avi's payload decides.

The fixtures are this file's own: the lab demo vCenter gives all 188 VMs one address (10.0.0.5), so here its VMs get
addresses of their own (lab_with) and the fake Avi controller a pool of N servers.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first

import test_gateway as TG  # noqa: E402
from brcm_mcp import vmlb  # noqa: E402
from brcm_mcp.vmtopo import wire_len  # noqa: E402

HEAD = "| 풀 | 가상 서비스 | 서버 | 이름 | 상태 | 사유 |\n|---|---|---|---|---|---|"


def avi_payload(n, carried=None, total=None, reason=""):
    """Avi's members answer as check.members writes it: the head, the table of the rows shown, Avi's own cut line, the
    notes; `pools` the same rows in the same order."""
    carried = n if carried is None else carried
    ips = [f"10.2.0.{i}" for i in range(1, n + 1)]
    rows = [f"| big-pool | web-vs | {ip}:80 | srv{i}.lab | UP | {reason} |" for i, ip in enumerate(ips[:carried], 1)]
    reply = f"Avi 풀 'big-pool' 서버 {n}대 — 모두 UP\n\n" + HEAD + "\n" + "\n".join(rows)
    if carried < n:
        reply += f"\n…외 {n - carried}대는 줄였습니다(상한)."
    reply += "\n\n- 상태를 읽지 못한 서버는 없습니다"
    return {"reply": reply, "kind": "members", "source": "avi", "found": 1,
            "member_count": n if total is None else total, "complete": True,
            "pools": [{"pool": "big-pool", "vs": "web-vs", "ip": ip, "state": "UP"} for ip in ips[:carried]],
            "next": ["Avi 풀 상태 보여줘"], "used": {"version": "32.1.3"}}


def vc_table(pairs, showing="", truncated=False):
    """vCenter's guest-address answer (slim_result's markdown table), as #1076 writes it."""
    table = "| name | guest_os | hostname | ip | power_state |\n|---|---|---|---|---|\n" + "\n".join(
        f"| {name} | Ubuntu | {name}.lab | {ip} | poweredOn |" for name, ip in pairs)
    out = {"ok": True, "status": 200, "data": {"_format": "markdown", "columns": ["name", "guest_os", "hostname", "ip", "power_state"],
                                                "table": table}, "headline": f"… VM {len(pairs)}대입니다."}
    if showing:
        out["showing"] = showing
    if truncated:
        out["truncated"] = True
    return out


def vc_table_159(pairs):
    """vCenter's guest-address answer as lab159 returned it (run 49746135548): VC_TABLE_LABELS=ko, so the header is
    tabledeco's Korean labels -- 이름 / guest_os / hostname / IP / 전원 -- and `matched`, not `showing`."""
    table = "| 이름 | guest_os | hostname | IP | 전원 |\n|---|---|---|---|---|\n" + "\n".join(
        f"| {name} | Ubuntu Linux (64-bit) | {name} | {ip} | poweredOn |" for name, ip in pairs)
    return {"ok": True, "status": 200, "matched": f"{len(pairs)} of 138",
            "data": {"_format": "markdown", "columns": ["이름", "guest_os", "hostname", "IP", "전원"], "table": table,
                     "_note": f"all {len(pairs)} rows; paste `table` as-is."},
            "headline": f"전체 138대 중 게스트 대표 주소가 … 인 VM {len(pairs)}대입니다."}


VC_NONE = {"ok": True, "status": 200, "data": [], "headline": "게스트 대표 주소가 … 인 VM 을 찾지 못했습니다(VM 188대 확인)."}


def run_why(payload, vc, limit=None, seen=None):
    async def call(tool, arguments):
        if seen is not None:
            seen.append((tool, dict(arguments)))
        if isinstance(vc, Exception):
            raise vc
        return vc
    return asyncio.run(vmlb.with_vm_names(payload, call, limit))


def run(payload, vc, limit=None, seen=None):
    """The answer with the column, or None when it is Avi's answer (not the shape read, or past the room)."""
    out, why = run_why(payload, vc, limit, seen)
    return out if not why else None


def table_rows(reply):
    return [line for line in reply.split("\n") if line.startswith("| big-pool")]


def vm_cells(reply):
    return [line.split("|")[4].strip() for line in table_rows(reply)]


class TestTheColumn(unittest.TestCase):
    def test_three_members_three_vms_and_nothing_more_to_say(self):
        seen = []
        out = run(avi_payload(3), vc_table([("web01", "10.2.0.1"), ("web02", "10.2.0.2"), ("web03", "10.2.0.3")]), seen=seen)
        self.assertEqual(seen, [("vcenter_query", {"request": "IP 가 10.2.0.1, 10.2.0.2, 10.2.0.3 인 VM"})])
        self.assertIn("| 풀 | 가상 서비스 | 서버 | VM | 이름 | 상태 | 사유 |", out["reply"])
        self.assertEqual(vm_cells(out["reply"]), ["web01", "web02", "web03"])
        self.assertIn("표의 3줄 중 VM 이름 3개.", out["reply"])
        self.assertNotIn("전체", out["reply"])
        self.assertNotIn("나머지", out["reply"])
        self.assertEqual(out["next"], ["Avi 풀 상태 보여줘"])
        # No field is added: what the model must not conclude is in the reply (QA r1: a new `note` is a contract change).
        self.assertEqual(set(out) - set(avi_payload(3)), set())
        self.assertNotIn("note", out)
        kept = run(dict(avi_payload(3), note="Avi's own note"), vc_table([("web01", "10.2.0.1")]))
        self.assertEqual(kept["note"], "Avi's own note")
        # Avi's fields stay, `pools` with them (the answer contract is not changed here).
        self.assertEqual(out["pools"], avi_payload(3)["pools"])
        self.assertEqual({k: out[k] for k in ("kind", "source", "found", "member_count", "complete")},
                         {"kind": "members", "source": "avi", "found": 1, "member_count": 3, "complete": True})
        self.assertEqual(out["used"]["vm_names"], "ok")

    def test_vcenters_table_with_korean_labels_as_on_lab159(self):
        # lab159 run 49743004410: every VM cell was 확인 못 함 -- its vCenter writes 이름 / IP (VC_TABLE_LABELS=ko).
        out = run(avi_payload(3), vc_table_159([("pais-c0965260-9bxnb-gwtzr", "10.2.0.2"), ("gemma-01", "10.2.0.3"),
                                                ("web-01", "10.2.0.1")]))
        self.assertEqual(vm_cells(out["reply"]), ["web-01", "pais-c0965260-9bxnb-gwtzr", "gemma-01"])
        self.assertIn("표의 3줄 중 VM 이름 3개.", out["reply"])
        # Another header (a column renamed in vCenter) is not guessed at: not read.
        renamed = vc_table_159([("web-01", "10.2.0.1")])
        renamed["data"]["table"] = renamed["data"]["table"].replace("| IP |", "| 주소 |", 1)
        self.assertEqual(vm_cells(run(avi_payload(3), renamed)["reply"]), ["확인 못 함"] * 3)

    def test_the_two_spellings_are_vcenters_own_labels(self):
        # The gateway does not import vcenter_mcp for this; the test does, so a label changed there fails here.
        from vcenter_mcp import tabledeco
        self.assertEqual({tabledeco.label_of("name", True).lower(), tabledeco.label_of("name", False)}, set(vmlb._VC_NAME_COLUMN))
        self.assertEqual({tabledeco.label_of("ip", True).lower(), tabledeco.label_of("ip", False)}, set(vmlb._VC_IP_COLUMN))

    def test_every_other_cell_head_and_note_of_avis_answer_stay_as_avi_wrote_them(self):
        avi = avi_payload(3, reason="Health monitor failed")
        out = run(avi, vc_table([("web01", "10.2.0.1")]))
        before = table_rows(avi["reply"])
        after = ["|".join(p for k, p in enumerate(line.split("|")) if k != 4) for line in table_rows(out["reply"])]
        self.assertEqual(after, before)
        self.assertTrue(out["reply"].startswith("Avi 풀 'big-pool' 서버 3대 — 모두 UP\n\n"))
        self.assertIn("- 상태를 읽지 못한 서버는 없습니다", out["reply"])

    def test_forty_members_the_fifteen_avi_carried_have_a_vm_and_the_count_is_said(self):
        seen = []
        out = run(avi_payload(40, carried=15), vc_table([(f"web{i:02d}", f"10.2.0.{i}") for i in range(1, 16)]),
                  limit=6000, seen=seen)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1]["request"], "IP 가 " + ", ".join(f"10.2.0.{i}" for i in range(1, 16)) + " 인 VM")
        self.assertEqual(vm_cells(out["reply"]), [f"web{i:02d}" for i in range(1, 16)])
        self.assertIn("표의 15줄 중 VM 이름 15개. Avi 의 답에 실리지 않은 25개는 VM 을 찾지 않았습니다(전체 40개).", out["reply"])
        self.assertIn("…외 25대는 줄였습니다(상한).", out["reply"])     # Avi's own line, under the table still
        self.assertNotIn("나머지", out["reply"])                         # no continuation in this step, none hinted (F3)

    def test_only_fifteen_addresses_are_looked_up_when_avi_carries_more(self):
        # Avi's caps raised (AVI_MAX_ROWS, BRCM_MAX_MODEL_LEN): 30 rows carried, 15 looked up (admin 12-15 14:54).
        seen = []
        out = run(avi_payload(40, carried=30), vc_table([(f"web{i:02d}", f"10.2.0.{i}") for i in range(1, 16)]),
                  limit=20000, seen=seen)
        self.assertEqual(seen[0][1]["request"].count("10.2.0."), 15)
        self.assertEqual(vm_cells(out["reply"])[15:], ["찾지 않음"] * 15)
        self.assertIn("표의 30줄 중 VM 이름 15개, 찾지 않음 15개. Avi 의 답에 실리지 않은 10개는 VM 을 찾지 않았습니다(전체 40개).",
                      out["reply"])

    def test_an_address_vcenter_does_not_know_is_not_found_and_a_failure_is_not_read(self):
        out = run(avi_payload(3), vc_table([("web01", "10.2.0.1")]))
        self.assertEqual(vm_cells(out["reply"]), ["web01", "찾지 못함", "찾지 못함"])
        self.assertIn("표의 3줄 중 VM 이름 1개, 찾지 못함 2개.", out["reply"])
        self.assertIn("VM 이 아니라고 단정하지 않습니다", out["reply"])
        out = run(avi_payload(3), VC_NONE)
        self.assertEqual(vm_cells(out["reply"]), ["찾지 못함"] * 3)
        for failed in ({"ok": False, "error": "vim_request_failed", "headline": "조회 실패"}, RuntimeError("down"),
                       {"ok": True, "status": 200, "data": "?"}):
            out = run(avi_payload(3), failed)
            self.assertEqual(vm_cells(out["reply"]), ["확인 못 함"] * 3, failed)
            # QA r1 F1: the count is of what the cells say, not of the addresses asked.
            self.assertIn("표의 3줄 중 VM 이름 0개, 확인 못 함 3개.", out["reply"])
            self.assertIn("| big-pool | web-vs | 10.2.0.1:80 |", out["reply"])     # Avi's cells stay

    def test_an_address_vcenter_pushed_to_its_next_page_is_not_read_and_not_none(self):
        # Two VMs report one address: vCenter's page of 15 holds 10.2.0.1's two and not 10.2.0.3's.
        out = run(avi_payload(3), vc_table([("a1", "10.2.0.1"), ("a2", "10.2.0.1"), ("b1", "10.2.0.2")],
                                           showing="15 of 24", truncated=True))
        self.assertEqual(vm_cells(out["reply"]), ["a1, a2", "b1", "확인 못 함"])
        self.assertIn("vCenter 가 이 주소들의 VM 24대 중 15대만 실어 같은 주소의 VM 이 더 있을 수 있습니다", out["reply"])

    def test_a_table_not_in_the_shape_read_is_left_to_avi(self):
        avi = avi_payload(3)
        for broken in (dict(avi, pools=avi["pools"][:2]),                                       # rows and pools differ
                       dict(avi, pools=[dict(avi["pools"][0], ip="10.9.9.9")] + avi["pools"][1:]),  # another address
                       dict(avi, reply=avi["reply"].replace("| 사유 |", "| 사유 | 포트 |"))):        # another header
            self.assertIsNone(run(broken, vc_table([("web01", "10.2.0.1")])))
        self.assertFalse(vmlb.is_members_answer(dict(avi, kind="check")))
        self.assertTrue(vmlb.is_members_answer(avi))
        self.assertFalse(vmlb.is_members_answer(dict(avi, error="vim_request_failed")))
        self.assertFalse(vmlb.is_members_answer(dict(avi, pools=[])))

    def test_every_row_avi_carried_or_avis_answer_as_it_came(self):
        # Admin 12-16 15:04 (A안): the state rows are what was asked, the VM is added -- no row is given up for it.
        avi = avi_payload(40, carried=15)
        vc = vc_table([(f"web{i:02d}", f"10.2.0.{i}") for i in range(1, 16)])
        full = run(avi, vc, limit=20000)
        size = wire_len(full)
        self.assertEqual(len(table_rows(full["reply"])), 15)
        self.assertEqual(full["pools"], avi["pools"])
        self.assertEqual(full["next"], avi["next"])
        self.assertNotIn("줄였습니다(VM", full["reply"])
        self.assertEqual(wire_len(run(avi, vc, limit=size)), size)              # exactly at the room: the whole table
        self.assertIsNone(run(avi, vc, limit=size - 1))                         # one character short: Avi's answer
        self.assertIsNone(run(avi_payload(3), vc_table([("web01", "10.2.0.1")]), limit=600))

    def test_past_the_room_avis_answer_says_why_the_column_is_not_there(self):
        # QA r2 N1: the column went off with no word. Avi's answer, every field and line of it, and one line under it.
        avi = avi_payload(40, carried=15)
        vc = vc_table([(f"web{i:02d}", f"10.2.0.{i}") for i in range(1, 16)])
        size = wire_len(avi)
        out, why = run_why(avi, vc, limit=size + 200)
        self.assertEqual(why, "room")
        self.assertEqual(out["reply"], avi["reply"] + "\n\nVM 칸은 답의 상한 때문에 붙이지 않았습니다.")
        self.assertEqual({k: v for k, v in out.items() if k != "reply"}, {k: v for k, v in avi.items() if k != "reply"})
        out, why = run_why(avi, vc, limit=size + 10)                       # the line does not fit either: as it came
        self.assertEqual((out, why), (avi, "room"))
        self.assertEqual(run_why(dict(avi, reply="no table"), vc), (None, "shape"))

    def test_no_field_is_added_where_avi_sent_none(self):
        # QA r2 N3: `next` and `used` only where Avi's answer has them.
        avi = {k: v for k, v in avi_payload(3).items() if k not in ("next", "used")}
        out = run(avi, vc_table([("web01", "10.2.0.1")]))
        self.assertNotIn("next", out)
        self.assertNotIn("used", out)
        self.assertEqual(set(out), set(avi))

    def test_the_room_is_avis_cap_times_1_3_or_the_operators(self):
        cases = (({}, 3640), ({"BRCM_MAX_MODEL_LEN": "32768"}, 7280), ({"AVI_MAX_RESPONSE_CHARS": "2000"}, 2600),
                 ({"VC_MAX_RESPONSE_CHARS": "1000"}, 3640), ({"BRCM_VM_LB_MEMBERS_CHARS": "3000"}, 3000),
                 # QA r2 N2: the operator's number as written, and the first step's variable is not this one.
                 ({"BRCM_VM_LB_MEMBERS_CHARS": "3000", "BRCM_MAX_MODEL_LEN": "32768"}, 3000),
                 ({"BRCM_VM_LB_CHARS": "2800"}, 3640))
        for env, room in cases:
            with self.subTest(env), mock_env(**env):
                self.assertEqual(vmlb.members_cap(), room)
        # QA r3 T1: the other half -- the second step's variable does not move the first step's cap.
        with mock_env():
            first = vmlb.cap()
        with mock_env(BRCM_VM_LB_MEMBERS_CHARS="1"):
            self.assertEqual(vmlb.cap(), first)

    def test_a_row_whose_address_is_no_ipv4_is_not_asked_and_not_read(self):
        avi = avi_payload(2)
        avi["reply"] = avi["reply"].replace("10.2.0.1:80", "fe80::1:80")
        avi["pools"][0]["ip"] = "fe80::1"
        seen = []
        out = run(avi, vc_table([("web02", "10.2.0.2")]), seen=seen)
        self.assertEqual(seen[0][1]["request"], "IP 가 10.2.0.2 인 VM")
        self.assertEqual(vm_cells(out["reply"]), ["확인 못 함", "web02"])
        self.assertIn("표의 2줄 중 VM 이름 1개, 확인 못 함 1개.", out["reply"])

    def test_one_vm_listed_twice_by_vcenter_is_one_name(self):
        out = run(avi_payload(1), vc_table([("web01", "10.2.0.1"), ("web01", "10.2.0.1"), ("web09", "10.2.0.1")]))
        self.assertEqual(vm_cells(out["reply"]), ["web01, web09"])
        out = run(avi_payload(1), vc_table([("a", "10.2.0.1"), ("b", "10.2.0.1"), ("c", "10.2.0.1"), ("a", "10.2.0.1")]))
        self.assertEqual(vm_cells(out["reply"]), ["a, b 외 1대"])

    def test_the_switches(self):
        for env in ({"BRCM_VM_LB": "off"}, {"BRCM_VM_LB_MEMBERS": "off"}):
            with mock.patch.dict(os.environ, env):
                self.assertFalse(vmlb.members_enabled(), env)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BRCM_VM_LB", None)
            os.environ.pop("BRCM_VM_LB_MEMBERS", None)
            self.assertTrue(vmlb.members_enabled())


class mock_env:
    """BRCM_LEDGER_FOLLOW for one flow: unset ("default": the ledger is read) or its value ("off", "shadow", "on", "read");
    BRCM_LEDGER_FOLLOW_GROUPS unset unless given; and any other variables."""

    def __init__(self, mode="default", **more):
        self.mode, self.more = mode, more

    @classmethod
    def with_more(cls, **more):
        return cls("default", **more)

    def __enter__(self):
        keys = ["BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS"] + list(self.more)
        self.old = {k: os.environ.pop(k, None) for k in keys}
        if self.mode != "default":
            os.environ["BRCM_LEDGER_FOLLOW"] = self.mode
        os.environ.update(self.more)

    def __exit__(self, *_exc):
        for k, v in self.old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def lab_with(n, missing=(2,), twice=False, name="big-pool", cap=None, other=0):
    """The two products' own code behind the gateway (test_avi_lab's lab): Avi's fake controller with one pool of `n`
    servers 10.2.0.1..n, the demo vCenter with its k-th VM on 10.2.0.(k+1) -- except the members in `missing`, whose
    address no VM reports -- and every other VM on 10.9.9.9. `twice`: the (n+k)-th VM reports the k-th's address too.
    `name`: the pool's name; `cap`: Avi's max_response_chars; `other`: a second pool "other-pool" of that many servers
    10.3.0.1.. (#1107 QA r1)."""
    import test_avi_lab as L                  # first: it puts the products' test folders on the path
    import demo_dryrun as VC_DEMO
    answers = dict(L.TC.ANSWERS)
    pool = {"uuid": "pool-1", "name": name, "servers": [{"ip": {"addr": f"10.2.0.{i}"}, "port": 80} for i in range(1, n + 1)]}
    answers["/api/pool"] = {"count": 1, "results": [pool]}
    answers["/api/pool/pool-1"] = pool
    answers["/api/pool/pool-1/runtime/server"] = [{"server_ip": {"addr": f"10.2.0.{i}"}, "port": 80,
                                                   "oper_status": {"state": "OPER_UP"}} for i in range(1, n + 1)]
    if other:
        second = {"uuid": "pool-2", "name": "other-pool",
                  "servers": [{"ip": {"addr": f"10.3.0.{i}"}, "port": 80} for i in range(1, other + 1)]}
        answers["/api/pool"] = {"count": 2, "results": [pool, second]}
        answers["/api/pool/pool-2"] = second
        answers["/api/pool/pool-2/runtime/server"] = [{"server_ip": {"addr": f"10.3.0.{i}"}, "port": 80,
                                                       "oper_status": {"state": "OPER_UP"}} for i in range(1, other + 1)]
    real = L.TC.service

    def service():
        svc = real(answers=answers)
        if cap:
            svc.config.max_response_chars = cap
        return svc
    with mock.patch.object(L.TC, "service", service):
        lab = L.AviLab()
    names = [v["name"] for v in VC_DEMO.VMS]
    ips = {names[i]: f"10.2.0.{i + 1}" for i in range(min(n, len(names))) if i + 1 not in missing}
    if twice:
        ips.update({names[n + i]: f"10.2.0.{i + 1}" for i in range(n) if i + 1 not in missing and n + i < len(names)})
    collect = lab.vc_svc.vim.collect

    async def collect_with_addresses(kind, properties, *a, **kw):
        rows = await collect(kind, properties, *a, **kw)
        if kind != "VirtualMachine":
            return rows
        return [dict(r, **{"guest.ipAddress": ips.get(r.get("name"), "10.9.9.9")}) if "guest.ipAddress" in r else r
                for r in rows]
    lab.vc_svc.vim.collect = collect_with_addresses
    lab.vm_names = names
    return lab


ASK = ("avi_query", "Avi big-pool 풀 멤버 상태")


class TestThroughTheMiddleware(unittest.TestCase):
    def test_three_members(self):
        with mock_env():
            lab = lab_with(3)
            out = lab.ask(*ASK)
        self.assertEqual([c[:2] for c in lab.calls], [ASK, ("vcenter_query", "IP 가 10.2.0.1, 10.2.0.2, 10.2.0.3 인 VM")])
        self.assertEqual(vm_cells(out["reply"]), [lab.vm_names[0], "찾지 못함", lab.vm_names[2]])
        self.assertNotIn("전체", out["reply"])

    def test_vcenters_own_code_with_korean_labels_on(self):
        # VC_TABLE_LABELS=ko as on lab159 (run 49743004410), through vCenter's own decoration: the names are read.
        for labels in (False, True):
            with self.subTest(labels=labels), mock_env():
                lab = lab_with(3)
                lab.vc_svc.config.table_labels = labels
                out = lab.ask(*ASK)
                self.assertEqual(vm_cells(out["reply"]), [lab.vm_names[0], "찾지 못함", lab.vm_names[2]])

    def test_forty_members_through_avis_own_code(self):
        # Avi's own cap (2800) carries 15 of 40 rows in this shape: every one of them gets a VM whatever vCenter's cap
        # or the model length (QA r1 F2, admin 12-16 15:04 A안), the count says the rest. In the lab the answer grows
        # from 2,693 to 3,226 characters (1.2x) -- within Avi's cap x 1.3 (3,640).
        for env in ({}, {"VC_MAX_RESPONSE_CHARS": "2000"}, {"VC_MAX_RESPONSE_CHARS": "1000"}, {"BRCM_MAX_MODEL_LEN": "32768"},
                    {"BRCM_VM_LB_MEMBERS_CHARS": "6000"}, {"BRCM_VM_LB_CHARS": "2800"}):
            with self.subTest(env), mock_env(**env):
                lab = lab_with(40)
                out = lab.ask(*ASK)
                cells = vm_cells(out["reply"])
                self.assertEqual(len(cells), 15)
                self.assertEqual(cells[1], "찾지 못함")
                self.assertEqual([c for k, c in enumerate(cells) if k != 1], [lab.vm_names[k] for k in range(15) if k != 1])
                self.assertIn("표의 15줄 중 VM 이름 14개, 찾지 못함 1개. Avi 의 답에 실리지 않은 25개는 VM 을 찾지 "
                              "않았습니다(전체 40개).", out["reply"])
                self.assertEqual([p["ip"] for p in out["pools"]], [f"10.2.0.{i}" for i in range(1, 16)])
                self.assertEqual(out["member_count"], 40)
                self.assertLessEqual(wire_len(out), vmlb.members_cap())
                self.assertEqual([c[0] for c in lab.calls], ["avi_query", "vcenter_query"])  # one vCenter call for the page
        # An operator's room smaller than the answer with the column: Avi's answer as it came, all 15 rows.
        # QA r2 N1: and it says why the column is not there.
        with mock_env(BRCM_VM_LB_MEMBERS_CHARS="3000"):
            lab = lab_with(40)
            out = lab.ask(*ASK)
        self.assertNotIn("| VM |", out["reply"])
        self.assertEqual(len(table_rows(out["reply"])), 15)
        self.assertTrue(out["reply"].endswith("\n\nVM 칸은 답의 상한 때문에 붙이지 않았습니다."), out["reply"][-80:])
        self.assertEqual(len(out["pools"]), 15)

    def test_off_is_avis_answer_as_it_came(self):
        for env in ({"BRCM_VM_LB": "off"}, {"BRCM_VM_LB_MEMBERS": "off"}):
            with mock_env(**env):
                lab = lab_with(3)
                out = lab.ask(*ASK)
            self.assertEqual([c[0] for c in lab.calls], ["avi_query"], env)
            self.assertIn("| 풀 | 가상 서비스 | 서버 | 이름 | 상태 | 사유 |", out["reply"], env)
            self.assertIn("pools", out, env)

    def test_a_question_held_for_a_legacy_vcenter_gets_no_column(self):
        # A legacy vCenter's sentence is that vCenter's alone (targets.py): the mounted vCenter is not asked for it.
        from brcm_mcp import handover
        token = handover._legacy_held.set("ks-vcs7")
        try:
            with mock_env():
                lab = lab_with(3)
                out = lab.ask(*ASK)
        finally:
            handover._legacy_held.reset(token)
        self.assertEqual([c[0] for c in lab.calls], ["avi_query"])
        self.assertNotIn("| VM |", out["reply"])

    def test_vcenter_down_leaves_avis_cells_and_says_not_read(self):
        with mock_env():
            lab = lab_with(3)
            lab.vc_svc.vim.collect = _raising
            out = lab.ask(*ASK)
        self.assertIn("| big-pool | web-vs | 10.2.0.1:80 |", out["reply"])
        self.assertTrue(all(c in ("확인 못 함", "찾지 못함") for c in vm_cells(out["reply"])), out["reply"])

    def test_what_comes_before_and_after_the_answer_in_both_settings_of_the_ledger(self):
        # The answer is Avi's (A's review P2-1 on #1092; it was written as the gateway's before): a bare "나머지" after it
        # is Avi's table's -- three servers on one page, so the gateway says the table showed its last row (AVI_MEMBERS_END,
        # #959 A-01; before, Avi read it as its service list) -- as with the column off, and not the list the user saw
        # before it, nor the address lookup. Each cell is also what it is with the column off (BRCM_VM_LB_MEMBERS).
        # Pinned for both settings of the follow, flows with an answer before and after (#1078).
        flows = {
            "a list seen before, then the rest": ([("vcenter_query", "VM 목록 보여줘"), ASK, ("vcenter_query", "나머지 보여줘")],
                                                {"default": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다", "off": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다"}),
            "another VM seen before, then this VM": ([("vcenter_query", "bvx-testvm02 VM 정보"), ASK,
                                                     ("vcenter_query", "이 VM 스냅샷 보여줘")],
                                                    {"default": "bvx-testvm02", "off": "bvx-testvm02"}),
            "the rest right after": ([ASK, ("vcenter_query", "나머지 보여줘")],
                                     {"default": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다", "off": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다"}),
            # Asked of avi_query too: the gateway holds the table's place, not Avi (it was Avi's service list before).
            "the rest of Avi right after": ([ASK, ("avi_query", "나머지 보여줘")],
                                            {"default": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다", "off": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다"}),
            "a cause's fix right after": ([ASK, ("vcenter_query", "해결 방법 알려줘")],
                                          {"default": "no_previous_question", "off": "no_previous_question"}),
            "more detail right after": ([ASK, ("vcenter_query", "더 자세히 알려줘")], {"default": "no_match", "off": "no_match"}),
        }
        for name, (flow, wanted) in flows.items():
            for mode in ("default", "off"):
                with self.subTest(name, ledger=mode), mock_env(mode):
                    lab = lab_with(3)
                    for tool, q in flow:
                        out = lab.ask(tool, q)
                    self.assertIn(wanted[mode], str(out), str(out)[:300])
                    self.assertNotIn("| VM |", str(out.get("reply") or ""))           # never the table again
                with self.subTest(name, ledger=mode, column="off"), mock_env(mode, BRCM_VM_LB_MEMBERS="off"):
                    lab = lab_with(3)
                    for tool, q in flow:
                        without = lab.ask(tool, q)
                    self.assertEqual(without, out)
                    self.assertNotIn("10.2.0.", str(out.get("reply") or ""))          # nor the lookup's VMs

    # The settings of the follow, and whether the column is added in each (QA r5 P3 F1 of #1092): only where vCenter reads
    # every group of its memory from the ledger (ledger.follow_reads_vcenter). shadow, on ("record") and read with a group
    # left out keep the lookup's writes in vCenter's own slot as off does. The gate was the four groups measured to be
    # written (rest, fleet, notes, question) until #1101 QA r1 P2-1: the lookup's remember_fleet empties the document
    # page (doc) too, which the measurement did not count -- so each of the six left out keeps the column off.
    FOLLOW_SETTINGS = (("default", {}, True), ("read", {}, True), ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}, True),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,notes,question"}, True),
                       ("off", {}, False), ("shadow", {}, False), ("on", {}, False),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc"}, False),
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,notes,question"}, False),   # #1092's four
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,object,notes,question"}, False),    # no doc
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,fleet,object,notes,question"}, False),    # no rest
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,object,notes,question"}, False),     # no fleet
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,notes,question"}, False),      # no object
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,question"}, False),     # no notes
                       ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,notes"}, False))        # no question

    def test_a_lookup_vcenter_paged_is_not_continued_after_the_answer(self):
        # Two VMs per address: vCenter's lookup is a page of 15 of 22 ("22 of 188"). Where the follow reads vCenter's
        # groups the lookup is asked in the context box and not the user's; elsewhere (off: no box; shadow, on, read with
        # only "doc": the groups are vCenter's own slot) it would stay vCenter's own last question -- "나머지 VM 보여줘",
        # "다음 페이지" and a "나머지" after another list showed its 16th to 22nd VMs, a page the user never saw (QA r4
        # P3-1, r5 P3 F1 of #1092). So there the column is not added and Avi's answer is as it came: each of these flows
        # is what it is with the column off, in every setting, and never the lookup's page.
        V = lambda q: ("vcenter_query", q)  # noqa: E731
        flows = {"the rest of the VMs": [ASK, V("나머지 VM 보여줘")],
                 "the next page": [ASK, V("다음 페이지")],
                 "Avi's service list, then the rest of the VMs": [ASK, ("avi_query", "가상 서비스 목록"), V("나머지 VM 보여줘")],
                 "the host list, then the rest": [ASK, V("호스트 목록"), V("나머지 보여줘")],
                 "the rest": [ASK, V("나머지 보여줘")]}
        for name, flow in flows.items():
            for mode, more, column_added in self.FOLLOW_SETTINGS:
                with self.subTest(name, ledger=mode, **more):
                    got, labs = {}, {}
                    for column in ("on", "off"):
                        with mock_env(mode, **more, **({} if column == "on" else {"BRCM_VM_LB_MEMBERS": "off"})):
                            labs[column] = lab = lab_with(12, twice=True)
                            got[column] = [lab.ask(t, q) for t, q in flow]
                    self.assertEqual("| VM |" in got["on"][0]["reply"], column_added)
                    # The address lookup is asked only where the column is added.
                    self.assertEqual(any("10.2.0.1" in c[1] for c in labs["on"].calls if c[0] == "vcenter_query"),
                                     column_added)
                    if not column_added:
                        self.assertEqual(got["on"][0], got["off"][0])        # Avi's answer as it came
                    self.assertEqual(got["on"][1:], got["off"][1:])
                    for out in got["on"][1:]:
                        self.assertNotIn("10.2.0.", str(out))
                        self.assertNotIn("22 of 188", str(out))
        with mock_env():
            lab = lab_with(12, twice=True)
            table = lab.ask(*ASK)
        self.assertIn("vCenter 가 이 주소들의 VM 22대 중 15대만 실어 같은 주소의 VM 이 더 있을 수 있습니다", table["reply"])
        self.assertEqual(vm_cells(table["reply"])[1], "확인 못 함")           # not on vCenter's page: not "none"


async def _raising(*_a, **_kw):
    raise RuntimeError("vCenter unreachable")


class TestTheFollowSettingsTheColumnNeeds(unittest.TestCase):
    def test_the_column_needs_every_group_of_vcenter_read(self):
        # QA r5 P3 F1 of #1092: not "the follow is not off" but "what the lookup writes is read from the ledger" -- and
        # since #1101 QA r1 P2-1 that is every group of vCenter's memory, not the four once measured.
        from brcm_mcp import ledger
        # Written out, not read back from the constant (QA r6 P3-1 of #1092): a list that lost a group would otherwise
        # pass every case below with the gate narrowed with it.
        self.assertEqual(ledger.READ_GROUPS_BUILT, ("doc", "rest", "fleet", "object", "notes", "question"))
        cases = [("default", {}, True), ("read", {}, True), ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}, True),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc,rest,fleet,object,notes,question"}, True),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "nsx.doc,nsx.rest"}, True),     # vCenter's six stay (#1083)
                 ("off", {}, False), ("shadow", {}, False), ("on", {}, False),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "doc"}, False),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "none"}, False),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet"}, False),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,notes,question"}, False),   # #1092's four: no doc
                 ("  READ ", {}, True),                                                   # the mode as typed
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": " Doc ,Fleet , REST ;notes,QUESTION, object "}, True),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": " Fleet , REST ;notes,QUESTION "}, False),
                 ("read", {"BRCM_LEDGER_FOLLOW_GROUPS": "nsx"}, True)]        # a name not built: the default six
        for mode, more, wanted in cases:
            with self.subTest(mode, **more), mock_env(mode, **more):
                self.assertEqual(ledger.follow_reads_vcenter(), wanted)

    def test_a_turn_made_while_the_ledger_rests_gets_no_column(self):
        # The same gate as the engine hosts' (handover._vcenter_reads_ledger, A's review on #1101, P2): a Turn made while
        # the ledger's file rests reads no group (#1104), so the address lookup is not asked -- no vCenter call, and Avi's
        # answer byte for byte -- in every setting that adds the column outside the window.
        from test_avi_se_host import in_the_rest
        for mode, more, added in TestThroughTheMiddleware.FOLLOW_SETTINGS:
            if not added:
                continue
            with self.subTest(mode, **more):
                with mock_env(mode, **more):
                    lab = lab_with(3)
                    with in_the_rest(lab):
                        rest = lab.text(*ASK)
                with mock_env(mode, **more, BRCM_VM_LB_MEMBERS="off"):
                    off = lab_with(3).text(*ASK)
                self.assertEqual([c[0] for c in lab.calls], ["avi_query"])
                self.assertEqual(rest, off)
                self.assertNotIn("| VM |", rest)

    def test_the_writes_of_the_address_lookup_are_inside_the_gate(self):
        # As test_avi_se_host's: measured as a diff from a full seed, so the fields the lookup empties count (#1101 QA r1
        # P2-1 -- the measurement of #1092 counted only the set ones and missed doc). Addresses vCenter has (a fleet
        # answer), two VMs on each (a cut page), and one it has not.
        from brcm_mcp import vmlb
        from test_avi_se_host import assert_inside_the_gate, lookup_writes
        for n, twice in ((3, False), (12, True)):
            with self.subTest(members=n, twice=twice):
                lab = lab_with(n, twice=twice)
                written = lookup_writes(lab.vc_svc, [{"request": vmlb.lookup_request(["10.2.0.1", "10.2.0.3"])},
                                                     {"request": vmlb.lookup_request(["10.77.0.1"])}])
                assert_inside_the_gate(self, written)


class TestTheAnswerIsAvisAfterAnotherProductsDocument(unittest.TestCase):
    """A's review P2-1 on #1092: written as the gateway's answer, the column's answer left the turn as it was before it, so
    a document of vCenter's or a page NSX was asked for and dropped went on after Avi's table ("나머지 보여줘" -> NSX's
    p.8786 · Port Groups (이어서), a page the user never saw; "더 자세히" -> KB 324542 · Cause). The answer is Avi's: after
    it, every one of these is what it is with the column off. vCenter and NSX are the lifecycle lab's (their real code and
    the KB in this checkout, test_cover_dropped's way: vCenter's memory "global" as on 159), Avi its fake controller."""

    setUpClass = classmethod(lambda cls: TG.TestTheLifecycleTableIsADocumentAnswer.setUpClass.__func__(cls))
    FLOWS = {
        "vCenter's KB, then Avi's members, then the rest asked of NSX":
            [("vcenter_query", "Segment 포트 연결 안 됨"), ASK, ("nsx_query", "나머지 보여줘")],
        "vCenter's KB, then Avi's members, then more detail asked of vCenter":
            [("vcenter_query", "Segment 포트 연결 안 됨"), ASK, ("vcenter_query", "더 자세히")],
        "NSX's how-to page, then Avi's members, then the rest asked of NSX":
            [("nsx_query", "NSX Edge 배포 방법"), ASK, ("nsx_query", "나머지 보여줘")],
        # QA r2 of #1101 (on main 499255f, the default then reading none of NSX's groups): vCenter's KB question asks NSX
        # too and drops its page (p.8786), which stayed in NSX's own memory; after Avi's answer vCenter has nothing to go
        # on with and hands "다음 페이지" to nsx_query, which opened that page "(이어서)". NSX's groups read by default
        # (the admin's decision 3 on #1083): NSX starts from the ledger's slot, which never held it.
        "vCenter's KB, then Avi's members, then the next page asked of vCenter":
            [("vcenter_query", "Segment 포트 연결 안 됨"), ASK, ("vcenter_query", "다음 페이지")],
        "vCenter's KB, then Avi's members, then the next page (쪽) asked of vCenter":
            [("vcenter_query", "Segment 포트 연결 안 됨"), ASK, ("vcenter_query", "다음 쪽")],
    }
    SETTINGS = ({}, {"BRCM_LEDGER_FOLLOW": "off"}, {"BRCM_LEDGER_FOLLOW_GROUPS": "all"})
    # What the last answer is, the same with the column and without it. With the follow off, vCenter's own memory still
    # holds its KB after any other product's answer and "더 자세히" opens the KB's next section -- main's answer after
    # Avi's table, not this PR's (said in the report of #1092).
    WANTED = {"vCenter's KB, then Avi's members, then the rest asked of NSX": {"": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다", "off": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다"},
              "vCenter's KB, then Avi's members, then more detail asked of vCenter": {"": '"no_match"', "off": "KB 324542 · Cause"},
              "NSX's how-to page, then Avi's members, then the rest asked of NSX": {"": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다", "off": "직전 답의 Avi 풀 멤버 표는 마지막 서버까지 보였습니다"},
              "vCenter's KB, then Avi's members, then the next page asked of vCenter":
                  {"": "이어서 보여줄 내용이 없습니다", "off": "KB 324542 · Process"},
              "vCenter's KB, then Avi's members, then the next page (쪽) asked of vCenter":
                  {"": "이어서 보여줄 내용이 없습니다", "off": "KB 324542 · Process"}}
    NEVER = ("p.8786", "Port Groups (이어서)", "p.2773")              # pages the user never saw, or two answers back

    def ask_in_turn(self, questions, env):
        import test_avi_lab as L
        import vcenter_mcp.config as vcc
        from fastmcp import FastMCP, Client
        from brcm_mcp.handover import make_middleware
        from brcm_mcp.plain import make_plain_middleware
        from vcenter_mcp.spec_index import ApiIndex as VcIndex
        from vcenter_mcp.tools import ToolService as VcService, slim_result as vc_slim, next_into_note
        from nsx_mcp.config import Config as NsxConfig
        from nsx_mcp.spec_index import ApiIndex as NsxIndex
        from nsx_mcp.tools import ToolService as NsxService, slim_result as nsx_slim
        from brcm_mcp import ledger
        self.vc_demo.build(2800)
        index = VcIndex()
        index.add_spec(self.vc_demo.SPEC, "vcenter")
        vc_svc = VcService(vcc.Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                                      lean_tools=True, turn_memory="global", kb_source=self.vc_kb, kb_response_chars=2400),
                           index, self.vc_demo.Rest())
        vc_svc.vim = self.vc_demo.Vim()
        nsx_svc = NsxService(NsxConfig(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                                       lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=self.nsx_kb),
                             NsxIndex(), self.nsx_demo.FakeNsx())
        answers = dict(L.TC.ANSWERS)
        pool = {"uuid": "pool-1", "name": "big-pool", "servers": [{"ip": {"addr": f"10.2.0.{i}"}, "port": 80} for i in (1, 2, 3)]}
        answers["/api/pool"] = {"count": 1, "results": [pool]}
        answers["/api/pool/pool-1"] = pool
        answers["/api/pool/pool-1/runtime/server"] = [{"server_ip": {"addr": f"10.2.0.{i}"}, "port": 80,
                                                       "oper_status": {"state": "OPER_UP"}} for i in (1, 2, 3)]
        avi_svc = L.TC.service(answers=answers)
        vc, nsx, avi = FastMCP("vc"), FastMCP("nsx"), FastMCP("avi")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            return next_into_note(vc_slim(await vc_svc.query(request=request, name=name, limit=15)), 2400)

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            return nsx_slim(await nsx_svc.query(request=request, limit=15))

        @avi.tool(name="avi_query")
        async def avi_query(request: str, name: str = ""):
            return await avi_svc.query(request, name=name)

        parent = FastMCP("brcm")
        for m in (vc, nsx, avi):
            parent.mount(m)
        parent.add_middleware(make_plain_middleware())
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query", "avi_query"}))

        async def go():
            out = []
            async with Client(parent) as c:
                for tool, question in questions:
                    r = await c.call_tool(tool, {"request": question}, raise_on_error=False)
                    out.append("".join(getattr(x, "text", "") for x in r.content))
            return out
        keys = ("BRCM_LEDGER", "BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_GROUPS", "BRCM_VM_LB_MEMBERS", "BRCM_STARTER_CHIPS")
        with mock.patch.dict(os.environ):
            for k in keys:
                os.environ.pop(k, None)
            os.environ.update(dict(env, BRCM_STARTER_CHIPS="off"))
            ledger.reset()
            try:
                return asyncio.run(go())
            finally:
                ledger.reset()

    def test_after_avis_table_with_the_column_is_what_it_is_without_it(self):
        for name, flow in self.FLOWS.items():
            for env in self.SETTINGS:
                with self.subTest(name, **env):
                    on = self.ask_in_turn(flow, env)
                    off = self.ask_in_turn(flow, dict(env, BRCM_VM_LB_MEMBERS="off"))
                    # The column is there where the follow is read; with it off there is none (QA r4 P3-1: the lookup
                    # would stay in vCenter's own memory), and the answers are the same trivially.
                    self.assertEqual("| VM |" in on[1], env.get("BRCM_LEDGER_FOLLOW") != "off")
                    self.assertNotIn("| VM |", off[1])
                    self.assertEqual(on[-1], off[-1])
                    self.assertIn(self.WANTED[name]["off" if env.get("BRCM_LEDGER_FOLLOW") == "off" else ""], on[-1])
                    for text in self.NEVER:
                        self.assertNotIn(text, on[-1])

    def test_the_next_page_after_avis_answer_and_its_neighbours(self):
        # The neighbours of the p.8786 flow above, in each setting: the KB's own next page, NSX's list end after a list of
        # NSX's, and -- with NSX's groups switched off (nsx.none, the way back) -- main's answer, the page never seen.
        kb, nxt = ("vcenter_query", "Segment 포트 연결 안 됨"), ("vcenter_query", "다음 페이지")
        t0 = ("nsx_query", "T0 게이트웨이 목록")
        cases = ((("KB, then the next page", [kb, nxt]), {"": "KB 324542 · Process", "nsx.none": "KB 324542 · Process",
                                                       "off": "KB 324542 · Process", "all": "KB 324542 · Process"}),
                 (("KB, NSX's T0 list, then the next page", [kb, t0, nxt]),
                  {"": "목록의 끝입니다", "nsx.none": "목록의 끝입니다", "off": "KB 324542 · Process", "all": "목록의 끝입니다"}),
                 (("KB, Avi's members, then the next page", [kb, ASK, nxt]),
                  {"": "이어서 보여줄 내용이 없습니다", "nsx.none": "VCF 9.1 문서 p.8786 · Port Groups (이어서)",
                   "off": "KB 324542 · Process", "all": "이어서 보여줄 내용이 없습니다"}))
        envs = {"": {}, "nsx.none": {"BRCM_LEDGER_FOLLOW_GROUPS": "nsx.none"}, "off": {"BRCM_LEDGER_FOLLOW": "off"},
                "all": {"BRCM_LEDGER_FOLLOW_GROUPS": "all"}}
        for (name, flow), wanted in cases:
            for setting, said in wanted.items():
                with self.subTest(name, setting=setting):
                    last = self.ask_in_turn(flow, envs[setting])[-1]
                    self.assertIn(said, last)
                    if setting != "nsx.none":
                        self.assertNotIn("p.8786", last)

    def test_the_document_page_before_is_not_emptied_by_the_lookup(self):
        # #1101 QA r1 P2-1 on #1092's gate: with the members on three of vCenter's VMs the address lookup is a fleet answer,
        # and vCenter's remember_fleet empties the document page (kb_page, last_was_kb). With doc kept in vCenter's own
        # slot ("rest,fleet,notes,question" -- the four the gate named) the column was added and "다음 페이지" after Avi's
        # table no longer went on with KB 324542 (a VCF manual page came instead). Where a group is kept the column is not
        # added now, so what follows is what it is with the column off, in every setting.
        orig = self.vc_demo.Vim.collect

        async def collect(vim, kind, properties, *a, **kw):
            rows = await orig(vim, kind, properties, *a, **kw)
            if kind != "VirtualMachine":
                return rows
            return [dict(r, **{"guest.ipAddress": f"10.2.0.{i + 1}" if i < 3 else "10.9.9.9"}) if "guest.ipAddress" in r
                    else r for i, r in enumerate(rows)]
        settings = ({}, {"BRCM_LEDGER_FOLLOW": "off"},
                    {"BRCM_LEDGER_FOLLOW": "read", "BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,notes,question"},
                    {"BRCM_LEDGER_FOLLOW": "read", "BRCM_LEDGER_FOLLOW_GROUPS": "rest,fleet,object,notes,question"})
        with mock.patch.object(self.vc_demo.Vim, "collect", collect):
            for tail in ("다음 페이지", "다음 쪽", "show me the rest"):
                flow = [("vcenter_query", "Segment 포트 연결 안 됨"), ASK, ("vcenter_query", tail)]
                for env in settings:
                    with self.subTest(tail, **env):
                        on = self.ask_in_turn(flow, env)
                        off = self.ask_in_turn(flow, dict(env, BRCM_VM_LB_MEMBERS="off"))
                        self.assertEqual("| VM |" in on[1], env == {})
                        if env == {}:
                            self.assertIn("bvx-", on[1])               # the lookup found VMs: a fleet answer was written
                        self.assertEqual(on[-1], off[-1])
                        if env.get("BRCM_LEDGER_FOLLOW_GROUPS") and tail != "show me the rest":
                            self.assertIn("KB 324542", on[-1])          # the page the user saw, as main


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
    # #1104 QA r1 F-1: in a Turn made while the ledger's file rests the VM column's address lookup was asked (its gate read
    # the setting only) and stayed in vCenter's own slot -- "나머지 VM 보여줘" went on with the lookup's page ("게스트 대표
    # 주소가 10.2.0.1, … 인 VM"), not the VM list. One gate now (handover._vcenter_reads_ledger): not asked in that minute.
    def test_the_list_before_the_table_goes_on_and_the_lookup_is_not_asked(self):
        V = lambda q: ("vcenter_query", q)  # noqa: E731
        for rest in ("나머지 VM 보여줘", "나머지 보여줘"):
            for resting in (False, True):
                with self.subTest(rest=rest, resting=resting):
                    outs, lab = asked_with_a_real_rest(lambda: lab_with(3), [V("VM 목록 보여줘"), ASK, V(rest)],
                                                       1 if resting else 99, mock_env.with_more)
                    looked_up = [c for c in lab.calls if c[0] == "vcenter_query" and "인 VM" in c[1]]
                    self.assertEqual(bool(looked_up), not resting)
                    self.assertEqual("| VM |" in outs[1]["reply"], not resting)
                    if rest == "나머지 VM 보여줘":
                        self.assertIn("16~30번째", str(outs[2].get("headline")))
                    self.assertNotIn("10.2.0.", str(outs[2]))


if __name__ == "__main__":
    unittest.main()
