"""#463: NSX how-to sentences whose right page was in the bundle but not first.

  트랜스포트 존 설정 절차     -> p.3224 Create Transport Zones   (was p.4989 Setup Syslog Configuration)
  BGP 네이버 설정 방법        -> p.3091 Configure BGP            (was p.5312 VCF Operations Health and Diagnostics)
  엣지 노드 사양 요건         -> p.3262 NSX Edge VM System Requirements (was p.1009 Dual Availability Zone Design)
  IP 풀 설정 절차             -> p.3467 Add an IP Address Pool in NSX   (was p.2820 overlay configuration)
  세그먼트 만드는 방법        -> p.3146 Create an NSX Segment    (was p.3157 Creating a Child Segment)
  T1 게이트웨이 생성 방법 / Tier-0 게이트웨이 생성 절차 -> p.3133 / p.3081 "Add an NSX Tier-N Gateway" (were the PowerCLI chapter p.9220)

The Korean names had no English on the glossary (or the wrong one: the "포트" inside "트랜스포트" is "port"); the manual calls
creating a gateway "Add"; the PowerCLI chapter's "Add an Existing Tier-1 Gateway…" counted as titled for "T1 게이트웨이" by the
numeral in "Tier-1"; Federation pages answered a sentence that never said Global Manager.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_nsx_howto_463
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.kb import (KnowledgeBase, _FEDERATED, _FEDERATED_ASKED, expand_kb_terms, phrases_in,   # noqa: E402
                        subject_groups, titled_for_subject)


def _page(title, body):
    return f"<html><head><title>{title}</title></head><body><h2>{title}</h2><p>{body}</p></body></html>"


class TestTheGlossary(unittest.TestCase):

    def test_the_names_have_english(self):
        for q, words in (("트랜스포트 존 설정 절차", ("transport", "zone", "create")),
                         ("트랜스포트 노드 상태", ("transport", "node")),
                         ("BGP 네이버 설정 방법", ("neighbor", "neighbors")),
                         ("엣지 노드 사양 요건", ("edge", "node")),
                         ("IP 풀 설정 절차", ("ip", "address", "pool"))):
            with self.subTest(q=q):
                got = expand_kb_terms(q)
                for word in words:
                    self.assertIn(word, got)

    def test_the_port_inside_transport_is_not_a_port(self):
        self.assertNotIn("port", expand_kb_terms("트랜스포트 존 설정 절차"))
        self.assertNotIn("port", expand_kb_terms("트랜스포트 노드 상태"))
        self.assertIn("port", expand_kb_terms("포트 설정 방법"))               # the word alone still is one
        self.assertIn("port-channel", expand_kb_terms("포트 채널 설정"))

    def test_the_transport_zone_setup_is_not_a_syslog_setup(self):
        got = expand_kb_terms("트랜스포트 존 설정 절차")
        for flood in ("settings", "setup", "configuration"):
            self.assertNotIn(flood, got)
        self.assertIn("configure", expand_kb_terms("DNS 설정 방법"))           # 설정 elsewhere is untouched

    def test_the_title_phrases(self):
        self.assertIn("transport zone", phrases_in("트랜스포트 존 설정 절차"))
        self.assertIn("edge vm system requirements", phrases_in("엣지 노드 사양 요건"))

    def test_the_edge_and_segment_wordings_the_glossary_missed(self):
        # (#487 admin QA P3) "에지 노드 사양 알려줘" and "NSX Edge 노드 요구 사양" went to p.3851, "세그먼트 추가 방법" to the L2 VPN pages
        for q in ("에지 노드 사양 알려줘", "NSX Edge 노드 요구 사양", "엣지 노드 요구 사양", "edge 노드 사양"):
            with self.subTest(q=q):
                self.assertIn("requirements", expand_kb_terms(q))
        self.assertIn("segment", expand_kb_terms("세그먼트 추가 방법"))
        self.assertIn("create", expand_kb_terms("세그먼트 추가 방법"))

    def test_a_gateway_is_added_not_created(self):
        for q in ("T1 게이트웨이 생성 방법 알려줘", "Tier-0 게이트웨이 생성 절차", "T0 게이트웨이 만드는 방법", "T0게이트웨이 생성 절차",
                  "티어0 게이트웨이 만들기", "tier 1 게이트웨이 추가", "Tier-1게이트웨이 생성"):
            with self.subTest(q=q):
                self.assertIn("add", expand_kb_terms(q))

    def test_only_the_tier_gateways_are_added(self):
        # (#487 admin QA) "트랜짓 게이트웨이 생성 방법" and "VPC 게이트웨이 만드는 방법" went to the IPSec VPN session pages
        # (p.3340, p.3335) because every 게이트웨이 생성 brought "add"; the manual's "Add a ... Gateway" is the Tier-0/Tier-1 page.
        for q in ("트랜짓 게이트웨이 생성 방법", "VPC 게이트웨이 만드는 방법", "게이트웨이 만드는 방법", "게이트웨이 생성 절차"):
            with self.subTest(q=q):
                self.assertNotIn("add", expand_kb_terms(q))

    def test_the_gateway_added_guard_is_the_tier_gateways_too(self):
        from nsx_mcp.kb import _GATEWAY_ADDED
        for q in ("T0 게이트웨이 만드는 방법", "T1게이트웨이 생성", "Tier-0 게이트웨이 생성 절차", "티어 1 게이트웨이 추가"):
            with self.subTest(q=q):
                self.assertTrue(_GATEWAY_ADDED.search(q))
        for q in ("트랜짓 게이트웨이 생성 방법", "VPC 게이트웨이 만드는 방법", "게이트웨이 삭제 방법", "ct1 게이트웨이 생성"):
            with self.subTest(q=q):
                self.assertFalse(_GATEWAY_ADDED.search(q))

    def test_deleting_a_gateway_is_not(self):
        # the first try put "add" on every 생성: "T1 게이트웨이 삭제 방법" went to the VPN service pages (#460 QA)
        for q in ("T1 게이트웨이 삭제 방법", "게이트웨이 삭제 절차", "세그먼트 삭제 실패 조치"):
            with self.subTest(q=q):
                self.assertNotIn("add", expand_kb_terms(q))


class TestTheNumberIsNotASubjectWord(unittest.TestCase):

    WANTED = {"tier", "1", "gateway", "create", "creating", "add", "adding"}

    def test_a_title_with_only_the_number_and_one_word_is_not_titled(self):
        self.assertFalse(titled_for_subject("Add an Existing Tier-1 Gateway to a Specific Edge Cluster", self.WANTED))

    def test_a_title_with_three_words_is_titled(self):
        self.assertTrue(titled_for_subject("Configuring a vSAN Stretched Cluster or Two-Host Cluster",
                                           {"v", "san", "stretch", "stretched", "cluster", "configure"}))


class TestFederationIsForFederationQuestions(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        docs = {"vcf91-add-an-nsx-tier-0-gateway.html": _page("Add an NSX Tier-0 Gateway",
                    "Add a tier-0 gateway to the local manager. Open the gateway page and add the tier-0 gateway."),
                "vcf91-nsx-federation.html": _page("Add a Tier-0 Gateway from Global Manager",
                    "Add a tier-0 gateway from the global manager. Open the gateway page and add the tier-0 gateway "
                    "from the global manager, then add the gateway to the federation.")}
        with tarfile.open(os.path.join(self.dir, "kb-public.tar"), "w") as tar:
            for name, html in docs.items():
                data = html.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _top(self, sentence):
        found = self.kb.search(sentence, limit=3)
        return found[0][0].kb_id if found else ""

    def test_the_local_page_wins_when_federation_is_not_named(self):
        self.assertEqual(self._top("Tier-0 gateway 추가 방법"), "vcf91-add-an-nsx-tier-0-gateway")

    def test_the_federation_page_wins_when_it_is_named(self):
        self.assertEqual(self._top("Global Manager 에서 Tier-0 gateway 추가 방법"), "vcf91-nsx-federation")


class TestTheManualsPageBeatsTheDeveloperBooks(unittest.TestCase):
    """QA of #487: "Add an NSX Tier-0 Gateway" stood 1.4 points above the PowerCLI chapter's "Create a Tier-0 Gateway", which
    `titled_for_subject` spares from the developer-book discount. When the manual has a page titled for the same subject
    that comes first once the spared page takes the discount, it takes it after all (second pass: not a ratio of scores, so a
    reworded sentence works too); and a page that adds something else than a gateway is not the answer to "게이트웨이 생성"."""

    POWERCLI = "vcf91-managing-the-nsx-policy-api-with-vmware-cloud-foundation-powercli"
    MANUAL = "vcf91-add-an-nsx-tier-0-gateway"
    VPN = "vcf91-adding-nsx-vpn-services"
    POWERCLI_RICH = POWERCLI + "-reference"      # a chapter page that says "create" and "add" more often
    MANUAL_MID = "vcf91-add-an-nsx-tier-0-gateway-short"
    MANUAL_WEAK = "vcf91-add-an-nsx-tier-0-gateway-brief"

    def _kb(self, names):
        pages = {
            self.POWERCLI: ("<html><head><title>PowerCLI</title></head><body><h2>Create a Tier-0 Gateway</h2>"
                            "<p>Create a Tier-0 gateway with the cmdlet. Creating the Tier-0 gateway takes the gateway name; "
                            "the create procedure returns the Tier-0 gateway.</p></body></html>"),
            self.POWERCLI_RICH: self.POWERCLI_BODY,
            self.MANUAL_MID: _page("Add an NSX Tier-0 Gateway", "Add a Tier-0 gateway in NSX Manager. Select Networking, Tier-0 Gateways, then Add Gateway."),
            self.MANUAL_WEAK: _page("Add an NSX Tier-0 Gateway", "Select Networking, then Add Gateway."),
            self.MANUAL: _page("Add an NSX Tier-0 Gateway",
                               "Add a Tier-0 gateway in NSX Manager. The procedure to add the Tier-0 gateway: select "
                               "Networking, then Tier-0 Gateways, then Add Gateway."),
            self.VPN: _page("Add an L2 VPN Service",
                            "Add an L2 VPN service. The procedure to add the service: create the service on the gateway, "
                            "add the service, add the session, add the add-on; adding a service needs a Tier-0 gateway."),
        }
        files = {name + ".html": pages[name] for name in names}
        for n in range(200):
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}",
                                               f"Review datastore {n} capacity and check the cluster status.")
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return KnowledgeBase(source=directory, min_score=0.5).load()

    def _scores(self, names):
        return {section.kb_id: score for section, score in self._kb(names).search("Tier-0 게이트웨이 생성 절차", limit=5)}

    def test_the_manual_page_is_first_and_the_spared_page_takes_the_discount(self):
        both = self._scores((self.POWERCLI, self.MANUAL))
        alone = self._scores((self.POWERCLI, self.VPN))
        self.assertGreater(both[self.MANUAL], both[self.POWERCLI])
        # the same PowerCLI page, with and without a manual page titled for the gateway beside it
        self.assertLess(both[self.POWERCLI], alone[self.POWERCLI] * 0.7)

    def test_the_developer_book_keeps_its_place_when_the_manual_has_no_such_page(self):
        alone = self._scores((self.POWERCLI, self.VPN))
        self.assertGreater(alone[self.POWERCLI], alone[self.VPN])

    POWERCLI_BODY = ("<html><head><title>PowerCLI</title></head><body><h2>Create a Tier-0 Gateway</h2><p>Create a Tier-0 gateway "
                     "with Add. To add a Tier-0 gateway, create the gateway; adding the gateway creates it. Create creating "
                     "creation procedure process.</p></body></html>")

    def _search(self, names, sentence):
        kb = self._kb(names)
        return {section.kb_id: score for section, score in kb.search(sentence, limit=5)}

    def test_a_reworded_sentence_still_takes_the_manuals_page(self):
        # (#487 admin QA, second pass) "T0 게이트웨이 만드는 방법" and "T0게이트웨이 생성 절차" left the PowerCLI chapter first because
        # the manual's page stood at 0.7 times its score, under the old 0.9 bar. The rule is now whether the manual's page comes
        # first once the chapter's page is lowered.
        found = self._search((self.POWERCLI_RICH, self.MANUAL_MID), "T0 게이트웨이 만드는 방법")
        manual, chapter = found[self.MANUAL_MID], found[self.POWERCLI_RICH]
        self.assertGreater(manual, chapter)
        # the chapter's score before the 0.6 is chapter / 0.6: the manual's page is under 0.9 of that, so the old bar (the
        # manual's page at 0.9 of the chapter's) would not have fired
        self.assertLess(manual, 0.9 * chapter / 0.6)

    def test_the_chapter_keeps_first_place_when_the_manuals_page_stays_behind(self):
        found = self._search((self.POWERCLI, self.MANUAL_WEAK), "T0게이트웨이 생성 절차")
        ranked = sorted(found, key=found.get, reverse=True)
        self.assertEqual(ranked[0], self.POWERCLI)

    def test_a_page_that_adds_something_else_is_not_the_gateways(self):
        scores = self._scores((self.MANUAL, self.VPN))
        self.assertLess(scores[self.VPN], scores[self.MANUAL] * 0.6)


class TestAdminReQa487(unittest.TestCase):
    """관리자 재QA #487 의 1차 수정 / first-pass fixes for the admin's re-QA on #487 (P2-1, P2-2)."""

    def test_the_neighbour_word_is_given_to_a_how_to_only(self):
        # P2-1: "BGP 네이버 다운됐어" is about this environment's peers; with "neighbor" added it left the bgp_neighbors table.
        for q in ("BGP 네이버 설정 방법", "BGP 네이버 추가하는 방법", "BGP 네이버를 설정하려면", "BGP 네이버 구성 절차"):
            with self.subTest(q=q):
                self.assertIn("neighbor", expand_kb_terms(q))
        for q in ("BGP 네이버 다운됐어", "BGP 네이버 다운 조치", "BGP 네이버가 안 올라와", "BGP 네이버 다운 원인"):
            with self.subTest(q=q):
                self.assertNotIn("neighbor", expand_kb_terms(q))
                self.assertNotIn("neighbor", {w for g in subject_groups(q) for w in g})

    def test_a_global_manager_task_said_another_way_is_federation(self):
        # P2-2: these lost their Federation page to a local one (or to no page at all).
        for q in ("Standby GM 설정 방법", "Location 추가 방법", "로케이션 추가 절차", "Local Manager 등록 방법",
                  "로컬 매니저 등록 방법", "RTEP 설정 방법", "cross-instance 세그먼트 만드는 방법", "add a location to the GM"):
            with self.subTest(q=q):
                self.assertTrue(_FEDERATED_ASKED.search(q))
        # A location that is no Federation site, and the words the page side already had, unchanged.
        for q in ("로그 파일 location 확인 방법", "Location of Log Files 보는 방법", "Tier-0 gateway 추가 방법"):
            with self.subTest(q=q):
                self.assertFalse(_FEDERATED_ASKED.search(q))
        self.assertFalse(_FEDERATED.search("Add a Location"))      # the page side did not change

    def test_changing_the_edge_size_is_not_asking_for_the_requirements(self):
        # P3-1: "엣지 노드 사양 변경 방법" lost p.3859 Redeploy an NSX Edge Node to the requirements page.
        for q in ("엣지 노드 사양 변경 방법", "엣지 노드 사양을 바꾸는 방법", "엣지 노드 사양 업그레이드 절차", "에지 노드 사양 늘리는 법"):
            with self.subTest(q=q):
                self.assertNotIn("requirements", expand_kb_terms(q))
        for q in ("엣지 노드 사양 요건", "NSX Edge 노드 요구 사양", "엣지 사양 알려줘"):
            with self.subTest(q=q):
                self.assertIn("requirements", expand_kb_terms(q))

    def test_a_gateway_that_failed_to_be_created_is_not_added(self):
        # P3-2: "T0 게이트웨이 생성이 안 돼" opened "Add an Existing Tier-1 Gateway to a Specific Edge Cluster".
        for q in ("T0 게이트웨이 생성이 안 돼", "T1 게이트웨이 생성 실패", "Tier-0 게이트웨이 생성 오류 해결 방법"):
            with self.subTest(q=q):
                self.assertNotIn("add", expand_kb_terms(q))
        for q in ("T1 게이트웨이 생성 방법 알려줘", "Tier-0 게이트웨이 생성 절차", "T0 게이트웨이 만드는 방법"):
            with self.subTest(q=q):
                self.assertIn("add", expand_kb_terms(q))


if __name__ == "__main__":
    unittest.main()
