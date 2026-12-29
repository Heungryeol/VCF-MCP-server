""""esx08 말고 업링크" 가 esx08 의 업링크만 답하던 것 (wave 4 of 12-28)."""
import asyncio
import unittest

import demo_dryrun as D
from test_period_scope_1195 import head
from vcenter_mcp import uplinks


def talk(*turns, limit=5):
    async def go():
        svc = D.build(60000)
        return [await svc.query(request=q, limit=limit) for q in turns]
    return asyncio.run(go())


def table(out):
    return str(out["data"]["table"])


class TestUplinksOfTheOthers(unittest.TestCase):
    def test_the_host_is_left_out(self):
        for q in ("esx08 말고 업링크", "esx08 제외한 업링크", "esx08 빼고 업링크 보여줘", "esx08 이외 업링크", "업링크 esx08 빼고 보여줘", "esx08 업링크 말고 전체 업링크", "esx08 말고 다른 호스트 업링크", "uplinks except esx08"):
            out = talk(q, limit=50)[0]
            self.assertNotIn("esx08", table(out), q)
            self.assertIn("esx09", table(out), q)
            self.assertIn("esx08 은(는) 뺐습니다", head(out), q)

    def test_another_in_its_place_and_none_by_the_name(self):
        self.assertNotRegex(table(talk("esx08 말고 esx09 업링크", limit=50)[0]), "esx08|esx10|esx11")
        self.assertIn("빼지 못한 이름: esx99", head(talk("esx99 말고 업링크")[0]))

    def test_the_next_page(self):
        out = talk("esx08 말고 업링크", "나머지", limit=3)[1]
        self.assertNotIn("esx08", table(out))

    def test_other_sentences(self):
        for q in ("esx08 업링크", "esx08 말고도 업링크", "esx08 외부 연결 업링크", "vmnic0 말고 업링크", "업링크 보여줘"):
            self.assertEqual(uplinks.left_out(q), [], q)
    def test_the_other_hosts_are_no_next_page(self):
        want = table(talk("esx08 말고 업링크", limit=50)[0])
        for q in ("esx08 를 뺀 나머지 호스트 업링크", "esx08 빼고 나머지 호스트 업링크", "esx08 제외 나머지 호스트 업링크", "esx08 외 나머지 호스트 업링크", "esx08 이 아닌 나머지 호스트 업링크", "esx08 이외의 나머지 호스트 스위치 포트", "esx08 말고 나머지 업링크"):
            for before in ((), ("VM 목록",), ("업링크 보여줘",)):
                self.assertEqual(table(talk(*before, q, limit=50)[-1]), want, (before, q))
        self.assertNotRegex(table(talk("esx08, esx09 빼고 나머지 호스트 업링크", limit=50)[0]), "esx08|esx09")
        self.assertNotIn("esx08", table(talk("esx08 빼고 나머지 호스트 업링크", "나머지", limit=3)[1]))
        for q in ("나머지", "나머지 업링크", "esx08 빼고 나머지 VM", "esx08 업링크 나머지"):
            self.assertEqual(uplinks.of_the_rest(q), "", q)


if __name__ == "__main__":
    unittest.main()
