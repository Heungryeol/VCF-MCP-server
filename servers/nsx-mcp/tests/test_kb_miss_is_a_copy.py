"""#326 (NSX side): a KB miss is a copy of NOT_FOUND, not NOT_FOUND itself (the vCenter test of the same name has the story).

`missed = dict(NOT_FOUND)` copies the top level only, so `missed["used"]` and `missed["data"]` were the
module's own. Nothing wrote into them yet, but the miss path reads and writes `used` (_kb_miss_handoff,
the follow-up answers), and the first caller to decorate one would have changed every miss after it.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp import kb as K                                     # noqa: E402
from nsx_mcp.kb import EXTERNAL, NOT_FOUND, fresh               # noqa: E402

SRC = os.path.join(os.path.dirname(__file__), "..", "src", "nsx_mcp")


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
