"""#655 K-17 (#552 2-5): the section "나머지 보여줘" opens next was offered again by its name.

Under KB 376425 the chips were "나머지 보여줘" and "KB 376425 Issue/Introduction 보여줘" -- both open Issue/Introduction.
Run against the vCenter bundle, the way kb_line.py builds the service: the defect only shows with real articles.
"""
import asyncio
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KBDIR = os.path.join(REPO, "kb", "vcenter")


def service():
    import demo_dryrun
    from vcenter_mcp.config import Config
    from vcenter_mcp.spec_index import ApiIndex
    from vcenter_mcp.tools import ToolService
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                    lean_tools=True, turn_memory="none", kb_source=KBDIR, kb_response_chars=2400, kb_translate="all")
    svc = ToolService(config, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestTheRestIsNotOfferedTwice(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.svc = service()

    def chips(self, q):
        return asyncio.run(self.svc.query(request=q, limit=20)).get("next") or []

    def test_the_section_the_rest_opens_has_no_chip_of_its_own(self):
        for q, following in (("vCLS VM 이 없어졌어", "Issue/Introduction"), ("KB 318352", "Resolution"),
                             ("vCenter 인증서 교체 방법", "Replace Expired Certificates")):
            with self.subTest(q=q):
                chips = self.chips(q)
                self.assertIn("나머지 보여줘", chips)
                self.assertFalse([c for c in chips if re.search(rf"\b{re.escape(following)} 보여줘$", c)], chips)
                # The room goes to another section or the summary: still two chips at least.
                self.assertGreaterEqual(len(chips), 2, chips)


if __name__ == "__main__":
    unittest.main()
