"""A thing asked to be left out is never the only thing shown (QA of qa/ni-except-1224 and qa/ni-flow-1224, 12-24).

Every way of leaving out that was not recognised listed that one alone: the name was a filter by default. The grid holds words the server
does not read as well as the ones it does; what it asserts is the same for both.
Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_not_the_opposite_1224
"""
import re
import unittest

import test_flow_1224 as F
import test_put_aside_1170 as P
from ni_mcp import reading
from ni_mcp import service as S

KO = ("말고", "빼고", "뺀", "제외하고", "제외한", "외에", "이외의", "없는", "에 없는", "없이", "이 아닌", "은 아니고", "거르고", "걸러서", "숨기고", "감추고", "무시하고", "치우고", "지우고",
      "떼고", "덜고", "필요 없고", "밖의", "쪽 말고", "에서 난 거 말고", "이랑 상관없는", "됐고 다른", "알겠고 다른", "만 빼고", "는 빼줘", "은 보여주지 마", "은 보여주지 말고")
EN = ("except", "except on", "excluding", "excluding host", "exclude", "without", "outside", "not on", "not from", "not to", "not with", "not", "other than", "other than to", "but not",
      "all but", "any host but", "ignoring", "ignore", "skip", "hide", "omit", "minus", "besides", "apart from", "leaving out", "filter out", "remove", "drop", "no", "instead of", "unrelated to")
CUT = re.compile(r"인 것만|든 것만|↔|심각만|경고만")


def sentences(head, thing, ko, en):
    for w in KO:
        yield from (f"{head} {thing} {w} {ko}", f"{head} {thing}{w} {ko}", f"{head} {ko} {thing} {w}", f"{thing} {w} {head} {ko}", f"{head} {ko} 중에 {thing} {w} 보여줘")
    for w in EN:
        yield from (f"{head} {en} {w} {thing}", f"{head} show {en} {w} {thing} please", f"{head} {w} {thing} {en}", f"{w} {thing}, {head} {en}", f"{head} {en}, {w} {thing}")


class TestTheGrid(P.AtNoonOnAWednesday):
    def check(self, q, reply, out, other):
        head = reply.split("\n")[0]
        self.assertFalse(out and not other, f"only what was to be left out: {q} -> {head}")
        self.assertFalse("빼지 못했습니다" in head and CUT.search(head), f"refused and cut at once: {q} -> {head}")
        self.assertRegex(head, "제외|못했습니다|않았습니다|못합니다", q)              # done, or said not to be: never in silence

    def test_problems(self):
        ids = ("p1", "p2", "b1", "s1")
        bodies = P.ents(ids, hosts=True)
        for thing, mine, names in (("esx08", "esx08.lab", ("", "esx08")), ("포트 다운", "PortOperationalStatusDown", ("",)), ("심각한 문제", "| 심각 |", ("",)),
                                   ("critical", "| 심각 |", ("",))):
            for q in sentences("NI", thing, "문제", "problems"):
                for name in names:
                    out = P.ask(q, bodies=bodies, name=name)
                    if out["kind"] == "problem":
                        rows = [x for x in out["reply"].split("\n") if x.startswith("|")][2:]
                        self.check(q, out["reply"], any(mine in r for r in rows), any(mine not in r for r in rows))

    def test_flows(self):
        for q in sentences("web-01", "db-01", "통신", "flows"):
            for name, peer in (("web-01", ""), ("", ""), ("web-01", "db-01"), ("db-01", "web-01"), ("db-01", "")):
                reply = F.ask(q, name, peer)["reply"]
                rows = [x for x in reply.split("\n") if "->" in x]
                self.check((q, name, peer), reply, any("(db-01)" in r for r in rows), any("(db-01)" not in r for r in rows))

    def test_the_ranking(self):
        for q in sentences("", "db-01", "많이 통신한 VM", "most traffic VMs"):
            reply = F.ask(q.strip(), groups=F.GROUPS)["reply"]
            rows = [x for x in reply.split("\n") if re.match(r"\| \d", x)]
            self.check(q, reply, any("| db-01 |" in r for r in rows), any("| db-01 |" not in r for r in rows))


SYMPTOMS = [f"{w}{x}" for w in ("응답", "연결", "접속", "수집", "동기화", "부팅", "인식", "표시")
            for x in (" 없는", "이 없는", " 안 되는", "이 안 되는", "되지 않는", "하지 않는", " 못 하는")]


class TestADeniedSymptomIsNoLeavingOut(P.AtNoonOnAWednesday):
    """"esx08 응답 없는 문제" is about esx08: the no is on the symptom."""

    def heads(self, q, name=""):
        ids = ("p1", "p2", "b1", "s1")
        out = P.ask(q, bodies=P.ents(ids, hosts=True), name=name)
        rows = [x for x in out["reply"].split("\n") if x.startswith("|")][2:]
        return out["kind"], out["reply"].split("\n")[0], rows

    def test_the_name_alone(self):
        seen = 0
        for q in ([f"NI esx08 {s} 문제" for s in SYMPTOMS] + [f"NI {s} esx08 문제 보여줘" for s in SYMPTOMS]
                  + ["NI esx08 not responding problems", "NI problems on unreachable esx08", "NI esx08 not connected problems", "NI esx08 cannot connect problems",
                     "NI esx08 can't connect issues", "NI esx08 no response problems"]):
            for name in ("", "esx08"):
                kind, head, rows = self.heads(q, name)
                self.assertNotIn("빼지 못했습니다", head, q)
                if kind == "problem" and "거르지 않았습니다" not in head:
                    seen += 1
                    self.assertTrue(rows and all("esx08" in r for r in rows), (q, head))
        self.assertGreater(seen, 60)
        self.assertIn("문제 이름이 BGP 인 것만", self.heads("NI BGP 응답 없는 문제")[1])
        self.assertIn("web-01 ↔ db-01", F.ask("web-01 과 db-01 통신 안 되는 문제")["reply"])

    def test_one_thing_that_is_not_connected_is_a_problem_question(self):
        for q in ("NI esx08 연결되지 않는 문제", "NI esx08 연결이 되지 않는 이슈 보여줘", "esx08 연결되지 않는 문제"):
            for name in ("", "esx08"):
                kind, head, rows = self.heads(q, name)
                self.assertEqual(kind, "problem", q)
                self.assertTrue(rows and all("esx08" in r for r in rows), (q, head))
        self.assertEqual(S.kind_of("NI 연결되지 않는 문제 있어?"), "problem")
        for q, name, peer in (("web-01 이 db-01 과 연결되지 않는 문제", "", ""), ("web-01 이 db-01 과 연결되지 않는 문제", "web-01", "db-01"),
                              ("web-01 이 db-01 과 연결되지 않는 문제", "web-01", ""), ("web-01 연결되지 않는 문제", "web-01", "db-01"),
                              ("web-01 443 포트 연결되지 않는 문제", "web-01", ""), ("web-01 이 10.0.0.5 와 연결되지 않는 문제", "web-01", ""),
                              ("두 VM 이 서로 연결되지 않는 문제", "", ""), ("web-01 연결 기록", "web-01", ""), ("web-01 연결되지 않는 통신 문제", "web-01", ""),
                              ("web-01 통신 문제 있어?", "web-01", "")):
            self.assertEqual(S.kind_of(q, name, peer), "flow", (q, name, peer))

    def test_beside_a_leaving_out_it_changes_nothing(self):
        for s in SYMPTOMS:
            for q in (f"NI esx08 {s} 문제 말고 보여줘", f"NI esx08 {s} 것 빼고 문제", f"NI esx08 숨기고 {s} 문제", f"NI esx08 말고 {s} 문제", f"NI {s} 문제 중에 esx08 제외하고"):
                kind, head, rows = self.heads(q)
                if kind == "problem":
                    self.assertRegex(head, "제외|못했습니다", q)
                    self.assertTrue(any("esx08" not in r for r in rows), (q, head))
        for q in ("NI esx08 에 없는 문제", "NI esx08 과 연결되지 않은 것 말고 문제", "NI problems not connected to esx08", "NI problems not on esx08"):
            self.assertNotIn("↔", self.heads(q)[1], q)
            self.assertIn("못했습니다", self.heads(q)[1], q)
        for q in ("web-01 통신 중 db-01 과 통신하지 않는 것", "web-01 통신 중 db-01 과 통신 없는 것", "web-01 flows not connected to db-01", "web-01 통신 중 db-01 과 안 한 것"):
            head = F.ask(q, "web-01")["reply"].split("\n")[0]
            self.assertIn("db-01 을(를) 빼지 못했습니다", head, q)
            self.assertNotIn("↔", head, q)


STATES = ("해결 안 된", "아직 해결 안 된", "해결되지 않은", "처리 안 된", "조치하지 않은", "확인 안 된", "확인되지 않은", "안 맞는", "맞지 않는", "안 되는", "잘 안 되는", "갱신 안 된", "동기화되지 않은",
          "원인을 알 수 없는", "알 수 없는", "복구 못 하는", "안 없어지는", "사라지지 않는", "응답 없는", "응답하지 않는", "이유 없이 생긴", "안 올라오는", "느려지고 응답 없는", "끝나지 않은")
STATES_EN = ("not resolved", "not responding", "unresolved", "not working", "never fixed", "not yet handled")


class TestADeniedStateIsNoLeavingOut(P.AtNoonOnAWednesday):
    """The other grid (third QA): "해결 안 된", "안 맞는" and "알 수 없는" describe the problem, and what was asked for is still the cut."""

    def test_the_cut_stays(self):
        ids = ("p1", "p2", "b1", "s1")
        bodies = P.ents(ids, hosts=True)
        n = said_so = 0
        for thing, cut, names in (("esx08", "인 것만|든 것만", ("", "esx08")), ("포트 다운", "문제 이름이 포트 다운 인 것만", ("",)), ("MTU", "문제 이름이 MTU 인 것만", ("",)),
                                  ("BGP", "문제 이름이 BGP 인 것만", ("",)), ("심각한", "심각만", ("",))):
            said = [f"NI {x}" for s in STATES for x in (f"{thing} {s} 문제", f"{s} {thing} 문제", f"{thing} 문제 중 {s} 것", f"{s} 문제 중에 {thing} 문제 보여줘", f"{thing} 문제 {s} 거 있어?")]
            if thing in ("BGP", "MTU"):
                said += [f"NI {thing} 가 {s} 문제" for s in STATES]
            if thing != "심각한":
                said += [f"NI {x}" for s in STATES_EN for x in (f"{thing} {s} problems", f"{s} {thing} problems", f"{thing} problems {s}")]
            for q in said:
                for name in names:
                    out = P.ask(q, bodies=bodies, name=name)
                    if out["kind"] != "problem":
                        continue
                    n += 1
                    head = out["reply"].split("\n")[0]
                    self.assertNotRegex(head, "빼지 못했습니다|뺀 것", q)
                    if thing == "esx08" and "거르지 않았습니다" in head:
                        self.assertRegex(head, "문장의 '.+' 을\\(를\\) 읽지 못했습니다", q)
                        said_so += 1
                        continue
                    self.assertRegex(head, cut, q)
        self.assertGreater(n, 600)
        self.assertLess(said_so, n / 10)

    def test_a_flow_that_is_not_seen_is_no_leaving_out(self):
        for q in ("web-01 db-01 통신 안 보여", "web-01 과 db-01 통신 안 되는 거 확인", "web-01 과 db-01 통신 안 돼"):
            self.assertIn("web-01 ↔ db-01", F.ask(q, "web-01")["reply"], q)
        self.assertIn("db-01 을(를) 빼지 못했습니다", F.ask("web-01 통신 중 db-01 과 안 한 것", "web-01")["reply"])

    def test_what_to_leave_out_and_what_to_show_are_two_things(self):
        for q in ("NI 호스트 다운 말고 심각한 문제만", "NI 심각한 문제만, 호스트 다운 말고"):
            head = P.ask(q)["reply"].split("\n")[0]
            self.assertIn("'호스트 다운' 은(는) 빼지 못했습니다 · 심각만 보임", head, q)
        self.assertIn("심각만, 포트 다운 제외", P.ask("NI 포트 다운 말고 심각한 문제만")["reply"])
        self.assertIn("포트 다운을 빼지 못했습니다", P.ask("NI 포트 다운 안 보이게 문제 보여줘")["reply"])
        self.assertIn("열린 것만", P.ask("NI 닫히지 않은 문제")["reply"])


# Ordinary words of every kind, none of them part of a plain question: whatever they do to the sentence, the name alone is not the answer in silence.
FILL = """포함되지 않은|들어가지 않은|속하지 않는|해당하지 않는|무관한|안 봐도 돼|안 봐도 되는|그만 보여주고|이미 아니까|알고 있어|나중에 보고|벌써 본|지겨운|귀찮은|됐어|패스하고|넘기고|넘어가고|건너가고|미루고|접어두고|내버려두고
|놔두고|관두고|그만하고|끝났고|끝낸|처리했으니|고쳤으니|고친|교체한|퇴역한|철거한|옮긴|이관한|폐기한|반납한|남의|우리 게 아닌|담당이 아닌|상관하지 않는|신경 안 쓰는|관심없는|싫은|질린|충분하니|많이 봤으니|어제 봤으니
|말끔한|깨끗한|정상인|멀쩡한|조용한|비슷한|같은 랙의|옆에 있는|반대편|맞은편|건너편|이웃한|바깥|바깥쪽|너머|이전의|다음|대신|대신에|대체할|보다 심한|보다 많은|보다 큰|만큼 심한|처럼 생긴|같이 생긴|이랑 다른|과 다른|하고 다른
|랜선|전원|펌웨어|드라이버|디스크|백업|스냅샷|라이선스|메모리|온도|팬|비용|회의|보고서|점심|휴가|사진|노래|빨간|파란|갑자기|살짝|거의|훨씬|오히려|차라리|설마|부디|제발""".replace("\n", "").split("|")
SYMPTOM_SENTENCES = """esx08 랜카드 고장 문제|esx08 CPU 과열 문제|esx08 재부팅 반복 문제|esx08 PSOD 뜬 문제|esx08 스토리지 경로 끊긴 문제|esx08 LACP 깨진 문제|esx08 LLDP 정보 틀린 문제|esx08 TEP 터널 죽은 문제
|esx08 간헐적으로 끊기는 문제|esx08 지연 심한 문제|esx08 큐 밀리는 문제|esx08 CRC 증가 문제|esx08 버퍼 넘치는 문제|esx08 갑자기 발생한 이슈|esx08 새벽마다 나는 문제|esx08 핑 튀는 문제|esx08 팬 소음 문제|esx08 커널 패닉 문제
|esx08 하트비트 유실 문제|esx08 VLAN 잘못된 문제|esx08 광모듈 온도 높은 문제|esx08 트랜시버 이상 문제|esx08 vSAN 재동기화 느린 문제|esx08 유지보수 모드 관련 문제|esx08 에서 자꾸 튀는 이벤트|esx08 문제 심각한지 봐줘|esx08 문제 빨리 확인 부탁해
|esx08 문제 전부 나열해줘|esx08 이벤트 싹 보여줘|esx08 문제 정리 좀 부탁드려요|esx08 flapping issue|esx08 packet loss problems|esx08 high latency problems|esx08 uplink errors issue|esx08 firmware problems|esx08 CRC errors problem
|esx08 random reboot problems|esx08 storage path problems|esx08 overheating issue|esx08 intermittent problems|esx08 ARP 폭주 문제|esx08 전원 이중화 깨진 문제""".replace("\n", "").split("|")
FILL_EN = ("forget", "don't show", "not interested in", "stop showing", "enough of", "no longer", "aside from", "tired of", "already saw", "done with", "anywhere but", "everywhere except", "far from", "unlike", "opposite", "replacing", "spare", "mute")


class TestAnyWord(P.AtNoonOnAWednesday):
    """The third grid: a word that is not read, between the name and what is asked or behind it. A name the caller sent is held to it for the
    words that can be against the name; beside the others it stays the filter it was."""

    def test_a_name(self):
        self.assertGreater(len(FILL), 100)
        ids = ("p1", "p2", "b1", "s1")
        bodies = P.ents(ids, hosts=True)
        said = [q for w in FILL for q in (f"NI esx08 {w} 문제", f"NI esx08{w} 문제 보여줘", f"NI esx08 은 {w} 문제", f"NI esx08 문제 {w}", f"NI esx08 에 {w} 문제 있어?", f"NI {w} esx08 문제")]
        for q in said + [q for w in FILL_EN for q in (f"NI {w} esx08 problems", f"NI problems, {w} esx08", f"NI esx08 {w} problems")]:
            for name in ("", "esx08"):
                out = P.ask(q, bodies=bodies, name=name)
                rows = [x for x in out["reply"].split("\n") if x.startswith("|")][2:]
                if name and not reading.against(re.findall(r"[가-힣]+|[A-Za-z']+", q)):
                    continue
                if out["kind"] == "problem" and rows and all("esx08" in r for r in rows):
                    self.assertIn("못했습니다", out["reply"].split("\n")[0], (q, name))

    def test_the_other_end(self):
        said = [q for w in FILL for q in (f"web-01 통신 db-01 {w} 것", f"web-01 통신 db-01 은 {w} 보여줘", f"db-01 {w} web-01 통신", f"web-01 통신 중에 {w} db-01")]
        for q in said + [q for w in FILL_EN for q in (f"web-01 flows, {w} db-01", f"{w} db-01, web-01 flows")]:
            for name, peer in (("web-01", ""), ("", ""), ("web-01", "db-01"), ("db-01", "web-01"), ("db-01", "")):
                reply = F.ask(q, name, peer)["reply"]
                rows = [x for x in reply.split("\n") if "->" in x]
                if "db-01" in (name, peer) and not reading.against(re.findall(r"[가-힣]+|[A-Za-z']+", q)):
                    continue
                if rows and all("(db-01)" in r for r in rows):
                    self.assertIn("못했습니다", reply.split("\n")[0], (q, name, peer))
                    self.assertNotIn("↔", reply.split("\n")[0], (q, name, peer))

    def test_a_name_the_caller_sent_holds_in_words_not_known(self):
        # QA round 4: 33 of 56 ordinary symptoms lost the filter `name` always was. Only a word that can be against the name takes it away.
        ids = ("p1", "p2", "b1", "s1")
        bodies = P.ents(ids, hosts=True)
        self.assertGreaterEqual(len(set(SYMPTOM_SENTENCES)), 40)
        for q in SYMPTOM_SENTENCES:
            head = P.ask(f"NI {q}", bodies=bodies, name="esx08")["reply"].split("\n")[0]
            self.assertIn("대상 이름에 'esx08' 가 든 것만", head, q)
            self.assertNotIn("않았습니다", head, q)
        for q in ("NI esx08 이 포함되지 않은 문제", "NI esx08 은 안 봐도 돼 문제 보여줘", "NI esx08 은 나중에 보고 나머지 문제", "NI don't show esx08 problems", "NI esx08 은 이미 아니까 다른 문제",
                  "NI esx08 은 그만 보여주고 문제", "NI problems, not interested in esx08", "NI forget esx08 problems"):
            out = P.ask(q, bodies=bodies, name="esx08")
            self.assertIn("esx08 (으)로 거르지 않았습니다", out["reply"].split("\n")[0], q)
            self.assertEqual(out["count"], 4, q)
        for q in ("NI esx08 빼고 문제", "NI esx08 빼고 패킷 드롭 문제", "NI problems, everything apart from esx08"):
            self.assertIn("대상 esx08 제외 — 뺀 것 3건", P.ask(q, bodies=bodies, name="esx08")["reply"], q)

    def test_the_vm_and_the_peer_the_caller_sent(self):
        self.assertIn("(web-01 의 송수신)", F.ask("web-01 통신 갑자기 느려짐", "web-01")["reply"])
        self.assertIn("(web-01 ↔ db-01)", F.ask("web-01 과 db-01 통신 갑자기 느려짐", "web-01", "db-01")["reply"])
        head = F.ask("web-01 과 db-01 통신 갑자기 느려짐", "web-01")["reply"].split("\n")[0]        # db-01 stands in the sentence only
        self.assertIn("db-01 (으)로 거르지 않았습니다", head)
        self.assertNotIn("↔", F.ask("web-01 통신 db-01 은 안 봐도 돼", "web-01", "db-01")["reply"])
        self.assertIn("db-01 제외 — 뺀 것 2건", F.ask("web-01 flows, everything apart from db-01", "web-01")["reply"])

    def test_topics_keep_their_cut_when_the_rest_is_not_read(self):
        for q in ("NI BGP 세션이 없는 문제", "NI BGP 피어가 없는 문제", "NI BGP 이웃이 없는 문제", "NI BGP 가 안 뜨는 문제", "NI BGP 가 안 뜬 문제", "NI BGP 없는 문제"):
            self.assertIn("문제 이름이 BGP 인 것만", P.ask(q)["reply"], q)
        bodies = P.ents(("b1", "s1"))
        bodies["s1"]["name"] = "CertificateExpiredEvent"
        # "인증서 없는" is taken for a certificate that is missing, not for every problem but the certificates' (decided 12-24, as before).
        self.assertIn("문제 이름이 인증서 인 것만", P.ask("NI 인증서 없는 문제", ids=("b1", "s1"), bodies=bodies)["reply"])
        self.assertIn("포트 다운 제외 — 뺀 것 2건", P.ask("NI 포트 다운 없는 문제")["reply"])

    def test_what_was_not_read_is_named(self):
        bodies = P.ents(("p1", "p2", "b1", "s1"), hosts=True)
        for q, said in (("NI esx08 은 안 봐도 돼 문제 보여줘", "esx08 (으)로 거르지 않았습니다 — 문장의 '안', '봐도' 을(를) 읽지 못했습니다"),
                        ("NI esx08 문제 중 호스트 다운 말고", "'호스트 다운' 은(는) 빼지 못했습니다 · esx08만 보임")):
            self.assertIn(said, P.ask(q, bodies=bodies)["reply"].split("\n")[0], q)
        head = P.ask("NI esx08 esx09 제외하고 문제", bodies=bodies)["reply"].split("\n")[0]
        self.assertIn("대상 esx08·대상 esx09 제외 — 뺀 것 4건", head)


class TestTheTwoCannotBeHeldTogether(unittest.TestCase):
    def test_wanted(self):
        w = S.Wanted(names=("esx08",), name="esx08", topic=(None, "BGP"), severity="CRITICAL", refused=("esx08.lab", "BGP", "심각"))
        self.assertEqual((w.names, w.name, w.topic, w.severity), ((), "", None, ""))
        # What was not asked to be left out still holds.
        w = S.Wanted(names=("esx08", "esx09"), topic=(None, "MTU"), severity="CRITICAL", refused=("esx08",))
        self.assertEqual((w.names, w.topic, w.severity), (("esx09",), (None, "MTU"), "CRITICAL"))


class TestWhatIsPlainlyAskedFor(P.AtNoonOnAWednesday):
    def ask(self, q, name=""):
        ids = ("p1", "p2", "b1", "s1")
        return P.ask(q, bodies=P.ents(ids, hosts=True), name=name)["reply"].split("\n")[0]

    def test_a_name(self):
        for q in ("NI esx08 문제", "NI problems on esx08", "NI esx08 에서 생긴 심각한 문제", "NI esx08 문제 없는 거 맞아?", "NI show me esx08 problems", "NI esx08 최근 3일 문제",
                  "NI esx08 문제는 알겠고 원인이 뭐야"):
            self.assertIn("대상이 'esx08' 인 것만", self.ask(q), q)
        self.assertIn("대상이 'esx09' 인 것만, 대상 esx08 제외", self.ask("NI esx08 말고 esx09 문제"))
        self.assertIn("대상이 'esx08' 인 것만, 포트 다운 제외", self.ask("NI esx08 포트 다운 말고 다른 문제"))
        for q in ("NI problems on hosts other than esx08", "NI esx08 은 됐고 다른 호스트 문제"):
            self.assertIn("대상 esx08 제외 — 뺀 것 3건", self.ask(q), q)

    def test_what_is_known_is_still_the_subject(self):
        for q, label in (("NI BGP 문제는 알겠고 원인이 뭐야?", "BGP"), ("NI 포트 다운 문제 봤고 언제부터야?", "포트 다운"), ("NI BGP 문제는 알겠고 포트 다운 문제 보여줘", "포트 다운")):
            self.assertIn(f"문제 이름이 {label} 인 것만", self.ask(q), q)
        self.assertIn("포트 다운 제외", self.ask("NI 포트 다운은 됐고 다른 문제"))
        out = F.ask("web-01 과 db-01 통신은 알고 있고 app-01 과의 통신", "web-01")
        self.assertIn("web-01 ↔ app-01", out["reply"])
        self.assertEqual(out["count"], 1)

    def test_a_denied_severity_and_a_double_no(self):
        for q in ("NI non-critical port down problems", "NI 심각하지 않은 포트 다운 문제"):
            self.assertIn("문제 이름이 포트 다운 인 것만, 심각 제외 — 뺀 것 1건", self.ask(q), q)
        head = self.ask("NI issues without excluding port down")
        self.assertNotRegex(head, "제외|못했|인 것만")
        self.assertIn("문제 이벤트 4건", head)

    def test_flows(self):
        for q, name in (("web-01 과 db-01 통신", ""), ("web-01 통신에서 db-01 로 가는 것만", "web-01")):
            self.assertIn("web-01 ↔ db-01", F.ask(q, name)["reply"], q)
        for q in ("web-01 통신에서 db-01 로 가는 건 빼고", "web-01 통신 db-01 만 빼고"):
            self.assertIn("db-01 제외 — 뺀 것 2건", F.ask(q, "web-01")["reply"], q)
        self.assertEqual(F.ask("web-01 통신 db-01 빼지 말고", "web-01")["count"], 4)


class TestTheRankingsConditions(unittest.TestCase):
    def test_the_port_is_a_filter(self):
        log = []
        reply = F.ask("443 포트로 가장 많이 통신한 VM", groups=F.GROUPS, log=log)["reply"]
        self.assertIn("포트 443 만", reply)
        self.assertEqual([b["filter"] for _m, p, _h, b in log if p.endswith("groupby")], ["port = 443"] * 2)
        log = []
        F.ask("web-01 과 443 포트로 가장 많이 통신한 VM", groups=F.GROUPS, log=log)
        self.assertEqual([b["filter"] for _m, p, _h, b in log if p.endswith("groupby")],
                         ["destination_vm.name = 'web-01' and port = 443", "source_vm.name = 'web-01' and port = 443"])

    def test_the_others_are_said(self):
        for q, word in (("tcp 로 통신 많은 VM", "tcp"), ("차단된 통신 많은 VM", "차단된"), ("외부와 통신 많은 VM", "외부")):
            self.assertIn(f"{word} 조건은 쓰지 않았습니다", F.ask(q, groups=F.GROUPS)["reply"].split("\n")[0], q)
        for q in ("호스트별 트래픽 상위", "포트별 통신 많은 순위", "top traffic by port"):
            self.assertIn("읽지 못합니다", F.ask(q, groups=F.GROUPS)["reply"], q)

    def test_a_place_is_no_vm_and_three_months_are_not_three_rows(self):
        for q in ("ks-mgmt-cl01 에서 통신 많은 VM", "esx08 호스트의 통신 많은 VM"):
            reply = F.ask(q, groups=F.GROUPS)["reply"]
            self.assertIn("(으)로는 거르지 못했습니다", reply.split("\n")[0], q)
            self.assertIn("| 1 | db-01 |", reply, q)
        out = F.ask("esx08 호스트의 web-01 통신")
        self.assertIn("esx08 (으)로는 거르지 못했습니다, web-01 의 송수신", out["reply"])
        self.assertEqual(out["count"], 4)
        self.assertEqual([S.flowrank.how_many(q, 30) for q in ("지난 3개월 통신 많은 VM", "통신 많은 VM 3개", "상위 5 VM")], [10, 3, 5])


if __name__ == "__main__":
    unittest.main()
