"""The datastore question that came back unfiltered and unsorted.

"여유 20% 미만 데이터스토어를 여유 적은 순으로" -> the first twenty datastores
in inventory order, seven columns, three rows, and the answer called them
"전체 20대 중 3대". The model at 4K passed neither a sort nor a filter. The
sentence carries both; the server reads them.
"""
import asyncio
import json
import unittest

from vcenter_mcp.config import Config
from vcenter_mcp.spec_index import ApiIndex
from vcenter_mcp.tools import (ToolService, apply_threshold, infer_sort_top,
                               infer_threshold, slim_result)

_TIB = 1024 ** 4


def _stores(n=20):
    # free_pct is scrambled so the rows under 20 are NOT the first ones in
    # inventory order: i=0,18,13,8 -> 5, 6, 11, 16.
    out = []
    for i in range(n):
        pct = 5 + (i * 37) % 95          # 5..99, scrambled
        capacity = 10 * _TIB
        out.append({"datastore": f"datastore-{100 + i}",
                    "name": f"ds{i:02d}", "type": "VMFS",
                    "capacity": capacity,
                    "free_space": int(capacity * pct / 100)})
    return out


class _Client:
    def __init__(self, rows):
        self.rows = rows

    async def send(self, prepared):
        return 200, list(self.rows), {}


def _service(cap=1000, **extra):
    spec = {"openapi": "3.0.0", "servers": [{"url": "https://{host}/api"}],
            "paths": {"/vcenter/datastore": {
                "get": {"operationId": "listDatastore",
                        "summary": "List datastores"}}}}
    index = ApiIndex()
    index.add_spec(spec, "vcenter")
    cfg = Config(vc_host="vc.example.com", vc_user="u", vc_password="p",
                 max_response_chars=cap, **extra)
    return ToolService(cfg, index, _Client(_stores()))


def _columns(out):
    data = out.get("data")
    if isinstance(data, dict) and "columns" in data:
        return list(data["columns"])
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return list(data[0])
    return []


def _cells(out):
    """Every delivered row as a list of strings, whatever the shape."""
    data = out.get("data")
    if isinstance(data, dict) and data.get("_format") == "markdown":
        return [[c.strip() for c in line.strip("|").split("|")]
                for line in data["table"].splitlines()[2:] if line]
    if isinstance(data, dict) and data.get("_format") == "columns+rows":
        return [[str(c) for c in row] for row in data["rows"]]
    if isinstance(data, list):
        return [[str(v) for v in row.values()] for row in data]
    return []


def _table_rows(out):
    return _cells(out)


class TestSentenceParsing(unittest.TestCase):
    def test_order_phrase_is_a_sort_not_a_top_n(self):
        sort, top = infer_sort_top("여유 20% 미만 데이터스토어를 여유 적은 순으로",
                                   "", 0)
        self.assertEqual(sort, "free_pct asc")
        self.assertEqual(top, 0)

    def test_ratio_word_picks_the_percentage_column(self):
        sort, _ = infer_sort_top(
            "데이터스토어별 전체 용량과 여유 비율을 여유가 적은 순으로 보여줘", "", 0)
        self.assertEqual(sort, "free_pct asc")

    def test_descending_order_phrase(self):
        sort, top = infer_sort_top("데이터스토어를 여유 공간 많은 순으로", "", 0)
        self.assertTrue(sort.endswith(" desc"))
        self.assertEqual(top, 0)

    def test_model_supplied_sort_wins(self):
        self.assertEqual(infer_sort_top("여유 적은 순으로", "capacity desc", 3),
                         ("capacity desc", 3))

    def test_threshold_words(self):
        self.assertEqual(infer_threshold("여유 20% 미만"), ("free_pct", "<", 20.0))
        self.assertEqual(infer_threshold("여유 공간 20퍼센트 이하인 곳"),
                         ("free_pct", "<=", 20.0))
        self.assertEqual(infer_threshold("사용률 80% 이상인 데이터스토어"),
                         ("used_pct", ">=", 80.0))
        self.assertEqual(infer_threshold("datastores with less than 15% free"),
                         ("free_pct", "<", 15.0))
        self.assertEqual(infer_threshold("free space below 10 %"),
                         ("free_pct", "<", 10.0))

    def test_a_bare_percentage_is_not_a_filter(self):
        # "CPU 사용률 90% VM" has no comparison word; nothing is dropped.
        self.assertIsNone(infer_threshold("여유 20% 데이터스토어"))
        self.assertIsNone(infer_threshold("VM 목록 10개"))

    def test_apply_skips_rows_without_the_column_and_says_so(self):
        rows = [{"name": "a", "free_pct": 10.0}, {"name": "b", "free_pct": 35.0},
                {"name": "c"}]
        kept, note = apply_threshold(rows, ("free_pct", "<", 20.0))
        self.assertEqual([r["name"] for r in kept], ["a"])
        self.assertEqual(note, "free_pct < 20: 1 of 3")

    def test_apply_is_a_no_op_when_no_row_has_the_column(self):
        rows = [{"name": "a"}, {"name": "b"}]
        kept, note = apply_threshold(rows, ("free_pct", "<", 20.0))
        self.assertEqual(kept, rows)
        self.assertEqual(note, "")

    def test_used_pct_is_derived_from_free_pct(self):
        rows = [{"name": "a", "free_pct": 10.0}, {"name": "b", "free_pct": 35.0}]
        kept, _ = apply_threshold(rows, ("used_pct", ">=", 80.0))
        self.assertEqual([r["name"] for r in kept], ["a"])


class TestPlaygroundSentence(unittest.TestCase):
    """The exact sentence, through query(), with nothing else from the model."""

    def _ask(self, request, cap=1000, **kw):
        service = _service(cap)
        out = asyncio.run(service.query(request=request, limit=15, **kw))
        return slim_result(out)

    def test_filtered_sorted_and_counted(self):
        out = self._ask("여유 20% 미만 데이터스토어를 여유 적은 순으로")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("matched"), "4 of 20")
        self.assertEqual(out.get("filter"), "free_pct < 20: 4 of 20")
        self.assertEqual(out.get("headline"), "전체 20개 중 4개가 해당합니다.")
        rows = _cells(out)
        self.assertEqual(len(rows), 4)
        at = _columns(out).index("free_pct")
        pcts = [float(r[at]) for r in rows]
        self.assertEqual(pcts, sorted(pcts))
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False, indent=2)),
                             1000)

    def test_sort_alone_orders_the_whole_list(self):
        out = self._ask("데이터스토어별 전체 용량과 여유 비율을 여유가 적은 순으로 보여줘",
                        cap=4000)
        self.assertTrue(out.get("ok"), out)
        self.assertNotIn("filter", out)
        self.assertNotIn("sort_not_applied", out)
        self.assertIn("free_pct", _columns(out))
        at = _columns(out).index("free_pct")
        pcts = [float(r[at]) for r in _cells(out)]
        self.assertEqual(len(pcts), 15)
        self.assertEqual(pcts, sorted(pcts))
        self.assertEqual(pcts[0], 5.0)

    def test_nothing_under_the_line_is_an_empty_list_not_everything(self):
        out = self._ask("여유 3% 미만 데이터스토어")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("matched"), "0 of 20")
        self.assertEqual(_table_rows(out), [])

    def test_the_question_columns_survive_the_cut(self):
        out = self._ask("여유 20% 미만 데이터스토어를 여유 적은 순으로")
        self.assertIn("free_pct", _columns(out))


class TestRestPaging(unittest.TestCase):
    """"나머지 보여줘" after a REST list that did not fit whole.

    The fleet (SDK) path already paged; the datastore list is REST, and the
    sentence fell through to an API search for "나머지" and errored.
    """

    def _pages(self, first, cap=1000, follow="나머지 보여줘"):
        service = _service(cap, turn_memory="global")
        one = slim_result(asyncio.run(service.query(request=first, limit=15)))
        two = slim_result(asyncio.run(service.query(request=follow, limit=15)))
        return one, two

    def _names(self, out):
        at = _columns(out).index("name")
        return [r[at] for r in _cells(out)]

    def test_the_next_page_starts_where_the_first_stopped(self):
        one, two = self._pages(
            "데이터스토어별 전체 용량과 여유 비율을 여유가 적은 순으로 보여줘")
        # The rest is offered either way: as "more", or -- when the table
        # left no room for that line (used_GB, 2026-10-26) -- as the first
        # suggestion.
        self.assertTrue("more" in one or "나머지 보여줘" in (one.get("next") or []), one)
        first, second = self._names(one), self._names(two)
        self.assertTrue(first and second, (one, two))
        self.assertFalse(set(first) & set(second))
        # Same order on both pages: the second page's first row is the row
        # after the first page's last, by free_pct ascending.
        by_free = [r["name"] for r in
                   sorted(_stores(), key=lambda r: r["free_space"])]
        self.assertEqual(first, by_free[:len(first)])
        self.assertEqual(second[0], by_free[len(first)])
        self.assertTrue(two.get("ok"), two)
        self.assertNotIn("error", two)

    def test_paging_runs_out_and_says_so(self):
        service = _service(1000, turn_memory="global")
        asyncio.run(service.query(request="데이터스토어 목록", limit=15))
        seen = []
        for _ in range(6):
            out = slim_result(asyncio.run(
                service.query(request="나머지 보여줘", limit=15)))
            seen.extend(self._names(out))
            if "more" not in out:
                break
        self.assertEqual(len(seen), len(set(seen)))
        self.assertNotIn("more", out)

    def test_a_whole_list_is_not_paged(self):
        service = _service(8000, turn_memory="global")
        out = slim_result(asyncio.run(
            service.query(request="데이터스토어 목록", limit=50)))
        self.assertEqual(len(_cells(out)), 20)
        self.assertNotIn("more", out)
        self.assertEqual(service.turns.recall_rest_page(), {})

    def test_a_full_top_n_offers_nothing_but_pages_on_request(self):
        # "3개" answered with three: no "more" line (the headline has the
        # total), but "나머지 보여줘" still brings the next three.
        service = _service(4000, turn_memory="global")
        out = slim_result(asyncio.run(service.query(
            request="여유 공간이 가장 적은 데이터스토어 3개", limit=15)))
        self.assertNotIn("more", out)
        self.assertEqual(len(_cells(out)), 3)
        self.assertEqual(service.turns.recall_rest_page().get("shown"), 3)
        nxt = slim_result(asyncio.run(service.query(request="나머지 보여줘",
                                                    limit=15)))
        self.assertEqual(len(_cells(nxt)), 3)
        self.assertEqual(nxt.get("headline"), "데이터스토어 이어서: 전체 20개 중 4~6번째를 표시합니다.")
        self.assertFalse(set(self._names(out)) & set(self._names(nxt)))


if __name__ == "__main__":
    unittest.main()
