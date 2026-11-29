"""#472: under a list of storage policies the offer was "데이터스토어 목록 보여줘" -- the word "스토리지" and the path
/storage/policies both read as datastores. The next question of a policy list is about policies: how to make one, how to
check it is met (both answer from the manual: p.2710, p.2939).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_policy_chips_472
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import suggest   # noqa: E402
import test_storage_policy_443 as policies   # noqa: E402


class TestThePolicyListHasItsOwnSubject(unittest.TestCase):

    def test_by_the_path(self):
        self.assertEqual(suggest.subject_of(used={"path": "/api/vcenter/storage/policies"}), "policy")

    def test_by_the_sentence(self):
        for q in ("현재 스토리지 정책은?", "VM 스토리지 정책 목록", "스토리지 정책 준수 여부 알려줘", "show the storage policies"):
            with self.subTest(q=q):
                self.assertEqual(suggest.subject_of(request=q), "policy")

    def test_a_datastore_sentence_is_still_a_datastore(self):
        self.assertEqual(suggest.subject_of(request="스토리지 여유 공간 알려줘"), "datastore")
        self.assertEqual(suggest.subject_of(used={"path": "/api/vcenter/datastore"}), "datastore")

    def test_the_offers_are_about_policies(self):
        out = suggest.fill_to_two(["나머지 보여줘"], subject="policy", korean=True, request="현재 스토리지 정책은?")
        self.assertEqual(out, ["나머지 보여줘", "스토리지 정책 생성 방법"])
        out = suggest.fill_to_two([], subject="policy", korean=True, request="스토리지 정책 생성 방법")
        self.assertEqual(out[0], "기본 스토리지 정책 변경 방법")
        self.assertNotIn("데이터스토어 목록 보여줘", out)

    def test_each_offer_opens_the_page_it_names(self):
        # #482 admin QA (fifth), F4: "스토리지 정책 준수 여부 확인 방법" opened "Define a Storage Policy" (p.2939). Whatever the stock
        # offers is asked of a manual that holds the two pages, and the first page found is the one the offer names.
        import io
        import shutil
        import tarfile
        import tempfile
        from vcenter_mcp.kb import KnowledgeBase
        pages = {
            "vcf91-storage-policies.html": (
                "<html><head><title>Storage Policies</title></head><body>"
                "<h2>Define a Storage Policy for vSAN Using vSphere Client (p.2939)</h2><p>Create a storage policy for vSAN: define the rule "
                "sets, the placement and the failures to tolerate.</p>"
                "<h2>Change the Default Storage Policy for vSAN Datastores (p.2941)</h2><p>Change the default storage policy of the vSAN "
                "datastore: select the datastore and edit the default policy.</p></body></html>")}
        for n in range(200):
            pages[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore note {n}</title></head><body><h2>Datastore note {n}</h2>"
                                          f"<p>Review datastore {n} capacity.</p></body></html>")
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with tarfile.open(os.path.join(root, "kb.tar"), "w") as archive:
            for name, body in pages.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        kb = KnowledgeBase(source=root, min_score=0.5).load()
        wanted = {"스토리지 정책 생성 방법": "Define a Storage Policy", "기본 스토리지 정책 변경 방법": "Change the Default Storage Policy"}
        for offer in suggest.FALLBACK_QUESTIONS["policy"][0]:
            with self.subTest(offer=offer):
                top = kb.search(offer, limit=1)[0][0]
                self.assertTrue(top.heading.startswith(wanted[offer]), top.heading)


class TestTheAnswerOffersThem(unittest.TestCase):

    def test_no_datastore_offer_under_the_policy_list(self):
        for q in ("현재 스토리지 정책은?", "VM Storage Policies 보여줘", "스토리지 정책 준수 여부 알려줘"):
            with self.subTest(q=q):
                offers = policies.ask(q).get("next") or []
                self.assertNotIn("데이터스토어 목록 보여줘", offers)
                self.assertIn("스토리지 정책 생성 방법", offers)


if __name__ == "__main__":
    unittest.main()
