"""말한 때를 버리고 다른 때를 답하던 문장들(#1195, 2026-12-25): 요일 + 시각, 영어 요일, 시간대, 없는 날짜, 아직 오지 않은 날, "엿새 전", 미해결, 날과 시각
사이에 낀 이름.
Sentences whose time was dropped and another time answered (#1195): a weekday with an hour, English weekdays, time zones, a date in no
calendar, a day to come, "엿새 전", alerts still open, and a name between the day and its hours."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import test_hours_of_a_day_1225 as H
import test_week_calendar_1222 as W
from product_mcp import phrases, timeofday, trend

NOW = "2026-12-24T14:20"          # a Thursday


def at(text):
    return W.at(f"2026-12-{text}")


class TestWhatIsRead(unittest.TestCase):
    def reads(self, q, begin, end, now=NOW):
        lab = H.ask(q, now)[2]
        self.assertIn((at(begin), at(end)), lab.alert_ranges + lab.windows, (q, now))

    def test_alerts_and_a_metric(self):
        for said, begin, end in (("월요일 9시", "21T09:00", "21T10:00"), ("월요일 18시까지", "21T00:00", "21T18:00"), ("지난주 월요일 9시", "14T09:00", "14T10:00"), ("금요일 9시", "18T09:00", "18T10:00"),
                                 ("Monday 9 to 18", "21T09:00", "21T18:00"), ("Monday to Wednesday", "21T00:00", "24T00:00"), ("Monday", "21T00:00", "22T00:00")):
            for rest in ("알림", "esx08 CPU 사용률 추이"):
                self.reads(f"{said} {rest}", begin, end)

    def test_a_name_between_the_day_and_its_hours(self):
        for day, begin in (("이틀 전", 22), ("어제", 23), ("월요일", 21), ("12월 22일", 22)):
            for q in (f"{day} esx08 CPU 9시부터 18시까지 추이", f"{day} esx08 9시부터 18시까지 알림", f"{day} esx08 업무 시간 알림"):
                self.reads(q, f"{begin}T09:00", f"{begin}T18:00")
        self.reads("어젯밤 esx08 22시부터 6시까지 CPU 추이", "23T22:00", "24T06:00")

    def test_the_night_before_just_after_midnight(self):
        """At 00:15 today's one o'clock has not come: the night before, as Logs reads it."""
        for now, day in (("2026-12-24T00:15", 23), ("2026-12-24T01:00", 23), ("2026-12-24T05:30", 24), ("2026-12-23T23:50", 23)):
            self.reads("지난밤 1시부터 3시까지 알림", f"{day}T01:00", f"{day}T03:00", now)

    def test_a_ranking_tool_reads_one_days_business_hours(self):
        _out, said, lab = H.ask("어제 업무 시간 CPU 사용률 높은 VM", NOW, "ops_top_n", kind="VirtualMachine", metric="CPU usage")
        self.assertEqual(set(lab.windows), {(at("23T09:00"), at("23T18:00"))})
        self.assertIn("업무 시간은 09~18시로 읽었습니다", said)

    def test_a_bare_cpu_with_asking_words(self):
        for q in ("11월에 esx08 CPU 어땠어?", "esx08 CPU 11월 최대값", "지난 7일 esx08 CPU 어땠어?"):
            self.assertIn("평균(avg)", H.ask(q, NOW)[1], q)

    def test_only_the_open_ones(self):
        for said in ("미해결", "해결 안 된", "진행 중인", "아직 해결되지 않은"):
            self.assertIn("해소된 알림 제외", H.ask(f"지난 7일 {said} 알림", NOW)[1], said)
        self.assertNotIn("해소된 알림 제외", H.ask("미해결 알림 말고 지난 7일 알림", NOW)[1])


class TestWhatIsNot(unittest.TestCase):
    def refused(self, q, words, now=NOW):
        _out, said, lab = H.ask(q, now)
        self.assertIn(words, said, q)
        self.assertEqual(lab.alert_ranges + lab.windows, [], q)

    def test_a_day_to_come(self):
        for said in ("내일", "모레", "다음 주", "다음 주말", "다음 달"):
            self.refused(f"{said} 알림 보여줘", f"'{said}' 은(는) 아직 오지 않아")
        for q in ("내일 점검인데 알림 있어?", "내일 배포 전 알림 확인", "report alerts by Friday"):         # of now
            self.assertIn("진행 중(ACTIVE)", H.ask(q, NOW)[1], q)

    def test_a_time_zone(self):
        for said in ("어제 9시~10시 EST", "어제 UTC", "어제 9시 UTC", "2026-12-23 UTC"):
            self.refused(f"{said} 알림", "시간대는 읽지 못했습니다")
        for said, begin, end in (("어제 9시~10시 UTC", "23T18:00", "23T19:00"), ("어제 9시~10시 GMT-5", "23T23:00", "24T00:00"), ("어제 9시~10시 UTC+9", "23T09:00", "23T10:00"), ("어제 9시~10시 KST", "23T09:00", "23T10:00"), ("어제 9시~10시 GMT+9", "23T09:00", "23T10:00"), ("어제 9시~10시 UTC+09:00", "23T09:00", "23T10:00"), ("2026-12-23T09:00Z", "23T18:00", "23T19:00"), ("2026-12-23T09:00:00.123Z ~ 2026-12-23T10:00:00Z", "23T18:00", "23T19:00")):
            self.assertIn((at(begin), at(end)), H.ask(f"{said} 알림", NOW)[2].alert_ranges, said)

    def test_a_word_that_is_of_the_thing_asked_for_moves_no_hours(self):
        """"전 호스트" is every host, "이전 작업" a migration, "CST 클러스터" a cluster's name (sentence QA of 679a0864)."""
        for said in ("전 호스트", "전 VM", "전 서버", "이전 작업", "이전 중 뜬", "뒤 랙"):
            for hours in ("9시부터 18시까지", "9~18시"):
                self.assertIn((at("23T09:00"), at("23T18:00")), H.ask(f"어제 {hours} {said} 알림", NOW)[2].alert_ranges, (hours, said))
        for said in ("이후", "이전", "빼고", "전", "끝난 뒤"):
            self.refused(f"어제 9시~18시 {said} 알림", "부분을")
        for q in ("어제 CST 클러스터 알림", "어제 UTC 시간 오차 알림"):
            self.assertIn((at("23T00:00"), at("24T00:00")), H.ask(q, NOW)[2].alert_ranges, q)
        self.assertNotIn("달력에 없는", H.ask("Ethernet 2/30 ~ 3/1 알림", NOW)[1])
        self.assertTrue(H.ask("어제 업무 시간 이전 작업 esx08 CPU 사용률", NOW)[1].startswith("시간대 조건(time filter)"))

    def test_two_ranges_or_a_day_to_come(self):
        for q in ("어제 9시~12시, 13시~18시 알림", "어제 9시~12시와 13시~18시 알림"):
            said = H.ask(q, NOW)[1]
            self.assertIn("13시~18시' 부분을", said, q)
            self.assertNotIn("('')", said, q)
        self.refused("이번 주 금요일 알림", "'이번 주 금요일' 은(는) 아직 오지 않아")
        self.assertNotIn("요일이 둘이라", H.ask("월요일 대비 화요일 esx08 CPU 사용률", NOW)[1])
        self.assertIn((at("21T00:00"), at("22T00:00")), H.ask("월요일 배포하고 화요일 재기동한 esx08 CPU 사용률 추이", NOW)[2].windows)             # two times: as before

    def test_a_time_of_something_else(self):
        """"심야에 교체한 esx08 어제 CPU 사용률" was asked back about its "심야", with yesterday said beside it. A sentence of more than one time is answered as before the
        words learnt lately (test_two_times_1227 holds the table); so is one that says only when something was done to a thing."""
        for aside in ("심야에 교체한", "18시부터 다음 날 9시까지 작업한", "닷새 전에는 정상이던", "간밤에는 조용했던", "한 달 전에 산"):
            self.assertIn((at("23T00:00"), at("24T00:00")), H.ask(f"{aside} esx08 어제 CPU 사용률", NOW)[2].windows, aside)
        for aside in ("닷새 전에 패치한", "심야에 재부팅한", "9시 UTC에 재부팅한", "18시부터 다음 날 9시까지 작업한"):
            self.assertIn("진행 중(ACTIVE", H.ask(f"{aside} esx08 지금 알림 보여줘", NOW)[1], aside)
            self.assertIn("진행 중(ACTIVE", H.ask(f"{aside} esx08 알림 보여줘", NOW)[1], aside)
        self.assertIn("진행 중(ACTIVE", H.ask("esx08 지금 알림", NOW)[1])
        self.refused("어제 심야 esx08 CPU 사용률", "정해져 있지 않습니다")
        self.refused("닷새 전 알림 지금 보여줘", "부분을")
        self.refused("월요일 화요일 알림", "한 기간이 아닙니다")
        for q in ("업무 시간 빼고 지난달 esx08 CPU 사용률", "지난달 esx08 CPU 사용률 야간 제외하고"):                      # the very hours left out were given, one time or two
            self.assertNotIn("평균(avg)", H.ask(q, NOW)[1], q)
        self.refused("어제 9시~12시, 14시~18시 알림", "부분을")
        self.assertIn((at("23T09:00"), at("23T11:00")), H.ask("어제 9시부터 2시간 알림 지금 보여줘", NOW)[2].alert_ranges)

    def test_hours_in_utc_whatever_follows_them(self):
        """"어제 9시~10시 UTC 기준 알림" was cut at its "10시 UTC" and ran from nine in Korea to now."""
        for behind in ("기준 알림", "운영 클러스터 알림", "에 난 알림", "알림"):
            self.assertIn((at("23T18:00"), at("23T19:00")), H.ask(f"어제 9시~10시 UTC {behind}", NOW)[2].alert_ranges, behind)
        self.assertIn((at("23T18:00"), at("23T19:00")), H.ask("어제 09:00~10:00 UTC 운영 클러스터 알림", NOW)[2].alert_ranges)
        for asked in ("CPU 사용률 높은 VM", "메모리 많이 쓰는 VM top 5", "esx08 CPU 사용률"):
            self.assertIn((at("21T10:00"), at("21T12:00")), H.ask(f"12월 21일 1시~3시 UTC {asked}", NOW)[2].windows, asked)

    def test_the_time_to_tell_the_times_of_a_sentence_is_in_proportion(self):
        for q in ("간밤 " * 8 + "알림", "간밤에 재부팅한 " + "esx08 " * 30 + "오늘 알림", ", ".join(f"{n}개월 전" for n in range(1, 13)) + " 알림 오늘", "어제 9시부터 " * 20 + "18시까지 알림",
                  "심야에 교체한 서버의 알림을 오늘 회의 전에 정리해서 보고해야 하니 " * 6):
            begun = time.process_time()
            phrases.one_time(q)
            self.assertLess(time.process_time() - begun, 0.1, q[:40])

    def test_hours_into_the_morning_beside_another_day(self):
        """"3일 전에 패치한 esx08 어제 18시부터 9시까지" ran to now, and "어젯밤에 재부팅한 …" was asked back: the morning was written in, and read as an hour gone by."""
        for hours, begin, end in (("18시부터 9시까지", "23T18:00", "24T09:00"), ("18시부터 다음 날 9시까지", "23T18:00", "24T09:00"), ("18시부터 오늘 9시까지", "23T18:00", "24T09:00"), ("22시부터 6시까지", "23T22:00", "24T06:00")):
            self.assertIn((at(begin), at(end)), H.ask(f"esx08 어제 {hours} CPU 사용률", NOW)[2].windows, hours)
        for before in ("3일 전에 패치한 ", "2주 전에 패치한 "):
            self.assertIn((at("23T18:00"), at("24T09:00")), H.ask(f"{before}esx08 어제 18시부터 9시까지 CPU 사용률", NOW)[2].windows, before)
        self.assertIn("부분을", H.ask("9시부터 18시까지 esx08 CPU 어제와 비교", NOW)[1])               # hours that are dropped are still said

    def test_a_length_said_after_a_start(self):
        """"1시간" was taken for one o'clock, and the hours up to 01:00 of the next day read."""
        for said, begin, end in (("어제 14시 30분부터 1시간 동안", "23T14:30", "23T15:30"), ("어제 14시부터 90분간", "23T14:00", "23T15:30"), ("오늘 13시부터 두 시간 동안", "24T13:00", "24T14:20"), ("어제 9시부터 2시간", "23T09:00", "23T11:00"),
                                 ("어제 9시 30분부터 2시간", "23T09:30", "23T11:30"), ("어제 9시부터 1시간 간격", "23T09:00", "24T14:20"), ("어제 14:30부터 30분간", "23T14:30", "23T15:00"), ("어제 9:45부터 30분 동안", "23T09:45", "23T10:15"),
                                 ("오늘 10:30부터 1시간 동안", "24T10:30", "24T11:30"), ("어제 14:30~15:30", "23T14:30", "23T15:30"), ("어제 9시부터 5분 평균", "23T09:00", "24T14:20"), ("어제 14:30부터", "23T14:30", "24T14:20"), ("그제 9:30부터 11시까지", "22T09:30", "22T11:00")):
            for rest in ("알림", "esx08 CPU 사용률 추이"):
                lab = H.ask(f"{said} {rest}", NOW)[2]
                self.assertIn((at(begin), at(end)), lab.alert_ranges + lab.windows, (said, rest))
        self.assertIn((at("23T09:00"), at("23T11:00")), H.ask("esx08 CPU 사용률 추이 어제 9시부터 2시간", NOW)[2].windows)
        # How the points are drawn, or not said which: up to now. "esx08 CPU 사용률 추이 어제 9시부터 5분 데이터로" was five minutes of the day.
        for unsure in ("5분 데이터로 보여줘", "10분 롤업으로", "5분 집계", "1시간 데이터로 보여줘", "1시간 롤업으로", "1시간 rollup", "1시간 이동 평균", "5분 이동 평균", "1시간 평균", "5분 주기로", "5분 단위로", "5분 간격으로"):
            self.assertEqual(set(H.ask(f"esx08 CPU 사용률 추이 어제 9시부터 {unsure}", NOW)[2].windows), {(at("23T09:00"), at("24T14:20"))}, unsure)
        for long, end in (("5분간 데이터로 보여줘", "23T09:05"), ("10분 동안 평균", "23T09:10"), ("1시간 30분 동안", "23T10:30")):
            self.assertIn((at("23T09:00"), at(end)), H.ask(f"esx08 CPU 사용률 추이 어제 9시부터 {long}", NOW)[2].windows, long)
        self.assertEqual(set(H.ask("esx08 CPU 사용률 추이 어제 14:30부터 1시간 데이터로", NOW)[2].windows), {(at("23T14:30"), at("24T14:20"))})       # "1시간" is no end of a range
        self.assertIn((at("23T14:30"), at("23T15:30")), H.ask("esx08 어제 14:30부터 1시간 패킷 드롭", NOW)[2].windows)
        self.assertIn((at("23T09:45"), at("23T10:15")), H.ask("어제 9:45부터 30분 알림", NOW)[2].alert_ranges)
        self.assertIn((at("23T09:00"), at("24T14:20")), H.ask("어제 9시 99분부터 지금까지 알림", NOW)[2].alert_ranges)            # no such minute

    def test_a_length_from_a_time_to_come(self):
        self.refused("오늘 18시부터 2시간 알림", "아직 오지 않은 때입니다")

    def test_a_clock_that_goes_on_while_a_sentence_is_read(self):
        """The end of "오늘" is now. Read twice, a millisecond apart, it was two periods, and "오늘 야간 …" was refused now and then (159, 2026-12-26);
        with the clock of these tests standing still, never here. The clock goes on at each of its readings in turn."""
        now = at("24T14:20") + 20_000

        def answer(question, after):
            read = []

            def clock():
                read.append(1)
                return (now + (len(read) > after)) / 1000
            with mock.patch("time.time", clock):
                out = asyncio.run(W.lab_service(H.Lab(now + 1)).query(request=question))
            return out.get("error"), str(out.get("reply") or out.get("suggested_reply"))[:200], len(read)
        for question in ("오늘 야간(22~06시) esx08 CPU 사용률 추이", "오늘 야간 esx08 CPU 사용률 추이", "지난 7일 비업무 시간 esx08 CPU 사용률 추이", "최근 24시간 야간 esx08 메모리 사용률", "이번 주 업무 시간 esx08 CPU 사용률 추이", "지난 7일 야간 알림"):
            still = answer(question, 10 ** 9)
            self.assertEqual(still[0], "no_match" if "알림" in question else None, question)
            for after in range(still[2]):
                self.assertEqual(answer(question, after)[:2], still[:2], (question, after))

    def test_every_one_of_a_kind_is_not_the_hours_before(self):
        """Read by the word right behind "전" alone, "전 GPU 서버" was refused as the hours before, as "전 GPU 알림" is."""
        for kind in ("GPU 서버", "사용자 VM", "주요 서버", "중요 VM", "K8s 노드", "메모리 부족 서버", "운영 클러스터들의", "호스트", "로그 서버", "장애 서버", "CPU 높은 VM", "H100 서버", "esx08 서버", "CPU 많이 쓰는 VM", "재부팅된 호스트", "TOR 스위치", "도메인 컨트롤러", "판교 센터 랙"):
            lab = H.ask(f"어제 9시~18시 전 {kind} 알림", NOW)[2]
            if kind != "K8s 노드":                                     # its own route reads the open ones
                self.assertIn((at("23T09:00"), at("23T18:00")), lab.alert_ranges, kind)
            self.assertFalse(timeofday.hours_turned_down(f"어제 9시~18시 전 {kind} 알림"), kind)
        for moved in ("이전한 VM", "이전된 VM", "이전할 서버", "이전 작업", "이전 실패", "이전 이벤트", "이전 결과", "이전용 VM"):
            self.assertIn((at("23T09:00"), at("23T18:00")), H.ask(f"어제 9시~18시 {moved} 알림", NOW)[2].alert_ranges, moved)
        for before in ("전 알림", "전 esx08 CPU 사용률", "이전 알림", "전 심각한 알림", "전 GPU 알림", "전", "전에 난 알림", "전까지 알림", "전 esx08 심각한 알림 보여줘", "이전 esx08 CPU 추이", "이전에 재부팅된 서버", "전 alerts"):
            self.assertTrue(timeofday.hours_turned_down(f"어제 9시~18시 {before}"), before)

    def test_a_zone_right_after_a_clock(self):
        for said in ("9시 EST에", "9시 PST로", "9시~10시 EST 호스트", "9시 EST"):
            self.refused(f"어제 {said} 알림", "시간대는 읽지 못했습니다")
        for said in ("CST 클러스터", "CST에서 난", "9시~18시 UTC 시간 오차"):
            self.assertEqual(timeofday.zone_unread(f"어제 {said} 알림", ""), "", said)

    def test_what_is_not_used_is_said(self):
        self.assertIn("요청한 기간('9시~12시, 13시~18시')은 이 답에 쓰지 않았습니다", H.ask("어제 9시~12시, 13시~18시 호스트 목록", NOW)[1])
        self.assertNotIn("요일이 둘이라", H.ask("월요일과 화요일 알림 비교", NOW)[1])
        self.assertIn((at("23T08:30"), at("23T17:30")), H.ask("어제 업무 시간(08:30~17:30) 알림", NOW)[2].alert_ranges)          # one day's: a window, no filter
        self.assertEqual(timeofday.hours_with_minutes("어제 업무 시간(08:30~17:30) esx08 CPU 사용률"), "")
        self.assertEqual((timeofday.length_from("부터 1시간 간격 CPU"), timeofday.length_from("부터 1시간 동안 CPU")), (0, 3_600_000))
        for unread in ("마다", " 단위", "별", " 이상 지속된", " 평균", " 전까지", " 전 알림", " 30분 간격", "에 한 번"):
            self.assertEqual(timeofday.length_from(f"부터 1시간{unread} CPU"), 0, unread)
        for long, minutes in (("1시간 30분 동안", 90), ("한 시간 반 동안", 90), ("90분", 90), ("2시간 발생한", 120), ("2시간 이내", 120), ("2시간 로그인 실패", 120), ("2시간 반복된", 120)):
            self.assertEqual(timeofday.length_from(f"부터 {long} 알림"), minutes * 60_000, long)
        for unread in ("5분 로그 데이터로", "5분간격으로", "1시간간격 CPU", "5분 데이터로", "5분 데이터 CPU", "30분 CPU", "5분짜리 데이터로 CPU", "1시간 요약 데이터로", "1시간 데이터로 알림 추이", "1시간 집계 CPU", "1시간 rollup esx08 CPU", "1시간 이동 평균 CPU", "1시간 CPU 사용률 데이터로"):
            self.assertEqual(timeofday.length_from(f"부터 {unread} 보여줘"), 0, unread)
        for long, minutes in (("30분 에러 로그", 30), ("30분 esx08 알림", 30), ("30분 발생한 알림", 30), ("5분짜리 창", 5), ("2시간 CPU 사용률 그래프로", 120), ("2시간 새로 뜬 알림", 120), ("2시간 알림 표로", 120)):
            self.assertEqual(timeofday.length_from(f"부터 {long} 보여줘"), minutes * 60_000, long)
        for next_ in ("디스크 추이", "네트워크 사용량", "전체 VM CPU", "VM CPU", "호스트 알림"):
            self.assertEqual(timeofday.length_from(f"부터 3시간 {next_}"), 3 * 3_600_000, next_)
        self.assertEqual(timeofday.hours_followed("esx08.rainbow.lab cpu usage trend of the last seven days excluding business hours")[0], "excluding business hours")

    def test_the_reason_a_refusal_gives_is_the_one(self):
        self.assertIn("정시로만 거릅니다. '08:30~17:30'", H.ask("지난주 업무 시간(08:30~17:30) esx08 CPU 사용률 추이", NOW)[1])
        self.assertIn("'24시~6시' 은(는) 시각의 범위로 읽지 못했습니다", H.ask("지난 7일 야간 24시~6시 esx08 CPU 추이", NOW)[1])               # on the hour as it is
        self.assertIn("오늘 업무 시간은 9시부터라 아직 견줄 값이 없습니다", H.ask("어제 업무 시간 대비 오늘 업무 시간 esx08 CPU 사용률", "2026-12-24T08:00")[1])
        self.assertTrue(H.ask("오늘 야간(23~5시) esx08 CPU 사용률 추이", NOW)[1].startswith("시간대 조건(time filter): 야간 23~05시(night)"))

    def test_a_line_of_the_last_day_there_is(self):
        self.assertIn("인증서", H.ask("9999-12-31T23:59:59Z 만료 인증서 알림 있어?", NOW)[1])                 # an OverflowError was the answer

    def test_the_hours_of_a_day_outside_business(self):
        """By the hour of the day the weekend is outside the business hours whole, at noon too."""
        said = H.ask("지난주 업무 외 시간 esx08 CPU 사용률 시간대별", NOW)[1]
        self.assertRegex(said, r"업무 시간 밖")
        # Noon, the highest of the day here: read on the two weekend days of the seven only.
        begin = W.at("2026-12-14T00:00")
        points = [(begin + (n + 1) * 3_600_000, 90.0 if n % 24 == 12 else 1.0) for n in range(7 * 24)]
        data = {"values": [{"stat-list": {"stat": [{"timestamps": [t for t, _ in points], "data": [x for _, x in points]}]}}]}
        svc = SimpleNamespace(_kst=lambda ms: "2026-12-14 00:00", _reply_with_table=lambda head, rows: rows)
        rows = timeofday.hour_profile(svc, data, timeofday.time_mask("지난주 업무 외 시간 esx08 CPU 사용률"), 3_600_000, "cpu|usage_average", "esx08", "", (begin, begin))["reply"]
        self.assertEqual((rows[0]["시각(Hour, KST)"], rows[0]["일수(days)"]), ("12~13시", 2))

    def test_the_first_weeks_of_a_year(self):
        """With the year written a bare "CPU" was not read."""
        for now, q, day in (("2027-01-05T10:00", "지지난주 월요일 esx08 CPU", "2026-12-21"), ("2027-01-02T10:00", "esx08 CPU 월요일 9시", "2026-12-28"), ("2027-01-01T10:00", "어제 9시부터 다음 날 18시까지 esx08 CPU 사용률", "2026-12-31")):
            self.assertIn(f"기간(period) {day}", H.ask(q, now)[1], q)

    def test_a_date_in_no_calendar(self):
        self.refused("2/29~3/1 알림", "달력에 없는 날짜")
        self.assertEqual(timeofday.no_such_date("2/29~3/1 알림", 2025), "")             # 2024 had one
        self.assertIn((W.at("2026-02-28T00:00"), W.at("2026-03-02T00:00")), H.ask("2/28~3/1 알림", NOW)[2].alert_ranges)

    def test_so_many_days_ago_in_words(self):
        for said, digits in (("엿새 전", "6일 전"), ("닷새 전", "5일 전"), ("삼일 전", "3일 전")):
            self.refused(f"{said} 알림", f"'{digits}' 부분을")                # as "6일 전 알림" is

    def test_what_is_outside_the_business_hours(self):
        for said in ("이후", "이전", "외", "끝나고"):
            self.refused(f"어제 업무 시간 {said} 알림", "시간대 조건(")

    def test_the_midnight_a_period_begins(self):
        for said in ("올해", "이번 달", "1월"):
            self.refused(f"{said} esx08 CPU 사용률 추이", f"'{said}' 부분을", now="2027-01-01T00:00")
        self.assertEqual(H.ask("어제 알림", "2027-01-01T00:00")[2].alert_ranges[0], (W.at("2026-12-31T00:00"), W.at("2027-01-01T00:00")))

    def test_late_night_has_no_hours_of_its_own(self):
        for q in ("심야 esx08 CPU 추이", "심야 esx08 CPU 사용률", "어제 심야 알림", "월요일 심야 esx08 CPU 추이", "심야 빼고 esx08 CPU 추이"):
            self.refused(q, "'심야' 이(가) 몇 시부터 몇 시까지인지 정해져 있지 않습니다")
        self.assertIn("진행 중(ACTIVE)", H.ask("심야 배치 실패 알림", NOW)[1])
        self.assertIn("매일 23~04시", H.ask("지난 7일 심야 23시부터 4시까지 esx08 CPU 추이", NOW)[1])

    def test_the_hours_of_one_side_are_not_set_against_a_whole_day(self):
        said = H.ask("어제 9~18시 esx08 CPU 사용률 대비 오늘", NOW)[1]                  # nine hours against fourteen
        self.assertIn("'9~18시' 부분을", said)
        self.assertNotIn("기간 비교(comparison)", said)

    def test_two_weekdays_are_no_one_period(self):
        for said in ("월요일 9시와 화요일 9시", "월요일과 화요일", "월요일 말고 화요일"):
            self.refused(f"{said} 알림", f"'{said}' 은(는) 한 기간이 아닙니다")
        self.assertIn((at("21T00:00"), at("23T00:00")), H.ask("월요일부터 화요일까지 알림", NOW)[2].alert_ranges)

    def test_weekdays_a_table_or_a_count_does_not_filter_by(self):
        for q in ("지난 7일 평일 esx08 네트워크 드롭 있어?", "평일 esx08 네트워크 드롭", "지난주와 이번 주 평일 esx08 CPU 비교"):
            self.refused(q, "시간대 조건(평일(weekdays))은")

    def test_a_forecast_is_not_asked_of_the_past(self):
        self.assertNotIn("아직 오지 않아", H.ask("다음 달에 메모리 모자라?", NOW)[1])
        self.refused("다음 주말 esx08 CPU 추이", "'다음 주말' 은(는) 아직 오지 않아")


class TestComparedPeriods(unittest.TestCase):
    def test_two_months_wherever_the_word_stands(self):
        """The first month was set against the one after it: November against December for "11월 … 10월과 비교"."""
        for q in ("11월 esx08 CPU 사용률 10월과 비교", "esx08 CPU 사용률 11월과 10월 비교", "esx08 CPU 사용률 10월 11월 비교", "esx08 CPU 사용률 10월 대비 11월"):
            said = H.ask(q, NOW)[1]
            self.assertIn("기간 비교(comparison)", said, q)
            self.assertLess(said.index("2026-10-01 00:00 ~ 2026-11-01 00:00"), said.index("2026-11-01 00:00 ~ 2026-12-01 00:00"), q)
            self.assertNotIn("2026-12-24", said, q)
        self.assertNotIn("기간 비교(comparison)", H.ask("esx08 CPU 사용률 11월과 11월 비교", NOW)[1])               # one month against itself

    def test_the_year_said_once(self):
        said = H.ask("esx08 CPU 사용률 2025년 10월과 11월 비교", NOW)[1]
        self.assertIn("2025-10-01 00:00 ~ 2025-11-01 00:00", said)
        self.assertIn("2025-11-01 00:00 ~ 2025-12-01 00:00", said)
        self.assertIn("2025-11-01 00:00 ~ 2025-12-01 00:00", H.ask("11월 esx08 CPU 사용률 작년 11월과 비교", NOW)[1])
        self.assertIn("2026-01-01 00:00 ~ 2026-02-01 00:00", H.ask("esx08 CPU 사용률 작년 12월과 1월 비교", NOW)[1])               # the January after it

    def test_the_year_said_once_whichever_month_comes_first(self):
        """"2025년 11월과 10월 비교" was November 2025 against October 2026: the year went only to a later month."""
        def read(q, now=at("24T14:20")):
            begin = lambda span: time.strftime("%Y-%m", time.gmtime(span[0] / 1000 + 9 * 3600))
            pair = trend.split_periods(q, lambda text: H.W.lab_service(H.W.WeekLab(now))._parse_time_range(text, now))
            return pair and (begin(pair[1]), begin(pair[3]))
        joined = ("{}과 {} 비교", "{}과 {}을 비교해줘", "{}, {} 비교", "{} 대비 {}", "{} vs {}", "{}보다 {}이 높아?", "{}에 비해 {}")
        for first, second, want in (
                ("2025년 10월", "11월", ("2025-10", "2025-11")), ("2025년 11월", "10월", ("2025-10", "2025-11")), ("작년 11월", "10월", ("2025-10", "2025-11")), ("작년 10월", "11월", ("2025-10", "2025-11")),
                ("재작년 11월", "10월", ("2024-10", "2024-11")), ("지난해 3월", "1월", ("2025-01", "2025-03")), ("2025년 1월", "12월", ("2025-01", "2025-12")), ("올해 11월", "10월", ("2026-10", "2026-11")),
                ("작년 12월", "1월", ("2025-12", "2026-01")), ("2025년 12월", "1월", ("2025-12", "2026-01")), ("2024년 12월", "1월", ("2024-12", "2025-01")), ("재작년 12월", "1월", ("2024-12", "2025-01")),
                ("올해 12월", "1월", ("2026-01", "2026-12")), ("2026년 12월", "1월", ("2026-01", "2026-12")),                    # the January of 2027 is still to come
                ("2025년 11월", "2024년 11월", ("2024-11", "2025-11")), ("작년 11월", "올해 10월", ("2025-11", "2026-10")), ("11월", "작년 10월", ("2025-10", "2026-11")),
                ("11월", "10월", ("2026-10", "2026-11")), ("10월", "11월", ("2026-10", "2026-11")), ("12월", "1월", ("2026-01", "2026-12"))):
            for form in joined:
                q = "esx08 CPU 사용률 " + form.format(first, second)
                self.assertEqual(read(q), want, q)
        # The same month twice is last year's and this year's, and a winter month asked about in March is the one just gone.
        march = at("24T14:20") - 284 * 86400 * 1000          # 2026-03-15
        for now, first, second, want in (
                (at("24T14:20"), "작년 11월", "11월", ("2025-11", "2026-11")), (at("24T14:20"), "2025년 12월", "12월", ("2025-12", "2026-12")), (at("24T14:20"), "재작년 11월", "11월", ("2024-11", "2026-11")), (at("24T14:20"), "작년 11월", "3월", ("2025-11", "2026-03")),
                (march, "작년 12월", "2월", ("2025-12", "2026-02")), (march, "2025년 12월", "2월", ("2025-12", "2026-02")), (march, "작년 11월", "1월", ("2025-11", "2026-01")),
                (march, "작년 11월", "10월", ("2025-10", "2025-11")), (march, "2024년 12월", "2월", ("2024-12", "2025-02")), (march, "작년 7월", "1월", ("2025-01", "2025-07"))):
            for form in joined:
                q = "esx08 CPU 사용률 " + form.format(first, second)
                self.assertEqual(read(q, now), want, (q, now))
        said = H.ask("esx08 CPU 사용률 2025년 11월과 10월 비교", NOW)[1]
        self.assertIn("기간 비교(comparison)", said)
        self.assertLess(said.index("2025-10-01 00:00 ~ 2025-11-01 00:00"), said.index("2025-11-01 00:00 ~ 2025-12-01 00:00"))
        for q in ("esx08 CPU 사용률 작년 11월 대비 10월", "2025년 11월 대비 10월 비교해줘"):                      # the table of everything reads the same two
            lab = H.ask(q, NOW)[2]
            self.assertTrue(lab.windows and all(time.strftime("%Y", time.gmtime(a / 1000 + 9 * 3600)) == "2025" for a, _ in lab.windows), (q, lab.windows))

    def test_the_table_of_everything(self):
        self.assertIn("10-01 ~ 10-31 대비 11-01 ~ 11-30", H.ask("10월과 11월 비교해줘", NOW)[1])
        # Three months, a part of one, a month beside another two: the table as it was, not two of them picked.
        for q in ("10월 11월 12월 비교해줘", "esx08 CPU 사용률 10월, 11월, 12월 비교", "3월에 들여온 esx08 CPU 사용률 11월 대비 12월", "esx08 CPU 사용률 11월 첫째 주와 12월 첫째 주 비교", "esx08 CPU 사용률 11월 말과 12월 초 비교"):
            self.assertIn("비교 결과입니다", H.ask(q, NOW)[1], q)

    def test_a_year_and_its_month_are_one_time(self):
        for q in ("작년 12월 대비 올해 12월 esx08 CPU 사용률", "esx08 작년 12월과 올해 12월 CPU 사용률 비교"):
            said = H.ask(q, NOW)[1]
            self.assertIn("기간 비교(comparison)", said, q)
            self.assertLess(said.index("2025-12-01 00:00 ~ 2026-01-01 00:00"), said.index("2026-12-01 00:00 ~ 2026-12-24 14:20"), q)

    def test_a_month_of_a_year_said_that_is_still_to_come(self):
        """Asked in March, "2026년 1월 대비 10월" set January 2026 against October 2025, the change the wrong way round."""
        march = "2026-03-15T14:20"
        for q in ("내년 1월 대비 올해 1월 esx08 CPU 비교", "올해 1월 대비 내년 1월 esx08 CPU 비교", "내년 1월과 2월 esx08 CPU 비교"):               # January against last December
            self.assertIn("'내년 1월' 은(는) 아직 오지 않아 기록이 없습니다", H.ask(q, NOW)[1], q)
        for q, month in (("esx08 CPU 사용률 2026년 1월 대비 10월", "2026년 10월"), ("esx08 CPU 사용률 올해 1월과 10월 비교", "올해 10월"), ("2026년 1월 대비 10월 비교해줘", "2026년 10월"), ("esx08 CPU 사용률 2026년 1월보다 10월이 높아?", "2026년 10월"),
                         ("esx08 CPU 사용률 올해 10월과 작년 10월 비교", "올해 10월"), ("esx08 CPU 사용률 2026년 4월 대비 3월", "2026년 4월")):
            self.assertIn(f"'{month}' 은(는) 아직 오지 않아 기록이 없습니다", H.ask(q, march)[1], q)
        self.assertIn("요청한 기간('2026년 10월')은 이 답에 쓰지 않았습니다", H.ask("2026년 1월 대비 10월 점검 예정 호스트 목록", march)[1])
        for q, now, first, then in (("esx08 CPU 사용률 1월 대비 10월", march, "2025-10", "2026-01"), ("esx08 CPU 사용률 작년 10월 대비 1월", march, "2025-10", "2026-01"), ("esx08 CPU 사용률 2026년 1월 대비 3월", march, "2026-01", "2026-03"),
                                    ("esx08 CPU 사용률 작년 12월과 2월 비교", march, "2025-12", "2026-02"), ("esx08 CPU 사용률 2025년 1월 대비 10월", march, "2025-01", "2025-10"),
                                    ("esx08 CPU 사용률 2026년 1월 대비 10월", NOW, "2026-01", "2026-10"), ("esx08 CPU 사용률 올해 12월과 1월 비교", NOW, "2026-01", "2026-12")):
            said = H.ask(q, now)[1]
            self.assertIn("기간 비교(comparison)", said, (q, now))
            self.assertLess(said.index(f"| {first}-01 00:00 ~"), said.index(f"| {then}-01 00:00 ~"), (q, now))

    def test_a_month_apart_from_the_year_said(self):
        for q in ("esx08 작년 11월 CPU 사용률 10월보다 높아?", "esx08 2025년 1월 CPU 사용률 12월보다 높아?"):
            self.assertNotIn("기간 비교(comparison)", H.ask(q, NOW)[1], q)                    # October of which year?
        for q, first, then in (("esx08 작년 11월 CPU 사용률 11월보다 높아?", "2025-11-01", "2026-11-01"), ("esx08 12월 CPU 사용률 11월보다 높아?", "2026-11-01", "2026-12-01"), ("esx08 CPU 사용률 작년 11월 대비 10월", "2025-10-01", "2025-11-01")):
            said = H.ask(q, NOW)[1]
            self.assertIn("기간 비교(comparison)", said, q)
            self.assertLess(said.index(f"| {first} 00:00 ~"), said.index(f"| {then} 00:00 ~"), q)

    def test_the_year_is_written_where_it_is_not_this_one(self):
        for q, now, first in (("작년 11월 대비 올해 11월 비교해줘", NOW, "2025-11-01 ~ 2025-11-30 대비 2026-11-01 ~ 2026-11-30 비교 결과입니다."), ("2025년 11월 대비 10월 비교해줘", NOW, "2025-10-01 ~ 2025-10-31 대비 2025-11-01 ~ 2025-11-30 비교"),
                              ("10월 대비 11월 비교해줘", NOW, "10-01 ~ 10-31 대비 11-01 ~ 11-30 비교"), ("어제 대비 오늘 비교해줘", "2027-01-01T14:20", "2026-12-31 ~ 2026-12-31 대비 2027-01-01 ~ 2027-01-01 비교"),
                              ("어제 대비 오늘 비교해줘", "2027-01-02T14:20", "01-01 ~ 01-01 대비 01-02 ~ 01-02 비교")):
            self.assertTrue(H.ask(q, now)[1].startswith(first), (q, H.ask(q, now)[1][:120]))

    def test_two_weekdays_are_a_day_each(self):
        """"월요일 대비 화요일" set Monday against Tuesday up to now (159, 12-27)."""
        for q in ("월요일 대비 화요일 esx08 CPU 비교", "esx08 월요일과 화요일 CPU 사용률 비교"):
            self.assertTrue(H.ask(q, NOW)[1].startswith("12-21 ~ 12-21 대비 12-22 ~ 12-22 비교"), q)
        self.assertTrue(H.ask("esx08 수요일 대비 목요일 CPU 사용률", NOW)[1].startswith("12-23 ~ 12-23 대비 12-24 ~ 12-24 비교"))      # Thursday is today, not last week's
        self.assertTrue(H.ask("월요일부터 화요일까지 esx08 CPU 비교", NOW)[1].startswith("12-21 ~ 12-21 대비 12-22 ~ 12-24 비교"))                   # one stretch: as it was

    def test_a_weekday_with_a_word_that_moves_it_is_not_that_one_day(self):
        whole = "12-21 ~ 12-21 대비 12-22 ~ 12-24 비교"
        for q in ("월요일 대비 화요일부터 비교해줘", "월요일 대비 화요일 이후 비교해줘", "월요일 대비 화요일 뒤 비교해줘", "월요일 이전 대비 화요일 비교해줘", "월요일까지와 화요일 비교해줘", "월요일 패치 전 대비 화요일 패치 후 비교해줘",
                  "월요일 대비 화요일 esx08 패치 후 CPU 비교", "월요일 대비 화요일 esx08 CPU 패치 작업 후 비교", "월요일 대비 화요일 esx08 패치하고 나서 CPU 비교", "월요일 대비 화요일 esx08 패치부터 CPU 비교", "월요일 대비 화요일 esx08 패치 다음 CPU 비교"):
            self.assertTrue(H.ask(q, NOW)[1].startswith(whole), (q, H.ask(q, NOW)[1][:80]))
        for q, pair in (("지난주 월요일 대비 화요일 비교해줘", "12-14 ~ 12-14 대비 12-15 ~ 12-15"), ("지난 주 월요일과 화요일 비교해줘", "12-14 ~ 12-14 대비 12-15 ~ 12-15"), ("지난주 월요일 대비 이번 주 화요일 비교해줘", "12-14 ~ 12-14 대비 12-22 ~ 12-22"),
                        ("다음 주 월요일 대비 화요일 비교해줘", "12-21 ~ 12-21 대비 12-22 ~ 12-24"), ("지난주 금요일 대비 월요일 비교해줘", "12-18 ~ 12-18 대비 12-19 ~ 12-24"), ("월요일 대비 화요일 전체 비교해줘", "12-21 ~ 12-21 대비 12-22 ~ 12-22")):
            self.assertTrue(H.ask(q, NOW)[1].startswith(pair), (q, H.ask(q, NOW)[1][:80]))

    def test_a_question_whether_it_is_more_says_that_nothing_was_compared(self):
        for q, then in (("esx08 오늘 CPU 사용률 어제보다 높아?", "어제"), ("esx08 오늘 알림 어제보다 더 많아?", "어제"), ("esx08 오늘 CPU 사용률 어제보다 어때?", "어제"), ("esx08 오늘 9시부터 2시간 CPU 사용률 어제 9시부터 2시간보다 높아?", "어제 9시부터 2시간")):
            said = H.ask(q, NOW)[1]
            self.assertTrue(said.endswith(f"\n\n'{then}'보다 어떤지는 견주지 않은 답입니다(not compared)."), (q, said[-200:]))
        for q in ("esx08 11월 대비 12월 CPU 사용률", "esx08 12월 CPU 사용률 11월보다 높아?", "esx08 오늘 알림 살펴보다가", "esx08 오늘 CPU 사용률 esx09보다 높아?", "esx08 어제보다 전 알림", "esx08 어제와 오늘 CPU 비교, 어제보다 높아?"):
            self.assertNotIn("not compared", H.ask(q, NOW)[1], q)

    def test_a_night_set_against_another_day_is_read_to_its_end(self):
        self.assertIn("2026-12-23 18:00 ~ 2026-12-24 09:00 KST", H.ask("esx08 어제 18시부터 9시까지 CPU 사용률 그제보다 높아?", NOW)[1])

    def test_points_that_are_all_filtered_out_are_not_no_points(self):
        """159 on a Sunday: "esx08 업무 시간(9~18시) CPU 사용률 어제" said "측정값 0개", with 288 points read and Saturday's all filtered out."""
        sunday = "2026-12-27T14:20"
        for q, now, day, total in (("esx08 업무 시간(9~18시) CPU 사용률 어제", sunday, "2026-12-26(토요일)", 288), ("esx08 주말 CPU 사용률 어제", NOW, "2026-12-23(수요일)", 288), ("주말에 패치한 esx08 어제 CPU 사용률", NOW, "2026-12-23(수요일)", 288),
                                   ("esx08 주말 CPU 사용률 이번 주", NOW, "2026-12-21(월요일) ~ 2026-12-24(목요일)", 86), ("esx08 업무 시간 CPU 사용률 오늘", "2026-12-24T08:20", "2026-12-24(목요일)", 100)):
            said = H.ask(q, now)[1]
            self.assertIn(f"0/{total}개 점", said, q)
            self.assertIn(f"기간 {day} 의 측정값 {total}개는 있지만 이 시간대 조건에 드는 점이 없습니다", said, q)
            self.assertNotIn("측정값 0개", said, q)
        self.assertIn("두 기간 모두 이 조건에 드는 점 0개(none within the filter)", H.ask("어제와 오늘 esx08 업무 시간 CPU 사용률 비교", sunday)[1])

        class Since(H.Lab):                             # kept from this moment on
            begun = 0

            def stats(self, *args):
                got = super().stats(*args)
                for st in got["stat-list"]["stat"]:
                    kept = [(t, x) for t, x in zip(st["timestamps"], st["data"]) if t > self.begun]
                    st["timestamps"], st["data"] = [t for t, _ in kept], [x for _, x in kept]
                return got

        def since(day, q, now):
            lab = Since(W.at(now))
            lab.begun = W.at(day)
            return H.ask(q, now, lab=lab)[1]
        for q in ("esx08 9월과 12월 업무 시간 CPU 사용률 비교", "esx08 9월과 12월 CPU 사용률 비교"):                      # September has no data at all: nothing was filtered out of it
            said = since("2026-11-20T00:00", q, NOW)
            self.assertIn("한쪽 기간의 측정값 0개(no data)", said, q)
            self.assertNotIn("이 조건에 드는 점", said, q)
        self.assertIn("두 기간 모두 측정값 0개(no data)", since("2026-12-27T01:00", "어제와 오늘 esx08 업무 시간 CPU 사용률 비교", sunday))                # yesterday has none, today's are filtered out
        self.assertIn("한쪽 기간의 이 조건에 드는 점 0개", since("2026-11-20T00:00", "esx08 그제와 어제 업무 시간 CPU 사용률 비교", sunday))

    def test_the_weekdays_of_two_weeks(self):
        said = H.ask("지난주 vs 이번 주 평일 esx08 CPU 사용률", NOW)[1]
        self.assertTrue(said.startswith("시간대 조건(time filter): 평일(weekdays)") and "기간 비교(comparison)" in said, said[:200])
        self.assertRegex(said, r"2026-12-14 00:00 ~ 2026-12-21 00:00 \|[^\n]*\| 120 \|")           # five days of 24 hours


class TestTheNight(unittest.TestCase):
    NIGHT = "2026-12-23 18:00 ~ 2026-12-24 09:00 KST"

    def test_the_night_is_no_longer_dropped(self):
        """"간밤 esx08 알림" was the alerts of now, with no word of the night."""
        for night in ("간밤", "지난밤", "지난 밤", "간밤에"):
            self.assertIn((at("23T18:00"), at("24T09:00")), H.ask(f"{night} esx08 알림", NOW)[2].alert_ranges, night)
            self.assertIn(self.NIGHT, H.ask(f"{night} esx08 CPU 사용률", NOW)[1], night)
        for said in ("간밤의", "간밤은", "간밤 동안", "간밤동안", "간밤엔", "지난밤에는"):
            self.assertIn((at("23T18:00"), at("24T09:00")), H.ask(f"{said} esx08 알림", NOW)[2].alert_ranges, said)
        for said in ("간밤 자정", "간밤 정오"):                       # a clock of its own, which is not the whole night
            self.assertNotIn((at("23T18:00"), at("24T09:00")), H.ask(f"{said} esx08 알림", NOW)[2].alert_ranges, said)
            self.assertEqual(timeofday.night_hour(f"간밤 2시 {said[3:]} esx08 알림"), ("", ""), said)
        self.assertIn("2026-12-23 18:00 ~ 2026-12-24 03:20 KST", H.ask("간밤 esx08 CPU 사용률", "2026-12-24T03:20")[1])            # not over yet
        self.assertIn((at("23T18:00"), at("24T03:20")), H.ask("지난밤 esx08 알림", "2026-12-24T03:20")[2].alert_ranges)

    def test_a_night_that_is_not_the_period_asked_for(self):
        night = (at("23T18:00"), at("24T09:00"))
        for q in ("간밤 죽은 esx08 알림", "간밤 장애 난 esx08 알림", "간밤에 손댄 esx08 알림", "간밤 말고 어제 esx08 알림", "어제 말고 간밤 esx08 알림", "간밤은 빼고 esx08 알림", "간밤 10시 esx08 알림", "간밤 2시~4시 esx08 알림", "간밤 esx08 2시 알림", "간밤부터 esx08 알림", "간밤 이후 esx08 알림",
                  "간밤에 재부팅한 esx08 알림", "간밤에 재부팅한 esx08 오늘 알림", "간밤 esx08 알림 지금은 괜찮아?", "간밤배치 esx08 알림", "주말 빼고 간밤에 재부팅한 esx08 지난 7일 알림", "밤사이 esx08 알림", "엊저녁 esx08 알림"):
            self.assertNotIn(night, H.ask(q, NOW)[2].alert_ranges, q)
        self.assertIn((at("23T00:00"), at("24T00:00")), H.ask("간밤 말고 어제 esx08 알림", NOW)[2].alert_ranges)
        self.assertIn("2026-12-17 14:20 ~ 2026-12-24 14:20 KST", H.ask("주말 빼고 간밤에 재부팅한 esx08 지난 7일 CPU 사용률", NOW)[1])                  # hours left out: read by the new words, and still two times


class TestAnHourOfTheNight(unittest.TestCase):
    """"간밤 2시 esx08 알림" was from two in the afternoon up to now, and "어젯밤 2시" the whole night."""

    def test_the_hour_either_side_of_it(self):
        for q, begin, end in (("간밤 2시", "24T01:00", "24T03:00"), ("어젯밤 2시에", "24T01:00", "24T03:00"), ("지난 밤 11시에", "23T22:00", "24T00:00"), ("간밤 12시", "23T23:00", "24T01:00"), ("간밤 5시쯤", "24T04:00", "24T06:00"),
                              ("간밤 6시", "23T17:00", "23T19:00"), ("간밤 새벽 6시", "24T05:00", "24T07:00"), ("어젯밤 2시 전후", "24T01:00", "24T03:00"), ("간밤 새벽 2시 30분", "24T01:30", "24T03:30"), ("간밤 23:30", "23T22:30", "24T00:30"), ("간밤 11시 반", "23T22:30", "24T00:30")):
            said, lab = H.ask(f"{q} esx08 알림", NOW)[1:]
            self.assertIn((at(begin), at(end)), lab.alert_ranges, (q, said[:120]))
            self.assertIn("그 시각 앞뒤 1시간으로 읽었습니다", said.split("\n")[0], q)
        self.assertIn("2026-12-24 01:00 ~ 2026-12-24 03:00 KST", H.ask("간밤 2시 esx08 CPU 사용률", NOW)[1])
        self.assertIn((at("24T01:00"), at("24T03:00")), H.ask("간밤 2시 esx08 장애 원인", NOW)[2].alert_ranges)
        out, said, lab = H.ask("간밤 2시 esx08 CPU 사용률", NOW, tool="ops_get_metric", name="esx08", metric="CPU 사용률")
        self.assertIn((at("24T01:00"), at("24T03:00")), lab.windows, said[:200])

    def test_of_the_night_that_was_answered_whole_the_hour_is_said_not_to_be_applied(self):
        """"어젯밤 2시 전" had the whole night's answer, which holds what is asked: it stays, and says so."""
        for q, words in (("어젯밤 2시까지", "2시까지"), ("어젯밤 2시 전", "2시 전"), ("어젯밤 2시 전에", "2시 전에"), ("어젯밤 11시 이전", "11시 이전"), ("어젯밤 2시와 4시", "2시와"), ("어젯밤 14시", "14시")):
            said, lab = H.ask(f"{q} esx08 알림", NOW)[1:]
            self.assertIn((at("23T18:00"), at("24T09:00")), lab.alert_ranges, q)
            self.assertIn(f"'{words}' 은(는) 적용하지 않고 어젯밤 전체로 읽었습니다", said.split("\n")[0], q)
        said = H.ask("어젯밤 2시 전 esx08 CPU 사용률", NOW, tool="ops_get_metric", name="esx08", metric="CPU 사용률")[1]
        self.assertIn("'2시 전' 은(는) 적용하지 않고", said)

    def test_from_that_hour_up_to_now(self):
        for q, begin in (("간밤 2시 이후", "24T02:00"), ("어젯밤 2시부터", "24T02:00"), ("지난밤 11시 30분부터", "23T23:30"), ("어젯밤 12시 이후에", "24T00:00"), ("간밤 2시 이후로", "24T02:00"), ("간밤 2시부터 오늘까지", "24T02:00"), ("어젯밤 6시부터 계속", "23T18:00")):
            said, lab = H.ask(f"{q} esx08 알림", NOW)[1:]
            self.assertIn((at(begin), at("24T14:20")), lab.alert_ranges, (q, said[:120]))
            self.assertNotIn("앞뒤 1시간", said, q)
        self.assertIn("아직 오지 않은 때입니다", H.ask("어젯밤 5시부터 esx08 알림", "2026-12-24T03:20")[1])

    def test_a_length_from_that_hour(self):
        for q, begin, end in (("간밤 2시부터 2시간", "24T02:00", "24T04:00"), ("어젯밤 11시부터 2시간 동안", "23T23:00", "24T01:00"), ("지난밤 11시 30분부터 3시간", "23T23:30", "24T02:30")):
            said, lab = H.ask(f"{q} esx08 알림", NOW)[1:]
            self.assertIn((at(begin), at(end)), lab.alert_ranges, (q, said[:120]))
            self.assertNotIn("앞뒤 1시간", said, q)

    def test_an_hour_that_is_still_to_come(self):
        for q in ("간밤 5시", "어젯밤 5시"):
            self.assertIn("아직 오지 않은 때입니다", H.ask(f"{q} esx08 알림", "2026-12-24T03:20")[1], q)
        self.assertIn((at("24T01:00"), at("24T03:00")), H.ask("간밤 2시 esx08 알림", "2026-12-24T03:20")[2].alert_ranges)

    def test_the_minutes_of_an_hour_still_to_come_are_kept(self):
        """"간밤 2시 30분", asked at 02:15, was read from two on (#1246, Codex)."""
        for now, said, clock in (("02:15", "간밤 2시 30분", "오늘 2시 30분"), ("02:15", "간밤 2시 반", "오늘 2시 30분"), ("02:15", "간밤 02:30", "오늘 2시 30분"), ("02:15", "어젯밤 2시 30분", "오늘 2시 30분"), ("02:15", "간밤 3시", "오늘 3시"),
                                 ("02:15", "간밤 2시 30분 이후", "오늘 2시 30분"), ("02:15", "간밤 2시 30분부터 1시간", "오늘 2시 30분"), ("00:10", "간밤 0시 30분", "오늘 0시 30분"), ("00:10", "간밤 12시 30분", "오늘 0시 30분")):
            for what in ("esx08 알림", "esx08 CPU 사용률"):
                answer, lab = H.ask(f"{said} {what}", f"2026-12-24T{now}")[1:]
                self.assertIn(f"'{clock}' 는 아직 오지 않은 때입니다", answer, (now, said))
                self.assertFalse(lab.alert_ranges + lab.windows, (now, said))
        for now, said, begin, end in (("02:15", "간밤 2시", "24T01:00", "24T02:15"), ("02:15", "간밤 2시 10분부터 1시간", "24T02:10", "24T02:15"), ("23:15", "간밤 11시 30분", "23T22:30", "24T00:30"), ("23:15", "간밤 11시 30분 이후", "23T23:30", "24T23:15"),
                                      ("00:10", "간밤 0시", "23T23:00", "24T00:10"), ("00:10", "간밤 11시 30분", "23T22:30", "24T00:10")):
            self.assertIn((at(begin), at(end)), H.ask(f"{said} esx08 알림", f"2026-12-24T{now}")[2].alert_ranges, (now, said))

    def test_what_is_not_read_is_asked_back(self):
        for q in ("간밤 2시까지", "간밤 2시 이전", "간밤 2시 전", "지난밤 2시 전에", "간밤 2시 뒤에", "간밤 2시부터 오늘 오전까지", "간밤 2시부터 아침까지", "간밤 2시 말고", "간밤 2시와 4시", "간밤 2시대", "간밤 14시", "간밤 오전 9시"):
            said, lab = H.ask(f"{q} esx08 알림", NOW)[1:]
            self.assertIn("같은 형식으로 하나씩 바꿔 다시", said, q)
            self.assertFalse(lab.alert_ranges, q)

    def test_which_sentences_have_an_hour_of_the_night(self):
        with mock.patch("time.time", lambda: W.at(NOW) / 1000):
            for q in ("간밤 2시부터 4시까지 알림", "간밤 10시~2시 알림", "간밤 2시에 재부팅한 esx08 오늘 알림", "어젯밤 2시 esx08 알림 지금은 괜찮아?", "간밤 2시 esx08 CPU 어제와 비교", "간밤 2시간 알림", "간밤 알림", "어제 2시 알림"):
                self.assertEqual(timeofday.night_hour(q), ("", ""), q)
            self.assertEqual(timeofday.night_hour("간밤 2시 30분간 알림")[1], "")                        # half an hour from two, and not the hour either side
            self.assertEqual(timeofday.night_hour("간밤 2시에 esx08 알림"), ("간밤 2시", "오늘 1시부터 오늘 3시까지  esx08 알림"))
            svc = W.lab_service(W.WeekLab(W.at(NOW)))
            for q in ("간밤 2시에 db-01 느려졌어", "간밤 2시 esx08 CPU 히트맵"):                              # they read their own clocks
                self.assertEqual(svc._night_hour_read(q, ""), ("", q))
        with mock.patch("time.time", lambda: W.at("2026-12-24T03:20") / 1000):
            self.assertEqual(timeofday.night_hour("어젯밤 5시 알림"), ("어젯밤 5시", "오늘 5시  알림"))

    def test_an_hour_is_read_only_beside_the_object_and_what_is_asked_of_it(self):
        """"어젯밤 2시 배포 이후 esx08 알림" was the hour either side, and its alerts were none (#1243, round 3). What may have happened has no end of words, so the sentence is read
        by the ones it may hold."""
        with mock.patch("time.time", lambda: W.at(NOW) / 1000):
            for what in ("배포", "점검", "재부팅", "정전", "백업", "패치", "장애", "작업", "이관", "업그레이드", "마이그레이션", "교체", "리부트", "재시작", "증설", "테스트", "회의", "배치", "스냅샷", "복구"):
                for q in ("{} 이후 esx08 알림", "{} 후 esx08 CPU 사용률", "{} 끝난 뒤 esx08 알림", "{} 전까지 esx08 알림", "{}하고 나서 esx08 알림", "{} esx08 알림", "esx08 {} 뒤 알림", "이후 {} esx08 알림", "부터 2시간 {} esx08 알림"):
                    for night in ("어젯밤 2시", "간밤 11시"):
                        self.assertEqual(timeofday.night_hour(f"{night} {q.format(what)}".replace("시 부터", "시부터"))[1], "", (night, what, q))
            for rest in ("esx08 알림", "esx08 장애 원인 알려줘", "esx08 연결 끊긴 원인", "esx08의 CPU 사용률 추이 보여줘", "esx08, esx09 심각한 알림 상위 5개", "ks-mgmt-cl01 클러스터 알림 몇 건이야?", "alerts of esx08", "esx08 CPU 10분 단위로", "전후 esx08 알림", "192.168.201.159 알림", "주요 이슈"):
                self.assertIn("부터 ", timeofday.night_hour(f"어젯밤 2시 {rest}")[1], rest)
        for q, words in (("어젯밤 2시 배포 이후 esx08 알림", "2시"), ("어젯밤 11시 패치하고 나서 esx08 알림", "11시"), ("어젯밤 2시 점검 전까지 esx08 알림", "2시"), ("어젯밤 2시 이후 배포한 esx08 알림", "2시 이후")):
            said, lab = H.ask(q, NOW)[1:]
            self.assertIn((at("23T18:00"), at("24T09:00")), lab.alert_ranges, q)
            self.assertIn(f"'{words}' 은(는) 적용하지 않고 어젯밤 전체로 읽었습니다", said.split("\n")[0], q)
        for q in ("간밤 2시 배포 이후 esx08 알림", "간밤 2시 정전 뒤 esx08 알림", "간밤 2시 배포 이후 esx08 장애 해결 방법", "간밤 2시 배포 이후 esx08 알림 원인"):
            self.assertIn("같은 형식으로 하나씩 바꿔 다시", H.ask(q, NOW)[1], q)
        for q in ("간밤 새벽 2시 배포 이후 esx08 알림", "간밤 오전 2시 패치 후 esx08 알림", "지난밤 새벽 2시 정전 뒤 esx08 알림"):          # which morning is said: read as it was
            self.assertIn((at("24T02:00"), at("24T14:20")), H.ask(q, NOW)[2].alert_ranges, q)
        self.assertIn("'새벽 2시' 은(는) 적용하지 않고 어젯밤 전체로", H.ask("어젯밤 새벽 2시 배포 이후 esx08 알림", NOW)[1])
        for night in ("어젯밤", "간밤"):                              # the zone is refused, as it was
            said, lab = H.ask(f"{night} 2시 UTC esx08 알림", NOW)[1:]
            self.assertIn("시간대는 읽지 못했습니다(time zone not read)", said)
            self.assertFalse(lab.alert_ranges)

    def test_what_was_read_before_is_read_as_it_was(self):
        for q, begin, end in (("간밤 2시부터 4시까지", "24T02:00", "24T04:00"), ("간밤 10시~2시", "23T22:00", "24T02:00"), ("간밤 10시간", "23T18:00", "24T09:00"), ("간밤 2시간", "23T18:00", "24T09:00"), ("간밤 2시에 재부팅한 esx08 오늘", "24T00:00", "24T14:20"), ("어제 9시~18시", "23T09:00", "23T18:00")):
            said, lab = H.ask(f"{q} esx08 알림", NOW)[1:]
            self.assertIn((at(begin), at(end)), lab.alert_ranges, (q, said[:120]))
            self.assertNotIn("앞뒤 1시간", said, q)
        self.assertIn("12-24 02:00 KST 전후 비교", H.ask("어젯밤 2시부터 db-01 느려졌어", NOW)[1])                  # the slowdown reads its own clock


class TestWhatWasSoWithAThing(unittest.TestCase):
    def test_a_cause_is_asked_of_that_very_time(self):
        """"월요일 장애 난 esx08 원인" lost its Monday with no word (#1243, round 1)."""
        for q, begin, end in (("월요일 장애 난 esx08 원인 알려줘", "21T00:00", "22T00:00"), ("12월 21일 장애 난 esx08 원인 알려줘", "21T00:00", "22T00:00"), ("어제 장애 난 esx08 원인 분석해줘", "23T00:00", "24T00:00"), ("월요일에 장애 난 esx08 원인", "21T00:00", "22T00:00")):
            self.assertIn((at(begin), at(end)), H.ask(q, NOW)[2].alert_ranges, q)

    def test_alerts_of_it_are_those_of_now(self):
        for q in ("닷새 전 느렸던 esx08 알림", "심야 장애 난 esx08 알림", "닷새 전에 손댄 esx08 알림"):
            self.assertIn("지금 진행 중(ACTIVE now)", H.ask(q, NOW)[1], q)
        self.assertIn((at("23T09:00"), at("23T11:00")), H.ask("어제 9시부터 2시간 장애 난 esx08 알림", NOW)[2].alert_ranges)


    def test_a_cause_said_in_other_words(self):
        for q in ("닷새 전 느렸던 esx08 알림 때문에 확인해줘", "닷새 전 느렸던 esx08 알림 해결 방법", "닷새 전 느렸던 esx08 알림 조치 방법"):
            self.assertFalse(phrases.so_with_a_thing(q), q)
        for thing in ("끊긴", "멈춘", "꺼진", "죽은", "고친"):
            self.assertTrue(phrases.so_with_a_thing(f"닷새 전 {thing} esx08 알림"), thing)


class TwoHosts(H.Lab):
    """Alerts of both hosts in every hour, so that an answer of all of them is not that of one."""
    async def send(self, prepared):
        if prepared.method != "GET" and "/alerts" in str(prepared.url):
            body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
            r = body.get("startTimeRange") or {"startTime": self.now - 7 * W.DAY, "endTime": self.now}
            self.alert_ranges.append((r["startTime"], r["endTime"]))
            hours = range(r["startTime"] // W.HOUR + 1, r["endTime"] // W.HOUR + 1)
            return 200, {"alerts": [{"alertId": f"{rid}-{h}", "alertDefinitionName": f"alert of {rid}", "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": rid, "startTimeUTC": h * W.HOUR}
                                    for h in hours for rid in ("h8", "h9", "h9")]}, {}
        ids = (prepared.query or {}).get("resourceId")
        if prepared.method == "GET" and ids and "/stats" not in str(prepared.url):            # the names of those the alerts are of
            return 200, {"resourceList": [{"identifier": i, "resourceKey": {"name": self.OBJ[i][0], "resourceKindKey": self.OBJ[i][1], "adapterKindKey": "VMWARE"}} for i in ([ids] if isinstance(ids, str) else ids)]}, {}
        return await super().send(prepared)


class TestWhoseAnswerItIs(unittest.TestCase):
    """"간밤 esx08 알림 원인" was the alerts of all of the infrastructure: the branch that adds how to fix them read the `name` argument alone (#1243, round 2)."""
    TIMES = (("간밤", "23T18:00", "24T09:00"), ("지난밤", "23T18:00", "24T09:00"), ("어젯밤", "23T18:00", "24T09:00"), ("어제", "23T00:00", "24T00:00"),
             ("월요일", "21T00:00", "22T00:00"), ("어제부터 오늘까지", "23T00:00", "24T14:20"), ("간밤 2시", "24T01:00", "24T03:00"))
    ALERTS = ("알림", "알림 원인", "심각한 알림 원인", "알림 왜 떴어?", "알림 해결 방법", "장애 해결 방법", "알림 조치 방법", "알림이랑 해결방법", "알림 상위 5개")

    def ask(self, q, **more):
        return H.ask(q, NOW, lab=TwoHosts(W.at(NOW)), **more)

    def test_alerts_are_of_the_object_said_and_of_the_time_said(self):
        for word, begin, end in self.TIMES:
            for what in self.ALERTS:
                q = f"{word} esx08 {what}"
                _out, said, lab = self.ask(q)
                self.assertIn((at(begin), at(end)), lab.alert_ranges, q)
                self.assertIn("alert of h8", said, q)
                self.assertNotIn("alert of h9", said, q)
                self.assertIn("esx08", said.split("\n")[0], q)
                named = self.ask(f"{word} {what}", name="esx08")[1]
                self.assertEqual(said.split("\n")[0], named.split("\n")[0], q)                 # as with the `name` argument
                self.assertEqual([x for x in said.split("\n") if x.startswith("| alert")], [x for x in named.split("\n") if x.startswith("| alert")], q)

    def test_a_metric_and_the_cause_of_trouble(self):
        for word in ("간밤", "지난밤", "어젯밤"):
            _out, said, lab = self.ask(f"{word} esx08 CPU 사용률")
            self.assertTrue(said.startswith("esx08.rainbow.lab CPU 사용률, 기간(period) 2026-12-23 18:00 ~ 2026-12-24 09:00 KST"), said[:120])
            _out, said, lab = self.ask(f"{word} esx08 원인 분석")
            self.assertEqual(said, self.ask("어젯밤 esx08 원인 분석")[1], word)
            self.assertNotIn("alert of h9", said, word)

    def test_how_to_fix_them_is_still_said(self):
        self.assertIn("해결 방법:", self.ask("간밤 esx08 알림 원인")[1].split("\n")[0])
        self.assertIn("| KB |", self.ask("간밤 esx08 알림 원인")[1])

    def test_two_objects_and_none(self):
        both = self.ask("간밤 esx08 esx09 알림 원인")[1]
        self.assertTrue("alert of h8" in both and "alert of h9" in both and "esx09" in both.split("\n")[0], both[:200])
        for q in ("간밤 알림 원인", "어제부터 오늘까지 발생한 알림이랑 해결방법", "2026-12-23 알림 원인", "12월 23일 알림 해결 방법"):
            said = self.ask(q)[1]
            self.assertTrue("alert of h8" in said and "alert of h9" in said, q)
            self.assertNotIn("객체 0개", said, q)
        self.assertNotIn("alert of h", self.ask("간밤 ks-mgmt-cl01 알림 원인")[1])                  # the cluster has none of its own

    def test_an_object_that_is_left_out_is_not_the_one_answered(self):
        """"어제 esx08 말고 알림 원인" gave the alerts of esx08 alone (#1243, round 3)."""
        for day in ("어제 ", "간밤 ", ""):
            for without in ("esx08 말고", "esx08 빼고", "esx08은 제외하고", "esx08 제외한", "esx08을 뺀", "esx08 외", "esx08 이외의"):
                for what in ("알림", "알림 원인") if day else ("알림",):
                    q = f"{day}{without} {what}"
                    said = self.ask(q)[1]
                    self.assertTrue(said.startswith("'esx08' 을(를) 빼는 조건은 적용하지 않았습니다(exclusion not applied)"), (q, said[:120]))
                    self.assertTrue("alert of h8" in said and "alert of h9" in said, q)
        said = self.ask("어제 esx09 말고 esx08 알림 원인")[1]           # all of them, as it was
        self.assertTrue(said.startswith("'esx09' 을(를) 빼는") and "alert of h9" in said, said[:120])
        for q in ("esx08 외장 디스크 알림", "어제 esx08 알림 말고 원인 알려줘", "어제 esx09 말고 esx08 알림", "esx08 외 2대 알림", "esx08 외 3대 호스트 알림 보여줘", "esx08 외 두 대 알림", "esx08 제외 없이 알림", "어제 esx08 제외 없이 알림 원인", "esx08 제외하지 말고 알림"):
            self.assertNotIn("exclusion not applied", self.ask(q)[1], q)

    def test_an_object_with_others_beside_it_is_not_answered_alone(self):
        for q in ("어제 esx08 외 2대 알림 원인", "어제 esx08 외 두 대 장애 해결 방법", "어제 esx08 제외 없이 알림 원인", "어제 esx08을 제외하지 말고 알림 원인"):
            said = self.ask(q)[1]
            self.assertTrue("alert of h8" in said and "alert of h9" in said, (q, said[:160]))
            self.assertNotIn("exclusion not applied", said, q)

    def test_the_name_argument_goes_before_the_name_in_the_sentence(self):
        said = self.ask("어제 esx08 알림 원인", name="esx09")[1]
        self.assertTrue("alert of h9" in said and "alert of h8" not in said, said[:200])

    def test_a_name_that_is_no_object_is_said_to_be_none(self):
        for q in ("간밤 esx99 알림 원인", "어제 esx99 장애 해결 방법"):
            said = self.ask(q)[1]
            self.assertIn("'esx99' 이름의 객체 0개", said.split("\n")[0], q)
            self.assertIn("전체 알림(all objects)", said.split("\n")[0], q)
            self.assertIn("| KB |", said, q)

    def test_a_lookup_that_failed_is_not_the_answer_of_that_object(self):
        class Down(TwoHosts):
            looked_up = 0

            async def send(self, prepared):
                if prepared.method == "GET" and "/resources" in str(prepared.url):
                    self.looked_up += 1
                    return 503, {"message": "down"}, {}
                return await super().send(prepared)
        said = H.ask("간밤 esx08 알림 원인", NOW, lab=Down(W.at(NOW)))[1]
        self.assertIn("확인 실패", said.split("\n")[0])
        self.assertIn("| KB |", said)
        lab = Down(W.at(NOW))
        said = H.ask("간밤 vSAN Cluster(ks-mgmt-cl01) 알림 원인", NOW, lab=lab)[1].split("\n")[0]
        self.assertIn("'vSAN Cluster(ks-mgmt-cl01)' 이름 확인 실패", said)
        self.assertEqual(lab.looked_up, 2)                          # what failed once is not asked for again


class TestOutsideTheBusinessHours(unittest.TestCase):
    INSIDE = "업무 시간 09~18시"

    def test_with_the_hours_in_brackets(self):
        """"어제 업무시간 외(18시~9시)" gave the very business hours."""
        for outside in ("업무시간 외(18시~9시)", "업무시간 외 (18시~9시)", "업무시간 이외(18시~9시)", "업무 시간 이외 (18시~9시)", "근무시간 외(18시~9시)"):
            self.assertIn("2026-12-23 18:00 ~ 2026-12-24 09:00 KST", H.ask(f"어제 {outside} esx08 CPU 사용률", NOW)[1], outside)
            self.assertIn((at("23T18:00"), at("24T09:00")), H.ask(f"어제 {outside} esx08 알림", NOW)[2].alert_ranges, outside)
        self.assertTrue(H.ask("지난 7일 업무시간 외(18시~9시) esx08 CPU 사용률", NOW)[1].startswith("시간대 조건(time filter): 매일 18~09시"))
        for q in ("esx08 CPU 사용률 어제 (업무시간 외)", "esx08 CPU 사용률 지난 7일(업무시간 외)", "어제 업무시간 외 시간 esx08 CPU 사용률", "어제 업무시간 외시간 esx08 CPU 사용률"):
            self.assertTrue(H.ask(q, NOW)[1].startswith("시간대 조건(time filter): 업무 시간 밖"), q)

    def test_the_hours_said_in_the_brackets_are_the_ones_used(self):
        """"(야간 22시~6시)" was not read, and 18-09 and the weekends were answered with no word of it."""
        for q in ("지난 7일 업무시간 외(야간 22시~6시)", "지난 7일 업무 시간 외 (심야 시간대 22시~6시)", "지난 7일 업무시간 외 야간 22시~6시"):
            self.assertTrue(H.ask(f"{q} esx08 CPU 사용률", NOW)[1].startswith("시간대 조건(time filter): 매일 22~06시"), q)
        self.assertIn((at("23T22:00"), at("24T06:00")), H.ask("어제 업무시간 외(야간 22시~6시) esx08 알림", NOW)[2].alert_ranges)
        self.assertTrue(H.ask("지난 7일 업무시간 외(야간) esx08 CPU 사용률", NOW)[1].startswith("시간대 조건(time filter): 업무 시간 밖"))

    def test_a_part_of_the_day_stays_with_its_clock(self):
        """"업무시간 외 밤 10시~12시" was ten to twelve in the morning: "밤" was taken for a name of the hours (#1243, round 3)."""
        for said, begin, end in (("업무시간 외 밤 10시~12시", "23T22:00", "24T00:00"), ("비업무시간(밤 10시~6시)", "23T22:00", "24T06:00"), ("업무 외 시간(밤 8시~11시)", "23T20:00", "23T23:00"), ("업무시간 외(새벽 1시~5시)", "23T01:00", "23T05:00"),
                                 ("업무시간 외(저녁 7시~10시)", "23T19:00", "23T22:00"), ("업무시간 외(오전 6시~8시)", "23T06:00", "23T08:00"), ("업무시간 외(오후 7시~9시)", "23T19:00", "23T21:00"), ("업무시간 외(야간 22시~6시)", "23T22:00", "24T06:00"),
                                 ("업무시간 외(심야 23시~4시)", "23T23:00", "24T04:00"), ("비업무시간(야간 18시~9시)", "23T18:00", "24T09:00"), ("업무시간 외 야간 19시~8시", "23T19:00", "24T08:00"), ("업무시간 외(18시~9시)", "23T18:00", "24T09:00")):
            self.assertIn((at(begin), at(end)), H.ask(f"어제 {said} esx08 알림", NOW)[2].alert_ranges, said)
            hours = f"매일 {begin[3:5]}~{end[3:5]}시"
            self.assertTrue(H.ask(f"지난 7일 {said} esx08 CPU 사용률", NOW)[1].startswith(f"시간대 조건(time filter): {hours}"), said)

    def test_a_night_whose_clock_may_be_of_the_morning_is_asked_back(self):
        for q in ("지난 7일 업무시간 외(야간 10시~6시)", "지난주 비업무시간 야간 10시~6시", "지난 7일 업무시간 외(심야 11시~4시)", "어제 업무시간 외(심야 11시~4시)"):
            said, lab = H.ask(f"{q} esx08 CPU 사용률", NOW)[1:]
            self.assertIn("다시 물어봐 주세요", said, q)
            self.assertFalse(lab.windows, q)

    def test_what_is_not_read_is_not_answered_with_the_business_hours(self):
        for q in ("어제 업무시간 외 시간(18시~9시) esx08 CPU 사용률", "어제 업무 시간이 아닌 시간(18시~9시) esx08 CPU 사용률", "어제 업무 시간 빼고 esx08 오늘 CPU 사용률"):
            said, lab = H.ask(q, NOW)[1:]
            self.assertFalse(lab.windows, (q, said))
        self.assertIn("2026-12-23 09:00 ~ 2026-12-23 18:00 KST", H.ask("어제 업무시간(9시~18시) esx08 CPU 사용률", NOW)[1])


class TestHoursAndDaysOfAMetric(unittest.TestCase):
    def test_the_small_hours_and_the_night_of_a_metric(self):
        for said in ("새벽", "야간", "지난 7일 새벽"):
            self.assertTrue(H.ask(f"{said} esx08 CPU 사용률", NOW)[1].startswith("시간대 조건(time filter)"), said)
        # The hours that "야간" stands for, said beside it, change nothing: refused on 2026-12-25 where "오늘 야간" was answered.
        want = H.ask("오늘 야간 esx08 CPU 추이", NOW)[1]
        self.assertTrue(want.startswith("시간대 조건(time filter): 야간 22~06시(night) KST"), want[:120])
        for said in ("오늘 야간(22~06시)", "오늘 야간(22시~06시)", "오늘 야간 22시부터 6시까지"):
            self.assertEqual(H.ask(f"{said} esx08 CPU 추이", NOW)[1], want, said)

    def test_two_days_business_hours_compared(self):
        for q in ("어제 업무시간 대비 오늘 업무시간 esx08 CPU", "esx08 CPU 사용률 어제 업무 시간과 오늘 업무 시간 비교", "어제 업무 시간과 오늘 업무 시간 esx08 CPU 사용률 비교해줘"):
            said = H.ask(q, NOW)[1]
            self.assertIn("평균 13.00% → 11.00%", said, q)            # 09-18 of yesterday, 09-14 of today: a value is its hour
            self.assertIn("업무 시간은 09~18시로 읽었습니다", said, q)
        for tool in ("ops_query", "ops_get_metric"):                 # the object in the `name` argument
            said = H.ask("어제 업무시간 대비 오늘 업무시간 CPU 사용률", NOW, tool, name="esx08")[1]
            self.assertIn("평균 13.00% → 11.00%", said, tool)
        self.assertIn("'어제 업무 시간 대비 오늘 업무 시간 esx08 CPU 사용률'", H.ask("어제 업무시간 대비 오늘 업무시간", NOW)[1])

    def test_the_business_hours_of_two_weeks(self):
        said = H.ask("지난주 vs 이번 주 업무 시간 esx08 CPU 사용률", NOW)[1]
        self.assertTrue(said.startswith("시간대 조건(time filter): 평일(weekdays) 업무 시간") and "기간 비교(comparison)" in said, said[:200])
        _out, said, lab = H.ask("esx08 CPU 지난주와 이번 주 업무 시간 비교", NOW)               # the table of everything filters by no hour
        self.assertIn("시간대 조건(", said)
        self.assertEqual(lab.windows, [])

    def test_outside_the_business_hours(self):
        for q in ("지난주 업무 외 시간 esx08 CPU 추이", "지난주 업무 시간 외 esx08 CPU 추이", "지난주 근무 외 시간에 esx08 CPU 사용률", "지난주 비업무 시간 esx08 CPU 추이"):
            said = H.ask(q, NOW)[1]
            self.assertIn("업무 시간 밖 = 평일 18~09시와 주말(outside business hours) KST, 123/168개", said, q)      # 168 less five days of nine hours
        self.assertIn("시간대 조건(업무 시간 밖", H.ask("업무 외 시간 알림", NOW)[1])
        self.assertIn("요청한 기간('업무 외 시간')은 이 답에 쓰지 않았습니다", H.ask("업무 외 시간 호스트 목록", NOW)[1])

    def test_a_length_with_no_word_before_it(self):
        for said in ("2주 9~18시", "2주 업무 시간"):
            self.assertEqual(set(H.ask(f"{said} esx08 CPU 추이", NOW)[2].windows), {(at("10T14:20"), at("24T14:20"))}, said)
        self.assertEqual(set(H.ask("2주 전 9시부터 18시까지 esx08 CPU 추이", NOW)[2].windows), {(at("10T09:00"), at("10T18:00"))})

    def test_the_weekend_that_is_said(self):
        for said in ("이번 주말", "지난 주말"):                    # the one the alerts read, not the weekend of the last seven days
            for now in (NOW, "2026-12-21T09:00"):
                self.assertEqual(set(H.ask(f"{said} esx08 CPU 추이", now)[2].windows), {(at("19T00:00"), at("21T00:00"))}, (said, now))

    def test_days_that_are_to_be_kept_in(self):
        for said in ("주말 제외하지 마세요", "주말 빼지 말고", "주말은 제외하지 않고"):
            answer = H.ask(f"지난 7일 {said} esx08 CPU 추이", NOW)[1]
            self.assertNotIn("시간대 조건", answer, said)
            self.assertIn("2026-12-17 14:20 ~ 2026-12-24 14:20", answer, said)
        self.assertIn("주말 빼고 = 평일", H.ask("지난 14일 esx08 CPU 추이 주말 빼고 평일은 제외하지 마", NOW)[1])

    def test_the_time_of_a_meeting(self):
        self.assertIn("진행 중(ACTIVE)", H.ask("월요일 9시 회의인데 알림 있어?", NOW)[1])
        self.assertIn((at("21T09:00"), at("21T10:00")), H.ask("월요일 9시 장애였는데 알림 보여줘", NOW)[2].alert_ranges)


if __name__ == "__main__":
    unittest.main()
