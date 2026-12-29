""""이 클러스터 호스트 정보" 가 이름으로 물을 때와 다른 표이던 것 (T-09) (wave 4 of 12-28)."""
import asyncio
import unittest

from test_cluster_names_1226 import build as clusters
from test_period_scope_1195 import head


class TestTheHostsOfThisCluster(unittest.TestCase):
    """T-09."""
    def test_one_table(self):
        async def go(*turns):
            svc = clusters()
            for q in turns:
                out = await svc.query(request=q)
            return out
        want = asyncio.run(go("ks-mgmt-cl01 호스트 정보"))
        for q in ("이 클러스터 호스트 정보", "이 클러스터의 호스트 정보"):
            self.assertEqual(head(asyncio.run(go("ks-mgmt-cl01 호스트 목록", q))), head(want), q)
        self.assertEqual(asyncio.run(go("ks-mgmt-cl01 호스트 정보", "이 클러스터 호스트 목록"))["used"]["query"], "cluster_hosts")
    def test_the_other_table_as_it_was(self):
        """What asks for the builds goes in the sentence it always did, with "클러스터" in it: without it the first line was another."""
        async def sent(q):
            svc, seen = clusters(), []
            real = svc._hosts_of_a_cluster

            async def spy(request, name, limit):
                seen.append(request)
                return await real(request, name, limit)
            await svc.query(request="ks-mgmt-cl01 호스트 정보")
            svc._hosts_of_a_cluster = spy
            await svc.query(request=q)
            return seen
        for q in ("이 클러스터 호스트 목록", "이 클러스터 호스트 버전"):
            self.assertIn(q.replace("이 클러스터", "ks-mgmt-cl01 클러스터"), asyncio.run(sent(q)), q)
        self.assertIn("ks-mgmt-cl01 호스트 정보", asyncio.run(sent("이 클러스터 호스트 정보")))


if __name__ == "__main__":
    unittest.main()
