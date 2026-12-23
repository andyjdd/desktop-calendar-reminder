"""验证切月后日历事件高亮自动刷新（1.1.18 修复点，1.2.10 适配 Canvas 自绘）。

回归点：以前 prev/next 月份只触发 calendar_view 内部 render，不通知主窗口按新月份
重算事件高亮，导致切月后事件日期不上色，需手动点一下才刷新。现在 MonthCalendar 在
prev/next 后触发 on_month_change 回调，主窗口按新月份重算并 set_highlight。
1.2.10 起月历为 Canvas 自绘，样式判定走纯逻辑 `_cell_style_for`（'today'/'event'/
'day'/'faded'），不再依赖 ttk 按钮对象。
"""
import datetime
import tkinter as tk
import unittest

from ui.calendar_view import MonthCalendar


class CalendarMonthChangeTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def test_prev_next_fires_month_change_callback(self):
        cal = MonthCalendar(self.root)
        cal.render(2026, 8)
        fired = []
        cal.set_month_change_callback(lambda: fired.append(1))
        cal.next_month()
        self.assertEqual(fired, [1])
        cal.prev_month()  # 回到 8 月
        self.assertEqual(fired, [1, 1])
        self.assertEqual(cal.get_year_month(), (2026, 8))

    def test_new_month_highlight_applies_without_manual_click(self):
        cal = MonthCalendar(self.root)
        cal.render(2026, 8)
        # 切到下个月（9 月），并模拟主窗口按新月份重算高亮后 set_highlight
        cal.next_month()
        self.assertEqual(cal.get_year_month(), (2026, 9))
        event_day = datetime.date(2026, 9, 15)
        cal.set_highlight({event_day})
        # 新月份里该事件日期的格子应立即处于"事件高亮"状态，无需再点
        self.assertEqual(cal._cell_style_for(event_day), "event")
        # 非事件日期不应高亮
        self.assertEqual(cal._cell_style_for(datetime.date(2026, 9, 20)), "day")
        # 相邻月灰显日期为 faded（不可点），且不会误高亮
        self.assertEqual(cal._cell_style_for(datetime.date(2026, 8, 30)), "faded")


if __name__ == "__main__":
    unittest.main()
