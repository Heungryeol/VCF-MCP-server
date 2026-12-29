"""#943 10번 (B, 158 둘째 스위프 12-07): "vMotion 실패 트러블슈팅 알려줘" 가 진행 중 알림 전체(45건)로 나갔다 -- 알림 낱말 "트러블" 이
"트러블슈팅" 의 앞머리에 맞았다. 트러블슈팅 방법을 묻는 문장은 문서 안내(not_available_yet, vCenter MCP 문서 검색)다. 받는 꼴은 허용 목록
(topics.TROUBLESHOOT_HOWTO): 제품 낱말·"실패"·트러블슈팅·묻는 말뿐. 1회차는 그 낱말만 떼어 "트러블슈팅 필요한 호스트 있어?" 가 호스트 전체
목록, "esx08 어제 트러블슈팅" 이 no_match 가 됐다(리뷰 R981-1) -- 그런 문장은 main 의 알림 그대로다.

#943 item 10: a troubleshooting how-to gets the documentation pointer; anything more keeps main's alert answer.
"""
import unittest

import test_scope_trend as T


def ask(q, name=""):
    return T.ask(T.service(T.Lab()), q, name=name)


def op(out):
    used = out.get("used")
    return used.get("op_id") if isinstance(used, dict) else None


class TestATroubleshootingHowToIsADocument(unittest.TestCase):
    def test_the_how_to_gets_the_document_pointer(self):
        for q in ("vMotion 실패 트러블슈팅 알려줘", "vMotion 트러블슈팅", "트러블슈팅 알려줘", "PSOD 트러블슈팅",
                  "트러블슈팅 체크리스트", "트러블 슈팅 방법", "vSAN 트러블슈팅 방법 알려줘", "vMotion 실패 시 트러블슈팅 가이드"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "not_available_yet")
                self.assertIn("vCenter MCP", out.get("suggested_reply") or out.get("detail") or str(out))

    def test_anything_more_keeps_mains_alert_answer(self):
        # R981-1: 대상 종류·이름·기간·"필요한" 이 붙으면 main 그대로 알림. / A kind, name, period or "필요한" keeps main.
        for q in ("트러블슈팅 필요한 호스트 있어?", "트러블슈팅이 필요한 VM 보여줘", "트러블슈팅 해야 할 클러스터 있어?",
                  "esx08 어제 트러블슈팅", "esx08 트러블슈팅 알려줘", "트러블슈팅 할 알림 있어?", "장애 트러블슈팅",
                  "트러블 있는 호스트", "esx08 트러블 있어?"):
            with self.subTest(q=q):
                self.assertEqual(op(ask(q)), "post_suite_api_api_alerts_query")


    def test_a_separate_name_argument_keeps_mains_alerts(self):
        # R981b P2-2: 이름을 name 인자로 넘기면 그 객체의 알림(main). "방법" 처럼 낱말 목록이 이미 문서로 보내던 것은 그대로.
        # With the name as an argument, that object's alerts as on main; sentences the word list already sent stay.
        for q in ("트러블슈팅 알려줘", "vMotion 트러블슈팅", "HA 트러블슈팅 해줘"):
            with self.subTest(q=q):
                self.assertEqual(op(ask(q, name="esx08")), "post_suite_api_api_alerts_query")
        self.assertEqual(ask("트러블슈팅 방법", name="esx08").get("error"), "not_available_yet")

    def test_vks_and_kind_words_are_not_in_the_shape(self):
        # R981b P2-1·P3: VKS·tkg 는 Ops 의 VKS 경로 몫(main 그대로), 종류 낱말 하나만 붙어도 main 의 알림.
        # VKS/tkg belong to Ops' VKS path; a single kind word keeps main's alerts.
        for q in ("VKS 트러블슈팅", "tkg 트러블슈팅"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q).get("error"), "not_available_yet")
        for q in ("호스트 트러블슈팅 알려줘", "VM 트러블슈팅"):
            with self.subTest(q=q):
                self.assertEqual(op(ask(q)), "post_suite_api_api_alerts_query")

    def test_the_shape_alone_without_document_words(self):
        # 낱말 목록("방법"·"가이드")이 받지 않는 꼴만으로 패턴의 각 대목을 고정한다(R981b P3). / Pins the pattern's parts.
        for q in ("vMotion 실패 시 트러블슈팅", "트러블 슈팅 알려줘", "vsan 트러블 슈팅 해줘"):
            with self.subTest(q=q):
                self.assertEqual(ask(q).get("error"), "not_available_yet")


if __name__ == "__main__":
    unittest.main()
