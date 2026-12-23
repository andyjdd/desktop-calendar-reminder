"""关于本程序：版本信息 + 简介弹窗。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from config import APP_NAME, VERSION
from ui.help_dialog import show_help
from ui.theme import FONT_TITLE, FONT_NORMAL, center_on_parent


def show_about(parent: tk.Tk | tk.Toplevel):
    """弹出一个非阻塞的「关于」窗口。"""
    win = tk.Toplevel(parent)
    win.title(f"关于 {APP_NAME}")
    win.transient(parent)
    win.resizable(False, False)
    # 创建后立即隐藏，完成构建+居中后再显示，避免 Toplevel 以默认位置 (0,0) 闪现
    win.withdraw()

    f = ttk.Frame(win, padding=18)
    f.pack(fill="both", expand=True)

    ttk.Label(f, text=APP_NAME, font=FONT_TITLE).pack(anchor="center", pady=(0, 4))
    ttk.Label(f, text=f"版本 {VERSION}", font=FONT_NORMAL).pack(anchor="center", pady=(0, 12))

    intro = (
        "一个本地运行的 Windows 桌面日历与闹钟提醒程序。\n"
        "支持日程增删改、指定时间闹钟、月历视图、\n"
        "每日/每周/每月重复提醒、系统托盘常驻与开机自启；\n"
        "可复制或拖入会议通知自动识别日程（纯本地，不联网）。\n"
        "所有数据仅存储于本机，不上传任何服务器。"
    )
    ttk.Label(f, text=intro, font=FONT_NORMAL, justify="center", wraplength=340).pack(
        anchor="center", pady=(0, 12)
    )

    ttk.Label(
        f, text="此软件为姜栋开发的测试版，有问题请与我联系。",
        font=FONT_NORMAL, justify="center", wraplength=340,
    ).pack(anchor="center", pady=(0, 12))

    ttk.Label(f, text="© 2026 本地单机版", font=FONT_NORMAL).pack(anchor="center")

    btns = ttk.Frame(f)
    btns.pack(anchor="center", pady=(12, 0))
    ttk.Button(btns, text="使用说明", command=lambda: show_help(win)).pack(
        side="left", padx=4
    )
    ttk.Button(btns, text="确定", command=win.destroy).pack(side="left", padx=4)
    win.bind("<Return>", lambda e: win.destroy())
    # 关于窗口此前从未居中：Toplevel 默认出现在屏幕左上角（用户报"跑到角落"）
    center_on_parent(win, parent)
    win.deiconify()  # 定位完成后再显示
    win.focus_set()
