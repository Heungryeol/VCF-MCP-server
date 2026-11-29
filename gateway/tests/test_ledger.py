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


if __name__ == "__main__":
    unittest.main()
