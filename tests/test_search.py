"""全局搜索纯逻辑回归（1.3.0）。"""
import datetime
import unittest

from core.models import Event, Note
from core.search import search_events, search_notes, snippet


def _e(title, note="", d=(2026, 3, 15), t=(9, 0)):
    return Event(title=title, date=datetime.date(*d), time=datetime.time(*t), note=note)


class SearchTest(unittest.TestCase):
    def test_empty_keyword_returns_nothing(self):
        self.assertEqual(search_events([_e("a")], "  "), [])
        self.assertEqual(search_notes([Note(content="a")], ""), [])

    def test_match_title_note_date(self):
        evs = [_e("季度会议", "带投影仪"), _e("体检", "", (2026, 4, 1))]
        self.assertEqual([e.title for e in search_events(evs, "会议")], ["季度会议"])
        self.assertEqual([e.title for e in search_events(evs, "投影")], ["季度会议"])
        self.assertEqual([e.title for e in search_events(evs, "2026-04-01")], ["体检"])

    def test_match_time(self):
        evs = [_e("a", "", (2026, 3, 1), (14, 30)), _e("b", "", (2026, 3, 1), (9, 0))]
        self.assertEqual([e.title for e in search_events(evs, "14:30")], ["a"])

    def test_case_insensitive(self):
        self.assertEqual(len(search_events([_e("Weekly Review")], "weekly")), 1)

    def test_result_sorted_by_datetime(self):
        evs = [_e("后", d=(2026, 5, 1)), _e("前", d=(2026, 1, 1))]
        hits = search_events(evs, "前")
        self.assertEqual([e.title for e in hits], ["前"])
        hits2 = search_events(evs, "2026")
        self.assertEqual([e.title for e in hits2], ["前", "后"])

    def test_notes(self):
        ns = [Note(content="买硒鼓"), Note(content="领用碳粉")]
        self.assertEqual([n.content for n in search_notes(ns, "碳粉")], ["领用碳粉"])

    def test_snippet_centers_keyword(self):
        text = "这是一段很长的备注内容，中间提到投影仪需要提前准备，后面还有很多字"
        s = snippet(text, "投影仪", 12)
        self.assertIn("投影仪", s)
        self.assertLessEqual(len(s), 14)

    def test_snippet_without_keyword_truncates(self):
        s = snippet("abcdefghij", "zzz", 4)
        self.assertEqual(s, "abcd…")
        self.assertEqual(snippet("", "a"), "")


if __name__ == "__main__":
    unittest.main()
