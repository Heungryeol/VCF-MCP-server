"""#830 G-43: "ks-mgmt-cl01 vSAN looks fine, why red?" answered with the vSAN object the user called healthy.
The English said-fine forms ("vSAN looks/is fine") after vSAN or a named vSAN cluster now leave the name itself as the target; the
Korean ones beyond main's "vSAN 은 정상인데" stay main's (they also took "정상 아님"·"정상이었는데"·"정상인지", review Q832-1).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vsan_said_fine_830
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp.tools import ToolService            # noqa: E402

FINE = ("ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데", "ks-mgmt-cl01 vSAN looks fine 인데 왜 RED야", "ks-mgmt-cl01 vSAN is fine but why RED",
        "ks-mgmt-cl01 vSAN cluster is fine but why RED", "vSAN ks-mgmt-cl01 looks fine but why RED", "vSAN 클러스터 (ks-mgmt-cl01) is fine, why red",
        "ks-mgmt-cl01 vSAN health looks ok, why red", "ks-mgmt-cl01 vSAN 때문에 왜 RED야?", "ks-mgmt-cl01 vSAN 이 문제야 왜 RED")
THE_VSAN_OBJECT = ("ks-mgmt-cl01 vSAN 클러스터가 문제야 왜 RED", "ks-mgmt-cl01 vSAN 이슈 왜 RED", "vSAN 클러스터 (ks-mgmt-cl01) 왜 RED야",
                   "vSAN 클러스터 (ks-mgmt-cl01) 문제야 왜 RED", "vSAN 클러스터 (ks-mgmt-cl01) 가 왜 RED야", "ks-mgmt-cl01 의 vSAN 이 왜 RED야",
                   "ks-mgmt-cl01(vSAN) 왜 노란색이야", "vSAN ks-mgmt-cl01 왜 RED야", "ks-mgmt-cl01 vSAN 클러스터 왜 RED야",
                   "ks-mgmt-cl01 vSAN 클러스터 상태 왜 RED야", "ks-mgmt-cl01 vSAN health 왜 빨간색이야", "ks-mgmt-cl01 vSAN 클러스터 상태가 이상해 왜 RED",
                   # #832 review Q832-1: said not fine, said fine before, asked whether fine -- the vSAN object, as on main.
                   "ks-mgmt-cl01 vSAN 상태 정상 아니야 왜 RED", "vSAN 클러스터 (ks-mgmt-cl01) 정상 아님 왜 빨간색",
                   "ks-mgmt-cl01 vSAN 클러스터는 정상이었는데 왜 RED 가 됐어", "vSAN 클러스터 (ks-mgmt-cl01) 정상인지 확인해줘 왜 RED야",
                   "ks-mgmt-cl01 vSAN 클러스터 초록색에서 빨간색으로 왜 됐어", "vSAN ks-mgmt-cl01 괜찮아? 왜 빨간색이야",
                   "ks-mgmt-cl01 vSAN 클러스터가 정상이 아니라서", "vSAN 클러스터 (ks-mgmt-cl01) 가 정상이 아니야", "ks-mgmt-cl01 vSAN is not fine",
                   "ks-mgmt-cl01 vSAN health 가 정상이 아닌데 왜 RED")
# Korean said-fine forms other than main's are a known limit (#832 review Q832-1): main's reading, the vSAN object.
KNOWN_LIMIT = ("ks-mgmt-cl01 vSAN 클러스터는 정상인데 왜 RED야", "ks-mgmt-cl01 vSAN health 는 정상인데 왜 RED야",
               "ks-mgmt-cl01 vSAN 상태는 정상인데 왜 빨간색이야", "vSAN 클러스터 (ks-mgmt-cl01) 는 정상인데 왜 RED야")


class TheVsanTheUserCalledHealthyIsNotTheTarget(unittest.TestCase):

    def test_said_fine(self):
        for q in FINE:
            with self.subTest(q=q):
                self.assertFalse(ToolService._names_the_vsan_object(ToolService, q, "ks-mgmt-cl01"))

    def test_still_the_vsan_object(self):
        for q in THE_VSAN_OBJECT + KNOWN_LIMIT:
            with self.subTest(q=q):
                self.assertTrue(ToolService._names_the_vsan_object(ToolService, q, "ks-mgmt-cl01"))


if __name__ == "__main__":
    unittest.main()
