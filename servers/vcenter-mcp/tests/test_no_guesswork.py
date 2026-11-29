"""주어 없는 문장에 아무 목록이나 내지 않는다.

"종별로 용량 합계 보여줘" 는 대상을 말하지 않는다. 검색은 "보여줘/용량" 으로
모든 목록 오퍼레이션에 같은 점수를 주고 알파벳 첫 번째(클러스터 목록)를
골랐다. 모델은 그 위에 호스트 100대·VM 1,000대짜리 "요약" 을 지어냈다
(2026-10-02, Gemma 4). 동점은 매치가 아니다.

반대로 "bvx-dev 정보 전부 알려줘" 는 대상을 문장 안에 말한다. 모델이
`name` 에 올리지 않으면 검색만으로는 "정보 알려줘" 가 남는다. 이름을 문장에서
건져 이름 경로로 보낸다.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                            # noqa: E402
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                   # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result        # noqa: E402
from vcenter_mcp.turn_memory import name_in_sentence          # noqa: E402


def fresh() -> ToolService:
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p",
                 max_response_chars=2800, enable_vim=True, lean_tools=True,
                 turn_memory="global")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


def suggest_cols(out):
    data = out.get("data")
    return data.get("columns", []) if isinstance(data, dict) else []


def ask(svc, sentence, name=""):
    return slim_result(asyncio.run(svc.query(request=sentence, name=name,
                                             limit=15)))


class TestATieIsNotAMatch(unittest.TestCase):
    def test_a_sentence_naming_no_object_gets_no_list(self):
        out = ask(fresh(), "종별로 용량 합계 보여줘")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("무엇의 목록인지", out["suggested_reply"])

    def test_a_per_object_resource_without_a_name_asks_for_one(self):
        out = ask(fresh(), "디스크 목록 보여줘")
        # needs_identifiers since 2026-10-19: the sub-resource guard answers
        # before the search does (BACKLOG #97). Same reply either way.
        self.assertIn(out.get("error"), ("no_match", "needs_identifiers"), out)
        self.assertIn("이름을 함께", out["suggested_reply"])

    def test_a_real_list_question_is_untouched(self):
        for q in ("VM 목록 보여줘", "데이터스토어 목록이랑 용량 보여줘",
                  "호스트 목록 보여줘", "클러스터 목록 보여줘"):
            out = ask(fresh(), q)
            self.assertTrue(out.get("ok") and not out.get("error"), (q, out))

    def test_a_condition_after_a_list_still_reuses_that_list(self):
        svc = fresh()
        ask(svc, "데이터스토어 목록이랑 용량 보여줘")
        out = ask(svc, "여유 공간이 40% 미만인 것만 보여줘")
        self.assertEqual(out.get("filter"), "free_pct < 40: 4 of 6", out)
        # 데이터스토어는 개로 센다. 되살린 목록에 `used` 가 없어서 "전체 9대 중
        # 0대" 로 나갔다(2026-10-02).
        self.assertEqual(out.get("headline"), "전체 6개 중 4개가 해당합니다.")
        self.assertEqual(out.get("used", {}).get("op_id"),
                         "get_api_vcenter_datastore")


class TestAColdConditionStillHasASubject(unittest.TestCase):
    """기억이 없어도(새 세션, 재기동 직후) "여유 공간이 20% 미만" 은
    데이터스토어 질문이다 -- vCenter 에서 free_pct 를 가진 것은 그것뿐."""

    def test_free_space_threshold_goes_to_datastores(self):
        out = ask(fresh(), "여유 공간이 20% 미만인 게 있어?")
        self.assertEqual(out.get("used", {}).get("op_id"),
                         "get_api_vcenter_datastore", out)
        self.assertEqual(out.get("filter"), "free_pct < 20: 2 of 6", out)
        self.assertEqual(out.get("headline"), "전체 6개 중 2개가 해당합니다.")

    def test_a_power_word_alone_goes_to_vms(self):
        out = ask(fresh(), "꺼져 있는 것만 보여줘")
        self.assertEqual(out.get("used", {}).get("op_id"), "get_api_vcenter_vm", out)
        self.assertEqual(out.get("filter"), "power: 63 of 188", out)


class TestServerQuestionsReachServerInfo(unittest.TestCase):
    def test_api_count_goes_to_server_info(self):
        out = ask(fresh(), "연결 상태와 사용 가능한 API 개수를 알려줘")
        self.assertIn("build", out, out)
        self.assertIn("operations", str(out), out)

    def test_host_connection_state_is_still_the_host_list(self):
        out = ask(fresh(), "ESXi 호스트 목록이랑 연결 상태 보여줘")
        self.assertEqual(out.get("used", {}).get("op_id"), "get_api_vcenter_host")


class TestNamedFleetQuestions(unittest.TestCase):
    """이름이 문장에만 있고 `name` 에 없을 때도 그 한 대로 좁힌다."""

    def test_snapshots_of_one_vm(self):
        out = ask(fresh(), "bvx-testvm01 스냅샷 있어?")
        self.assertIn("bvx-testvm01", out.get("headline", ""), out)
        self.assertNotIn("15대", out.get("headline", ""))

    def test_placement_of_one_vm(self):
        out = ask(fresh(), "bvx-testvm01이 어느 호스트에서 돌고 있어?")
        self.assertEqual(out.get("headline"), "전체 188대 중 1대가 해당합니다.", out)

    def test_placement_of_a_vm_whose_name_says_nothing_about_vms(self):
        # "bvx-dev이 어느 호스트에서 돌고 있어?" went to the profile, which has
        # no host (2026-10-02): the fleet words want "vm" and the sentence
        # had none. A named object counts as the VM word.
        for name in ("", "ks-llmtest3win"):
            out = ask(fresh(), "ks-llmtest3win이 어느 호스트에서 돌고 있어?", name=name)
            self.assertEqual(out.get("headline"), "전체 188대 중 1대가 해당합니다.", out)
            self.assertIn("host", suggest_cols(out))

    def test_a_host_name_narrows_a_vm_sweep_to_that_host(self):
        # Until 2026-10-20 a host name was ignored on a VM sweep and the
        # answer was the breakdown of every host; "esx10 에 올라간 VM 목록"
        # listed all 97 VMs on 157. The host column is the filter now.
        out = ask(fresh(), "esx09.rainbow.lab 에 올라간 VM 몇 대야?")
        self.assertEqual(out.get("headline"), "호스트 esx09.rainbow.lab: 47대.", out)
        out = ask(fresh(), "호스트별로 VM이 몇 대 올라가 있어?")
        self.assertIn("호스트 4개", out.get("headline", ""), out)

    def test_a_name_beside_a_collection_word_is_a_condition_not_a_target(self):
        # The datastore is the condition, the VMs the target: its own VMs,
        # not the REST list of all 188 (159, 2026-10-26).
        out = ask(fresh(), "rainbow-sr01-ds-01 에 있는 VM 목록")
        self.assertFalse(out.get("error"), out)
        self.assertEqual(out.get("matched"), "32 of 188", out)


class TestTheNameInTheSentenceCounts(unittest.TestCase):
    def test_lifting(self):
        self.assertEqual(name_in_sentence("bvx-dev 정보 전부 알려줘"), "bvx-dev")
        self.assertEqual(name_in_sentence("esx09.rainbow.lab 상태 알려줘"),
                         "esx09.rainbow.lab")
        self.assertEqual(name_in_sentence("VCF 9.1 업그레이드 순서"), "")
        self.assertEqual(name_in_sentence("esx08 이랑 esx09 비교해줘"), "")
        self.assertEqual(name_in_sentence("vCenter 인증서 만료되면"), "")
        self.assertEqual(name_in_sentence("read-only 모드가 뭐야"), "")

    def test_a_named_vm_without_the_name_argument_gets_its_profile(self):
        out = ask(fresh(), "bvx-testvm01 정보 전부 알려줘")
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01", out)
        self.assertTrue(str(out.get("headline", "")).startswith("bvx-testvm01:"),
                        out)

    def test_a_named_host_is_found_in_the_host_collection(self):
        # 클러스터에서 not_found 로 끝나지 않고 호스트까지 가 본다.
        out = ask(fresh(), "esx09.rainbow.lab 상태 알려줘")
        self.assertEqual(out.get("used", {}).get("op_id"),
                         "get_api_vcenter_host", out)

    def test_a_profile_suggestion_sent_back_alone_is_answered(self):
        # 프로필 제안은 이름을 앞에 단다. 그 문장만으로 답이 나와야 한다.
        out = ask(fresh(), "bvx-testvm01 디스크 목록 보여줘")
        self.assertTrue(out.get("ok") and not out.get("error"), out)
        self.assertEqual(out.get("resolved_name"), "bvx-testvm01")


class TestASmallFreeFigureIsNotBlank(unittest.TestCase):
    """159 rehearsal F2 (10-22): FREE_GB was blank for 271 MB free."""

    def test_the_list_shows_two_decimals_and_a_plain_zero(self):
        saved = [dict(s) for s in demo_dryrun.STORES]
        try:
            svc = fresh()
            demo_dryrun.STORES[1].update(capacity=int(19.5 * 1024 ** 3),
                                         free=271 * 1024 ** 2)
            demo_dryrun.STORES[2].update(free=0)
            table = ask(svc, "데이터스토어 목록이랑 용량 보여줘")["data"]["table"]
        finally:
            for store, old in zip(demo_dryrun.STORES, saved):
                store.clear()
                store.update(old)
        rows = {line.split("|")[1].strip(): [c.strip() for c in line.split("|")[1:-1]]
                for line in table.split("\n")[2:] if line}
        self.assertEqual(rows["rainbow-sr01-ds-01"][-1], "0.26")
        self.assertEqual(rows["rainbow-sr01-ds-01"][-2], "19.5")
        self.assertEqual(rows["rainbow-sr02-ds-02"][-1], "0")


if __name__ == "__main__":
    unittest.main()
