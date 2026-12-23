"""时间选择：数字下拉选择小时与分钟（替代原 canvas 时钟盘）。

小时 00-23、分钟 00-59 两个只读下拉框，实时预览 HH:MM，带「现在/确定/取消」。
以模态 Toplevel 工作，show() 返回 "HH:MM" 字符串，取消返回 None。
"""
from __future__ import annotations

import datetime

import tkinter as tk
from tkinter import ttk

from ui.theme import FONT_NORMAL, FONT_TITLE, center_on_parent

_HOURS = [f"{h:02d}" for h in range(24)]
_MINUTES = [f"{m:02d}" for m in range(60)]


class TimePicker:
    """弹出式时间数字选择器。"""

    def __init__(self, parent, initial: datetime.time | None = None):
        self.parent = parent
        self.initial = initial or datetime.time(9, 0)
        self.result: str | None = None  # 形如 "HH:MM"

    def show(self) -> str | None:
        self.win = tk.Toplevel(self.parent)
        self.win.title("选择时间")
        self.win.transient(self.parent)
        self.win.grab_set()
        self.win.resizable(False, False)

        f = ttk.Frame(self.win, padding=16)
        f.pack(fill="both", expand=True)

        ttk.Label(f, text="小时", font=FONT_NORMAL).grid(row=0, column=0, padx=8)
        ttk.Label(f, text="分钟", font=FONT_NORMAL).grid(row=0, column=1, padx=8)

        self.var_h = tk.StringVar(value=f"{self.initial.hour:02d}")
        self.var_m = tk.StringVar(value=f"{self.initial.minute:02d}")
        self.cb_h = ttk.Combobox(
            f, values=_HOURS, textvariable=self.var_h, width=6, state="readonly"
        )
        self.cb_h.grid(row=1, column=0, padx=8, pady=6)
        self.cb_m = ttk.Combobox(
            f, values=_MINUTES, textvariable=self.var_m, width=6, state="readonly"
        )
        self.cb_m.grid(row=1, column=1, padx=8, pady=6)

        self._preview = ttk.Label(f, text="", font=FONT_TITLE)
        self._preview.grid(row=2, column=0, columnspan=2, pady=10)
        self._update_preview()
        self.cb_h.bind("<<ComboboxSelected>>", lambda e: self._update_preview())
        self.cb_m.bind("<<ComboboxSelected>>", lambda e: self._update_preview())

        btns = ttk.Frame(f)
        btns.grid(row=3, column=0, columnspan=2, pady=6)
        ttk.Button(btns, text="现在", width=8, command=self._on_now).pack(side="left", padx=4)
        ttk.Button(btns, text="确定", width=8, command=self._on_ok).pack(side="left", padx=4)
        ttk.Button(btns, text="取消", width=8, command=self._on_cancel).pack(side="left", padx=4)

        # 居中显示在父窗口（事件对话框）之上，避免落在屏幕左上角
        center_on_parent(self.win, self.parent)

        self.win.wait_window(self.win)
        return self.result

    def _update_preview(self):
        self._preview.config(text=f"{self.var_h.get()}:{self.var_m.get()}")

    def _on_now(self):
        n = datetime.datetime.now().time()
        self.var_h.set(f"{n.hour:02d}")
        self.var_m.set(f"{n.minute:02d}")
        self._update_preview()

    def _on_ok(self):
        self.result = f"{self.var_h.get()}:{self.var_m.get()}"
        self.win.destroy()

    def _on_cancel(self):
        self.result = None
        self.win.destroy()
