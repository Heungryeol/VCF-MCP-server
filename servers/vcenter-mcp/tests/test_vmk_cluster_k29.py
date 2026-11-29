"""#830 K-29 (#624): "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘" answered every host's VMkernel table.

The host sweep keeps a cluster-shaped name as a filter word (it is not a host), and nothing filtered by it. Now a word
of the sentence that is the name of exactly one cluster the hosts sit in narrows the table to that cluster's hosts and
says so in the first line; anything else keeps main's whole table.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vmk_cluster_k29
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from test_sweep_1102 import ask, table_rows                 # noqa: E402

# esx08 alone in ks-mgmt-cl01, the other three in ks-wld-cl01.
CLUSTER_OF = {"esx08.rainbow.lab": "ks-mgmt-cl01"}


def two_clusters(svc, of=None, default="ks-wld-cl01"):
    real = svc.vim.collect_map
    of = CLUSTER_OF if of is None else of

    async def collect_map(kind, properties):
        table = await real(kind, properties)
        if kind == "HostSystem":
            for h in table.values():
                h["_cluster"] = of.get(h.get("name"), default)
        return table
    svc.vim.collect_map = collect_map
    return svc


def rows_of(out):
    data = out.get("data")
    table = data.get("table", "") if isinstance(data, dict) else out.get("table", "")
    return [ln for ln in str(table).split("\n") if ln.startswith("| ")]


def hosts_of(out):
    return {r.split("|")[1].strip() for r in table_rows(out) if r.split("|")[1].strip() != "host"}


class TheClusterNamedNarrowsTheTable(unittest.TestCase):

    def setUp(self):
        self.svc = two_clusters(demo_dryrun.build(cap=2800))
        self.main = demo_dryrun.build(cap=2800)

    def test_the_cluster_by_its_exact_name(self):
        for q, kw in (("ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", {}), ("ks-mgmt-cl01 의 vMotion VMkernel MTU 보여줘", {}),
                      ("ks-mgmt-cl01에서 VMkernel MTU 확인해줘", {}), ("'ks-mgmt-cl01' VMkernel 어댑터 보여줘", {}),
                      ("vMotion VMkernel MTU 보여줘", {"name": "ks-mgmt-cl01"}), ("KS-MGMT-CL01 vmk MTU", {})):
            with self.subTest(q=q, kw=kw):
                out = ask(self.svc, q, **kw)
                self.assertEqual(hosts_of(out), {"esx08.rainbow.lab"})
                self.assertTrue(out["headline"].startswith("ks-mgmt-cl01 클러스터의 호스트 1대 VMkernel 어댑터"), out["headline"])
        out = ask(self.svc, "ks-wld-cl01 vMotion VMkernel MTU 보여줘")
        self.assertEqual(hosts_of(out), {"esx09.rainbow.lab", "esx10.rainbow.lab", "esx11.rainbow.lab"})
        self.assertIn("ks-wld-cl01 클러스터의 호스트 3대", out["headline"])

    def test_anything_else_is_mains_whole_table(self):
        for q, kw in (("vMotion VMkernel MTU 보여줘", {}), ("호스트별 vMotion VMkernel MTU 보여줘", {}),
                      ("ks-mgmt-cl01 말고 vMotion VMkernel MTU 보여줘", {}), ("ks-mgmt-cl01 제외하고 VMkernel MTU", {}),
                      ("ks-mgmt-cl01 과 ks-wld-cl01 VMkernel MTU 보여줘", {}), ("ks-mgmt-cl02 VMkernel MTU 보여줘", {}),
                      ("ks-mgmt VMkernel MTU 보여줘", {}), ("VMkernel MTU except ks-mgmt-cl01", {}),
                      ("ks-mgmt-cl01x VMkernel MTU 보여줘", {})):
            with self.subTest(q=q):
                self.assertEqual(table_rows(ask(self.svc, q, **kw)), table_rows(ask(self.main, q, **kw)))

    def test_a_sentence_outside_the_allowed_shape_is_mains(self):
        # Review R839-1: a set-aside, comparison or condition word the old list lacked read "that cluster only".
        for q in ("ks-mgmt-cl01 외의 호스트 vmk MTU", "ks-mgmt-cl01 이외 vmk MTU", "ks-mgmt-cl01 vMotion MTU 다른 클러스터랑 비교해줘",
                  "ks-mgmt-cl01 밖 호스트 vmk MTU", "ks-mgmt-cl01 랑 다른 클러스터 vmk MTU", "ks-mgmt-cl01 에 없는 vmk 보여줘",
                  "ks-mgmt-cl01 안 쓰는 vmk 보여줘", "전체 vmk MTU 보여줘 ks-mgmt-cl01 도 포함해서",
                  "ks-mgmt-cl01 로 vMotion 하려는데 vmk MTU 맞아?", "ks-wld-cl01 vmk 개수 몇 개야", "ks-wld-cl01 vmk 요약해줘"):
            with self.subTest(q=q):
                got, want = ask(two_clusters(demo_dryrun.build(cap=2800)), q), ask(demo_dryrun.build(cap=2800), q)
                self.assertEqual((got.get("headline"), rows_of(got)), (want.get("headline"), rows_of(want)))

    def test_a_common_word_is_not_a_cluster_unless_said_as_one(self):
        # Review R839-2: clusters named like common words narrowed "cluster 별 …", "vsan vmk", "management vmk".
        for of, default, mains, narrowed in (
                ({"esx08.rainbow.lab": "Cluster", "esx09.rainbow.lab": "Cluster"}, "Cluster-02",
                 ("cluster 별 vmk MTU 보여줘", "all cluster vmk MTU", "each cluster vMotion vmk MTU"), "Cluster 클러스터 vmk MTU"),
                ({"esx08.rainbow.lab": "vsan", "esx09.rainbow.lab": "vsan"}, "other01",
                 ("vsan vmk 보여줘", "vSAN 이랑 vMotion VMkernel MTU 비교"), "vsan 클러스터 vmk 보여줘"),
                ({"esx08.rainbow.lab": "Management"}, "compute",
                 ("Management Network vmk MTU", "management vmk 보여줘", "compute 호스트 vmk MTU"), "compute 클러스터 vmk MTU"),
                # An exact name only: a cluster "cl01" is not "ks-mgmt-cl01" (mutant M5).
                ({"esx08.rainbow.lab": "cl01"}, "ks-wld-cl01", ("ks-mgmt-cl01 vmk MTU", "mgmt-cl01 vmk MTU"), "cl01 vmk MTU")):
            for q in mains:
                with self.subTest(q=q):
                    got, want = ask(two_clusters(demo_dryrun.build(cap=2800), of, default), q), ask(demo_dryrun.build(cap=2800), q)
                    self.assertEqual((got.get("headline"), rows_of(got)), (want.get("headline"), rows_of(want)))
            with self.subTest(q=narrowed):
                self.assertIn(" 클러스터의 호스트", ask(two_clusters(demo_dryrun.build(cap=2800), of, default), narrowed)["headline"])

    def test_two_clusters_said_are_mains_whatever_their_shape(self):
        # Review R839r2-1: a name with no digit away from the cluster word passed as "management"/"cluster" and the other
        # cluster alone was shown; R839r2-2: the cluster word belongs to the name before it.
        two = {"esx08.rainbow.lab": "Management", "esx09.rainbow.lab": "Management"}
        for of, default, q in ((two, "wld-cl01", "Management 와 wld-cl01 vmk MTU"), (two, "wld-cl01", "Management and wld-cl01 vmk mtu"),
                               (two, "wld-cl01", "wld-cl01 과 Management vmk MTU"), (two, "wld-cl01", "Management 이랑 wld-cl01 vMotion MTU"),
                               (two, "wld-cl01", "Management, wld-cl01 vmk MTU 보여줘"), (two, "wld-cl01", "Management 및 wld-cl01 vmk MTU"),
                               (two, "wld-cl01", "vSAN 클러스터 management vmk MTU"),
                               ({"esx08.rainbow.lab": "Cluster", "esx09.rainbow.lab": "Cluster"}, "Cluster-02", "Cluster 와 Cluster-02 vmk MTU"),
                               ({"esx08.rainbow.lab": "vsan", "esx09.rainbow.lab": "vsan"}, "other01", "management 클러스터 vSAN vmk")):
            with self.subTest(q=q):
                got, want = ask(two_clusters(demo_dryrun.build(cap=2800), of, default), q), ask(demo_dryrun.build(cap=2800), q)
                self.assertEqual((got.get("headline"), rows_of(got)), (want.get("headline"), rows_of(want)))

    def test_the_clusters_name_is_not_a_service_word(self):
        # Review R839r2-3: "nsx-edge-cl01 vmk MTU" kept the TEP adapters only, "ks-vsan-cl01 vmk MTU" the vSAN ones.
        of = {"esx08.rainbow.lab": "ks-vsan-cl01", "esx09.rainbow.lab": "ks-vsan-cl01"}
        for q, cluster, hosts in (("nsx-edge-cl01 vmk MTU 보여줘", "nsx-edge-cl01", {"esx10.rainbow.lab", "esx11.rainbow.lab"}),
                                  ("ks-vsan-cl01 vmk MTU", "ks-vsan-cl01", {"esx08.rainbow.lab", "esx09.rainbow.lab"})):
            with self.subTest(q=q):
                out = ask(two_clusters(demo_dryrun.build(cap=2800), of, "nsx-edge-cl01"), q)
                self.assertEqual(hosts_of(out), hosts)
                self.assertTrue(out["headline"].startswith(f"{cluster} 클러스터의 호스트 2대"), out["headline"])
                whole = ask(demo_dryrun.build(cap=2800), "vmk MTU")
                self.assertEqual(len(rows_of(out)) - 1, len([r for r in rows_of(whole) if r.split("|")[1].strip() in hosts]))

    def test_an_adapter_the_cluster_does_not_have_is_said_of_the_cluster(self):
        # Review R839-3: narrowing before the refine gave "어느 호스트에도 vmk10 가 없습니다" of a vCenter that has it,
        # and the service fallback answered a TEP question with every adapter of the cluster.
        of = {"esx09.rainbow.lab": "ks-mgmt-cl01"}
        for q in ("ks-mgmt-cl01 vmk10 MTU 보여줘", "ks-mgmt-cl01 NSX TEP vmk MTU", "ks-mgmt-cl01 의 vmk10 서브넷 알려줘"):
            with self.subTest(q=q):
                out = ask(two_clusters(demo_dryrun.build(cap=2800), of), q)
                self.assertEqual(out["headline"], "ks-mgmt-cl01 클러스터의 호스트에는 이 질문에 맞는 VMkernel 어댑터가 없습니다.")
                self.assertEqual(rows_of(out), [])
        # A service no host has is main's table, not the cluster's every adapter under that question.
        q = "ks-mgmt-cl01 FT vmk MTU"
        got, want = ask(two_clusters(demo_dryrun.build(cap=2800), of), q), ask(demo_dryrun.build(cap=2800), q)
        self.assertEqual((got.get("headline"), rows_of(got)), (want.get("headline"), rows_of(want)))

    def test_a_host_named_is_still_the_host(self):
        out = ask(self.svc, "esx10 vMotion VMkernel MTU 보여줘")
        self.assertEqual(hosts_of(out), {"esx10.rainbow.lab"})
        self.assertNotIn("클러스터의", out["headline"])

    def test_a_failed_cluster_map_keeps_the_whole_table(self):
        async def broken(kind, properties):
            raise RuntimeError("no map")
        self.svc.vim.collect_map = broken
        q = "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘"
        self.assertEqual(table_rows(ask(self.svc, q)), table_rows(ask(self.main, q)))


if __name__ == "__main__":
    unittest.main()
