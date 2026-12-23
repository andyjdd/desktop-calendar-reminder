"""Recurrence 重复规则测试，重点覆盖月末钳制。"""
import unittest
from datetime import date, time, datetime

from core.models import Event
from core.recurrence import Recurrence


class TestRecurrence(unittest.TestCase):
    def _e(self, day, rec, adv=0):
        return Event(title="t", date=date(2026, 1, day), time=time(9, 0),
                     recurrence=rec, advance_minutes=adv)

    def test_none_future(self):
        e = self._e(15, "none")
        self.assertEqual(
            Recurrence.next_occurrence(e, datetime(2026, 1, 1, 0, 0)),
            datetime(2026, 1, 15, 9, 0),
        )

    def test_none_past(self):
        e = self._e(15, "none")
        self.assertIsNone(Recurrence.next_occurrence(e, datetime(2026, 2, 1, 0, 0)))

    def test_daily(self):
        e = self._e(15, "daily")
        self.assertEqual(
            Recurrence.next_occurrence(e, datetime(2026, 1, 15, 9, 0)),
            datetime(2026, 1, 16, 9, 0),
        )

    def test_weekly(self):
        # 2026-01-15 是周四(weekday=3)，weekly 应为下周四
        e = self._e(15, "weekly")
        n = Recurrence.next_occurrence(e, datetime(2026, 1, 15, 9, 0))
        self.assertEqual(n.weekday(), 3)
        self.assertEqual(n, datetime(2026, 1, 22, 9, 0))

    def test_monthly_clamp_feb(self):
        # 1月31日 每月 → 2月按当月最后一天(28)
        e = self._e(31, "monthly")
        n = Recurrence.next_occurrence(e, datetime(2026, 2, 10, 12, 0))
        self.assertEqual(n, datetime(2026, 2, 28, 9, 0))

    def test_monthly_clamp_mar(self):
        # 1月31日 每月，3月31之后 → 4月30
        e = self._e(31, "monthly")
        n = Recurrence.next_occurrence(e, datetime(2026, 3, 31, 12, 0))
        self.assertEqual(n, datetime(2026, 4, 30, 9, 0))

    def test_occurrences_in_month(self):
        e = self._e(31, "monthly")
        self.assertEqual(Recurrence.occurrences_in_month(e, 2026, 2), [date(2026, 2, 28)])
        e2 = self._e(15, "daily")
        self.assertEqual(len(Recurrence.occurrences_in_month(e2, 2026, 1)), 31)

    def _ml(self, day, month, last_day):
        return Event(title="t", date=date(2026, month, day), time=time(9, 0),
                     recurrence="monthly", monthly_last_day=last_day)

    def test_monthly_last_day_true_uses_month_end(self):
        # 锚定"每月最后一天"：5月应取31号，而非所选的30号
        e = self._ml(30, 4, True)
        self.assertEqual(
            Recurrence.occurrences_in_month(e, 2026, 5), [date(2026, 5, 31)]
        )
        self.assertEqual(
            Recurrence.next_occurrence(e, datetime(2026, 5, 1, 0, 0)),
            datetime(2026, 5, 31, 9, 0),
        )

    def test_monthly_last_day_false_uses_selected_day(self):
        # 未锚定：5月按所选30号（非月末31号）
        e = self._ml(30, 4, False)
        self.assertEqual(
            Recurrence.occurrences_in_month(e, 2026, 5), [date(2026, 5, 30)]
        )

    def test_monthly_last_day_feb_clamp(self):
        e = self._ml(28, 2, True)
        self.assertEqual(
            Recurrence.occurrences_in_month(e, 2026, 2), [date(2026, 2, 28)]
        )


class RecurrenceUnifiedTest(unittest.TestCase):
    """1.3.0：取值逻辑统一后的自洽性——日历高亮与响铃必须同源。

    穷举 2026-2032 全部月份：本月发生日集合必须与「下一个月首项」衔接，
    且 monthly 的日期必须等于「所选日 / 当月最后一天」的钳制结果。
    """

    def _cases(self):
        return [
            Event(title="d", date=date(2026, 3, 15), time=time(9, 0), recurrence="daily"),
            Event(title="w", date=date(2026, 3, 15), time=time(9, 0), recurrence="weekly"),
            Event(title="m31", date=date(2026, 1, 31), time=time(9, 0), recurrence="monthly"),
            Event(title="mld", date=date(2026, 4, 30), time=time(9, 0),
                  recurrence="monthly", monthly_last_day=True),
            Event(title="m30", date=date(2026, 4, 30), time=time(9, 0), recurrence="monthly"),
            Event(title="n", date=date(2026, 3, 15), time=time(9, 0), recurrence="none"),
        ]

    def test_month_list_and_next_occurrence_agree(self):
        import calendar
        for e in self._cases():
            if e.recurrence == "none":
                continue
            for y in range(2026, 2033):
                for m in range(1, 13):
                    occs = Recurrence.occurrences_in_month(e, y, m)
                    self.assertTrue(occs, f"{e.title} {y}-{m} 应有发生日")
                    for d in occs:
                        self.assertEqual((d.year, d.month), (y, m))
                    if e.recurrence == "weekly":
                        self.assertTrue(all(d.weekday() == e.date.weekday() for d in occs))
                        self.assertEqual(len(occs), len(set(occs)))
                    if e.recurrence == "monthly":
                        self.assertEqual(len(occs), 1)
                        last = calendar.monthrange(y, m)[1]
                        expect = last if e.monthly_last_day else min(e.date.day, last)
                        self.assertEqual(occs[0].day, expect)
                    after = datetime.combine(occs[-1], e.time)
                    nxt = Recurrence.next_occurrence(e, after)
                    self.assertIsNotNone(nxt)
                    self.assertGreater(nxt, after)

    def test_daily_full_month(self):
        import calendar
        e = self._cases()[0]
        for m in (1, 2, 4):
            self.assertEqual(
                len(Recurrence.occurrences_in_month(e, 2026, m)),
                calendar.monthrange(2026, m)[1],
            )

    def test_weekly_count_in_range(self):
        e = self._cases()[1]
        occs = Recurrence.occurrences_in_month(e, 2026, 3)
        self.assertGreaterEqual(len(occs), 4)
        self.assertLessEqual(len(occs), 5)

    def test_leap_year_feb(self):
        import calendar
        e = Event(title="mld", date=date(2028, 1, 31), time=time(9, 0),
                  recurrence="monthly", monthly_last_day=True)
        self.assertEqual(
            Recurrence.occurrences_in_month(e, 2028, 2), [date(2028, 2, 29)]
        )
        self.assertEqual(calendar.monthrange(2028, 2)[1], 29)


if __name__ == "__main__":
    unittest.main()
