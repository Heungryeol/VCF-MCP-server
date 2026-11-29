"""The 159 lab run of 2026-11-03, two answers that were quietly wrong:

#220  "<클러스터> 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘" had no route of its own.
      The `clusters` sweep took it and answered with the cluster summary (in the lab,
      the VM list under it); blocking that sent the sentence to the VM name search,
      because "포함" alone was enough to match it. Neither answer was about hosts.

#221  "ks-mgmt-vds01 분산 스위치 상세 정보 보여줘" arrives with name="ks-mgmt-vds01".
      A name used to drop the sweep in favour of a REST lookup -- but vCenter REST has
      no distributed-switch endpoint, so the lookup failed and the answer was
      "'ks-mgmt-vds01' 이라는 이름의 객체가 없습니다" for a switch that is right there.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1103
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp.config import Config                     # noqa: E402
from vcenter_mcp.spec_index import ApiIndex               # noqa: E402
from vcenter_mcp.tools import (                       # noqa: E402
    ToolService, slim_result, _NO_REST_ENDPOINT, dvs_headline, portgroup_headline,
    name_search_headline, unfiltered_once_key)
from vcenter_mcp.vim_client import (                      # noqa: E402
    match_fleet_query, _host_build_refine, cluster_name_in_request, _by_named_row, name_needle,
    _name_refine)


def build():
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                 enable_vim=True, lean_tools=True, turn_memory="off")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


def ask(question, **kw):
    svc = build()                      # a fresh service per question: no turn memory to inherit
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


def key_of(question):
    return getattr(match_fleet_query(question), "key", None)


def rows_of(out):
    return [ln for ln in str(out.get("data", {}).get("table", "")).split("\n")
            if ln.startswith("| ") and not ln.startswith("|---") and not ln.startswith("| name")]


# ------------------------------------------------------- #220: a cluster's hosts
class TestAClustersHostsAreHostsNotTheCluster(unittest.TestCase):

    def test_the_sentences_asking_for_a_clusters_hosts_reach_the_host_sweep(self):
        for q in ("ks-mgmt-cl01 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘",
                  "rainbow-cluster 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘",
                  "ks-mgmt-cl01 클러스터의 ESXi 호스트 보여줘"):
            self.assertEqual(key_of(q), "cluster_hosts", q)

    def test_a_bare_host_list_still_goes_to_the_rest_list(self):
        # The sweep costs a full property collect; "호스트 목록" has always been REST's.
        for q in ("ESXi 호스트 목록 보여줘", "호스트 목록 보여줘"):
            self.assertIsNone(key_of(q), q)

    def test_the_cluster_sweep_keeps_the_sentences_that_are_about_the_cluster(self):
        for q in ("클러스터 목록 보여줘", "mgmt-cluster 클러스터 호스트 수", "ks-mgmt-cl01 클러스터 정보 보여줘"):
            self.assertEqual(key_of(q), "clusters", q)

    def test_the_neighbouring_sweeps_did_not_move(self):
        for q in ("vCenter 버전 알려줘", "ESXi 빌드 업그레이드 대상 호스트 알려줘"):
            self.assertEqual(key_of(q), "host_builds", q)
        self.assertEqual(key_of("클러스터별 vSAN 폴트 도메인"), "vsan_fault_domains")

    def test_a_host_question_is_not_a_vm_name_search(self):
        # "포함" was the whole of vm_name_search's trigger, so a host sentence matched it.
        self.assertNotEqual(key_of("ks-mgmt-cl01 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘"), "vm_name_search")

    def test_the_vm_name_search_itself_still_works(self):
        for q in ("test 들어간 VM 보여줘", "bvx 포함된 가상머신 찾아줘", "vm names containing test"):
            self.assertEqual(key_of(q), "vm_name_search", q)

    def test_the_table_is_narrowed_to_the_cluster_the_sentence_names(self):
        rows = [{"name": "esx01", "cluster": "rainbow-cluster"},
                {"name": "esx02", "cluster": "rainbow-cluster"},
                {"name": "esx90", "cluster": "mgmt-cluster"}]
        kept = _host_build_refine(rows, "mgmt-cluster 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘")
        self.assertEqual([r["name"] for r in kept], ["esx90"])

    def test_a_cluster_name_no_host_carries_gives_the_whole_table_not_an_empty_one(self):
        # Rule 1: an empty table must never be spoken as "없음". The name may be wrong,
        # or the host may sit outside a cluster.
        rows = [{"name": "esx01", "cluster": "rainbow-cluster"},
                {"name": "esx02", "cluster": "rainbow-cluster"}]
        kept = _host_build_refine(rows, "ks-mgmt-cl01 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘")
        self.assertEqual([r["name"] for r in kept], ["esx01", "esx02"])

    def test_without_a_cluster_name_the_refine_is_what_it_was(self):
        rows = [{"name": "esx01", "cluster": "rainbow-cluster",
                 "product": "VMware ESXi 9.0.0 build-24500000"},
                {"_vcenter": True, "name": "vcsa", "cluster": "",
                 "product": "VMware vCenter Server 9.1.0.0"}]
        self.assertEqual([r["name"] for r in _host_build_refine(rows, "호스트 버전 알려줘")], ["esx01"])
        self.assertEqual(cluster_name_in_request("호스트 버전 알려줘"), "")

    def test_a_table_that_was_not_narrowed_says_so(self):
        """좁혀지지 않은 표에 "4대가 해당합니다" 를 붙이면, 묻지도 않은 클러스터의 호스트를
        물어본 클러스터의 것으로 단정한다 -- 빈 표보다 나쁘다(QA V1, 2026-11-03)."""
        out = ask("ks-mgmt-cl01 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘")
        head = str(out.get("headline") or "")
        self.assertIn("ks-mgmt-cl01", head)
        self.assertIn("호스트가 없어", head)
        self.assertIn("이름을 확인해 주세요", head)
        self.assertNotIn("가 해당합니다", head)

    def test_the_headline_calls_hosts_hosts(self):
        """제 머리말이 없으면 `_subject_label` 이 "host" 보다 "cluster" 를 먼저 맞춰 호스트 표 위에
        "클러스터 5대를 표시합니다" 가 붙었다 -- 수량도 주체도 틀리다(QA V2)."""
        head = str(ask("rainbow-cluster 클러스터의 ESXi 호스트 보여줘").get("headline") or "")
        self.assertIn("호스트 4대", head)
        self.assertNotIn("클러스터 5대", head)
        self.assertNotIn("클러스터 4대", head)

    def test_the_build_mix_warning_survives(self):
        """빌드 혼재 ❗ 와 "최신 대조는 KB 가 있을 때만" 꼬리말은 업그레이드 질문의 첫 줄이다(QA V2)."""
        head = str(ask("rainbow-cluster 클러스터의 ESXi 호스트 보여줘").get("headline") or "")
        self.assertIn("❗", head)
        self.assertIn("빌드가 섞여 있습니다", head)
        self.assertIn("최신 버전·VMSA 대조는", head)

    def test_a_host_name_beside_this_sweep_still_gets_its_version(self):
        """by_name 이 없으면 이름 때문에 전수 조회가 버려지고 REST 가 연결·전원만 담긴 표로 답했다 --
        물어본 버전이 응답에 아예 없다(QA V3)."""
        out = ask("esx11 ESXi 버전과 클러스터 확인해줘", name="esx11.rainbow.lab")
        self.assertNotIn("error", out, out)
        self.assertEqual((out.get("used") or {}).get("source"), "vsphere-sdk", out.get("used"))
        table = str(out.get("data", {}).get("table", ""))
        for column in ("version", "build", "cluster"):
            self.assertIn(column, table.split("\n")[0], column)

    def test_a_host_shaped_name_is_still_a_host(self):
        """`esx-cl01`·`cl01-esx05`·`esx09-cl01` 은 클러스터 모양으로 읽히지만 호스트다. 거르는 말로
        두면 그 이름의 호스트를 물었을 때 not_found 대신 전수 표가 나간다(QA 가 구/신 동일을 확인한 자리)."""
        for name, question in (("esx-cl01", "esx-cl01 호스트 하드웨어 정보"),
                               ("cl01-esx05", "cl01-esx05 호스트 하드웨어 정보"),
                               ("esx09-cl01", "esx09-cl01 호스트 업링크")):
            out = ask(question, name=name)
            self.assertEqual(out.get("error"), "not_found", f"{name}: {out}")

    def test_a_cluster_question_does_not_lose_the_cluster_warning(self):
        """"호스트는" 은 조사형이라 너무 넓었다: clusters 를 끄고 REST 목록으로 떨어져 클러스터
        상태 주의 경고를 잃었다(QA V4)."""
        self.assertEqual(key_of("클러스터 상태 보여줘 호스트는 정상이야?"), "clusters")

    def test_the_plain_name_search_phrasings_still_work(self):
        """VM 낱말을 required 로 더하면서 "서버"·"이름" 표현이 no_match 가 됐다(QA V5)."""
        for q in ("이름에 test 들어간 서버 보여줘", "test 들어간 이름 보여줘"):
            self.assertEqual(key_of(q), "vm_name_search", q)
        self.assertIsNone(key_of("bvx 들어간 호스트 있어?"))      # 호스트 문장은 여전히 아니다

    def test_the_answer_is_the_hosts_of_that_cluster_with_their_build(self):
        out = ask("rainbow-cluster 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘")
        self.assertNotIn("error", out, out)
        self.assertEqual(len(rows_of(out)), 4)              # the four hosts, not the vCenter line
        table = str(out.get("data", {}).get("table", ""))
        self.assertIn("esx11", table)
        for column in ("version", "build", "cluster"):
            self.assertIn(column, table.split("\n")[0], column)
        self.assertNotIn("ks-vcs9-mgmt", table)

    def test_a_cluster_the_lab_does_not_have_says_the_hosts_it_does_have(self):
        out = ask("ks-mgmt-cl01 클러스터에 포함된 ESXi 호스트 상세 정보 보여줘")
        self.assertNotIn("error", out, out)
        self.assertEqual(len(rows_of(out)), 4)


# ------------------------------------------- #221: a name with no REST endpoint behind it
class TestANamedDistributedSwitchKeepsTheSweep(unittest.TestCase):

    def test_the_named_switch_is_answered_not_reported_missing(self):
        out = ask("ks-mgmt-vds01 분산 스위치 상세 정보 보여줘", name="ks-mgmt-vds01")
        self.assertNotIn("error", out, out)
        self.assertEqual((out.get("used") or {}).get("source"), "vsphere-sdk", out.get("used"))
        table = str(out.get("data", {}).get("table", ""))
        self.assertIn("ks-mgmt-vds01", table)
        for column in ("version", "mtu", "uuid"):
            self.assertIn(column, table.split("\n")[0], column)

    def test_the_same_question_without_a_name_is_unchanged(self):
        out = ask("분산 스위치 목록 보여줘")
        self.assertNotIn("error", out, out)
        self.assertEqual((out.get("used") or {}).get("source"), "vsphere-sdk", out.get("used"))

    def test_the_guard_covers_only_the_kinds_rest_cannot_look_up(self):
        # Widening this tuple would quietly take names away from REST, which is the right
        # route wherever vCenter has an endpoint for the kind. `dvportgroup_list` is in it
        # for the same reason as `dvs_list` (no REST endpoint), but no sentence reaches the
        # guard through it today: a named portgroup question is taken by the `vm_network`
        # sweep and the name lookup first (filed separately, 2026-11-03).
        self.assertEqual(_NO_REST_ENDPOINT, ("dvs_list", "dvportgroup_list"))


# --------------------------------------------- 159 랩: vDS 가 4개인데 이름이 그중에 없었다
class TestANamedSwitchIsNarrowedOrSaidSo(unittest.TestCase):
    """159(2026-11-03): "ks-mgmt-vds01 분산 스위치 상세 정보" 에 스위치 4개가 통째로 나갔다.
    랩의 실제 이름은 ks-mgmt-cl01-vds01 등이어서 물어본 이름은 그중에 없었는데, 답은
    "분산 스위치 4개를 표시합니다" 뿐이라 그중 하나가 자기 것으로 읽힌다(QA V6)."""

    LAB = [{"name": n} for n in ("ks-mgmt-cl01-vds01", "ks-mgmt-cl01-vds02", "VDS-ESX09", "VDS-ESX10")]

    def test_the_named_switch_is_the_only_row_left(self):
        kept = _by_named_row(self.LAB, "ks-mgmt-cl01-vds02 분산 스위치 상세 정보 보여줘")
        self.assertEqual([r["name"] for r in kept], ["ks-mgmt-cl01-vds02"])

    def test_a_name_no_switch_carries_keeps_the_whole_table(self):
        kept = _by_named_row(self.LAB, "ks-mgmt-vds01 분산 스위치 상세 정보 보여줘")
        self.assertEqual(len(kept), 4)          # 빈 표를 "없음" 으로 말하지 않는다(규칙 1)

    def test_and_then_the_headline_says_the_name_was_not_found(self):
        head = dvs_headline(self.LAB, "ks-mgmt-vds01 분산 스위치 상세 정보 보여줘")
        self.assertIn("ks-mgmt-vds01", head)
        self.assertIn("없습니다", head)

    def test_the_headline_lists_the_names_that_do_exist(self):
        """없다는 말만 하면 운영자가 한 번 더 묻는다 -- "한 질문 한 호출" 과 어긋난다."""
        head = dvs_headline(self.LAB, "ks-mgmt-vds01 분산 스위치 상세 정보 보여줘")
        for name in ("ks-mgmt-cl01-vds01", "VDS-ESX10"):
            self.assertIn(name, head)
        self.assertIn("아래 표는 그 전체입니다", head)

    def test_a_matching_name_and_a_plain_list_say_nothing_extra(self):
        self.assertEqual(dvs_headline(self.LAB, "ks-mgmt-cl01-vds01 분산 스위치 보여줘"), "")
        self.assertEqual(dvs_headline(self.LAB, "분산 스위치 목록 보여줘"), "")


# ------------------------------------------- #227: 이름을 못 찾았는데 마지막 목록이 답이 된다
class TestANameNoCollectionHoldsIsNotAnswersWithAList(unittest.TestCase):
    """159(2026-11-03): "mgmt-pg 분산 포트그룹 보여줘" 에 데이터스토어 6개가 에러 없이 나갔다.
    이름으로 여섯 종류를 차례로 두드려 전부 빈손이었는데, 마지막 후보만 느슨해서 그 컬렉션의
    거르지 않은 목록이 답이 됐다 -- 어느 컬렉션이 마지막이냐에 따라 답이 달라지고, 그 표에는
    물어본 이름이 아예 없다(#227)."""

    def test_a_name_no_collection_can_confirm_is_not_called_absent(self):
        """이름 열이 없는 컬렉션만 남았으면 "없습니다" 가 아니라 "확인하지 못했습니다" 여야 한다.
        #227 의 strict 전환이 둘을 뭉갰다(QA 2026-11-03, F5) -- 규칙 1 의 반대 방향 위반이다."""
        svc = build()
        original = ToolService._resolve_by_name

        async def never_confirms(self, collection, name, select, budget, request="", strict_name=False):
            return {"error": "unverified_name",
                    "detail": f"{collection.full_path} returned rows with no name field"}

        ToolService._resolve_by_name = never_confirms
        try:
            out = slim_result(asyncio.run(
                svc.query(request="rows-with-no-name 정보 보여줘", name="rows-with-no-name", limit=20)))
        finally:
            ToolService._resolve_by_name = original
        self.assertEqual(out.get("error"), "unverified_name", out)
        self.assertIn("없다는 뜻이 아닙니다", str(out.get("headline")))

    def test_a_name_nothing_holds_ends_in_not_found(self):
        for question in ("mgmt-pg 분산 포트그룹 보여줘", "mgmt-pg 포트그룹 상세 정보 보여줘"):
            out = ask(question, name="mgmt-pg")
            self.assertEqual(out.get("error"), "not_found", f"{question}: {out}")
            self.assertIn("mgmt-pg", str(out.get("headline") or ""))

    def test_the_names_that_do_exist_still_resolve(self):
        self.assertNotIn("error", ask("bvx-testvm00 VM 정보 보여줘", name="bvx-testvm00"))
        self.assertNotIn("error", ask("esx11.rainbow.lab 호스트 정보 보여줘", name="esx11.rainbow.lab"))

    def test_a_plain_list_is_untouched(self):
        out = ask("데이터스토어 목록 보여줘")
        self.assertNotIn("error", out, out)
        self.assertIn("데이터스토어", str(out.get("headline") or ""))


# ------------------------------- #230: 인증 제도 질문에 VM 이름을 요구하지 않는다
class TestACertificationQuestionIsNotAnInventoryQuestion(unittest.TestCase):
    """QA 교차 확인(2026-11-03): 같은 질문에 NSX 는 KISA 안내를, vCenter 는 "이름을 함께 말해
    주세요 (예: bvx-dev 디스크 목록 보여줘)" 를 답했다. 통합 엔드포인트에서 도구 선택은 모델이
    하므로, 제품 이름만 바꿔도 답이 갈린다(#230)."""

    def test_the_scheme_questions_are_recognised(self):
        from vcenter_mcp.roadmap import unsupported_topic
        for q in ("vSphere 보안기능확인서 있어?", "vCenter CC 인증 취득 했나요?",
                  "VCF 가 CSAP 인증 받았는지 알려줘", "공통평가기준 인증 현황"):
            self.assertEqual(getattr(unsupported_topic(q), "key", None), "security-certification", q)

    def test_the_answer_names_no_owner(self):
        from vcenter_mcp.roadmap import as_result, unsupported_topic
        out = as_result(unsupported_topic("vSphere 보안기능확인서 있어?"))
        self.assertNotIn("owned_by", out)
        self.assertIn("KISA", str(out.get("suggested_reply")))
        self.assertIn("Do not name a product as the owner", str(out.get("note")))

    def test_the_examples_in_the_reply_are_questions_this_server_answers(self):
        """안내문이 "이 서버가 답한다" 고 단언하는 예시는 실제로 답해야 한다. 전에는 거기에
        "vCenter 인증서 만료일" 이 있었는데, 그 문장은 #230 이 지목한 나쁜 되물음으로 끝났다
        (QA 2026-11-03, F9). 문구만 보지 말고 돌려 본다."""
        from vcenter_mcp.roadmap import as_result, unsupported_topic
        reply = str(as_result(unsupported_topic("vSphere 보안기능확인서 있어?")).get("suggested_reply"))
        for example in ("ESXi 호스트 목록", "클러스터 현황", "데이터스토어 용량"):
            self.assertIn(example, reply)
            out = ask(example)
            self.assertNotIn("error", out, f"{example}: {out}")

    def test_the_reply_does_not_claim_this_server_reads_logs(self):
        """이 서버는 로그를 읽지 않고 로그·이벤트 주제는 Logs 로 넘긴다. 안내문이 로그도 답한다고
        말하면 그 다음 질문이 틀린 제품으로 간다(QA 2026-11-03, F11)."""
        from vcenter_mcp.roadmap import as_result, unsupported_topic
        reply = str(as_result(unsupported_topic("vSphere 보안기능확인서 있어?")).get("suggested_reply"))
        self.assertIn("구성·상태만", reply)
        self.assertIn("Operations for Logs", reply)

    def test_the_instruction_says_not_to_guess_whether_it_is_certified(self):
        """NSX·Ops 는 그렇게 적는데 vCenter 만 "값을 추측하지 말라" 였다(QA 2026-11-03, F10)."""
        from vcenter_mcp.roadmap import as_result, unsupported_topic
        note = str(as_result(unsupported_topic("vSphere 보안기능확인서 있어?")).get("note"))
        self.assertIn("do not state or guess whether the product", note)

    def test_a_certificate_question_is_still_this_servers_own(self):
        """"cc인증" 은 "ecc인증서" 의 꼬리이기도 하다. NSX 에서 같은 충돌로 회귀가 났다(#219)."""
        from vcenter_mcp.roadmap import unsupported_topic
        for q in ("ECC 인증서 적용 방법", "vCenter 인증서 교체 방법", "vCenter 인증서 만료일 알려줘",
                  "ESXi 호스트 목록 보여줘"):
            self.assertIsNone(unsupported_topic(q), q)


# ---------------------------- 159 3차: 없는 포트그룹 이름이 VM 109대 표로 나갔다
class TestANamedPortGroupIsFoundOrSaidSo(unittest.TestCase):
    """159(2026-11-03, 3차): "mgmt-pg 분산 포트그룹 보여줘" 가 VM 109대의 네트워크 표로 나갔다.
    랩에 그런 포트그룹이 없는데, 그 표에는 물어본 이름이 한 줄도 없다 -- 분산 스위치 쪽과 같은 결함."""

    VM_ROWS = [{"name": "vm1", "networks": ["ks-mgmt-cl01-vds01-pg-vm-mgmt"]},
               {"name": "vm2", "networks": ["VDS-ESX09-HoloPG"]}]

    def test_the_headline_says_the_port_group_is_not_there(self):
        head = portgroup_headline(self.VM_ROWS, "mgmt-pg 분산 포트그룹 보여줘", "vm_network")
        self.assertIn("mgmt-pg", head)
        self.assertIn("없습니다", head)
        self.assertIn("ks-mgmt-cl01-vds01-pg-vm-mgmt", head)

    def test_a_port_group_that_is_there_says_nothing_extra(self):
        self.assertEqual(
            portgroup_headline(self.VM_ROWS, "VDS-ESX09-HoloPG 에 붙은 VM 보여줘", "vm_network"), "")
        self.assertEqual(portgroup_headline(self.VM_ROWS, "VM 네트워크 보여줘", "vm_network"), "")

    def test_a_cluster_name_is_not_called_a_missing_port_group(self):
        """하이픈 토큰 전부를 보면 "ks-mgmt-cl01" 까지 "없는 포트그룹" 이 된다."""
        self.assertEqual(
            portgroup_headline(self.VM_ROWS, "ks-mgmt-cl01 클러스터의 VM 네트워크 보여줘", "vm_network"), "")

    def test_the_same_rule_covers_the_port_group_list(self):
        rows = [{"name": "pg-vlan-100"}, {"name": "VDS-ESX09-PG"}]
        self.assertIn("mgmt-pg", portgroup_headline(rows, "mgmt-pg 분산 포트그룹 보여줘", "dvportgroup_list"))
        # 있는 이름에는 "없습니다" 가 붙지 않는다. 수량 한 줄은 붙는다 -- 그것이 없으면 모델이
        # "2 of 2 matched" 를 한국어 답에 섞어 쓴다(159 f, 2026-11-03).
        self.assertEqual(portgroup_headline(rows, "VDS-ESX09-PG 포트그룹 보여줘", "dvportgroup_list"), "")


# ------------------------------------------- QA 2026-11-03: 네 제품의 CC 인증 경계
class TestTheCertificationGuardReadsTheOriginalText(unittest.TestCase):
    """글자만 남긴 문장에서 보면 "vSphere CC 인증" 이 "vspherecc인증" 이 되어, "ecc인증서" 를 빼려던
    (?<!e) 가 **e 로 끝나는 제품 이름을 전부** 함께 뺐다. 반대로 "xcc인증서"(Lenovo BMC)는 걸렸다
    (QA 2026-11-03, F1·F6). 같은 정규식이 네 제품에 사본으로 있어 한쪽만 고치면 다시 어긋난다."""

    def key_of(self, sentence):
        from vcenter_mcp.roadmap import unsupported_topic
        return getattr(unsupported_topic(sentence), "key", None)

    def test_a_product_name_ending_in_e_is_not_excluded(self):
        for q in ("vSphere CC 인증 현황 알려줘", "VMware CC 인증 받았어?", "Edge CC 인증 받았어?",
                  "vRealize CC 인증 현황", "NSX CC 인증 취득 했나요?", "vCenter CC 인증 취득 했나요?"):
            self.assertEqual(self.key_of(q), "security-certification", q)

    def test_an_elliptic_curve_certificate_is_still_this_servers_own(self):
        for q in ("ECC 인증서 적용 방법", "RSA 와 ECC 인증서 차이"):
            self.assertIsNone(self.key_of(q), q)

    def test_a_lenovo_xcc_certificate_is_not_a_certification_scheme(self):
        """`<호스트>-xcc` 는 실제 BMC 호스트명 관례다. 이 저장소는 XCC 를 1급 주제로 다룬다."""
        for q in ("XCC 인증서 만료일 알려줘", "Lenovo XCC 인증서 오류 로그", "esx08-xcc 인증서 만료 로그 보여줘"):
            self.assertNotEqual(self.key_of(q), "security-certification", q)

    def test_the_csap_sentence_where_the_scheme_is_only_the_reason_stays_out(self):
        self.assertIsNone(self.key_of("CSAP 인증 모의침투 취약점 대응을 위해 특정 경로 리다이렉션 설정 가능 여부"))
        self.assertEqual(self.key_of("VCF 가 CSAP 인증 받았는지 알려줘"), "security-certification")


# ------------------------------------------- QA 2026-11-03: 이름 부분 검색
class TestANameSearchNarrowsOrSaysItCouldNot(unittest.TestCase):
    """`vm_name_search` 의 required 를 넓히면서("서버"·"이름") 새 어순이 통과하기 시작했는데
    `_name_refine` 의 어순 패턴이 그만큼 넓지 않아, 거르지 않은 VM 표가 이름 검색의 답으로
    나갔다(QA 2026-11-03, F2) -- V1 에서 고친 것과 같은 결함을 V5 에서 새로 만든 것이다."""

    ROWS = [{"name": "test-vm01"}, {"name": "prod-db"}, {"name": "ks-app"}]

    def test_every_word_order_finds_the_needle(self):
        for q in ("이름에 test 들어간 서버 보여줘", "test 들어간 이름 보여줘",
                  "test 가 이름에 들어간 것 보여줘", "이름에 test 포함된 서버 알려줘",
                  'VMs with "test" in the name', "vm names containing test"):
            self.assertEqual(name_needle(q).lower(), "test", q)

    def test_the_rows_are_narrowed_to_it(self):
        for q in ("test 들어간 이름 보여줘", "prod 들어간 이름 알려줘"):
            kept = [r["name"] for r in _name_refine(self.ROWS, q)]
            self.assertEqual(len(kept), 1, f"{q}: {kept}")

    def test_a_sentence_with_no_needle_keeps_the_table_and_says_so(self):
        """빈 표는 "그런 VM 이 없다" 로 읽힌다(규칙 1). 표는 두고 머리말이 말한다."""
        self.assertEqual(len(_name_refine(self.ROWS, "VM 이름 검색")), 3)
        head = name_search_headline(self.ROWS, "VM 이름 검색")
        self.assertIn("찾을 이름을 뽑지 못해", head)
        self.assertEqual(name_search_headline(self.ROWS, "test 들어간 이름 보여줘"), "")


# ------------------------------------------- QA 2026-11-03: 포트그룹 판정
class TestAPortGroupVerdictSaysWhatItIsBasedOn(unittest.TestCase):
    """VM 이 하나도 안 붙은 포트그룹(vMotion·vSAN·관리 VMkernel PG)은 `vm_network` 표에 애초에
    없다. 그것을 "없습니다" 로 단정하면 정상 구성을 없다고 말하는 것이다(QA 2026-11-03, F3).
    그리고 이름 모양("-pg 로 끝남")으로 거르면 랩의 실제 이름이 전부 빠진다(F4)."""

    VM_ROWS = [{"name": "vm1", "networks": ["ks-mgmt-cl01-vds01-pg-vm-mgmt"]},
               {"name": "vm2", "networks": ["VDS-ESX09-HoloPG"]}]
    PG_ROWS = [{"name": "mgmt-pg"}, {"name": "vmotion-pg"}, {"name": "vsan-pg"}]

    def test_the_vm_table_verdict_names_its_own_basis(self):
        head = portgroup_headline(self.VM_ROWS, "dvpg-nosuch 분산 포트그룹 보여줘", "vm_network")
        self.assertIn("VM 이 붙어 있는 네트워크", head)
        self.assertIn("VM 이 없는 포트그룹은 이 표에 나오지 않습니다", head)
        self.assertNotIn("이름의 포트그룹이 없습니다", head)

    def test_the_port_group_table_may_say_it_plainly(self):
        head = portgroup_headline(self.PG_ROWS, "nosuch-pg 분산 포트그룹 보여줘", "dvportgroup_list")
        self.assertIn("이름의 포트그룹이 없습니다", head)
        self.assertEqual(portgroup_headline(self.PG_ROWS, "vmotion-pg 분산 포트그룹 보여줘",
                                            "dvportgroup_list"), "")

    def test_the_labs_real_name_shapes_are_caught(self):
        """커밋이 예로 든 실제 이름 둘 다 "-pg" 로 끝나지 않는다 -- 모양 규칙은 거기서 무력했다."""
        for q in ("VDS-ESX77-HoloPG 분산 포트그룹 보여줘",
                  "ks-mgmt-cl01-vds01-pg-vm-vmotion 분산 포트그룹 보여줘"):
            self.assertNotEqual(portgroup_headline(self.VM_ROWS, q, "vm_network"), "", q)

    def test_a_name_the_sentence_calls_something_else_is_left_alone(self):
        for q in ("web-pg VM 의 네트워크 보여줘", "app-pg 서버 네트워크 보여줘",
                  "ks-mgmt-cl01 클러스터의 분산 포트그룹 보여줘", "esx08.rainbow.lab 포트그룹 보여줘",
                  "VDS-ESX09-HoloPG 분산 포트그룹 보여줘"):
            self.assertEqual(portgroup_headline(self.VM_ROWS, q, "vm_network"), "", q)


# ------------------------------- QA 3차: 수정의 옆자리에서 난 것들
class TestTheWarningsDoNotFireOnWhatTheyDoNotKnow(unittest.TestCase):
    """두 회차 연속으로 "못 좁혔다" 안내가 엉뚱한 곳에 붙었다. 이번에는 넓히지 말고 좁힌다 --
    포트그룹 판정은 표가 아는 이름으로, 이름 검색은 문장이 이름을 말할 때만(QA 2026-11-03, N1~N5)."""

    def test_a_vm_name_is_not_called_a_missing_port_group(self):
        """"bvx-testvm01 의 포트그룹 보여줘" 가 그 VM 이름을 없는 포트그룹이라고 단정했다 --
        있는 객체를 없다고 말하는 것이다(N1)."""
        for q in ("bvx-testvm01 의 포트그룹 보여줘", "bvx-testvm01 이 쓰는 포트그룹 알려줘",
                  "rainbow-cluster 의 포트그룹 보여줘"):
            self.assertNotIn("없습니다", str(ask(q).get("headline") or ""), q)

    def test_a_port_group_asked_as_a_network_still_gets_the_warning(self):
        """운영자는 포트그룹을 "네트워크" 라고도 부른다(vSphere UI 의 Networks). 그 말을 빼 두었더니
        이름을 대고 물었는데 거르지 않은 VM 표가 아무 말 없이 나갔다(N2)."""
        self.assertIn("없습니다", str(ask("mgmt-pg 네트워크 보여줘").get("headline") or ""))

    def test_a_spec_word_is_not_read_as_a_name_to_search_for(self):
        """"메모리 64GB 포함 VM 목록" 의 64GB 를 찾을 말로 잡아 "0대가 해당합니다"(= 없다)로
        단정했다. 빈손을 "없음" 으로 바꾼 것과 같다(N3)."""
        for q in ("메모리 64GB 포함 VM 목록", "Windows 포함 VM 보여줘", "NVMe 들어간 장비 보여줘"):
            self.assertEqual(name_needle(q), "", q)
            self.assertNotIn("0대가 해당", str(ask(q).get("headline") or ""), q)

    def test_a_question_that_was_answered_is_not_told_to_ask_again(self):
        """"리소스풀에 포함된 VM 보여줘" 는 질문에 맞게 답하는데 "다시 물어봐 주세요" 가 붙었다 --
        규칙 2("한 질문 한 호출")에 역행한다(N4)."""
        self.assertNotIn("다시 물어봐", str(ask("리소스풀에 포함된 VM 보여줘").get("headline") or ""))

    def test_the_name_word_still_turns_the_search_on(self):
        """좁히면서 잃으면 안 되는 쪽."""
        self.assertEqual(name_needle("test 들어간 이름 보여줘").lower(), "test")
        self.assertEqual(name_needle("이름에 test 들어간 서버 보여줘").lower(), "test")
        self.assertIn("다시 물어봐", name_search_headline([{"name": "a"}], "이름에 e 들어간 VM 보여줘"))

# ------------- #236 곁가지 (159 2026-11-04): name=esx08 을 주고도 "어떤 대상을 말씀하시는지" 되물었다
class TestAPointerSentenceWithTheHostNamedIsNotAskedBack(unittest.TestCase):
    """"그 호스트의 VM 목록 보여줘" 에 모델이 name="esx08" 을 채워 보냈다. VM 전수 조회가 그 이름의 VM 이 없다고 해서
    서버가 이름을 떼고 같은 문장을 다시 돌리는데, 이름 없는 "그 호스트" 는 가리키는 대상이 없다며 되물었다.
    이름이 이미 그 지시어에 답하고 있으니, 다시 돌릴 때 이름을 문장에 되돌려 놓는다."""

    def test_the_host_the_model_named_answers_the_pointer(self):
        out = ask("그 호스트의 VM 목록 보여줘", name="esx08")
        self.assertNotEqual(out.get("error"), "no_previous_object", out)
        head = out.get("headline") or ""
        self.assertIn("esx08", head)
        self.assertIn("VM", head)

    def test_a_pointer_with_no_name_at_all_is_still_asked_back(self):
        out = ask("그 호스트의 VM 목록 보여줘")
        self.assertEqual(out.get("error"), "no_previous_object")

    def test_the_retry_leaves_nothing_behind_for_the_next_question(self):
        svc = build()
        asyncio.run(svc.query(request="그 호스트의 VM 목록 보여줘", name="esx08", limit=5))
        again = slim_result(asyncio.run(svc.query(request="그 호스트의 VM 목록 보여줘", limit=5)))
        self.assertEqual(again.get("error"), "no_previous_object")


if __name__ == "__main__":
    unittest.main()


# --------------------------------------- 159 f (c1b5b32, 2026-11-03): 랩이 남긴 3건
class TestTheLabRunOfC1b5b32(unittest.TestCase):
    """세 건 모두 "있는 것을 없다고 하거나, 거르지 않은 것을 거른 것처럼" 내놓은 경우다.
    공통 교정은 문장 모양이 아니라 **데이터**(표의 이름·표의 열)로 판정하는 것이다."""

    PG_ROWS = [{"name": "ks-mgmt-cl01-vds01-pg-vm-mgmt", "switch": "ks-mgmt-cl01-vds01"},
               {"name": "ks-mgmt-cl01-vds02-pg-vsan", "switch": "ks-mgmt-cl01-vds02"},
               {"name": "Services Subnet", "switch": "ks-mgmt-cl01-vds02"}]
    VMS = [{"name": f"vm{i}", "전원": "poweredOn"} for i in range(109)]
    VMS_RP = [{"name": f"vm{i}", "전원": "poweredOn", "resource_pool": "Resources"} for i in range(109)]

    def test_a_name_that_the_tables_own_names_start_with_is_their_container(self):
        """ks-mgmt-cl01 은 이 표의 포트그룹 2개와 스위치 2개의 앞머리다 -- 빠진 포트그룹이 아니다."""
        head = portgroup_headline(self.PG_ROWS, "ks-mgmt-cl01 의 포트그룹 보여줘", "dvportgroup_list")
        self.assertNotIn("없습니다", head)

    def test_a_switch_name_is_not_a_missing_port_group_either(self):
        head = portgroup_headline(self.PG_ROWS, "ks-mgmt-cl01-vds02 포트그룹 보여줘", "dvportgroup_list")
        self.assertNotIn("없습니다", head)

    def test_a_name_no_row_carries_is_still_reported(self):
        head = portgroup_headline(self.PG_ROWS, "nosuch-pg 분산 포트그룹 보여줘", "dvportgroup_list")
        self.assertIn("'nosuch-pg' 이라는 이름의 포트그룹이 없습니다", head)

    def test_a_plain_list_leaves_the_count_to_the_generic_line(self):
        """일반 머리말이 "전체 4개 중 3개" 로 걸러진 개수까지 말한다 -- 여기서 덮으면 그것을 잃는다."""
        self.assertEqual("", portgroup_headline(self.PG_ROWS, "분산 포트그룹 목록 보여줘", "dvportgroup_list"))

    def test_a_filter_the_table_cannot_carry_is_admitted(self):
        """표에 메모리 열이 없는데 머리말이 없으면, 읽는 사람은 그 15대가 64GB 라고 읽는다."""
        head = name_search_headline(self.VMS, "메모리 64GB 포함 VM 목록")
        self.assertIn("메모리", head)
        self.assertIn("거르지 못했습니다", head)
        self.assertIn("109", head)

    def test_a_guest_os_filter_is_admitted_too(self):
        self.assertIn("게스트 OS", name_search_headline(self.VMS, "Windows 포함 VM 보여줘"))

    def test_a_filter_a_column_does_carry_says_nothing(self):
        """resource_pool 열이 질문에 답하고 있다 -- 여기에 "다시 물어봐" 를 붙이면 규칙 2 위반이다."""
        self.assertEqual("", name_search_headline(self.VMS_RP, "리소스풀에 포함된 VM 보여줘"))

    def test_a_real_name_search_still_says_nothing(self):
        self.assertEqual("", name_search_headline(self.VMS, "bvx 들어간 이름 보여줘"))


# ------------------------------- 159 g (0628a3d, 2026-11-03): 한 번만 규칙이 판정을 먹었다
class TestTheUnfilteredVerdictIsNotSilencedByTheOnceRule(unittest.TestCase):
    """"메모리 64GB 포함 VM 목록" 다음 턴의 "Windows 포함 VM 보여줘" 가 아무 말 없이 거르지 않은
    표를 내놓았다 -- said_before("name_search_hint") 가 두 문장을 같은 안내로 세었기 때문이다.
    안내는 한 번이면 되지만, 무엇을 못 걸렀는지는 그 답마다 달라서 그 답이 말해야 한다."""

    class _Turns:
        def __init__(self): self.seen = set()
        def said_before(self, tag):
            was = tag in self.seen
            self.seen.add(tag)
            return was

    def _once_key(self, line, request):
        # tools.py 의 같은 규칙: 한 번 규칙의 열쇠는 문장 단위다. 안내는 한 번, 판정은 문장마다.
        if "거르지 못했습니다" in line:
            return unfiltered_once_key(request)
        return "name_search_hint"

    def test_a_different_sentence_speaks_again(self):
        turns = self._Turns()
        rows = [{"name": f"vm{i}", "전원": "poweredOn"} for i in range(109)]
        said = []
        for q in ("메모리 64GB 포함 VM 목록", "Windows 포함 VM 보여줘", "Linux 포함 VM 보여줘",
                  "Linux 포함 VM 보여줘"):
            line = name_search_headline(rows, q)
            said.append("" if turns.said_before(self._once_key(line, q)) else line)
        self.assertIn("메모리", said[0])
        self.assertIn("게스트 OS", said[1])          # 다른 문장 -- 다시 말한다
        self.assertIn("게스트 OS", said[2])          # 같은 주체, 다른 값 -- 다시 말한다 (#241)
        self.assertEqual("", said[3])                # 똑같은 문장 -- 한 번으로 족하다

    def test_the_name_hint_is_still_said_once(self):
        turns = self._Turns()
        rows = [{"name": f"vm{i}"} for i in range(5)]
        first = name_search_headline(rows, "이름으로 찾아줘")
        self.assertIn("다시 물어봐 주세요", first)
        q = "이름으로 찾아줘"
        self.assertFalse(turns.said_before(self._once_key(first, q)))
        self.assertTrue(turns.said_before(self._once_key(first, q)))

    def test_the_key_ignores_case_and_spacing_only(self):
        self.assertEqual(unfiltered_once_key("Linux  포함 VM"), unfiltered_once_key(" linux 포함 vm "))
        self.assertNotEqual(unfiltered_once_key("메모리 64GB 포함 VM"), unfiltered_once_key("메모리 128GB 포함 VM"))


# ------------- #241 (159 reproduction, 2026-11-03): 같은 주체의 다른 값도, 다음 쪽도 말해야 한다
def build_global():
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800,
                 enable_vim=True, lean_tools=True, turn_memory="global")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


class TestTheVerdictIsPerSentenceNotPerSubject(unittest.TestCase):
    """159 에서 "Windows 포함 VM 보여줘" 다음 "Linux 포함 VM 보여줘" 가 판정 없이 거르지 않은 표를
    냈다. 열쇠가 주체("게스트 OS") 였기 때문이다. 이제 열쇠는 문장이다 -- 값이 다르면 다시 말한다.
    다음 쪽("나머지 보여줘") 은 판정 대신 한 줄 꼬리로 "거르지 않은 목록" 임을 잇는다."""

    def setUp(self):
        self.svc = build_global()

    def head(self, q, **kw):
        out = slim_result(asyncio.run(self.svc.query(request=q, limit=kw.pop("limit", 5), **kw)))
        return out.get("headline") or ""

    def test_windows_then_linux_both_speak(self):
        self.assertIn("거르지 못했습니다", self.head("Windows 포함 VM 보여줘"))
        self.assertIn("거르지 못했습니다", self.head("Linux 포함 VM 보여줘"))

    def test_the_same_sentence_again_stays_quiet(self):
        self.head("Linux 포함 VM 보여줘")
        self.assertNotIn("거르지 못했습니다", self.head("Linux 포함 VM 보여줘"))

    def test_memory_64_then_128_both_speak(self):
        self.assertIn("거르지 못했습니다", self.head("메모리 64GB 포함 VM 목록"))
        self.assertIn("거르지 못했습니다", self.head("메모리 128GB 포함 VM 목록"))

    def test_later_pages_carry_the_unfiltered_tail(self):
        self.head("메모리 64GB 포함 VM 목록")
        for lo in ("6~10", "11~15"):
            h = self.head("나머지 보여줘")
            self.assertIn(lo, h)
            self.assertIn("로 거르지 않은 목록입니다", h)
            self.assertNotIn("거르지 못했습니다", h)


# ------------- 159 h (18bfef9, 2026-11-03): 답이 담고 있는 열을 "거르지 못했다" 고 했다
class TestTheVerdictIsDecidedAfterTheColumnsExist(unittest.TestCase):
    """"리소스풀에 포함된 VM 보여줘" 가 resource_pool 열을 담은 표를 내놓으면서 "리소스풀 로는
    거르지 못했습니다" 를 달았다. 답의 열은 enrich_rows 가 붙이는데 머리말은 그 전에 정해졌다 --
    g 실행에서 통과한 것은 said_before 가 가려 준 우연이었다. 이제 열이 확정된 뒤에 정한다."""

    def test_a_column_the_answer_carries_silences_the_verdict(self):
        head = ask("리소스풀에 포함된 VM 보여줘").get("headline") or ""
        self.assertNotIn("거르지 못했습니다", head)

    def test_a_filter_no_column_carries_is_still_admitted(self):
        for q, word in (("메모리 64GB 포함 VM 목록", "메모리"),
                        ("Windows 포함 VM 보여줘", "게스트 OS")):
            head = ask(q).get("headline") or ""
            self.assertIn("거르지 못했습니다", head, q)
            self.assertIn(word, head, q)

    def test_a_real_name_search_says_nothing_about_filtering(self):
        head = ask("bvx 들어간 이름 보여줘").get("headline") or ""
        self.assertNotIn("거르지 못했습니다", head)
