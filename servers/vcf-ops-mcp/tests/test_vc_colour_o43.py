"""#830 O-43 (#759): "왜 vc가 레드야" -- Operations alone answered no_match.

The gateway's vccolour.py reads the Hangul transliterations (레드·오렌지·옐로) and the word "vc", but this server's colour
question (_asks_health_reason) did not, so with no gateway -- and for every variant vccolour leaves to Operations -- the
question had no answer. Only the whole sentence "vCenter + why + colour (+ an ending from a closed list, 이유/원인)" is
read as the vCenter's colour question; everything else is main's.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vc_colour_o43
"""
import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp.tools import ToolService  # noqa: E402
import test_health_chips_1111 as H  # noqa: E402

# The vCenter by the word, any colour word: the vCenter Operations has (one VMwareAdapter Instance).
THE_VCENTER = ("왜 vc가 레드야", "vc 왜 레드야?", "vc가 왜 레드야", "왜 vc 가 빨갛지?", "vcsa 왜 레드야", "vCenter 왜 레드야",
               "브이 센터 왜 빨간색이야", "vc 왜 오렌지야", "vc 왜 옐로우야", "vc 왜 옐로야", "vc 가 왜 노랗지",
               "vc 레드 이유", "vc 왜 RED 야", "vc 레드 왜 그래", "vcenter 레드 이유")
# The gateway's vccolour leaves these to other answers on purpose (R743-3, -8), and the review of #835 found the widened
# word lists taking them (P1-1, P1-2): another object, a topic, the past, every vCenter, "레드" inside another word.
MAINS = ("vc 인증서 왜 레드야", "vc 인증서 만료 왜 레드야", "vc 패킷드롭 왜 빨간색이야", "vc 호스트 왜 레드야", "vc 클러스터 왜 레드야",
         "vc 데이터스토어 왜 레드야", "vc 에서 호스트가 왜 빨간색이야", "vCenter vSAN health 왜 레드야", "vc 왜 빨간색이었어? 어젯밤 2시",
         "vCenter별로 왜 레드인지", "vc 별로 왜 레드인지", "vc VM 왜 레드야", "vc 의 VM 왜 레드야", "vc 레드였어 왜",
         "vCenter 스레드 왜 많아", "vCenter 스레드 사용률 왜 높아", "vcenter 스레드 덤프 이유", "레드팀 점검 때 esx08 왜 느려졌어",
         "esx08 왜 느려졌어 레드팀 점검 중", "esx08 레드해트 VM 왜 느려", "ks-mgmt-cl01 레드 hat 이유", "vc 레드팀 점검 이유",
         "ks-mgmt-cl01 레드햇 VM 왜 느려", "vc 레드햇 VM 왜 느려", "vCenter 의 레드햇 VM 이유", "esx08 패킷드롭 왜 레드야",
         "esx08 백업 왜 레드야", "ks-mgmt-cl01 레드였어 왜", "ks-vcs9-mgmt.rainbow.lab 이 왜 레드야?", "vc 레드 아니야 왜 그렇게 보여",
         "vc 왜 레드 아님?", "vc 레드 될 때 왜 메일 안 와", "vc 왜 레드 경보", "vc 왜 레드 알림", "vc 왜 레드 원인 분석",
         # Round 2 (P1, P2): words written onto the colour word -- the open ending took them.
         "vc 왜 레드아님", "vc 왜 레드아니잖아", "vc 왜 레드팀", "vc 왜 레드햇이야", "vc 왜 레드카펫", "vc 왜 레드라인",
         "vc 왜 노란인증서", "vc 왜 레드어제 이유", "vc 왜 레드가아냐", "vc 왜 레드알림", "vc 왜 레드알람", "vc 왜 레드경고",
         "vc 왜 레드조치 알려줘", "vc 왜 레드해결", "vc 왜 빨간호스트", "vc 왜 레드드롭", "vc 왜 레드엣지", "vc 왜 레드면",
         "vc 왜 레드일때", "vc 왜 레드되면", "vc 왜 레드로바꿔", "vc 왜 레드해제", "vc 왜 레드로그", "vc 왜 오렌지주스",
         "vc 왜 옐로우카드", "vc 왜 레드아냐", "vc 왜 레드야경고")
# Not the colour question: Red Hat, a sentence without "why", logs / alerts / how-to (the colour question's own exclusions),
# "vc" inside a name.
NOT_ASKED = ("레드햇 VM 왜 느려", "왜 레드햇 서버가 느려?", "레드 햇 VM 이유", "vc 로그 왜 레드야", "vc 레드 원인 해결 방법",
             "vc 레드 알림 왜 떠", "vc 왜 레드야 설정 방법", "vc", "vc 목록", "레드", "vc 상태", "레드 경고 왜 나와")
NOT_THE_VCENTER = ("my-vc 왜 레드야", "vc.lab 왜 레드야", "vc-lab 왜 레드야", "rvc 왜 레드야")



def _svc():
    svc = H._svc()
    real = svc.invoke_api

    async def invoke(op_id, query=None, **kw):
        if op_id == "getResources" and (query or {}).get("resourceKind") == "VMwareAdapter Instance":
            return {"ok": True, "status": 200,
                    "data": [{"name": r["resourceKey"]["name"], "kind": "VMwareAdapter Instance", "id": r["identifier"]}
                             for r in H.RESOURCES if r["resourceKey"]["resourceKindKey"] == "VMwareAdapter Instance"]}
        return await real(op_id, query=query, **kw)
    svc.invoke_api = invoke
    return svc


def _ask(q):
    H.paging.clear()
    return asyncio.run(_svc().query(request=q))


class TheColourWordsAreTheGatewaysWords(unittest.TestCase):

    def test_the_vcenter_by_the_word_is_the_vcenter_operations_has(self):
        for q in THE_VCENTER:
            with self.subTest(q=q):
                self.assertEqual(ToolService._health_reason_target(_svc(), q, ""), ("vcenter", ""))
                out = _ask(q)
                self.assertIn("ks-vcs9-mgmt.rainbow.lab", out.get("reply") or "", out)
                self.assertIn("VCF Roles definition updated", out.get("reply") or "")

    def test_every_other_sentence_is_read_as_main_read_it(self):
        svc = _svc()
        main = _svc()
        main._VC_COLOUR_ONLY = re.compile(r"(?!)")      # main had no such sentence
        for q in MAINS:
            with self.subTest(q=q):
                self.assertIsNone(ToolService._VC_COLOUR_ONLY.match(q))
                self.assertEqual(svc._health_reason_target(q, ""), main._health_reason_target(q, ""))

    def test_red_hat_and_the_excluded_sentences_are_not_the_colour_question(self):
        for q in NOT_ASKED:
            with self.subTest(q=q):
                self.assertIsNone(ToolService._health_reason_target(_svc(), q, ""))

    def test_vc_inside_a_name_is_not_the_vcenter(self):
        for q in NOT_THE_VCENTER:
            with self.subTest(q=q):
                self.assertNotEqual(ToolService._health_reason_target(_svc(), q, ""), ("vcenter", ""))


if __name__ == "__main__":
    unittest.main()
