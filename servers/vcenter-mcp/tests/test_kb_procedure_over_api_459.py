"""#459: "vCenter 업그레이드 절차 알려줘" opened VCF 9.1 p.8477 "Upgrading a vCenter Instance" -- a page of the REST API book
(Table 1906 User Operations) -- and left the procedure chapter p.2581 "Upgrading vCenter and NSX Manager" at the bottom
(159, 2026-11-09). The API page's title is the sentence; the chapter's title is longer.

A developer book (REST API, SDKs, PowerCLI, programming guides) answers a question that asked for the API. A question that
asks how to do the task ("절차", "방법", "하는 법", "하려면", steps) wants the chapter with the steps, so that book's pages go
down (RERANK["reference_for_steps"]) -- unless the sentence names the API world (API, REST, SDK, PowerCLI, HTTP, script ...).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_procedure_over_api_459
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import (KnowledgeBase, _API_ASKED, _PROBLEM_NAMED, asks_procedure, expand_kb_terms, is_api_book,   # noqa: E402
                            is_error_article, names_subject, names_whole_subject, page_name, subject_groups, titled_for_subject)

API_BOOK = "vcf91-introduction-to-the-vmware-cloud-foundation-rest-api"
CHAPTER = "vcf91-upgrade-the-remaining-components-in-the-management-domain-to"


def _page(title, body):
    return f"<html><head><title>{title}</title></head><body><h2>{title}</h2><p>{body}</p></body></html>"


class TestWhichSentencesAskHow(unittest.TestCase):

    def test_the_steps_and_the_way_ask_how(self):
        for q in ("vCenter 업그레이드 절차 알려줘", "업그레이드 순서", "vMotion 설정 방법", "스냅샷 만드는 법",
                  "vCenter 를 올리려면", "how to upgrade vCenter", "step by step upgrade"):
            with self.subTest(q=q):
                self.assertTrue(asks_procedure(q))

    def test_what_is_and_what_happens_do_not(self):
        # "어떻게 돼?" asks how it is, not how to do it
        for q in ("vSAN 중복제거는 어떻게 돼?", "데이터스토어가 꽉 차면 어떻게 해?", "esx08 사양", "vCenter 업그레이드가 실패했어"):
            with self.subTest(q=q):
                self.assertFalse(asks_procedure(q))


class TestWhichDocumentsAreDeveloperBooks(unittest.TestCase):

    def test_the_developer_books(self):
        for kb_id in (API_BOOK, "vcf91-the-vsphere-web-services-api", "vcf91-introduction-to-the-vmware-cloud-foundation-sdks",
                      "vcf91-managing-vsphere-with-vmware-cloud-foundation-powercli", "vcf91-using-the-vsan-management-apis",
                      "vcf91-vmware-cloud-foundation-programming-guide"):
            with self.subTest(kb_id=kb_id):
                self.assertTrue(is_api_book(kb_id))

    def test_the_chapters_and_the_kb_articles_are_not(self):
        for kb_id in (CHAPTER, "vcf91-upgrading-to-vcf-operations-9-1", "vcf91-accessing-the-nsx-cli-terminal",
                      "kb-318864", "kb-api-note"):
            with self.subTest(kb_id=kb_id):
                self.assertFalse(is_api_book(kb_id))


class TestTheChapterIsAboveTheApiPage(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {
            API_BOOK + ".html": ("<html><head><title>REST API</title></head><body>"
                                 "<h2>Upgrading a vCenter Instance</h2><p>You can use the API to upgrade a vCenter instance. "
                                 "Table 1906: User Operations shows operations that upgrade the vCenter instance. "
                                 "Start the upgrade of the vCenter instance.</p></body></html>"),
            CHAPTER + ".html": _page("Upgrading vCenter and NSX Manager",
                                     "Depending on the upgrade option you proceed with upgrading your vCenter instance "
                                     "and the NSX Manager instances in one of the following ways."),
        }
        for n in range(200):   # filler, so the words are not all rare
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}",
                                               f"Review datastore {n} capacity and check the cluster status.")
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def ids(self, q):
        return [section.kb_id for section, _ in self.kb.search(q, limit=3)]

    def test_asked_for_the_procedure_the_chapter_comes_first(self):
        for q in ("vCenter 업그레이드 절차 알려줘", "vCenter 업그레이드 방법", "vCenter 업그레이드 하는 법"):
            with self.subTest(q=q):
                self.assertEqual(self.ids(q)[0], CHAPTER, self.ids(q))

    def test_asked_for_the_api_the_api_page_stays_first(self):
        for q in ("vCenter 업그레이드 API 로 하는 방법", "REST API 로 vCenter 업그레이드 절차", "vCenter 업그레이드 curl 방법",
                  "vCenter 업그레이드 스크립트 절차"):
            with self.subTest(q=q):
                self.assertEqual(self.ids(q)[0], API_BOOK, self.ids(q))

    def test_a_sentence_that_asks_no_how_is_not_touched(self):
        # no steps word: the weight stays out, the API page keeps the place its title earns
        self.assertEqual(self.ids("vCenter 업그레이드 인스턴스")[0], API_BOOK)


class TestTheRestWordHasABoundary(unittest.TestCase):
    """#460 QA: `rest` without a boundary was found inside restore and restart, so those sentences counted as asking for the API."""

    def test_restore_and_restart_do_not_ask_for_the_api(self):
        for q in ("vCenter 백업 restore 방법", "ESXi restart 절차", "vCenter 복원 restore 하는 법"):
            with self.subTest(q=q):
                self.assertIsNone(_API_ASKED.search(q))

    def test_rest_and_the_rest_api_do(self):
        for q in ("REST 로 업그레이드 방법", "vCenter rest api 호출 방법", "REST API 절차"):
            with self.subTest(q=q):
                self.assertTrue(_API_ASKED.search(q))


class TestABookTitledForTheSubjectIsKept(unittest.TestCase):
    """#460 QA / #463: "T1 게이트웨이 생성 방법" lowered the PowerCLI book's "Create a Tier-1 Gateway" (right topic, wrong book) and
    "Create a Transit Gateway in VCF Automation" (wrong topic) took first place. A section whose title says three or more of the
    sentence's subject words is not lowered; "Table 1906 User Operations" under an upgrade question still is."""

    POWERCLI = "vcf91-managing-the-nsx-policy-api-with-vmware-cloud-foundation-powercli"
    TRANSIT = "vcf91-create-a-transit-gateway-in-vcf-automation"

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {
            self.POWERCLI + ".html": ("<html><head><title>PowerCLI</title></head><body><h2>Create a Tier-1 Gateway</h2>"
                                      "<p>Create a Tier-1 gateway with the cmdlet. The Tier-1 gateway connects segments.</p></body></html>"),
            self.TRANSIT + ".html": _page("Create a Transit Gateway in VCF Automation",
                                          "Create a transit gateway for the project. A transit gateway connects the VPCs."),
        }
        for n in range(200):
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}",
                                               f"Review datastore {n} capacity and check the cluster status.")
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_book_titled_for_the_gateway_stays_above_the_other_topic(self):
        for q in ("T1 게이트웨이 생성 방법 알려줘", "Tier-1 게이트웨이 생성 절차"):
            with self.subTest(q=q):
                self.assertEqual(self.kb.search(q, limit=3)[0][0].kb_id, self.POWERCLI)

    def test_titled_for_subject(self):
        wanted = {"tier", "1", "gateway", "create", "creating"}
        self.assertTrue(titled_for_subject("Create a Tier-1 Gateway (p.9220)", wanted))
        self.assertFalse(titled_for_subject("Table 1906 User Operations", {"vcenter", "upgrade", "upgrading"}))
        self.assertFalse(titled_for_subject("Create a Transit Gateway", wanted))   # create (an action word) and gateway only
        self.assertFalse(titled_for_subject("", wanted))

    def test_the_dictionary_reads_t0_and_t1(self):
        self.assertIn("tier", expand_kb_terms("T1 게이트웨이 생성"))
        self.assertEqual(expand_kb_terms("T0 게이트웨이")[:2], ["tier", "0"])


class TestAnArticleTitledForAFailureIsNotTheHowTo(unittest.TestCase):
    """#460 admin QA (first pass): with the API page lowered, "vCenter 업그레이드 절차 알려줘" opened KB 318864 -- "Error: Source
    vCenter Server has unsupported version of host profile while upgrading vCenter", a fix for one failure -- above the chapter
    p.2581 the sentence asks for (the repository's bundles, main + #460). A how-to that names no problem takes such an article
    down (RERANK["error_for_steps"]); a sentence that names one ("실패", "오류", "해결" ...) keeps it where it was."""

    ERROR_KB = "kb-318864"

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {
            self.ERROR_KB + ".html": _page('Error: "Source vCenter Server has unsupported version of host profile" while '
                                           "upgrading vCenter",
                                           "The vCenter upgrade fails. To make host profiles upgrade compatible, upgrade the "
                                           "vCenter host profiles before you upgrade vCenter."),
            CHAPTER + ".html": _page("Upgrading vCenter and NSX Manager",
                                     "Depending on the upgrade option you proceed with upgrading your vCenter instance "
                                     "and the NSX Manager instances in one of the following ways."),
        }
        for n in range(200):   # filler, so the words are not all rare
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}",
                                               f"Review datastore {n} capacity and check the cluster status.")
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def first(self, q):
        return self.kb.search(q, limit=3)[0][0].kb_id

    def test_asked_how_the_chapter_is_above_the_failure_article(self):
        for q in ("vCenter 업그레이드 절차 알려줘", "vCenter 업그레이드 절차", "vCenter 업그레이드 방법"):
            with self.subTest(q=q):
                self.assertEqual(self.first(q), CHAPTER)

    def test_a_sentence_that_names_a_problem_keeps_the_article(self):
        for q in ("vCenter 업그레이드 실패 해결 방법", "vCenter 업그레이드 오류 조치 방법", "vCenter 업그레이드가 실패했어"):
            with self.subTest(q=q):
                self.assertEqual(self.first(q), self.ERROR_KB)

    def test_which_articles_are_written_for_a_failure(self):
        self.assertTrue(is_error_article("kb-318864", 'Error: "Source vCenter Server has unsupported version of host profile"'))
        self.assertTrue(is_error_article("kb-313460", "Upgrading vCenter Server or ESXi 8.0 fails during precheck"))
        self.assertTrue(is_error_article("kb-1", "Unable to log in to the vSphere Client"))
        self.assertFalse(is_error_article("kb-320280", "Restart management agents in ESXi using the Host Client"))
        self.assertFalse(is_error_article(CHAPTER, "Error codes of the upgrade"))      # a manual page never counts

    def test_an_error_message_quoted_at_the_head_of_the_title_is_a_failure_too(self):
        # A's follow-up on #483: "디스크 통합 방법" went from the "...fails..." article to KB 343510, titled with the message
        # in quotes, above the how-to KB 344708 "Consolidating snapshots in the vSphere UI".
        for title in ('"An error occurred while consolidating disks" when deleting one or more snapshots or consolidate disks',
                      '"no healthy upstream" error when attempting to access the vCenter Server vSphere Client',
                      "vCenter Server Patch Update Pre-Check Error: \"Internal error occurs during execution of upgrade process\"",
                      "K8S_MSG_CLIENT certificates can not be deleted after NAPP undeployment"):
            with self.subTest(title=title):
                self.assertTrue(is_error_article("kb-1", title))
        for title in ("Managing snapshots in vSphere Web Client", "Patching ESXi host using Command Line",
                      "Enable EVC in vCenter Server 6.5/6.7/7.0/8.0 if VC VM is part of the same cluster",
                      "Terror-free upgrades"):                        # "error" is a whole word
            with self.subTest(title=title):
                self.assertFalse(is_error_article("kb-1", title))



def _bundle(files):
    root = tempfile.mkdtemp()
    for n in range(200):   # filler, so the words are not all rare
        files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}",
                                           f"Review datastore {n} capacity and check the cluster status.")
    with tarfile.open(os.path.join(root, "kb.tar"), "w") as archive:
        for name, body in files.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return root


class TestAFailureArticleThatCarriesTheSentenceStays(unittest.TestCase):
    """#460 admin QA (second pass): the failure-title rule took down articles that are the answer, and a page that does not name
    the subject came first instead. A page takes another down only when a plain page (neither a developer book nor a failure
    article) whose title says every Latin word the sentence typed comes first as a result.

      vTPM 추가 방법                           KB 387992 (title: "Windows VM fails ... TPM not being enabled") -> "문서에서 찾지 못했습니다"
      vCenter machine account password 리셋 방법   KB 316608 -> KB 322247 (the root account's password)
      vCenter 7 에서 8 업그레이드 사전 점검 절차   KB 344940 -> p.2543 of another product
      vCenter 이름 변경 방법                    KB 316436 -> p.8203 "Update a VM Class Using Data Center CLI"
    """

    def _kb(self, files):
        self.dir = _bundle(files)
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        return KnowledgeBase(source=self.dir, min_score=0.5).load()

    def first(self, kb, q):
        return kb.search(q, limit=3)[0][0].kb_id

    def test_no_plain_page_names_the_vtpm(self):
        kb = self._kb({
            "kb-387992.html": _page("Windows VM fails to upgrade or deploy due to TPM not being enabled",
                                    "Add a vTPM to the existing VM. A vTPM is added in Edit Settings, Add New Device, Trusted Platform Module. The vTPM needs a key provider."),
            "vcf91-add-an-esx-host.html": _page("Add an ESX Host to an SDDC Cluster in a VCF Domain",
                                                "Select the host and click the button."),
        })
        self.assertEqual(self.first(kb, "vTPM 추가 방법"), "kb-387992")

    def test_the_plain_page_does_not_say_machine(self):
        kb = self._kb({
            "kb-316608.html": _page("LDAP Error Code 49 : Reset Machine Account Password of vCenter Server Appliance",
                                    "Reset the machine account password of the vCenter Server Appliance with the script."),
            "kb-322247.html": _page("Change or Reset the root account password in vCenter Appliance",
                                    "Reset the root account password of the vCenter appliance in the VAMI."),
        })
        self.assertEqual(self.first(kb, "vCenter machine account password 리셋 방법"), "kb-316608")

    def test_the_plain_page_is_another_product(self):
        kb = self._kb({
            "kb-344940.html": _page('Pre-Check error: "Internal error occurs during execution of upgrade process" when upgrading '
                                    "vCenter server from 7.0 to 8.0",
                                    "Run the upgrade pre-check of the vCenter before the upgrade from 7 to 8."),
            "vcf91-upgrading-to-vcf-operations-9-1.html": _page("Perform the Upgrade to VCF Operations 9.1",
                                                                "Run the pre-check and perform the upgrade of the Operations appliance."),
        })
        self.assertEqual(self.first(kb, "vCenter 7 에서 8 업그레이드 사전 점검 절차"), "kb-344940")

    def test_the_plain_page_is_a_cli_page(self):
        kb = self._kb({
            "kb-316436.html": _page("Cannot change the vCenter Server hostname on versions prior to 6.7 Update 3",
                                    "To change the vCenter Server name and hostname, modify the appliance settings."),
            "vcf91-building-cloud-applications.html": _page("Update a VM Class Using Data Center CLI",
                                                            "Update the name of a VM class with the Data Center CLI."),
        })
        self.assertEqual(self.first(kb, "vCenter 이름 변경 방법"), "kb-316436")

    def test_a_plain_page_that_names_it_still_comes_first(self):
        # the first pass stays: "디스크 통합 방법" wants the UI how-to, not the four failure articles about consolidation
        kb = self._kb({
            "kb-321365.html": _page("Snapshot consolidation fails due to locks held by third party backup software",
                                    "The backup software holds a lock on the file."),
            "kb-410291.html": _page("Unable to consolidate snapshot files", "The snapshot files remain."),
            "kb-344708.html": _page("Managing snapshots in vSphere Web Client",
                                    "To consolidate disks, right-click the VM, choose Snapshots, Consolidate. Consolidation merges the disks and consolidates the snapshot disks of the VM."),
        })
        self.assertEqual(self.first(kb, "디스크 통합 방법"), "kb-344708")


class TestAnApiPageStaysWhenNoPlainPageNamesIt(unittest.TestCase):
    """#460 admin QA (second pass): "vSphere 태그 만드는 방법" went to VCF Automation's "Creating a tagging strategy" because the
    API book's "vSphere Tag Service" was lowered; the strategy page does not say "vsphere"."""

    def test_the_tag_service_stays(self):
        root = _bundle({
            API_BOOK + ".html": ("<html><head><title>REST API</title></head><body><h2>vSphere Tag Service</h2>"
                                 "<p>Create a tag with the vSphere tag service. A tag is created in a category. The tag service creates tags and categories, and you attach tags to objects.</p>"
                                 "</body></html>"),
            "vcf91-getting-started-with-organizations.html": _page("Creating a tagging strategy",
                                                                   "Plan the names of the strategy for the organization."),
        })
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        kb = KnowledgeBase(source=root, min_score=0.5).load()
        self.assertEqual(kb.search("vSphere 태그 만드는 방법", limit=3)[0][0].kb_id, API_BOOK)


class TestWhatNamesAProblemAndWhatAsksForTheApi(unittest.TestCase):

    def test_a_sentence_that_says_it_does_not_work_names_a_problem(self):
        for q in ("스냅샷 통합이 안 될 때 방법", "스냅샷 통합이 안됨 해결", "vCenter 서비스가 멈춰서 복구 방법", "라이선스 만료 시 조치 방법",
                  "ESXi 응답이 중단됐을 때 방법"):
            with self.subTest(q=q):
                self.assertTrue(_PROBLEM_NAMED.search(q))
        self.assertIsNone(_PROBLEM_NAMED.search("스냅샷 통합 방법"))

    def test_an_error_code_and_a_service_call_are_not_the_api(self):
        for q in ("에러 코드 확인 방법", "오류 코드 보는 방법", "vCenter 서비스 호출 방법", "상태 코드 확인 방법"):
            with self.subTest(q=q):
                self.assertIsNone(_API_ASKED.search(q))
        for q in ("코드로 vCenter 업그레이드 방법", "API 호출 방법", "소스 코드 예제 방법"):
            with self.subTest(q=q):
                self.assertTrue(_API_ASKED.search(q))


class TestAProductNameIsNotTheSubject(unittest.TestCase):
    """#460 admin QA (third pass): a manual page's title is the book's slug, which names the product, so a sentence that said
    nothing in Latin letters but the product ("vCenter") found a "plain page" in nearly every manual and took the failure KB
    that is the answer down for it. The fixtures carry the real titles.

      vCenter 머신 어카운트 패스워드 리셋하려면?  KB 316608 -> p.7724 "vCenter Puppet configuration cloud template" (VCF Automation)
      vCenter Server 이름 바꾸려면?            KB 316436 -> KB 345284 (editing /etc/hosts)
      업그레이드 사전 점검 절차                 KB 324980 -> p.2543 "Perform the Upgrade to VCF Operations 9.1"
      태그 만드는 방법                         REST API book's "Creating a Tag" -> p.7513 "Creating a tagging strategy"
    """

    def _first(self, files, sentence):
        root = _bundle(dict(files))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        return KnowledgeBase(source=root, min_score=0.5).load().search(sentence, limit=10)[0][0].kb_id

    def test_the_machine_account_article_stays(self):
        files = {
            "kb-316608.html": _page("LDAP Error Code 49 : Reset Machine Account Password of vCenter Server Appliance using Shell Script",
                                    "Reset the machine account password of the vCenter Server Appliance: run the script that "
                                    "resets the machine account password."),
            "vcf91-working-with-the-catalog-in-vcf-automation-for-vcenter.html": (
                "<html><head><title>Catalog</title></head><body><h2>vCenter Puppet configuration cloud template</h2>"
                "<p>Add the vCenter Puppet configuration to the cloud template. The vCenter password is a template input; "
                "set the vCenter password and the vCenter name in the cloud template.</p></body></html>"),
        }
        for sentence in ("vCenter 머신 어카운트 패스워드 리셋하려면?", "vCenter machine account password 리셋 방법"):
            with self.subTest(sentence=sentence):
                self.assertEqual(self._first(files, sentence), "kb-316608")

    def test_the_hostname_article_stays(self):
        files = {
            "kb-316436.html": _page("Cannot change the vCenter Server or Platform Service Controller 6.x hostname on versions "
                                    "prior to vCenter Server 6.7 Update 3",
                                    "To change the vCenter Server name, change the hostname with the appliance settings."),
            "kb-345284.html": _page("Modifying host entry in /etc/hosts file for vCenter Server Appliance",
                                    ("Edit a host entry in the /etc/hosts file of the vCenter Server Appliance and modify the "
                                     "entry for the vCenter Server. ") * 2),
        }
        for sentence in ("vCenter Server 이름 바꾸려면?", "vCenter 이름 변경 방법"):
            with self.subTest(sentence=sentence):
                self.assertEqual(self._first(files, sentence), "kb-316436")

    def test_the_precheck_article_stays(self):
        files = {
            "kb-324980.html": _page('"Certificate validation failed during pre-upgrade check" while upgrading vCenter Server',
                                    "Regenerate the certificates for SSO and run the pre-upgrade check again."),
            "vcf91-upgrading-to-vcf-operations-9-1.html": (
                "<html><head><title>Upgrade</title></head><body><h2>Perform the Upgrade to VCF Operations 9.1</h2>"
                "<p>" + "Perform the upgrade of the operations appliance. The upgrade procedure runs the upgrade process. "
                "Check before the upgrade. " * 2 + "</p></body></html>"),
        }
        self.assertEqual(self._first(files, "업그레이드 사전 점검 절차"), "kb-324980")

    def test_the_api_page_stays_when_the_other_page_is_a_strategy(self):
        files = {
            API_BOOK + ".html": ("<html><head><title>REST API</title></head><body><h2>Creating a Tag (p.8392)</h2>"
                                 "<p>Create a tag with the tag service. A tag is created in a category.</p></body></html>"),
            "vcf91-getting-started-with-organizations.html": (
                "<html><head><title>Organizations</title></head><body><h2>Creating a tagging strategy (p.7513)</h2>"
                "<p>Plan the tagging strategy for the organization before you create tags. Tagging needs a strategy.</p></body></html>"),
        }
        for sentence in ("태그 만드는 방법", "vSphere 태그 만드는 방법"):
            with self.subTest(sentence=sentence):
                self.assertEqual(self._first(files, sentence), API_BOOK)


class TestTheSubjectNouns(unittest.TestCase):

    def test_a_korean_noun_brings_its_glossary_words_and_the_filler_brings_none(self):
        # "인증서" is certificate / ssl / authentication in the glossaries; "발급" and "방법" add no noun of their own
        groups = subject_groups("인증서 발급 방법")
        self.assertEqual(groups, subject_groups("인증서 방법"))
        self.assertTrue({"certi", "ssl"} <= set().union(*groups))

    def test_the_product_and_the_filler_are_not_nouns(self):
        self.assertEqual(subject_groups("vCenter 업그레이드 절차 알려줘"), ())
        self.assertEqual(subject_groups("ESXi 업그레이드 절차"), ())
        self.assertEqual(subject_groups("vCenter 패스워드 리셋하려면?"), subject_groups("패스워드 리셋하려면?"))   # the product adds none
        self.assertTrue(subject_groups("패스워드 리셋하려면?"))

    def test_a_developer_book_page_that_says_all_of_it(self):
        groups = subject_groups("태그 만드는 방법")
        self.assertTrue(names_whole_subject(groups, "", "Creating a Tag (p.8392)"))
        self.assertTrue(names_whole_subject(groups, "", "Create Tags and Associations (p.8404)"))
        self.assertFalse(names_whole_subject(groups, "", "Creating a Tag-Based Storage Profile for the Datastore Cluster"))   # too much besides
        self.assertFalse(names_whole_subject(groups, "", "Create a Storage Profile"))
        self.assertFalse(names_whole_subject((), "", "Creating a Tag"))


class TestGuideTitlesAreNotFailureReports(unittest.TestCase):

    def test_the_guides(self):
        for kb_id, title in (("kb-308932", "Diagnosing the vSphere Client when it fails to connect to an ESXi host or vCenter Server"),
                             ("kb-338435", "Understanding SCSI Target NMP Errors and Conditions in ESXi"),
                             ("kb-341594", "Troubleshooting and understanding physical NIC receive or transmit dropped, missed and error "
                                           "counters in ESXi"),
                             ("kb-316028", "Remediate SSH Host Key Mismatch Errors for VMware Cloud Foundation (VCF 4.x, 5.x, 9.0.x)"),
                             ("kb-316608", "LDAP Error Code 49 : Reset Machine Account Password of vCenter Server Appliance using "
                                           "Shell Script")):
            with self.subTest(kb_id=kb_id):
                self.assertFalse(is_error_article(kb_id, title))

    def test_the_failure_reports_stay(self):
        for kb_id, title in (("kb-344940", 'Pre-Check error: "Internal error occurs during execution of upgrade process" when '
                                           "upgrading vCenter server from 7.0 to 8.0"),
                             ("kb-387992", "Windows VM fails to upgrade or deploy due to TPM not being enabled"),
                             ("kb-316436", "Cannot change the vCenter Server or Platform Service Controller 6.x hostname"),
                             ("kb-318864", 'Error: "Source vCenter Server has unsupported version of host profile"')):
            with self.subTest(kb_id=kb_id):
                self.assertTrue(is_error_article(kb_id, title))


class TestAnArticleTitledForTheFailureTheSentenceTells(unittest.TestCase):
    """#460 admin QA (third pass): the usual forms of "does not work" were not read as trouble, so the failure KB lost to a page
    of another product ("VM 이 안 켜질 때 방법": VCF Operations' Power On actions)."""

    def _first(self, files, sentence):
        root = _bundle(dict(files))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        return KnowledgeBase(source=root, min_score=0.5).load().search(sentence, limit=10)[0][0].kb_id

    def test_a_vm_that_does_not_power_on(self):
        files = {
            "kb-312675.html": _page("Attempting to power on a restored virtual machine fails with the error: An error was received "
                                    "from the ESX host while powering on VM",
                                    "The virtual machine does not power on. Power on the virtual machine after the restore."),
            "vcf91-operations-actions.html": (
                "<html><head><title>Actions</title></head><body><h2>Power On, Power Off, and Reboot Actions</h2>"
                "<p>" + "Power on the virtual machine from the action menu. The power on action starts the virtual machine. " * 2
                + "</p></body></html>"),
        }
        self.assertEqual(self._first(files, "VM 이 안 켜질 때 방법"), "kb-312675")

    def test_an_upgrade_that_is_stuck(self):
        files = {
            "kb-313460.html": _page("Upgrading vCenter Server or ESXi 8.0 fails during precheck",
                                    "vCenter Server Upgrade Errors: the upgrade of the vCenter Server stops. Upgrade again."),
            "vcf91-operations-appliance-lifecycle.html": (
                "<html><head><title>Lifecycle</title></head><body><h2>Upgrade vCenter in the Operations Appliance</h2>"
                "<p>Upgrade the operations appliance. Upgrade steps for the appliance are listed here. Upgrade vCenter first.</p>"
                "</body></html>"),
        }
        self.assertEqual(self._first(files, "vCenter 업그레이드 막혔을 때 방법"), "kb-313460")

    def test_the_everyday_forms_of_not_working(self):
        for sentence in ("VM 이 안 켜질 때 방법", "VM 이 안 켜져", "콘솔이 안 열려요", "vCenter 업그레이드 막혔을 때 방법", "업그레이드가 막힘",
                         "ESXi 가 응답 없음", "데이터스토어 꽉 찼을 때", "호스트가 죽었어", "퍼플 스크린 났을 때", "VM hang 걸렸을 때", "서비스 down 됐을 때"):
            with self.subTest(sentence=sentence):
                self.assertTrue(_PROBLEM_NAMED.search(sentence))
        for sentence in ("vCenter 업그레이드 절차 알려줘", "안내 문서 보여줘", "안전 모드 설정 방법", "change the password", "VM 켜는 방법"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(_PROBLEM_NAMED.search(sentence))


class TestAPageThatNamesOnlyTheProduct(unittest.TestCase):
    """#460 admin QA (fourth pass): with the product taken out of the words a title has to say, a sentence whose nouns come only from
    the Korean glossary ("호환성 확인") left nothing to say, and any page of the manual was "plain" -- the failure article that was the
    answer went down for "p.2620 Upgrade vSAN On-Disk Format Versions" (and KB 313460 for KB 455622, an article about another
    product that says "compatibility check" in its title)."""

    FAILURE = "Upgrading vCenter Server or ESXi 8.0 fails with an error"
    FAILURE_BODY = "vCenter Server Upgrade Errors: the upgrade of the vCenter Server stops. Upgrade again. "

    def _first(self, files, sentence):
        root = _bundle(dict(files))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        return KnowledgeBase(source=root, min_score=0.5).load().search(sentence, limit=10)[0][0].kb_id

    def test_a_page_that_says_none_of_the_nouns_does_not_take_the_failure_article_down(self):
        files = {
            "kb-313460.html": _page(self.FAILURE, self.FAILURE_BODY),
            "vcf91-upgrade-the-remaining-components-in-the-management-domain-to.html": (
                "<html><head><title>Upgrade</title></head><body><h2>Upgrade vSAN On-Disk Format Versions</h2><p>"
                + "Upgrade the vSAN on-disk format versions. Upgrade the format of the disk groups after the vCenter upgrade. " * 2
                + "</p></body></html>"),
        }
        self.assertEqual(self._first(files, "vCenter 업그레이드 호환성 확인 방법"), "kb-313460")

    def test_an_article_about_another_product_is_not_plain(self):
        # the title says both nouns ("compatibility", "check") and "vSphere", which is not the vCenter that was typed
        files = {
            "kb-313460.html": _page(self.FAILURE, self.FAILURE_BODY + "The compatibility check of the vCenter Server upgrade. " * 2),
            "kb-455622.html": _page("How to Upgrade the vSphere Kubernetes Service (VKS) Version, compatibility check",
                                    "Upgrade the VKS version. Compatibility check. "),
        }
        self.assertEqual(self._first(files, "vCenter 업그레이드 호환성 확인 방법"), "kb-313460")

    def test_a_summary_is_how_the_procedure_is_told_not_what_it_is_about(self):
        self.assertEqual(subject_groups("vCenter 업그레이드 절차 요약해줘"), ())
        self.assertEqual(subject_groups("vCenter upgrade procedure overview"), ())


class TestAnArticleIsCalledByItsTitle(unittest.TestCase):
    """#460 admin QA (fourth pass): KB 318962 (turn EVC off when vMotion fails) has the section "Configure EVC mode on the Cluster:"; counted
    with the title it said more of "EVC 모드 켜는 방법" than KB 324552 and the how-to was not preferred."""

    def test_the_title_counts_and_not_the_sections_under_it(self):
        self.assertEqual(page_name("kb-318962", "Temporarily Disable VMware EVC", "Configure EVC mode on the Cluster:"),
                         "Temporarily Disable VMware EVC")
        self.assertEqual(page_name("vcf91-x", "vcf91-x", "Create a Tag (p.1)"), "Create a Tag (p.1)")

    def test_the_how_to_comes_above_the_article_that_says_to_turn_it_off(self):
        files = {
            "kb-324552.html": _page("Enabling EVC on a vSphere cluster", "To turn on EVC mode on the cluster, enable EVC mode on the cluster. "),
            "kb-318962.html": ("<html><head><title>Temporarily Disable VMware EVC when vMotion failure occurs</title></head><body>"
                               "<h2>Configure EVC mode on the Cluster:</h2><p>Disable the EVC mode on the cluster, then configure EVC mode "
                               "on the cluster again after the vMotion failure. EVC mode. EVC mode.</p></body></html>"),
        }
        root = _bundle(dict(files))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        kb = KnowledgeBase(source=root, min_score=0.5).load()
        for sentence in ("EVC 모드 켜는 방법", "클러스터 EVC 모드 켜려면?"):
            with self.subTest(sentence=sentence):
                self.assertEqual(kb.search(sentence, limit=10)[0][0].kb_id, "kb-324552")


class TestNotWorkingInTheFormsOfNotDoing(unittest.TestCase):
    """#460 admin QA (fourth pass): "켜지지 않을 때", "진행되지 않을 때" were not read as trouble; "shut down 절차", "scale down" and
    "변경 불가 설정" were."""

    def _first(self, files, sentence):
        root = _bundle(dict(files))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        return KnowledgeBase(source=root, min_score=0.5).load().search(sentence, limit=10)[0][0].kb_id

    def test_not_doing(self):
        for sentence in ("VM 이 켜지지 않을 때 방법", "VM 전원이 켜지지 않는 경우 방법", "vCenter 업그레이드가 진행되지 않을 때 방법",
                         "콘솔이 열리지 않아요", "VM 이 켜지지 않았어", "ESXi 접속 불가 시 방법", "호스트가 불가능해 보여"):
            with self.subTest(sentence=sentence):
                self.assertTrue(_PROBLEM_NAMED.search(sentence))

    def test_not_a_trouble(self):
        for sentence in ("vCenter shut down 절차", "VCF shutdown 절차", "scale down 방법", "power down 절차", "step down 방법",
                         "down time 확인 방법", "downtime 줄이는 방법", "변경 불가 설정 확인 방법", "사용하지 않는 VM 목록",
                         "사용하지 않는 경우 삭제 방법", "롤백 불가 여부 확인 방법", "vMotion 불가 조건", "불가피한 다운타임 줄이는 방법"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(_PROBLEM_NAMED.search(sentence))

    def test_a_vm_that_does_not_power_on(self):
        files = {
            "kb-312675.html": _page("Attempting to power on a restored virtual machine fails with the error: An error was received "
                                    "from the ESX host while powering on VM",
                                    "The virtual machine does not power on. Power on the virtual machine after the restore."),
            "vcf91-operations-actions.html": (
                "<html><head><title>Actions</title></head><body><h2>Power On, Power Off, and Reboot Actions</h2><p>"
                + "Power on the virtual machine from the action menu. The power on action starts the virtual machine. " * 2
                + "</p></body></html>"),
        }
        for sentence in ("VM 이 켜지지 않을 때 방법", "VM 전원이 켜지지 않는 경우 방법"):
            with self.subTest(sentence=sentence):
                self.assertEqual(self._first(files, sentence), "kb-312675")

    def test_cannot_do_it_is_a_trouble(self):
        # (#460 admin QA, fifth pass) the list of verbs before 불가 missed these, and the failure KB went down
        for sentence in ("VM 전원 켜기 불가 방법", "VM 전원 켜기 불가 시 방법", "ESXi 업그레이드 불가 시 방법", "ESXi 업그레이드 불가할 때 방법",
                         "vCenter 업그레이드 불가 시 방법"):
            with self.subTest(sentence=sentence):
                self.assertTrue(_PROBLEM_NAMED.search(sentence))

    def test_the_holes_left_in_the_problem_words(self):
        # (#460 admin QA, fifth pass, F12) "응답하지 않을 때" was skipped by (?<!하); "다운됐을 때" was not read; "shut-down", "down 시간"
        # were; "끄지 않아도 되는" was read as a trouble
        for sentence in ("VM 이 응답하지 않을 때 방법", "서비스가 동작하지 않는 경우 방법", "호스트가 부팅하지 않을 때", "VM 이 다운됐을 때 방법",
                         "다운된 VM 복구 방법", "작동하지 않아요"):
            with self.subTest(trouble=sentence):
                self.assertTrue(_PROBLEM_NAMED.search(sentence))
        for sentence in ("VCF shut-down 절차", "power-down 순서", "down 시간 줄이는 방법", "VM 을 끄지 않아도 되는 업그레이드 방법",
                         "재시작하지 않아도 되는 설정", "사용하지 않는 VM 목록", "연결하지 않는 경우 삭제 방법", "접속하지 않는 상황"):
            with self.subTest(not_trouble=sentence):
                self.assertIsNone(_PROBLEM_NAMED.search(sentence))

    def test_a_sentence_with_nothing_to_say_has_no_plain_page(self):
        # no typed word ("VM" is too short) and no subject noun: names_typed(empty) made every page plain
        self.assertFalse(names_subject((), frozenset(), "Using context parameters to add a proxy configuration", ""))
        files = {
            "kb-312675.html": _page("Attempting to power on a restored virtual machine fails with the error: An error was received "
                                    "from the ESX host while powering on VM",
                                    "The virtual machine does not power on. Power on the virtual machine after the restore."),
            "vcf91-automation-extensibility.html": (
                "<html><head><title>Extensibility</title></head><body><h2>Using context parameters to add a proxy configuration</h2><p>"
                + "Power on the virtual machine with the context parameters. The power on of the machine uses the proxy. " * 2
                + "</p></body></html>"),
        }
        self.assertEqual(self._first(files, "VM 전원 켜기 불가 방법"), "kb-312675")

    def test_an_upgrade_that_does_not_go_on(self):
        files = {
            "kb-313460.html": _page("Upgrading vCenter Server or ESXi 8.0 fails during precheck",
                                    "vCenter Server Upgrade Errors: the upgrade of the vCenter Server stops. Upgrade again."),
            "vcf91-operations-appliance-lifecycle.html": (
                "<html><head><title>Lifecycle</title></head><body><h2>Upgrade vCenter in the Operations Appliance</h2>"
                "<p>Upgrade the operations appliance. Upgrade steps for the appliance are listed here. Upgrade vCenter first.</p>"
                "</body></html>"),
        }
        self.assertEqual(self._first(files, "vCenter 업그레이드가 진행되지 않을 때 방법"), "kb-313460")


if __name__ == "__main__":
    unittest.main()
