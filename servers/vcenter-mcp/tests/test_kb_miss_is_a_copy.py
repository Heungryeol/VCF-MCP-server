"""#326: a KB miss is a copy of NOT_FOUND, not NOT_FOUND itself.

`missed = dict(NOT_FOUND)` copies the top level only, so `missed["used"]` and `missed["data"]` were the
module's own. Nothing wrote into them yet, but the miss path reads and writes `used` (_kb_miss_handoff,
the follow-up answers), and the first caller to decorate one would have changed every miss after it.
"""
import asyncio
import io
import os
import re
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp import kb as K                                 # noqa: E402
from vcenter_mcp.kb import EXTERNAL, NOT_FOUND, KnowledgeBase, fresh  # noqa: E402

SRC = os.path.join(os.path.dirname(__file__), "..", "src", "vcenter_mcp")
DOCS = {"kb-9001.md": ("# Arista 7050SX2-72Q power specifications\n\n## Power\nThe 7050SX2-72Q switch "
                       "power supply draws 400 W.\n")}
ASK = "VMware Tools 를 왜 올려야 해?"


class TestFresh(unittest.TestCase):
    def test_a_copy_says_the_same_and_shares_nothing(self):
        for template in (NOT_FOUND, EXTERNAL):
            copy = fresh(template)
            self.assertEqual(copy, template)
            self.assertIsNot(copy["used"], template["used"])
            self.assertIsNot(copy["data"], template["data"])

    def test_decorating_a_copy_leaves_the_template_alone(self):
        before = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
                  for k, v in NOT_FOUND.items()}
        copy = fresh(NOT_FOUND)
        copy["used"]["follow_up_of"] = "x"
        copy["data"].append({"row": 1})
        copy["headline"] = "other"
        self.assertEqual(NOT_FOUND, before)


class TestTheServerMiss(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "kb-public.tar"), "w") as tar:
            for name, text in DOCS.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        self.svc = demo_dryrun.build(cap=2800)
        self.svc.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.before = {k: v for k, v in NOT_FOUND.items()}
        self.used_before = dict(NOT_FOUND["used"])

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def ask(self):
        return asyncio.run(self.svc.query(request=ASK, limit=15))

    def test_the_question_is_a_miss(self):
        first = self.ask()
        self.assertEqual(first.get("headline"), NOT_FOUND["headline"], first)

    def test_a_miss_decorated_by_one_turn_does_not_reach_the_next(self):
        first = self.ask()
        first["used"]["follow_up_of"] = "an earlier turn"
        first["data"].append({"row": 1})
        second = self.ask()
        self.assertNotIn("follow_up_of", second["used"])
        self.assertEqual(second["data"], [])
        self.assertEqual(NOT_FOUND["used"], self.used_before)
        self.assertEqual(NOT_FOUND["data"], [])
        self.assertEqual(NOT_FOUND, self.before)


class TestNoShallowCopyIsLeft(unittest.TestCase):
    def test_the_miss_and_the_hand_over_are_never_copied_with_dict(self):
        pattern = re.compile(r"\bdict\(\s*(?:KB_)?(?:NOT_FOUND|EXTERNAL)\s*\)")
        bad = []
        for name in sorted(os.listdir(SRC)):
            if name.endswith(".py"):
                with open(os.path.join(SRC, name), encoding="utf-8") as f:
                    for n, line in enumerate(f, 1):
                        if pattern.search(line):
                            bad.append(f"{name}:{n}")
        self.assertEqual(bad, [], "use kb.fresh(...): a shallow copy shares `used` and `data`")

    def test_the_helper_is_in_the_shared_kb_module(self):
        self.assertTrue(callable(K.fresh))


if __name__ == "__main__":
    unittest.main()
