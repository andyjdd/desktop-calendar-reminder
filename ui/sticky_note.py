"""桌面便签：悬浮窗 StickyNoteWindow + 管理面板 NoteManagerDialog。

便签是屏幕上的轻量悬浮小窗，可拖动 / 改尺寸 / 换色 / 置顶，正文自动保存。
关闭 = 隐藏保留（数据不删，靠管理面板「重新显示」找回）；只有「删除 / 清空全部」才真删库。
"""
from __future__ import annotations

import tkinter as tk
from ui.text_menu import attach_text_menu
from tkinter import messagebox, ttk

from config import NOTE_COLORS
from core.models import Note
from ui.theme import FONT_NORMAL, COLOR_BG, center_on_parent


def _darker(hex_color: str, factor: float = 0.82) -> str:
    """把十六进制颜色按比例压暗，用于标题条 / 缩放角。"""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return hex_color
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    r, g, b = int(r * factor), int(g * factor), int(b * factor)
    return f"#{r:02X}{g:02X}{b:02X}"


def _lighter(hex_color: str, factor: float = 1.18) -> str:
    """把十六进制颜色按比例提亮，用于按钮悬停 / 按下反馈。"""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return hex_color
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    r, g, b = min(255, int(r * factor)), min(255, int(g * factor)), min(255, int(b * factor))
    return f"#{r:02X}{g:02X}{b:02X}"


class StickyNoteWindow:
    """单个便签悬浮窗（tk.Toplevel，无系统标题栏，自绘标题条）。"""

    TITLE_H = 26
    MIN_W, MIN_H = 320, 240
    SAVE_DELAY = 800  # 输入防抖：停止输入 800ms 后落库

    def __init__(self, parent, storage, note: Note, on_close=None, on_color=None,
                 on_pin=None):
        self.parent = parent
        self.storage = storage
        self.note = note
        self.on_close = on_close
        self.on_color = on_color
        self.on_pin = on_pin
        self._save_timer = None
        self._closed = False
        self._drag_offset = (0, 0)

        win = tk.Toplevel(parent)
        win.overrideredirect(True)
        win.attributes("-topmost", bool(note.pinned))
        win.geometry(f"{note.w}x{note.h}+{note.x}+{note.y}")
        self.win = win

        bar_bg = _darker(note.color)
        fg = "#333333"
        hover_bg = _lighter(bar_bg)          # 悬停高亮（色 / 关闭按钮）
        pin_on_bg = "#FFE08A"                # 钉住时按钮常亮色（醒目，跨底色都可见）

        # ---- 标题条（拖拽区）----
        bar = tk.Frame(win, bg=bar_bg, height=self.TITLE_H, cursor="fleur")
        bar.pack(side="top", fill="x")
        self._title_label = tk.Label(bar, text="便签", bg=bar_bg, fg=fg, font=FONT_NORMAL)
        self._title_label.pack(side="left", padx=6)

        btn_pin = tk.Button(bar, text="钉", width=2, bd=0, relief="flat",
                            bg=(pin_on_bg if note.pinned else bar_bg), fg=fg,
                            activebackground=_lighter(pin_on_bg if note.pinned else bar_bg, 1.12),
                            command=self._toggle_pin)
        btn_color = tk.Button(bar, text="色", width=2, bd=0, relief="flat",
                              bg=bar_bg, fg=fg, activebackground=hover_bg,
                              command=self._cycle_color)
        btn_close = tk.Button(bar, text="×", width=2, bd=0, relief="flat",
                              bg=bar_bg, fg=fg, activebackground="#E06A6A",
                              command=self._on_close_btn)
        btn_pin.pack(side="right", padx=1)
        btn_color.pack(side="right", padx=1)
        btn_close.pack(side="right", padx=1)

        # 悬停 / 按下反馈（bind 读实例变量，换色后仍有效）
        btn_color.bind("<Enter>", lambda e: btn_color.config(bg=self._hover_bg))
        btn_color.bind("<Leave>", lambda e: btn_color.config(bg=self._bar_bg))
        btn_close.bind("<Enter>", lambda e: btn_close.config(bg="#E06A6A"))
        btn_close.bind("<Leave>", lambda e: btn_close.config(bg=self._bar_bg))

        def _pin_enter(_e):
            btn_pin.config(bg=_lighter(self._pin_on_bg if self.note.pinned else self._bar_bg, 1.12))

        def _pin_leave(_e):
            btn_pin.config(bg=(self._pin_on_bg if self.note.pinned else self._bar_bg))

        btn_pin.bind("<Enter>", _pin_enter)
        btn_pin.bind("<Leave>", _pin_leave)

        bar.bind("<Button-1>", self._start_drag)
        bar.bind("<B1-Motion>", self._do_drag)
        bar.bind("<ButtonRelease-1>", self._end_drag)
        self._bar = bar
        self._btn_pin = btn_pin
        self._bar_bg = bar_bg
        self._hover_bg = hover_bg
        self._pin_on_bg = pin_on_bg
        self._fg = fg

        # ---- 正文 ----
        self.text = tk.Text(win, wrap="word", bg=note.color, fg=fg, font=FONT_NORMAL,
                            bd=0, padx=6, pady=4, insertbackground=fg,
                            undo=True)
        self.text.insert("1.0", note.content)
        self.text.pack(side="top", fill="both", expand=True)
        self.text.bind("<KeyRelease>", self._schedule_save)
        # 右键粘贴不走 <KeyRelease>，用 on_change 主动触发保存，否则内容会丢
        attach_text_menu(self.text, on_change=self._schedule_save)

        # ---- 缩放角（右下）----
        grip = tk.Frame(win, bg=bar_bg, width=10, height=10, cursor="size_nw_se")
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<Button-1>", self._start_resize)
        grip.bind("<B1-Motion>", self._do_resize)
        grip.bind("<ButtonRelease-1>", self._end_resize)

        win.protocol("WM_DELETE_WINDOW", self._on_close_btn)
        # 首次聚焦输入框，方便立即打字
        win.after(50, lambda: self.text.focus_set())
        # 标题条显示编号（与管理面板一致）
        self.update_number()

    # ---- 编号（与管理面板一致）----
    def update_number(self):
        """按全部便签（id 升序）中的位置刷新标题条编号，如「便签 #2」。"""
        if self.note.id is None:
            return
        try:
            pos = self.storage.get_note_position(self.note.id)
        except Exception:  # noqa: BLE001
            return
        if pos <= 0:
            return
        try:
            self._title_label.config(text=f"便签 #{pos}")
        except Exception:  # noqa: BLE001
            pass

    # ---- 颜色辅助 ----
    def _apply_colors(self):
        bar_bg = _darker(self.note.color)
        fg = "#333333"
        hover_bg = _lighter(bar_bg)
        self._bar_bg = bar_bg
        self._hover_bg = hover_bg
        self._bar.config(bg=bar_bg)
        for child in self._bar.winfo_children():
            if isinstance(child, tk.Label):
                try:
                    child.config(bg=bar_bg, fg=fg)
                except Exception:  # noqa: BLE001
                    pass
            elif isinstance(child, tk.Button):
                if child is self._btn_pin:
                    on = self.note.pinned
                    bg = self._pin_on_bg if on else bar_bg
                    try:
                        child.config(bg=bg, fg=fg, activebackground=_lighter(bg, 1.12))
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    try:
                        child.config(bg=bar_bg, fg=fg, activebackground=hover_bg)
                    except Exception:  # noqa: BLE001
                        pass
        self.text.config(bg=self.note.color)
        # 缩放角
        for grip in self.win.place_slaves():
            try:
                grip.config(bg=bar_bg)
            except Exception:  # noqa: BLE001
                pass

    def _cycle_color(self):
        try:
            idx = NOTE_COLORS.index(self.note.color)
        except ValueError:
            idx = -1
        self.note.color = NOTE_COLORS[(idx + 1) % len(NOTE_COLORS)]
        self._apply_colors()
        self._save_now()
        if self.on_color:
            try:
                self.on_color(self.note.id)
            except Exception:  # noqa: BLE001
                pass

    def _toggle_pin(self):
        self.note.pinned = not self.note.pinned
        self.win.attributes("-topmost", bool(self.note.pinned))
        # 刷新钉按钮外观：钉住时按钮常亮，未钉时回落标题条色
        bg = self._pin_on_bg if self.note.pinned else self._bar_bg
        try:
            self._btn_pin.config(bg=bg, activebackground=_lighter(bg, 1.12))
        except Exception:  # noqa: BLE001
            pass
        self._save_now()
        if self.on_pin:
            try:
                self.on_pin(self.note.id)
            except Exception:  # noqa: BLE001
                pass

    # ---- 拖拽移动 ----
    def _start_drag(self, ev):
        self._drag_offset = (ev.x_root - self.win.winfo_x(), ev.y_root - self.win.winfo_y())

    def _do_drag(self, ev):
        x = ev.x_root - self._drag_offset[0]
        y = ev.y_root - self._drag_offset[1]
        self.win.geometry(f"+{x}+{y}")

    def _end_drag(self, ev=None):
        self.note.x = self.win.winfo_x()
        self.note.y = self.win.winfo_y()
        self._save_now()

    # ---- 缩放 ----
    def _start_resize(self, ev):
        self._rs_x0 = ev.x_root
        self._rs_y0 = ev.y_root
        self._rs_w0 = self.win.winfo_width()
        self._rs_h0 = self.win.winfo_height()

    def _do_resize(self, ev):
        w = max(self.MIN_W, self._rs_w0 + (ev.x_root - self._rs_x0))
        h = max(self.MIN_H, self._rs_h0 + (ev.y_root - self._rs_y0))
        self.win.geometry(f"{w}x{h}")

    def _end_resize(self, ev=None):
        self.note.w = self.win.winfo_width()
        self.note.h = self.win.winfo_height()
        self._save_now()

    # ---- 自动保存 ----
    def _schedule_save(self, ev=None):
        if self._save_timer:
            try:
                self.win.after_cancel(self._save_timer)
            except Exception:  # noqa: BLE001
                pass
        self._save_timer = self.win.after(self.SAVE_DELAY, self._save_now)

    def _save_now(self):
        if self._closed:
            return
        self.note.content = self.text.get("1.0", "end-1c")
        self.note.x = self.win.winfo_x()
        self.note.y = self.win.winfo_y()
        self.note.w = self.win.winfo_width()
        self.note.h = self.win.winfo_height()
        try:
            self.storage.update_note(self.note)
        except Exception:  # noqa: BLE001
            pass

    # ---- 关闭 = 隐藏保留（空便签直接删）----
    def _on_close_btn(self):
        if self._closed:
            return
        self._closed = True
        if self._save_timer:
            try:
                self.win.after_cancel(self._save_timer)
            except Exception:  # noqa: BLE001
                pass
        self.note.content = self.text.get("1.0", "end-1c")
        try:
            if self.note.content.strip() == "":
                self.storage.delete_note(self.note.id)   # 空便签直接丢弃，避免留一堆空白
            else:
                self.note.hidden = True
                self.storage.update_note(self.note)      # 一次写完正文 + 隐藏标记
        except Exception:  # noqa: BLE001
            pass
        if self.on_close:
            try:
                self.on_close(self.note.id)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.win.destroy()
        except Exception:  # noqa: BLE001
            pass


class NoteManagerDialog:
    """便签管理面板：列出全部便签（含隐藏），可显示 / 隐藏 / 删除 / 新建 / 清空。

    每个便签前显示编号（= notes.id），列表始终按编号升序，点显示/隐藏不会跳序。
    owner 传主窗口时，面板打开/关闭会登记到 owner._manager_dialog，供便签关闭时反向刷新。
    """

    def __init__(self, parent, storage, callbacks: dict, owner=None):
        self.parent = parent
        self.storage = storage
        self.cb = callbacks or {}
        self.owner = owner
        if owner is not None:
            owner._manager_dialog = self
        win = tk.Toplevel(parent)
        win.title("便签管理")
        win.transient(parent)
        # 锁定窗口大小：便签增多时列表滚动，不会再把底部按钮挤出可视区
        win.resizable(False, False)
        win.geometry("420x460")
        self.win = win
        win.bind("<Destroy>", self._on_destroy)

        # 列表区：Canvas + 纵向滚动条。行数超过可视高度时列表滚动，底部按钮始终固定可见。
        list_outer = tk.Frame(win)
        list_outer.pack(side="top", fill="both", expand=True, padx=8, pady=8)
        self._canvas = tk.Canvas(list_outer, bg=COLOR_BG, highlightthickness=0)
        self._sb = ttk.Scrollbar(list_outer, orient="vertical",
                                 command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._sb.set)
        self._sb.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = tk.Frame(self._canvas, bg=COLOR_BG)
        self._list_win = self._canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw"
        )
        # 画布宽度变化时让内部列表宽度跟随，保证行内控件正常拉伸
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        # 滚轮滚动列表（仅在本窗口范围内生效）
        self.win.bind("<MouseWheel>", self._on_mousewheel)

        btns = tk.Frame(win)
        btns.pack(side="bottom", fill="x", padx=8, pady=8)
        tk.Button(btns, text="新建便签", command=self._new).pack(side="left", padx=4)
        tk.Button(btns, text="清空全部", command=self._clear).pack(side="left", padx=4)
        tk.Button(btns, text="关闭", command=win.destroy).pack(side="right", padx=4)

        self.refresh()
        center_on_parent(win, parent)
        win.wait_window(win)

    def _on_destroy(self, ev=None):
        # 守卫：只有面板自身被销毁才清空引用。
        # refresh() 会销毁列表行（子控件），Destroy 事件会冒泡到本窗口，
        # 若不过滤会把 owner._manager_dialog 误清空，导致后续便签操作无法再触发刷新。
        if ev is not None and str(getattr(ev, "widget", None)) != str(self.win):
            return
        if self.owner is not None:
            self.owner._manager_dialog = None

    def refresh(self):
        for w in self.list_frame.winfo_children():
            try:
                w.destroy()
            except Exception:  # noqa: BLE001
                pass
        notes = self.storage.get_all_notes()
        if not notes:
            tk.Label(self.list_frame, text="（暂无便签）", fg="#666666").pack(pady=10)
            self._sync_scroll()
            return
        for idx, n in enumerate(notes, start=1):
            row = tk.Frame(self.list_frame, bd=1, relief="solid")
            row.pack(side="top", fill="x", pady=2)

            # 左侧信息：编号 + 颜色块 + 钉状态 + 内容预览
            info = tk.Frame(row)
            info.pack(side="left", fill="x", expand=True)
            tk.Label(info, text=f"#{idx}", width=4, anchor="w").pack(side="left", padx=2)
            # 颜色块：直接取便签当前底色，一眼可辨
            tk.Label(info, text="  ", bg=n.color, width=2, relief="ridge").pack(side="left", padx=1)
            # 钉状态：钉住时琥珀色高亮，未钉时灰底
            pin_txt = "钉住" if n.pinned else "未钉"
            pin_bg = "#FFE08A" if n.pinned else "#E8E8E8"
            tk.Label(info, text=pin_txt, width=5, bg=pin_bg, fg="#333333").pack(side="left", padx=1)
            # 预览：仅取内容第一行的开头 10 个字，超出加省略号，避免长便签撑乱列表
            first_line = (n.content or "").split("\n", 1)[0].strip()
            preview = first_line[:10] + "…" if len(first_line) > 10 else first_line or "（空便签）"
            tk.Label(info, text=preview, anchor="w").pack(
                side="left", fill="x", expand=True, padx=4
            )

            # 右侧：显示/隐藏 + 删除
            if n.hidden:
                tk.Button(row, text="显示", command=lambda i=n.id: self._show(i)).pack(side="right", padx=2)
            else:
                tk.Button(row, text="隐藏", command=lambda i=n.id: self._hide(i)).pack(side="right", padx=2)
            tk.Button(row, text="删除", command=lambda i=n.id: self._delete(i)).pack(side="right", padx=2)

        self._sync_scroll()

    def _sync_scroll(self):
        """刷新画布滚动区并让内部列表宽度跟随画布宽度。"""
        try:
            self.list_frame.update_idletasks()
            self._canvas.itemconfig(self._list_win, width=self._canvas.winfo_width())
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        except Exception:  # noqa: BLE001
            pass

    def _on_canvas_configure(self, ev):
        # 画布宽度变化：让内部列表窗口跟随，行内控件才能正常拉伸
        try:
            self._canvas.itemconfig(self._list_win, width=ev.width)
        except Exception:  # noqa: BLE001
            pass

    def _on_mousewheel(self, ev):
        try:
            self._canvas.yview_scroll(-1 * (ev.delta // 120), "units")
        except Exception:  # noqa: BLE001
            pass

    def _new(self):
        if self.cb.get("on_new"):
            self.cb["on_new"]()
        self.refresh()

    def _show(self, i):
        if self.cb.get("on_show"):
            self.cb["on_show"](i)
        self.refresh()

    def _hide(self, i):
        if self.cb.get("on_hide"):
            self.cb["on_hide"](i)
        self.refresh()

    def _delete(self, i):
        if messagebox.askyesno("确认", "确定删除该便签？"):
            if self.cb.get("on_delete"):
                self.cb["on_delete"](i)
            self.refresh()

    def _clear(self):
        if messagebox.askyesno("确认", "确定清空全部便签？此操作不可恢复。"):
            if self.cb.get("on_clear"):
                self.cb["on_clear"]()
            self.refresh()
