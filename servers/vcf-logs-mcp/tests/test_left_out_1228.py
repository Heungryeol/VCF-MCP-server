"""What a log question leaves out, and two hosts named side by side (12-28 sweep of 135 sentences).

"esx08 빼고 오류 로그" read esx08 and nothing else; "esx08 말고 esx09 로그" was esx08's; "hostd 로그 제외하고 에러 로그" was hostd's lines alone;
"esx08 이랑 esx09 오류 로그" was esx08's with no word of esx09.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_left_out_1228
"""
import json
import time
import unittest

import test_logs as T
from logs_mcp import leftout

LINES = [T.line("esx08.rainbow.lab", "hostd: something failed error eight", 30), T.line("esx09.rainbow.lab", "vmkernel: a task failed error nine", 25),
         T.line("esx10.rainbow.lab", "vpxa: a call failed error ten", 20), T.line("esx1.rainbow.lab", "vobd: a link failed error one", 15)]


class TooWide(T.FakeClient):
    """A store that reads a must_not on the host as every line (the first lab's must_not trouble)."""
    async def search(self, body):
        if "hostname" in json.dumps(body["query"]["bool"].get("must_not", [])):
            return {"events": {"hits": [], "total": 0}}
        return await super().search(body)


def ask(q, client=None, **kw):
    return T.run(T.service(client or T.KeywordClient(lines=LINES)).query(q, **kw))["reply"]


def said(reply):
    return {n for n in ("eight", "nine", "ten", "one") if f"error {n}" in reply}


class TestAHostLeftOut(unittest.TestCase):
    def test_all_of_them_said_in_a_word(self):
        """"esx08 esx09 다 빼고" showed esx08, the one turned down (QA q6)."""
        for q in ("esx08 esx09 다 빼고 오류 로그", "esx08 esx09 둘 다 빼고 오류 로그", "esx08 이랑 esx09 둘 모두 제외하고 오류 로그", "esx08 esx09 두 대 빼고 오류 로그", "esx08, esx09 두 호스트 모두 제외하고 오류 로그",
                  "esx08 esx09 모두 빼고 오류 로그", "esx08 esx09 전부 말고 오류 로그", "esx08 esx09 둘만 빼고 오류 로그", "esx08 esx09 빼고 다 보여줘 오류 로그", "error logs except both esx08 and esx09"):
            self.assertEqual(said(ask(q)), {"ten", "one"}, q)
        for q in ("esx08 esx09 esx10 셋 다 빼고 오류 로그", "esx08 esx09 esx10 세 대 제외하고 오류 로그"):
            self.assertEqual(said(ask(q)), {"one"}, q)
        for q in ("esx08 하나만 빼고 오류 로그", "esx08 한 대만 빼고 오류 로그"):
            self.assertEqual(said(ask(q)), {"nine", "ten", "one"}, q)
        for q in ("esx08 esx09 둘 다 오류 로그", "esx08 esx09 오류 로그 모두 보여줘"):
            self.assertEqual(said(ask(q)), {"eight", "nine"}, q)
        self.assertEqual(leftout.left_out("esx08 esx09 esx10 두 대 빼고 오류 로그")[0], ())           # which two is not said
        self.assertEqual(leftout.left_out("esx08 esx09 둘 다 빼지 말고 오류 로그")[0], ())

    def test_the_others_are_read(self):
        for q in ("esx08 빼고 오류 로그", "esx08 제외한 에러 로그", "esx08 말고 다른 호스트 에러 로그", "esx08 외 호스트 에러 로그", "esx08 서버를 제외하고 지난 1시간 에러 로그",
                  "esx08.rainbow.lab 빼고 에러 로그", "error logs except esx08", "errors excluding esx08", "esx08만 빼고 오류 로그 보여줘", "esx08 빼고 로그 보여줘"):
            out = ask(q)
            self.assertEqual(said(out), {"nine", "ten", "one"}, (q, out))
            self.assertIn("을(를) 뺀 전체 호스트", out.split("\n")[0])
        self.assertEqual(said(ask("esx08, esx09 빼고 오류 로그")), {"ten", "one"})
        self.assertEqual(said(ask("esx1 빼고 에러 로그")), {"eight", "nine", "ten"})                # not esx10
        self.assertEqual(said(ask("esx08 빼고 에러 로그", name="esx08")), {"nine", "ten", "one"})   # the model lifts the name

    def test_two_joined_by_a_blank(self):
        for q in ("esx08 esx09 빼고 오류 로그", "esx08 esx09 둘 다 빼고 오류 로그", "esx08 esx09 모두 제외하고 오류 로그", "esx08 esx09 제외하고 로그 보여줘", "esx08 esx09 서버 빼고 에러 로그", "error logs except esx08 esx09", "지난 1시간 esx08 esx09 말고 다른 호스트 에러 로그"):
            self.assertEqual(said(ask(q)), {"ten", "one"}, q)
        self.assertEqual(said(ask("esx08 esx09 빼고 오류 로그", name="esx08")), {"ten", "one"})
        self.assertEqual(said(ask("esx08, esx09 esx10 빼고 오류 로그")), {"one"})
        self.assertEqual(said(ask("esx08 esx09 말고 esx10 로그")), {"ten"})
        self.assertEqual(said(ask("ks-mgmt-cl01 esx08 빼고 오류 로그")), {"nine"})                     # the cluster stays
        self.assertEqual(leftout.left_out("esx08 로그에서 esx09 빼고"), (("esx09",), "esx08 로그에서"))

    def test_the_one_asked_instead(self):
        for q in ("esx08 말고 esx09 로그", "esx08 말고 esx09 에러 로그", "esx08 빼고 esx09 오류 로그"):
            self.assertEqual(said(ask(q)), {"nine"}, q)

    def test_a_cluster_without_one_of_its_hosts(self):
        for q in ("esx08 빼고 ks-mgmt-cl01 클러스터 로그 오류", "ks-mgmt-cl01 클러스터에서 esx08 빼고 오류 로그"):
            out = ask(q)
            self.assertEqual(said(out), {"nine"}, (q, out))
            self.assertIn("(esx08 은(는) 뺌, left out)", out)
        out = ask("esx08, esx09 빼고 ks-mgmt-cl01 클러스터 로그 오류")
        self.assertEqual(said(out), set())
        self.assertIn("읽을 호스트가 없음(no host left to read)", out)
        self.assertEqual(said(ask("ks-mgmt-cl01 클러스터 로그 오류")), {"eight", "nine"})

    def test_the_counts_are_without_it(self):
        self.assertIn("전체 3줄 중", ask("esx08 빼고 오류 로그"))                                    # the store's own total

    def test_a_store_that_ignores_the_exclusion(self):
        class Ignores(T.KeywordClient):
            async def search(self, body):
                body["query"]["bool"].pop("must_not", None)
                return await super().search(body)
        for q in ("esx08 빼고 오류 로그", "esx08 빼고 로그 보여줘"):
            self.assertEqual(said(ask(q, client=Ignores(lines=LINES))), {"nine", "ten", "one"}, q)

    def test_a_count_not_read_is_not_silence(self):
        svc = T.service(T.FakeClient(fail="search"))
        self.assertEqual(T.run(svc._silent(0, 1, ["esx08", "esx09"])), [])

    def test_nothing_is_left_for_the_next_question(self):
        ask("esx08 빼고 오류 로그")
        self.assertEqual(leftout.EXCLUDED.get(), ())
        self.assertIn("eight", said(ask("지난 1시간 오류 로그")))

    def test_other_sentences_are_as_they_were(self):
        for q in ("esx08 외에도 오류 로그", "esx08 말고도 오류 나는 호스트", "esx08 제외하지 말고 오류 로그", "esx08 빼지 말고 오류 로그", "esx08 빼고 교체한 서버 로그",
                  "esx08 오류 로그", "어제 말고 오늘 에러 로그", "esx08 에러 로그에서 비밀번호는 빼고 정리한 보고서", "간밤 빼고 에러 로그", ""):
            self.assertEqual(leftout.left_out(q), ((), q))

    def test_no_line_is_no_word_that_there_is_none(self):
        self.assertIn("그 호스트를 뺀 줄 0줄 -- 빼지 않으면 이 기간 4줄.", ask("esx08 빼고 오류 로그", client=TooWide(lines=LINES)))

    def test_a_failed_search_is_said_so(self):
        out = T.run(T.service(T.FakeClient(fail="search")).query("esx08 빼고 오류 로그"))
        self.assertEqual(out.get("error"), "search")
        self.assertEqual(leftout.EXCLUDED.get(), ())


class TestTwoHosts(unittest.TestCase):
    def test_both_are_read(self):
        for q in ("esx08 이랑 esx09 오류 로그", "esx08, esx09 에러 로그", "esx08과 esx09 에러 로그 비교", "esx08 및 esx09 로그 보여줘", "esx08 and esx09 errors", "esx08 esx09 오류 로그", "지난 1시간 esx08 esx09 로그 보여줘"):
            self.assertEqual(said(ask(q)), {"eight", "nine"}, q)
        self.assertEqual(said(ask("esx1 과 esx08 오류 로그")), {"one", "eight"})

    def test_one_that_sent_nothing_is_said(self):
        out = ask("esx08 과 esx99 에러 로그")
        self.assertTrue(out.startswith("'esx99' 은(는) 이 답에 없음(not read); 'esx99' 이름으로 이 기간 받은 로그 0줄."), out)
        self.assertEqual(said(out), {"eight"})
        out = ask("esx08, esx09, esx99 에러 로그")
        self.assertTrue(out.startswith("'esx99' 이름으로 이 기간 받은 로그 0줄"), out)
        self.assertEqual(said(out), {"eight", "nine"})

    def test_not_read_as_two(self):
        for q in ("esx08 과 esx09 사이 통신 오류 로그", "esx08 오류 로그", "esx08 말고 esx09 로그", "esx08 slot-3 에러 로그", "esx08 10.0.0.5 에러 로그", "esx08 esx09 사이 통신 오류 로그", "esx08 esx08.rainbow.lab 로그", "vMotion 과 NTP 로그", "esx08 과 vmnic0 오류 로그",
                  "esx08, esx09 가 아닌 호스트 로그"):
            self.assertEqual(leftout.together(q), [], q)


class TestTheOtherTwoTools(unittest.TestCase):
    def tool(self, tool, q, client=None, **kw):
        return T.run(getattr(T.service(client or T.KeywordClient(lines=LINES)), tool)(q, **kw))

    def test_a_cause_without_a_host(self):
        for q, kw in (("esx08 빼고 장애 원인", {}), ("esx08 제외하고 가장 심각한 알림 원인", {}), ("esx08 빼고 알림 원인 로그 분석해줘", {"name": "esx08"})):
            out = self.tool("incident", q, **kw)["reply"]
            self.assertTrue(out.startswith("esx08 은(는) 빼고 고름(left out). "), (q, out))
            self.assertNotIn("GPU is not responding", out, q)
            self.assertEqual(said(out), set(), q)
        out = self.tool("incident", "esx10 빼고 장애 원인")["reply"]
        self.assertIn("GPU is not responding", out)
        self.assertEqual(said(self.tool("incident", "esx08 말고 esx10 장애 원인")["reply"]), {"ten"})
        self.assertEqual(said(self.tool("incident", "esx08 빼고 ks-mgmt-cl01 장애 원인")["reply"]), {"nine"})

    def test_two_joined_by_a_blank(self):
        out = self.tool("incident", "esx08 esx09 빼고 장애 원인")["reply"]
        self.assertTrue(out.startswith("esx08, esx09 은(는) 빼고 고름(left out). "), out)
        self.assertNotIn("GPU is not responding", out)
        out = self.tool("correlate", "esx09 esx10 빼고 esx08 주변 객체 로그 비교")["reply"]
        self.assertIn("esx09, esx10 은(는) 뺌(left out)", out)
        self.assertEqual(said(out), {"eight"})

    def test_an_alert_whose_only_host_is_left_out(self):
        alert = [dict(T.ALERTS[1], resourceId="c1", alertDefinitionName="Cluster fault")]
        out = self.tool("incident", "esx08, esx09 빼고 장애 원인", client=T.KeywordClient(lines=LINES, alerts=alert))["reply"]
        self.assertIn("빼라고 한 호스트뿐임(no host left to read)", out)

    def test_a_host_not_looked_up_is_a_failure(self):
        self.assertEqual(self.tool("incident", "esx08 빼고 장애 원인", client=T.FakeClient(fail="ops"))["error"], "ops")
        self.assertEqual((leftout.EXCLUDED.get(), leftout.EXCLUDED_IDS.get()), ((), ()))

    def test_a_comparison_without_a_host(self):
        out = self.tool("correlate", "esx08 빼고 ks-mgmt-cl01 주변 객체 로그 비교")["reply"]
        self.assertIn("관련 객체 로그 비교(Correlation) ks-mgmt-cl01", out)
        self.assertIn("esx08 은(는) 뺌(left out)", out)
        self.assertEqual(said(out), {"nine"})
        self.assertEqual(said(self.tool("correlate", "esx09 빼고 esx08 관련 객체 로그 비교", name="esx08")["reply"]), {"eight"})
        self.assertEqual(self.tool("correlate", "esx08 빼고 로그 비교", name="esx08")["error"], "invalid_arguments")

    def test_other_sentences_are_as_they_were(self):
        for q in ("esx08 장애 원인", "esx08 빼고 재부팅한 서버 장애 원인", "esx08 말고도 장애 난 호스트 원인"):
            self.assertIn("GPU is not responding", self.tool("incident", q)["reply"], q)
        self.assertEqual(said(self.tool("correlate", "esx08 과 주변 객체 로그 비교해줘")["reply"]), {"eight", "nine"})


class TestATopicLeftOut(unittest.TestCase):
    def test_its_lines_are_not_the_only_ones(self):
        for q in ("hostd 로그 제외하고 에러 로그", "hostd 빼고 오류 로그", "지난 1시간 hostd 말고 에러 로그"):
            out = ask(q)
            self.assertTrue(out.startswith("'hostd' 만 빼고 찾는 조회는 지원하지 않아 그 줄도 들어 있음"), out)
            self.assertEqual(said(out), {"eight", "nine", "ten", "one"}, q)
        for q in ("로그인 실패만 빼고 에러 로그", "디스크 오류 빼고 에러 로그"):
            self.assertIn("(not left out)", ask(q).split("\n")[0], q)
        self.assertNotIn("빼지 않으면", ask("esx08 빼고 vMotion 오류 로그"))
        self.assertEqual(said(ask("esx09 hostd 로그 빼고 에러 로그")), {"nine"})                       # the host stays

    def test_the_topic_asked_instead(self):
        self.assertEqual(said(ask("vmkernel 말고 hostd 로그")), {"eight", "ten"})                      # vpxa is the hostd topic's too

    def test_long_sentences(self):
        for q in ("esx08, " * 40 + "빼고", "esx08 " * 45 + "말고", "가 " * 140 + "빼고", "a" * 5000 + " 빼고"):
            began = time.process_time()
            leftout.left_out(q), leftout.together(q), leftout.topic_left_out(q, lambda w: False)
            self.assertLess(time.process_time() - began, 1.0, q[:20])


if __name__ == "__main__":
    unittest.main()
