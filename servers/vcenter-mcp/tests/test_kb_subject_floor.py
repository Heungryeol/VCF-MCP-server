"""KB relevance floor (159, 2026-10-26): a sentence naming a rare technical word is not
answered by a page whose shipped passages never say it.

"ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘" came back as KB 317890's qedentv driver
Resolution with 근거 일치도 ★★☆ -- the article's title says "hostd service", its Resolution does
not -- and "... IPSec VPN 검색하지 마" as the IPSec VPN page. No document held is about checking
hostd, so the answer is "문서에서 해당 내용을 찾지 못했습니다".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_subject_floor
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, error_codes, subject_words, without_negated   # noqa: E402


def _article(title, sections):
    return ("<html><head><title>" + title + "</title></head><body>"
            + "".join(f"<h2>{head}</h2><p>{body}</p>" for head, body in sections)
            + "</body></html>")


QEDENTV = _article(
    "ESXi 7.0.3 with Qlogic qedentv driver may go unresponsive due to hostd service entering non-responsive state",
    [("Issue/Introduction", "Symptoms: Hostd service detected to be non-responsive. Hosts lose connection "
                            "from vCenter and ESXCLI commands fail with a connection failed error."),
     ("Cause", "This issue is due to a race condition in the qedentv driver when the service state changes."),
     ("Resolution", "The infinite loop while waiting for stats completion is resolved in qedentv driver "
                    "3.70.35.0. To check the driver state, SSH to the host and run esxcfg-module -s "
                    "'en_periodic_stats=0' qedentv, then reboot the host. Verify the service status after.")])
AGENTS = _article(
    "Restarting the Management agents in ESXi",
    [("Issue/Introduction", "This article provides steps to restart the management agents on an ESXi host."),
     ("Resolution", "Log in to the ESXi Shell and run /etc/init.d/hostd restart and /etc/init.d/vpxa "
                    "restart. Check the status with /etc/init.d/hostd status before and after.")])
IPSEC = _article(
    "Check the Realized State of an IPSec VPN Session",
    [("Procedure", "To check the realized state of an IPSec VPN session, run GET on the session "
                   "status API and read the state field; a disabled VPN service returns BAD_REQUEST.")])


NOTE = _article(
    "opsnote-log-file-locations",
    [("NSX 로그 위치 (p.1)", "NSX Manager: /var/log/syslog for most services, /var/log/proton/nsxapi.log for the "
                           "API and policy realization; NSX Edge: /var/log/syslog and /var/log/frr."),
     ("ESXi 호스트 로그 위치 (p.1)", "ESXi host logs live under /var/log: /var/log/vmkernel.log for the VMkernel, "
                                  "/var/log/hostd.log for the host agent, /var/log/vpxa.log for the vCenter agent.")])


def _corpus(with_agents: bool):
    directory = tempfile.mkdtemp()
    files = {"kb-317890.html": QEDENTV, "kb-900001.html": IPSEC, "opsnote-log-file-locations.html": NOTE}
    if with_agents:
        files["kb-320280.html"] = AGENTS
    # Filler, so hostd / ipsec / qedentv are rare words as in the real bundle (under 2%).
    for n in range(300):
        files[f"kb-8{n:05d}.html"] = _article(
            f"Datastore capacity planning note {n}",
            [("Resolution", f"Review datastore {n} capacity and check the cluster status in the vSphere "
                            "Client before you add virtual machines to the host or change the state.")])
    with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
        for name, body in files.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return directory


class TestSubjectWords(unittest.TestCase):

    def test_negated_words_are_not_the_subject(self):
        self.assertEqual(subject_words("ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘. IPSec VPN 검색하지 마."),
                         ["esx", "hostd"])
        self.assertEqual(subject_words("IPSec VPN 말고 hostd 상태 확인"), ["hostd"])
        self.assertEqual(without_negated("hostd 상태"), "hostd 상태")

    def test_object_names_and_path_directories_are_not_subjects(self):
        # "esx08 vMotion 실패 해결 방법" is KB 376473's question; no document names esx08.
        self.assertEqual(subject_words("esx08 vMotion 실패 해결 방법"), ["motion"])
        self.assertEqual(subject_words("/var/log/hostd.log 어디야"), ["hostd"])

    def test_mount_is_not_a_negation(self):
        self.assertIn("nfs", subject_words("NFS 데이터스토어 지 마운트 방법"))

    def test_a_pasted_english_run_has_no_subject_words(self):
        self.assertEqual(subject_words("Destination host did not receive data from the source host 해결 방법"), [])
        self.assertEqual(subject_words("호스트 상태 확인 방법"), [])


class TestErrorCodes(unittest.TestCase):

    def test_codes_are_found_and_object_names_are_not(self):
        self.assertEqual(error_codes("ESX-ABC-9999 오류 해결 방법"), ["esx-abc-9999"])
        self.assertEqual(error_codes("VMW-1234 에러 뜨는데 어떻게 해"), ["vmw-1234"])
        self.assertEqual(error_codes("오류 코드 65545 해결"), ["65545"])
        self.assertEqual(error_codes("error code 0x80070005 fix"), ["0x80070005"])
        for sentence in ("esx08 vMotion 실패 해결 방법", "sc-nfs01 최근 10분 로그", "esx09-datastore-bay8 에 있는 VM",
                         "ks-mgmt-cl01 VM 목록", "KB 318352 보여줘", "ESXi 8.0 업그레이드 방법"):
            self.assertEqual(error_codes(sentence), [], sentence)


class TestSubjectFloor(unittest.TestCase):

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _kb(self, with_agents):
        self.dir = _corpus(with_agents)
        return KnowledgeBase(source=self.dir, min_score=0.5).load()

    def test_a_page_that_never_names_the_subject_is_no_answer(self):
        kb = self._kb(with_agents=False)
        for cap in (800, 2400):
            for sentence in ("ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘",
                             "ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘. IPSec VPN 검색하지 마."):
                self.assertIsNone(kb.answer(sentence, max_chars=cap, lean=True), (cap, sentence))

    def test_an_error_code_no_document_names_is_no_answer_even_as_a_trouble_question(self):
        # "ESX-ABC-9999 오류 해결 방법" opened an unrelated article on 오류·해결 alone (A, 157 2026-10-26).
        kb = self._kb(with_agents=True)
        for sentence in ("ESX-ABC-9999 오류 해결 방법", "VMW-4242 에러가 나는데 해결 방법", "오류 코드 65545 해결 방법"):
            self.assertIsNone(kb.answer(sentence, max_chars=2400, lean=True), sentence)
        # Trouble questions without a code keep the ranking's page, as before.
        out = kb.answer("hostd 서비스가 응답하지 않는 오류 해결 방법", max_chars=2400, lean=True)
        self.assertIsNotNone(out)

    def test_the_offers_after_a_miss_leave_out_what_was_taken_back(self):
        kb = self._kb(with_agents=False)
        offers = kb.nearest("ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘. IPSec VPN 검색하지 마.")
        self.assertFalse(any("IPSec" in line for line in offers), offers)

    def test_a_page_that_names_it_still_answers(self):
        kb = self._kb(with_agents=True)
        out = kb.answer("ESXi 호스트의 vpxa, hostd 재시작 방법", max_chars=2400, lean=True)
        self.assertIsNotNone(out)
        self.assertIn("hostd", str(out.get("data")))

    def test_a_note_page_beside_the_chosen_one_answers_when_it_names_the_subject(self):
        kb = self._kb(with_agents=False)
        # Forced onto the NSX table: the note's ESXi table names hostd.log, so that page answers.
        rows = [{"kb_id": "opsnote-log-file-locations", "title": "opsnote-log-file-locations",
                 "section": "NSX 로그 위치 (p.1)", "excerpt": "NSX Manager: /var/log/syslog"}]
        self.assertTrue(kb._misses_subject("hostd 로그 위치", rows))
        pos = kb._sibling_naming("hostd 로그 위치", rows)
        self.assertIsNotNone(pos)
        self.assertEqual(kb.sections[pos].heading, "ESXi 호스트 로그 위치 (p.1)")
        out = kb.answer("hostd 로그 위치", max_chars=800, lean=True)
        self.assertIsNotNone(out)
        self.assertIn("hostd", str(out.get("data")))
        # A KB article gets no such second chance: its sections are one topic.
        qed = [{"kb_id": "kb-317890", "title": "x", "section": "Resolution", "excerpt": "qedentv driver"}]
        self.assertIsNone(kb._sibling_naming("hostd 상태 확인 방법", qed))

    def test_a_near_tied_page_naming_the_subject_answers_instead_of_not_found(self):
        # #312 (159 11-05): "vSAN ESA cluster 에서 중복제거를 비활성화 하는 방법" 이 #310 뒤
        # NOT_FOUND 가 됐다. 1위가 OSA 쪽 Disable 페이지(실려 나가는 글에 ESA 없음), 내용상
        # 정답인 ESA Pause 페이지는 0.5점(99.4%) 차 2위였는데, 구제(_next_naming)가 맨 주제어
        # 로는 움직이지 않아 답을 통째로 물렸다. 상위 점수의 95% 안에 든 후보가 제 글에서
        # 주제어를 말하면 그 페이지가 답한다.
        kb = self._kb(with_agents=False)
        note = [pos for pos, sec in enumerate(kb.sections)
                if sec.kb_id == "opsnote-log-file-locations"]
        nsx_pos = next(p for p in note if "NSX" in kb.sections[p].heading)
        esx_pos = next(p for p in note if "ESXi" in kb.sections[p].heading)
        filler = next(p for p, sec in enumerate(kb.sections) if sec.kb_id.startswith("kb-8"))
        shipped = [{"kb_id": kb.sections[nsx_pos].kb_id, "title": "x",
                    "section": kb.sections[nsx_pos].heading, "excerpt": "NSX Manager: /var/log/syslog"}]
        # 99%짜리 후보의 **절 제목**이 주제어(esxi)를 말한다 -> 그 페이지. 제목이어야 하는 이유:
        # 본문까지 받으면 "hostd 상태 확인" 이 KB 344682(응답 없음 장애 문서, hostd 는 지나가는
        # 말)를 열었다 -- 10-26 결정이 물리기로 한 바로 그 부류다. 제목이 말하면 그 절의 주제다.
        kb._last_found = [(kb.sections[nsx_pos], 100.0), (kb.sections[esx_pos], 99.0),
                          (kb.sections[filler], 50.0)]
        self.assertEqual(kb._next_naming("esxi 로그 확인 방법", shipped), esx_pos)
        # 본문에만 있는 주제어(hostd 는 ESXi 절의 본문에 있다)로는 근접 동점이라도 열지 않는다.
        self.assertIsNone(kb._next_naming("hostd 로그 확인 방법", shipped))

    def test_a_distant_page_naming_the_subject_in_passing_stays_withheld(self):
        # qedentv 계약(159 10-26): 지나가며 주제어를 말하는 먼 페이지는 열지 않는다.
        # 95% 여백 밖(여기선 70%)이면 맨 주제어로는 전처럼 None 이다.
        kb = self._kb(with_agents=False)
        note = [pos for pos, sec in enumerate(kb.sections)
                if sec.kb_id == "opsnote-log-file-locations"]
        nsx_pos = next(p for p in note if "NSX" in kb.sections[p].heading)
        esx_pos = next(p for p in note if "ESXi" in kb.sections[p].heading)
        shipped = [{"kb_id": kb.sections[nsx_pos].kb_id, "title": "x",
                    "section": kb.sections[nsx_pos].heading, "excerpt": "NSX Manager: /var/log/syslog"}]
        kb._last_found = [(kb.sections[nsx_pos], 100.0), (kb.sections[esx_pos], 70.0)]
        self.assertIsNone(kb._next_naming("esxi 로그 확인 방법", shipped))
        # 에러 코드·파일명은 여백과 무관하게 전처럼 움직인다.
        kb._last_found = [(kb.sections[nsx_pos], 100.0), (kb.sections[esx_pos], 10.0)]
        self.assertEqual(kb._next_naming("hostd.log 위치", shipped), esx_pos)

    def test_the_title_alone_still_answers_by_number_and_by_its_own_words(self):
        kb = self._kb(with_agents=False)
        # By number and by a word the passage carries: unchanged.
        self.assertIsNotNone(kb.answer("KB 317890 해결 방법", max_chars=2400, lean=True))
        self.assertIsNotNone(kb.answer("qedentv 드라이버 문제 해결 방법", max_chars=2400, lean=True))
        # Trouble, or a fix asked for: the article written about it answers, though its
        # Resolution never names hostd -- the ranking decides, as before.
        for sentence in ("hostd 가 응답하지 않아 해결 방법", "hostd 서비스 상태 해결 방법", "hostd 가 안 떠",
                         "hostd crash 원인", "hostd 문제 조치 방법"):
            out = kb.answer(sentence, max_chars=800, lean=True)
            self.assertIsNotNone(out, sentence)
            self.assertIn("317890", out["headline"], sentence)
        # A sentence without a technical word is never judged.
        self.assertIsNotNone(kb.answer("데이터스토어 용량 확인 방법", max_chars=2400, lean=True))


if __name__ == "__main__":
    unittest.main()


class TestFloorAgainstTheDemoQuestions(unittest.TestCase):
    """A's re-check of #87 (10-26 21:11 KST): five demo-document questions had gone to "찾지 못함".
    The real bundle is not here; this corpus has the shapes that mattered."""

    SR650 = _article("Lenovo SR650 V4 User Guide",
                     [("Install a GPU adapter (p.163)", "Use this information to install a GPU adapter in the SR650 V4 server."),
                      ("Memory problems (p.449)", "Use this information to resolve memory problems on the SR650 V4."),
                      ("FQXSPPW0002L (p.104)", "FQXSPPW0002L: Power supply [PowerSupplyId] has Failed. Severity: Error.")])
    MANUAL = _article("vcf91-rightsize",
                      [("Using Rightsize to Adjust Resource Allocation (p.6593)",
                        "Rightsize recommends a new resource allocation for a virtual machine based on demand.")])
    LOGS = _article("ESXi host disconnects from vCenter Server after a hostd crash",
                    [("Issue/Introduction", "hostd.log shows the host agent restarting; see /var/log/hostd.log on the host."),
                     ("Resolution", "Fixed in release ESXi 8.0b and higher. See the release notes to download this release.")])

    def setUp(self):
        self.dir = _corpus(with_agents=True)
        for name, body in (("lenovo-sr650-v4.html", self.SR650), ("vcf91-rightsize.html", self.MANUAL),
                           ("kb-318050.html", self.LOGS)):
            with tarfile.open(os.path.join(self.dir, "kb.tar"), "a") as archive:
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_model_name_the_manual_says_is_no_error_code(self):
        self.assertEqual(error_codes("SR650 V4 메모리 오류가 나면 어떻게 해?"), ["sr650"])
        self.assertTrue(self.kb._corpus_says("sr650"))
        for q in ("SR650 V4 에서 GPU 어댑터 교체 절차", "SR650 V4 메모리 오류가 나면 어떻게 해?"):
            out = self.kb.answer(q, max_chars=2400, lean=True)
            self.assertIsNotNone(out, q)
            self.assertIn("SR650", str(out.get("data")), q)

    def test_a_page_that_says_the_event_id_answers_whatever_else_the_sentence_says(self):
        out = self.kb.answer("XCC 이벤트 FQXSPPW0002L 가 뭐야?", max_chars=2400, lean=True)
        self.assertIsNotNone(out)
        self.assertIn("FQXSPPW0002L", str(out.get("data")))

    def test_the_documents_spelling_of_a_term_counts_as_said(self):
        out = self.kb.answer("Right-sizing 권장 사항을 문서로 확인하고 싶어", max_chars=2400, lean=True)
        self.assertIsNotNone(out)
        self.assertIn("Rightsize", str(out.get("data")))

    def test_a_file_name_opens_the_next_page_that_says_the_file(self):
        rows = [{"kb_id": "kb-318050", "title": "x", "section": "Resolution",
                 "excerpt": "Fixed in release ESXi 8.0b and higher."}]
        self.kb._last_found = [(s, 1.0) for s in self.kb.sections if s.kb_id == "kb-318050"]
        pos = self.kb._next_naming("hostd.log 위치", rows)
        self.assertIsNotNone(pos)
        self.assertEqual(self.kb.sections[pos].heading, "Issue/Introduction")

    def test_a_bare_subject_word_does_not_open_the_next_page(self):
        # The next page that says "hostd" in passing was KB 317890's qedentv fix (159, 10-26).
        rows = [{"kb_id": "kb-900001", "title": "x", "section": "Procedure", "excerpt": "IPSec VPN session"}]
        self.kb._last_found = [(s, 1.0) for s in self.kb.sections if s.kb_id in ("kb-900001", "kb-317890")]
        self.assertIsNone(self.kb._next_naming("hostd 서비스 상태 확인하는 방법", rows))


class TestDigestFirstPage(unittest.TestCase):
    """VC_KB_FIRST=digest (admin, 2026-10-26 22:27): the first page lists the related articles, the
    three that fit best, why the first is the likeliest, the article's note, and one chip per article."""

    REFERRER = _article("ESXi host not responding or disconnected",
                        [("Resolution", "Important: review Understanding the difference between Not Responding and "
                                        "Disconnected ESXi hosts (https://knowledge.broadcom.com/external/article/337333) "
                                        "first. Note: the steps are in the best order to narrow the problem; reconnect the "
                                        "host after each step. Check that the host answers vCenter on the right IP.")])
    REFERRED = _article("Understanding the difference between Not Responding and Disconnected ESXi hosts",
                        [("Issue/Introduction", "A host is Not Responding when vCenter gets no heartbeat; Disconnected when "
                                                "an administrator disconnected it.")])

    def setUp(self):
        self.dir = _corpus(with_agents=True)
        for name, body in (("kb-344682.html", self.REFERRER), ("kb-337333.html", self.REFERRED)):
            with tarfile.open(os.path.join(self.dir, "kb.tar"), "a") as archive:
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_digest_shape(self):
        q = "ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘"
        out = self.kb.answer(q, max_chars=2400, lean=True)
        self.assertEqual(out.get("_article"), "kb-344682")
        digest = self.kb.digest(q, out)
        self.assertIsNotNone(digest)
        reply = digest["reply"]
        self.assertTrue(digest["headline"].startswith(f"'{q}' 관련 KB 는 KB 344682"), digest["headline"])
        self.assertIn("(총", digest["headline"])
        # The digest is passages with bold titles: the shape the model copies faithfully.
        titles = [r["title"] for r in digest["data"]]
        self.assertEqual(titles, ["관련성 높은 KB", "❗ 중요", "💡 참고"])
        self.assertIn("- KB 344682 · ESXi host not responding or disconnected · https://knowledge.broadcom.com/external/article/344682", digest["data"][0]["excerpt"])
        # The article it refers to, held here, comes right after it, before the ranking's runners-up.
        self.assertIn("- KB 337333 · Understanding the difference", digest["data"][0]["excerpt"])
        self.assertTrue(digest["data"][1]["excerpt"].startswith("KB 344682 — 제목 'ESXi host not responding or disconnected'"))
        self.assertIn("the steps are in the best order", digest["data"][2]["excerpt"])
        self.assertIn("**❗ 중요**", reply)
        self.assertIn("COMPLETE", digest["note"])
        self.assertEqual(digest["next"][0], "KB 344682 보여줘")
        self.assertEqual(digest["next"][1], "KB 337333 보여줘")
        self.assertEqual(len(digest["next"]), 3)
        # "나머지 보여줘" reads on from the answer section.
        self.assertEqual(self.kb.sections[digest["_continue"]["pos"]].heading, "Resolution")
        self.assertEqual(digest["_article"], "kb-344682")

    def test_the_note_line_loses_its_bold_and_takes_an_emoji_label(self):
        # A's review of #89 (M1): "- **참고:** …" left "** " in the digest; "- 💡 **참고:** …" (readable) was missed.
        from vcenter_mcp.kb import KnowledgeBase
        for line in ("- **참고:** the steps are in order", "- 💡 **참고:** the steps are in order",
                     "참고: the steps are in order", "- 💡 **Note**: the steps are in order"):
            m = KnowledgeBase._NOTE_LINE.search(line)
            self.assertIsNotNone(m, line)
            self.assertEqual(m.group(1), "the steps are in order", line)

    def test_a_manual_page_is_not_digested(self):
        q = "hostd 로그 위치"
        out = self.kb.answer(q, max_chars=800, lean=True)
        self.assertIsNotNone(out)
        if not str(out.get("_article", "")).startswith("kb-"):
            self.assertIsNone(self.kb.digest(q, out))


class TestReadableLines(unittest.TestCase):
    """VC_KB_READABLE=on (admin, 2026-10-26 23:20): line breaks and emoji only, not a word changed."""

    def test_blank_lines_between_items_and_marks_on_note_labels(self):
        from vcenter_mcp.kb import readable_lines
        text = ("- **중요:** 진행하기 전에 문서를 확인하세요.\n"
                "- 아래 단계를 하나씩 확인합니다.\n"
                "  - 하위 항목\n"
                "- **참고:** 단계를 건너뛰지 마세요.\n"
                "- 명령을 실행합니다:\n"
                "```\n/etc/init.d/hostd restart\n- not a bullet\n```\n"
                "- **주의:** vSAN 호스트에서는 쓰지 마세요.")
        out = readable_lines(text)
        self.assertEqual(out.split("\n"), [
            "- 🚨 **중요:** 진행하기 전에 문서를 확인하세요.", "",
            "- 아래 단계를 하나씩 확인합니다.", "  - 하위 항목", "",
            "- 💡 **참고:** 단계를 건너뛰지 마세요.", "",
            "- 명령을 실행합니다:",
            "```", "/etc/init.d/hostd restart", "- not a bullet", "```",
            "- ⚠️ **주의:** vSAN 호스트에서는 쓰지 마세요."])
        # Only line breaks and marks were added.
        import re
        stripped = re.sub(r"[🚨💡⚠️ ]", "", out).replace("\n", "")
        self.assertEqual(stripped, re.sub(r" ", "", text).replace("\n", ""))

    def test_a_reference_at_the_end_of_a_step_gets_its_own_line(self):
        mod = "nsx_mcp" if "nsx" in __file__ else "vcenter_mcp"
        readable_lines = __import__(mod + ".kb", fromlist=["readable_lines"]).readable_lines
        text = ("- vCenter 에서 호스트에 접근할 수 있는지 확인합니다. 참고: ESXi hosts do not respond and is grayed out "
                "(https://knowledge.broadcom.com/external/article/345273)\n"
                "- 호스트가 heartbeat 를 보내는지 확인합니다.")
        self.assertEqual(readable_lines(text).split("\n"), [
            "- vCenter 에서 호스트에 접근할 수 있는지 확인합니다.",
            "  💡 **참고:** ESXi hosts do not respond and is grayed out (https://knowledge.broadcom.com/external/article/345273)",
            "",
            "- 호스트가 heartbeat 를 보내는지 확인합니다."])

    def test_off_by_default(self):
        self.assertFalse(KnowledgeBase(source="", min_score=0.5).readable)


class TestRemedyIsAHowTo(unittest.TestCase):
    """The model reworded the incident chip and the remedy came back as the host list (159, 10-26)."""

    def test_the_reworded_chip_still_wants_the_document(self):
        mod = "nsx_mcp" if "nsx" in __file__ else "vcenter_mcp"
        wants_kb = __import__(mod + ".kb", fromlist=["wants_kb"]).wants_kb
        self.assertTrue(wants_kb("ESXi 호스트가 응답 없음(Not Responding) 상태일 때 해결 방법"))
        self.assertTrue(wants_kb("ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘"))
        self.assertTrue(wants_kb("Consolidation Needed 알람 조치 방법"))
        # A live question with "상태" in it still goes to the inventory.
        self.assertFalse(wants_kb("ESXi 호스트 목록이랑 연결 상태 보여줘"))


class TestPhrasesOfCommonWordsNameNothing(unittest.TestCase):
    """"data from" pulled the vMotion KB for an Operations alert title (159, 2026-10-27 00:45).

    On the shipped corpus (KBDIR, as the routing regress reads it): a synthetic corpus does
    not reproduce the margin -- the KB's Resolution heading and the trouble boost are what
    put it 5 points ahead, and the phrase "data from" is what it should not have had."""

    def test_the_alert_title_opens_the_adapter_instance_page(self):
        import os
        here = os.path.dirname(os.path.abspath(__file__))
        kbdir = os.environ.get("KBDIR") or os.path.join(here, "..", "..", "..", "kb", "vcenter")
        if not os.path.isdir(kbdir):
            self.skipTest("shipped corpus not here")
        mod = "nsx_mcp" if "nsx" in __file__ else "vcenter_mcp"
        K = __import__(mod + ".kb", fromlist=["KnowledgeBase"])
        kb = K.KnowledgeBase(source=kbdir, min_score=0.5).load()
        if not kb.sections:
            self.skipTest("corpus did not load")
        top = kb.search("Alert Objects are not receiving data from adapter instance 해결방법", limit=12)
        self.assertIn("Adapter Instance", top[0][0].heading)
        # The vMotion question itself is still the vMotion KB.
        top = kb.search("vMotion 이 실패해, Destination host did not receive data from the source "
                        "host on the vMotion network 해결 방법", limit=12)
        self.assertEqual(top[0][0].kb_id, "kb-376473")
