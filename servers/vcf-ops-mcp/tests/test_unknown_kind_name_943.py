"""#943 4번 (B, 158 스위프 12-07): "prod 클러스터 CPU 사용률" 이 하나뿐인 클러스터 ks-mgmt-cl01 의 값을 "상위 1개" 로, 이름에 대한 말 없이 냈다.

물은 종류의 한국어 낱말("클러스터"·"호스트") 바로 앞의 맨 영문 낱말은 그 종류의 이름으로 물은 것일 수 있다. 그 이름이 없으면 답(전체 순위)은
그대로 두고 첫 줄에 "'prod' 이름의 클러스터 없음 -- 전체 …" 를 적는다. 1회차는 거절했는데 낱말 목록이 새어 main 의 맞는 순위("ESA 클러스터",
"Lenovo 호스트", "CPU usage 호스트 상위 5")를 거절로 바꿨다(리뷰 R978-1) -- 그래서 표는 바꾸지 않는다.

#943 item 4: a bare Latin word right before the asked kind's Korean word may be that kind's name. With no such object
the whole ranking stays and its first line says so; round 1 refused and its word list leaked (review R978-1).
"""
import unittest

import test_scope_trend as T


def lab(one=False, prod=False):
    out = T.Lab(clusters=("c1",) if one else ("c1", "c2"))
    out.latest["cpu|capacity_usagepct_average"] = {"c1": 41.19, "c2": 70.0, "h1": 30.0, "h2": 20.0, "h3": 60.0}
    if prod:
        # 이름이 정확히 "prod" 인 클러스터가 있는 랩. / A lab with a cluster named exactly "prod".
        out.kinds["ClusterComputeResource"][0]["resourceKey"]["name"] = "prod"
    return out


def first(q, **kw):
    out = T.ask(T.service(lab(**kw)), q)
    return (str(out.get("reply") or out.get("suggested_reply") or "").splitlines() or [""])[0], out


class TestAMissingNameBeforeTheKindWordIsSaid(unittest.TestCase):
    def test_the_only_cluster_is_not_answered_as_if_it_were_prod(self):
        for q in ("prod 클러스터 CPU 사용률", "Production 클러스터 CPU 사용률", "prod클러스터 CPU 사용률",
                  "'prod' 클러스터 CPU 사용률", '"prod" 클러스터 CPU 사용률', "(prod) 클러스터 CPU 사용률",
                  "prod라는 클러스터 CPU 사용률", "prod 클러스터 CPU 사용률 추이"):
            with self.subTest(q=q):
                line, _ = first(q, one=True)
                self.assertRegex(line, r"^'(?:prod|Production)' 은\(는\) 클러스터 이름으로 찾지 못해 좁히지 않음\(not narrowed\) -- 전체 클러스터")

    def test_the_table_is_mains_table(self):
        # 줄 하나만 더한다 -- 순위는 main 그대로(41.19% 의 ks-mgmt-cl01). / One line added; the ranking is main's.
        line, out = first("prod 클러스터 CPU 사용률", one=True)
        self.assertIn("상위 1개", line)
        self.assertIn("ks-mgmt-cl01", out["reply"])

    def test_a_host_word_reads_the_same(self):
        line, _ = first("prod 호스트 CPU 사용률")
        self.assertTrue(line.startswith("'prod' 은(는) ESXi 호스트 이름으로 찾지 못해 좁히지 않음(not narrowed) -- 전체 ESXi 호스트"), line)

    def test_a_cluster_of_that_name_is_that_cluster(self):
        self.assertNotIn("not narrowed", first("prod 클러스터 CPU 사용률", prod=True)[0])


class TestWhatStaysAsOnMain(unittest.TestCase):
    def test_a_real_name_and_the_bare_kind(self):
        for q in ("ks-mgmt-cl01 클러스터 CPU 사용률", "클러스터 CPU 사용률", "esx08 호스트 CPU 사용률"):
            with self.subTest(q=q):
                self.assertNotIn("not narrowed", first(q)[0])

    def test_a_name_shaped_word_keeps_the_scope_note(self):
        self.assertTrue(first("ks-prod 클러스터 CPU 사용률")[0].startswith("'ks-prod' 범위를 찾지 못해 전체 클러스터"))

    def test_the_end_of_an_english_phrase_is_no_name(self):
        # R978-1: "CPU usage 호스트 상위 5" 가 "'usage' 이름의 호스트 0개" 거절이었다. / It was refused as a name in round 1.
        line, _ = first("CPU usage 호스트 상위 5")
        self.assertNotIn("usage", line)
        self.assertIn("상위", line)

    def test_an_english_kind_word_is_not_looked_at(self):
        # 영어 종류 낱말 앞(형용사일 수 있다)은 이 규칙이 보지 않는다 -- 순위 경로에 닿는 문장으로.
        # Before an English kind word (maybe an adjective) this rule does not look; sentences that reach the ranking.
        for q in ("Lenovo host cpu usage top 3", "prod host cpu usage top 3"):
            with self.subTest(q=q):
                self.assertNotIn("not narrowed", first(q)[0])

    def test_a_cluster_scope_before_a_host_word_stays_a_scope(self):
        self.assertIn("ks-mgmt-cl01 의 ESXi 호스트", first("ks-mgmt-cl01 호스트 CPU 사용률 상위")[0])


if __name__ == "__main__":
    unittest.main()
