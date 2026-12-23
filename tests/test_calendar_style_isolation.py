"""回归测试：月历实例样式隔离（1.2.10 起 Canvas 自绘）。

历史上 MonthCalendar 共用全局 ttk 样式名 "CalDay.TButton" 等，日期选择盘把字号设成
9pt 后会污染主界面月历（也变成 9pt），因为 ttk.Style 是全局单例。1.2.10 重构为
Canvas 自绘后**不再使用全局 ttk 样式**，字号只由每个实例的 `_default_day_size`/
`_cur_sizes` 决定，天然隔离。此测试钉死：主日历宽屏 18pt、日期盘锁定 9pt、两实例
档位互不影响。
"""
import unittest
import tkinter as tk

import ui.calendar_view as cv


class CalendarStyleIsolationTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.main_cal = cv.MonthCalendar(self.root)
        self.dp_cal = cv.MonthCalendar(self.root, day_font_size=9)
        # root 隐藏时 winfo_width 为 1，会让 _adapt 取最小档 9pt；这里模拟宽屏渲染
        self.main_cal.winfo_width = lambda: 800
        self.dp_cal.winfo_width = lambda: 800

    def tearDown(self):
        self.root.destroy()

    def test_main_calendar_uses_large_font(self):
        """主界面月历（未传 day_font_size，宽屏）日期数字应为 18pt。"""
        self.assertEqual(self.main_cal._default_day_size(800)[0], 18)

    def test_date_picker_uses_small_font(self):
        """日期选择盘（day_font_size=9）日期数字应为 9pt。"""
        self.assertEqual(self.dp_cal._default_day_size(800)[0], 9)

    def test_narrow_window_reduces_font(self):
        """窄窗口（<200px）主日历应降到最小档 9pt（保留自适应逻辑）。"""
        self.assertEqual(self.main_cal._default_day_size(120)[0], 9)

    def test_no_cross_pollution(self):
        """两个实例各自 _adapt 后档位独立：日期盘不把主日历带小。"""
        self.main_cal._adapt()
        self.dp_cal._adapt()
        self.assertEqual(self.main_cal._cur_sizes[0], 18)
        self.assertEqual(self.dp_cal._cur_sizes[0], 9)
        # 再触发主日历自适应（模拟 resize），仍为 18pt
        self.main_cal._adapt()
        self.assertEqual(self.main_cal._cur_sizes[0], 18)


if __name__ == "__main__":
    unittest.main()
