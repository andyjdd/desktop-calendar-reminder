"""今日错过提醒面板：非模态汇总，单窗不刷屏。

引擎在启动（程序未运行）或系统休眠/睡眠恢复后发现「今天本应响却没响」的
事件，回调主窗口 show_missed_today 打开/追加本面板。仅列今天的发生点，
并标注原因为「未开机 / 系统休眠·睡眠导致」。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui.theme import center_on_parent, FONT_TITLE, FONT_NORMAL


class MissedDialog:
    """单个「今日错过提醒」面板，可多次追加条目。"""

    def __init__(self, parent, on_remind=None):
        self.parent = parent
        self.win = None
        self._list = None
        # 1.3.0：「提醒我一次」回调（由主窗口注入 engine.remind_missed）
        self.on_remind = on_remind
        self._items: list = []

    def show(self, items):
        """items: list[(Event, datetime)]。空则忽略。"""
        if not items:
            return
        if self.win is None or not self.win.winfo_exists():
            self._build()
        self._items.extend(items)
        for e, occ in items:
            text = (
                f"{occ.strftime('%H:%M')}  {e.title}"
                f"    （未开机 / 系统休眠·睡眠导致）"
            )
            ttk.Label(self._list, text=text, font=FONT_NORMAL, anchor="w").pack(
                fill="x", padx=6, pady=2
            )
        # 追加条目后内容尺寸变化：重新居中，避免首帧按空内容定位而偏移/落角
        center_on_parent(self.win, self.parent)
        self.win.lift()
        self.win.attributes("-topmost", True)
        self.win.after(50, lambda: self.win.attributes("-topmost", False))

    def _build(self):
        self.win = tk.Toplevel(self.parent)
        self.win.title("今日错过提醒")
        self.win.transient(self.parent)
        self.win.resizable(False, False)
        # 创建后立即隐藏：Toplevel 默认显示在 (0,0)，完成构建+居中后再显示，避免落角/闪现
        self.win.withdraw()
        f = ttk.Frame(self.win, padding=10)
        f.pack(fill="both", expand=True)
        ttk.Label(
            f,
            text="以下提醒因程序未运行 / 系统休眠·睡眠而错过：",
            font=FONT_TITLE,
        ).pack(anchor="w", pady=(0, 6))
        # 滚动容器：条目多时不撑爆窗口
        canvas = tk.Canvas(f, height=200, borderwidth=0, highlightthickness=0)
        scroll = ttk.Scrollbar(f, orient="vertical", command=canvas.yview)
        self._list = ttk.Frame(canvas)
        self._list.bind(
            "<Configure>",
            lambda ev: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=self._list, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        btns = ttk.Frame(f)
        btns.pack(pady=(8, 0))
        ttk.Button(btns, text="提醒我一次", command=self._remind).pack(side="left", padx=4)
        ttk.Button(btns, text="知道了", command=self._close).pack(side="left", padx=4)
        center_on_parent(self.win, self.parent)
        self.win.deiconify()  # 定位完成后再显示

    def _remind(self):
        """把当前清单补响一次：提交给引擎，然后关闭面板避免与通知重复。"""
        if self.on_remind is None or not self._items:
            return
        try:
            self.on_remind(list(self._items))
        except Exception:  # noqa: BLE001
            pass
        self._items = []
        self._close()

    def _close(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self.win = None
        self._list = None
