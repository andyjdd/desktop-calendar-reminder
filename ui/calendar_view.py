"""月历视图：Canvas 自绘（1.2.10 重构）。

背景
----
旧实现用 7×6=42 个 ttk.Button + 全局样式配置，导致两个长期问题：
1. 切换月份时 render() 逐个 destroy+create 按钮 → 明显闪动；
2. 拖动窗口时 42 个控件的 grid 布局 + 样式重绘全量重算 → 卡顿（1.2.8/1.2.9
   去抖只能推迟、不能消除固有成本）。

重构为 **单个 Canvas 自绘**：切月只是 delete+重画（不销毁控件 → 无闪动），
resize 只需一次重画（无布局重算 → 不卡）。字号自适应 = 换字体重画，不再触碰
全局 ttk 样式（天然消除"日期盘污染主日历字号"的样式隔离问题）。

对外接口保持不变：render / set_highlight / set_today_callback /
set_month_change_callback / prev_month / next_month / get_year_month /
on_day_click / on_day_double_click / day_font_size，DatePicker 与主窗口均无需改动。
"""
from __future__ import annotations

import calendar
import datetime

import tkinter as tk
from tkinter import ttk

from ui.theme import (
    FONT_TITLE,
    COLOR_PANEL,
    COLOR_EVENT,
    COLOR_TODAY,
    COLOR_TEXT,
    COLOR_MUTED,
    COLOR_PRIMARY,
    COLOR_LINE,
)


WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"]

_COLS = 7
_ROWS = 6
# 网格线：加粗加深，让日期格子边界清晰可见
_GRID_OUTLINE = "#9AA3B2"
_GRID_WIDTH = 2
# 选中格样式：明显边框 + 浅绿底（浅蓝与事件高亮 #E8F0FE 重色，改浅绿区分）
_SELECT_FILL = "#DDF3D4"


class MonthCalendar(ttk.Frame):
    def __init__(self, master, on_day_click=None, on_day_double_click=None,
                 day_font_size=None, **kw):
        super().__init__(master, **kw)
        self._on_day_click = on_day_click
        self._on_day_double_click = on_day_double_click
        # day_font_size 固定时（日期选择盘传 9pt），日期数字锁定该字号不再随宽度自适应。
        self._day_font_size = day_font_size
        self._today_cb = None
        self._on_month_change = None
        self._year = 0
        self._month = 0
        self._highlight: set[datetime.date] = set()
        # 当前选中的日期（点击反馈：明显高亮该格）
        self._selected: datetime.date | None = None
        # 当前渲染的日期网格（42 个 date，含相邻月灰显日）
        self._grid: list[datetime.date] = []
        # 自适应去抖 + 档位缓存（拖动窗口时 <Configure> 每帧触发，250ms 后执行一次重画）
        self._adapt_after_id = None
        self._cur_sizes: tuple | None = None
        self._build()

    # ---------- 构建 ----------
    def _build(self):
        # 标题行
        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew")
        self._title = ttk.Label(head, text="", font=FONT_TITLE)
        self._title.pack(side="left", padx=4)
        nav = ttk.Frame(head)
        nav.pack(side="right")
        ttk.Button(nav, text="<", width=2, command=self.prev_month).pack(side="left")
        ttk.Button(nav, text="今天", width=4, command=self._on_today).pack(side="left", padx=2)
        ttk.Button(nav, text=">", width=2, command=self.next_month).pack(side="left")

        # 星期表头
        wh = ttk.Frame(self)
        wh.grid(row=1, column=0, sticky="ew")
        for c, wd in enumerate(WEEKDAYS):
            ttk.Label(wh, text=wd, anchor="center").grid(row=0, column=c, sticky="nsew")
            wh.columnconfigure(c, weight=1)

        # 日期画布（占满剩余空间）
        self._canvas = tk.Canvas(self, bg=COLOR_PANEL, highlightthickness=0)
        self._canvas.grid(row=2, column=0, sticky="nsew")
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._canvas.bind("<Button-1>", self._on_click)
        self._canvas.bind("<Double-1>", self._on_double_click)
        # 拖动窗口时每帧触发：250ms 长去抖，只在松手后重画一次（resize 抑制）
        self.bind("<Configure>", lambda e: self._schedule_adapt())

    # ---------- 渲染 ----------
    def render(self, year: int, month: int):
        self._year, self._month = year, month
        self._title.config(text=f"{year} 年 {month} 月")
        weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)  # 周一为首列
        self._grid = [d for week in weeks for d in week]
        # 先强制完成一次布局，让 canvas 拿到真实尺寸后立即绘制（否则要等 <Configure>
        # 事件才画，首次显示会有一段空白）。
        try:
            self.update_idletasks()
        except Exception:  # noqa: BLE001
            pass
        self._adapt()

    def _draw(self):
        """把 42 天画到 Canvas（delete+重画，不销毁任何控件）。"""
        c = self._canvas
        if c is None:
            return
        cw, ch = c.winfo_width(), c.winfo_height()
        if cw <= 1 or ch <= 1:
            # 窗口尚未布局（首次渲染/刚显示）：50ms 后补画一次，避免长空白。
            # 拖动 resize 时画布尺寸正常（>1），此分支不触发，250ms 抑制仍生效。
            if not getattr(self, "_pending_draw", False):
                self._pending_draw = True
                self.after(50, self._flush_draw)
            return
        self._pending_draw = False
        c.delete("all")
        cell_w = cw / _COLS
        cell_h = ch / _ROWS
        today = datetime.date.today()
        day_size = self._cur_sizes[0] if self._cur_sizes else self._default_day_size(cw)[0]
        font = ("Microsoft YaHei", day_size, "bold")
        for idx, d in enumerate(self._grid):
            col, row = idx % _COLS, idx // _COLS
            x0, y0 = col * cell_w, row * cell_h
            in_month = d.year == self._year and d.month == self._month
            # 选中格最优先：明显边框 + 浅蓝底（点击反馈）
            if d == self._selected and in_month:
                fill, fg = _SELECT_FILL, COLOR_PRIMARY
                outline, ow = COLOR_PRIMARY, _GRID_WIDTH + 1
            elif d == today and in_month:
                fill, fg = COLOR_TODAY, COLOR_TEXT
                outline, ow = _GRID_OUTLINE, _GRID_WIDTH
            elif in_month and d in self._highlight:
                fill, fg = COLOR_EVENT, COLOR_PRIMARY
                outline, ow = _GRID_OUTLINE, _GRID_WIDTH
            else:
                fill, fg = COLOR_PANEL, (COLOR_TEXT if in_month else COLOR_MUTED)
                outline, ow = _GRID_OUTLINE, _GRID_WIDTH
            c.create_rectangle(
                x0, y0, x0 + cell_w, y0 + cell_h,
                fill=fill, outline=outline, width=ow,
            )
            c.create_text(
                x0 + cell_w / 2, y0 + cell_h / 2,
                text=str(d.day), font=font, fill=fg,
            )

    def _flush_draw(self):
        self._pending_draw = False
        self._draw()

    # ---------- 样式判定（纯逻辑，供测试与绘制共用） ----------
    def _cell_style_for(self, d: datetime.date) -> str:
        """返回某日期格子的样式类别：'selected' / 'today' / 'event' / 'day' / 'faded'（月外灰显）。"""
        in_month = d.year == self._year and d.month == self._month
        if not in_month:
            return "faded"
        if d == self._selected:
            return "selected"
        if d == datetime.date.today():
            return "today"
        if d in self._highlight:
            return "event"
        return "day"

    # ---------- 交互 ----------
    def _hit_date(self, x: int, y: int) -> datetime.date | None:
        cw, ch = self._canvas.winfo_width(), self._canvas.winfo_height()
        if cw <= 1 or ch <= 1:
            return None
        col = int(x // (cw / _COLS))
        row = int(y // (ch / _ROWS))
        idx = row * _COLS + col
        if 0 <= idx < len(self._grid):
            d = self._grid[idx]
            # 月外日期不可点（与原 ttk 按钮 disabled 行为一致）
            if d.year == self._year and d.month == self._month:
                return d
        return None

    def _on_click(self, ev):
        d = self._hit_date(ev.x, ev.y)
        if d is None:
            return
        self._selected = d  # 点击反馈：高亮选中格
        self._draw()
        if self._on_day_click:
            self._on_day_click(d)

    def _on_double_click(self, ev):
        d = self._hit_date(ev.x, ev.y)
        if d is not None and self._on_day_double_click:
            self._on_day_double_click(d)

    # ---------- 对外 API（接口不变） ----------
    def set_today_callback(self, cb):
        self._today_cb = cb

    def set_month_change_callback(self, cb):
        self._on_month_change = cb

    def set_highlight(self, dates):
        self._highlight = set(dates)
        self._draw()

    def _on_today(self):
        if self._today_cb:
            self._today_cb()

    def _fire_month_change(self):
        if self._on_month_change:
            self._on_month_change()

    def prev_month(self):
        y, m = self._year - (self._month == 1), (self._month - 2) % 12 + 1
        self.render(y, m)
        self._fire_month_change()

    def next_month(self):
        y, m = self._year + self._month // 12, self._month % 12 + 1
        self.render(y, m)
        self._fire_month_change()

    def get_year_month(self):
        return self._year, self._month

    # ---------- 字号自适应 ----------
    def _default_day_size(self, w: int) -> tuple[int, int, int]:
        """按宽度选择字号档位 (day, title, nav)。传入 day_font_size 则锁定。"""
        if self._day_font_size is not None:
            return self._day_font_size, 11, 9
        if w < 200:
            return 9, 8, 8
        if w < 340:
            return 13, 10, 9
        return 18, 11, 9

    def _schedule_adapt(self):
        """resize 抑制：拖动窗口期间跳过重画，松手 250ms 后执行一次。"""
        if self._adapt_after_id is not None:
            try:
                self.after_cancel(self._adapt_after_id)
            except Exception:  # noqa: BLE001
                pass
        self._adapt_after_id = self.after(250, self._do_adapt)

    def _do_adapt(self):
        self._adapt_after_id = None
        self._adapt()

    def _adapt(self):
        """按当前宽度选字号档位并重画。

        注意：Canvas 不会像 ttk 按钮那样随容器自动布局，**每次尺寸变化都必须重画**
        （格子坐标用绝对像素）。若"档位未变就跳过"，窗口 resize 后日历仍按旧尺寸
        绘制、被拉伸/裁剪——"放大缩小日历不跟着缩放、缩小被挤没"的根因。
        档位未变时只省掉 title 字体重设，_draw 仍要执行。
        """
        try:
            w = self.winfo_width()
        except Exception:  # noqa: BLE001
            return
        if w <= 0:
            return
        sizes = self._default_day_size(w)
        if sizes != self._cur_sizes:
            self._cur_sizes = sizes
            try:
                self._title.config(font=("Microsoft YaHei", sizes[1], "bold"))
            except Exception:  # noqa: BLE001
                pass
        self._draw()
