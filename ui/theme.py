"""商务风统一主题：字体、配色、ttk 样式集中管理。

在 main.py 启动早期调用 `apply_theme(root, mode)` 让全局 UI 生效。
所有 UI 模块统一引用本文件的字体常量，避免硬编码字号导致风格不一致。

1.3.0：新增浅色/深色双调色板。`COLOR_*` 模块常量保留为**浅色**值（既有多处
import 不受影响）；需要跟随主题的控件改用 `palette()` 取当前配色。
深色模式的可读性用 `contrast_ratio()` 做自动断言（无截图能力时的替代验证）。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# ---- 字体（整体小一号，商务紧凑）----
FONT_NORMAL = ("Microsoft YaHei", 9)
FONT_BOLD = ("Microsoft YaHei", 9, "bold")
FONT_TITLE = ("Microsoft YaHei", 11, "bold")
FONT_SECTION = ("Microsoft YaHei", 10, "bold")
FONT_LIST = ("Microsoft YaHei", 9)

# 日历日期数字：显著放大（约正文 9pt 的 2 倍，原 24pt/小一，按字号降 2 级到 18pt/小二）
FONT_DAY = ("Microsoft YaHei", 18, "bold")
# 右侧详情栏：字体放大（原 18pt/小二，按字号降 2 级到 15pt/小三）
FONT_DETAIL = ("Microsoft YaHei", 15)
FONT_DETAIL_TITLE = ("Microsoft YaHei", 15, "bold")

# ---- 商务配色（克制蓝灰）----
COLOR_BG = "#F4F6F9"        # 主背景：浅灰蓝
COLOR_PANEL = "#FFFFFF"     # 面板/卡片：白
COLOR_PRIMARY = "#2F5496"   # 主色：商务深蓝
COLOR_ACCENT = "#4472C4"    # 强调：中蓝
COLOR_TEXT = "#222222"      # 正文
COLOR_MUTED = "#666666"     # 次要文字
COLOR_LINE = "#D9DEE7"      # 分隔线/边框
COLOR_TODAY = "#FFF3CD"     # 今天高亮底
COLOR_EVENT = "#E8F0FE"     # 有事件日期高亮底
COLOR_EVENT_HOVER = "#D6E4FB"

# 工具栏分组按钮专用商务色（与主操作按钮深蓝区分）
COLOR_NOTE = "#548235"        # 便签/新建便签：商务绿
COLOR_NOTE_HOVER = "#6A9E46"
COLOR_NOTE_BORDER = "#3F5E25"
COLOR_TOOL = "#5F6B7A"        # 设置/关于/最小化到托盘：石板灰蓝
COLOR_TOOL_HOVER = "#738498"
COLOR_TOOL_BORDER = "#49535F"

# 1.3.0 双调色板。key 与旧常量一一对应，新增的 key 供控件直接取色。
LIGHT_PALETTE = {
    "bg": COLOR_BG, "panel": COLOR_PANEL, "primary": COLOR_PRIMARY,
    "accent": COLOR_ACCENT, "text": COLOR_TEXT, "muted": COLOR_MUTED,
    "line": COLOR_LINE, "today": COLOR_TODAY, "event": COLOR_EVENT,
    "event_hover": COLOR_EVENT_HOVER, "today_hover": "#FFE7A3",
    "on_primary": "#FFFFFF",
    "note": COLOR_NOTE, "note_hover": COLOR_NOTE_HOVER, "note_border": COLOR_NOTE_BORDER,
    "tool": COLOR_TOOL, "tool_hover": COLOR_TOOL_HOVER, "tool_border": COLOR_TOOL_BORDER,
    # 2.0.5 识别日程专用色（紫）：与蓝（日程）/ 绿（便签）/ 灰蓝（工具）区分
    "recognize": "#6B4FA0", "recognize_hover": "#7E5FB5", "recognize_border": "#4E3880",
    # 2.0.16 使用提示专用色（琥珀橙）：与蓝/紫/绿/灰蓝四组区分
    "hint": "#A85400", "hint_hover": "#BE6412", "hint_border": "#7A3D00",
    "snooze_row": "#FFF4D6",
}

# 深色：低亮度中性灰 + 提亮蓝，正文/背景对比度 ≥ 4.5:1（测试里断言）
DARK_PALETTE = {
    "bg": "#1F2226", "panel": "#2A2E33", "primary": "#3B6FD4",
    "accent": "#4C82E0", "text": "#E8EAED", "muted": "#A6ADB6",
    "line": "#3A3F45", "today": "#5A4A1C", "event": "#26364D",
    "event_hover": "#2F4460", "today_hover": "#6B5722",
    "on_primary": "#FFFFFF",
    "note": "#47702F", "note_hover": "#58873B", "note_border": "#324F22",
    "tool": "#4A525C", "tool_hover": "#5A636E", "tool_border": "#343B44",
    "recognize": "#8B6EC9", "recognize_hover": "#9C82D6", "recognize_border": "#6A52A0",
    "hint": "#B45309", "hint_hover": "#C96513", "hint_border": "#7C3A06",
    "snooze_row": "#4A3F1E",
}

PALETTES = {"light": LIGHT_PALETTE, "dark": DARK_PALETTE}
_ACTIVE_MODE = "light"


def palette(mode: str | None = None) -> dict:
    """返回当前（或指定）主题的配色字典。"""
    return PALETTES.get(mode or _ACTIVE_MODE, LIGHT_PALETTE)


def resolve_theme_mode(setting: str) -> str:
    """解析主题设置。

    1.3.1：`auto` 不再跟随 Windows 深色（用户实测深色观感不佳），一律浅色；
    只有设置里显式写 "dark" 才启用深色（当前 UI 已不提供该入口，保留给高级用户）。
    """
    # 一律浅色：彻底避免历史库残留的 "auto"/"dark" 把界面锁死在深色（无入口可改回）
    return "light"


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 相对对比度（1~21）。用于深色配色可读性的自动断言。"""

    def _lum(color: str) -> float:
        h = color.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

        def _f(c: float) -> float:
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        return 0.2126 * _f(r) + 0.7152 * _f(g) + 0.0722 * _f(b)

    l1, l2 = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def apply_theme(root: tk.Tk, mode: str = "light") -> str:
    """应用主题（light/dark），返回实际生效的模式。"""
    global _ACTIVE_MODE
    mode = mode if mode in PALETTES else "light"
    _ACTIVE_MODE = mode
    p = PALETTES[mode]
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:  # noqa: BLE001
        pass

    # 全局基础
    style.configure(".", font=FONT_NORMAL, background=p["bg"], foreground=p["text"])
    style.configure("TLabel", background=p["bg"], foreground=p["text"])
    style.configure("TFrame", background=p["bg"])
    style.configure("TPanedwindow", background=p["bg"])
    style.configure("TLabelframe", background=p["bg"], bordercolor=p["line"])
    style.configure("TNotebook", background=p["bg"])
    style.configure("TNotebook.Tab", font=FONT_NORMAL, background=p["bg"], foreground=p["text"])

    # 主按钮：主色底白字 + 同色系深边框
    style.configure(
        "TButton", font=FONT_NORMAL, background=p["primary"], foreground=p["on_primary"],
        borderwidth=1, bordercolor=p["primary"], relief="raised", padding=(2, 5),
    )
    style.map(
        "TButton",
        background=[("active", p["accent"]), ("pressed", p["primary"])],
        foreground=[("disabled", p["muted"])],
    )

    # 工具栏分组样式：便签类 / 工具类
    style.configure(
        "Note.TButton", font=FONT_NORMAL, background=p["note"], foreground=p["on_primary"],
        borderwidth=1, bordercolor=p["note_border"], relief="raised", padding=(2, 5),
    )
    style.map(
        "Note.TButton",
        background=[("active", p["note_hover"]), ("pressed", p["note"])],
        foreground=[("disabled", p["muted"])],
    )
    style.configure(
        "Tool.TButton", font=FONT_NORMAL, background=p["tool"], foreground=p["on_primary"],
        borderwidth=1, bordercolor=p["tool_border"], relief="raised", padding=(2, 5),
    )
    style.map(
        "Tool.TButton",
        background=[("active", p["tool_hover"]), ("pressed", p["tool"])],
        foreground=[("disabled", p["muted"])],
    )

    # 2.0.5 识别日程：紫调专用样式（与主按钮蓝、便签绿、工具灰蓝区分）
    style.configure(
        "Recognize.TButton", font=FONT_NORMAL, background=p["recognize"],
        foreground=p["on_primary"], borderwidth=1, bordercolor=p["recognize_border"],
        relief="raised", padding=(2, 5),
    )
    style.map(
        "Recognize.TButton",
        background=[("active", p["recognize_hover"]), ("pressed", p["recognize"])],
        foreground=[("disabled", p["muted"])],
    )

    # 2.0.16 使用提示：琥珀橙专用样式（与蓝/紫/绿/灰蓝区分）
    style.configure(
        "Hint.TButton", font=FONT_NORMAL, background=p["hint"],
        foreground=p["on_primary"], borderwidth=1, bordercolor=p["hint_border"],
        relief="raised", padding=(2, 5),
    )
    style.map(
        "Hint.TButton",
        background=[("active", p["hint_hover"]), ("pressed", p["hint"])],
        foreground=[("disabled", p["muted"])],
    )

    style.configure("TCheckbutton", background=p["bg"], foreground=p["text"],
                    indicatorsize=20, padding=(2, 2))
    style.configure("TRadiobutton", background=p["bg"], foreground=p["text"],
                    indicatorsize=20, padding=(2, 2))
    style.configure("TEntry", font=FONT_NORMAL, fieldbackground=p["panel"], bordercolor=p["line"])
    style.configure("TCombobox", font=FONT_NORMAL, fieldbackground=p["panel"])

    # 月历日期按钮三类样式（普通 / 有事件 / 今天）
    style.configure(
        "CalDay.TButton", font=FONT_DAY, background=p["panel"], foreground=p["text"],
        borderwidth=1, relief="solid", padding=(1, 0),
    )
    style.map("CalDay.TButton", background=[("active", p["event"])])
    style.configure(
        "CalEvent.TButton", font=FONT_DAY, background=p["event"],
        foreground=(p["primary"] if mode == "light" else "#9EC1FF"),
        borderwidth=1, relief="solid", padding=(1, 0),
    )
    style.map("CalEvent.TButton", background=[("active", p["event_hover"])])
    style.configure(
        "CalToday.TButton", font=FONT_DAY, background=p["today"], foreground=p["text"],
        borderwidth=1, relief="solid", padding=(1, 0),
    )
    style.map("CalToday.TButton", background=[("active", p["today_hover"])])

    # 月历翻页导航按钮
    style.configure(
        "CalNav.TButton", font=FONT_NORMAL, background=p["primary"], foreground=p["on_primary"],
        borderwidth=1, bordercolor=p["primary"], relief="raised", padding=(1, 1),
    )

    # 非 ttk 组件（Listbox / Text / Toplevel）经 option_add 统一
    root.option_add("*Listbox.font", FONT_LIST)
    root.option_add("*Listbox.background", p["panel"])
    root.option_add("*Listbox.foreground", p["text"])
    root.option_add("*Listbox.selectBackground", p["accent"])
    root.option_add("*Listbox.selectForeground", p["on_primary"])
    root.option_add("*Text.font", FONT_NORMAL)
    root.option_add("*Text.background", p["panel"])
    root.option_add("*Text.foreground", p["text"])
    root.option_add("*Toplevel.background", p["bg"])
    root.configure(background=p["bg"])
    return mode


def apply_business_theme(root: tk.Tk) -> None:
    """兼容旧调用：应用浅色商务主题。"""
    apply_theme(root, "light")


def center_on_parent(win, parent):
    """将子窗口 win 居中显示在父窗口 parent 之上。

    parent 不可用时（如父窗口已最小化/隐藏导致尺寸为 0）退化为屏幕居中。

    始终按内容自然请求尺寸（winfo_reqwidth/reqheight）决定窗口大小：弹窗不写死
    geometry，否则无法随高 DPI 缩放自适应、把内容压扁或裁切。对 geometry 同时设
    "尺寸+位置"，避免 Windows 下只设位置被忽略而回落左上角。
    """
    win.update_idletasks()
    # 始终按内容自然请求尺寸决定窗口大小：弹窗不应写死固定 geometry，
    # 否则窗口无法随高 DPI 缩放自适应，会把日历/文字等内容压扁或裁切。
    w = win.winfo_reqwidth()
    h = win.winfo_reqheight()
    if w <= 1:
        w = win.winfo_width()
    if h <= 1:
        h = win.winfo_height()
    try:
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
    except Exception:  # noqa: BLE001
        pw = ph = px = py = 0
    if pw <= 1 or ph <= 1:
        # 退化到屏幕居中
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
    else:
        # 多显示器：副屏物理坐标可能为负（如 -1920），不能 max(0) 否则弹窗被拉到
        # 主屏左上角。保留负坐标，但限制在 ±一个屏幕尺寸内（防止父窗口完全出屏时
        # 弹窗丢到不可见区域）。
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = max(-(sw - w), min(px + (pw - w) // 2, sw - w))
        y = max(-(sh - h), min(py + (ph - h) // 2, sh - h))
    # 同时设尺寸+位置，避免 Windows 下只设位置被忽略
    win.geometry(f"{w}x{h}+{x}+{y}")
