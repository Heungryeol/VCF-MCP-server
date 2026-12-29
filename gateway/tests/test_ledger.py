"""The conversation ledger (#672 step 2): one row per answer the user got, per conversation, kept across restarts.

The state a follow-up reads was in four places and they disagreed: an answer the gateway asked for and threw away
continued the next "나머지 보여줘" (#669 R669-1). The ledger writes only the outermost call -- what reached the user --
and a gateway that starts again picks up the product that answered last from it.
"""
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from brcm_mcp import ledger  # noqa: E402
from test_gateway import call_tool  # noqa: E402


def doc(head, stars=""):
    line = f"**근거 일치도: {stars}**\n\n" if stars else ""
    return {"status": 200, "ok": True, "source": "kb", "headline": head, "data": [{"excerpt": line + "본문"}],
            "next": ["KB 376425 Cause 보여줘"]}


class LedgerCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "state", "ledger.db")
        self.saved = {k: os.environ.get(k) for k in ("BRCM_LEDGER", "BRCM_LEDGER_PATH", "BRCM_LEDGER_DAYS")}
        os.environ.update(BRCM_LEDGER="on", BRCM_LEDGER_PATH=self.path)
        os.environ.pop("BRCM_LEDGER_DAYS", None)
        ledger.reset()

    def tearDown(self):
        ledger.reset()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestTheFile(LedgerCase):

    def test_rows_in_order_per_conversation_and_only_the_owner_reads_the_file(self):
        book = ledger.get()
        book.write("a", "nsx_query", "vcenter", "vCLS VM 이 없어졌어", doc("KB 376425 · Resolution"))
        book.write("b", "ops_query", "ops", "알림 보여줘", {"ok": True, "headline": "알람 5건"})
        book.write("a", "vcenter_query", "vcenter", "나머지 보여줘", doc("KB 376425 · Cause (이어서)"))
        last = book.last("a")
        self.assertEqual((last["tool"], last["product"], last["ref"]), ("vcenter_query", "vcenter", "KB 376425 · Cause (이어서)"))
        self.assertEqual(last["chips"], ["KB 376425 Cause 보여줘"])
        self.assertEqual([r["request"] for r in book.recent("a")], ["나머지 보여줘", "vCLS VM 이 없어졌어"])
        self.assertEqual(book.last("b")["ref"], "")
        self.assertIsNone(book.last("c"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_rows_older_than_the_days_are_deleted(self):
        os.environ["BRCM_LEDGER_DAYS"] = "30"
        ledger.reset()
        book = ledger.get()
        now = time.time()
        book.write("a", "nsx_query", "nsx", "옛 질문", {}, now=now - 31 * 86400)
        book.write("a", "nsx_query", "nsx", "새 질문", {}, now=now)
        book._purged = 0.0
        self.assertEqual(book.purge(now), 1)
        self.assertEqual([r["request"] for r in book.recent("a")], ["새 질문"])

    def test_the_reference_an_answer_opened(self):
        self.assertEqual(ledger.reference({"headline": "VCF 9.1 문서 p.4241 · Shut Down"}), "p.4241")
        self.assertEqual(ledger.reference({"headline": "세그먼트 12개"}), "")
        self.assertEqual(ledger.reference(None), "")


class TestReviewOf674(LedgerCase):

    def test_a_locked_or_broken_file_does_not_fail_the_call(self):
        # R674-1: the read on a new Turn was outside any try; a locked database also held the loop 5 s per call.
        book = ledger.get()
        book._db.close()                                    # any read now raises
        with self.assertLogs("brcm_mcp.ledger", "WARNING") as seen:
            self.assertIsNone(book.resume("global"))
            self.assertIsNone(book.resume("global"))
        self.assertEqual(len(seen.output), 1)               # one warning, not one per call
        self.assertIn("handover ledger: read failed", seen.output[0])
        self.assertLessEqual(ledger.DB_TIMEOUT, 1.0)

    def test_a_failure_pauses_the_file_and_a_recovery_is_said(self):
        # R674-13: a database that stays locked held every call 0.5 s; one warning ever, and no "works again".
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "q", {})
        with self.assertLogs("brcm_mcp.ledger", "INFO") as seen:
            book.failed("read", RuntimeError("locked"))
            self.assertTrue(book.paused())
            self.assertIsNone(book.resume("a"))           # paused: the file is not touched
            book._paused_until = 0.0
            self.assertEqual(book.resume("a"), "vcenter")
        text = "\n".join(seen.output)
        self.assertIn("read failed", text)
        self.assertIn("read works again", text)

    def test_a_locked_file_at_start_keeps_the_ledger_on(self):
        # R674-16: the purge in __init__ failed on a locked file and the ledger was off for the life of the process.
        with mock.patch.object(ledger.Ledger, "purge", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertLogs("brcm_mcp.ledger", "WARNING"):
                self.assertIsNotNone(ledger.get())

    def test_an_old_answer_is_not_resumed(self):
        # R674-3: a product's page lasts minutes; a 30-day-old last_product would beat the tool the model chose.
        book = ledger.get()
        now = time.time()
        book.write("a", "vcenter_query", "vcenter", "q", {}, now=now - ledger.RESUME_SECONDS - 60)
        self.assertIsNone(book.resume("a", now))
        book.write("a", "vcenter_query", "vcenter", "q", {}, now=now - 60)
        self.assertEqual(book.resume("a", now), "vcenter")

    def test_a_secret_in_the_sentence_is_not_kept(self):
        # R674-4
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "esx08 root 암호는 Passw0rd! 로 접속해서 확인", {})
        book.write("a", "vcenter_query", "vcenter", "password=Hunter2x token: eyJhbGciOiJIUzI1NiJ9", {})
        rows = [r["request"] for r in book.recent("a")]
        self.assertTrue(all("Passw0rd" not in r and "Hunter2x" not in r and "eyJhbGci" not in r for r in rows), rows)
        self.assertIn("암호는 ****", rows[1])
        for said, kept in (("비번은 VMware1! 이야", "비번은 ****"), ("root/VMware1! 로 로그인", "root/****"),
                           ("administrator@vsphere.local/VMware1!", "administrator@vsphere.local/****")):
            self.assertIn(kept, ledger.masked(said))

    def test_ordinary_sentences_about_passwords_stay_as_asked(self):
        # R674-11: the first mask turned the word after any keyword into ****.
        for q in ("암호 정책 보여줘", "토큰 만료 알림", "password 변경 방법", "API key 만료", "vSAN 암호화 설정",
                  "암호가 만료됐어", "pwdLastSet 값", "root 암호 만료일", "secret 저장소 위치", "암호는 어디서 바꿔?",
                  "token is expired", "vm/folder1 보여줘", "NSX admin 계정 잠김",
                  # R674-14: dates and paths are what they look like.
                  "root 암호는 2026-12-01 에 만료돼?", "토큰은 2026-11-30T09:00 까지", "/root/vmware-support-2026.tgz 위치",
                  "https://nsx01/admin/settings2 열어", "esx01:/root/VMware1.log"):
            with self.subTest(q):
                self.assertEqual(ledger.masked(q), q)

    def test_an_existing_file_is_made_the_owners(self):
        # R674-5
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        open(self.path, "w").close()
        os.chmod(self.path, 0o644)
        ledger.get()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_two_ids_that_clean_to_the_same_text_are_two_conversations(self):
        # R674-6
        keys = []
        for value in ("chat/1", "chat_1", "가" * 130, "가" * 131):
            with mock.patch("fastmcp.server.dependencies.get_http_headers",
                            lambda include_all=False, v=value: {"x-openwebui-chat-id": v}):
                keys.append(ledger.conversation_key())
        self.assertEqual(len(set(keys)), 4)


class TestTheMaskIsLinear(unittest.TestCase):
    def test_a_long_run_of_blanks_after_the_keyword_is_quick(self):
        # #659 G-45: "password" + 10,000 blanks + "x" took 0.9 s, 20,000 about 4 s, on every call the ledger kept.
        import time
        from brcm_mcp import ledger
        start = time.monotonic()
        for n in (10000, 20000, 40000):
            ledger.masked("password" + " " * n + "x")
            ledger.masked("암호" + " " * n + "는")
            ledger.masked("password is" + " " * n + "x")
            ledger.masked("password is " + " " * n + ":")
        self.assertLess(time.monotonic() - start, 1.0)
        # What it masked before, it still masks.
        for said, kept in (("password is Passw0rd!", "password is ****"), ("암호는 VMware1!", "암호는 ****"),
                           ("password: abcdef12", "password: ****"), ("password = abcdef12", "password = ****"),
                           ("password 변경 방법", "password 변경 방법"),
                           # Review R750r2-3: "is:" was masked before the linear form and was not after it.
                           ("password is:VMware1!", "password is:****"), ("password is: VMware1!", "password is: ****"),
                           ("token is = abcdef1234567", "token is = ****"), ("암호 is: VMware1!", "암호 is: ****")):
            with self.subTest(said=said):
                self.assertEqual(ledger.masked(said), kept)


class TestOffByDefault(LedgerCase):

    def test_off_writes_nothing_and_keeps_one_global_memory(self):
        os.environ.pop("BRCM_LEDGER")
        ledger.reset()
        from brcm_mcp.handover import memory_key
        self.assertIsNone(ledger.get())
        self.assertEqual(memory_key(None), "global")
        self.assertFalse(os.path.exists(self.path))

    def test_a_path_that_cannot_be_opened_turns_it_off_not_the_gateway(self):
        blocker = os.path.join(self.dir, "file")
        open(blocker, "w").close()
        os.environ["BRCM_LEDGER_PATH"] = os.path.join(blocker, "ledger.db")    # a directory under a file
        ledger.reset()
        with self.assertLogs("brcm_mcp.ledger", "WARNING"):
            self.assertIsNone(ledger.get())


class TestInTheGateway(LedgerCase):
    """The scripted two products of test_gateway.TestAWeakDocumentAsksTheOtherDocuments: NSX's weak page gives way to
    vCenter's KB, and the NSX call the gateway threw away is not the user's."""

    def build(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        calls = self.calls = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request))
            if "나머지" in request:
                return doc("KB 376425 · Cause (이어서)")
            if "목록" in request:                       # a list that offers its rest, as vCenter's does
                return {"ok": True, "headline": "VM 30대 중 15대", "next": ["나머지 보여줘"]}
            return doc("KB 376425 · Resolution") if "vCLS" in request else {"ok": True, "headline": "VM 3대"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx", request))
            if "없어졌어" in request:
                return doc("p.2057 · Multi-Rack L2", "★☆☆ 낮음")
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def test_only_the_answer_the_user_got_is_written(self):
        gw = self.build()
        self.assertIn("KB 376425", call_tool(gw, "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"}))
        rows = ledger.get().recent("global")
        self.assertEqual(len(rows), 1)                       # not the NSX page the gateway threw away
        self.assertEqual((rows[0]["tool"], rows[0]["product"], rows[0]["ref"]), ("nsx_query", "vcenter", "KB 376425 · Resolution"))

    def test_the_sentence_kept_is_the_one_the_user_wrote(self):
        # #659 G-07 asks "VM 나머지 보여줘" as the bare "나머지 보여줘" when it continues the VM list; the ledger keeps what the
        # user wrote, not what the product was asked (review R760-5).
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "vcenter_query", {"request": "VM 나머지 보여줘"})
        self.assertEqual(self.calls[-1], ("vcenter", "나머지 보여줘"))
        self.assertEqual([r["request"] for r in ledger.get().recent("global")], ["VM 나머지 보여줘", "VM 목록 보여줘"])   # newest first

    def test_a_restarted_gateway_continues_the_answer_the_user_saw(self):
        call_tool(self.build(), "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        restarted = self.build()                             # a new middleware: its in-process Turn is empty
        text = call_tool(restarted, "nsx_query", {"request": "나머지 보여줘"})
        self.assertIn("Cause (이어서)", text)
        self.assertEqual([c[0] for c in self.calls], ["vcenter"])

    def test_two_conversations_do_not_continue_each_other(self):
        gw = self.build()
        headers = {"x-openwebui-chat-id": "chat-1"}
        with mock.patch("fastmcp.server.dependencies.get_http_headers", lambda include_all=False: headers):
            call_tool(gw, "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
            headers = {"x-openwebui-chat-id": "chat-2"}
            del self.calls[:]
            # chat-2 has answered nothing: its "나머지" is the tool's own, not chat-1's vCenter KB.
            call_tool(gw, "nsx_query", {"request": "나머지 보여줘"})
        self.assertEqual([c[0] for c in self.calls], ["nsx"])
        book = ledger.get()
        key = lambda v: "x-openwebui-chat-id:" + __import__("hashlib").sha256(v.encode()).hexdigest()[:32]
        self.assertEqual(book.last(key("chat-1"))["product"], "vcenter")
        self.assertEqual(book.last(key("chat-2"))["tool"], "nsx_query")

    def test_the_name_sets_say_when_full_and_a_long_name_is_cut(self):
        # #659 G-41: at the cap later sets went unlogged without a word, and a name had no length limit.
        ledger._names_logged.clear()
        with self.assertLogs("brcm_mcp.ledger", "INFO") as seen:
            for i in range(ledger.NAME_SETS_LOGGED + 3):
                with mock.patch("fastmcp.server.dependencies.get_http_headers",
                                lambda include_all=False, i=i: {f"x-h{i}" + "a" * 200: "v"}):
                    ledger.conversation_key()
        text = "\n".join(seen.output)
        self.assertEqual(text.count("request header names"), ledger.NAME_SETS_LOGGED)
        self.assertEqual(text.count("later new sets are not logged"), 1)
        self.assertNotIn("a" * 70, text)
        ledger._names_logged.clear()

    def test_header_names_are_logged_never_their_values(self):
        with mock.patch("fastmcp.server.dependencies.get_http_headers",
                        lambda include_all=False: {"authorization": "Bearer s3cret-value", "mcp-session-id": "abc"}):
            with self.assertLogs("brcm_mcp.ledger", "INFO") as seen:
                # A session per call is no conversation: not a key (see CONVERSATION_HEADERS).
                self.assertEqual(ledger.conversation_key(), "global")
                ledger.conversation_key()                    # the same names again: not logged twice
        text = "\n".join(seen.output)
        self.assertIn("handover ledger: request header names: authorization, mcp-session-id", text)
        self.assertEqual(text.count("request header names"), 1)
        self.assertNotIn("s3cret", text)
        self.assertNotIn("abc", text)


    def test_header_names_are_logged_when_the_ledger_cannot_open(self):
        # 159 (11-16): the file could not be opened, the ledger was off, and the header names -- what the run was for --
        # were never logged (#672). The memory key stays "global"; the names are still written once.
        from brcm_mcp.handover import memory_key
        ledger.reset()
        os.environ["BRCM_LEDGER_PATH"] = "/proc/no-such-dir/ledger.db"
        with mock.patch("fastmcp.server.dependencies.get_http_headers",
                        lambda include_all=False: {"x-openwebui-chat-id": "chat-9", "authorization": "Bearer s3cret"}):
            with self.assertLogs("brcm_mcp.ledger", "INFO") as seen:
                self.assertEqual(memory_key(None), "global")
        text = "\n".join(seen.output)
        self.assertIn("cannot be opened", text)
        self.assertIn("request header names: authorization, x-openwebui-chat-id", text)
        self.assertNotIn("chat-9", text)
        self.assertNotIn("s3cret", text)


    def test_header_names_are_logged_with_the_ledger_off(self):
        # #688 review R688-2: the default deploy (BRCM_LEDGER not set) logs the names too; nothing else changes.
        from brcm_mcp.handover import memory_key
        ledger.reset()
        os.environ.pop("BRCM_LEDGER", None)
        with mock.patch("fastmcp.server.dependencies.get_http_headers",
                        lambda include_all=False: {"x-openwebui-chat-id": "chat-7"}):
            with self.assertLogs("brcm_mcp.ledger", "INFO") as seen:
                self.assertEqual(memory_key(None), "global")
        text = "\n".join(seen.output)
        self.assertEqual(text.count("request header names: x-openwebui-chat-id"), 1)
        self.assertNotIn("cannot be opened", text)
        self.assertNotIn("chat-7", text)
        self.assertFalse(os.path.exists(self.path))


class FollowCase(LedgerCase):
    """BRCM_LEDGER_FOLLOW=on (W-779 step 2): the ledger's follow column."""

    def setUp(self):
        super().setUp()
        self.saved_follow = {k: os.environ.get(k) for k in ("BRCM_LEDGER_FOLLOW", "BRCM_LEDGER_FOLLOW_HOURS")}
        os.environ["BRCM_LEDGER_FOLLOW"] = "on"
        os.environ.pop("BRCM_LEDGER_FOLLOW_HOURS", None)

    def tearDown(self):
        for k, v in self.saved_follow.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def follows(self):
        """The follow column of every row, oldest first: None or the stored JSON as a dict."""
        import json
        rows = ledger.get()._db.execute("SELECT follow FROM turns ORDER BY id").fetchall()
        return [json.loads(r[0]) if r[0] else None for r in rows]


def slot(**fields):
    """A slot as turn_memory.Remembered.follow() hands it over."""
    base = {"name": "", "collection": "", "identifier": "", "last_list": "", "said": [], "sent_chars": 0, "turns": 0,
            "last_kb": "", "last_was_kb": False, "kb_page": {}, "last_fleet": "", "fleet_shown": 0, "fleet_request": "",
            "fleet_args": {}, "rest_page": {}, "no_more_hint": ""}
    base.update(fields)
    return base


class TestTheFollowColumn(FollowCase):

    def test_on_unless_switched_off(self):
        # Unset is "read" since W-779 step 5 (admin decision of 12-11): off has to be said.
        for value, on in (("", True), ("off", False), ("OFF", False), ("0", False), ("false", False), ("on", True),
                          ("record", True), ("shadow", True), ("read", True)):
            with self.subTest(value):
                os.environ["BRCM_LEDGER_FOLLOW"] = value
                self.assertEqual(ledger.follow_enabled(), on)
        del os.environ["BRCM_LEDGER_FOLLOW"]
        self.assertTrue(ledger.follow_enabled())
        self.assertEqual(ledger.follow_mode(), "read")

    def test_a_file_from_before_the_column_gets_it_and_its_rows_stay_readable(self):
        # An existing ledger.db has no follow column: added once at open; the rows already there read as before, and an older
        # gateway that names its columns reads the new file (going back is safe).
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        old = sqlite3.connect(self.path)
        old.executescript("""CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation TEXT NOT NULL,
            ts REAL NOT NULL, tool TEXT NOT NULL, product TEXT, request TEXT NOT NULL, ref TEXT, chips TEXT);
            INSERT INTO turns (conversation, ts, tool, product, request, ref, chips)
            VALUES ('a', %f, 'vcenter_query', 'vcenter', '옛 질문', '', '[]');""" % time.time())
        old.commit()
        old.close()
        book = ledger.get()
        self.assertEqual(book.last("a")["request"], "옛 질문")
        book.write("a", "vcenter_query", "vcenter", "새 질문", {}, follow={"": slot(last_kb="376425")})
        self.assertEqual(book.last_follow("a")[""]["slot"]["last_kb"], "376425")
        columns = [r[1] for r in book._db.execute("PRAGMA table_info(turns)")]
        self.assertEqual(columns.count("follow"), 1)
        ledger.reset()
        self.assertEqual(ledger.get().last("a")["request"], "새 질문")           # a second open adds nothing, breaks nothing
        old_reader = sqlite3.connect(self.path)
        self.assertEqual(old_reader.execute("SELECT request FROM turns ORDER BY id DESC LIMIT 1").fetchone()[0], "새 질문")
        old_reader.close()

    def test_a_row_carries_follow_only_when_given_and_the_newest_per_target_is_read(self):
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "q1", {}, follow={"": slot(last_kb="111111")})
        book.write("a", "vcenter_query", "vcenter", "q2", {})                    # nothing changed: NULL
        book.write("a", "vcenter_query", "vcenter", "q3", {}, follow={"": slot(last_kb="222222"),
                                                                       "ks-vcs7": slot(last_kb="333333")})
        book.write("a", "vcenter_query", "vcenter", "q4", {})
        book.write("b", "vcenter_query", "vcenter", "other chat", {}, follow={"": slot(last_kb="999999")})
        self.assertEqual([f is None for f in self.follows()], [False, True, False, True, False])
        found = book.last_follow("a")
        self.assertEqual({t: v["slot"]["last_kb"] for t, v in found.items()}, {"": "222222", "ks-vcs7": "333333"})
        self.assertGreater(found[""]["ts"], 0)
        self.assertEqual(book.last_follow("b")[""]["slot"]["last_kb"], "999999")
        self.assertEqual(book.last_follow("c"), {})

    def test_a_slot_older_than_its_row_keeps_its_time(self):
        # #1159 Codex P2: taken while the file rested, written with a later answer's row.
        book, now = ledger.get(), time.time()
        book.write("a", "ops_query", "ops", "q1", {}, now=now, follow={"": slot(last_kb="111111"), "nsx": {"kb_article": "p.1"}},
                   follow_ts={"": now - 500, "nsx": now})
        found = book.last_follow("a", now=now)
        self.assertEqual((found[""]["ts"], found["nsx"]["ts"]), (now - 500, now))
        self.assertEqual(found[""]["slot"], slot(last_kb="111111"))              # the time is no field of the product's
        stored = self.follows()[-1]
        self.assertEqual((stored[""]["_at"], "_at" in stored["nsx"]), (now - 500, False))
        book.write("b", "ops_query", "ops", "q1", {}, now=now, follow={"": slot(last_kb="1")}, follow_ts={"": now + 90})
        self.assertEqual(book.last_follow("b", now=now)[""]["ts"], now)

    def test_an_older_target_is_still_found_behind_rows_that_changed_others(self):
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "q1", {}, follow={"ks-vcs7": slot(last_kb="333333")})
        for i in range(5):
            book.write("a", "vcenter_query", "vcenter", f"q{i + 2}", {}, follow={"": slot(last_kb=str(100000 + i))})
        found = book.last_follow("a")
        self.assertEqual(found["ks-vcs7"]["slot"]["last_kb"], "333333")
        self.assertEqual(found[""]["slot"]["last_kb"], "100004")

    def test_a_value_older_than_the_follow_hours_is_not_read_and_is_emptied(self):
        os.environ["BRCM_LEDGER_FOLLOW_HOURS"] = "24"
        book = ledger.get()
        now = time.time()
        book.write("a", "vcenter_query", "vcenter", "old", {}, now=now - 25 * 3600, follow={"": slot(last_kb="111111")})
        book.write("a", "vcenter_query", "vcenter", "new", {}, now=now - 60, follow={"ks-vcs7": slot(last_kb="333333")})
        self.assertEqual(set(book.last_follow("a", now)), {"ks-vcs7"})            # the old one is not read ...
        book._purged = 0.0
        book.purge(now)                                                           # ... and the hourly purge empties it
        self.assertEqual([f is None for f in self.follows()], [True, False])
        self.assertEqual(book.last("a")["request"], "new")                        # the rows themselves stay (30 days)
        self.assertEqual(book.recent("a")[1]["request"], "old")

    def test_the_sentences_in_it_are_masked_like_the_request(self):
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "q", {}, follow={"": slot(
            fleet_request="esx08 root 암호는 Passw0rd! 로 접속한 VM", rest_page={"op_id": "list_vm", "request": "password=Hunter2x 목록"})})
        stored = self.follows()[0][""]
        self.assertNotIn("Passw0rd", stored["fleet_request"])
        self.assertIn("암호는 ****", stored["fleet_request"])
        self.assertNotIn("Hunter2x", stored["rest_page"]["request"])
        self.assertEqual(stored["rest_page"]["op_id"], "list_vm")
        # The cut list a fleet answer set aside (#982 F-4) is the same sentence.
        book.write("a", "vcenter_query", "vcenter", "q", {}, follow={"": slot(
            rest_aside={"op_id": "list_vm", "shown": 15, "request": "password=Hunter2x 목록"})})
        stored = self.follows()[1][""]
        self.assertNotIn("Hunter2x", stored["rest_aside"]["request"])
        self.assertEqual((stored["rest_aside"]["op_id"], stored["rest_aside"]["shown"]), ("list_vm", 15))

    def test_the_last_question_is_masked_and_cut_like_the_request(self):
        # QA of #1021, P2-2: the question a remedy follows up is what the user typed.
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "q", {}, follow={"": slot(
            last_question="VM 목록 보여줘 암호는 VMware1! " + "가" * 3000, question_at=1.0)})
        stored = self.follows()[0][""]
        self.assertNotIn("VMware1", stored["last_question"])
        self.assertIn("암호는 ****", stored["last_question"])
        self.assertLessEqual(len(stored["last_question"]), 2000)
        self.assertEqual(stored["question_at"], 1.0)

    def test_a_failing_file_reads_nothing_and_says_so_once(self):
        book = ledger.get()
        book.write("a", "vcenter_query", "vcenter", "q", {}, follow={"": slot(last_kb="111111")})
        book._db.close()
        with self.assertLogs("brcm_mcp.ledger", "WARNING") as seen:
            self.assertEqual(book.last_follow("a"), {})
            self.assertEqual(book.last_follow("a"), {})                           # paused: the file is left alone
        self.assertEqual(len(seen.output), 1)


class TestWhichSlotsAnAnswerLeaves(unittest.TestCase):
    """handover.follow_pick: only an answer that reached the user is taken into the ledger."""

    def box(self, out=None, calls=None):
        from vcenter_mcp.turn_memory import ContextBox
        box = ContextBox()
        box.out.update(out or {})
        box.calls.extend(calls or [])
        return box

    def test_the_mounted_vcenters_slot_only_when_vcenter_answered(self):
        from brcm_mcp.handover import follow_pick
        box = self.box(out={"": slot(last_kb="111111")})
        self.assertEqual(follow_pick(box, "vcenter"), {"": slot(last_kb="111111")})
        self.assertEqual(follow_pick(box, "nsx"), {})                  # NSX answered: vCenter's write was not the user's
        self.assertEqual(follow_pick(box, None), {})                   # the gateway's own answer
        self.assertEqual(follow_pick(None, "vcenter"), {})

    def test_the_last_question_asked_of_vcenter_is_the_one_kept(self):
        from brcm_mcp.handover import follow_pick
        box = self.box(out={"": slot(last_kb="000000")},
                       calls=[("vcenter_query", {"": slot(last_kb="111111")}), ("nsx_query", {}),
                              ("vcenter_query", {"": slot(last_kb="222222")}), ("vcenter_query", {})])
        self.assertEqual(follow_pick(box, "vcenter")[""]["last_kb"], "222222")
        self.assertEqual(follow_pick(self.box(out={"": slot(last_kb="000000")}, calls=[("nsx_query", {})]),
                                     "vcenter")[""]["last_kb"], "000000")    # no question of the gateway's: the call's own

    def test_a_copys_slot_is_taken_as_it_wrote_it(self):
        from brcm_mcp.handover import follow_pick
        box = self.box(out={"ks-vcs7": slot(last_kb="333333")})
        self.assertEqual(follow_pick(box, "nsx"), {"ks-vcs7": slot(last_kb="333333")})


class TestFollowInTheGateway(FollowCase):
    """The scripted products of TestInTheGateway, with vCenter writing a real TurnMemory: the follow column holds the memory
    of the answer the user got, and a question the gateway asked and threw away leaves nothing."""

    def build(self):
        from fastmcp import Client, FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import CONTEXT_BOX, TurnMemory
        calls = self.calls = []
        self.box_seen = []
        mem = self.mem = TurnMemory(mode="global")
        copy_memory = TurnMemory(mode="global", target="ks-vcs7")
        copy_server = FastMCP("copy")

        @copy_server.tool(name="vcenter_query")
        async def copy_query(request: str, name: str = ""):
            copy_memory.remember_kb("777777")
            return {"ok": True, "headline": "사본의 답"}

        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            calls.append(("vcenter", request))
            self.box_seen.append(CONTEXT_BOX.get() is not None)
            if "vCLS" in request:
                mem.remember_kb("376425")
                return doc("KB 376425 · Resolution")
            if "애매" in request:
                mem.remember_kb("500009")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "목록" in request:
                mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
                return {"ok": True, "headline": "VM 30대 중 15대", "next": ["나머지 보여줘"]}
            return {"ok": True, "headline": "VM 3대"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            calls.append(("nsx", request))
            if "없어졌어" in request:
                return doc("p.2057 · Multi-Rack L2", "★☆☆ 낮음")
            if "애매" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            if "사본" in request:
                async with Client(copy_server) as client:           # a fleet copy, in memory, inside the call
                    await client.call_tool("vcenter_query", {"request": "x"})
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def last_follow(self):
        return ledger.get().last_follow("global")

    def test_the_memory_of_the_answer_the_user_got_is_written(self):
        # NSX's weak page gives way to vCenter's KB: the question the gateway asked vCenter was the user's answer.
        call_tool(self.build(), "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        found = self.last_follow()
        self.assertEqual(set(found), {""})
        self.assertEqual(found[""]["slot"]["last_kb"], "376425")
        self.assertTrue(found[""]["slot"]["last_was_kb"])

    def test_a_question_the_gateway_asked_and_threw_away_leaves_nothing(self):
        # vCenter was asked and its page (★☆☆, no better) dropped: its memory says "I answered last", the user saw NSX's.
        text = call_tool(self.build(), "nsx_query", {"request": "애매한 문서 질문"})
        self.assertIn("p.20", text)
        self.assertEqual([c[0] for c in self.calls], ["nsx", "vcenter"])
        self.assertEqual(self.mem.recall_kb(), "500009")         # the product's own memory is what it was (step 4 reads the ledger)
        self.assertEqual(self.last_follow(), {})
        self.assertEqual(self.follows(), [None])

    def test_the_gateways_own_question_writes_to_a_box_of_its_own(self):
        # Not into the call's box: what the gateway asked and dropped must not look like the call's own writes.
        from unittest import mock
        from brcm_mcp import handover
        seen = []

        def spy(turn, box, answered_by):
            seen.append(box)
            return handover.follow_commit.__wrapped__(turn, box, answered_by)
        real = handover.follow_commit
        spy.__wrapped__ = real
        with mock.patch.object(handover, "follow_commit", spy):
            call_tool(self.build(), "nsx_query", {"request": "애매한 문서 질문"})
        box = seen[0]
        self.assertEqual(box.out, {})
        self.assertEqual([tool for tool, _ in box.calls], ["vcenter_query"])
        self.assertEqual(box.calls[0][1][""]["last_kb"], "500009")

    def test_a_question_of_the_gateways_goes_around_the_box_when_none_is_set(self):
        from brcm_mcp.handover import follow_call
        from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox, TurnMemory
        mem = TurnMemory(mode="global")
        with follow_call("vcenter_query"):                       # no outer box (the follow column off): nothing happens
            mem.remember_kb("111111")
        outer = ContextBox({"": slot(last_kb="seed")})
        token = CONTEXT_BOX.set(outer)
        try:
            with follow_call("vcenter_query"):
                mem.remember_kb("222222")
            self.assertIs(CONTEXT_BOX.get(), outer)              # restored
        finally:
            CONTEXT_BOX.reset(token)
        self.assertEqual(outer.out, {})
        self.assertEqual(outer.calls[0][1][""]["last_kb"], "222222")
        self.assertEqual(outer.seed[""]["last_kb"], "seed")

    def test_the_products_own_answer_is_written_and_the_page_it_cut(self):
        call_tool(self.build(), "vcenter_query", {"request": "VM 목록 보여줘"})
        self.assertEqual(self.last_follow()[""]["slot"]["rest_page"], {"op_id": "list_vm", "shown": 15})

    def test_a_fleet_copys_memory_is_written_under_its_target(self):
        call_tool(self.build(), "nsx_query", {"request": "사본 세그먼트 보여줘"})
        found = self.last_follow()
        self.assertEqual(set(found), {"ks-vcs7"})                # an in-memory client inside the call reached the box
        self.assertEqual(found["ks-vcs7"]["slot"]["last_kb"], "777777")

    def test_a_row_that_changed_nothing_carries_no_follow_and_a_restart_keeps_it_so(self):
        call_tool(self.build(), "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(self.build(), "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})     # a restarted gateway, the same answer
        self.assertEqual([f is None for f in self.follows()], [False, True])
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(gw, "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})             # the same process, the same answer
        self.assertEqual([f is None for f in self.follows()], [False, True, True, True])

    def test_off_sets_no_box_and_writes_nothing_and_the_answers_are_the_same(self):
        asked = ("vCLS VM 이 없어졌어 왜 그래?", "애매한 문서 질문", "VM 목록 보여줘", "VM 나머지 보여줘")
        os.environ["BRCM_LEDGER_FOLLOW"] = "off"
        gw = self.build()
        off = [call_tool(gw, "nsx_query" if "문서" in q or "VCLS" in q.upper() else "vcenter_query", {"request": q}) for q in asked]
        self.assertEqual(self.box_seen, [False] * len(self.box_seen))
        self.assertEqual(self.follows(), [None] * len(asked))
        self.assertEqual(self.last_follow(), {})
        ledger.reset()
        os.environ["BRCM_LEDGER_FOLLOW"] = "on"
        os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", "second.db")
        gw = self.build()
        on = [call_tool(gw, "nsx_query" if "문서" in q or "VCLS" in q.upper() else "vcenter_query", {"request": q}) for q in asked]
        self.assertEqual(on, off)                                  # the same words, byte for byte
        self.assertTrue(any(self.box_seen))

    def test_the_ledger_off_means_follow_works_in_this_process_and_says_so(self):
        # Admin QA of #983: the first aim is a matter of one process, so the box is set and Turn.follow kept; only the
        # recovery after a restart needs the ledger.
        from brcm_mcp import handover
        os.environ.pop("BRCM_LEDGER")
        ledger.reset()
        handover._follow_noted = False
        with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
            call_tool(self.build(), "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        self.assertIn("this process only", "\n".join(seen.output))
        self.assertEqual(self.box_seen, [True])
        self.assertFalse(os.path.exists(self.path))


class TestTheShadowInTheGateway(FollowCase):
    """BRCM_LEDGER_FOLLOW=shadow (W-779 step 3): the product compares what it remembers with the follow column on every read
    and the gateway logs the difference. The answers are the same as with the switch off."""

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        handover.shadow_reset()

    def build(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        mem = self.mem = TurnMemory(mode="global")
        self.reads = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            seen = (mem.recall_kb(), mem.recall_rest_page(), mem.recall_last_list())      # every question reads first
            self.reads.append(seen)
            if "애매" in request and "목록" in request:
                mem.remember_rest_page({"op_id": "list_dropped", "shown": 5})        # a list page, in an answer that is dropped
                mem.remember_last_list("list_dropped")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "vCLS" in request:
                mem.remember_kb("376425")
                return doc("KB 376425 · Resolution")
            if "애매" in request:
                mem.remember_kb("500009")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "목록" in request:
                mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
                return {"ok": True, "headline": "VM 30대 중 15대", "next": ["나머지 보여줘"]}
            return {"ok": True, "headline": f"VM 3대 {seen}"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            if "애매" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def shadow_lines(self, seen):
        return [line for line in seen.output if "ledger shadow" in line]

    def test_the_modes(self):
        for value, mode, shadow in (("", "read", True), ("off", "off", False), ("on", "record", False),
                                    ("record", "record", False), ("shadow", "shadow", True), (" SHADOW ", "shadow", True),
                                    ("read", "read", True)):
            with self.subTest(value):
                os.environ["BRCM_LEDGER_FOLLOW"] = value
                self.assertEqual((ledger.follow_mode(), ledger.follow_shadow()), (mode, shadow))
                self.assertEqual(ledger.follow_enabled(), mode != "off")

    def test_a_value_that_reads_nothing_is_warned_once(self):
        # #1033 QA P2-1: since step 5 "on", "record" and "shadow" leave an unseen answer uncovered; the log says so once.
        ledger._mode_warned.clear()
        for value, warned in (("read", False), ("off", False), ("", False), ("on", True), ("shadow", True)):
            os.environ["BRCM_LEDGER_FOLLOW"] = value
            with self.assertLogs("brcm_mcp.ledger", "WARNING") as seen:
                ledger.follow_mode()
                ledger.follow_mode()
                ledger.log.warning("end")
            self.assertEqual(sum("BRCM_LEDGER_FOLLOW=" in line for line in seen.output), 1 if warned else 0, value)
        del os.environ["BRCM_LEDGER_FOLLOW"]
        ledger._mode_warned.clear()

    def test_the_answers_are_the_same_off_on_and_shadow(self):
        asked = (("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 3대"), ("nsx_query", "애매한 문서 질문"),
                 ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "on", "shadow"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["on"], answers["off"])
        self.assertEqual(answers["shadow"], answers["off"])

    def test_a_ledger_that_follows_the_product_says_nothing(self):
        gw = self.build()
        with self.assertNoLogs("brcm_mcp.handover", "INFO"):
            call_tool(gw, "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
            call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
            call_tool(gw, "vcenter_query", {"request": "VM 3대"})

    def test_a_restart_shows_as_a_product_that_has_nothing(self):
        call_tool(self.build(), "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        gw = self.build()                                   # the gateway starts again: the ledger keeps the row, the product lost it
        with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
            call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        lines = self.shadow_lines(seen)
        self.assertEqual(len(lines), 1)
        self.assertIn("doc.recall_kb: the product has nothing", lines[0])
        self.assertIn("ledger 376425", lines[0])

    def test_an_answer_the_gateway_dropped_shows_as_a_ledger_that_has_nothing(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})       # vCenter was asked, its page dropped: the ledger has no row
        self.assertEqual(ledger.get().last_follow("global"), {})
        with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
            call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        lines = self.shadow_lines(seen)
        self.assertEqual(len(lines), 1)
        self.assertIn("doc.recall_kb: the ledger has nothing", lines[0])
        self.assertIn("product 500009", lines[0])

    def test_a_question_of_the_gateways_is_a_read_of_the_products_memory_too(self):
        from brcm_mcp import handover
        seen = []
        real = handover.follow_shadow_report
        with mock.patch.object(handover, "follow_shadow_report", lambda box, *turn: (seen.append(list(box.compared)), real(box, *turn))):
            call_tool(self.build(), "nsx_query", {"request": "애매한 문서 질문"})    # NSX answers, vCenter is asked and dropped
        self.assertEqual([c[2] for c in seen[0]][:3], ["recall_kb", "recall_rest_page", "recall_last_list"])
        self.assertTrue(all(c[3] for c in seen[0]))                                  # nothing was held before: they agree

    def test_the_other_modes_compare_nothing(self):
        for mode in ("on", "off"):
            with self.subTest(mode):
                ledger.reset()
                os.environ["BRCM_LEDGER_FOLLOW"] = mode
                os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
                gw = self.build()
                with self.assertNoLogs("brcm_mcp.handover", "INFO"):
                    call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
                    call_tool(gw, "vcenter_query", {"request": "VM 3대"})

    def test_a_summary_every_so_many_comparisons_and_a_cap_on_the_lines(self):
        from brcm_mcp import handover
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        with mock.patch.object(handover, "SHADOW_SUMMARY_EVERY", 6), mock.patch.object(handover, "SHADOW_LINES_PER_MINUTE", 2):
            with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
                for _ in range(4):
                    call_tool(gw, "vcenter_query", {"request": "VM 3대"})          # one difference in three reads, each time
        self.assertEqual(len(self.shadow_lines(seen)) - len([l for l in seen.output if "comparisons" in l]), 2)
        summary = [l for l in seen.output if "comparisons" in l]
        self.assertTrue(summary)
        self.assertIn("differ", summary[-1])
        self.assertIn("doc ", summary[-1])
        self.assertIn("lines held back", summary[-1])

    def test_the_log_masks_what_it_shows_and_cuts_it(self):
        from brcm_mcp import handover
        box = type("Box", (), {})()
        box.shadow = True
        box.compared = [("", "fleet", "recall_fleet_request", False, "비밀번호: hunter2xx 로 접속해서 " + "x" * 80, "", None, 3.0)]
        with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
            handover.follow_shadow_report(box)
        text = "\n".join(seen.output)
        self.assertNotIn("hunter2xx", text)
        self.assertNotIn("x" * 60, text)
        self.assertIn("the ledger has nothing", text)

    def test_the_same_difference_met_again_in_a_conversation_is_marked(self):
        # QA r2 of #1082, P3: NSX looks at the document it holds on every question that reaches its document path, so one
        # stale document was a line per question. The line stays and the count stays; what is told apart is the finding met
        # again -- the same group with the same two values as this conversation's last line of that group.
        from brcm_mcp import handover
        handover.shadow_reset()
        turn, other = handover.Turn(), handover.Turn()
        doc = {"kb_article": "a", "kb_page": {}, "last_was_kb": False}
        newer = dict(doc, kb_article="b")

        def report(who, mine, theirs, group="nsx.doc"):
            box = type("Box", (), {})()
            box.shadow = True
            box.compared = [("nsx:", group, "kb_article", mine == theirs, mine, theirs, None, None)]
            with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
                handover.log.info("-")                              # assertLogs needs one line
                handover.follow_shadow_report(box, who) if who is not None else handover.follow_shadow_report(box)
            return [line for line in seen.output if "ledger shadow" in line]

        steps = [("the first", turn, doc, None, False),
                 ("met again", turn, dict(doc), None, True),
                 ("another conversation's first", other, doc, None, False),
                 ("another group with the same values", turn, doc, None, False, "nsx.rest"),
                 ("another difference", turn, newer, None, False),
                 ("and that one again", turn, newer, None, True),
                 ("back to the first: not the last line's", turn, doc, None, False),
                 ("equal in between", turn, doc, doc, None),
                 ("after an equal one it starts over", turn, doc, None, False),
                 ("no conversation given", None, doc, None, False),
                 ("no conversation given, twice", None, doc, None, False)]
        for name, who, mine, theirs, again, *group in steps:
            with self.subTest(name):
                lines = report(who, mine, theirs, *group)
                if again is None:
                    self.assertEqual(lines, [])
                else:
                    self.assertEqual(len(lines), 1)
                    self.assertEqual(", again (target" in lines[0], again, lines[0])
                    self.assertIn("the ledger has nothing", lines[0])
        self.assertEqual(handover._shadow_state["again"], 2)
        self.assertEqual(handover._shadow_stats["nsx.doc"], [10, 9])    # every comparison counted, again or not
        with mock.patch.object(handover, "SHADOW_SUMMARY_EVERY", 1):
            summary = report(turn, doc, None)
        self.assertIn("11 differ", summary[-1])
        self.assertIn("3 of them again; 0 lines held back", summary[-1])
        handover.shadow_reset()
        self.assertEqual(handover._shadow_state["again"], 0)

    def test_a_report_that_cannot_be_made_does_not_raise(self):
        from brcm_mcp import handover
        box = type("Box", (), {})()
        box.shadow = True
        box.compared = [("", "doc")]                            # not a comparison
        handover.follow_shadow_report(box)
        handover.follow_shadow_report(None)
        box.shadow = False
        handover.follow_shadow_report(box)


class TestReadingTheDocumentGroup(FollowCase):
    """BRCM_LEDGER_FOLLOW=read with BRCM_LEDGER_FOLLOW_GROUPS=doc (W-779 step 4, group doc): the product reads the document
    group from the ledger. An answer the user never got leaves nothing for the next question."""

    build = TestTheShadowInTheGateway.build

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc"
        handover.shadow_reset()
        ledger._groups_warned.clear()

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_the_groups_named(self):
        # Unset (or empty) with read is every group built -- vCenter's since W-779 step 5, NSX's since the admin's
        # pages went (#1083, decisions 2 and 3); "none" is the shadow alone. A list of vCenter's leaves NSX's as they are.
        every = set(ledger.READ_GROUPS_BUILT + ledger.READ_GROUPS_NAMED)
        nsx = set(ledger.READ_GROUPS_NAMED)
        cases = (("read", "doc", {"doc"} | nsx), ("read", " DOC ; ", {"doc"} | nsx), ("read", "", every),
                 ("", "", every), ("read", "none", set()), ("read", " None ", set()), ("read", "doc,nsx.none", {"doc"}),
                 ("shadow", "doc", set()), ("shadow", "", set()), ("on", "doc", set()), ("off", "doc", set()), ("off", "", set()))
        for mode, value, want in cases:
            with self.subTest(mode, value=value):
                os.environ["BRCM_LEDGER_FOLLOW"], os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = mode, value
                self.assertEqual(set(ledger.follow_groups()), want)

    def test_a_group_not_built_is_ignored_with_one_warning(self):
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,bogus"
        with self.assertLogs("brcm_mcp.ledger", "WARNING") as seen:
            self.assertEqual(set(ledger.follow_groups()), {"doc"} | set(ledger.READ_GROUPS_NAMED))
            ledger.follow_groups()
        self.assertEqual(len(seen.output), 1)
        self.assertIn("'bogus'", seen.output[0])

    def test_the_names_built_are_groups_of_the_product(self):
        from vcenter_mcp.turn_memory import SHADOW_GROUPS
        self.assertTrue(set(ledger.READ_GROUPS_BUILT) <= set(SHADOW_GROUPS))

    def test_a_restarted_product_reads_the_document_the_user_was_shown(self):
        call_tool(self.build(), "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        gw = self.build()                                    # the product lost its memory, the ledger kept the row
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[0][0], "376425")

    def test_an_answer_the_gateway_dropped_leaves_no_document(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})       # vCenter was asked and its page dropped
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "")              # "더 자세히" would have opened the page the user never saw

    def test_the_same_with_the_shadow_alone_is_the_old_behaviour(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "500009")        # what it read before step 4

    def test_a_document_the_user_was_shown_is_read_on_the_next_question(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "376425")

    def test_the_answers_are_the_same_off_and_read(self):
        # Every answer carries what the product read, so a read that differs shows. Nothing is dropped in these questions:
        # a dropped answer is the one thing read changes (test_what_the_product_reads_after_a_dropped_answer_differs).
        asked = (("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 3대"), ("vcenter_query", "VM 목록 보여줘"),
                 ("vcenter_query", "VM 3대"), ("vcenter_query", "애매한 문서 질문"), ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])

    def test_what_is_read_is_not_compared(self):
        # The same two questions as the shadow's "the ledger has nothing" case: read, there is nothing to differ.
        gw = self.build()
        with self.assertNoLogs("brcm_mcp.handover", "INFO"):
            call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
            call_tool(gw, "vcenter_query", {"request": "VM 3대"})

    def test_after_a_question_of_the_gateways_own_the_product_reads_the_ledger_again(self):
        from brcm_mcp.handover import follow_call
        from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox, TurnMemory
        mem = TurnMemory(mode="global")
        outer = ContextBox({"": {"ts": time.time(), "slot": slot(last_kb="376425", last_was_kb=True)}}, read=("doc",))
        token = CONTEXT_BOX.set(outer)
        try:
            self.assertEqual(mem.recall_kb(), "376425")
            with follow_call("vcenter_query"):
                mem.remember_kb("500009")                       # the question the gateway asked, its answer dropped
            self.assertEqual(outer.epoch, 1)
            self.assertEqual(mem.recall_kb(), "376425")          # not the page the user never saw
        finally:
            CONTEXT_BOX.reset(token)

    def test_a_question_of_the_gateways_own_reads_what_the_call_wrote_so_far(self):
        from brcm_mcp.handover import follow_call
        from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox, TurnMemory
        mem = TurnMemory(mode="global")
        outer = ContextBox({"": {"ts": time.time(), "slot": slot(last_kb="111111")}}, read=("doc",))
        token = CONTEXT_BOX.set(outer)
        try:
            mem.remember_kb("222222")
            with follow_call("vcenter_query"):
                self.assertEqual(mem.recall_kb(), "222222")
        finally:
            CONTEXT_BOX.reset(token)


class TestReadingTheRestGroup(FollowCase):
    """Group rest (W-779 step 4): the cut list "나머지 보여줘" continues -- rest_page, last_list, no_more_hint -- is the one the
    user was shown."""

    build = TestTheShadowInTheGateway.build

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "rest"
        handover.shadow_reset()

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_rest_is_built(self):
        self.assertIn("rest", ledger.READ_GROUPS_BUILT)
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc, rest"
        self.assertEqual(set(ledger.follow_groups()) - set(ledger.READ_GROUPS_NAMED), {"doc", "rest"})

    def test_a_restarted_product_continues_the_list_the_user_was_shown(self):
        call_tool(self.build(), "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})        # the product started again, the ledger kept the row
        self.assertEqual(self.reads[0][1], {"op_id": "list_vm", "shown": 15})

    def test_a_list_page_in_an_answer_the_gateway_dropped_is_not_continued(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})          # the page the user saw
        call_tool(gw, "nsx_query", {"request": "애매한 목록 질문"})            # NSX answered; vCenter's page (list_dropped) was dropped
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1], {"op_id": "list_vm", "shown": 15})
        self.assertEqual(self.reads[-1][2], "")                              # last_list: the ledger's, not "list_dropped"

    def test_the_same_with_the_shadow_alone_is_the_old_behaviour(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 목록 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1], {"op_id": "list_dropped", "shown": 5})

    def test_the_document_group_stays_the_products_own_when_only_rest_is_read(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})            # a dropped page of vCenter's: last_kb 500009
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "500009")                        # doc is not read from the ledger here

    def test_both_groups_read_together(self):
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        call_tool(gw, "nsx_query", {"request": "애매한 목록 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1], ("", {"op_id": "list_vm", "shown": 15}, ""))

    def test_the_answers_are_the_same_off_and_read_rest(self):
        asked = (("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "VM 3대"), ("vcenter_query", "VM 목록 보여줘"),
                 ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])


class TestReadingTheFleetGroup(FollowCase):
    """Group fleet (W-779 step 4): the whole-environment table "나머지" and "정렬해서 20개만" continue -- last_fleet, fleet_shown,
    fleet_request, fleet_args -- is the one the user was shown."""

    ARGS = {"sort": "", "select": "", "top": 0, "also": "", "skip": []}

    def build(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        mem = self.mem = TurnMemory(mode="global")
        self.reads = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        def table(key, shown, request):
            mem.remember_fleet(key)
            mem.remember_fleet_request(request, self.ARGS)
            mem.remember_fleet(key, shown=shown)

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            seen = (mem.recall_kb(), mem.recall_fleet(), mem.recall_fleet_shown(), mem.recall_fleet_request())
            self.reads.append(seen)
            if "애매" in request and "표" in request:
                table("vm_dropped", 5, "버린 표")                         # a table page, in an answer that is dropped
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "애매" in request and "목록" in request:
                mem.remember_rest_page({"op_id": "list_dropped", "shown": 5})   # resets fleet_shown in the product's own slot
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "애매" in request:
                mem.remember_kb("500009")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "전체" in request:
                table("vm_all", 15, request)
                return {"ok": True, "headline": "VM 188대 중 15대", "next": ["나머지 보여줘"]}
            return {"ok": True, "headline": f"VM 3대 {seen}"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            if "애매" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "fleet"
        handover.shadow_reset()
        handover._follow_noted = True

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_fleet_is_built(self):
        self.assertIn("fleet", ledger.READ_GROUPS_BUILT)
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc, rest, fleet"
        self.assertEqual(set(ledger.follow_groups()) - set(ledger.READ_GROUPS_NAMED), {"doc", "rest", "fleet"})

    def test_a_restarted_product_continues_the_table_the_user_was_shown(self):
        call_tool(self.build(), "vcenter_query", {"request": "전체 VM 보여줘"})
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})        # the product started again, the ledger kept the row
        self.assertEqual(self.reads[0][1:], ("vm_all", 15, "전체 VM 보여줘"))

    def test_a_table_page_in_an_answer_the_gateway_dropped_is_not_continued(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "전체 VM 보여줘"})          # the table the user saw
        call_tool(gw, "nsx_query", {"request": "애매한 표 질문"})              # NSX answered; vCenter's table (vm_dropped) was dropped
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1:], ("vm_all", 15, "전체 VM 보여줘"))

    def test_a_list_page_in_a_dropped_answer_does_not_reset_the_table_page(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "전체 VM 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 목록 질문"})            # the dropped list page sets fleet_shown to 0 in vCenter's slot
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][2], 15)

    def test_the_same_with_the_shadow_alone_is_the_old_behaviour(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "전체 VM 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 표 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1:], ("vm_dropped", 5, "버린 표"))

    def test_the_document_group_stays_the_products_own_when_only_fleet_is_read(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})            # a dropped page of vCenter's: last_kb 500009
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "500009")

    def test_the_three_groups_read_together(self):
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest,fleet"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "전체 VM 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        call_tool(gw, "nsx_query", {"request": "애매한 표 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1], ("", "vm_all", 15, "전체 VM 보여줘"))

    def test_the_answers_are_the_same_off_and_read_fleet(self):
        asked = (("vcenter_query", "전체 VM 보여줘"), ("vcenter_query", "VM 3대"), ("vcenter_query", "전체 VM 보여줘"),
                 ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])


class TestReadingTheObjectGroup(FollowCase):
    """Group object (W-779 step 4): the VM "이 VM 사양" and "그 VM" point at -- name, collection, identifier -- is the one the
    user was shown."""

    VM = "/api/vcenter/vm"

    def build(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        mem = self.mem = TurnMemory(mode="global")
        self.reads = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            last = mem.recall()
            seen = (mem.recall_kb(), last.name if last is not None else None)
            self.reads.append(seen)
            if "애매" in request and "VM" in request:
                mem.remember("vm-dropped", self.VM, "vm-9")                # an object, in an answer that is dropped
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "애매" in request:
                mem.remember_kb("500009")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "상태" in request:
                mem.remember("bvx-testvm01", self.VM, "vm-1")
                return {"ok": True, "headline": "bvx-testvm01: 켜짐"}
            return {"ok": True, "headline": f"VM 3대 {seen}"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            if "애매" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "object"
        handover.shadow_reset()
        handover._follow_noted = True

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_object_is_built(self):
        self.assertIn("object", ledger.READ_GROUPS_BUILT)
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc, rest, fleet, object"
        self.assertEqual(set(ledger.follow_groups()) - set(ledger.READ_GROUPS_NAMED), {"doc", "rest", "fleet", "object"})

    def test_a_restarted_product_points_at_the_vm_the_user_was_shown(self):
        call_tool(self.build(), "vcenter_query", {"request": "bvx-testvm01 상태"})
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})        # the product started again, the ledger kept the row
        self.assertEqual(self.reads[0][1], "bvx-testvm01")

    def test_a_vm_in_an_answer_the_gateway_dropped_is_not_pointed_at(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "bvx-testvm01 상태"})       # the VM the user saw
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})              # NSX answered; vCenter's vm-dropped was dropped
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1], "bvx-testvm01")

    def test_the_same_with_the_shadow_alone_is_the_old_behaviour(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "bvx-testvm01 상태"})
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1], "vm-dropped")

    def test_the_document_group_stays_the_products_own_when_only_object_is_read(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})            # a dropped page of vCenter's: last_kb 500009
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "500009")

    def test_the_groups_read_together(self):
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest,fleet,object"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "bvx-testvm01 상태"})
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1], ("", "bvx-testvm01"))

    def test_the_answers_are_the_same_off_and_read_object(self):
        asked = (("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "VM 3대"), ("vcenter_query", "bvx-testvm01 상태"),
                 ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])

    # The time shapes of the group (QA of #1012, P3-3; the ones #1001 gave the document and rest groups): a day passing,
    # another product answering in between, the ledger on or off, the hours of the row.
    def run_flow(self, asked, jump_after, mode, ledger_on, hours, jump=30 * 3600, restart=False):
        """The questions asked in one gateway process, the clock jumping `jump` seconds (30 hours) after question
        `jump_after` -- with `restart` the product starts again there, as after a deploy; what the product read (last kb,
        the VM it points at) for each one."""
        from unittest import mock
        os.environ["BRCM_LEDGER_FOLLOW"] = mode
        if hours:
            os.environ["BRCM_LEDGER_FOLLOW_HOURS"] = hours
        else:
            os.environ.pop("BRCM_LEDGER_FOLLOW_HOURS", None)            # the default 24 hours, not the last flow's
        if ledger_on:
            os.environ["BRCM_LEDGER"] = "on"
            self.runs = getattr(self, "runs", 0) + 1                  # a file of its own for every flow
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}-{hours}-{self.runs}.db")
        else:
            os.environ.pop("BRCM_LEDGER", None)
        ledger.reset()
        real, offset = time.time, [0.0]
        before = []
        with mock.patch("time.time", lambda: real() + offset[0]):
            gw = self.build()
            for n, (tool, question) in enumerate(asked):
                call_tool(gw, tool, {"request": question})
                if n == jump_after:
                    offset[0] += jump
                    if restart:
                        before, gw = before + self.reads, self.build()
        return before + list(self.reads)

    def same_as_without_the_ledger_memory(self, asked, jump_after, **flow):
        for ledger_on in (False, True):
            for hours in ("", "100"):                       # the row is older than the hours, and still within them
                with self.subTest(ledger=ledger_on, hours=hours):
                    off = self.run_flow(asked, jump_after, "off", ledger_on, hours, **flow)
                    read = self.run_flow(asked, jump_after, "read", ledger_on, hours, **flow)
                    self.assertEqual(read, off)
        return off

    def test_a_restarted_product_does_not_point_at_a_vm_older_than_its_own_time(self):
        # "bvx-testvm01 상태" -> the product starts again 30 hours later (the row is older than the 24 hours, or still within
        # 100) -> "VM 3대": no VM, as in a process that never read the ledger -- the product's own 600 seconds count for a
        # slot made from the row too. Within them the restarted product points at the VM the row has (the ledger on).
        asked = [("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "VM 3대")]
        for ledger_on in (False, True):
            for hours in ("", "100"):
                with self.subTest(ledger=ledger_on, hours=hours):
                    old = self.run_flow(asked, 0, "read", ledger_on, hours, restart=True)
                    self.assertEqual(old[1][1], None)
                    self.assertEqual(old, self.run_flow(asked, 0, "off", ledger_on, hours, restart=True))
            with self.subTest("within its time", ledger=ledger_on):
                soon = self.run_flow(asked, 0, "read", ledger_on, "", jump=60, restart=True)
                self.assertEqual(soon[1][1], "bvx-testvm01" if ledger_on else None)

    def test_a_vm_the_product_dropped_does_not_come_back_after_a_day(self):
        # "bvx-testvm01 상태" -> 30 hours -> "VM 3대": the product let the slot go; the ledger row (24 hours, or 100) does not
        # bring the VM back, as in a process that never read the ledger.
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "VM 3대")], 0)
        self.assertEqual(reads[1][1], None)

    def test_the_vm_the_product_still_holds_is_pointed_at_in_both(self):
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "VM 3대")], 99)
        self.assertEqual(reads[1][1], "bvx-testvm01")

    def test_a_vm_the_product_dropped_does_not_come_back_after_nsx_answers(self):
        # "bvx-testvm01 상태" -> 30 hours -> a question that drops the slot -> NSX answers -> "VM 3대": no VM, as in off. The
        # slot holds no document here, so what keeps the VM away is the product's own 600 seconds (an object read goes
        # through them first), not the row's old time -- that one is pinned by the next test.
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "VM 3대"), ("nsx_query", "세그먼트 목록"),
             ("vcenter_query", "VM 3대")], 0)
        self.assertEqual(reads[-1][1], None)

    def test_a_vm_in_a_slot_with_a_page_is_not_made_younger_by_nsx_answering(self):
        # A VM and then a document (the slot holds both) -> 30 hours -> a question that drops the slot -> NSX answers and
        # empties the document group of the row, which keeps the row's old time (`follow_commit`'s keep_ts) -> "VM 3대": no
        # VM, as in off. Without the old time the row of the NSX answer is new, the slot made from it is young, and the VM
        # comes back (the mutant `keep_ts[""] = 0` fails here).
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "애매한 문서 질문"), ("vcenter_query", "VM 3대"),
             ("nsx_query", "세그먼트 목록"), ("vcenter_query", "VM 3대")], 1)
        self.assertEqual(reads[-1][1], None)

    def test_a_vm_the_product_answered_with_after_a_drop_is_pointed_at(self):
        # "bvx-testvm01 상태" -> 30 hours -> "bvx-testvm01 상태" (the slot is dropped, then made again by this answer) ->
        # "VM 3대": the VM of the new answer, as in off.
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "bvx-testvm01 상태"), ("vcenter_query", "VM 3대")], 0)
        self.assertEqual(reads[2][1], "bvx-testvm01")


class TestReadingTheQuestionGroup(FollowCase):
    """Group question (W-779 step 5): the last question "해결 방법 알려줘" follows up -- and the two replies that answer may
    carry -- is the one the user was shown, not the one of an answer the gateway asked for and dropped."""

    def build(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        mem = self.mem = TurnMemory(mode="global")
        self.reads = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            asked = mem.recall_question()
            self.reads.append((mem.reads_question(), asked[0], asked[2]))
            if "애매" in request:
                mem.remember_question("애매한 질문", time.time(), "버린 답의 해결 방법 문장", "")   # an answer that is dropped
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "목록" in request:
                mem.remember_question(request, time.time(), "표라서 해결 방법이 없습니다", "")
                return {"ok": True, "headline": "VM 3대"}
            if "실패" in request:
                mem.remember_question("", 0.0)                        # a failed answer is the last one (QA on #72, N3)
                return {"ok": False, "error": "not_found", "headline": "그런 이름이 없습니다"}
            return {"ok": True, "headline": "확인"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            if "애매" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "question"
        handover.shadow_reset()
        handover._follow_noted = True

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_question_is_built(self):
        self.assertIn("question", ledger.READ_GROUPS_BUILT)
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc, rest, fleet, object, notes, question"
        self.assertEqual(set(ledger.follow_groups()) - set(ledger.READ_GROUPS_NAMED), {"doc", "rest", "fleet", "object", "notes", "question"})

    def test_a_restarted_product_follows_the_question_the_user_was_shown(self):
        call_tool(self.build(), "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(self.build(), "vcenter_query", {"request": "확인"})           # the product started again, the ledger kept the row
        self.assertEqual(self.reads[0], (True, "VM 목록 보여줘", "표라서 해결 방법이 없습니다"))

    def test_a_question_in_an_answer_the_gateway_dropped_is_not_followed(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})          # the question the user saw
        call_tool(gw, "nsx_query", {"request": "애매한 질문"})                 # NSX answered; vCenter's own was dropped
        call_tool(gw, "vcenter_query", {"request": "확인"})
        # Neither the dropped question nor the one before it (QA of #1021, P2-1): the last answer the user was shown is
        # NSX's, vCenter's memory took a question the user never saw, so "해결 방법" has nothing to follow up.
        self.assertEqual(self.reads[-1], (True, "", ""))

    def test_another_products_answer_that_asked_vcenter_nothing_leaves_the_question(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "nsx_query", {"request": "세그먼트 목록"})               # vCenter was not asked: its memory did not move
        call_tool(gw, "vcenter_query", {"request": "확인"})
        self.assertEqual(self.reads[-1], (True, "VM 목록 보여줘", "표라서 해결 방법이 없습니다"))

    def test_a_failed_answer_of_vcenter_ends_the_question(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "vcenter_query", {"request": "없는 대상 실패"})           # the product forgets the question, the user gets the error
        call_tool(gw, "vcenter_query", {"request": "확인"})
        self.assertEqual(self.reads[-1], (True, "", ""))

    def test_the_same_with_the_shadow_alone_is_the_old_behaviour(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 질문"})
        call_tool(gw, "vcenter_query", {"request": "확인"})
        self.assertEqual(self.reads[-1], (False, "애매한 질문", "버린 답의 해결 방법 문장"))

    def test_a_question_the_user_never_saw_leaves_no_question(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 질문"})                 # the first thing asked is dropped
        call_tool(gw, "vcenter_query", {"request": "확인"})
        self.assertEqual(self.reads[-1], (True, "", ""))

    def test_the_answers_are_the_same_off_and_read_question(self):
        asked = (("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "확인"), ("nsx_query", "세그먼트 목록"),
                 ("vcenter_query", "확인"))
        answers = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])


class TestReadingTheNotesGroup(FollowCase):
    """Group notes (W-779 step 4): the notes already sent and the count of what was sent -- characters and turns -- are
    what reached the user; an answer the gateway dropped neither says a note nor adds to the count."""

    VM = "/api/vcenter/vm"

    def build(self):
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        mem = self.mem = TurnMemory(mode="global")
        self.reads = []
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            turns = mem.turns_so_far()
            said = mem.said_before("refine_hint") if "안내확인" in request else None
            seen = (turns, said, mem.recall_kb())
            self.reads.append(seen)
            if "애매" in request and "VM" in request:
                mem.account(100)                                           # counted, and a note said, in a dropped answer
                mem.said_before("refine_hint")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            if "애매" in request:
                mem.remember_kb("500009")
                return doc("p.10 · 애매한 쪽", "★☆☆ 낮음")
            mem.account(100)
            return {"ok": True, "headline": f"VM 3대 {seen}"}

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            if "애매" in request:
                return doc("p.20 · NSX 쪽", "★☆☆ 낮음")
            return {"ok": True, "headline": "세그먼트 12개"}

        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "notes"
        handover.shadow_reset()
        handover._follow_noted = True

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_notes_is_built(self):
        self.assertIn("notes", ledger.READ_GROUPS_BUILT)
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc, rest, fleet, object, notes"
        self.assertEqual(set(ledger.follow_groups()) - set(ledger.READ_GROUPS_NAMED), {"doc", "rest", "fleet", "object", "notes"})

    def test_a_restarted_product_goes_on_counting_from_what_the_user_was_sent(self):
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})        # the product started again, the ledger kept the row
        self.assertEqual([r[0] for r in self.reads], [1])                       # the second build's own read is the last one
        self.assertEqual(self.reads[-1][0], 1)

    def test_a_dropped_answer_does_not_add_to_the_count(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})                   # the user was sent one
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})              # vCenter counted one more; it was dropped
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], 1)

    def test_a_note_said_in_a_dropped_answer_is_still_to_be_said(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대 안내확인"})
        self.assertEqual(self.reads[-1][1], False)

    def test_a_note_said_in_an_answer_the_user_got_is_not_said_again(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 3대 안내확인"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대 안내확인"})
        self.assertEqual([r[1] for r in self.reads], [False, True])

    def test_the_same_with_the_shadow_alone_is_the_old_behaviour(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대 안내확인"})
        self.assertEqual(self.reads[-1][:2], (2, True))

    def test_the_document_group_stays_the_products_own_when_only_notes_is_read(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})            # a dropped page of vCenter's: last_kb 500009
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][2], "500009")

    def test_the_groups_read_together(self):
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest,fleet,object,notes"
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        call_tool(gw, "nsx_query", {"request": "애매한 VM 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대 안내확인"})
        self.assertEqual(self.reads[-1], (1, False, ""))

    def test_the_answers_are_the_same_off_and_read_notes(self):
        asked = (("vcenter_query", "VM 3대"), ("vcenter_query", "VM 3대 안내확인"), ("vcenter_query", "VM 3대 안내확인"),
                 ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])


class TestAdminQaOf983(FollowCase):
    """The admin QA of #983 (12-09): P2-1 a locked old file, P2-2 the copies' memory of an answer the gateway asked for, and
    the P3 that were cheap."""

    def old_file(self, wal=True):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        old = sqlite3.connect(self.path, isolation_level=None)
        if wal:
            old.execute("PRAGMA journal_mode=WAL")
        old.executescript("""CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation TEXT NOT NULL,
            ts REAL NOT NULL, tool TEXT NOT NULL, product TEXT, request TEXT NOT NULL, ref TEXT, chips TEXT);
            CREATE INDEX turns_by_conversation ON turns (conversation, id);
            CREATE INDEX turns_by_time ON turns (ts);
            INSERT INTO turns (conversation, ts, tool, product, request, ref, chips)
            VALUES ('a', %f, 'vcenter_query', 'vcenter', '옛 질문', '', '[]');""" % time.time())
        return old

    def columns(self):
        db = sqlite3.connect(self.path)
        try:
            return [r[1] for r in db.execute("PRAGMA table_info(turns)")]
        finally:
            db.close()

    def test_the_switch_off_does_not_touch_an_old_file_and_a_lock_does_not_turn_the_ledger_off(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "off"
        holder = self.old_file()
        holder.execute("BEGIN IMMEDIATE")                        # another connection holds the write lock
        try:
            book = ledger.get()
            self.assertIsNotNone(book)                           # base: the ledger opens
            self.assertFalse(book.has_follow)
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        book.write("a", "vcenter_query", "vcenter", "새 질문", {})
        self.assertEqual(book.last("a")["request"], "새 질문")
        self.assertNotIn("follow", self.columns())               # the file is as it was: nothing added, nothing needed

    def test_the_switch_on_and_a_locked_file_adds_nothing_and_keeps_the_ledger(self):
        holder = self.old_file()
        holder.execute("BEGIN IMMEDIATE")
        try:
            with self.assertLogs("brcm_mcp.ledger", "WARNING") as seen:
                book = ledger.get()
            self.assertIsNotNone(book)
            self.assertFalse(book.has_follow)
            self.assertIn("follow column could not be added", "\n".join(seen.output))
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        book.write("a", "vcenter_query", "vcenter", "새 질문", {}, follow={"": slot(last_kb="376425")})   # no column: not written
        self.assertEqual(book.last("a")["request"], "새 질문")
        self.assertEqual(book.last_follow("a"), {})

    def test_the_switch_off_leaves_an_old_file_as_it_is(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "off"
        self.old_file().close()
        book = ledger.get()
        self.assertFalse(book.has_follow)
        book.write("a", "vcenter_query", "vcenter", "새 질문", {})
        self.assertEqual(book.last("a")["request"], "새 질문")
        self.assertNotIn("follow", self.columns())               # not a byte of schema changed with the switch off

    def test_the_switch_on_adds_the_column_to_an_old_file_that_is_not_locked(self):
        self.old_file().close()
        self.assertTrue(ledger.get().has_follow)
        self.assertIn("follow", self.columns())

    def test_the_gateway_still_sets_a_box_for_a_file_without_the_column(self):
        from brcm_mcp import handover
        from vcenter_mcp.turn_memory import CONTEXT_BOX
        holder = self.old_file()
        holder.execute("BEGIN IMMEDIATE")
        try:
            ledger.get()
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        handover._follow_noted = False
        with self.assertLogs("brcm_mcp.handover", "WARNING") as seen:
            with handover.follow_box(handover.Turn()) as box:
                self.assertIsNotNone(box)                        # the process's own follow still works
                self.assertIs(CONTEXT_BOX.get(), box)
        self.assertIn("no follow column", "\n".join(seen.output))

    def test_a_ledger_that_keeps_every_row_still_empties_the_follow_column_after_its_hours(self):
        os.environ["BRCM_LEDGER_DAYS"] = "0"
        os.environ["BRCM_LEDGER_FOLLOW_HOURS"] = "24"
        book = ledger.get()
        now = time.time()
        book.write("a", "vcenter_query", "vcenter", "옛", {}, now=now - 30 * 3600, follow={"": slot(last_kb="111111")})
        book.write("a", "vcenter_query", "vcenter", "새", {}, now=now - 3600, follow={"": slot(last_kb="222222")})
        book._purged = 0.0
        book.purge(now)
        rows = [r[0] for r in book._db.execute("SELECT follow FROM turns ORDER BY id")]
        self.assertIsNone(rows[0])                               # the 30-hour-old follow is emptied, the row is kept
        self.assertIn("222222", rows[1])
        self.assertEqual(book._db.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 2)

    def test_the_copies_memory_of_the_answer_the_gateway_asked_for_is_written(self):
        from brcm_mcp.handover import follow_pick
        from vcenter_mcp.turn_memory import ContextBox
        box = ContextBox()
        box.calls.append(("vcenter_query", {"ks-vcs7": slot(last_kb="376425")}))
        self.assertEqual(follow_pick(box, "vcenter"), {"ks-vcs7": slot(last_kb="376425")})
        self.assertEqual(follow_pick(box, "nsx"), {})            # another product answered: what the gateway asked is dropped
        box.calls.append(("vcenter_query", {"": slot(last_kb="500009"), "ks-vcs7": slot(last_kb="500009")}))
        self.assertEqual(follow_pick(box, "vcenter"), {"": slot(last_kb="500009"), "ks-vcs7": slot(last_kb="500009")})

    def test_a_copy_that_answered_through_the_gateways_question_reaches_the_ledger(self):
        # The admin's reproduction: nsx_query, NSX's page is weak, vCenter is asked and a fleet copy answers with KB 376425.
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        copy = TurnMemory(mode="global", target="ks-vcs7")
        vc, nsx = FastMCP("vc"), FastMCP("nsx")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            copy.remember_kb("376425")
            return doc("KB 376425 · Resolution")

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            return doc("p.2057 · Multi-Rack L2", "★☆☆ 낮음")
        parent = FastMCP("brcm")
        for m in (vc, nsx):
            parent.mount(m)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        call_tool(parent, "nsx_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        self.assertEqual(ledger.get().last("global")["product"], "vcenter")
        found = ledger.get().last_follow("global")
        self.assertEqual(found["ks-vcs7"]["slot"]["last_kb"], "376425")

    def test_a_follow_column_that_cannot_be_made_does_not_lose_the_answer(self):
        from unittest import mock
        from brcm_mcp import handover
        with mock.patch.object(handover, "follow_pick", side_effect=RuntimeError("boom")):
            self.assertEqual(handover.follow_commit(handover.Turn(), object(), "vcenter"), {})


class TestFollowWithoutTheLedger(FollowCase):
    """BRCM_LEDGER off (or its file not opening): the product's follow of the running process works -- the box and
    Turn.follow -- and only the recovery after a restart is missing (admin QA of #983)."""

    build = TestTheShadowInTheGateway.build

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest"
        os.environ.pop("BRCM_LEDGER", None)
        ledger.reset()
        handover.shadow_reset()
        handover._follow_noted = True                            # the warning is tested on its own

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_an_answer_the_gateway_dropped_leaves_no_document_without_the_ledger(self):
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})       # vCenter was asked and its page dropped
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "")
        self.assertIsNone(ledger.get())

    def test_a_document_the_user_was_shown_is_read_on_the_next_question_without_the_ledger(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "376425")

    def test_a_list_page_in_a_dropped_answer_is_not_continued_without_the_ledger(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "VM 목록 보여줘"})
        call_tool(gw, "nsx_query", {"request": "애매한 목록 질문"})
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][1], {"op_id": "list_vm", "shown": 15})

    def test_a_restart_forgets_it_and_that_is_all_the_ledger_was_for(self):
        call_tool(self.build(), "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})        # a gateway that started again: nothing to read
        self.assertEqual(self.reads[0][0], "")

    def test_the_ledger_on_recovers_what_a_restart_lost(self):
        os.environ["BRCM_LEDGER"] = "on"
        ledger.reset()
        call_tool(self.build(), "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(self.build(), "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[0][0], "376425")

    def test_the_shadow_without_the_ledger_compares_with_the_process(self):
        os.environ["BRCM_LEDGER_FOLLOW"] = "shadow"
        gw = self.build()
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
        with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
            call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertTrue([l for l in seen.output if "doc.recall_kb: the ledger has nothing" in l])

    def test_the_answers_are_the_same_off_and_read_without_the_ledger(self):
        # No answer is dropped here (a dropped one is what read changes, see TestAdminQaOf986); every answer carries what the
        # product read.
        asked = (("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 3대"), ("vcenter_query", "VM 목록 보여줘"),
                 ("vcenter_query", "VM 3대"))
        answers = {}
        for mode in ("off", "read"):
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            gw = self.build()
            answers[mode] = [call_tool(gw, tool, {"request": q}) for tool, q in asked]
        self.assertEqual(answers["read"], answers["off"])


class TestAdminQaOf986(FollowCase):
    """The admin QA of #986 (12-09): P2-2 what "더 자세히" opens after another product answered, and the P3 that were cheap."""

    build = TestTheShadowInTheGateway.build

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest"
        handover.shadow_reset()
        ledger._groups_warned.clear()

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def turn(self, follow, written=None):
        from brcm_mcp import handover
        turn = handover.Turn()
        turn.follow = {t: {"ts": time.time(), "slot": s} for t, s in follow.items()}
        turn.follow_written = dict(follow if written is None else written)
        return turn

    def box(self, out=None, calls=None):
        from vcenter_mcp.turn_memory import ContextBox
        box = ContextBox()
        box.out.update(out or {})
        box.calls.extend(calls or [])
        return box

    def test_an_answer_of_another_product_empties_the_document_group_once(self):
        from brcm_mcp.handover import follow_commit
        shown = slot(last_kb="376425", last_was_kb=True, kb_page={"kb_id": "376425", "section": 2}, last_list="list_vm")
        turn = self.turn({"": shown})
        box = self.box(out={"": slot(last_kb="500009")})        # the question the gateway asked vCenter, dropped
        written = follow_commit(turn, box, "nsx")
        self.assertEqual(written, {"": slot(last_list="list_vm")})  # the document group is empty, the rest of the slot stays
        self.assertEqual(turn.follow[""]["slot"], written[""])
        turn.follow_written.update(written)
        self.assertEqual(follow_commit(turn, box, "nsx"), {})    # nothing left to empty: no row is written for it

    def test_an_answer_of_vcenter_or_of_the_gateway_leaves_the_document_group(self):
        from brcm_mcp.handover import follow_commit
        shown = slot(last_kb="376425", last_was_kb=True)
        for answered_by in ("vcenter", None):
            with self.subTest(answered_by):
                turn = self.turn({"": shown})
                self.assertEqual(follow_commit(turn, self.box(), answered_by), {})
                self.assertEqual(turn.follow[""]["slot"], shown)

    def test_nothing_to_empty_without_a_row_of_the_mounted_vcenter(self):
        from brcm_mcp.handover import follow_commit
        turn = self.turn({"ks-vcs7": slot(last_kb="376425")})
        self.assertEqual(follow_commit(turn, self.box(), "nsx"), {})

    def test_after_another_product_answered_more_detail_is_not_asked_of_an_old_document(self):
        gw = self.build()
        call_tool(gw, "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
        call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})          # NSX answered; vCenter was asked and dropped 500009
        call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        self.assertEqual(self.reads[-1][0], "")                       # not KB 376425 from two turns back, not the dropped page
        self.assertEqual(ledger.get().last_follow("global")[""]["slot"]["last_kb"], "")

    def test_what_the_product_reads_after_a_dropped_answer_differs(self):
        # The one place read differs from off, said so: off continues with the dropped page, read with what the user saw.
        reads = {}
        for mode in ("off", "read"):
            ledger.reset()
            os.environ["BRCM_LEDGER_FOLLOW"] = mode
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}.db")
            gw = self.build()
            call_tool(gw, "vcenter_query", {"request": "vCLS VM 이 없어졌어 왜 그래?"})
            call_tool(gw, "nsx_query", {"request": "애매한 문서 질문"})
            call_tool(gw, "vcenter_query", {"request": "VM 3대"})
            reads[mode] = self.reads[-1][0]
        self.assertEqual(reads, {"off": "500009", "read": ""})

    def test_a_question_of_the_gateways_own_gets_the_groups_to_read(self):
        from brcm_mcp.handover import follow_call
        from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox
        outer = ContextBox({}, read=("doc", "rest"))
        token = CONTEXT_BOX.set(outer)
        try:
            with follow_call("vcenter_query"):
                inner = CONTEXT_BOX.get()
                self.assertIsNot(inner, outer)
                self.assertEqual(inner.read, frozenset({"doc", "rest"}))
        finally:
            CONTEXT_BOX.reset(token)


class TestAdminQaOf988(FollowCase):
    """The admin QA of #988 (12-09) and of #1001 (12-09, round 1): what the product dropped when its TTL passed does not come
    back on a later call, in a process with the ledger and in one without (#988 P2), and what it still holds goes on being
    read as off reads it, however long ago the row is (#1001 P2-1: the seed of this process has no time limit, only the
    rows read from the file have); another product's answer does not make a dropped list younger (#1001 P2-2); the warning
    is said once (#988 P3-1)."""

    def build(self):
        """A vCenter whose "재개 확인" question reads the page of a document and of a list first, as "나머지 보여줘" does (the
        shared fake reads recall_kb first, which drops an old slot before anything is read from it)."""
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from vcenter_mcp.turn_memory import TurnMemory
        mem = self.mem = TurnMemory(mode="global")
        self.reads = []
        vc = FastMCP("vc")

        @vc.tool(name="vcenter_query")
        async def vcenter_query(request: str, name: str = ""):
            if "재개 확인" in request:
                self.reads.append((mem.recall_kb_page(), mem.recall_rest_page()))
                return {"ok": True, "headline": "이어서"}
            self.reads.append((mem.recall_kb(), mem.recall_rest_page(), mem.recall_last_list()))
            if "vCLS" in request:
                mem.remember_kb("376425", {"kb_id": "376425", "section": 2})
                return doc("KB 376425 · Resolution")
            if "목록" in request:
                mem.remember_rest_page({"op_id": "list_vm", "shown": 15})
                mem.remember_last_list("list_vm")
                return {"ok": True, "headline": "VM 30대 중 15대", "next": ["나머지 보여줘"]}
            return {"ok": True, "headline": "VM 3대"}

        nsx = FastMCP("nsx")

        @nsx.tool(name="nsx_query")
        async def nsx_query(request: str, name: str = ""):
            return doc("p.20 · NSX 쪽", "★☆☆ 낮음")

        parent = FastMCP("brcm")
        parent.mount(vc)
        parent.mount(nsx)
        parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
        return parent

    def setUp(self):
        super().setUp()
        from brcm_mcp import handover
        os.environ["BRCM_LEDGER_FOLLOW"] = "read"
        self.saved_groups = os.environ.get("BRCM_LEDGER_FOLLOW_GROUPS")
        os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = "doc,rest"
        handover.shadow_reset()
        handover._follow_noted = True
        ledger._groups_warned.clear()

    def tearDown(self):
        if self.saved_groups is None:
            os.environ.pop("BRCM_LEDGER_FOLLOW_GROUPS", None)
        else:
            os.environ["BRCM_LEDGER_FOLLOW_GROUPS"] = self.saved_groups
        super().tearDown()

    def test_the_seed_of_this_process_has_no_time_limit(self):
        # What the process wrote is read as long as the product holds it (off does); the cut by hours is the file's.
        from brcm_mcp import handover
        now = time.time()
        turn = handover.Turn()
        turn.follow = {"": {"ts": now - 30 * 3600, "slot": slot(last_kb="1")}, "ks-vcs7": {"ts": now - 60, "slot": slot(last_kb="2")}}
        with handover.follow_box(turn) as box:
            self.assertEqual(set(box.seed), {"", "ks-vcs7"})

    def run_flow(self, asked, jump_after, mode, ledger_on, hours):
        """The questions asked in one gateway process, the clock jumping 30 hours after question `jump_after`; what the
        product read for each one."""
        from unittest import mock
        os.environ["BRCM_LEDGER_FOLLOW"] = mode
        if hours:
            os.environ["BRCM_LEDGER_FOLLOW_HOURS"] = hours
        else:
            os.environ.pop("BRCM_LEDGER_FOLLOW_HOURS", None)            # the default 24 hours, not the last flow's
        if ledger_on:
            os.environ["BRCM_LEDGER"] = "on"
            self.runs = getattr(self, "runs", 0) + 1                  # a file of its own for every flow
            os.environ["BRCM_LEDGER_PATH"] = os.path.join(self.dir, "state", f"{mode}-{hours}-{self.runs}.db")
        else:
            os.environ.pop("BRCM_LEDGER", None)
        ledger.reset()
        real, offset = time.time, [0.0]
        with mock.patch("time.time", lambda: real() + offset[0]):
            gw = self.build()
            for n, (tool, question) in enumerate(asked):
                call_tool(gw, tool, {"request": question})
                if n == jump_after:
                    offset[0] += 30 * 3600
        return list(self.reads)

    def same_as_without_the_ledger_memory(self, asked, jump_after):
        for ledger_on in (False, True):
            for hours in ("", "100"):                       # the row is older than the hours, and still within them
                with self.subTest(ledger=ledger_on, hours=hours):
                    off = self.run_flow(asked, jump_after, "off", ledger_on, hours)
                    read = self.run_flow(asked, jump_after, "read", ledger_on, hours)
                    self.assertEqual(read, off)
        return off

    def test_a_document_the_product_dropped_does_not_come_back(self):
        # "vCLS ..." -> 30 hours -> "더 자세히" -> "나머지 보여줘": nothing to continue, as in a process that never read the ledger.
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 3대"), ("vcenter_query", "재개 확인")], 0)
        self.assertEqual(reads[2], ({}, {}))

    def test_a_list_the_product_dropped_does_not_come_back(self):
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "VM 3대"), ("vcenter_query", "재개 확인")], 0)
        self.assertEqual(reads[2], ({}, {}))

    def test_what_the_product_holds_is_continued_after_a_day_with_no_call_between(self):
        # QA of #1001, P2-1: "VM 목록 보여줘" -> 30 hours -> "나머지 보여줘": the product still holds the slot, as off sees.
        for first, held in (("VM 목록 보여줘", 1), ("vCLS VM 이 없어졌어 왜 그래?", 0)):
            with self.subTest(first):
                reads = self.same_as_without_the_ledger_memory([("vcenter_query", first), ("vcenter_query", "재개 확인")], 0)
                self.assertTrue(reads[1][held])

    def test_a_list_the_product_dropped_is_not_made_younger_by_another_products_answer(self):
        # QA of #1001, P2-2: a document and a list -> 30 hours -> a question that drops the slot -> nsx answers (and empties
        # the document group of the row) -> "나머지": nothing to continue, as in off.
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "VM 3대"),
             ("nsx_query", "분산 방화벽 규칙 순서 설명"), ("vcenter_query", "재개 확인")], 1)
        self.assertEqual(reads[-1], ({}, {}))

    def test_a_slot_the_product_answered_with_after_a_drop_is_continued(self):
        # QA of #1001 round 2, P3-2: a document -> 30 hours -> a list (the slot is dropped, then made again by this answer)
        # -> "나머지": the list is continued as in off. Only the row of another product's answer keeps its old time.
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 목록 보여줘"), ("vcenter_query", "재개 확인")], 0)
        self.assertEqual(reads[2][1], {"op_id": "list_vm", "shown": 15})

    def test_what_the_product_still_holds_is_continued_in_both(self):
        reads = self.same_as_without_the_ledger_memory(
            [("vcenter_query", "vCLS VM 이 없어졌어 왜 그래?"), ("vcenter_query", "VM 3대"), ("vcenter_query", "재개 확인")], 99)
        self.assertEqual(reads[2][0], {"kb_id": "376425", "section": 2})

    def test_without_the_ledger_the_warning_is_said_once(self):
        from brcm_mcp import handover
        os.environ.pop("BRCM_LEDGER", None)
        ledger.reset()
        handover._follow_noted = False
        gw = self.build()
        # With the ledger simply off this is the default since W-779 step 5 (the follow read from the process): said once,
        # and not as a warning.
        with self.assertLogs("brcm_mcp.handover", "INFO") as seen:
            for _ in range(3):
                call_tool(gw, "vcenter_query", {"request": "VM 3대"})
        said = [line for line in seen.output if "in this process only" in line]
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith("INFO:"), said[0])


class TestACreationPeriodGoesOn(LedgerCase):
    """"오래된 순으로", "10개만" under "3개월 된 VM": of those VMs, whether the last question is the product's own memory or the ledger's (c03995a8)."""

    def flow(self, *turns, forget=False):
        import test_incident as TI
        box = TI.Lab()
        for i, text in enumerate(turns):
            if forget and i:
                box.vc_svc._last_question = ("", 0.0)      # only the ledger's is left
            out = box.ask("vcenter_query", text)
        return str(out.get("headline") or out.get("suggested_reply") or out.get("error"))

    def test_in_both_memories(self):
        for mode, forget in (("off", False), ("read", False), ("read", True)):
            with mock.patch.dict(os.environ, {"BRCM_LEDGER_FOLLOW": mode}):
                for first in ("3개월 된 VM", "만든 지 90일 넘은 VM"):
                    for then, has in (("오래된 순으로", "생성일이 오래된 순입니다"), ("메모리 큰 순으로", "메모리가 큰 순입니다"), ("10개만", "그중 10대"), ("꺼진 것만", "48대가 해당합니다"),
                                      ("나머지 보여줘", "144대의 16~30번째")):
                        with self.subTest(mode=mode, forget=forget, first=first, then=then):
                            said = self.flow(first, then, forget=forget)
                            self.assertIn(has, said)
                            self.assertIn("만든 지 90일 이상 지난 VM만 골랐습니다", said)


if __name__ == "__main__":
    unittest.main()
