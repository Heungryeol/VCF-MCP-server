"""158, 12-28: the load balancer tables at the 1,500-character cap. A 795-character note left three rows a page, `_dropped`
was written under the table, "멤버 165개" was followed by "전체 166개 중", and "로드밸런서 서비스 상태" had no status column.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_lb_pages_1228
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.query import _lb_keep                        # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

NAMES = ["auto-attach-metrics-service_8443_TCP", "capi-controller-manager-metrics-service_9844_TCP",
         "capi-kubeadm-bootstrap-controller-manager-metrics-service_9845_TCP", "capi-kubeadm-bootstrap-webhook-service_443_TCP"]


def _name(i):
    return NAMES[i % 4] + (f"-{i}" if i > 3 else "")


# The lab's: 100 virtual servers of a Supervisor on 100 pools, one of them with no member listed.
VSERVERS = [{"id": f"v{i}", "display_name": _name(i), "ip_address": f"172.29.15.{i}", "ports": ["8443"], "enabled": True,
             "pool_path": f"/infra/lb-pools/p{i}", "application_profile_path": "/infra/lb-app-profiles/default-tcp-lb-app-profile",
             "lb_service_path": "/infra/lb-services/lb-prod", "path": f"/infra/lb-virtual-servers/v{i}"} for i in range(100)]
POOLS = [{"id": f"p{i}", "display_name": _name(i), "algorithm": "WEIGHTED_ROUND_ROBIN", "path": f"/infra/lb-pools/p{i}",
          "active_monitor_paths": ["/infra/lb-monitor-profiles/default-tcp-lb-monitor"],
          "members": [] if i == 50 else [{"ip_address": f"172.30.{j}.{i}", "port": "9844", "admin_state": "ENABLED"}
                                         for j in range(1 + (i % 3 != 0))]} for i in range(100)]
STATUS = {"lb-prod": {"results": [{"virtual_servers": [{"virtual_server_path": v["path"], "status": "UP"} for v in VSERVERS],
                                   "pools": [{"pool_path": p["path"], "status": "UP"} for p in POOLS]}]}}


class TestLbPages(unittest.TestCase):

    def talk(self, *questions, pools=None, **kw):
        with mock.patch.object(demo_dryrun, "LB_VSERVERS", VSERVERS), \
                mock.patch.object(demo_dryrun, "LB_POOLS", POOLS if pools is None else pools), \
                mock.patch.object(demo_dryrun, "LB_SERVICE_STATUS", STATUS):
            svc = demo_dryrun.build(1500)
            return [slim_result(asyncio.run(svc.query(request=q, limit=15, **kw))) for q in questions]

    def rows(self, out):
        return out["data"]["table"].split("\n")[2:]

    def test_the_status_asked_for_stays_on_every_page(self):
        for out in self.talk("로드밸런서 서비스 상태 알려줘", "나머지 보여줘", "나머지 보여줘"):
            self.assertEqual(out["data"]["columns"], ["name", "vip", "status"])
            self.assertTrue(all(r.endswith("| UP |") for r in self.rows(out)))
            self.assertGreaterEqual(len(self.rows(out)), 5)
            self.assertLessEqual(wire_len(out), 1500)

    def test_a_named_column_stays(self):
        for q, held in (("LB 풀이랑 모니터 설정 추출", {"pool", "monitor"}), ("LB 프로파일 보여줘", {"profile"})):
            self.assertLessEqual(held, set(self.talk(q)[0]["data"]["columns"]), q)

    def test_a_plain_list_is_cut_as_before(self):
        for q in ("LB 구성 보여줘", "LB 모니터링 구성 보여줘"):
            self.assertEqual(self.talk(q)[0]["data"]["columns"], ["name", "vip"], q)

    def test_columns_that_were_chosen_are_cut_from_the_right(self):
        out, = self.talk("로드밸런서 서비스 상태 알려줘", select="name,lb_service,pool,monitor,status")
        self.assertEqual(out["data"]["columns"][:2], ["name", "lb_service"])

    def test_only_the_asked_state_is_held(self):
        self.assertEqual(_lb_keep("LB 구성 보여줘", ["name", "vip", "status"]), ())
        self.assertEqual(_lb_keep("LB 상태 보여줘", ["name", "vip", "status"]), ("name", "vip", "status"))

    def test_no_page_shows_the_dropped_columns(self):
        for q in ("로드밸런서 서비스 상태 알려줘", "로드밸런서 가상 서버와 풀 멤버 목록 보여줘", "LB 풀 멤버 상태 보여줘", "LB 구성 보여줘"):
            for out in self.talk(q, "나머지 보여줘"):
                self.assertNotIn("_dropped", out["data"], q)

    def test_the_member_count_and_the_rows_agree(self):
        first, rest = self.talk("로드밸런서 가상 서버와 풀 멤버 목록 보여줘", "나머지 보여줘")
        members = sum(len(p["members"]) for p in POOLS)
        self.assertIn(f"멤버 {members}개 ·", first["headline"])
        self.assertIn(f"표는 {members + 1}행(멤버를 따로 적지 않은 풀 1개 포함)", first["headline"])
        self.assertIn(f"전체 {members + 1}개 중", rest["headline"])
        self.assertGreaterEqual(len(self.rows(first)), 4)
        # The second page starts at the row after the first page's last one.
        flat = [(_name(i), f"{m['ip_address']}:{m['port']}") for i, p in enumerate(POOLS) for m in p["members"]]
        pool, member = flat[len(self.rows(first))]
        self.assertTrue(self.rows(rest)[0].startswith(f"| {pool} | {member} |"), self.rows(rest)[0])

    def test_when_every_row_is_a_member_nothing_is_added(self):
        first, rest = self.talk("LB 풀 멤버 보여줘", "나머지 보여줘", pools=[p for p in POOLS if p["members"]])
        self.assertNotIn("행", first["headline"])
        self.assertIn(f"멤버 {sum(len(p['members']) for p in POOLS)}개 ·", first["headline"])
        self.assertIn(f"전체 {sum(len(p['members']) for p in POOLS)}개 중", rest["headline"])


if __name__ == "__main__":
    unittest.main()
