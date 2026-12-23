"""新增 / 编辑事件对话框。"""
from __future__ import annotations

import calendar
import datetime

import tkinter as tk
from ui.text_menu import attach_text_menu
from tkinter import messagebox, ttk

from config import ADVANCE_LABELS, ADVANCE_OPTIONS, LABEL_COLORS
from core.models import Event, REC_NONE, REC_DAILY, REC_WEEKLY, REC_MONTHLY
from ui.date_picker import DatePicker
from ui.time_picker import TimePicker
from ui.theme import center_on_parent, FONT_NORMAL


def advance_label(minutes) -> str:
    """2.0.18：提前提醒分钟数 -> 带单位的下拉显示文案（如 10 -> "10 分钟"）。"""
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        value = 0
    return f"{value} 分钟"


def parse_advance_label(label, default: int = 0) -> int:
    """2.0.18：把下拉显示文案（"10 分钟"）解析回分钟数；非法值回退 default。"""
    text = str(label or "").strip()
    num = text.split()[0] if text else ""
    try:
        return max(0, int(num))
    except (TypeError, ValueError):
        return default


def suggest_new_datetime(
    now: datetime.datetime | None = None,
    chosen_date: datetime.date | None = None,
) -> tuple[datetime.date, datetime.time]:
    """新建事件的默认「日期 + 时间」：当前时刻 +5 分钟、向上取整到 5 分钟。

    1.2.19：跨过零点时日期同步推进到次日。1.2.18 只推进时间，跨日则回退
    "09:00"、日期却仍停在今天，结果默认就是「今天 09:00（已过期）」，
    保存时立刻弹出「时间已过」确认。chosen_date 是用户从日历主动选中的
    日期，此时必须保留该日期，只在时间跨日时回退 09:00，不能用次日覆盖
    用户的选择。抽成纯函数，便于无 Tk 直接单测。
    """
    now = now or datetime.datetime.now()
    nxt = (now + datetime.timedelta(minutes=5)).replace(second=0, microsecond=0)
    nxt += datetime.timedelta(minutes=(5 - nxt.minute % 5) % 5)
    if chosen_date is not None:
        t = nxt.time() if nxt.date() == now.date() else datetime.time(9, 0)
        return chosen_date, t
    return nxt.date(), nxt.time()


class EventDialog:
    def __init__(self, parent, event: Event | None, default_date: datetime.date | None = None):
        self.parent = parent
        self.event = event
        self.default_date = default_date
        self.result: Event | None = None

    def show(self) -> Event | None:
        title = "编辑事件" if self.event else "新增事件"
        self.win = tk.Toplevel(self.parent)
        self.win.title(title)
        self.win.transient(self.parent)
        # 不使用 grab_set()：避免捕获全局鼠标事件，
        # 保证后台闹钟提醒弹窗在编辑事件时仍可点击操作。
        self.win.resizable(False, False)
        # 创建后立即隐藏：Toplevel 默认以 (0,0) 左上角显示。若直接构建，
        # 编辑「已过期」事件时模态的"提醒已过期"提示会插在居中定位之前，
        # 用户会看到编辑窗口停留在角落、关闭提示后才归位（用户反馈）。
        # 隐藏 → 定位 → 再显示，从源头杜绝"左上角闪现/停留"。
        self.win.withdraw()
        ev = self.event
        # 1.2.19：默认「日期 + 时间」由纯函数一起算，跨零点时日期同步推进到次日，
        # 不再出现「时间是明天、日期还停在今天」的已过期默认组合。
        if ev:
            default_date = ev.date
            default_time = ev.time.strftime("%H:%M")
        else:
            default_date, def_t = suggest_new_datetime(chosen_date=self.default_date)
            default_time = def_t.strftime("%H:%M")
        self.var_title = tk.StringVar(value=ev.title if ev else "")
        self.var_date = tk.StringVar(
            value=(ev.date.isoformat() if ev else default_date.isoformat())
        )
        self.var_time = tk.StringVar(value=default_time)
        # 2.0.18：改用带「分钟」的字符串显示文案，保存时再解析回数字
        self.var_advance = tk.StringVar(
            value=advance_label(ev.advance_minutes if ev else 0)
        )
        self.var_rec = tk.StringVar(value=ev.recurrence if ev else REC_NONE)
        self.var_note = tk.StringVar(value=ev.note if ev else "")
        self.var_enabled = tk.BooleanVar(value=ev.enabled if ev else True)
        self._build()
        # 先定位（center_on_parent 内含 update_idletasks，内容尺寸已就绪）
        center_on_parent(self.win, self.parent)
        # 编辑「一次性且时间已过期」的事件时，给出过期提示
        if self.event is not None and self.event.recurrence == REC_NONE:
            if self.event.event_datetime() < datetime.datetime.now():
                messagebox.showwarning(
                    "提醒已过期",
                    "该提醒的时间已早于当前时间（已过期）。\n保存后将以新的设置时间重新计算下一次提醒。",
                )
        self.win.deiconify()  # 定位完成后再显示，避免出现在默认角落
        self.win.wait_window(self.win)
        return self.result

    def _build(self):
        f = ttk.Frame(self.win, padding=10)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="标题:").grid(row=0, column=0, sticky="e", pady=3)
        ttk.Entry(f, textvariable=self.var_title, width=28).grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(f, text="日期:").grid(row=1, column=0, sticky="e", pady=3)
        ttk.Button(
            f, textvariable=self.var_date, width=12, command=self._pick_date
        ).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(f, text="时间:").grid(row=2, column=0, sticky="e", pady=3)
        ttk.Button(
            f, textvariable=self.var_time, width=12, command=self._pick_time
        ).grid(row=2, column=1, sticky="w", pady=3)
        ttk.Label(f, text="提前提醒:").grid(row=3, column=0, sticky="e", pady=3)
        # 2.0.18：下拉每项带「分钟」单位（0 分钟 / 5 分钟 / 10 分钟 …）
        self.cb_advance = ttk.Combobox(
            f, textvariable=self.var_advance, values=ADVANCE_LABELS, width=10,
            state="readonly",
        )
        self.cb_advance.grid(row=3, column=1, sticky="w", pady=3)
        ttk.Label(f, text="重复:").grid(row=4, column=0, sticky="e", pady=3)
        rec_frame = ttk.Frame(f)
        rec_frame.grid(row=4, column=1, sticky="w", pady=3)
        for i, (val, lbl) in enumerate(
            [(REC_NONE, "不重复"), (REC_DAILY, "每日"), (REC_WEEKLY, "每周"), (REC_MONTHLY, "每月")]
        ):
            ttk.Radiobutton(rec_frame, text=lbl, variable=self.var_rec, value=val).grid(
                row=0, column=i, padx=2
            )
        ttk.Label(f, text="备注:").grid(row=5, column=0, sticky="ne", pady=3)
        self.note_text = tk.Text(f, width=30, height=3, font=FONT_NORMAL)
        self.note_text.grid(row=5, column=1, sticky="w", pady=3)
        self.note_text.insert("1.0", self.var_note.get())
        attach_text_menu(self.note_text)
        # 1.3.0：标签色（仅视觉分组，不影响提醒逻辑）
        ttk.Label(f, text="标签色:").grid(row=6, column=0, sticky="e", pady=3)
        self.cb_label = ttk.Combobox(
            f, values=[name for _c, name in LABEL_COLORS], state="readonly", width=10
        )
        self.cb_label.grid(row=6, column=1, sticky="w", pady=3)
        # 1.3.1：此处不能用 show() 的局部变量 ev（_build 独立作用域，会 NameError
        cur_label = self.event.label_color if self.event else ""
        self.cb_label.set(
            next((n for c, n in LABEL_COLORS if c == cur_label), LABEL_COLORS[0][1])
        )
        ttk.Checkbutton(f, text="启用", variable=self.var_enabled).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=3
        )
        btns = ttk.Frame(f)
        btns.grid(row=8, column=0, columnspan=2, pady=8)
        ttk.Button(btns, text="保存", command=self._on_save).pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=self._on_cancel).pack(side="left", padx=6)

    def _pick_date(self):
        cur = datetime.date.fromisoformat(self.var_date.get()) if self.var_date.get() else datetime.date.today()
        picked = DatePicker(self.win, cur).show()
        if picked:
            self.var_date.set(picked.isoformat())

    def _pick_time(self):
        cur = datetime.time.fromisoformat(self.var_time.get()) if self.var_time.get() else datetime.time(9, 0)
        picked = TimePicker(self.win, cur).show()
        if picked:
            self.var_time.set(picked)

    def _on_save(self):
        date_s = self.var_date.get().strip()
        time_s = self.var_time.get().strip()
        try:
            d = datetime.date.fromisoformat(date_s)
        except ValueError:
            messagebox.showerror("输入有误", "日期格式应为 YYYY-MM-DD")
            return
        try:
            t = datetime.time.fromisoformat(time_s)
        except ValueError:
            messagebox.showerror("输入有误", "时间格式应为 HH:MM")
            return
        title = self.var_title.get().strip()
        if not title:
            # 1.2.18：带上时间，避免同一天建多个空标题提醒时列表里全是同名条目
            title = f"{d.isoformat()} {t.strftime('%H:%M')} 的提醒"
        note = self.note_text.get("1.0", "end").strip()
        recurrence = self.var_rec.get()
        # 1.2.18：新建的一次性提醒若时间已过，明确告知「本次不会响」
        if self.event is None and recurrence == REC_NONE:
            if datetime.datetime.combine(d, t) < datetime.datetime.now():
                if not messagebox.askyesno(
                    "时间已过",
                    f"该提醒的时间（{d.isoformat()} {t.strftime('%H:%M')}）已早于当前时间，\n"
                    "保存后本次不会响铃。\n\n是否仍要保存？",
                    default=messagebox.NO,
                ):
                    return
        # 「每月」且所选日期恰为该月最后一天：询问是否锚定"每月最后一天"。
        # 新建时默认否（固定日期）；编辑时也弹，默认保持当前值——让用户能随时切换锚定（B13）。
        monthly_last_day = self.event.monthly_last_day if self.event else False
        if (
            recurrence == REC_MONTHLY
            and d.day == calendar.monthrange(d.year, d.month)[1]
        ):
            if self.event is None:
                monthly_last_day = messagebox.askyesno(
                    "每月最后一天？",
                    f"此提醒是否定为「每月最后一天」？\n"
                    f"选「是」→ 定位到每月最后一天（小月自动提前）；\n"
                    f"选「否」→ 按所选日期（{d.isoformat()}）创建，小月将被钳制到当月最后一天。",
                )
            else:
                monthly_last_day = messagebox.askyesno(
                    "每月最后一天？",
                    f"此提醒当前{'锚定' if monthly_last_day else '未锚定'}「每月最后一天」。\n"
                    f"是否改为锚定每月最后一天？（小月自动提前）",
                    default=messagebox.YES if monthly_last_day else messagebox.NO,
                )
        # 1.3.0：标签色名称 -> 色值（未知名称按无标签处理）
        label_color = next(
            (c for c, n in LABEL_COLORS if n == self.cb_label.get()), ""
        )
        e = Event(
            id=self.event.id if self.event else None,
            title=title,
            date=d,
            time=t,
            note=note,
            recurrence=recurrence,
            advance_minutes=parse_advance_label(self.var_advance.get()),
            enabled=self.var_enabled.get(),
            monthly_last_day=monthly_last_day,
            label_color=label_color,
        )
        self.result = e
        self.win.destroy()

    def _on_cancel(self):
        self.result = None
        self.win.destroy()
