"""The methods of ToolService that read a period or answer by one, as they were on main f4ad7f77 before this change: the words of time learnt lately (last night by "간밤", weekdays, "다음 날 9시까지", a length after a start, time
zones, hours by name ...) are unknown here.

A sentence that says more than one time is read by these (ToolService.query, phrases.one_time): which of the times is the one asked of is not for a list of words to say,
and what was right before stays right. Taken over word for word and not to be mended here; tests/test_two_times_1227 holds the answers to a table made on main.
(한국어: 때를 둘 이상 말한 문장은 이 PR 전의 읽기 그대로 읽는다. main 의 코드를 글자 그대로 옮긴 것이라 여기서 고치지 않는다.)
"""
from __future__ import annotations

from .tools import (Any, Dict, HOURS_USE, Optional, PERIOD_USE, ToolService, Tuple, capacity, heatmap, overall, re, scope, slowdown, time, timeofday,
                    trend)


class Before:
    def _asks_one_series(self, text: str) -> bool:
        """한 대상의 시계열을 묻는 말인지. "전체 기간"·"모든 기간" 은 기간이라 "전체·모든"(여러 객체)으로 세지 않는다 -- "esx08 CPU
        전체 기간 추이" 가 이 낱말에 막혀 검색 폴백의 no_match 였다(159 12-23).
        Whether one object's series is asked. "전체 기간" is a period, not the "전체/모든" that means many objects: that word
        sent "esx08 CPU 전체 기간 추이" to the search fallback's no_match (159, 12-23)."""
        named = timeofday.named(text)                      # _named_hours_metric
        return (bool(trend.whole_period(text) or self._SERIES_ASK.search(text) or self._asks_english_period(text) or not named and self._says_a_period(text))
                and not self._NOT_ONE_SERIES.search(trend.without_whole_period(text) if named else self._OF_A_METRIC.sub(r"\1", trend.without_whole_period(text))))

    _ONE_HOURS = re.compile(r"(?:(?:업무|근무)\s*시간|야간)\s*(?:에|의)?(?![가-힣])")

    _METRIC_ONLY = re.compile(
        r"(?:지난|최근|이번|저번|\d+\s*(?:일|주일?|개월|달|시간)|일주일|한\s*달|주|달|동안|간|"
        r"cpu|메모리|memory|디스크|disk|네트워크|network|사용률|사용량|점유율|usage|추이|추세|trend|그래프|차트|평균|최대|최소|값|"
        r"보여\s*(?:줘|주세요)|알려\s*(?:줘|주세요)|그려\s*(?:줘|주세요)|얼마(?:야|였어)?|의|을|를|은|는|이|가|[\s?.!,])+", re.I)

    def _only_a_metric(self, rest: str, request: str) -> bool:
        """Is the sentence, without its hours, one object's metric and nothing more -- the route that filters by those hours itself?"""
        name = self._sentence_object(request)
        return bool(name) and bool(self._METRIC_ONLY.fullmatch(re.sub(re.escape(name), " ", rest, count=1, flags=re.I)))

    def _named_hours_metric(self, request: str) -> bool:
        """"업무 시간"·"야간"·"주말" 처럼 이름으로 시간대를 말한 지표 질문인가. 이 문장들은 전부터 읽던 대로 답하고 거절한다: 낱말 뒤에 붙는 말을 허용 목록으로 가렸더니
        "지난 7일 야간 얼마야?"·"업무 시간 기준 …" 을 거절했고, 가리지 않으면 "야간 빼고" 가 야간의 값이었다(QA d67e0990).
        Whether a metric is asked with its hours or days said by name. These are answered and refused as they were before 12-25: told apart by an
        allow-list of what follows the word, "지난 7일 야간 얼마야?" was refused; not told apart, "야간 빼고" got the night's own values."""
        return timeofday.named(request) and self._detect_stat_key(request) is not None and self._detect_alert_query(request) is None

    def _unread_at_the_door(self, request: str, masked_ok: bool, name: str) -> Optional[Dict[str, Any]]:
        """ops_query 의 문 앞: 이 질문의 답이 기간을 쓸지 아직 모른다. "N일 전부터" 와 아직 오지 않은 시각의 거절은 답이 난 뒤로 미룬다(PERIOD_USE).
        At ops_query's door it is not known yet whether the answer will use a period: the refusals of "N days ago" and of an hour
        still to come wait for the answer (PERIOD_USE)."""
        use = PERIOD_USE.get()
        if use is None:
            return self._unread_time(request, masked_ok=masked_ok, name=name)
        to_come = self._hour_to_come(request, name)
        if to_come is not None:
            use.update(refusal=to_come, not_come=True, start=self._not_come(request)[0])
            return None
        now = int(time.time() * 1000)
        # 느려짐은 말한 시점부터 읽는다: 미루면 "월요일부터 금요일까지 db-01 2시간 전부터 느려졌어" 가 앞의 말을 버리고 답한다. /
        # A slowdown is read from its onset: put off, that sentence was answered with the weekdays dropped in silence.
        end_unread = None if slowdown.asks(request, name) else self._end_unread(request, name)
        if end_unread is not None:
            # 이 말을 기간으로 조회하려는 길은 아직 오지 않은 시각처럼 막는다(NotCome): 창을 시작 > 끝으로 준다. "월요일부터 금요일까지 점검 대상
            # 호스트 목록" 은 조회하지 않으므로 목록이다. / A route that would query over it is stopped as one over an hour to come is.
            use.update(refusal=end_unread, not_come=True, start=now + 3_600_000, unread=(now + 3_600_000, now),
                       metric=self._detect_stat_key(request) is not None)
        named = self._named_hours_metric(request)
        hours = None if named else self._hours_refusal(request, name)
        if hours is not None and self._detect_alert_query(request) is None:
            use["hours"], masked_ok = hours, True       # 답이 난 뒤에 본다(_hours_dropped) / judged by the answer
        mask = None if named or hours is not None or masked_ok else self._time_mask(request)
        if mask is not None and mask[1] is None and self._parse_time_range(request) is None and self._sentence_object(request):
            # "평일 esx08 CPU 사용률" 은 요일만 말한 같은 물음이다. / Only the days are said: the same question, judged by the answer too.
            use["hours"], masked_ok = self._time_of_day_refusal(mask, request, name), True
        refused = self._unread_time(request, masked_ok=masked_ok, name=name)
        ago = timeofday.ago(request, now)
        # "3일 전부터 오늘까지 점검한 호스트 목록" 은 끝을 말한 기간이라 main 처럼 목록이다. 수로 말한 것만 되묻는다("이틀 전부터" 는 main 이 목록). /
        # Its end is said: a list stays the list it was. Only a count in digits is asked back ("이틀 전부터 …" is a list on main).
        if (refused is None and ago and not ago.closed and ago.count[0].isdigit() and self._parse_time_range(request, now) == ago.span
                and not slowdown.asks(request, name)             # it queries a baseline before the onset
                and not heatmap.asks(request, name)):            # judged by _unread_time; its month is four weeks, not these days
            use.update(refusal=self._cannot_answer(
                f"time phrase {ago.count!r} is not applied by this answer; refusing an answer over no period.",
                f"'{ago.count}' 부분을 지난 7일, 지난주, 지난달, 9월 21일, "
                f"어제 오후 6시부터 오늘 오전 8시까지 같은 형식으로 바꿔 다시 물어봐 주세요."), start=ago.span[0])
        return refused

    def _hours_unread(self, request: str) -> str:
        """읽은 기간에 들지 않은 시간대의 말, 없으면 "": 어느 날의 것인지 모르거나("내일 9시~18시"), 뺀 시각이거나, 날만 읽히고 버려진 것
        ("9시부터 18시까지 esx08 CPU 어제와 비교" 는 어제 하루였다). 날마다의 시간대는 _unread_time 이 본다.
        The words of hours that are not in the period read, else "": of no past day, turned down, or dropped beside a day that is read."""
        low, now = (request or "").lower(), int(time.time() * 1000)
        if timeofday.AS_BEFORE.get() or not timeofday.CLOCKS.search(low):
            return ""                                   # 긴 숫자 줄에서 기간을 다시 읽지 않는다(#640) / no second reading of a long digit run
        said = timeofday.unread_hours(low, now)
        try:
            span = self._read_time_range(low, now)
            if said:
                return said if span is None or timeofday.hours_turned_down(low) else ""
            bare = timeofday.without_clocks(low)
            dropped = (bare and span is not None and not timeofday.each_days_hours(low) and not timeofday.nearest_hours(low, now)
                       and self._read_time_range(bare, now) == span)
        except (OverflowError, ValueError):
            return ""                                   # _off_calendar 가 말한다 / said by _off_calendar
        return timeofday.CLOCKS.search(low).group(0).strip() if dropped else ""

    def _end_unread(self, request: str, name: str = "") -> Optional[Dict[str, Any]]:
        """끝을 읽지 못한 주·요일의 기간("지난주부터 수요일까지")에 되묻는 답, 아니면 None. 히트맵은 스스로 되묻는다.
        The ask-back for a stretch whose end is not read, else None. The heatmap asks back itself."""
        # "지난주 9시부터 18시까지" 는 끝을 못 읽은 주가 아니라 그 주의 날마다의 시각이다(관리자 측 결정 12-25, 지난달과 같게). / Hours of each day of that week, no end unread.
        week = None if timeofday.each_days_hours(request) else timeofday.until(request, int(time.time() * 1000))
        hours = self._hours_unread(request) if week is None and not heatmap.asks(request, name) else ""
        if hours:
            return self._cannot_answer(
                f"no one past day is read for the hours {hours!r}; refusing to fall back to another period.",
                f"'{hours}' 부분을 어제 9시부터 18시까지, 12월 21일 9시부터 18시까지 같은 형식으로 하나씩 바꿔 다시 물어봐 주세요.")
        if week is None or week[1] is not None or heatmap.asks(request, name):
            return None
        last = "이번 주 월요일 9시부터 수요일 18시까지" if re.search(r"\d\s*시", week[0]) else "9월 21일부터 9월 25일까지"
        return self._cannot_answer(
            f"the end of {week[0]!r} was not understood; refusing to fall back to another period.",
            f"'{week[0]}' 부분을 {timeofday.UNTIL_EXAMPLES}, {last} 같은 형식으로 바꿔 다시 물어봐 주세요.")

    def _hours_refusal(self, request: str, name: str = "") -> Optional[Dict[str, Any]]:
        """날마다의 시각("지난 7일 9시부터 18시까지", "업무 시간")을 거르지 않는 길의 답, 그런 말이 없으면 None. 그 시각이 곧 읽은 기간이면("어제 새벽") 거를 것이 없다.
        ops_query 의 문 앞에서는 어느 길이 답할지 모른다: 문장의 낱말로 정했더니 "… CPU 사용률 확인해줘"·"어때?"·"높았어?" 를 거절했다(QA cbcf48cb). 그래서
        이 답은 적어만 두고(PERIOD_USE 의 "hours"), 지표 경로가 걸렀다고 표시하지("hours_kept") 않은 답이 나왔을 때 낸다(_hours_dropped).
        What a route that filters by no hour answers to hours of each day, else None. At ops_query's door the route is not known yet: judged by the
        sentence's words, "… CPU 사용률 확인해줘" was refused (QA of cbcf48cb). So it is only noted there, and given when the answer that came has not
        been filtered by the metric route."""
        if heatmap.asks(request, name):
            return None
        each_day = timeofday.daily(request.lower())
        mask = self._time_mask(request)
        # 주·달·길이의 날마다("지난 7일 매일 …")의 이 문구는 알림에서만. / Of a week, a month or a length these words are for alerts only.
        if each_day and not (timeofday.of_a_length(each_day) and self._detect_alert_query(request) is None):
            return self._cannot_answer(
                f"the hours of each day in {each_day!r} are not filtered by this answer; refusing the whole days instead.",
                f"'{each_day}' 부분을 하루씩, 12월 21일 9시부터 18시까지 같은 형식으로 바꿔 다시 물어봐 주세요.")
        if mask is None or mask[1] is None or not timeofday.filters_hours(request):
            return None
        whole = self._parse_time_range(request)
        inside = whole is not None and not timeofday.each_days_hours(request) and whole != self._parse_time_range(mask[3])
        return None if inside else self._time_of_day_refusal(mask, request, name)

    def _hours_dropped(self, use: Dict[str, Any], out: Optional[Dict[str, Any]]) -> bool:
        """적어 둔 시각을 이 답이 거르지 않았는가. 목록은 목록이고(쓰지 않았다는 말이 붙는다), 이름을 묻는 답과 조회 실패는 그대로다. / Whether the hours noted at the
        door were left out of this answer. A list stays one and says so; an ask-back for a name and a failed read stay as they are."""
        if not use.get("hours") or use.get("hours_kept"):
            return False
        if out is None or out.get("error"):
            return out is None or out["error"] in ("no_match", "no_data", "not_available_yet")
        if out.get("ok") is False or "all hours drawn" in str(out.get("reply")):
            return False
        return bool(use["sent"]) or not self._is_a_list(out.get("used") if isinstance(out.get("used"), dict) else {})

    def _unread_time(self, request: str, masked_ok: bool = False, name: str = "") -> Optional[Dict[str, Any]]:
        """기간 표현이 있는데 _parse_time_range 가 못 읽었으면 그 사실을 답으로.

        예전에는 못 읽은 기간을 버리고 기본값으로 계산했다. "지난달 상위 5개" 가
        지금 이 순간 값으로 나갔고, 답만 보면 지난달 답처럼 읽혔다(2026-10-08).

        masked_ok: 시간대 조건("업무 시간", "주말", "야간", "매일 14시~16시")을 적용하는 경로(대상 하나의
        지표)에서 부를 때 True. 그 밖의 경로는 시간대를 거르지 않으므로 못 읽은 것으로 답한다.
        """
        # 히트맵의 "요일별" 은 축이지 기간이 아니다(#590). 히트맵 경로가 받는 문장에서만 뺀다(대상 이름이 있어야 한다).
        # "요일별" in a heatmap question names an axis, not a period (#590) -- only where the heatmap route takes it.
        request = heatmap.without_axis_words(request, name)
        # "금요일까지 보고할 최근 알림": 기한은 못 읽은 기간이 아니다. / When it is due is no period left unread.
        request = timeofday.without_deadline(request, int(time.time() * 1000))
        # 읽는 간격("5분 간격")은 기간 말이 아니다 -- 기간 낱말 판정(_TIME_HINT 의 "N분 간")이 그것을 못 읽은 기간으로 보지 않게.
        # A sampling interval is no period phrase: kept out of the hint test, whose "N분 간" would call it an unread period.
        request = self._without_interval(request)
        # 남은 기간 예측 문장의 아직 오지 않은 때("다음 분기까지 얼마나 버틸 수 있어?")는 읽을 기간이 아니라 답이 견줄 끝이다
        # (capacity.horizon) -- 여기서 "'분기' 부분을 … 바꿔" 로 거절했다(#905). 예측 문장일 때만 그 대목을 뗀다.
        # In a runway sentence a time still to come is the horizon the answer compares with, not a window to read
        # (capacity.horizon); it was refused here as an unread period (#905). Taken off only for runway sentences.
        hz = capacity.horizon(request)
        if hz is not None and (capacity.asks_for_runway(self, request) or capacity.asks_host_runway(self, request)):
            request = request.replace(hz[0], " ", 1)
        low = request.lower()
        off = self._off_calendar(request)
        if off is not None and heatmap.asks(request, name):
            # 히트맵은 기간을 스스로 읽고(1주·2주·한 달) 그 밖의 기간에는 기간 칩 셋으로 되묻는다 -- 여기서 막으면 그 칩이 없어진다.
            # The heatmap reads its own periods and asks back with its three period chips: refused here, the chips are lost.
            return None
        if off is not None:
            return self._cannot_answer(
                f"period {off!r} starts before 1970, is zero-length or does not fit a date; refusing to fall back to a default period.",
                f"'{off}' 부분을 지난 7일, 지난주, 지난달, 9월 21일, "
                f"어제 오후 6시부터 오늘 오전 8시까지 같은 형식으로 바꿔 다시 물어봐 주세요.")
        to_come = self._hour_to_come(request, name)
        if to_come is not None:
            return to_come
        if not (PERIOD_USE.get() or {}).get("unread"):
            week = timeofday.until(low, int(time.time() * 1000))
            if week is not None and week[1] is None and heatmap.asks(request, name):
                return None         # 히트맵은 자기 칩으로 되묻는다(period_of) / the heatmap asks back with its own chips
            end_unread = self._end_unread(request, name)
            if end_unread is not None:
                return end_unread
        mask = self._time_mask(request)
        minutes = "" if heatmap.asks(request, name) else timeofday.hours_with_minutes(request)
        if minutes:
            return self._cannot_answer(
                f"the hours {minutes!r} of each day are not on the hour; an hourly value cannot be cut there.",
                f"날마다의 시간대는 정시로만 거릅니다. '{minutes}' 부분을 9시부터 18시까지 같은 정시로 바꿔 다시 물어봐 주세요.", prefix=False)
        named = self._named_hours_metric(request)
        each_day = timeofday.daily(low) if named else ""
        kept = (named and mask is not None and self._parse_time_range(mask[3]) is not None and (masked_ok or bool(self._sentence_object(request)))
                or bool(each_day and timeofday.of_a_length(each_day)))
        if each_day and not kept and not heatmap.asks(request, name):
            return self._cannot_answer(
                f"the hours of each day in {each_day!r} are not filtered by this answer; refusing the whole days instead.",
                f"'{each_day}' 부분을 하루씩, 12월 21일 9시부터 18시까지 같은 형식으로 바꿔 다시 물어봐 주세요.")
        refusal = None if masked_ok or named else self._hours_refusal(request, name)
        if refusal is not None:
            return refusal
        if mask is not None:
            if masked_ok:
                rest = mask[3]
                end_unread = self._end_unread(rest, name)         # 기본 7일로 답하지 않게 / not the default seven days in its place
                if end_unread is not None:
                    return end_unread
                m = self._TIME_HINT.search(rest.lower())
                if m is None or self._parse_time_range(rest) is not None:
                    return None
            elif kept and self._only_a_metric(mask[3], request) or self._parse_time_range(request) is not None:
                return None         # "어제 새벽 알림", "주말 동안 경보": 기간으로 읽힌다 / read as a period
            else:
                return self._time_of_day_refusal(mask, request)
        m = self._TIME_HINT.search(low)
        # 히트맵은 기간을 스스로 읽고 "3일 전부터" 는 모른다: 읽혔다고 넘기면 2주를 그리며 그 말을 버린다(#1170).
        # The heatmap reads its own periods and not this one: let through, it drew two weeks and dropped the phrase.
        ago = heatmap.asks(request, name) and timeofday.ago(request, int(time.time() * 1000))
        length = ago and heatmap.says_length(request, name)
        if length and ago.rolling:
            return None             # "일주일 전부터"·"1개월 전부터" 는 히트맵이 1주·한 달로 읽는다 / lengths the heatmap reads
        if not ago and (m is None or self._parse_time_range(request) is not None
                        and not (slowdown.asks(request, name) and slowdown.searched_ago(request, int(time.time() * 1000)))):
            return None
        # 길이는 읽는 말이고 못 지키는 것은 시각과 끝이다: 히트맵은 늘 지금까지의 온 주를 그린다. /
        # The length is read; the hour and the end are what it cannot keep: whole weeks up to now are drawn.
        said = ago.said if length else m.group(0) if m else ago.count
        return self._cannot_answer(
            f"time phrase {said!r} was not understood; refusing to fall back "
            f"to a default period.",
            # 모델이 옮길 문장이라 부정을 쓰지 않는다(_cannot_answer 참고).
            f"'{said}' 부분을 지난 7일, 지난주, 지난달, 9월 21일, "
            f"어제 오후 6시부터 오늘 오전 8시까지 같은 형식으로 바꿔 다시 물어봐 주세요.")

    def _time_of_day_refusal(self, mask, request: str = "", name: str = "") -> Dict[str, Any]:
        # One wording for every route that cannot filter by time of day (overall.answer too, A re-review #41),
        # so the model relays the same guidance whichever tool it picked.
        # No "no route" prefix: the question is understood and the notice names where it applies. With the prefix
        # and only a one-object example, the agent told the user an overall trend is unsupported (2026-10-22 159).
        example = "'esx08 업무 시간 CPU 사용률 지난 7일'"
        plain = timeofday.without_time_of_day(request) if request else ""
        # Offer it only if that exact sentence would be answered (no mask left, period readable, overall route).
        if (plain and self._time_mask(plain) is None and overall.asks(self, plain)
                and self._unread_time(plain) is None):
            # The overall trend itself is answerable; offer the user's sentence minus the time-of-day.
            return self._cannot_answer(
                f"time-of-day filter {mask[0]!r} is applied only to one object's metric; "
                f"the overall trend without it is answerable: {plain!r}.",
                f"시간대 조건({mask[0]})은 대상 하나의 지표에 적용합니다(예: {example}). "
                f"시간대 조건 없이 전체 사용률 추이는 바로 볼 수 있습니다: '{plain}' 처럼 물어봐 주세요.",
                prefix=False)
        night = re.search(r"어제\s*야간", request) and not timeofday.hours_misplaced(request, name)
        told = (f"날을 말하면 그날의 시각은 답합니다: '{'어제 22시부터 오늘 6시까지' if night else '어제 9시부터 18시까지'} 알림' 처럼 물어봐 주세요." if self._detect_alert_query(request) is not None else
                f"{example} 처럼 대상 이름과 지표를 함께 물어봐 주세요.")
        named = [name.strip()] if (name or "").strip() else list(dict.fromkeys(sum(scope.candidates(timeofday.CLOCKS.sub(" ", request)), [])))
        if len(named) == 1:
            # 이름을 말한 사람에게 이름을 대라고 하지 않는다: 답할 수 있는 문장을 주거나, 이 물음에는 못 쓴다고만 한다.
            # Whoever named the object is not told to name it: the sentence that is answered is offered, or only that this one cannot use the hours.
            offer = self._offered_series(request, named[0])
            told = (f"'{offer}' 처럼 물으면 그 시각의 평균·최대를 답합니다." if offer else
                    "이 물음의 답에는 적용하지 못하므로(not applied here) 시간대 말을 빼고 다시 물어봐 주세요.")
        return self._cannot_answer(
            f"time-of-day filter {mask[0]!r} is applied only to one object's metric.",
            f"시간대 조건({mask[0]})은 대상 하나의 지표 질문에서 적용합니다. {told}",
            prefix=False)

    def _offered_series(self, request: str, name: str) -> str:
        """말한 기간·시간대·대상·지표로 만든, 답이 나오는 문장. CPU·메모리를 말하지 않았거나 답하지 못할 문장이면 "". / The same period, hours, object and
        metric as a sentence that is answered; "" without CPU or memory said, or when it would not be."""
        said = self._CPU_MEM_SAID.search(request)
        if said is None or self._NET_DISK_SAID.search(request):
            return ""
        if re.search(r"빼|뺀|제외|말고|아닌|아니라|이외|(?<![a-z])(?:except|excluding|without)(?![a-z])", request, re.I) or timeofday.hours_misplaced(request, name):
            return ""                                   # "업무 시간 빼고", "CPU 제외하고": 뺀 것도, "주말 이후" 에 주말도 권하지 않는다 / nor the very thing left out
        metric = "CPU 사용률" if re.match(r"cpu|프로세서", said.group(0), re.I) else "메모리 사용률"
        when = self._ONE_PERIOD.search(timeofday.CLOCKS.sub(" ", request)) or self._A_PAST_PERIOD.search(request)
        hours = " ".join(filter(None, (next(iter(re.findall(r"평일|주말", request)), ""),
                                       timeofday.each_days_hours(request) or next(iter(re.findall(r"(?:업무|근무)\s*시간|야간", request)), ""))))
        # 이름으로 말한 시간대는 기간이 있어야 답한다(_named_hours_metric): 기간을 말하지 않았으면 지난 7일을 붙인다. / Hours said by name are answered only with a period.
        week = not when and timeofday.named(request)
        offer = " ".join(filter(None, (when.group(0).strip() if when else "지난 7일" if week else "", hours, name, metric, "추이")))
        good = hours and offer != request.strip() and self._sentence_object(offer) == name and self._time_mask(offer) is not None
        if not good or self._unread_time(offer, masked_ok=not timeofday.named(offer)) is not None:
            return ""
        # 같은 기간과 같은 시각일 때만 권한다: "작년 12월 업무 시간" 에 "작년", "11월" 에 지난 7일을 권했다. / Offered only over the same period and the same
        # hours: for "작년 12월 업무 시간" it offered all of last year, for "11월" the last seven days.
        asked, given = self._time_mask(request), self._time_mask(offer)
        now = int(time.time() * 1000)
        return offer if asked and asked[1:3] == given[1:3] and (week and self._parse_time_range(asked[3], now) is None or self._parse_time_range(asked[3], now) == self._parse_time_range(given[3], now)) else ""

    @staticmethod
    def _period_said(request: str, now: int) -> str:
        """끝까지 읽은 기간의 말, 없으면 "". / The words of a period that was read to its end, else ""."""
        asked = timeofday.without_deadline(request, now)
        said = timeofday.ago(asked, now) or timeofday.points(asked, now) or timeofday.nearest_hours(asked, now)
        week = None if said else timeofday.until(asked, now)
        if not said and week is None and not timeofday.AS_BEFORE.get():
            # "지난주 호스트 목록": 지금의 전체 목록이다. / All the hosts of now, not last week's.
            plain = ToolService._A_PAST_PERIOD.search(asked)
            hours = timeofday.each_days_hours(asked)
            if not hours and timeofday.filters_hours(asked):        # "업무 시간 호스트 목록"
                hours = re.search(r"(?:업무|근무)\s*시간|(?:business|working)\s*hours|야간", asked, re.I).group(0)
            return " ".join(filter(None, (plain.group(0).strip() if plain else "", hours)))
        return said.said if said else week[0] if week and week[1] and re.search(r"부터|에서|[~∼〜]", week[0]) else ""          # "이번 주 금요일까지 점검할": 기한 / a due date

    def _direct_hours_refused(self, kwargs: Dict[str, Any], out: Any):
        """이름을 받은 ops_get_metric 의 답이 말한 시각을 거르지 않았으면 그 거절, 하루의 업무 시간이면 (시각으로 쓴 문장, 한 줄), 아니면 None. ops_query 만 보던 판정이라 같은
        문장이 이 도구에서는 온 7일의 드롭을 "요청한 기간" 이라 했다(리뷰 725d5b1f).
        The refusal when a named ops_get_metric answer was not filtered by the hours said, (the sentence with clocks, the line) for one day's business
        hours, else None. Only ops_query judged this: the same sentence got seven whole days called "요청한 기간" here."""
        asked, name, use = str(kwargs.get("request") or ""), str(kwargs.get("name") or ""), HOURS_USE.get() or {}
        if (not name or use.get("kept") or use.get("judged") or kwargs.get("begin") or kwargs.get("end") or not isinstance(out, dict)
                or out.get("error") not in (None, "no_data") and not str(out.get("suggested_reply") or "").startswith("시간대 조건(")):
            return None
        hours = None if self._named_hours_metric(asked) else self._hours_refusal(asked, name)
        if hours is None:
            return None
        return self._business_day(asked) or hours

    def _business_day(self, request: str) -> Optional[Tuple[str, str]]:
        """하루의 업무 시간("어제 업무 시간 알림")을 시각으로 쓴 문장과 그 정의를 말하는 한 줄, 하루로 읽히지 않으면 None. 시각을 거르지 않는 길도 하루의 한 구간은 기간으로
        읽는다(결정 12-25). "야간" 은 22~06시지만 어제의 밤이 어느 밤인지 정해지지 않아 되묻는다.
        The sentence with one day's business hours written as clocks, and the line that says which they are; None when no one day is read. A route that
        filters by no hour still reads a stretch of one day. Of "야간" the hours are known (22-06) but not which night is yesterday's: asked back."""
        found = timeofday.business_hours_of(request)
        if found is None:
            return None
        bare, asked = found
        now = int(time.time() * 1000)
        if timeofday.nearest_hours(asked, now) or timeofday.each_days_hours(asked):
            return None                                 # 날을 말하지 않았거나 여러 날이다 / no day said, or many
        span = self._parse_time_range(asked, now)
        if timeofday.CLOCKS.search(bare):
            return (asked, "업무 시간은 함께 말한 시각으로 읽었습니다(business hours).") if span and span[1] - span[0] <= 86_400_000 else None
        a, b = timeofday.BUSINESS_HOURS
        midnight = (int(span[0]) + 9 * 3_600_000) // 86_400_000 * 86_400_000 - 9 * 3_600_000 if span else 0
        if span is None and not self._not_come(asked) or span and span != (midnight + a * 3_600_000, min(midnight + b * 3_600_000, now)):
            return None
        weekday = timeofday._dt.datetime.fromtimestamp(midnight / 1000, timeofday.KST).weekday() if span else 0
        off = f" 그날은 {'토일'[weekday - 5]}요일입니다." if weekday > 4 else ""
        return asked, f"업무 시간은 {a:02d}~{b}시로 읽었습니다(business hours).{off}"

    _BARE_LEFT = re.compile(
        r"그래프(?:로)?|차트(?:로)?|그려\s*(?:줘|주세요)?|평균|최대|최소|최고|최저|피크|얼마(?:야|나|예요|인가요|였어|지)?|뭐야|몇\s*번|횟수"
        r"|\d+(?:\.\d+)?\s*%\s*(?:를|을)?\s*(?:초과(?:한)?|넘은|넘는|넘었어|이상|이하|미만)|(?<![가-힣])적(?=\s|$)|호스트|클러스터"
        r"|(?<![a-z])(?:charts?|graphs?|plot|average|avg|max|min|peak|yesterday|today|this|what|is|was|how|much|to|a|hosts?|clusters?)(?![a-z])", re.I)

    _ALERT_NOUN = r"(?:알림|알람|경보|이벤트|alerts?|alarms?)"

    _RESOLVED_OUT = re.compile(
        r"(?<![가-힣])(?:해결된|해소된|닫힌|종료된)\s*(?:" + _ALERT_NOUN + r"|것들?|거|건)(?:들)?\s*(?:은|는|을|를)?\s*"
        r"(?:(?:제외\s*(?:하고|한|해서|해\s*줘|해\s*주세요)?|빼고|빼서|빼\s*줘|빼\s*주세요|뺀|말고)(?![가-힣]))"
        r"|(?<![a-z])(?:excluding|except|without)\s+(?:the\s+)?(?:resolved|cancell?ed|cleared|closed)(?![a-z])", re.I)

    def _resolved_out(self, request: str) -> bool:
        return bool(self._RESOLVED_OUT.search(re.sub(r"\s+", " ", scope.without_kept_in(request))))      # folded: long blanks backtrack
