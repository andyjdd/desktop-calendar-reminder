"""日期选择盘：弹出的月历，点选日期即确定。

复用 ui.calendar_view.MonthCalendar 渲染当月网格，支持切换月份与回到今天。
以模态 Toplevel 形式工作，show() 返回选中的 datetime.date，取消则返回 None。
"""
from __future__ import annotations

import datetime

import tkinter as tk
from tkinter import ttk

from ui.calendar_view import MonthCalendar


class DatePicker:
    """弹出式日期选择盘。"""

    def __init__(self, parent, initial: datetime.date | None = None):
        self.parent = parent
        self.initial = initial or datetime.date.today()
        self.result: datetime.date | None = None

    def show(self) -> datetime.date | None:
        today = datetime.date.today()
        self.win = tk.Toplevel(self.parent)
        self.win.title("选择日期")
        self.win.transient(self.parent)
        self.win.grab_set()
        self.win.resizable(False, False)

        # 顶部信息条：显示"今天"按钮与当前选中的日期
        top = ttk.Frame(self.win, padding=6)
        top.pack(fill="x")
        ttk.Button(
            top, text="今天", width=6,
            command=lambda: self.cal.render(today.year, today.month),
        ).pack(side="left")
        self._info = ttk.Label(top, text=self.initial.isoformat())
        self._info.pack(side="right")

        # 月历组件：点选日期即确认
        self.cal = MonthCalendar(self.win, on_day_click=self._on_pick, day_font_size=9)
        self.cal.pack(fill="both", expand=True, padx=6, pady=6)
        self.cal.render(self.initial.year, self.initial.month)

        # 锁定固定尺寸并居中于父窗口之上：宽 350（较 280 增加四分之一）、高 560（较前版正方形翻倍），
        # 日期数字已缩至 9pt（约为正文日历 18pt 的一半），加宽加高给月历网格与按钮更充裕空间。
        _WIDTH = 350
        _HEIGHT = 560
        try:
            pw = self.parent.winfo_width()
            ph = self.parent.winfo_height()
            px = self.parent.winfo_rootx()
            py = self.parent.winfo_rooty()
            # 多显示器：副屏坐标为负，保留负坐标（±一个屏幕尺寸内夹取），
            # 否则弹窗会被 max(0) 拉到主屏左上角（C1）
            sw = self.win.winfo_screenwidth()
            sh = self.win.winfo_screenheight()
            x = max(-(sw - _WIDTH), min(px + (pw - _WIDTH) // 2, sw - _WIDTH))
            y = max(-(sh - _HEIGHT), min(py + (ph - _HEIGHT) // 2, sh - _HEIGHT))
        except Exception:  # noqa: BLE001
            x = (self.win.winfo_screenwidth() - _WIDTH) // 2
            y = (self.win.winfo_screenheight() - _HEIGHT) // 2
        self.win.geometry(f"{_WIDTH}x{_HEIGHT}+{x}+{y}")

        self.win.wait_window(self.win)
        return self.result

    def _on_pick(self, d: datetime.date):
        self.result = d
        self.win.destroy()
