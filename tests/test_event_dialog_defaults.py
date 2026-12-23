"""1.2.19 新建事件默认「日期 + 时间」纯函数回归（无需创建 Tk 窗口）。"""
import datetime
import unittest

from ui.event_dialog import suggest_new_datetime


class SuggestNewDatetimeTest(unittest.TestCase):
    def test_midday_rounds_up_to_next_5min(self):
        d, t = suggest_new_datetime(datetime.datetime(2026, 11, 10, 10, 2, 37))
        self.assertEqual(d, datetime.date(2026, 11, 10))
        self.assertEqual(t, datetime.time(10, 10))

    def test_exact_5min_boundary(self):
        d, t = suggest_new_datetime(datetime.datetime(2026, 11, 10, 10, 0, 0))
        self.assertEqual((d, t), (datetime.date(2026, 11, 10), datetime.time(10, 5)))

    def test_near_midnight_moves_date_to_next_day(self):
        # 1.2.18 在这里回退 "09:00" 且日期仍是今天 → 默认就是一个已过期提醒
        d, t = suggest_new_datetime(datetime.datetime(2026, 11, 10, 23, 56, 0))
        self.assertEqual(d, datetime.date(2026, 11, 11))
        self.assertEqual(t, datetime.time(0, 5))
        self.assertGreater(
            datetime.datetime.combine(d, t), datetime.datetime(2026, 11, 10, 23, 56)
        )

    def test_2355_boundary(self):
        d, t = suggest_new_datetime(datetime.datetime(2026, 11, 10, 23, 55, 0))
        self.assertEqual((d, t), (datetime.date(2026, 11, 11), datetime.time(0, 0)))

    def test_cross_month_and_year(self):
        d, t = suggest_new_datetime(datetime.datetime(2026, 12, 31, 23, 58, 0))
        self.assertEqual(d, datetime.date(2027, 1, 1))
        self.assertEqual(t, datetime.time(0, 5))

    def test_chosen_date_is_preserved(self):
        chosen = datetime.date(2026, 12, 25)
        d, t = suggest_new_datetime(datetime.datetime(2026, 11, 10, 10, 2), chosen)
        self.assertEqual(d, chosen)
        self.assertEqual(t, datetime.time(10, 10))

    def test_chosen_date_across_midnight_falls_back_0900(self):
        chosen = datetime.date(2026, 12, 25)
        d, t = suggest_new_datetime(datetime.datetime(2026, 11, 10, 23, 57), chosen)
        self.assertEqual(d, chosen)
        self.assertEqual(t, datetime.time(9, 0))


if __name__ == "__main__":
    unittest.main()
