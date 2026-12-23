"""验证点“今天”从其他月份跳回当月后，日历事件高亮能正确刷新（1.1.19 修复点）。

回归点：refresh() 的 set_highlight 原本放在“签名未变提前 return”保护之内。而切月回调
（_on_month_changed）会直接 set_highlight 却不更新 _last_render_sig 缓存，导致缓存与实际
高亮状态错位。复现路径：
  1) 看当月，_last_render_sig = 当月签名
  2) 点“下月”→_on_month_changed 把 self._highlight 设成下月事件（日历显示正确），缓存未变
  3) 点“今天”→render(当月) 用陈旧的 self._highlight 重建按钮→高亮错误；随后 refresh()
     算出签名仍等于缓存→提前 return，set_highlight 不执行→当月事件不上色。
修复后 set_highlight 每轮都执行（仅 b.config 样式重绘，无闪屏）。
"""
import datetime
import os
import tempfile
import tkinter as tk
import unittest

from core.models import Event
from core.storage import Storage
from ui.main_window import MainWindow


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}


class TodayButtonRefreshTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        today = datetime.date.today()
        # 在当月 15 号放一个事件，确保当月高亮集合非空
        self.event_date = today.replace(day=15)
        self.storage.add_event(Event(
            id=None, title="回归测试事件", date=self.event_date,
            time=datetime.time(9, 0), recurrence="none", enabled=True,
        ))
        self.root = tk.Tk()
        self.root.withdraw()
        self.mw = MainWindow(self.root, self.storage, FakeEngine())

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def _event_style_of_event_date(self):
        # 1.2.10 月历改 Canvas 自绘：样式判定走 _cell_style_for（'today'/'event'/'day'/'faded'）
        return self.mw.cal._cell_style_for(self.event_date)

    def test_baseline_current_month_highlighted(self):
        # 初始应已正确高亮当月事件日期
        self.assertEqual(self._event_style_of_event_date(), "event")

    def test_today_button_reapplies_highlight_after_month_switch(self):
        # 先切到下个月（触发真实切月回调，把 self._highlight 刷成下月事件=空）
        self.mw.cal.next_month()
        self.assertEqual(self.mw.cal.get_year_month()[1], (datetime.date.today().month % 12) + 1)
        # 此时若在别的月份，事件日期不在视图内，无断言意义；重点在下面点“今天”后

        # 点“今天”跳回当月
        self.mw._show_today()

        # 回到当月后，事件日期必须重新获得事件高亮（1.1.18 bug 修复前会失败）
        self.assertEqual(self._event_style_of_event_date(), "event")
        # 非事件日期不应被误标
        other = datetime.date.today().replace(day=20)
        if other != self.event_date:
            self.assertEqual(self.mw.cal._cell_style_for(other), "day")


if __name__ == "__main__":
    unittest.main()
