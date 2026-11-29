"""#497 (159, 2026-11-11·11-13): VKS 개요가 "kubernetes-cluster-2zt4, pais-c0965260: 노드·파드 수 0 -- Operations 가 이 클러스터
안을 수집하지 않을 수 있음" 이라고 해 놓고, 그것을 이어 물은 "노드 수가 0 으로 나오는 이유" 에는 "답하는 방법을 모르는
질문입니다" 였다. 관리자가 Operations 화면에서 본 것(11-13): 2zt4 의 안은 Kubernetes 통합 계정 openwebui-k8s 가 수집하고
있었고(노드 2·파드 34), pais-c0965260 은 그런 계정이 없었다 -- 0 은 Supervisor 통합이 VKS 클러스터 객체에 주는 값일 뿐이다.

대역의 Kubernetes 통합 객체(종류·이름·계정 -> 노드 관계)는 159 ops-probe --adapter KubernetesAdapter(2026-10-20,
test_topology 와 같은 것). 뒤쪽 시험들은 PR #622 의 독립 QA·리뷰가 찾은 것(622-1 ~ 622-13)을 재현한다.

#497: the overview said two VKS clusters had "0 nodes and pods -- maybe not collected inside" and then could not take
the follow-up "why is the node count 0". On the 159 Operations UI one cluster's inside was being collected by the
Kubernetes integration account openwebui-k8s (2 nodes, 34 pods) and the other had no such account: the 0 is just what
the Supervisor integration puts on the VKS cluster object. The Kubernetes integration objects of the stand-in are the
159 ops-probe's (2026-10-20). The later tests reproduce what the independent QA and review of PR #622 found.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import vks                               # noqa: E402
from product_mcp.tools import wire_len                    # noqa: E402
import test_vks as V                                      # noqa: E402

K = "KubernetesAdapter"
ZERO = {"Summary|NodeCount": 0, "Summary|PodCount": 0, "Summary|NodesDown": 0, "Summary|NumberOfPodsNotRunning": 0}
ACCOUNT = V.obj("k1", "openwebui-k8s", "KubernetesAdapter Instance", adapter=K)
NODES = [V.obj("kn1", "kubernetes-cluster-2zt4-pqmqc-mg7m6", "K8S-Minion", adapter=K),
         V.obj("kn2", "kubernetes-cluster-2zt4-np-s3vq-ftjs4f9", "K8S-Minion", adapter=K)]
LAB_STATS = dict(V.STATS, g2=ZERO, k1={"Summary|NodeCount": 2, "Summary|PodCount": 34, "Summary|PodsNotRunningCount": 0})
WHERE = "Operations 의 Administration > Integrations > Accounts > Kubernetes"
CHIP = "VKS 클러스터 노드 수가 0 인 이유"
ASKED = "노드 수가 0 으로 나오는 이유"            # the sentence of the issue
OVERVIEW = "VKS 클러스터 상태 알려줘"
BASE = [o for o in V.OBJECTS if o["resourceKey"]["resourceKindKey"] != "GuestCluster"]

# 받는 문장 / 받지 않는 문장. 뒤쪽은 리뷰 622-2 의 155문에서 "의도 밖" 으로 나온 것 전부와 그 이웃이다.
# Taken / not taken. The second list holds every "unintended" sentence of review 622-2's 155 and their neighbours.
YES = (ASKED, CHIP, "VKS 클러스터 노드 수가 0 으로 나오는 이유", "파드 수가 0 으로 나오는 이유", "노드·파드 수가 0 인 이유",
       "왜 노드 수가 0 이야?", "왜 노드가 0개야", "왜 파드 수가 0 으로 보이지", "노드 수 0 원인", "노드 수가 0으로 나오는 이유",
       "노드수가 0인 이유", "VKS 노드 수가 0개인 원인", "pais-c0965260 노드 수가 0 인 이유",
       "kubernetes-cluster-2zt4 파드 수가 0 으로 나오는 이유", "노드가 0 개로 나오는데 왜 그래?",
       "쿠버네티스 클러스터 파드 수가 0 인 이유", "why is the node count 0", "why does the VKS cluster show 0 nodes",
       "why 0 pods", "reason for 0 nodes in the VKS cluster", "Why are there 0 nodes?",
       "VKS 클러스터 안이 수집 안 되는 이유", "VKS 클러스터 수집 되나?", "게스트 클러스터 수집 여부",
       "쿠버네티스 클러스터 수집 안 됨", "워크로드 클러스터 수집하고 있어?", "Tanzu 클러스터 수집 못 하는 이유",
       "is the VKS cluster being collected", "VKS cluster not collected", "kubernetes cluster is it collected")
NO = (
    # a name's tail, an hour, a ratio, another count
    "harbor-database-0 파드 원인", "harbor-database-0 파드가 안 뜨는 이유", "harbor-database-0 파드 왜 죽어",
    "mysql-0 파드 상태 이유", "redis-0 pod why not ready", "etcd-0 파드가 느린 이유", "node-0 이 NotReady 인 이유",
    "worker-0 노드 원인 분석", "0시부터 파드가 안 뜨는 이유", "오늘 0시 이후 노드 NotReady 원인", "노드 수가 0% 인 이유",
    "파드가 0시에 죽은 이유", "mysql-0 pod why is it gone", "노드 3개 중 0개가 문제인 이유", "수집이 안 되는 이유",
    "데이터 수집 안 됨",
    "노드 CPU 사용률 0.5% 인 이유", "노드 10개 중 0개 다운 이유", "노드 수가 10 인 이유", "파드 수가 20 으로 나오는 이유",
    # another metric or another view of this module
    "파드 CPU 사용률이 0 으로 나오는 이유", "파드 CPU 사용률이 0% 인 이유", "노드 메모리 사용률이 0 인 이유",
    "네임스페이스 파드 수가 0 인 이유", "pais-ns-267w9 네임스페이스 파드 수가 0 인 이유", "실행 안 되는 파드가 0 개인 이유",
    "Deployment 의 파드 수가 0 인 이유", "vSphere Pod 수가 0 인 이유", "etcd 노드 수가 0 인 이유",
    "kubelet 이 0 으로 나오는 노드 이유", "VKS 클러스터 메트릭 수집 안 되는 원인", "파드 재시작 횟수가 0 인 이유",
    "Supervisor 노드 수가 0 인 이유", "Supervisor 파드 수가 0 인 이유", "파드 재시작 원인", "파드가 CrashLoopBackOff 인 이유",
    "VKS 클러스터가 YELLOW 인 이유", "VKS 알림이 0건인 이유", "알림이 0 건인 이유",
    # another product's or object's nodes
    "NSX 노드 수가 0 인 이유", "엣지 노드가 0개인 이유", "트랜스포트 노드 수가 0 인 이유", "전송 노드 수가 0 인 이유",
    "transport node 가 0 으로 나오는 이유", "스토리지 노드 수가 0 인 이유", "vSAN 노드 수가 0 으로 나오는 이유",
    "호스트 노드 수가 0 인 이유", "ESXi 노드가 0 으로 나오는 원인", "esx08 노드 수가 0 인 이유",
    "클러스터 노드 수가 0 으로 나오는 이유", "컨트롤 플레인 노드 수가 0 인 이유", "control plane node count 0 why",
    "워커 노드 수가 0 인 이유", "Operations 노드 수가 0 인 이유", "Ops 클러스터 노드가 0 으로 나오는 이유",
    "Aria 노드 수가 0 인 이유", "Avi 노드 수가 0 인 이유", "관리 도메인 노드 수가 0 인 이유",
    "워크로드 도메인 노드가 0 개인 이유", "GPU 노드 수가 0 인 이유", "HA 노드 수가 0 인 이유", "vCenter 노드 수가 0 인 이유",
    "GPU 수가 0 으로 나오는 이유", "VM 수가 0 으로 나오는 이유", "esx08 CPU 사용률이 0 으로 나오는 이유",
    # periods, how-tos, logs, documents, rankings
    "어제부터 노드 수가 0 으로 나오는 이유", "지난 7일 노드 수가 0 인 이유", "노드 수가 0 으로 나오는 로그",
    "VKS 클러스터 노드 수가 0 일 때 해결 방법", "노드 수가 0 인 클러스터 조치 방법", "VKS 클러스터 노드 수가 0 인 이유 문서",
    "노드 수가 0 인 이유 top 5", "가장 노드 수가 0 인 이유", "VKS 로그 수집 안 되는 이유", "VKS 클러스터 로그 수집 여부",
    # no why word, or nothing asked about the count
    "VKS 클러스터 노드가 0 으로 표시돼", "노드가 0 으로 나와", "VKS 클러스터 상태 알려줘", "VKS 개요 보여줘",
    "VKS 클러스터 수집 상태", "VKS 클러스터 수집 주기", "노드 수 알려줘", "VKS 클러스터 노드 수", "Supervisor 노드 상태",
    "실행 안 되는 파드 있어?", "VKS 알림 있어?", "쿠버네티스 네임스페이스별 파드", "Supervisor 서비스 상태",
    "VKS 클러스터 삭제해줘", "kubernetes-cluster-2zt4 파드 수")


def acc(i, name):
    return V.obj(i, name, "KubernetesAdapter Instance", adapter=K)


def node(i, name, **kw):
    return V.obj(i, name, "K8S-Minion", adapter=K, **kw)


def gc(i, name, **kw):
    return V.obj(i, name, "GuestCluster", **kw)


class Rest(V.OpsRest):
    """V.OpsRest + Kubernetes 통합: 계정의 자식(노드) 관계, 그 어댑터 목록만 실패·변형시키는 스위치.
    V.OpsRest plus the Kubernetes integration: an account's children (its nodes), and switches that fail or bend that
    adapter's listing alone."""

    def __init__(self, extra=(), stats=None, kids=None, k8s_fails=False, objects=None, listing=None, parents=None):
        super().__init__(objects=(V.OBJECTS if objects is None else objects) + list(extra),
                         stats=LAB_STATS if stats is None else stats)
        self.kids, self.k8s_fails, self.listing = kids or {}, k8s_fails, listing
        # parents: 리뷰의 재현 스크립트(scen.py)가 넘긴다 -- 이제 읽지 않는 관계다(계정의 자식으로 바뀜, 622-8).
        # parents: passed by the review's scripts; a relationship no longer read (the accounts' children are, 622-8).
        self.up = parents or {}

    async def send(self, prepared):
        q = prepared.query or {}
        if prepared.url.endswith("/api/resources") and q.get("adapterKind") == K:
            if self.k8s_fails:
                self.sent.append(prepared)
                if self.k8s_fails == "raise":
                    raise asyncio.TimeoutError()
                return (401 if self.k8s_fails == 401 else 500), {"message": "no"}, {}
            if self.listing is not None:
                status, body, hdr = await super().send(prepared)
                return status, self.listing(body), hdr
        if prepared.url.endswith("/relationships/children"):
            self.sent.append(prepared)
            rid = prepared.url.split("/api/resources/")[1].split("/")[0]
            if self.kids.get(rid) == "fail":
                return 500, {}, {}
            return 200, {"resourceList": self.kids.get(rid, [])}, {}
        return await super().send(prepared)

    def k8s_calls(self):
        """Kubernetes 통합 때문에 더 부른 호출(목록·값·자식). / The calls made for the Kubernetes integration alone."""
        ids = {o["identifier"] for o in self.objects if o["resourceKey"]["adapterKindKey"] == K}
        return [p for p in self.sent
                if (p.query or {}).get("adapterKind") == K
                or ids & set((p.body or {}).get("resourceId") or [])
                or "/relationships/children" in p.url]


def lab(**kw):
    return Rest(extra=[ACCOUNT] + NODES, **kw)


def site(guests, extra=(), stats=None, alerts=(), **kw):
    """VKS 클러스터를 통째로 바꾼 대역. / A stand-in with its own VKS clusters."""
    rest = Rest(extra=list(guests) + list(extra), stats=dict(V.STATS, **(stats or {})), objects=BASE, **kw)
    rest.alerts = list(alerts)
    return rest


def ask(rest, q, name="", cap=2800):
    return V.ask(V.service(rest, cap=cap), q, name)


def table(reply):
    return [line for line in reply.splitlines() if line.startswith("| ") and "---" not in line][1:]


class TestTheOverviewSaysWhatTheZeroIs(unittest.TestCase):

    def test_a_collected_cluster_shows_the_kubernetes_integrations_counts_and_the_other_reads_not_collected(self):
        out = ask(lab(), OVERVIEW)
        reply = out["reply"]
        self.assertIn("| kubernetes-cluster-2zt4 | ks-vks-ns | 주의(YELLOW) | False | False | 2 (-) | 34 (0) | 1 |", reply)
        self.assertIn("| pais-c0965260 | pais-ns-267w9 | 정상(GREEN) | - | True | - (-) | - (-) | 0 |", reply)
        # 무엇으로 이었는지 적는다(622-5) -- 이름으로 잇는 것은 추정이다. / What it was matched by is said: an inference.
        self.assertIn("kubernetes-cluster-2zt4: 노드·파드 수는 Kubernetes 통합 계정 'openwebui-k8s' 의 값"
                      "(Supervisor 통합의 값은 0; 노드 이름 '<클러스터>-…' 로 이음, matched by node name).", reply)
        self.assertIn("pais-c0965260: 노드·파드 수 미수집(not collected)", reply)
        self.assertIn(f"확인할 곳(Where to check): {WHERE}", reply)
        self.assertNotIn("확인 못 함", reply)
        self.assertNotIn("| 0 (0) |", reply)
        self.assertNotIn("\x00", reply)
        self.assertLessEqual(wire_len(out), 2800)

    def test_the_question_the_answer_raises_is_a_chip_and_pressed_it_is_answered(self):
        # 진행 중 알림이 있으면 알림 칩 다음(#492 의 순서), 없으면 맨 앞. / After the alerts chip when there is one, else first.
        out = ask(lab(), OVERVIEW)
        self.assertEqual(out["next"][:2], [vks.ALERTS_NEXT, CHIP])
        self.assertEqual(len(out["next"]), 3)
        quiet = lab()
        quiet.alerts = []
        self.assertEqual(ask(quiet, OVERVIEW)["next"][0], CHIP)
        for q in (CHIP, ASKED):
            with self.subTest(q=q):
                got = ask(lab(), q)
                self.assertTrue(got.get("ok"), got)
                self.assertEqual(got["used"]["view"], "zero")
                reply = got["reply"]
                self.assertIn("VKS 클러스터 2개 중 2개의 노드·파드 수가 0 으로 나옴", reply)
                # 정말 노드가 0 인 클러스터에서도 참인 말만(622-4). / Only what also holds for a cluster with no node yet.
                self.assertIn("이 값만으로는 노드가 없다고 볼 수 없음", reply)
                self.assertNotIn("'노드 없음' 이 아님", reply)
                self.assertIn("| kubernetes-cluster-2zt4 | 0/0 | openwebui-k8s | 2 | 34 |", reply)
                self.assertIn("| pais-c0965260 | 0/0 | 찾지 못함(none found) | - | - |", reply)
                self.assertIn(f"확인할 곳(Where to check): {WHERE}", reply)
                self.assertNotIn(CHIP, got.get("next") or [])          # not the question just answered
                self.assertTrue(got.get("next"))
                self.assertLessEqual(wire_len(got), 2800)

    def test_no_chip_when_every_cluster_is_collected_or_reports_its_own_counts(self):
        only = lab(objects=[o for o in V.OBJECTS if o["identifier"] != "g1"])
        self.assertNotIn(CHIP, ask(only, OVERVIEW)["next"])
        counted = Rest(stats=dict(V.STATS, g1={"Summary|NodeCount": 3, "Summary|PodCount": 9}))
        out = ask(counted, OVERVIEW)
        self.assertNotIn(CHIP, out["next"])
        self.assertIn("| 3 (-) | 9 (-) |", out["reply"])
        self.assertEqual(counted.k8s_calls(), [])              # nothing reads 0: not one extra call

    def test_only_a_cluster_with_both_counts_at_zero_is_looked_up(self):
        # 노드만 0 이거나 파드만 0 인 것은 Supervisor 통합이 값을 준 것이다 -- 그대로 적는다(생존 변이 622-13 M4).
        # Nodes alone or pods alone at 0 is a value the Supervisor integration gave: written as it is.
        for stats, cells in (({"Summary|NodeCount": 0, "Summary|PodCount": 5}, "| 0 (-) | 5 (-) |"),
                             ({"Summary|NodeCount": 3, "Summary|PodCount": 0}, "| 3 (-) | 0 (-) |")):
            with self.subTest(stats=stats):
                rest = site([gc("ga", "app")], [acc("k9", "acc-app"), node("x1", "app-np-aaa")], {"ga": stats})
                out = ask(rest, OVERVIEW)
                self.assertIn(cells, out["reply"])
                self.assertEqual(rest.k8s_calls(), [])
                self.assertNotIn(CHIP, out["next"])
                zero = ask(rest, CHIP)
                self.assertIn("0 으로 나오는 클러스터 없음", zero["reply"])
                self.assertEqual(rest.k8s_calls(), [])

    def test_the_extra_calls_are_one_listing_and_one_read_only_when_a_cluster_reads_zero(self):
        rest = lab()
        ask(rest, OVERVIEW)
        self.assertEqual(len(rest.k8s_calls()), 2, [p.url for p in rest.k8s_calls()])
        none = Rest()                                           # no Kubernetes integration at all: the listing only
        ask(none, OVERVIEW)
        self.assertEqual(len(none.k8s_calls()), 1)
        for q in ("Supervisor 노드 상태", "실행 안 되는 파드 있어?", "VKS 알림 있어?", "Supervisor 서비스 상태"):
            with self.subTest(q=q):
                other = lab()
                ask(other, q)
                self.assertEqual(other.k8s_calls(), [])

    def test_an_account_value_of_zero_or_none_is_shown_as_the_node_objects_and_said_so(self):
        # 622-11: 계정의 NodeCount 0 을 그대로 "0 (-)" 로 적으면 다시 "노드 없음" 이다.
        # 622-11: the account's NodeCount of 0 written "0 (-)" is "no nodes" all over again.
        for k_stats, text, pods in (({"Summary|NodeCount": 0, "Summary|PodCount": 0}, "1 (노드 객체 수, 계정 값 0)", "0"),
                                    (None, "1 (노드 객체 수)", "-"),
                                    ({"Summary|NodeCount": 2.5}, "1 (노드 객체 수)", "-")):
            with self.subTest(k_stats=k_stats):
                stats = {"ga": ZERO}
                if k_stats is not None:
                    stats["k9"] = k_stats
                rest = site([gc("ga", "app")], [acc("k9", "acc-app"), node("x1", "app-np-aaa")], stats)
                out = ask(rest, OVERVIEW)
                self.assertIn("| 1 (-) |", out["reply"])
                self.assertIn(text.split(" (", 1)[1].rstrip(")"), out["reply"].split("\n\n")[0])
                self.assertIn(f"| app | 0/0 | acc-app | {text} | {pods} |", ask(rest, CHIP)["reply"])


class TestAnotherAccountsNumbersAreNeverStated(unittest.TestCase):
    """622-1·6: 이름으로 잇는 것은 추정이다 -- 틀린 계정의 수를 단정하느니 "확인 못 함" 이다.
    Matching by name is an inference: "not confirmed" rather than another account's numbers."""

    PROD2 = {"Summary|NodeCount": 2, "Summary|PodCount": 55, "Summary|PodsNotRunningCount": 1}

    def test_a_cluster_whose_name_starts_another_does_not_take_that_clusters_account(self):
        # prod(0/0, 계정 없음) + prod-2(Supervisor 통합이 3/12 를 줌, 계정 acc-prod2): 0 인 것끼리만 머리를 견주면 prod 가
        # prod-2 의 노드를 가져가 "prod: 노드 2·파드 55" 라고 했다.
        # Compared among the zero clusters only, "prod" took the nodes of "prod-2" and read "2 nodes, 55 pods".
        extra = [acc("k9", "acc-prod2"), node("x1", "prod-2-np-aaa"), node("x2", "prod-2-cp-bbb")]
        for gb in ({"Summary|NodeCount": 3, "Summary|PodCount": 12}, ZERO):
            with self.subTest(prod2=gb):
                rest = site([gc("ga", "prod"), gc("gb", "prod-2")], extra, {"ga": ZERO, "gb": gb, "k9": self.PROD2})
                reply = ask(rest, OVERVIEW)["reply"]
                self.assertIn("prod: 노드·파드 수 미수집(not collected)", reply)
                self.assertRegex(reply, r"\| prod \|[^\n]*\| - \(-\) \| - \(-\) \|")
                self.assertNotRegex(reply, r"\| prod \|[^\n]*55")
                for q, name in ((CHIP, ""), ("prod 노드 수가 0 인 이유", ""), (ASKED, "prod")):
                    with self.subTest(q=q, name=name):
                        zero = ask(rest, q, name)["reply"]
                        self.assertIn("| prod | 0/0 | 찾지 못함(none found) | - | - |", zero)
                        self.assertNotIn("| prod | 0/0 | acc-prod2", zero)

    def test_an_account_that_collects_something_else_too_is_not_this_clusters(self):
        # 계정 하나 = 클러스터 하나: 계정의 노드에 다른 것이 섞여 있으면 그 계정의 수는 이 클러스터의 수가 아니다.
        # One account = one cluster: with other nodes among the account's, its counts are not this cluster's.
        for stray in ("apple-np-1", "other-worker-1", "prod-2-np-aaa"):
            with self.subTest(stray=stray):
                rest = site([gc("ga", "app"), gc("gb", "prod-2")],
                            [acc("k9", "acc-mixed"), node("x1", "app-np-aaa"), node("x2", stray)],
                            {"ga": ZERO, "gb": ZERO, "k9": self.PROD2})
                reply = ask(rest, CHIP, "app")["reply"]
                self.assertIn("| app | 0/0 | 확인 못 함(not confirmed) | - | - |", reply)
                self.assertIn("그 계정이 다른 것도 수집", reply)
                self.assertNotIn("acc-mixed", reply)
                self.assertIn("| 0 (0) | 0 (0) |", ask(rest, OVERVIEW, "app")["reply"])   # what Operations gave

    def test_a_node_name_must_start_with_the_cluster_name_and_a_dash(self):
        # "app" 은 "apple-np-1" 의 머리이지만 그 노드의 클러스터가 아니다(생존 변이 622-13 M2).
        rest = site([gc("ga", "app")], [acc("k9", "acc-apple"), node("x1", "apple-np-1")], {"ga": ZERO, "k9": self.PROD2})
        self.assertIn("| app | 0/0 | 찾지 못함(none found) | - | - |", ask(rest, CHIP)["reply"])

    def test_the_cluster_name_is_matched_whatever_its_case(self):
        rest = site([gc("ga", "App-Prod")], [acc("k9", "acc-app"), node("x1", "app-prod-np-aaa")],
                    {"ga": ZERO, "k9": self.PROD2})
        self.assertIn("| App-Prod | 0/0 | acc-app | 2 | 55 |", ask(rest, CHIP)["reply"])

    def test_two_clusters_of_one_name_are_not_told_apart(self):
        # 622-6: 네임스페이스만 다른 같은 이름의 클러스터 둘 -- 어느 쪽의 계정인지 이름으로는 모른다.
        rest = site([gc("ga", "app"), gc("gb", "app")], [acc("k9", "acc-app"), node("x1", "app-np-aaa")],
                    {"ga": ZERO, "gb": ZERO, "k9": self.PROD2})
        out = ask(rest, OVERVIEW)
        self.assertIn("app: 노드·파드 수 0 -- Operations 가 이 클러스터 안을 수집하는지 확인 못 함"
                      "(not confirmed: 이름이 같은 클러스터 2개 -- 가리지 못함", out["reply"])
        self.assertNotIn("acc-app", out["reply"])
        self.assertEqual(out["reply"].count("| 0 (0) | 0 (0) |"), 2)
        self.assertEqual(out["next"][0], CHIP)
        self.assertEqual(len(rest.k8s_calls()), 1)             # the account's values are not even read

    def test_with_several_accounts_each_ones_children_say_which_nodes_are_its(self):
        a, b = acc("k8", "acc-a"), acc("k9", "acc-b")
        na, nb = node("x1", "app-np-aaa"), node("x2", "web-np-bbb")
        stats = {"ga": ZERO, "gb": ZERO, "k8": {"Summary|NodeCount": 1, "Summary|PodCount": 7},
                 "k9": {"Summary|NodeCount": 1, "Summary|PodCount": 9}}
        rest = site([gc("ga", "app"), gc("gb", "web")], [a, b, na, nb], stats, kids={"k8": [na], "k9": [nb]})
        reply = ask(rest, CHIP)["reply"]
        self.assertIn("| app | 0/0 | acc-a | 1 | 7 |", reply)
        self.assertIn("| web | 0/0 | acc-b | 1 | 9 |", reply)
        self.assertEqual(len(rest.k8s_calls()), 4)             # listing, two accounts' children, one stats read
        # 두 계정이 같은 클러스터를 가리키면 어느 쪽의 수도 쓰지 않는다(생존 변이 M9 의 자리).
        # Two accounts pointing at one cluster: neither one's numbers are used.
        both = site([gc("ga", "app")], [a, b, na, node("x3", "app-np-ccc")], stats,
                    kids={"k8": [na], "k9": [node("x3", "app-np-ccc")]})
        reply = ask(both, CHIP)["reply"]
        self.assertIn("| app | 0/0 | 확인 못 함(not confirmed) | - | - |", reply)
        self.assertIn("이 클러스터를 가리키는 계정 2개", reply)
        # 자식 조회가 실패하면 그 계정을 건너뛰지 않고 모두 "확인 못 함". / A failed children read: all "not confirmed".
        broken = site([gc("ga", "app"), gc("gb", "web")], [a, b, na, nb], stats, kids={"k8": [na], "k9": "fail"})
        self.assertEqual(ask(broken, CHIP)["reply"].count("확인 못 함(not confirmed) |"), 2)

    def test_the_calls_do_not_grow_with_the_clusters_and_stop_at_the_account_cap(self):
        # 622-8: 클러스터 22개에 부모 조회 22번이었다 -- 계정 수만큼만, 상한을 넘으면 읽지 않고 "확인 못 함".
        def many(n_clusters, n_accounts):
            guests = [gc(f"g{i}", f"tkc-{i:02d}") for i in range(n_clusters)]
            accounts = [acc(f"ka{i}", f"acct-{i:02d}") for i in range(n_accounts)]
            nodes = [node(f"kx{i}", f"tkc-{i:02d}-np-a") for i in range(n_accounts)]
            stats = {f"g{i}": ZERO for i in range(n_clusters)}
            stats.update({f"ka{i}": {"Summary|NodeCount": 3, "Summary|PodCount": 40} for i in range(n_accounts)})
            return site(guests, accounts + nodes, stats, kids={f"ka{i}": [nodes[i]] for i in range(n_accounts)})
        rest = many(22, vks.K8S_ACCOUNTS_MAX)
        reply = ask(rest, CHIP)["reply"]
        self.assertEqual(len(rest.k8s_calls()), 1 + vks.K8S_ACCOUNTS_MAX + 1)
        self.assertIn("| tkc-00 | 0/0 | acct-00 | 3 | 40 |", reply)
        over = many(22, vks.K8S_ACCOUNTS_MAX + 1)
        reply = ask(over, CHIP)["reply"]
        self.assertEqual(len(over.k8s_calls()), 1)
        self.assertIn(f"Kubernetes 통합 계정 {vks.K8S_ACCOUNTS_MAX + 1}개 -- 한 번에 {vks.K8S_ACCOUNTS_MAX}개까지만 확인", reply)
        self.assertNotIn("찾지 못함", reply)

    def test_nodes_that_no_longer_exist_are_not_counted(self):
        gone = node("kn9", "pais-c0965260-old-node", gone=True)
        reply = ask(lab_plus(gone), CHIP)["reply"]
        self.assertIn("| pais-c0965260 | 0/0 | 찾지 못함(none found) |", reply)


def lab_plus(*more):
    return Rest(extra=[ACCOUNT] + NODES + list(more))


class TestAFailedOrPartialReadIsNotNoAccount(unittest.TestCase):
    """622-12: 읽지 못한 것을 "찾지 못함" 이라고 하지 않는다. / What was not read is never "none found"."""

    def check(self, rest, why):
        out = ask(rest, OVERVIEW)
        self.assertTrue(out.get("ok"), out)                      # the overview itself still answers
        reply = out["reply"]
        self.assertIn("Operations 가 이 클러스터 안을 수집하는지 확인 못 함(not confirmed: " + why, reply)
        self.assertNotIn("미수집(not collected) --", reply)
        self.assertNotIn("찾지 못함", reply)
        self.assertIn("| 0 (0) | 0 (0) |", reply)              # what Operations gave; the line says it is unconfirmed
        self.assertEqual(out["next"][:2], [vks.ALERTS_NEXT, CHIP])
        got = ask(rest, CHIP)["reply"]
        self.assertIn("| pais-c0965260 | 0/0 | 확인 못 함(not confirmed) | - | - |", got)
        self.assertNotIn("찾지 못함", got)

    def test_a_failed_lookup(self):
        for mode in (500, 401, "raise"):
            with self.subTest(mode=mode):
                self.check(lab(k8s_fails=mode), "Kubernetes 통합 조회 실패, lookup failed")

    def test_a_body_without_the_list(self):
        for body in ("oops", {}, {"resourceList": None}):
            with self.subTest(body=body):
                self.check(lab(listing=lambda _b, body=body: body), "Kubernetes 통합 목록 본문 비정상")

    def test_a_listing_cut_at_the_first_page(self):
        def first_only(body):
            return {"resourceList": body["resourceList"][:1], "pageInfo": {"totalCount": 9000}}
        self.check(lab(listing=first_only), "Kubernetes 통합 목록이 잘림")

    def test_a_failed_stats_read_of_the_account(self):
        class NoStats(Rest):
            async def send(self, prepared):
                if prepared.url.endswith("/stats/latest/query") and "k1" in (prepared.body or {}).get("resourceId", []):
                    self.sent.append(prepared)
                    return 500, {}, {}
                return await super().send(prepared)
        self.check(NoStats(extra=[ACCOUNT] + NODES), "Kubernetes 통합 조회 실패")


class TestTheAnswerStaysInsideTheCap(unittest.TestCase):
    """622-3: 수집되는 클러스터마다 한 문장이 붙어 22개면 머리줄만 3,429자·표 0행이었다(main 2,776자·19행).
    One sentence per collected cluster: with 22 the first line alone was 3,429 characters and no row was left."""

    @staticmethod
    def many(n, accounts):
        guests = [gc(f"gx{i}", f"tkc-team{i:02d}-prod") for i in range(n)]
        stats = {f"gx{i}": ZERO for i in range(n)}
        extra, kids = [], {}
        if accounts:
            for i in range(n):
                a, nd = acc(f"ka{i}", f"acct-team{i:02d}"), node(f"kx{i}", f"tkc-team{i:02d}-prod-np-a")
                extra += [a, nd]
                kids[f"ka{i}"] = [nd]
                stats[f"ka{i}"] = {"Summary|NodeCount": 3, "Summary|PodCount": 40, "Summary|PodsNotRunningCount": 0}
        return site(guests, extra, stats, alerts=V.ALERTS, kids=kids)

    def test_no_answer_goes_over_the_cap_from_one_cluster_to_forty(self):
        for cap in (1000, 1500, 2800):
            for n in list(range(1, 13)) + [16, 20, 22, 30, 40]:
                for accounts in (False, True):
                    for q in (OVERVIEW, CHIP):
                        with self.subTest(cap=cap, n=n, accounts=accounts, q=q):
                            out = ask(self.many(n, accounts), q, cap=cap)
                            self.assertTrue(out.get("ok"), out)
                            self.assertLessEqual(wire_len(out), cap)
                            self.assertNotIn("\x00", out["reply"])

    def test_a_first_line_longer_than_the_cap_is_cut_and_says_so(self):
        # 행과 칩을 다 빼도 첫 줄이 상한보다 길면(main 도 그랬다: 42개에 상한 1,500 에서 1,642자) 끝을 줄이고 그렇게 적는다.
        # With every row and chip gone the first line can still be over (main: 1,642 for a cap of 1,500 with 42).
        for cap in (500, 700):
            with self.subTest(cap=cap):
                out = ask(self.many(22, False), OVERVIEW, cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                self.assertTrue(out["reply"].endswith("…(상한으로 줄임, cut at the size cap)"), out["reply"][-60:])

    def test_the_remark_does_not_cost_the_table_its_rows(self):
        # main(0 인 클러스터의 이름을 모두 적던 때): 22개에 상한 2,800 에서 19행, 42개에 14행, 상한 1,500 에서는 0행.
        # main (which listed every zero cluster's name): 19 rows of 22 at a cap of 2,800, 14 of 42, none at 1,500.
        for n, cap, least in ((8, 2800, 8), (20, 2800, 20), (22, 2800, 19), (40, 2800, 14), (22, 1500, 2), (8, 1500, 2)):
            for accounts in (False, True):
                with self.subTest(n=n, cap=cap, accounts=accounts):
                    rest = self.many(n, accounts)
                    self.assertGreaterEqual(len(table(ask(rest, OVERVIEW, cap=cap)["reply"])), least)

    def test_many_collected_clusters_share_one_sentence_and_a_cut_table_gets_the_short_form(self):
        rest = self.many(vks.K8S_ACCOUNTS_MAX, True)
        head = ask(rest, OVERVIEW)["reply"].split("\n\n")[0]
        self.assertEqual(head.count("노드·파드 수는"), 1)
        self.assertIn("tkc-team00-prod, tkc-team01-prod, tkc-team02-prod 외 5개: 노드·파드 수는 각 클러스터의 Kubernetes 통합 "
                      "계정 값", head)
        short = ask(self.many(22, False), OVERVIEW, cap=1500)["reply"].split("\n\n")[0]
        self.assertIn("노드·파드 수가 0 으로 온 VKS 클러스터 22개(Supervisor 통합의 값): 미수집 22개", short)


class TestWhichSentences(unittest.TestCase):

    def test_the_follow_up_is_taken_and_its_neighbours_are_left_where_they_were(self):
        for q in YES:
            with self.subTest(q=q):
                self.assertTrue(vks.asks_zero(q))
                self.assertTrue(vks.asks(q))
                self.assertFalse(vks.unsupported(q))
                self.assertEqual(vks.view(q), "zero")
        for q in NO:
            with self.subTest(q=q):
                self.assertFalse(vks.asks_zero(q))
                self.assertNotEqual(vks.view(q), "zero")

    def test_a_name_that_is_no_vks_cluster_keeps_the_sentence_out(self):
        # 622-2: "ks-mgmt-cl01 노드 수가 0 인 이유" 는 컴퓨트 클러스터의 호스트를 묻는 말이다 -- 글자로는 VKS 클러스터 이름과
        # 가릴 수 없어 목록을 읽은 뒤에 가린다. main 과 같은 답(no_match)으로 내려간다.
        # A compute cluster's name cannot be told from a VKS cluster's by its letters: decided after the listing.
        for q, name in (("ks-mgmt-cl01 노드 수가 0 인 이유", ""), ("ks-mgmt-cl01 노드 수가 0 인 이유", "ks-mgmt-cl01"),
                        (ASKED, "ks-mgmt-cl01"), ("db-01 노드 수가 0 인 이유", "")):
            with self.subTest(q=q, name=name):
                rest = lab()
                out = ask(rest, q, name)
                self.assertNotEqual((out.get("used") or {}).get("view"), "zero", out)
                self.assertFalse(out.get("ok"), out)
                self.assertEqual(rest.k8s_calls(), [])
        # 이름꼴이 아닌 `name`(모델이 넣는 군말)은 전처럼 "그 이름 없음 -- 전체 기준". / A `name` that is no name-like word.
        self.assertIn("'없는이름' 이름의 객체 없음", ask(lab(), ASKED, "없는이름")["reply"])

    def test_without_any_vks_cluster_a_sentence_with_no_kubernetes_word_is_not_this_modules(self):
        # 622-9: VKS 가 없는 환경의 "why is the node count 0" 이 "Operations 에 GuestCluster 객체 0개" 였다.
        for objects in ([], BASE):
            for q in (ASKED, "왜 노드가 0개야"):
                with self.subTest(q=q, objects=len(objects)):
                    rest = Rest(objects=objects)
                    out = ask(rest, q)
                    self.assertEqual(out.get("error"), "no_match", out)
                    self.assertNotIn("GuestCluster", str(out))
                    self.assertEqual(len(rest.sent), 1)          # the one listing that told
            out = ask(Rest(objects=objects), CHIP)               # with the VKS word it is this module's: no data
            self.assertEqual(out.get("error"), "no_data", out)

    def test_a_cluster_named_in_the_sentence_or_the_argument_narrows_the_answer(self):
        for q, name in (("pais-c0965260 노드 수가 0 인 이유", ""), (ASKED, "pais-c0965260")):
            with self.subTest(q=q, name=name):
                reply = ask(lab(), q, name)["reply"]
                self.assertIn("VKS 클러스터 1개 중 1개", reply)
                self.assertNotIn("| kubernetes-cluster-2zt4 |", reply)

    def test_when_nothing_reads_zero_the_answer_says_so(self):
        rest = Rest(stats=dict(V.STATS, g1={"Summary|NodeCount": 3, "Summary|PodCount": 9}))
        out = ask(rest, ASKED)
        self.assertIn("노드·파드 수가 0 으로 나오는 클러스터 없음", out["reply"])
        self.assertEqual(rest.k8s_calls(), [])

    def test_other_reasons_are_still_declined(self):
        for q in ("VKS 클러스터가 YELLOW 인 이유", "파드 재시작 원인", "Supervisor 노드 수가 0 인 이유",
                  "harbor-database-0 파드 원인", "0시부터 파드가 안 뜨는 이유", "파드 CPU 사용률이 0 으로 나오는 이유",
                  "etcd 노드 수가 0 인 이유", "VKS 클러스터 메트릭 수집 안 되는 원인"):
            with self.subTest(q=q):
                self.assertEqual(ask(lab(), q).get("error"), "not_supported")

    def test_a_long_sentence_is_judged_in_no_time(self):
        # 622-7: `수집\\s*(…)?\\s*` 는 공백 16,000자에 3.1초였다. / 3.1 seconds on 16,000 spaces.
        for q in ("VKS 클러스터 수집" + " " * 20000 + "x", "노드 수" + " " * 20000 + "0 인 이유",
                  ("vks 수집 " * 3000), ("노드 0 " * 3000) + "왜", "0 nodes " * 3000 + "why"):
            vks._asks_zero.cache_clear()
            began = time.time()
            vks.asks(q)
            vks.view(q)
            vks.unsupported(q)
            self.assertLess(time.time() - began, 0.5, q[:20])


if __name__ == "__main__":
    unittest.main()
