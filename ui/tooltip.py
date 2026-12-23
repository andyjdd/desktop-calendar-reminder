"""2.1.3 日程条目悬停气泡：半透明、不抢焦点，显示该条目的全部内容。

为什么不用系统自带的 tooltip：
- Tk 没有原生 tooltip，第三方库又引入不必要依赖；
- 日程备注里常带整段【原通知】（可能几百字），需要按宽度折行、按屏幕高度截断；
- 窗口必须 `overrideredirect + topmost + -alpha`，否则会被主窗口遮挡或抢焦点。

事件绑定采用「延迟显示 + 延迟隐藏」：
- 鼠标在行 Frame 与内部 Label 之间移动会触发 Leave/Enter 抖动，两边各延迟 80ms
  隐藏，进入另一控件时立刻取消，避免气泡闪烁；
- 单击 / 双击 / 右键 / 滚轮都会立即收起，不干扰原有交互。
"""
from __future__ import annotations

import logging
import tkinter as tk

from core.models import REC_NONE, RECURRENCE_LABELS
from ui.theme import FONT_NORMAL

log = logging.getLogger(__name__)

_WEEKDAYS = "一二三四五六日"


def format_event_tooltip(event, selected_date, *, finished: bool = False,
                         snooze_text: str = "") -> str:
    """把一条日程拼成气泡文本：标题 / 日期时间 / 重复 / 提前 / 状态 / 完整备注。"""
    lines = [f"【{event.title}】"]
    try:
        wd = _WEEKDAYS[selected_date.weekday()]
        lines.append(f"{selected_date.isoformat()}（周{wd}） {event.time.strftime('%H:%M')}")
    except Exception:  # noqa: BLE001
        lines.append(f"{event.time.strftime('%H:%M')}")

    meta = []
    rec = RECURRENCE_LABELS.get(getattr(event, "recurrence", REC_NONE), "")
    if rec:
        rec = rec.strip("[]")
        if getattr(event, "monthly_last_day", False):
            rec += "（当月最后一天）"
        meta.append(f"重复：{rec}")
    adv = int(getattr(event, "advance_minutes", 0) or 0)
    if adv > 0:
        meta.append(f"提前 {adv} 分钟提醒")
    state = []
    if not getattr(event, "enabled", True):
        state.append("已禁用")
    if finished:
        state.append("已结束")
    if snooze_text:
        state.append(snooze_text.strip("（）"))
    if state:
        meta.append("状态：" + "、".join(state))
    if meta:
        lines.append(" | ".join(meta))

    note = (getattr(event, "note", "") or "").strip()
    if note:
        lines.append("")
        lines.append(note)
    return "\n".join(lines)


class HoverTooltip:
    """半透明悬停气泡控制器（一个实例可挂到多行控件上）。"""

    def __init__(self, master, delay: int = 450, hide_delay: int = 80,
                 wraplength: int = 640, alpha: float = 0.92,
                 max_height_ratio: float = 0.72):
        self.master = master
        self.delay = delay
        self.hide_delay = hide_delay
        self.wraplength = wraplength
        self.alpha = alpha
        self.max_height_ratio = max_height_ratio
        self.win = None
        self.label = None
        self._after_show = None
        self._after_hide = None
        self._provider = None
        self._x = 0
        self._y = 0
        # 2.1.5：单击固定显示（pinned）。悬停=临时预览（移开消失），单击=固定显示
        # （不随移开消失，再点同一条/点空白/Esc 关闭）。两者内容同一套、互不打架。
        self.pinned = False
        self._pinned_group: tuple = ()
        # 2.1.6：记住「最后一次单击固定的条目」，与当前显示内容解耦——
        # 固定后悬停到别的日程仍会更新显示内容，但再次单击「原固定条目」才收起。
        self._click_provider = None
        self._root_click_bind = None
        self._root_esc_bind = None

    # ---------- 挂载 ----------
    def attach(self, widgets, text_provider) -> None:
        group = tuple(widgets)
        for widget in widgets:
            self._bind(widget, text_provider, group)

    def _bind(self, widget, provider, group=()) -> None:
        widget.bind(
            "<Enter>", lambda e, p=provider, g=group: self.schedule(p, e, g), add="+"
        )
        widget.bind("<Leave>", lambda e: self.schedule_hide(), add="+")
        # 2.1.5：单击固定/切换气泡（双击仍进入编辑；右键菜单/滚轮立即收起并取消固定）
        widget.bind(
            "<Button-1>", lambda e, p=provider, g=group: self._on_click(e, p, g),
            add="+",
        )
        for seq in ("<Double-1>", "<Button-3>", "<MouseWheel>"):
            widget.bind(seq, lambda e: self.hide_now(), add="+")

    def _on_click(self, event, provider, group) -> None:
        try:
            self.toggle_pin(
                provider,
                int(getattr(event, "x_root", 0) or 0),
                int(getattr(event, "y_root", 0) or 0),
                group,
            )
        except Exception:  # noqa: BLE001
            log.debug("悬停气泡点击处理异常", exc_info=True)

    # ---------- 调度 ----------
    def _cancel_show(self) -> None:
        if self._after_show is not None:
            try:
                self.master.after_cancel(self._after_show)
            except Exception:  # noqa: BLE001
                pass
            self._after_show = None

    def _cancel_hide(self) -> None:
        if self._after_hide is not None:
            try:
                self.master.after_cancel(self._after_hide)
            except Exception:  # noqa: BLE001
                pass
            self._after_hide = None

    def schedule(self, provider, event, group=()) -> None:
        # 2.1.6：固定后悬停到其他日程仍要切换内容（上一版固定时直接 return，
        # 用户点过一条后移到别处就不变化）；固定只影响「离开日程区是否收起」。
        self._cancel_hide()
        self._provider = provider
        if group:
            self._pinned_group = tuple(group)
        self._x = int(getattr(event, "x_root", 0) or 0)
        self._y = int(getattr(event, "y_root", 0) or 0)
        if self.win is not None:
            # 2.1.4：气泡已显示时移到另一条日程——立刻换成新条目的内容并跟随指针，
            # 不能再 return（此前会让气泡一直停在第一条日程的内容上）。
            try:
                if self.win.winfo_exists():
                    self._update_visible()
                    return
            except Exception:  # noqa: BLE001
                pass
            self.win = None
            self.label = None
        self._cancel_show()
        try:
            self._after_show = self.master.after(self.delay, self._show)
        except Exception:  # noqa: BLE001
            self._after_show = None

    def schedule_hide(self) -> None:
        if self.pinned:
            return  # 已固定：鼠标移出不收起
        self._cancel_show()
        if self.win is None:
            return
        self._cancel_hide()
        try:
            self._after_hide = self.master.after(self.hide_delay, self.hide_now)
        except Exception:  # noqa: BLE001
            self.hide_now()

    def show_now(self, provider, x_root: int, y_root: int) -> None:
        """立即显示（测试与同步场景用，跳过 delay，不固定）。"""
        self.hide_now()
        self._provider = provider
        self._x = int(x_root)
        self._y = int(y_root)
        self._show()

    def toggle_pin(self, provider, x_root: int, y_root: int, group=()) -> None:
        """2.1.5：单击切换「固定显示」。

        - 同一日程再次单击 → 取消固定并收起；
        - 另一条日程单击 → 直接换成该条内容并固定（复用窗口，不闪）；
        - 固定期间鼠标移出/悬停别处都不会消失；点空白处或按 Esc 关闭。
        """
        if self.pinned and self._click_provider is provider:
            self.hide_now()
            return
        self._cancel_show()
        self._cancel_hide()
        self.pinned = True
        self._click_provider = provider
        self._provider = provider
        self._pinned_group = tuple(group)
        self._x = int(x_root)
        self._y = int(y_root)
        self._bind_root_hooks()
        if self.win is not None:
            try:
                if self.win.winfo_exists():
                    self._update_visible()
                    return
            except Exception:  # noqa: BLE001
                pass
            self.win = None
            self.label = None
        self._show()

    # ---------- 固定时的外部关闭 ----------
    def _bind_root_hooks(self) -> None:
        try:
            if self._root_click_bind is None:
                self._root_click_bind = self.master.bind(
                    "<Button-1>", self._on_root_click, add="+"
                )
            if self._root_esc_bind is None:
                self._root_esc_bind = self.master.bind(
                    "<Escape>", lambda e: self.hide_now(), add="+"
                )
        except Exception:  # noqa: BLE001
            pass

    def _unbind_root_hooks(self) -> None:
        if self._root_click_bind is not None:
            try:
                self.master.unbind("<Button-1>", self._root_click_bind)
            except Exception:  # noqa: BLE001
                pass
            self._root_click_bind = None
        if self._root_esc_bind is not None:
            try:
                self.master.unbind("<Escape>", self._root_esc_bind)
            except Exception:  # noqa: BLE001
                pass
            self._root_esc_bind = None

    def _on_root_click(self, event) -> None:
        if not self.pinned:
            return
        try:
            if getattr(event, "widget", None) in self._pinned_group:
                return  # 点在固定条目的自身上（切换/取消由控件绑定处理）
        except Exception:  # noqa: BLE001
            pass
        self.hide_now()

    def hide_now(self) -> None:
        self._cancel_show()
        self._cancel_hide()
        self.pinned = False
        self._pinned_group = ()
        self._click_provider = None
        self._unbind_root_hooks()
        win = self.win
        self.win = None
        self.label = None
        if win is not None:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 构建 ----------
    def _show(self) -> None:
        self._after_show = None
        provider = self._provider
        if provider is None:
            return
        try:
            text = provider() or ""
        except Exception:  # noqa: BLE001
            log.debug("悬停气泡文本生成失败", exc_info=True)
            return
        if not str(text).strip():
            return
        try:
            # 2.1.4：先 withdraw 再构建/测量/定位，最后才 deiconify——否则 Toplevel
            # 创建时会先映射到默认位置（左上角）再跳到指针旁，长内容时肉眼可见闪动
            win = tk.Toplevel(self.master)
            win.withdraw()
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except Exception:  # noqa: BLE001
                pass
            try:
                win.attributes("-alpha", float(self.alpha))
            except Exception:  # noqa: BLE001
                pass
            frame = tk.Frame(win, bg="#2B2F36", highlightbackground="#5F6B7A",
                             highlightthickness=1)
            frame.pack()
            lbl = tk.Label(
                frame, text=str(text), font=FONT_NORMAL, bg="#2B2F36",
                fg="#F7F9FC", justify="left", anchor="w",
                wraplength=self.wraplength, padx=10, pady=8,
            )
            lbl.pack()
            win.update_idletasks()
            self._fit_max_height(lbl, str(text))
            self._place(win)
            self.win = win
            self.label = lbl
            win.deiconify()
        except Exception:  # noqa: BLE001
            log.debug("悬停气泡创建失败", exc_info=True)
            self.hide_now()

    # ---------- 更新 / 定位 ----------
    def _update_visible(self) -> None:
        """2.1.4：气泡已显示时切换到另一条日程：换文本、重新截断、跟随指针。"""
        win, lbl = self.win, self.label
        if win is None or lbl is None:
            return
        provider = self._provider
        text = ""
        if provider is not None:
            try:
                text = str(provider() or "")
            except Exception:  # noqa: BLE001
                log.debug("悬停气泡文本生成失败", exc_info=True)
                return
        if not text.strip():
            self.hide_now()
            return
        lbl.config(text=text)
        win.update_idletasks()
        self._fit_max_height(lbl, text)
        self._place(win)
        try:
            win.lift()
        except Exception:  # noqa: BLE001
            pass

    def _place(self, win) -> None:
        """测量当前内容并计算屏幕内位置，把窗口放到指针旁（不闪到左上角）。"""
        win.update_idletasks()
        w = max(win.winfo_reqwidth(), 1)
        h = max(win.winfo_reqheight(), 1)
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = self._x + 16
        y = self._y + 20
        if x + w > sw - 8:
            x = max(8, self._x - w - 12)
        if y + h > sh - 8:
            y = max(8, self._y - h - 12)
        win.geometry(f"{w}x{h}+{x}+{y}")

    def _fit_max_height(self, lbl, text: str) -> None:
        """内容超过屏幕 72% 高度时二分截断，避免长备注把气泡顶出屏幕。"""
        try:
            max_h = int(lbl.winfo_screenheight() * self.max_height_ratio)
            if lbl.winfo_reqheight() <= max_h:
                return
            suffix = "\n…（内容过长已截断，完整备注请双击或点「编辑日程」查看）"
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                lbl.config(text=text[:mid] + suffix)
                lbl.update_idletasks()
                if lbl.winfo_reqheight() <= max_h:
                    lo = mid
                else:
                    hi = mid - 1
            lbl.config(text=text[:lo].rstrip() + suffix)
        except Exception:  # noqa: BLE001
            pass
