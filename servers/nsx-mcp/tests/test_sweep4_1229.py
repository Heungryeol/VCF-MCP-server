"""The fourth round of the 12-29 sweep: the table of every NSX alarm for "IDS 이벤트 있어?", every rule of a policy for "안 쓰는 규칙", the
question back for "22번 포트 여는 규칙", and a condition's word taken for a name.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep4_1229
"""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp import asked_short, leftout, rulesweep, ruleuse  # noqa: E402
from nsx_mcp.tools import wire_len                        # noqa: E402
from test_sweep_1229 import ask, column, refusing         # noqa: E402


def alarm(feature, shown, event, status="OPEN", severity="HIGH"):
    return {"id": event, "severity": severity, "feature_name": feature, "feature_display_name": shown, "event_type": event, "event_type_display_name": event.replace("_", " ").title(),
            "node_display_name": "edge-01", "status": status, "last_reported_time": 1791300000000}


OURS = [alarm("distributed_ids_ips", "Distributed IDS/IPS", "max_events_reached"), alarm("malware_prevention_health", "Malware Prevention Health", "service_status_down"),
        alarm("distributed_firewall", "Distributed Firewall", "dfw_cpu_very_high", severity="CRITICAL")]


class TestSecurityAlarms(unittest.TestCase):
    def test_none_of_that_feature_is_said_and_no_other_alarm_is_shown(self):
        for q, name in (("IDS 이벤트 있어?", ""), ("IDS 이벤트 있어?", "IDS"), ("vDefend 알람", ""), ("vDefend 알람", "vDefend"), ("IDPS 이벤트", ""), ("IDS/IPS 알람 보여줘", ""),
                        ("침입 탐지 이벤트 보여줘", ""), ("멀웨어 알람", ""), ("브이디펜드 알림 있어?", ""), ("show IDS alarms", ""), ("심각한 vDefend 알람", ""), ("어제 IDS 이벤트", "")):
            out = ask(q, name=name)
            self.assertEqual(out["data"], [], q)
            self.assertIn("지금 열린 NSX 알람 2건 중", out["headline"], q)
            self.assertIn("기능의 것은 0건입니다", out["headline"], q)
            self.assertIn("이 도구가 읽지 않", out["headline"], q)
        self.assertTrue(ask("IDS 이벤트 있어?")["headline"].startswith("탐지된 침입·위협 이벤트는 이 도구가 읽지 않아"))
        self.assertTrue(ask("NSX IDS 장애 났어?")["headline"].startswith("IDS/IPS·멀웨어 방지가 켜져 있는지, 정상인지는 이 도구가 읽지 않아"))
        self.assertIn("(해결된 것 포함) 3건 중", ask("전체 vDefend 알람")["headline"])

    def test_the_ones_of_that_feature(self):
        with mock.patch.object(D, "ALARMS", D.ALARMS + OURS):
            self.assertEqual(column(ask("IDS 알람 있어?"), "feature"), ["Distributed IDS/IPS"])
            self.assertEqual(column(ask("멀웨어 알람"), "feature"), ["Malware Prevention Health"])
            self.assertEqual(len(column(ask("vDefend 알람"), "feature")), 3)
            self.assertEqual(column(ask("심각도 critical 인 vDefend 알람"), "feature"), ["Distributed Firewall"])
            events = ask("IDS 이벤트 있어?")
            self.assertTrue(events["headline"].startswith("탐지된 침입·위협 이벤트는 이 도구가 읽지 않아"), events["headline"])
            self.assertEqual(column(events, "feature"), ["Distributed IDS/IPS"])
            self.assertEqual(len(column(ask("NSX 알람"), "feature")), 5)

    def test_other_sentences_are_left(self):
        for q in ("IDS 알람이랑 인증서 알람 보여줘", "IDS 알람하고 엣지 알람", "멀웨어 알람과 매니저 알람", "IDS 알람이나 critical 알람 있어?", "인증서 알람이랑 IDS 알람", "vDefend 와 인증서 알람 보여줘", "IDS 알람 포함해서 전체 알람 보여줘",
                  "IDS 알람 외 전체 알람", "IDS 알람 없으면 다른 알람 보여줘", "IDS, 인증서 알람", "IDS 알람 인증서 알람", "IDS 이벤트랑 엣지 알람 같이 보여줘"):
            self.assertIsNone(asked_short.security_alarms(q), q)
            self.assertEqual(column(ask(q), "feature")[:1], ["Manager Health"], q)
        for q in ("IDS 이벤트랑 멀웨어 이벤트 보여줘", "IDS 와 멀웨어 알람 있어?", "열린 알람 중 IDS 관련된 거", "edge-01 IDS 알람"):
            self.assertIsNotNone(asked_short.security_alarms(q), q)
        for q in ("NSX 알람", "IDS 말고 NSX 알람", "vDefend 알람 빼고 알람", "kids-01 알람", "ids-vm-01 알람", "node ips 알람", "방화벽 알람"):
            self.assertIsNone(asked_short.security_alarms(q), q)


class TestRulesNotUsed(unittest.TestCase):
    def test_it_is_said_not_to_be_read_and_only_the_disabled_are_shown(self):
        for q, name in (("app 정책에서 안 쓰는 규칙 있어?", ""), ("app 정책에서 안 쓰는 규칙 있어?", "app"), ("app-3tier 정책에서 사용하지 않는 규칙", ""), ("app-3tier 정책에서 히트 카운트 0인 규칙", ""),
                        ("app-3tier 정책 규칙 중 안 쓰는 거", ""), ("안 쓰는 방화벽 규칙 있어?", ""), ("미사용 DFW 규칙", ""), ("unused firewall rules", ""), ("한 번도 안 맞은 규칙 app-3tier 정책", "")):
            out = ask(q, name=name)
            self.assertTrue(out["headline"].startswith("규칙의 히트 카운트(적중 수)는 이 도구가 읽지 않습니다"), (q, out["headline"]))
            self.assertIn("규칙 4개 중 비활성화되어 적용되지 않는 1개뿐", out["headline"], q)
            self.assertEqual(column(out), ["default"], q)
        self.assertIn("비활성화된 것은 없고", ask("infra-policy 정책에서 안 쓰는 규칙")["headline"])

    def test_a_policy_in_other_words_is_asked_back(self):
        for q in ("이 정책에서 안 쓰는 규칙", "운영 정책에서 안 쓰는 규칙", "운영 정책에서 22번 포트 여는 규칙"):
            self.assertTrue(ask(q)["headline"].startswith("어느 정책의 규칙인지 이름을 알려 주세요"), q)
        self.assertEqual(column(ask("분산 방화벽 정책에서 안 쓰는 규칙")), ["default"])

    def test_the_count_itself(self):
        for q in ("app-3tier 정책 규칙 히트 카운트", "히트 카운트가 가장 높은 규칙", "규칙별 적중 수 보여줘"):
            out = ask(q)
            self.assertEqual(out["data"], [], q)
            self.assertIn("이 도구가 읽지 않습니다", out["headline"], q)

    def test_an_unread_policy_is_said(self):
        with refusing("/p-infra/rules", status=500):
            head = ask("안 쓰는 방화벽 규칙 있어?")["headline"]
        self.assertIn("정책 3개 중 읽은 2개", head)
        self.assertIn("infra-policy", head)

    def test_other_sentences_are_left(self):
        for q in ("app-3tier 정책 규칙", "안 쓰는 그룹", "안 쓰는 규칙 빼고 보여줘", "미사용 규칙 제외하고", "규칙에서 안 쓰는 그룹", "NAT 규칙 적중", "Edge 방화벽 규칙 적중", "게이트웨이 방화벽 안 쓰는 규칙", "rule hits except web-policy", "비활성화된 규칙", "white-list 규칙", "안 쓰는 세그먼트"):
            self.assertEqual(ruleuse.asks_hits(q), "", q)


SVC = [{"id": i, "display_name": i, "service_entries": e} for i, e in (
    ("SSH", [{"resource_type": "L4PortSetServiceEntry", "l4_protocol": "TCP", "destination_ports": ["22"]}]),
    ("wide", [{"resource_type": "L4PortSetServiceEntry", "l4_protocol": "TCP", "destination_ports": ["20-25", "8080"]}]),
    ("udp-all", [{"resource_type": "L4PortSetServiceEntry", "l4_protocol": "UDP", "destination_ports": []}]),
    ("nested", [{"resource_type": "NestedServiceServiceEntry", "nested_service_path": "/infra/services/SSH"}]),
    ("ping", [{"resource_type": "ICMPTypeServiceEntry", "protocol": "ICMPv4"}]))]


def rule(name, seq, *services, **kw):
    return dict({"id": name, "display_name": name, "sequence_number": seq, "source_groups": ["ANY"], "destination_groups": ["ANY"], "action": "ALLOW",
                 "services": [s if s == "ANY" else f"/infra/services/{s}" for s in services]}, **kw)


INFRA = [rule("ssh", 1, "SSH"), rule("wide", 2, "wide"), rule("udp", 3, "udp-all"), rule("nested", 4, "nested"), rule("ping", 5, "ping"), rule("any", 6, "ANY"),
         rule("off", 7, "SSH", disabled=True), rule("no-ssh", 8, "SSH", action="DROP"), rule("http", 9, "HTTP"),
         rule("inline", 10, "ANY", service_entries=[{"resource_type": "L4PortSetServiceEntry", "l4_protocol": "TCP", "destination_ports": ["2222"]}])]


class TestThePortOfARule(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(D, "SERVICES", D.SERVICES + SVC), mock.patch.dict(D.RULES, {"p-infra": INFRA})):
            p.start()
            self.addCleanup(p.stop)

    def test_the_rules_that_open_it(self):
        for q, want in (("22번 포트 여는 규칙", ["ssh", "wide", "udp", "nested", "any"]), ("22번 포트 허용하는 방화벽 규칙 있어?", ["ssh", "wide", "udp", "nested", "any"]),
                        ("TCP 22 포트 허용 규칙", ["ssh", "wide", "nested", "any"]), ("22/tcp 포트 열어주는 규칙 알려줘", ["ssh", "wide", "nested", "any"]), ("UDP 53번 포트 여는 규칙", ["udp", "any"]),
                        ("infra-policy 정책에서 8080번 포트 여는 규칙", ["wide", "udp", "any"]), ("infra 정책에서 TCP 2222 포트 여는 규칙", ["any", "inline"]),
                        ("22번 포트 막는 규칙", ["no-ssh", "deny-db-in"]), ("rules that allow port 22", ["ssh", "wide", "udp", "nested", "any"])):
            out = ask(q)
            self.assertEqual(column(out), want, (q, out["headline"]))
            self.assertIn(f"규칙 {len(want)}개", out["headline"], q)
        self.assertEqual(column(ask("22번 포트 여는 규칙", name="22")), ["ssh", "wide", "udp", "nested", "any"])

    def test_what_the_first_line_says(self):
        head = ask("22번 포트 여는 규칙")["headline"]
        for said in ("정책 3개의 규칙 14개 중 22번 포트를 여는(ALLOW) 규칙 5개", "ANY 라 모든 포트인 것 1개", "비활성화된 1개는 뺐습니다", "app-to-db", "게이트웨이 방화벽은 보지 않았습니다"):
            self.assertIn(said, head)
        with refusing("/infra/services"):
            out = ask("22번 포트 여는 규칙")
        self.assertEqual(column(out), ["any"])
        self.assertIn("서비스 정의 목록을 읽지 못했습니다", out["headline"])
        with refusing("/p-app/rules", status=500):
            self.assertIn("정책 3개 중 읽은 2개", ask("22번 포트 여는 규칙")["headline"])
        self.assertLessEqual(wire_len(ask("22번 포트 여는 규칙", cap=1500)), 1500)

    def test_other_sentences_are_asked_back_as_before(self):
        for q in ("22번 포트 안 여는 규칙", "22번 포트 말고 다른 포트 여는 규칙", "22번, 80번 포트 여는 규칙", "22번 포트 여는 규칙 만드는 방법", "22번 포트 여는 규칙 추가해줘", "어제 바뀐 22번 포트 규칙",
                  "22번 포트 여는 NAT 규칙", "22번 포트 여는 규칙 왜 있어?", "포트 여는 규칙", "70000번 포트 여는 규칙", "22번 포트 여는 규칙 로그", "22번 규칙"):
            self.assertIsNone(ruleuse.asks_port(q), q)
            self.assertIsNone(rulesweep.read(q), q)

    def test_every_policy_the_name_is_in(self):
        policies = [{"id": i, "display_name": n, "category": c, "sequence_number": k} for k, (i, n, c) in enumerate((
            ("a", "web-front", "Application"), ("b", "web-back", "Application"), ("c", "web", "Application"), ("d", "layer2", "Ethernet")))]
        rules = {"a": [rule("a1", 1, "HTTP")], "b": [rule("b1", 1, "SSH"), rule("b-off", 2, "SSH", disabled=True), rule("b-no", 3, "SSH", action="DROP")], "c": [rule("c1", 1, "SSH")], "d": [rule("l2", 1, "ANY")]}
        with mock.patch.dict(D.RULES, rules):
            with mock.patch.object(D, "POLICIES", policies[:2]):
                for kw in ({}, {"name": "web"}):
                    out = ask("web 정책에서 22번 포트 여는 규칙", **kw)
                    self.assertEqual(column(out), ["b1"])
                    self.assertIn("이름에 'web' 이(가) 든 정책 2개(web-front, web-back)의 규칙 4개 중", out["headline"])
                    self.assertEqual(column(ask("web 정책에서 22번 포트 막는 규칙", **kw)), ["b-no"])
                    self.assertEqual(column(ask("web 정책에서 안 쓰는 규칙", **kw)), ["b-off"])
                with mock.patch.object(rulesweep, "MAX_SWEPT", 1):
                    self.assertIn("정책이 2개라 한 번에 모두 읽지 않았습니다", ask("web 정책에서 22번 포트 여는 규칙")["headline"])
            with mock.patch.object(D, "POLICIES", policies):
                self.assertEqual(column(ask("web 정책에서 22번 포트 여는 규칙")), ["c1"])              # one of exactly that name
                self.assertNotIn("l2", column(ask("22번 포트 여는 규칙")))                          # a layer-2 rule has no port

    def test_a_context_profile_and_an_ip_protocol(self):
        more = [dict(rule("l7", 1, "ANY"), profiles=["/infra/context-profiles/SSL"]), dict(rule("plain", 2, "ANY"), profiles=["ANY"]), rule("ip-tcp", 3, "ip6"), rule("ip-udp", 4, "ip17"), rule("ip-gre", 5, "ip47")]
        protos = [{"id": f"ip{n}", "display_name": f"ip{n}", "service_entries": [{"resource_type": "IPProtocolServiceEntry", "protocol_number": n}]} for n in (6, 17, 47)]
        with mock.patch.dict(D.RULES, {"p-infra": more}), mock.patch.object(D, "SERVICES", D.SERVICES + protos):
            out = ask("TCP 22번 포트 여는 규칙")
            self.assertEqual(column(out), ["plain", "ip-tcp"])
            self.assertIn("컨텍스트 프로필(L7)이 붙어 이 포트가 해당하는지 판단하지 않은 규칙 1개: l7", out["headline"])
            self.assertIn("모든 포트인 것 1개", out["headline"])
            self.assertEqual(column(ask("UDP 53번 포트 여는 규칙")), ["plain", "ip-udp"])

    def test_a_policy_with_no_word_for_it(self):
        for q in ("infra-policy 에서 TCP 22번 포트 여는 규칙", "infra-policy TCP 22번 포트 여는 규칙", "infra-policy 의 TCP 22번 포트 여는 규칙"):
            out = ask(q)
            self.assertEqual(column(out), ["ssh", "wide", "nested", "any"], q)
            self.assertIn("infra-policy 정책의 규칙 10개 중", out["headline"], q)
        for q in ("app-3tier 에서 80번 포트 여는 규칙", "app-3tier에서 80번 포트 여는 규칙", "app-3tier의 80번 포트 여는 규칙"):
            self.assertEqual(column(ask(q)), ["web-to-app"], q)
        self.assertEqual(ask("web-01 에서 22번 포트 여는 규칙")["data"], [])                       # a VM's name: no policy, said as before
        for q in ("any-any 22번 포트 허용 규칙", "app-3tier 말고 22번 포트 여는 규칙", "app-3tier 와 infra-policy 에서 22번 포트 여는 규칙"):
            self.assertIsNone(ruleuse.asks_port(q), q)

    def test_many_policies_are_asked_back(self):
        with mock.patch.object(rulesweep, "MAX_SWEPT", 2):
            self.assertIn("정책이 3개라 한 번에 모두 읽지 않았습니다", ask("22번 포트 여는 규칙")["headline"])
            self.assertIn("어느 정책의 규칙인지", ask("22번 포트 여는 규칙")["headline"])
            self.assertEqual(column(ask("infra-policy 정책에서 TCP 22번 포트 여는 규칙")), ["ssh", "wide", "nested", "any"])


class TestAConditionIsNoName(unittest.TestCase):
    def test_the_word_the_model_lifted(self):
        self.assertEqual(ask("DHCP 설정된 세그먼트", name="DHCP")["headline"], ask("DHCP 설정된 세그먼트")["headline"])
        self.assertIn("없습니다", ask("DHCP 세그먼트", name="DHCP")["headline"])
        self.assertFalse(leftout.condition_word("segments", "DHCP 설정된 세그먼트", "seg-web"))

    def test_one_more_way_to_say_unused(self):
        self.assertIn("'사용 안 하는' 조건은 적용하지 않았습니다", ask("사용 안 하는 그룹")["headline"])

    def test_nodes_with_no_kind(self):
        for q, rows in (("정상인 노드만", 6), ("정상 노드만 보여줘", 6), ("비정상 노드 있어?", 6), ("정상인 엣지만 보여줘", 2)):
            out = ask(q)
            self.assertEqual(len(column(out)), rows, q)
            self.assertIn("조건은 적용하지 않았습니다", out["headline"], q)
        for q in ("정상인 노드 말고", "정상인 노드만 재부팅해줘", "정상인 VM 만", "노드 정상이야?", "정상인 노드만 어제"):
            self.assertIsNone(asked_short.known_as(q), q)


class TestLongSentences(unittest.TestCase):
    def test_they_are_quick(self):
        began = time.process_time()
        for q in ("22번 " * 400, "안 쓰는 " * 400 + "규칙", "ids " * 400, "정상인 " * 100, "정상" + " " * 100 + "노드", "a" * 3000 + " 정책"):
            ruleuse.asks_port(q), ruleuse.asks_hits(q), asked_short.security_alarms(q), asked_short.known_as(q), ruleuse.policy_said(q)
        self.assertLess(time.process_time() - began, 1.0)


if __name__ == "__main__":
    unittest.main()
