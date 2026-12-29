"""#943 item 7 (B, 158 12-07): "vSAN 사용률" answered with a first line that only counted resyncs."""
import unittest

import test_sweep_1106 as T


class TestVsanUsageLeadsWhenOnlyUsageIsAsked(unittest.TestCase):
    def test_the_usage_number_is_on_the_first_line(self):
        # The model carries the first line; the usage (17.97% on 158) was in the table only.
        for q in ("vSAN 사용률", "vSAN 용량 사용률 얼마야", "vSAN 사용량 보여줘"):
            first = T.ask(q)["reply"].splitlines()[0]
            self.assertTrue(first.startswith("vSAN 사용률 40.0%(사용 40 GB) -- vSAN 클러스터 1개"), (q, first))
            self.assertIn("Resync 진행 중 1개", first)

    def test_state_and_resync_questions_keep_their_head_line(self):
        # #350: the state answer leads with health, the usage-and-resync answer with the cluster count.
        self.assertTrue(T.ask("vSAN 상태")["reply"].startswith("vSAN 클러스터 1개 -- 건강(Health) RED 1"))
        self.assertTrue(T.ask("vSAN 클러스터별 사용률과 Resync 진행 상황을 보여줘")["reply"].startswith("vSAN 클러스터 1개, Resync"))
        self.assertTrue(T.ask("vSAN resync 얼마나 남았어?")["reply"].startswith("vSAN 클러스터 1개"))

    def test_any_other_word_in_the_sentence_leaves_the_head_line_as_it_was(self):
        # #960 r1 F1·F3: the route takes any "vsan + 사용률" sentence -- with two blocking words only, "vSAN CPU 사용률"
        # led with the disk usage, and "가장 낮은"·"말고"·"추이"·"알림" sentences with the current value.
        for q in ("vSAN CPU 사용률", "vSAN 클러스터 메모리 사용률", "vSAN 네트워크 사용량", "vSAN 캐시 사용률", "vSAN 스왑 사용량",
                  "vSAN 사용률 가장 낮은 클러스터", "vSAN 사용률 말고 여유 공간 알려줘", "vSAN 사용률 추이 지난 7일",
                  "vSAN 사용률 알림 있어?", "vSAN 사용량 많은 VM", "vSAN 사용률 어제랑 비교", "vSAN 건강 상태와 사용률",
                  "vSAN 동기화 현황과 사용률"):
            first = T.ask(q)["reply"].splitlines()[0]
            self.assertTrue(first.startswith("vSAN 클러스터 1개"), (q, first))
        for q in ("현재 vSAN 사용량은?", "vSAN 데이터스토어 사용률 얼마야?", "vSAN capacity usage", "vSAN used capacity"):
            self.assertTrue(T.ask(q)["reply"].startswith("vSAN 사용률 40.0%"), q)

    def test_a_named_cluster_and_several_clusters(self):
        # F2: the cluster asked about, not another cluster's highest; F4: no "최고" over a cluster with no value.
        svc = T.service()
        rows = [{"이름": "vSAN Cluster(ks-mgmt-cl01)", "사용률(%)": 81.25, "사용량(GB)": 1234567.6},
                {"이름": "vSAN Cluster(ks-wld-cl02)", "사용률(%)": 12.5, "사용량(GB)": 0.4},
                {"이름": "vSAN Cluster(ks-wld-cl03)", "사용률(%)": 55.0}]
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "", rows, False),
                         "vSAN 사용률 최고 vSAN Cluster(ks-mgmt-cl01) 81.25%(사용 1,234,568 GB)")
        self.assertEqual(svc._vsan_usage_lead("ks-wld-cl02 vSAN 사용률", "", rows, False), "vSAN Cluster(ks-wld-cl02) vSAN 사용률 12.5%")
        self.assertEqual(svc._vsan_usage_lead("ks-wld-cl03 클러스터의 vSAN 사용량 알려줘", "", rows, False),
                         "vSAN Cluster(ks-wld-cl03) vSAN 사용률 55.0%")
        self.assertEqual(svc._vsan_usage_lead("ks-wld-cl02 ks-wld-cl03 vSAN 사용률", "", rows, False), "")
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "", rows, True), "")                    # the list was cut
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "", rows[:2] + [{"이름": "c"}], False), "")   # one cluster unread
        self.assertEqual(svc._vsan_usage_lead("esx08 vSAN 사용률", "", rows, False), "")              # a name that is no cluster here
        # #960 r2 N1: the cluster given as `name` -- another cluster's highest led the answer.
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "ks-wld-cl02", rows, False), "vSAN Cluster(ks-wld-cl02) vSAN 사용률 12.5%")
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "vSAN Cluster(ks-wld-cl02)", rows, False),
                         "vSAN Cluster(ks-wld-cl02) vSAN 사용률 12.5%")
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "esx08", rows, False), "")
        self.assertEqual(svc._vsan_usage_lead("ks-wld-cl03 vSAN 사용률", "ks-wld-cl02", rows, False), "")
        # N2: a name is never matched inside a longer one, whatever the order of the rows; N3: two rows of one name.
        two = [{"이름": "mgmt", "사용률(%)": 80.0}, {"이름": "mgmt-cluster", "사용률(%)": 10.0}]
        self.assertEqual(svc._vsan_usage_lead("mgmt-cluster vSAN 사용률", "", two, False), "mgmt-cluster vSAN 사용률 10.0%")
        self.assertEqual(svc._vsan_usage_lead("mgmt vSAN 사용률", "", two, False), "mgmt vSAN 사용률 80.0%")
        same = [{"이름": "vSAN Cluster(a1)", "사용률(%)": 30.0}, {"이름": "vSAN Cluster(a1)", "사용률(%)": 90.0}]
        self.assertEqual(svc._vsan_usage_lead("a1 vSAN 사용률", "", same, False), "")
        # N5: a particle is taken off only where attached -- "가용량" is not 가 + 용량; minimal pairs for the allow-list.
        one = rows[:1]
        for q in ("vSAN 가용량 사용량", "vSAN 전체 사용량", "vSAN 사용률 추이", "vSAN 사용률 80%", "vSAN 상태 사용률",
                  "vSAN 사용률 resync", "vSAN 사용률 3개"):
            self.assertEqual(svc._vsan_usage_lead(q, "", one, False), "", q)
        for q in ("vSAN 사용률은?", "vSAN의 사용률", "브이샌 사용률", "vSAN 용량 얼마나 찼어?", "vSAN 클러스터 사용률을 알려줘"):
            self.assertTrue(svc._vsan_usage_lead(q, "", one, False).startswith("vSAN 사용률 81.25%"), q)

    def test_names_that_are_product_words_and_names_with_a_particle(self):
        svc = T.service()
        # #960 r3 N6: a cluster named "vSAN" (or "Cluster") took every usage question -- the 90% one left the first line.
        rows = [{"이름": "vSAN", "사용률(%)": 33.0, "사용량(GB)": 100.0}, {"이름": "ks-wld-cl02", "사용률(%)": 90.0}]
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "", rows, False), "vSAN 사용률 최고 ks-wld-cl02 90.0%")
        self.assertEqual(svc._vsan_usage_lead("vSAN 용량 사용률 얼마야", "", rows, False), "vSAN 사용률 최고 ks-wld-cl02 90.0%")
        named = [{"이름": "Cluster", "사용률(%)": 33.0}, {"이름": "ks-wld-cl02", "사용률(%)": 90.0}]
        self.assertEqual(svc._vsan_usage_lead("vSAN cluster usage", "", named, False), "vSAN 사용률 최고 ks-wld-cl02 90.0%")
        self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", "vSAN", rows, False), "vSAN vSAN 사용률 33.0%(사용 100 GB)")   # by name only
        # #961 r1 F1: a name written out with a joiner or as Operations names the object is a name -- skipped, the
        # cluster pointed at gave way to the highest one.
        joined = [{"이름": "vSAN Cluster(vSAN-Cluster)", "사용률(%)": 33.0}, {"이름": "vSAN Cluster(Compute-Cluster)", "사용률(%)": 90.0}]
        for q in ("vSAN-Cluster vSAN 사용률", "vSAN-Cluster 사용률", "vSAN Cluster(vSAN-Cluster) 사용률", "vsan-cluster 클러스터 vSAN 사용량"):
            self.assertEqual(svc._vsan_usage_lead(q, "", joined, False), "vSAN Cluster(vSAN-Cluster) vSAN 사용률 33.0%", q)
        self.assertEqual(svc._vsan_usage_lead("vSAN cluster 사용률", "", joined, False),
                         "vSAN 사용률 최고 vSAN Cluster(Compute-Cluster) 90.0%")
        # F2: "가" before another word taken is no particle.
        self.assertEqual(svc._vsan_usage_lead("ks-wld-cl02가용량 vSAN 사용률", "", rows, False), "")
        # #961 r2 N1·N2: a particle written against the next word, and a name written as one token.
        for q in ("vSAN 사용률은얼마야", "vSAN 사용률을알려줘", "vSAN의사용률"):
            self.assertTrue(svc._vsan_usage_lead(q, "", joined[:1], False).startswith("vSAN 사용률 33.0%"), q)
        self.assertEqual(svc._vsan_usage_lead("vSAN가용량 사용률", "", joined[:1], False), "")
        onetok = [{"이름": "vSAN Cluster(vSANCluster)", "사용률(%)": 33.0}, {"이름": "ks-wld-cl02", "사용률(%)": 90.0}]
        self.assertEqual(svc._vsan_usage_lead("vSANCluster 사용률", "", onetok, False), "vSAN Cluster(vSANCluster) vSAN 사용률 33.0%")
        spaced = [{"이름": "vSAN Cluster", "사용률(%)": 33.0}, {"이름": "클러스터", "사용률(%)": 20.0}, {"이름": "ks-wld-cl02", "사용률(%)": 90.0}]
        self.assertEqual(svc._vsan_usage_lead("vSAN Cluster 사용률", "", spaced, False), "vSAN 사용률 최고 ks-wld-cl02 90.0%")
        # N8: `name` of product words alone points at nothing.
        one = [{"이름": "vSAN Cluster(ks-mgmt-cl01)", "사용률(%)": 17.97, "사용량(GB)": 21856.0}]
        for nm in ("vSAN", "vSAN Cluster", "vsan 클러스터"):
            self.assertEqual(svc._vsan_usage_lead("vSAN 사용률", nm, one, False), "vSAN 사용률 17.97%(사용 21,856 GB)", nm)
        # N7: the particle on a name -- the commonest shape -- and what still is not the usage alone.
        three = [{"이름": "vSAN Cluster(ks-mgmt-cl01)", "사용률(%)": 81.25}, {"이름": "vSAN Cluster(ks-wld-cl02)", "사용률(%)": 12.5}]
        for q in ("ks-wld-cl02의 vSAN 사용률", "ks-wld-cl02가 vSAN 사용률 얼마야", "vSAN Cluster(ks-wld-cl02)의 사용률",
                  "ks-wld-cl02는 vSAN 사용률이 얼마야"):
            self.assertEqual(svc._vsan_usage_lead(q, "", three, False), "vSAN Cluster(ks-wld-cl02) vSAN 사용률 12.5%", q)
        for q in ("ks-wld-cl02 말고 vSAN 사용률", "ks-wld-cl02 제외 vSAN 사용률", "ks-wld-cl02보다 vSAN 사용률", "ks-wld-cl02에서 vSAN 사용률 추이"):
            self.assertEqual(svc._vsan_usage_lead(q, "", three, False), "", q)
        # r3 T1: the boundary alone -- with "mgmt" the only row, "mgmt-cluster" is another cluster.
        self.assertEqual(svc._vsan_usage_lead("mgmt-cluster vSAN 사용률", "", [{"이름": "mgmt", "사용률(%)": 80.0}], False), "")

    def test_the_cluster_passed_as_name_leads_end_to_end(self):
        self.assertTrue(T.ask("vSAN 사용률", name="ks-mgmt-cl01")["reply"].startswith("vSAN Cluster(ks-mgmt-cl01) vSAN 사용률 40.0%"))
        self.assertTrue(T.ask("vSAN 사용률", name="esx08")["reply"].splitlines()[0].find("vSAN 사용률 40") < 0)
        self.assertNotIn("적용하지 않음", T.ask("vSAN 사용률", name="ks-mgmt-cl01 ")["reply"])       # r3 N9


if __name__ == "__main__":
    unittest.main()
