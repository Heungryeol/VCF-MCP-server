"""English document words count only where a word starts (159, 12-01).

Once #874 let users ask in English, "show the VM list" answered from KB 341568: the substring "how" sits
inside "show", so every English "show the ..." list question looked like a how-to. "show me ..." escaped only
because "show me" is a weak live word.
"""
import unittest

from vcenter_mcp.kb import wants_kb


class TestEnglishDocWords(unittest.TestCase):
    def test_a_show_sentence_is_not_a_how_to(self):
        for q in ("show the VM list", "show VM list", "show the VMs", "show the datastore list", "show the cluster list",
                  "show the host list", "show the segment list", "show segments", "show the edge nodes",
                  "show the firewall rules", "show the T0 gateways", "Show the VM list", "showing the VM list"):
            with self.subTest(q=q):
                self.assertFalse(wants_kb(q))

    def test_a_document_only_word_inside_a_name_is_not_one(self):
        # #877 review P3: rung 10 takes the same boundary -- "outline" inside a VM name is no request for an outline.
        self.assertFalse(wants_kb("show the vmoutline VM"))
        self.assertFalse(wants_kb("show the snapoutline01 VM list"))

    def test_a_real_english_how_to_or_document_word_still_is(self):
        for q in ("how to create a VM", "How do I add a host", "show how to configure a segment",
                  "VM list troubleshooting guide", "why is the VM list empty", "vMotion compatibility requirements",
                  "table of contents of the vSAN guide",
                  # #877 review P1: a negating prefix is part of the document word.
                  "EVC incompatible host", "VM hardware version incompatible", "unsupported CPU for ESX 9",
                  "unsupported hardware for ESXi 9", "unresolved known issues vCenter 9", "vSAN controller incompatible with HCL"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q))


if __name__ == "__main__":
    unittest.main()
