"""Log questions of the 159 sweep of 12-29 whose condition was dropped without a word. The store's answers have the lab's shapes.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1229
"""
import json
import unittest
from dataclasses import replace
from unittest import mock

import test_counts as C
import test_logs as T
from logs_mcp import eventwords, leftout, service, timewin
from logs_mcp.aggregate import asks_counts
from logs_mcp.api_client import LogsError
from logs_mcp.service import wire_len
from test_hours_of_a_day_1225 import at

NOON = at("2026-12-28T12:00")
DAY = 86_400_000


def lines(now):
    def line(host, text, ago):
        return T.line(host, text, ago, now=now)
    return [line("esx08.rainbow.lab", "bootstop[2099]: Host is rebooting", 300), line("esx08.rainbow.lab", "Host has booted", 290),
            line("esx10.rainbow.lab", "sshd[9]: session for root from 10.0.0.9", 200), line("esx10.rainbow.lab", "sshd[9]: Connection closed by 10.0.0.8", 198),
            line("ks-nsx9-edge-01", "bgpd: BGP neighbor 10.1.1.1 is down", 100), line("ks-nsx9-edge-01", "bgpd: BGP table version 7", 95),
            line("ks-nsx9-edge-01", "datapathd: ARP reply received", 90), line("esx09.rainbow.lab", "vmkernel: Fil6: 4094: 'ds1': No space left on device", 80),
            line("esx11.rainbow.lab", "vmkernel: MCE: 200: cpu7: bank9: Memory Controller Error", 70), line("esx11.rainbow.lab", "hostd: something failed error eleven", 60),
            line("esx08.rainbow.lab", "hostd: something failed error eight", 30), line("esx09.rainbow.lab", "vmkernel: a task failed error nine", 25)]


class Store(T.KeywordClient):
    """The lab's store, with counts: `by_host` for a count by host, `now` and `yesterday` for one by time."""

    def __init__(self, by_host=(), counts=(300, 100), refuse=False):
        super().__init__(lines=lines(NOON))
        self.by_host, self.counts, self.refuse = by_host, counts, refuse

    async def search(self, body):
        if "aggregations" not in body:
            return await super().search(body)
        self.bodies.append(body)
        if self.refuse:
            raise LogsError("search", "HTTP 500 SEARCH_ERROR")
        if "per_time" in body["aggregations"]:
            until = int(body["query"]["bool"]["filter"][0]["range"]["timestamp"]["lte"])
            n = self.counts[NOON - until > DAY - 1]
            return C.hist(1, NOON, n) if n else C.hist(0)
        asked = json.dumps(body)
        return C.terms([(h, n) for h, n in self.by_host if '"hostname": "esx' not in asked or h.split(".")[0] in asked])


def ask(q, store=None, cap=2800, svc=None, **kw):
    svc = svc or T.service(store or Store(), cap=cap)
    with mock.patch.object(timewin, "now_ms", lambda: NOON), mock.patch.object(service, "now_ms", lambda: NOON):
        return T.asyncio.run(svc.query(q, **kw))


def reply(q, store=None, **kw):
    return ask(q, store, **kw)["reply"]


# --- which has more
LAB = (("esx09.rainbow.lab", 1_214_942), ("esx08.rainbow.lab", 678_107), ("esx11.rainbow.lab", 55_356), ("esx10.rainbow.lab", 30_121))


class TestWhichHostHasMore(unittest.TestCase):
    def test_both_are_counted(self):
        for q in ("esx08 이랑 esx09 중 오류 로그 더 많은 쪽은?", "esx08 이랑 esx09 중 어디가 오류 로그가 더 많아?", "esx08과 esx09 중 에러가 더 많은 호스트", "esx08 esx09 중 어느 쪽이 에러가 더 많이 났어?",
                  "어제 esx08 이랑 esx09 오류 로그 더 많은 쪽 알려줘"):
            store = Store(LAB)
            out = reply(q, store)
            self.assertTrue(out.startswith("로그(Logs) esx08, esx09 오류 후보 줄"), out)
            self.assertIn("가장 많은 쪽(most) esx09 1,214,942건", out.split("\n")[0], q)
            self.assertIn("| esx08 | 678,107 |", out)
            self.assertNotIn("esx11", out)
            self.assertIn("esx09", json.dumps(C.asked(store)[0]["query"]))
        self.assertIn("most) esx09", reply("esx08 이랑 esx09 중 오류 로그 더 많은 쪽은?", Store(LAB), name="esx08"))      # the model lifts the first name

    def test_none_and_equal(self):
        self.assertIn("esx10 은(는) 0줄", reply("esx08 이랑 esx10 중 오류 로그 더 많은 쪽은?", Store(LAB[:2])))
        self.assertIn("건수가 같음", reply("esx08 이랑 esx09 중 오류 로그 더 많은 쪽은?", Store((("esx08.rainbow.lab", 5), ("esx09.rainbow.lab", 5)))))

    def test_a_count_that_cannot_be_made_is_said(self):
        out = reply("esx08 이랑 esx09 중 오류 로그 더 많은 쪽은?", Store(refuse=True))
        self.assertTrue(out.startswith("호스트별 건수를 세지 못해"), out)
        self.assertIn("error nine", out)

    def test_other_sentences_are_not_comparisons(self):
        for q in ("esx08 이랑 esx09 중 오류 로그 더 많은 쪽 원인", "esx08 중 오류 로그 더 많은 시간", "esx08 이랑 esx09 오류 로그", "esx08 말고 esx09 오류 로그 더 많은 쪽", "esx08 이랑 esx09 중 오류 없는 쪽은?",
                  "오류 로그 더 많은 쪽은?", "esx08 이랑 esx09 로그 비교"):
            self.assertEqual(leftout.which_has_more(q), ([], q))


class TestTheBusiestHosts(unittest.TestCase):
    def test_as_many_rows_as_asked(self):
        out = reply("지난 1시간 오류 로그 가장 많은 호스트 3개", Store(LAB))
        self.assertIn("상위 3개", out.split("\n")[0])
        self.assertLess(out.index("esx09"), out.index("esx08"))
        self.assertNotIn("esx10", out)
        for q in ("지난 1시간 오류 로그 가장 많은 호스트 5개", "오늘 에러 가장 많은 서버 5대 알려줘", "어제 에러 로그 많이 낸 호스트 5개"):
            self.assertEqual((asks_counts(q).kind, asks_counts(q).top), ("host", 5), q)

    def test_a_threshold_or_another_word_is_not_a_rank(self):
        for q in ("오류 로그 많은 호스트 5개 이상", "오류 로그 가장 많은 호스트 5개 원인", "오류 로그 많은 호스트 빼고"):
            self.assertIsNone(asks_counts(q), q)


# --- events
class TestAnEventNoTopicHolds(unittest.TestCase):
    def test_a_reboot_shows_its_lines(self):
        for q in ("esx08 재부팅 로그 찾아줘", "esx08 재부팅한 적 있어?", "esx08 언제 재부팅됐어?", "esx08 재시작 기록", "호스트 재부팅 이력 보여줘", "esx08 reboot logs"):
            out = reply(q)
            self.assertIn("Host has booted", out.split("\n\n", 1)[1], q)
            self.assertNotIn("error eight", out)
        out = reply("esx09 재부팅 로그")
        self.assertIn("그 말이 든 줄 0줄", out)
        self.assertIn("0줄만으로 재부팅이 없었다고 보지 말고", out)
        self.assertIn("esx08, esx09 의 로그", reply("ks-mgmt-cl01 재부팅 로그"))                       # a cluster through its hosts

    def test_an_appliance_restart_is_said_not_to_be_applied(self):
        for q in ("vCenter 어제 재시작한 적 있어?", "NSX 매니저 재부팅 로그", "VM 재시작 이력"):
            self.assertRegex(reply(q).split("\n")[0], r"'재(?:시작|부팅)' 으로는 거르지 않음\(not applied\)", q)

    def test_ssh_sessions(self):
        for q in ("root 로 SSH 접속한 사람 있어?", "root SSH 로그인 로그", "esx10 에 root 계정으로 ssh 로그인한 기록"):
            out = reply(q)
            self.assertIn("session for root", out, q)
            self.assertNotIn("Connection closed", out, q)
            self.assertIn("접속 성공·실패로는 거르지 않음", out.split("\n")[0])
        self.assertIn("Connection closed", reply("SSH 접속 로그 보여줘"))
        self.assertIn("그 말이 든 줄 0줄", reply("esx08 SSH 접속 로그"))
        other = T.service(T.KeywordClient(lines=[T.line("esx10.rainbow.lab", "sshd[9]: Connection closed", 5, now=NOON)]))
        self.assertTrue(reply("root 로 SSH 접속한 사람 있어?", svc=other).startswith("'root' 이(가) 든 줄은 0줄(0 lines)"))
        self.assertIn("'root 로그인' 으로는 거르지 않음(not applied)", reply("esx08 에 root 로 로그인한 기록").split("\n")[0])

    def test_bgp_a_full_disk_and_hardware(self):
        for q, has, title in (("ks-nsx9-edge-01 로그에 BGP down 있어?", "neighbor 10.1.1.1 is down", "BGP 피어 다운"), ("ks-nsx9-edge-01 BGP 세션 끊김 로그", "neighbor 10.1.1.1 is down", "BGP 피어 다운"),
                              ("디스크 full 로그 있어?", "No space left", "데이터스토어 공간 부족"), ("no space left 로그 있어?", "No space left", "데이터스토어 공간 부족"),
                              ("디스크 공간 부족 로그", "No space left", "데이터스토어 공간 부족"), ("esx11 하드웨어 오류 로그 있어?", "MCE: 200", "MCE, corrected")):
            out = reply(q)
            self.assertIn(has, out, q)
            self.assertIn(title, out, q)
            self.assertNotIn("ARP reply", out, q)
            if "BGP" in q:
                self.assertNotIn("error e", out, q)
            else:
                self.assertIn("만으로 거르지 않음(not filtered) -- 그 말이나 패턴의 줄 1줄을 각 표의 앞에", out.split("\n")[0], q)
                self.assertNotIn("| BGP 피어 다운", out[:out.index(f"| {title}" if title in ("데이터스토어 공간 부족",) else title)])
        self.assertIn("BGP table version", reply("ks-nsx9-edge-01 BGP 로그 보여줘"))
        self.assertIn("그 말이나 패턴의 줄은 읽은 줄에서 0줄", reply("esx08 하드웨어 오류 로그 있어?"))

    def test_any_other_word_keeps_the_reading_it_had(self):
        for q in ("esx08 재부팅 방법", "esx08 재부팅해줘", "esx08 재부팅 후 오류 로그", "esx08 재부팅 이후 로그 보여줘", "어제 재부팅한 뒤 esx08 로그", "esx08 재부팅 원인 로그", "esx08 재부팅 횟수 로그", "재부팅 말고 esx08 로그 보여줘",
                  "재부팅 로그 빼고 esx08 로그", "esx08 재부팅 안 한 기록", "esx08 재부팅 시간대별 몇 건 로그", "esx08 재부팅 알림 있어?", "esx08 재부팅 실패 로그", "재부팅하면 로그 남아 있어?", "SSH 접속 방법 로그", "SSH 접속 안 돼 로그",
                  "SSH 로그인 실패 로그", "SSH 끄는 방법", "root 로그", "로그인 페이지 오류 로그", "로그인 안 되는 원인 로그", "BGP 설정 방법 로그", "BGP 말고 오류 로그", "BGP 포함된 로그", "BGP 이웃 추가 로그", "디스크 오류 로그",
                  "디스크 full 해결 방법", "디스크 full 아닌 로그", "로그 디스크 꽉 찼어", "/storage/log 꽉 찼어 로그", "하드웨어 버전 로그", "하드웨어 오류 빼고 로그", "하드웨어 교체 후 로그", "esx08 로그에 오류 있어?"):
            self.assertIsNone(eventwords.event_of(q), q)
        for q, topic in (("hostd 재시작 로그", "hostd"), ("esx08 연결 끊김 로그", "연결 끊김"), ("스위치 포트 다운 로그", "스위치 포트"), ("SSH 로그인 실패 로그", "로그인 실패")):
            self.assertEqual(service.topic_terms(q)[0], topic)
            self.assertIsNone(eventwords.event_of(q, topic), q)
        self.assertNotIn("ESXi 재부팅", reply("파드 재시작 로그"))

    def test_the_answer_keeps_to_the_cap(self):
        for cap in (1000, 1500, 2800):
            for q in ("esx08 재부팅 로그", "esx09 재부팅 로그", "root 로 SSH 접속한 사람 있어?", "디스크 full 로그 있어?", "esx11 하드웨어 오류 로그", "vCenter 재시작한 적 있어?"):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (q, cap))


# --- the store itself
class TestTheStoreItself(unittest.TestCase):
    def test_a_setting_or_the_room_is_said_not_to_be_read(self):
        for q in ("로그 보관 기간 며칠이야?", "로그 보존 기간 얼마야?", "로그 며칠까지 보관돼?", "로그 보관 기간 알려줘"):
            self.assertTrue(reply(q).startswith("로그 보관 기간(retention) 설정값은 이 서버가 읽지 않습니다"), q)
        for q in ("로그 저장소 얼마나 찼어?", "로그 디스크 사용량", "로그 저장소 용량 알려줘", "로그 저장 공간 얼마나 남았어?"):
            self.assertTrue(reply(q).startswith("로그 저장소의 사용량은 이 서버가 읽지 않습니다"), q)

    def test_the_lines_and_the_how_to_are_not_taken(self):
        for q in ("로그 보관 기간 지난 로그 보여줘", "로그 보존 기간 변경 방법", "로그 보관 기간 늘려줘", "esx08 로그 디스크 사용량", "로그 저장소 오류 로그", "로그 저장해줘", "로그 디스크 꽉 찼어", "esx08 로그", "디스크 사용량",
                  "로그 저장소 빼고 용량", "로그 디스크 정리 방법"):
            self.assertEqual(eventwords.store_reply(q), "", q)


# --- against the same time yesterday
class TestAgainstTheSameTimeYesterday(unittest.TestCase):
    def test_both_are_counted(self):
        for q, minutes in (("지금 esx08 오류를 어제 같은 시간이랑 비교해줘", 60), ("esx08 오류 로그 어제 이 시간과 비교", 60), ("최근 3시간 esx08 에러 로그 어제 같은 시간대와 비교해줘", 180)):
            store = Store()
            out = reply(q, store)
            self.assertIn(f"로그(Logs) esx08 오류 후보 줄(error candidates), 지금까지 {minutes}분과 어제 같은 시간 비교: 지금이 200건 많음(3.0배)", out, q)
            (a, b), (c, d) = [tuple(int(x) for x in body["query"]["bool"]["filter"][0]["range"]["timestamp"].values()) for body in C.asked(store)]
            self.assertEqual((a - c, b - d, b - a), (DAY, DAY, minutes * 60_000))
        self.assertIn("같음", reply("esx08 오류를 어제 같은 시간이랑 비교해줘", Store(counts=(7, 7))))
        self.assertIn("| 어제 같은 시간 12-27 11:00 ~ 12-27 12:00 | 0 |", reply("esx08 오류를 어제 같은 시간이랑 비교해줘", Store(counts=(7, 0))))

    def test_a_count_that_cannot_be_made_is_said(self):
        out = reply("지금 esx08 오류를 어제 같은 시간이랑 비교해줘", Store(refuse=True))
        self.assertTrue(out.startswith("어제 같은 시간과의 비교는 하지 못함(not compared) -- 아래는 지금 쪽만."), out)
        self.assertIn("12-28 11:00 ~ 12-28 12:00", out)

    def test_other_comparisons_are_read_as_before(self):
        for q in ("오늘 esx08 오류를 어제와 비교해줘", "esx08 오류 로그 어제 같은 시간", "esx08 오류 지난주 같은 시간이랑 비교해줘", "어제 esx08 오류 로그", "esx08 오류 어제 같은 시간이랑 비교해서 원인 알려줘",
                  "esx08 CPU 어제 같은 시간이랑 비교해줘"):
            self.assertEqual(eventwords.against_yesterday(q), "", q)


# --- a row of the answer before
class TestARowOfTheAnswerBefore(unittest.TestCase):
    def test_the_row_shown_first_is_explained_and_nothing_is_read(self):
        store = Store()
        svc = T.service(store)
        self.assertLess(reply("esx09 오류 로그", svc=svc).index("데이터스토어 공간 부족"), 900)
        n = len(store.bodies)
        out = reply("첫 번째 거 원인이 뭐야?", svc=svc)
        self.assertTrue(out.startswith("로그(Logs) 앞서 본 로그 분석(esx09 "), out)
        self.assertIn("의 1번째 패턴 '데이터스토어 공간 부족'", out)
        self.assertIn("No space left on device", out)
        self.assertEqual(len(store.bodies), n)
        self.assertIn("의 1번째 패턴", reply("1번 원인은?", svc=svc))                                 # asked once more
        reply("esx08 오류 로그", svc=svc)
        self.assertIn("원인을 단정하지 못함(no known pattern)", reply("첫번째 원인 알려줘", svc=svc))

    def test_without_an_answer_before_or_past_its_rows_it_is_read_as_before(self):
        svc = T.service(Store())
        service._ROWS.clear()
        self.assertIn("전체 호스트(all hosts)", reply("첫 번째 거 원인이 뭐야?", svc=svc))
        reply("esx08 오류 로그", svc=svc)
        self.assertNotIn("앞서 본", reply("세 번째 거 원인이 뭐야?", svc=svc))
        reply("esx08 오류 로그", svc=svc)
        reply("로그 보관 기간 며칠이야?", svc=svc)
        self.assertNotIn("앞서 본", reply("첫 번째 거 원인이 뭐야?", svc=svc))
        for q in ("첫 번째 오류 로그 보여줘", "1 원인", "두 원인", "첫 번째 호스트 원인", "esx08 첫 번째 거 원인", "원인이 뭐야?"):
            self.assertEqual(eventwords.row_asked(q), 0, q)


# --- the second sweep (158): a length said in words
def window(q):
    a, b, how = timewin.parse_window(q, NOON)
    return round((b - a) / 3_600_000, 1), b == NOON, how


class TestALengthInWords(unittest.TestCase):
    def test_hours_days_and_weeks(self):
        for q, hours in (("지난 한 시간 오류 로그 보여줘", 1), ("esx09 한 시간 전부터 오류 로그", 1), ("지난 세 시간 동안 vCenter 로그", 3), ("show me error logs from esx08 in the last hour", 1),
                         ("errors in the past hour", 1), ("최근 두 시간 esx10 오류 로그", 2), ("최근 두시간 반 오류 로그", 2.5), ("지난 열두 시간 오류", 12), ("지난 한시간동안 에러", 1),
                         ("최근 하루 오류 로그", 24), ("errors in the last day", 24), ("errors in the last two hours", 2), ("last three days errors", 72), ("최근 삼일 로그", 72),
                         ("최근 세 주 오류 로그", 504), ("최근 한 달 오류 로그", 720), ("최근 2시간 이내 오류 로그", 2), ("지난 한 시간 이내 오류", 1), ("어제 말고 지난 한 시간 로그", 1)):
            self.assertEqual(window(q)[:2], (hours, True), q)

    def test_it_is_what_the_digits_are(self):
        for words, digits in (("지난 한 시간 오류 로그", "지난 1시간 오류 로그"), ("최근 두 시간 esx10 오류 로그", "최근 2시간 esx10 오류 로그"), ("지난 두 주간 오류 로그", "지난 2주간 오류 로그")):
            self.assertEqual(timewin.parse_window(words, NOON), timewin.parse_window(digits, NOON))

    def test_beside_the_same_time_yesterday(self):
        self.assertIn("지금까지 60분과 어제 같은 시간 비교", reply("지난 한 시간 esx08 오류 로그 어제 같은 시간과 비교해줘"))
        self.assertIn("지금까지 300분과 어제 같은 시간 비교", reply("지난 다섯 시간 esx08 오류 로그 어제 같은 시간과 비교해줘"))

    def test_what_is_no_such_length_is_left(self):
        for q in ("지난 한 시간 말고 어제 오류 로그", "어제 두 시간 동안 오류 로그", "어젯밤 2시부터 한 시간 오류 로그", "오류 로그 한 시간마다 몇 건", "지난 한 시간대 오류", "최근 한 시간 단위로 오류 몇 건",
                  "last day of the month errors", "errors except the last hour", "errors every hour", "last week errors", "최근 한 일 로그", "최근 이 주 로그", "최근 일주일 오류", "지난 한 주 오류",
                  "esx08 두 시간 전 오류 로그", "한 시간 전에 재부팅한 esx08 오류 로그", "두 시간 전부터 한 시간 전까지 오류 로그", "esx08 한 시간 동안 끊긴 로그", "'지난 한 시간' 이 들어간 로그", "지난 2시간 오류",
                  "지난 30분 오류 로그", "최근 오류 로그", "오류 로그"):
            self.assertEqual(timewin.in_digits(q), q)

    def test_the_first_line_says_it(self):
        self.assertIn("(지난 1시간)", reply("지난 한 시간 오류 로그 보여줘").split("\n")[0])
        self.assertIn("상위", reply("지난 두 시간 오류 로그 가장 많은 호스트 3개", Store(LAB)))

    def test_a_quarter_is_not_minutes(self):
        for q, said in (("지난 4분기 오류 로그", "지난 4분기"), ("3분기 오류 로그", "3분기"), ("이번 분기 오류 로그", "이번 분기")):
            hours, _, how = window(q)
            self.assertEqual(hours, 24, q)
            self.assertIn(f"'{said}' 은(는) 읽지 못함", how)
        self.assertEqual(window("지난 4분 오류 로그")[2], "지난 4분")
        self.assertEqual(window("지난 4분 기록")[2], "지난 4분")


class Grown(Store):
    """Counts by host that differ between the stretch up to now and the one compared with."""

    def __init__(self, now, before, **kw):
        super().__init__(now, **kw)
        self.now, self.before = now, before

    async def search(self, body):
        if "by_host" in (body.get("aggregations") or {}) and not self.refuse:
            self.bodies.append(body)
            asked = [b for b in self.bodies if "aggregations" in b]
            return C.terms(list(self.now if len(asked) == 1 else self.before))
        return await super().search(body)


def spans(store):
    return [tuple(timewin.kst(int(b["query"]["bool"]["filter"][0]["range"]["timestamp"][k]), True) for k in ("gte", "lte")) for b in C.asked(store)]


class TestWhichHostsGrew(unittest.TestCase):
    NOW, BEFORE = (("esx09.rainbow.lab", 900), ("esx08.rainbow.lab", 500), ("ks-vsp", 40)), (("esx09.rainbow.lab", 880), ("esx08.rainbow.lab", 100))

    def test_against_the_hour_before(self):
        for q in ("로그 급증한 호스트", "로그가 갑자기 늘었는데 어디서 나는 거야?", "로그 급증 호스트 알려줘", "로그량이 늘어난 호스트가 어디야?"):
            store = Grown(self.NOW, self.BEFORE)
            out = reply(q, store)
            self.assertTrue(out.startswith("로그(Logs) 전체 호스트"), out)
            self.assertIn("esx08 +400건(100 → 500, 5.0배), 늘어난 호스트 3대", out.split("\n")[0], q)
            self.assertIn("| ks-vsp | 40 | 0 | +40 |", out)
            self.assertEqual(spans(store), [("12-28 11:00", "12-28 12:00"), ("12-28 10:00", "12-28 11:00")], q)

    def test_against_yesterday(self):
        store = Grown(self.NOW, self.BEFORE)
        self.assertIn("esx08 +400건", reply("어제보다 로그 많아진 호스트", store))
        self.assertEqual(spans(store), [("12-28 00:00", "12-28 12:00"), ("12-27 00:00", "12-27 12:00")])
        store = Grown(self.NOW, self.BEFORE)
        self.assertIn("오류 후보 줄", reply("지난 한 시간 오류가 어제보다 늘어난 호스트", store))
        self.assertEqual(spans(store), [("12-28 11:00", "12-28 12:00"), ("12-27 11:00", "12-27 12:00")])

    def test_as_many_rows_as_asked(self):
        for q in ("로그 급증한 호스트 2대", "로그 급증한 호스트 상위 2개 알려줘", "어제보다 로그 많아진 호스트 2개만"):
            out = reply(q, Grown(self.NOW, self.BEFORE))
            self.assertIn("| esx08", out, q)
            self.assertNotIn("| esx09", out, q)
        self.assertIsNone(eventwords.surge_asked("로그 급증한 호스트 5대 이상"))

    def test_none_grew_and_no_line(self):
        self.assertIn("늘어난 호스트를 찾지 못함", reply("로그 급증한 호스트", Grown(self.BEFORE, self.NOW)))
        self.assertIn("0줄이라 비교하지 못함", reply("로그 급증한 호스트", Grown((), ())))

    def test_a_count_not_read_is_not_zero(self):
        self.assertIn("세지 못함", reply("로그 급증한 호스트", Grown(self.NOW, self.BEFORE, refuse=True)))
        ten = tuple((f"esx{n}.rainbow.lab", 100 + n) for n in range(20, 30))
        out = reply("로그 급증한 호스트", Grown(ten, tuple((f"other{n}", 5) for n in range(10))))
        self.assertIn("10대는 견준 구간의 수를 못 읽음", out)
        self.assertNotIn("늘어난 호스트 10대", out)
        self.assertIn("줄이 많은 10대만 비교함", out)

    def test_other_sentences_are_not_taken(self):
        for q in ("로그 급증 원인", "로그 급증한 호스트 원인이 뭐야", "지난주보다 로그 많아진 호스트", "로그 급증 안 한 호스트", "vCenter 로그 급증한 호스트", "esx08 로그 급증했어?", "로그 급증하면 어떻게 해?", "로그 많은 호스트",
                  "로그 가장 많이 보내는 호스트", "재부팅 로그 급증한 호스트", "NTP 로그 급증한 호스트", "로그 급증 알림 만들어줘", "esx08 빼고 로그 급증한 호스트", "로그 급증한 호스트 몇 대야?", "로그 늘리는 방법"):
            self.assertIsNone(eventwords.surge_asked(q), q)

    def test_it_fits_a_small_answer(self):
        many = tuple((f"esx{n}.rainbow.lab", 1000 - n) for n in range(20, 30))
        for cap in (1500, 2000):
            self.assertLessEqual(wire_len(ask("로그 급증한 호스트", Grown(many, many[:4]), cap=cap)), cap)


class TestDisconnects(unittest.TestCase):
    def found(self, q, text):
        store = Store()
        store.lines = store.lines + [T.line("esx12.rainbow.lab", text, 20, now=NOON)]
        return reply(q, store)

    def test_storage_and_network(self):
        for q in ("스토리지 끊긴 로그 있어?", "스토리지 단절 로그", "데이터스토어 연결 끊긴 로그", "스토리지 연결이 끊긴 로그 보여줘"):
            for text in ("vobd: Lost access to volume 5f3 (ds1) due to connectivity issues", "vmkernel: StorageApdHandler: APD start for naa.1: All Paths Down", "vmkernel: Device is in PDL: Permanent Device Loss",
                         "vmkernel: WARNING: NFS: 221: Lost connection to server 10.0.0.7 mount point /vol"):
                out = self.found(q, text)
                self.assertIn("주제 스토리지 단절", out.split("\n")[0], q)
                self.assertNotIn("Host is rebooting", out)
                self.assertIn("그 말이 든 줄 1줄", out, (q, text))
        for q in ("네트워크 단절 로그", "네트워크 끊긴 로그 있어?", "네트워크 연결 끊김 로그"):
            out = self.found(q, "vobd: Lost network connectivity on virtual switch \"vSwitch0\"")
            self.assertIn("주제 네트워크 단절", out.split("\n")[0], q)
            self.assertIn("그 말이 든 줄 1줄", out, q)

    def test_a_line_the_topic_before_found_is_kept(self):
        self.assertIn("그 말이 든 줄 1줄", self.found("네트워크 연결 끊김 로그", "vpxd: Host esx12 disconnected from vCenter error"))

    def test_other_sentences_are_left(self):
        for q in ("스토리지 끊김 원인", "스토리지 끊겼을 때 조치 방법", "네트워크 단절 아닌 로그", "네트워크 안 끊긴 호스트 로그", "네트워크 로그", "스토리지 로그", "vMotion 네트워크 끊김 로그 방법"):
            self.assertIsNone(eventwords.event_of(q, service.topic_terms(q)[0]), q)

    def test_apd_and_pdl_are_both_searched(self):
        for q in ("APD PDL 로그 있어?", "PDL 이나 APD 로그", "APD/PDL 로그 있어?"):
            self.assertIn("그 말이 든 줄 1줄", self.found(q, "vmkernel: Device is in PDL: Permanent Device Loss"), q)
        self.assertIn("주제 APD(topic", self.found("APD 로그 있어?", "x"))
        self.assertEqual(service.topic_terms("APD PDL")[0], "APD")           # the gateway's label of a pattern's title


class TestASentenceThatLeansOnTheLast(unittest.TestCase):
    def test_what_is_not_carried_over_is_said(self):
        for q, lost in (("에러만", "호스트·기간·주제"), ("왜?", "호스트·기간·주제"), ("누가 했어?", "호스트·기간·주제"), ("그럼 어제는?", "호스트·주제"), ("지난 30분 것만", "호스트·주제"), ("esx10 만", "기간·주제"),
                        ("esx09 는?", "기간·주제")):
            first = reply(q).split("\n")[0]
            self.assertTrue(first.startswith("로그(Logs)"), first)
            self.assertIn(f"앞 질문의 {lost}는 이어받지 않음", first, q)

    def test_a_whole_question_says_nothing_of_it(self):
        for q in ("esx10 오류만 보여줘", "오류 로그만 보여줘", "어제 오류 로그는?", "esx10 에러 로그", "어제 esx08 오류만", "로그", "vSAN 오류 로그는?", "나머지 보여줘", "로그인 실패 로그는?", "왜 esx08 이 재부팅됐어?"):
            self.assertEqual(eventwords.leans_on_the_last(q), "", q)


# --- the independent QA of the first half (0b19a781)
def with_line(host, text):
    store = Store()
    store.lines = store.lines + [T.line(host, text, 20, now=NOON)]
    return store


class TestNoLineIsLostByAskingForIt(unittest.TestCase):
    def test_hardware_in_the_packs_words(self):
        for text, title in (("PSU 2: Power supply failure detected, redundancy lost error", "전원 공급 장치"), ("vobd: Fan 3 speed below minimum error", "팬 고장"), ("Drive 4 fault error", "드라이브 장애"),
                            ("PCIe slot 3 fault error", "PCIe 오류"), ("CPU 1 IERR error", "프로세서 치명"), ("FQXSPPW0063M : error reported", "FQX"), ("kernel: blk_update_request: I/O error, dev sda", "디스크 I/O")):
            self.assertIn(title, reply("하드웨어 장애 로그 있어?", with_line("xcc-esx11", text)), text)
            self.assertNotIn("0 lines", reply("하드웨어 오류 로그", with_line("xcc-esx11", text)), text)

    def test_a_disk_among_the_hardware(self):
        out = reply("esx11 디스크 하드웨어 고장 로그", with_line("esx11.rainbow.lab", "vmkernel: ScsiDeviceIO: naa.5: I/O error predictive failure"))
        self.assertIn("'디스크 하드웨어 오류' 만으로 거르지 않음(not filtered) -- 그 말이나 패턴의 줄 1줄", out)
        rows = out[out.index("Unclassified line"):]
        self.assertLess(rows.index("predictive failure"), rows.index("error eleven"))
        self.assertIsNone(eventwords.event_of("esx11 CPU 하드웨어 오류 로그"))

    def test_a_full_disk_in_other_words(self):
        for text in ("vpxd: Datastore usage on disk error: file system /storage/log is 99% full", "srv: The C: disk is at or near capacity. error", "vmkernel: datastore ds1 out of space error",
                     "etcd: mvcc: database space exceeded error", "app: no more space on volume error", "vpxd: /storage/seat 100% error", "db: The transaction log for database 'x' is full"):
            self.assertIn("패턴의 줄 2줄", reply("디스크 공간 부족 로그 있어?", with_line("ks-vcs9-mgmt", text)), text)

    def test_none_of_the_phrases_is_not_none_of_the_event(self):
        store = Store()
        store.lines = store.lines[-2:]
        for q in ("하드웨어 오류 로그 있어?", "디스크 full 로그 있어?"):
            out = reply(q, store)
            self.assertIn("0줄이고, 있는 것은 다른 오류임(다른 문구로 적혔을 수 있음)", out)
            self.assertIn("error nine", out)
        for q in ("스토리지 끊긴 로그 있어?",):
            out = reply(q, store)
            self.assertIn("찾은 문구(searched): ", out)
            self.assertIn("다른 문구로 적힌 줄은 있을 수 있음", out)
            self.assertNotIn("그 주제의 로그 없음", out)


EVERYTHING = ("vmkernel: MCE: 1282: Uncorrected error, PCC", "mce: [Hardware Error]: Machine check events logged error", "FQXSPPW0009M: Power supply 1 has failed", "XCC: Fan 5A failed below lower critical",
              "XCC: Drive 3 fault detected", "XCC: PCIe slot 4 fault error", "XCC: DIMM 7 disabled due to error", "NVRM: Xid (PCI:0000:3b:00): 63, row remap failed", "blk_update_request: I/O error, dev sda",
              "vmkernel: vSAN disk naa.5000 permanent error, unhealthy failed", "LSOM: LSOMEventNotify: Disk naa failed permanent error", "ScsiDeviceIO: naa.600 failed H:0x0 D:0x2 P:0x0 Valid sense data: 0x4 0x44 0x0",
              "Fil6: 4094: 'ds1': No space left on device", "vpxd: No space left on /storage/log error", "etcdserver: mvcc: database space exceeded error", "ORA-00257: archiver error", "MSSQL Error: 9002, Severity: 17",
              "vobd: Lost access to volume 5f (ds1) error", "vobd: Lost network connectivity on virtual switch error", "bgpd: BGP neighbor 10.1.1.1 is down", "sshd[3]: Failed password for root from 1.2.3.4",
              "vmkernel: WARNING: NFS: 221: Lost connection to the server nas1 mount point /vol error")


class TestNoPatternIsLost(unittest.TestCase):
    """What the analysis of every error shows is shown by these two questions too, whatever their words are (QA of 6b2455cd: a failed vSAN disk was gone)."""

    def titles(self, svc, q):
        out = ask(q, svc=svc)["reply"]
        return {p.title for p in svc.index.patterns if f"| {p.title} |" in out}, out

    def test_the_patterns_of_every_error_are_among_them(self):
        store = Store()
        store.lines = store.lines + [T.line("esx08.rainbow.lab", text, 20 + n, now=NOON) for n, text in enumerate(EVERYTHING)]
        svc = T.service(store, cap=200_000)
        every, _ = self.titles(svc, "오류 로그 있어?")
        self.assertGreater(len(every), 14)
        for q in ("하드웨어 오류 로그 있어?", "하드웨어 장애 로그", "디스크 하드웨어 고장 로그", "디스크 full 로그 있어?", "디스크 공간 부족 로그", "esx08 하드웨어 오류 로그"):
            found, _ = self.titles(svc, q)
            shown_before = self.titles(svc, "esx08 오류 로그")[0] if "esx08" in q else every
            self.assertEqual(shown_before - found, set(), q)

    def test_a_line_the_two_ends_do_not_reach_is_added(self):
        store = Store()
        store.lines = [T.line("esx08.rainbow.lab", f"hostd: something failed error {n}", n, now=NOON) for n in range(1, 60)] + [
            T.line("esx08.rainbow.lab", "XCC: Fan 5A failed below lower critical", 30, now=NOON)]
        svc = T.service(store)
        svc.config = replace(svc.config, fetch_limit=10)
        out = ask("하드웨어 오류 로그 있어?", svc=svc)["reply"]
        self.assertIn("| 팬 고장", out)
        self.assertNotIn("| 팬 고장", ask("오류 로그 있어?", svc=svc)["reply"])


class TestTheConditionOfAComparison(unittest.TestCase):

    def test_it_is_counted_by_it(self):
        for q, word in (("esx08 이랑 esx09 중 재부팅 로그 더 많은 쪽은?", "Host is rebooting"), ("esx08 이랑 esx09 중 SSH 접속 로그 더 많은 쪽은?", "sshd"), ("esx08 재부팅 로그 어제 같은 시간과 비교해줘", "Host is rebooting"),
                        ("esx08 SSH 접속 로그 어제 같은 시간과 비교해줘", "sshd"), ("esx08 이랑 esx09 중 NTP 로그 더 많은 쪽은?", "ntpd")):
            store = Store(LAB)
            out = reply(q, store)
            self.assertIn("주제", out.split("\n")[0], q)
            self.assertIn(word, json.dumps(C.asked(store)[0]["query"]), q)

    def test_what_is_not_counted_names_no_winner(self):
        for q in ("esx08 이랑 esx09 중 CPU 사용률 로그 더 많은 쪽은?", "esx08 이랑 esx09 중 경고 로그 더 많은 쪽은?", "esx08 이랑 esx09 중 SSH 로그 더 많은 쪽은?", "esx08 이랑 ks-vcs9-mgmt 중 재부팅 로그 더 많은 쪽은?"):
            store = Store(LAB)
            out = reply(q, store)
            self.assertNotIn("most)", out, q)
            self.assertEqual(C.asked(store), [], q)

    def test_a_cluster_is_no_host_with_no_line(self):
        store = Store(LAB)
        out = reply("esx08 이랑 ks-mgmt-cl01 중 오류 로그 더 많은 쪽은?", store)
        self.assertIn("'ks-mgmt-cl01' 은(는) 자기 이름으로 로그를 보내지 않고", out)
        self.assertNotIn("most)", out)
        self.assertEqual(C.asked(store), [])

    def test_a_topic_is_still_compared_with_yesterday(self):
        self.assertIn("주제 GPU 줄, 지금까지 60분", reply("esx08 GPU 로그 어제 같은 시간과 비교해줘"))
        self.assertIn("비교는 하지 못함", reply("esx08 CPU 로그 어제 같은 시간과 비교해줘"))

    def test_a_severity_beside_yesterday_is_said(self):
        self.assertIn("'경고' 심각도로는 거르지 않음", reply("지금 esx08 경고 로그를 어제 같은 시간과 비교해줘").split("\n")[0])
        self.assertNotIn("심각도", reply("지금 esx08 오류를 어제 같은 시간이랑 비교해줘"))

    def test_words_that_are_a_condition(self):
        for q, left in (("esx08 이랑 esx09 오류 로그", ""), ("어제 esx08과 esx09 에러", ""), ("esx08 오류를", ""), ("esx08, esx09 CPU 사용률 로그", "CPU 사용률"), ("esx08 경고 로그", "경고")):
            self.assertEqual(eventwords.uncounted(q), left, q)


class TestWhatTheNameIs(unittest.TestCase):
    def test_an_appliance_reboot_is_not_looked_for_by_an_esxi_hosts_words(self):
        for name in ("ks-vcs9-mgmt", "ks-nsx9-edge-01"):
            out = reply(f"{name} 재부팅 로그", with_line(name, "systemd[1]: Startup finished; system rebooted"))
            self.assertIn("'재부팅' 으로는 거르지 않음", out.split("\n")[0])
            self.assertIn("system rebooted", out)
        self.assertIn("Host is rebooting", reply("esx08 재부팅 로그"))


class TestTheRowsRunOut(unittest.TestCase):
    def test_after_fifteen_minutes_and_after_a_cause(self):
        svc = T.service(Store())
        reply("esx09 오류 로그", svc=svc)
        service._ROWS["at"] -= service.BROWSE_TTL_S + 1
        self.assertNotIn("앞서 본", reply("첫 번째 거 원인이 뭐야?", svc=svc))
        reply("esx09 오류 로그", svc=svc)
        T.asyncio.run(svc.incident("esx09 원인 분석"))
        self.assertNotIn("앞서 본", reply("첫 번째 거 원인이 뭐야?", svc=svc))


if __name__ == "__main__":
    unittest.main()
