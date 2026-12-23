"""Windows 风格右键菜单（剪切 / 复制 / 粘贴 / 全选），供 Text / Entry 复用。

2.0.10：不再使用 `tk.Menu.tk_popup` —— Windows 下它走 Win32 `TrackPopupMenu`，
会**模态阻塞 Tk 事件循环**（2.0.7 的日程右键菜单已因此卡死主线程，fault.log 实证）。
改为自定义非阻塞 `Toplevel` 菜单：点击外部 / Esc / 选中动作后自动关闭。

注意：Tk 8.6 的 Text/Entry 默认只有 Ctrl+C/V/X，没有右键菜单；且右键粘贴不会
触发 `<KeyRelease>`，便签这类「按键即保存」的控件会漏存——所以提供 on_change，
剪切 / 粘贴后主动通知调用方保存。
"""
from __future__ import annotations

import tkinter as tk

from ui.theme import FONT_NORMAL, palette

# 菜单项顺序 = invoke(index) 的 index
CUT, COPY, PASTE, SELECT_ALL = 0, 1, 2, 3
_LABELS = ("剪切", "复制", "粘贴", "全选")


def _generate(widget, sequence: str) -> bool:
    try:
        widget.event_generate(sequence)
        return True
    except tk.TclError:
        return False


def _select_all(widget) -> None:
    try:
        if isinstance(widget, tk.Text):
            widget.tag_add("sel", "1.0", "end-1c")
            widget.mark_set("insert", "end-1c")
        else:
            widget.selection_range(0, "end")
            widget.icursor("end")
        widget.focus_set()
    except tk.TclError:
        pass


class TextMenu:
    """自定义右键菜单控制器（非阻塞）。"""

    def __init__(self, widget, on_change=None):
        self.widget = widget
        self.on_change = on_change
        self.win = None
        self._top_bind = None

    # ---------- 弹出 / 关闭 ----------
    def popup(self, x_root: int, y_root: int, x: int | None = None,
              y: int | None = None) -> None:
        # 右键落在哪儿，光标就放到哪儿（仅 Text 有 insert）
        if isinstance(self.widget, tk.Text) and x is not None and y is not None:
            try:
                self.widget.mark_set("insert", self.widget.index(f"@{x},{y}"))
            except tk.TclError:
                pass
        self.close()
        top = self.widget.winfo_toplevel()
        p = palette()
        win = tk.Toplevel(top)
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        frame = tk.Frame(win, bg=p["panel"], highlightbackground=p["line"],
                         highlightthickness=1)
        frame.pack()

        def _make(index: int, label: str):
            btn = tk.Button(
                frame, text=label, font=FONT_NORMAL, bd=0, relief="flat",
                bg=p["panel"], fg=p["text"], activebackground=p["event"],
                activeforeground=p["text"], cursor="hand2", anchor="w",
                width=6, padx=10, pady=5,
                command=lambda: self._click(index),
            )
            btn.pack(fill="x")
            btn.bind("<Enter>", lambda ev, w=btn: w.config(bg=p["event"]))
            btn.bind("<Leave>", lambda ev, w=btn: w.config(bg=p["panel"]))

        _make(CUT, "剪切")
        _make(COPY, "复制")
        _make(PASTE, "粘贴")
        tk.Frame(frame, height=1, bg=p["line"]).pack(fill="x", pady=2)
        _make(SELECT_ALL, "全选")

        win.update_idletasks()
        mw, mh = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x0 = max(0, min(int(x_root), max(0, sw - mw)))
        y0 = max(0, min(int(y_root), max(0, sh - mh)))
        win.geometry(f"{mw}x{mh}+{x0}+{y0}")
        win.bind("<Escape>", lambda e: self.close())
        self.win = win
        try:
            self._top_bind = top.bind("<Button-1>", lambda e: self.close(), add="+")
        except Exception:  # noqa: BLE001
            self._top_bind = None
        try:
            win.focus_force()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        win = self.win
        if win is not None:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.win = None
        bid = self._top_bind
        if bid is not None:
            try:
                self.widget.winfo_toplevel().unbind("<Button-1>", bid)
            except Exception:  # noqa: BLE001
                pass
            self._top_bind = None

    # ---------- 动作 ----------
    def _click(self, index: int) -> None:
        self.close()
        self.invoke(index)

    def invoke(self, index: int) -> None:
        if index == CUT:
            if _generate(self.widget, "<<Cut>>"):
                self._notify()
        elif index == COPY:
            _generate(self.widget, "<<Copy>>")
        elif index == PASTE:
            if _generate(self.widget, "<<Paste>>"):
                self._notify()
        elif index == SELECT_ALL:
            _select_all(self.widget)

    def _notify(self) -> None:
        if self.on_change is None:
            return
        try:
            self.widget.after_idle(self.on_change)
        except tk.TclError:
            pass


def attach_text_menu(widget, on_change=None):
    """给 Text/Entry 挂右键菜单，返回 TextMenu 控制器（同时存到 widget._context_menu）。"""
    menu = TextMenu(widget, on_change=on_change)

    def _popup(event, with_xy: bool):
        menu.popup(
            event.x_root, event.y_root,
            event.x if with_xy else None,
            event.y if with_xy else None,
        )
        return "break"

    widget.bind("<Button-3>", lambda e: _popup(e, True), add="+")
    widget.bind("<Shift-F10>", lambda e: _popup(e, False), add="+")
    widget._context_menu = menu
    return menu
