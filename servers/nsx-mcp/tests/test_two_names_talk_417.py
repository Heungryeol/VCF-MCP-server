"""#417 (note on #424): "sc-fill01 과 sc-mig01 ping 이 안 돼" -- two names, no word "VM" -- read as a document question.

#424 sends two VMs that cannot talk to dfw_between, but only when the sentence says "VM". Without the word, routing cannot
tell two VMs from two hosts ("esx08 과 esx09 연결이 안 돼", A's review of #398), so the names are taken as VMs only when
nothing says otherwise: a narrower talk word (통신, ping, 핑, 접속, 막혀), no word for the infrastructure, and no name
shaped like a host, a cluster, a manager or a switch.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_two_names_talk_417
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp.routes import match_route                    # noqa: E402
import test_dfw_between as T                              # noqa: E402

TWO_NAMES = (
    "sc-fill01 과 sc-mig01 ping 이 안 돼",
    "web-01 과 db-01 통신 확인해줘",
    "web-01 이랑 db-01 접속이 막혀",
    "web-01 과 db-01 핑 안 돼",
    "sc-fill01 과 sc-mig01 통신에 문제가 있는지 확인해봐",
    "web-01 과 db-01 이 서로 통신이 되는지",
)

NOT_TWO_VMS = (
    # two hosts, a FQDN, clusters, managers: not VMs
    "esx08 과 esx09 연결이 안 돼 원인",
    "esx08 과 esx09 통신 확인해줘",
    "esx08.rainbow.lab 과 esx09.rainbow.lab ping 안 돼",
    "ks-mgmt-cl01 과 ks-mgmt-cl02 통신 확인",
    "nsx-mgr-01 과 vc-01 통신 확인",
    "web-01 과 esx08 통신 확인",
    "web-01 과 db-01 호스트 통신 확인",
    "web-01 과 db-01 포트 통신 확인",
    # a talk word that is not about the two talking
    "web-01 과 db-01 연결 확인해줘",
    "web-01 과 db-01 트래픽 차단",
    # another question's own word
    "web-01 과 db-01 통신 로그",
    "web-01 과 db-01 통신 방법",
    "web-01 과 db-01 통신 CPU",
    # one name, an address, no name
    "web-01 이 10.10.0.5 와 ping 안 돼",
    "vCenter 와 NSX 통신 확인",
)


def key(sentence):
    route = match_route(sentence)
    return route.key if route else None


class TestTwoNamesWithoutTheWordVm(unittest.TestCase):

    def test_two_names_that_cannot_talk_go_to_the_firewall_read(self):
        for s in TWO_NAMES:
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")

    def test_the_answer_reads_the_two(self):
        out = T.ask(T.service(T.ManyGroups()), "web-01 과 db-01 ping 이 안 돼")
        self.assertEqual(out["used"]["query"], "dfw_between", out)

    def test_hosts_clusters_and_other_questions_keep_their_route(self):
        for s in NOT_TWO_VMS:
            with self.subTest(s=s):
                self.assertNotEqual(key(s), "dfw_between")

    def test_a_vm_word_still_takes_what_it_took(self):
        # #424's rule is unchanged: with "VM" the narrower talk word is not needed
        for s in ("web-01 VM 과 db-01 VM 연결 확인해줘", "web-01 VM 과 db-01 VM 이 ping 안 돼"):
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")


if __name__ == "__main__":
    unittest.main()
