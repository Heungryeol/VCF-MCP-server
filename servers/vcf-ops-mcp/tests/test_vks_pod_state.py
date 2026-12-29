"""158(2026-12-28): "CrashLoopBackOff 파드 있어?"·"Pending 상태 파드 있어?" 가 Failed 파드 하나를 보이고 물은 상태가 있는지는 말하지 않았다.
The question named a pod state and the answer showed another one's pod without saying the asked state had none."""
import unittest
from unittest import mock

import test_vks as T
from product_mcp import vks

PODS = [T.obj(f"q{i}", n, "KubernetesPod") for i, n in enumerate(("web-0", "web-1", "rex-worker"))]
LAB = {"q0": {"summary|Status": "Running", "Summary|Ready": "1.0"}, "q1": {"summary|Status": "Running"},
       "q2": {"summary|Status": "Failed"}}


def reply(sentence, props=LAB, name="", objects=PODS, cap=2800):
    with mock.patch.dict(T.PROPS, props, clear=True):
        return T.ask(T.service(T.OpsRest(objects=objects, alerts=[]), cap=cap), sentence, name)["reply"]


class TestThePodStateAskedFor(unittest.TestCase):
    def test_a_phase_nothing_is_in_is_said_first(self):
        for q in ("Pending 상태 파드 있어?", "Pending 파드 있어?", "pending pod 목록 보여줘", "Supervisor 에 Pending 인 파드 몇 개야?"):
            with self.subTest(q):
                said = reply(q)
                self.assertTrue(said.startswith("Supervisor 파드 3개 중 Pending 상태 0개(Operations 의 상태 값 기준). Supervisor 파드(pods) 3개("), said)
                self.assertIn("| rex-worker | Failed |", said)

    def test_a_container_reason_absent_from_the_status_is_not_called_none(self):
        said = reply("CrashLoopBackOff 파드 있어?")
        self.assertTrue(said.startswith("Supervisor 파드 3개 중 CrashLoopBackOff 상태 0개(Operations 의 상태 값 기준). 상태 값이 Running 이어도"), said)
        self.assertIn("Ready 값이 없는 Running 파드 1개는 확인 못 함", said)

    def test_a_status_that_was_not_read_is_counted_apart(self):
        said = reply("Pending 파드 있어?", dict(LAB, q1={}))
        self.assertIn("Pending 상태 0개(Operations 의 상태 값 기준). 상태 값이 없는 파드 1개는 확인 못 함(not read).", said)

    def test_the_asked_states_rows_come_first(self):
        said = reply("Pending 파드 있어?", dict(LAB, q0={"summary|Status": "Failed"}, q2={"summary|Status": "Pending"}))
        self.assertTrue(said.startswith("Supervisor 파드 3개 중 Pending 상태 1개("), said)
        self.assertLess(said.index("| rex-worker |"), said.index("| web-0 |"))

    def test_evicted_points_to_the_failed_pods(self):
        said = reply("Evicted 파드 있어?", dict(LAB, q0={"summary|Status": "Pending"}))
        self.assertIn("Evicted 상태 0개(Operations 의 상태 값 기준). 퇴출된(Evicted) 파드는 상태 값이 Failed 로 보임 -- Failed 1개(이유는 읽지 않음).", said)
        self.assertNotIn("Running 이어도", said)
        self.assertLess(said.index("| rex-worker |"), said.index("| web-0 |"))

    def test_two_states_are_each_counted(self):
        self.assertIn("CrashLoopBackOff 상태 0개, Pending 상태 0개(", reply("CrashLoopBackOff / Pending 파드 있어?"))

    def test_the_state_in_the_name_is_no_object(self):
        said = reply("Pending 파드 있어?", name="Pending")
        self.assertIn("Pending 상태 0개", said)
        self.assertNotIn("이름의 객체 없음", said)

    def test_a_named_pod_is_counted_alone(self):
        self.assertTrue(reply("rex-worker Failed 파드야?", name="rex-worker").startswith("Supervisor 파드 1개 중 Failed 상태 1개("))

    def test_other_sentences_are_left_as_they_were(self):
        for q in ("실행 안 되는 파드 있어?", "Pending 아닌 파드 보여줘", "Pending 말고 문제 파드", "Running 아닌 파드", "문제 있는 파드 있어?",
                  "Pending 파드 해결 방법", "어제부터 Pending 파드 있어?", "Pending 이 아닌 파드 목록", "pending-job-0 파드 상태", "OOM 난 파드",
                  "kube-system 네임스페이스 Pending 파드", "Pending 파드 제외하고 보여줘", "파드가 Pending 인 이유", "파드 상태 보여줘"):
            with self.subTest(q):
                self.assertEqual(vks._states_asked(q), [])

    def test_the_line_stays_within_the_cap(self):
        many = [T.obj(f"m{i}", f"pais-rex-worker-c0965260-9223-46c9-{i:04d}", "KubernetesPod") for i in range(60)]
        with mock.patch.dict(T.PROPS, {f"m{i}": {"summary|Status": "Failed"} for i in range(60)}, clear=True):
            out = T.ask(T.service(T.OpsRest(objects=many, alerts=[]), cap=1500), "Pending 파드 있어?")
        self.assertLessEqual(T.wire_len(out) if hasattr(T, "wire_len") else vks.wire_len(out), 1500)
        self.assertIn("Pending 상태 0개", out["reply"])


if __name__ == "__main__":
    unittest.main()
