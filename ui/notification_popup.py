"""置顶通知弹窗：由后台线程调用 fire()，内部切回主线程弹出置顶窗口并播放提示音。"""
from __future__ import annotations

import os
from datetime import datetime
from types import SimpleNamespace

import tkinter as tk
from tkinter import ttk

from core.models import Event
from ui.theme import FONT_TITLE, FONT_NORMAL
from ui.sound_player import play_sound, stop_sound
from config import DEFAULT_SOUND


class NotificationPopup:
    """由后台线程调用 fire()，内部切回主线程弹出置顶窗口并播放提示音。"""

    def __init__(self, root, engine, sound_path_getter, remind_later_getter,
                 on_snooze=None, sound_enabled_getter=None, call_after=None):
        self.root = root
        self.engine = engine
        self.sound_path_getter = sound_path_getter
        self.remind_later_getter = remind_later_getter
        self.on_snooze = on_snooze
        self._sound_enabled_getter = sound_enabled_getter or (lambda: True)
        # 跨线程安全投递器：fire() 可能由后台引擎线程调用，不能直接 root.after(0,...)
        # （非主线程碰 Tk 是 Tcl_AsyncDelete 崩溃类隐患）。默认用 root.after 兜底，
        # 生产由 main.py 注入线程安全队列。
        self._call_after = call_after or (lambda fn, *a: self.root.after(0, fn, *a))
        self._open: dict[int, tk.Toplevel] = {}
        # 1.2.18：同一批多个提醒在 2 秒内只播一次声音，避免后一个把前一个打断
        self._last_play_at: datetime | None = None

    def fire(self, event: Event) -> None:
        self._call_after(self._show, event)

    def _show(self, event: Event):
        if event.id in self._open:
            return
        win = tk.Toplevel(self.root)
        win.title("日程提醒")
        win.attributes("-topmost", True)
        # 工具窗：不在任务栏显示按钮，避免关闭后任务栏残留一个"点不开"的幽灵窗口（F3）
        try:
            win.attributes("-toolwindow", True)
        except Exception:  # noqa: BLE001
            pass
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", lambda: self._dismiss(event, win))
        # 创建后立即隐藏：完成构建+居中后再显示，避免在 (0,0) 闪现/停留
        win.withdraw()
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="⏰ 日程提醒", font=FONT_TITLE).pack(anchor="w")
        ttk.Label(f, text=f"标题：{event.title}", font=FONT_NORMAL).pack(anchor="w", pady=(6, 0))
        ttk.Label(f, text=f"时间：{event.date.isoformat()} {event.time.strftime('%H:%M')}").pack(anchor="w")
        try:
            adv = max(0, int(getattr(event, "advance_minutes", 0) or 0))
        except (TypeError, ValueError):
            adv = 0
        if adv:
            ttk.Label(f, text=f"提前 {adv} 分钟提醒").pack(anchor="w")
        if event.note:
            ttk.Label(f, text=f"备注：{event.note}", wraplength=260).pack(anchor="w", pady=(2, 0))
        btns = ttk.Frame(f)
        btns.pack(pady=(12, 0))
        ttk.Button(btns, text="知道了", command=lambda: self._dismiss(event, win)).pack(side="left", padx=6)
        ttk.Button(
            btns, text=f"{self._clamped_remind_minutes()} 分钟后再提醒",
            command=lambda: self._snooze(event, win),
        ).pack(side="left", padx=6)
        self._open[event.id] = win
        # 定位：屏幕中央居中 + 按已打开数量向右下依次错开。
        # 不用 center_on_parent(跟随主窗口位置)——主窗口可能在屏幕角落，
        # 会导致弹窗"有的在屏幕中部、有的在旁边"。所有提醒统一以屏幕中心为锚，
        # 第 N 个弹窗整体偏移 (N-1)*34px，按钮区互不遮挡、可独立点关。
        win.update_idletasks()
        w = win.winfo_reqwidth()
        h = win.winfo_reqheight()
        if w <= 1:
            w = win.winfo_width()
        if h <= 1:
            h = win.winfo_height()
        idx = len(self._open) - 1  # 已包含当前弹窗：第 1 个 idx=0，第 N 个 idx=N-1
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = max(0, (sw - w) // 2 + idx * 34)
        y = max(0, (sh - h) // 2 + idx * 34)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()  # 定位完成后再显示
        self._play_sound()

    def _clamped_remind_minutes(self) -> int:
        """读取「稍后再提醒」分钟并夹到 1..120（与引擎 snooze 兜底一致）。"""
        try:
            v = int(self.remind_later_getter())
        except (TypeError, ValueError):
            v = 5
        return max(1, min(v, 120))

    def _play_sound(self):
        now = datetime.now()
        if self._last_play_at is not None and (now - self._last_play_at).total_seconds() < 2:
            return
        self._last_play_at = now
        try:
            if not self._sound_enabled_getter():
                return
            custom = self.sound_path_getter()
            if custom and os.path.isfile(custom):
                play_sound(custom)
            elif DEFAULT_SOUND and os.path.isfile(DEFAULT_SOUND):
                play_sound(DEFAULT_SOUND)
            else:
                play_sound("")  # 文件缺失时回退蜂鸣
        except Exception:  # noqa: BLE001
            pass

    def _dismiss(self, event: Event, win: tk.Toplevel):
        if self.engine is not None:
            self.engine.dismiss(event)
        self._close(event, win)

    def _snooze(self, event: Event, win: tk.Toplevel):
        if self.engine is not None:
            self.engine.snooze(event)
        # snooze 后通知主窗口立即刷新右侧（显示"约N分钟后再次提醒"）
        if self.on_snooze:
            try:
                self.on_snooze()
            except Exception:  # noqa: BLE001
                pass
        self._close(event, win)

    def _close(self, event: Event, win: tk.Toplevel):
        self._open.pop(event.id, None)
        # 关闭提醒窗口即时静音：但只有"最后一个"弹窗关闭时才停音（B11）。
        # 多个提醒并存时，每个弹窗打开都播放过自己的提示音（worker 串行 stop-and-play，
        # 最终播放的是最新一个）；若关一个就全局停音，会误伤其余仍开着的提醒的声音。
        if not self._open:
            try:
                stop_sound()
            except Exception:  # noqa: BLE001
                pass
        try:
            # 先隐藏再销毁：确保任务栏按钮立即消失，不留"点不开的幽灵窗口"（F3）
            win.withdraw()
            win.destroy()
        except Exception:  # noqa: BLE001
            pass

    def close_for(self, event_id: int) -> None:
        """1.2.18：事件被删除/编辑后，关掉该事件仍开着的提醒弹窗。

        由 AlarmEngine.invalidate 调用（经 UI 队列切回主线程）；复用 _close
        保证「先静音再销毁」的既有挂点不变。
        """
        win = self._open.get(event_id)
        if win is None:
            return
        self._close(SimpleNamespace(id=event_id), win)
