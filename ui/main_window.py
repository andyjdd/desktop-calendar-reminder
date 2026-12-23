"""主窗口：工具栏 + 月历 + 当日事件列表 + 状态栏。"""
from __future__ import annotations

import datetime
import logging

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox

from config import (
    APP_NAME,
    VERSION,
    KEY_NOTE_RESTORE,
    KEY_NOTE_COLOR,
    KEY_WIN_GEOMETRY,
    KEY_CLIPBOARD_WATCH,
    DEFAULT_NOTE_COLOR,
    NOTE_DEFAULT_X,
    NOTE_DEFAULT_Y,
    NOTE_DEFAULT_W,
    NOTE_DEFAULT_H,
    NOTE_NEW_OFFSET,
)
from core.alarm_engine import AlarmEngine
from core.models import Event, RECURRENCE_LABELS, Note
from core.recurrence import Recurrence
from core.storage import Storage
from ui.calendar_view import MonthCalendar
from ui.event_dialog import EventDialog
from ui.settings_dialog import SettingsDialog
from ui.about_dialog import show_about
from ui.sticky_note import StickyNoteWindow, NoteManagerDialog
from ui.missed_dialog import MissedDialog
from ui.search_dialog import SearchDialog
from ui.import_dialog import ImportDialog
from ui.drop_support import SUPPORTED_FORMATS_TEXT, enable_drop
from ui.clipboard_watch import ClipboardWatcher
from ui.theme import FONT_DETAIL_TITLE, FONT_DETAIL, FONT_NORMAL, palette
from ui.tooltip import HoverTooltip, format_event_tooltip

log = logging.getLogger(__name__)


def encode_geometry(state: str, geom: str) -> str:
    """把 Tk 窗口状态编码为可持久化字符串。

    state == "zoomed"（最大化）时只存标记，不存最大化瞬间的全屏尺寸；
    其余（normal / iconic）存 "normal:" + 当前 geometry，下次启动精确还原。
    """
    if state == "zoomed":
        return "zoomed"
    return "normal:" + geom


def decode_geometry(saved: str) -> tuple[bool, str]:
    """反向解析记忆字符串 -> (是否最大化, 正常尺寸回退字符串)。

    记忆缺失或格式异常时回退到默认正常尺寸 1000x680（再由调用方决定是否 zoomed）。
    """
    if saved == "zoomed":
        return True, "1000x680"
    if saved.startswith("normal:"):
        return False, saved[len("normal:"):]
    return False, "1000x680"


class MainWindow:
    # 左栏月历最小宽度：缩小窗口时保证日历完整可读，不被右侧挤压没（F2）
    _CAL_MIN_W = 200
    # 窗口尺寸跳变阈值：超过则视为"最大化/还原"等一次性大跳变，立即重排
    # 而非等 250ms 抑制（否则内容会被拉伸闪烁，F4）
    _RESIZE_JUMP_PX = 200

    def __init__(self, root: tk.Tk, storage: Storage, engine: AlarmEngine, tray=None):
        # 1.3.0：构造时快照主题调色板，深色模式下所有 tk.Frame/Label 显式取色
        self._p = palette()
        self.root = root
        # 2.1.3：日程条目悬停气泡（半透明，显示完整备注/原通知）
        self._tip = HoverTooltip(root)
        self.storage = storage
        self.engine = engine
        self.tray = tray
        self.selected_date = datetime.date.today()
        self._viewing_today = True  # 是否正查看"今天"：跨天自动跳回今天的前提
        self._day_events: list[Event] = []
        self._cal_hidden = False
        self._split_ratio = 0.5  # 左右窗口所占比例（默认 1:1），缩放/拖动时按此强制保持
        self._note_windows: dict[int, StickyNoteWindow] = {}  # 便签窗口实例：note_id -> 窗口
        self._manager_dialog = None  # 打开中的便签管理面板（供便签关闭时反向刷新）
        self._sash_after_id = None  # sash 拖动节流：待执行的 _apply_split 的 after id
        self._last_root_w = None    # 上一轮 root 宽度，用于检测大跳变（F4）
        # 启动门控：初始化完成前（_build/_show_today 之后）不响应大跳变立即重排，
        # 避免窗口刚映射、界面未就绪时重排干扰初始化（偶发"启动空白/无响应"）。
        self._ready = False
        # 立即重排防重入：Configure 风暴时只执行一次
        self._relayout_busy = False
        self._build()
        self._show_today()
        self._ready = True

    def _build(self):
        self.root.title(f"{APP_NAME} v{VERSION}")
        # 恢复上次记忆的窗口位置/大小（首次启动或记忆损坏时回退到默认最大化）。
        self._restore_geometry()

        tb = tk.Frame(self.root, bg=self._p["bg"], highlightbackground=self._p["line"], highlightthickness=1)
        tb.pack(side="top", fill="x", padx=4, pady=4)
        self._tb = tb
        # 工具栏按钮全部收集到列表，由 _relayout_toolbar 按当前可用宽度流式换行重排；
        # 窗口拖窄时自动换到下一行，彻底避免右侧按钮被裁切「缩没」。
        self._tb_buttons = []
        # 2.0.7：取消组间额外间距——所有按钮间距统一，缩放/换行时右边界可对齐
        # 2.0.4：按钮按功能类型分组排序（组内按使用频率/动作性质）
        # 1) 日程管理（主操作，深蓝）：新建 > 编辑 > 删除（破坏性操作放末位）
        self._tb_buttons.append(ttk.Button(tb, text="新建日程", command=self._on_new))
        self._tb_buttons.append(ttk.Button(tb, text="编辑日程", command=self._on_edit))
        self._tb_buttons.append(ttk.Button(tb, text="删除日程", command=self._on_delete))
        # 2) 智能录入与查找（灰蓝）
        self._tb_buttons.append(
            ttk.Button(tb, text="识别日程", command=self._on_import_schedule,
                       style="Recognize.TButton")
        )
        self._tb_buttons.append(
            ttk.Button(tb, text="全局搜索", command=self._on_search, style="Tool.TButton")
        )
        # 3) 便签（绿）
        self._tb_buttons.append(
            ttk.Button(tb, text="新建便签", command=self._on_new_note, style="Note.TButton")
        )
        self._tb_buttons.append(
            ttk.Button(tb, text="便签管理", command=self._on_manage_notes, style="Note.TButton")
        )
        # 4) 视图与系统（灰蓝）：视图切换 > 窗口操作 > 设置/关于
        self._btn_cal_toggle = ttk.Button(
            tb, text="隐藏日历", command=self._on_toggle_calendar, style="Tool.TButton"
        )
        self._tb_buttons.append(self._btn_cal_toggle)
        self._tb_buttons.append(
            ttk.Button(tb, text="隐藏托盘", command=self._on_minimize, style="Tool.TButton")
        )
        self._tb_buttons.append(
            ttk.Button(tb, text="系统设置", command=self._on_settings, style="Tool.TButton")
        )
        # 2.0.16：使用提示移到工具栏最后，单独琥珀橙样式；展开内容显示在工具栏下方
        self._btn_hint = ttk.Button(
            tb, text="使用提示", command=self._toggle_hint, style="Hint.TButton"
        )
        self._tb_buttons.append(self._btn_hint)
        # 2.0.7：关于软件移入「系统设置」对话框，工具栏少一个低频按钮
        # 2.0.8：Tk 默认 width=-11 把按钮撑到 11 字符宽（实测 87px vs 四字 48px）；
        # 统一收到 9 字符（≈73px，比原来省约一个字宽），文字由 ttk 默认居中
        for _b in self._tb_buttons:
            _b.configure(width=9)
        tb.bind("<Configure>", lambda e: self._schedule_throttled("_relayout_after_id", self._relayout_toolbar))
        self._relayout_toolbar()

        # 2.0.16：使用提示按钮已并入工具栏最后；展开面板默认收起，点按钮插到工具栏下方
        self.hint_expanded = False
        self._hint_panel = ttk.Frame(self.root)
        self.hint_label = ttk.Label(
            self._hint_panel, text="", font=FONT_NORMAL, justify="left", anchor="w",
            padding=(8, 4),
        )
        self.hint_label.pack(fill="x")
        self.hint_label.bind(
            "<Configure>",
            lambda e: self.hint_label.configure(wraplength=max(320, e.width - 16)),
        )

        # 主区域：grid 三列（左月历 | 可拖动分隔条 | 右事件），左右可拖动调宽，
        # 且隐藏/显示日历用 grid_remove/grid 切换，不依赖 PanedWindow 动态增删（跨 Tk 版本更稳）
        self.split_frame = tk.Frame(self.root, bg=self._p["bg"])
        self.split_frame.pack(side="top", fill="both", expand=True, padx=4, pady=4)
        # 月历区：包一层带边框容器，便于与右侧区分
        self.cal_frame = tk.Frame(
            self.split_frame, bg=self._p["bg"], highlightbackground=self._p["line"], highlightthickness=1
        )
        self.cal = MonthCalendar(
            self.cal_frame,
            on_day_click=self._on_day_selected,
            on_day_double_click=self._on_day_double_clicked,
        )
        self.cal.pack(fill="both", expand=True, padx=4, pady=4)
        self.cal_frame.grid(row=0, column=0, sticky="nsew")
        # 可拖动分隔条：拖动调节左右窗口宽度
        self.sash = tk.Frame(
            self.split_frame, width=6, bg=self._p["line"], cursor="sb_h_double_arrow"
        )
        self.sash.grid(row=0, column=1, sticky="ns")
        self.sash.bind("<B1-Motion>", self._on_sash_drag)
        # 右侧事件区：同样包边框容器
        right = tk.Frame(
            self.split_frame, bg=self._p["bg"], highlightbackground=self._p["line"], highlightthickness=1
        )
        right.grid(row=0, column=2, sticky="nsew")
        self.split_frame.grid_columnconfigure(0, weight=1)
        self.split_frame.grid_columnconfigure(1, weight=0)
        self.split_frame.grid_columnconfigure(2, weight=1)
        self.split_frame.grid_rowconfigure(0, weight=1)
        # resize 去抖：拖动窗口时 <Configure> 每帧触发，合并到 40ms 后执行一次
        # （性能：直接每帧 grid_columnconfigure 是 resize 卡顿来源之一）
        self.split_frame.bind(
            "<Configure>", lambda e: self._schedule_throttled("_apply_split_after_id", self._apply_split)
        )
        self.right = right

        self.date_label = ttk.Label(right, text="", font=FONT_DETAIL_TITLE)
        self.date_label.pack(side="top", fill="x", padx=6, pady=4)
        # 右侧事件列表：可滚动容器，逐行 Label + Separator 横线（避免 Text 嵌窗口导致点击失灵）
        # 2.0.7：日程列表包进 Canvas + 垂直滚动条——条目多或窗口缩小时可滚动，不再裁切
        self.list_wrap = tk.Frame(right, bg=self._p["panel"])
        self.list_wrap.pack(side="top", fill="both", expand=True, padx=6, pady=4)
        self.list_canvas = tk.Canvas(
            self.list_wrap, bg=self._p["panel"], highlightthickness=0, borderwidth=0
        )
        self.list_scroll = ttk.Scrollbar(
            self.list_wrap, orient="vertical", command=self.list_canvas.yview
        )
        self.list_canvas.configure(yscrollcommand=self.list_scroll.set)
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_scroll.pack(side="right", fill="y")
        self.list_frame = tk.Frame(self.list_canvas, bg=self._p["panel"])
        self._list_win = self.list_canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw"
        )
        self.list_frame.bind(
            "<Configure>",
            lambda e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")),
        )
        self.list_canvas.bind("<Configure>", self._on_list_canvas_configure)
        self.list_canvas.bind("<MouseWheel>", self._on_list_wheel)
        self._row_widgets = []  # 刷新时需销毁的子控件（行 + 分隔线）
        self._row_meta = []     # 每行元数据：{row, label, event, idx}
        self._selected_id = None
        self._struck_font = tkfont.Font(font=FONT_DETAIL)
        self._struck_font.config(overstrike=True)

        self.status = ttk.Label(self.root, text="", relief="sunken", anchor="w")
        self.status.pack(side="bottom", fill="x")

        # 每 60 秒触发一次周期刷新（让 snooze 倒计时与删除线随时间自动更新）
        self.root.after(60000, self._periodic_refresh)
        # 最大化/还原等一次性大跳变：立即重排，避免内容被拉伸闪烁（F4）
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        # 2.0.2：把选中文字或文件拖到窗口即进入识别流程
        self._drop_enabled = enable_drop(self.root, self._on_dropped_payload)
        # 2.0.13：常驻提示条写清复制自动识别规则与拖放支持格式
        self._set_onboarding_hint()
        # 2.0.3：剪贴板监听（复制通知后自动识别），设置里可关
        self._clip_watcher = None
        try:
            if self.storage.get_setting(KEY_CLIPBOARD_WATCH, "1") == "1":
                self._start_clipboard_watch()
            else:
                log.info("剪贴板监听：设置已关闭")
        except Exception:  # noqa: BLE001
            log.exception("启动剪贴板监听失败")

    def _set_onboarding_hint(self):
        """2.0.13：主界面常驻新手提示（复制识别/只提示一次/拖放格式/使用说明入口）。"""
        if getattr(self, "_drop_enabled", False):
            drag = (
                f"也可把选中的文字或文件拖进窗口识别：支持 {SUPPORTED_FORMATS_TEXT}"
                "（不支持 PDF；微信不能拖出文字，请复制）。"
            )
        else:
            drag = (
                "当前环境拖放不可用，可点「识别日程」粘贴或选择文件："
                f"{SUPPORTED_FORMATS_TEXT}（不支持 PDF）。"
            )
        text = (
            "提示：复制含「日期+时间」的通知会自动弹出识别窗口"
            "（同一内容只提示一次；隐藏到托盘也生效；启动前已在剪贴板的内容不触发）。\n"
            + drag + "\n"
            "识别窗口打开时仍可继续复制新通知（会询问是否替换当前内容）或把文字/文件直接拖进识别窗口。\n"
            "双击月历日期可新建日程，右键日程可编辑/删除；更多用法见「系统设置 → 使用说明」。"
        )
        try:
            self.hint_label.config(text=text)
        except Exception:  # noqa: BLE001
            pass

    def _toggle_hint(self):
        """2.0.16：展开/收起新手提示；按钮在工具栏末尾，展开面板插在工具栏正下方。"""
        try:
            self.hint_expanded = not getattr(self, "hint_expanded", False)
            if self.hint_expanded:
                self._btn_hint.config(text="收起提示")
                self._hint_panel.pack(
                    side="top", fill="x", padx=4, pady=(0, 4), after=self._tb
                )
            else:
                self._btn_hint.config(text="使用提示")
                self._hint_panel.pack_forget()
        except Exception:  # noqa: BLE001
            pass

    def _show_today(self):
        today = datetime.date.today()
        self.selected_date = today
        self.cal.render(today.year, today.month)
        self.cal.set_today_callback(self._show_today)
        self.cal.set_month_change_callback(self._on_month_changed)
        self.refresh()

    def _on_month_changed(self):
        """切月（上/下月）后按新月份重算事件高亮并刷新日历颜色。

        切月按钮只触发 calendar_view 内部 render，不会走 refresh()，
        故需在此单独重算当月事件日期集合并 set_highlight，否则高亮停留在旧月份，
        要手动点一下才出现（用户在 1.1.17 后反馈）。不改变选中日期与右侧列表。
        """
        try:
            events = self.storage.get_all_events()
            y, m = self.cal.get_year_month()
            self.cal.set_highlight(self._compute_highlight(events, y, m))
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _compute_highlight(events, year: int, month: int) -> set:
        """按月份汇总所有「启用」事件的发生日期，供日历高亮。

        已禁用事件不计入：否则日历格子仍按生效样式上色（右侧列表却已灰显
        「已禁用」），视觉上误导为"会响"。（1.2.4 修复）
        """
        highlight: set = set()
        for e in events:
            if not e.enabled:
                continue
            for occ in Recurrence.occurrences_in_month(e, year, month):
                highlight.add(occ)
        return highlight

    def show_missed_today(self, items):
        """展示「今日错过提醒」面板（由引擎在启动/唤醒时发现错过事件后回调）。

        1.3.0：注入「提醒我一次」回调，面板上可把错过项补响（复用 snooze 队列）。
        """
        if not hasattr(self, "_missed") or self._missed is None:
            self._missed = MissedDialog(self.root, on_remind=self.engine.remind_missed)
        self._missed.show(items)

    def _on_day_selected(self, d: datetime.date):
        self.selected_date = d
        # 只有选中的是"今天"才视为正查看今天；手动翻到别的日期则跨天不再自动跳回
        self._viewing_today = (d == datetime.date.today())
        self.refresh()

    def _on_day_double_clicked(self, d: datetime.date):
        """月在历上双击某天：选中该天并直接弹出新增事件窗口。"""
        self._on_day_selected(d)
        self._on_new()

    def _on_list_canvas_configure(self, event):
        """Canvas 宽度变化时让内层列表同宽，并重算换行宽度与滚动区。"""
        try:
            self.list_canvas.itemconfigure(self._list_win, width=event.width)
            self._update_wraplength()
        except Exception:  # noqa: BLE001
            pass

    def _on_list_wheel(self, event):
        try:
            self.list_canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:  # noqa: BLE001
            pass

    def _close_row_menu(self):
        """关闭日程右键菜单并解绑外部点击监听（2.0.9）。"""
        win = getattr(self, "_row_menu_win", None)
        if win is not None:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._row_menu_win = None
        bid = getattr(self, "_row_menu_bind", None)
        if bid is not None:
            try:
                self.root.unbind("<Button-1>", bid)
            except Exception:  # noqa: BLE001
                pass
            self._row_menu_bind = None

    def _on_row_menu(self, event, idx: int):
        """2.0.9：日程条目右键菜单（编辑 / 删除），自定义非阻塞 Toplevel。

        不能用 tk.Menu.tk_popup：Windows 下它走 Win32 TrackPopupMenu，**模态阻塞
        主事件循环**——首次启动窗口尚未画完时右键，主窗口停住重绘、屏幕上只剩
        菜单、什么都点不了（用户实测 + fault.log 主线程停在 tk_popup）。
        """
        self._select(idx)
        self._close_row_menu()
        p = self._p
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        frame = tk.Frame(win, bg=p["panel"], highlightbackground=p["line"],
                         highlightthickness=1)
        frame.pack()

        def _make(text, command):
            btn = tk.Button(
                frame, text=text, font=FONT_NORMAL, bd=0, relief="flat",
                bg=p["panel"], fg=p["text"], activebackground=p["event"],
                activeforeground=p["text"], cursor="hand2", anchor="w",
                width=8, padx=10, pady=6,
                command=lambda: (self._close_row_menu(), command()),
            )
            btn.pack(fill="x")
            btn.bind("<Enter>", lambda ev, w=btn: w.config(bg=p["event"]))
            btn.bind("<Leave>", lambda ev, w=btn: w.config(bg=p["panel"]))
            return btn

        _make("编辑日程", self._on_edit)
        _make("删除日程", self._on_delete)

        win.update_idletasks()
        mw, mh = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, min(int(getattr(event, "x_root", 0)), max(0, sw - mw)))
        y = max(0, min(int(getattr(event, "y_root", 0)), max(0, sh - mh)))
        win.geometry(f"{mw}x{mh}+{x}+{y}")
        win.bind("<Escape>", lambda e: self._close_row_menu())
        self._row_menu_win = win
        try:
            self._row_menu_bind = self.root.bind(
                "<Button-1>", lambda e: self._close_row_menu(), add="+"
            )
        except Exception:  # noqa: BLE001
            self._row_menu_bind = None
        try:
            win.focus_force()
        except Exception:  # noqa: BLE001
            pass

    def _update_wraplength(self):
        """右侧列表宽度变化时，让每行文字自动换行宽度跟随。"""
        w = max(60, self.list_canvas.winfo_width() - 12)
        for meta in self._row_meta:
            try:
                meta["label"].config(wraplength=w)
            except Exception:  # noqa: BLE001
                pass

    def _relayout_toolbar(self):
        """工具栏按钮按当前宽度流式换行：一行放不下就换到下一行，窗口再窄也不丢按钮。

        用 grid 重排；按钮宽度用 winfo_reqwidth() 估算（理想宽度，不依赖已渲染尺寸）。
        直接 grid(row, col) 覆盖旧位置而非先 grid_forget 再重排：forget 会让按钮
        消失一帧（最大化/还原时表现为黑闪），直接移动则布局平滑。
        """
        tb = self._tb
        tb_w = tb.winfo_width()
        if tb_w <= 1:
            # 窗口尚未映射（启动早期）：先按单行排布，保证按钮一显示就可见。
            # 若这里直接 return，按钮从未 grid，窗口显示时工具栏就是空的
            # （"打开就按钮消失"的诱因之一）；等真实宽度到了再按宽度换行重排。
            for col, b in enumerate(self._tb_buttons):
                b.grid(row=0, column=col, padx=2, pady=2, sticky="w")
            return
        x = 0
        row = 0
        col = 0
        for b in self._tb_buttons:
            # 2.0.7：所有按钮统一 padx=2 / pady=2，缩放换行时右边界对齐
            w = b.winfo_reqwidth() + 4  # padx 2*2
            if col > 0 and x + w > tb_w:
                row += 1
                col = 0
                x = 0
            b.grid(row=row, column=col, padx=2, pady=2, sticky="w")
            x += w
            col += 1

    def _apply_split(self):
        """按 _split_ratio 强制左右两栏半宽，与窗口大小无关（保证缩放时始终保持比例）。

        Tk 的 grid 权重算法只在“有盈余空间”时按权重分配，窗口缩小时盈余变负、
        左右栏会各自保住内容最小宽度，导致窄窗时右侧被挤出。这里改用 minsize 显式
        锁死左右半宽：无论窗口多大，左右都严格按 _split_ratio 分配，从而始终 1:1（或
        拖动后保持所设比例）。
        """
        w = self.split_frame.winfo_width()
        sash_w = 6
        if self._cal_hidden:
            # 隐藏日历：左侧与分隔条移除，右侧撑满
            self.split_frame.grid_columnconfigure(0, weight=0, minsize=0)
            self.split_frame.grid_columnconfigure(2, weight=1, minsize=0)
            return
        if w <= sash_w + 1:
            return
        avail = w - sash_w
        left = int(avail * self._split_ratio)
        # 左栏月历最小宽度：缩小窗口时保证日历完整可读，不被右侧挤压没（F2）。
        left = max(self._CAL_MIN_W, left)
        if left > avail:  # 极端窄窗兜底（窗口小于 minsize 时理论上不会到）
            left = avail
        right_w = avail - left
        # 两列均 weight=1 且 minsize 锁成左右半宽：总 minsize≈avail，盈余≈0，
        # 于是左右严格按比值均分；内容（如压缩后的月历）小于该半宽时也不会被挤没。
        self.split_frame.grid_columnconfigure(0, weight=1, minsize=left)
        self.split_frame.grid_columnconfigure(2, weight=1, minsize=right_w)

    def _on_toggle_calendar(self):
        if self._cal_hidden:
            # 恢复日历：先置状态标志，再 grid() 还原并据此重排（默认 1:1）
            self._cal_hidden = False
            self.cal_frame.grid()
            self.sash.grid()
            self._apply_split()
            self._btn_cal_toggle.config(text="隐藏日历")
        else:
            # 隐藏日历：先置状态标志，再 grid_remove() 移除月历与分隔条，右侧事件栏撑满
            self._cal_hidden = True
            self.cal_frame.grid_remove()
            self.sash.grid_remove()
            self._apply_split()
            self._btn_cal_toggle.config(text="显示日历")

    def _on_sash_drag(self, event):
        """拖动中间分隔条，更新左右比例并节流重排（该比例在后续任意窗口缩放中保持不变）。

        用 root.after(16ms) 合并高频鼠标移动事件，避免每次 Motion 都触发
        grid_columnconfigure 重排（拖动时可能每秒 60+ 次）。
        最后一次拖动一定会触发 _apply_split（after 回调不会被取消）。
        """
        try:
            fr_x = self.split_frame.winfo_rootx()
            total = self.split_frame.winfo_width()
            if total <= 1:
                return
            left_w = event.x_root - fr_x - 3  # 3 ≈ 分隔条半宽
            # 左侧占比限制在 5%~95%，配合日历自适应字号可大幅压缩
            self._split_ratio = max(0.05, min(0.95, left_w / total))
            # 节流：取消上一个待执行的重排，重新调度 16ms 后执行
            if self._sash_after_id is not None:
                try:
                    self.root.after_cancel(self._sash_after_id)
                except Exception:  # noqa: BLE001
                    pass
            self._sash_after_id = self.root.after(16, self._do_apply_split)
        except Exception:  # noqa: BLE001
            pass

    def _do_apply_split(self):
        """节流回调：执行实际重排并清空 after id。"""
        self._sash_after_id = None
        self._apply_split()

    def _schedule_throttled(self, key: str, fn):
        """resize 抑制：拖动窗口期间完全跳过重排，松手 250ms 后执行一次最终布局。

        常规做法（Windows 原生应用同理）：拖动时内容由系统位图缩放跟随（不重排），
        松手后再重排为清晰布局。若去抖时间太短（如 40ms），慢拖时会在拖动中反复
        触发"合并全量重排"，每次重排又连锁触发 <Configure>，反而更卡（1.2.8 教训）。
        250ms 保证持续拖动（Configure 间隔 <250ms）时定时器一直被重置、永不在
        拖动中触发，只在你停下后执行一次最终重排。
        """
        aid = getattr(self, key, None)
        if aid is not None:
            try:
                self.root.after_cancel(aid)
            except Exception:  # noqa: BLE001
                pass
        setattr(self, key, self.root.after(250, lambda: self._run_throttled(key, fn)))

    def _run_throttled(self, key: str, fn):
        setattr(self, key, None)
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass

    def _on_root_configure(self, ev):
        """最大化/还原等大尺寸跳变时立即重排，避免 250ms 抑制期间内容被拉伸闪烁。

        拖动窗口是连续小变化（每帧几像素），走 250ms 抑制；最大化/最小化是一次性
        大跳变（数百像素），等 250ms 会让旧内容先被系统拉伸显示再突变 → 闪动。

        启动门控：初始化完成前（self._ready=False）不响应，避免窗口刚映射、界面未
        就绪时重排干扰初始化（偶发"启动空白/无响应"的防御）。
        """
        if ev.widget is not self.root:
            return
        if not self._ready:
            return
        if self._relayout_busy:
            return
        w = ev.width
        last = self._last_root_w
        self._last_root_w = w
        if last is None:
            return
        if abs(w - last) > self._RESIZE_JUMP_PX:
            self._immediate_relayout()

    def _immediate_relayout(self):
        """立即执行全部重排（跳过 250ms 抑制）：先取消各节流定时器，再同步执行。

        防重入：Configure 风暴期间只执行一次；异常全部吞掉并记日志（用于定位偶发
        "启动空白"问题）。
        """
        if self._relayout_busy:
            return
        self._relayout_busy = True
        try:
            for key in ("_apply_split_after_id", "_relayout_after_id", "_wraplength_after_id"):
                aid = getattr(self, key, None)
                if aid is not None:
                    try:
                        self.root.after_cancel(aid)
                    except Exception:  # noqa: BLE001
                        pass
                    setattr(self, key, None)
            if getattr(self, "cal", None) is not None:
                aid = getattr(self.cal, "_adapt_after_id", None)
                if aid is not None:
                    try:
                        self.root.after_cancel(aid)
                    except Exception:  # noqa: BLE001
                        pass
                    self.cal._adapt_after_id = None
            try:
                self._apply_split()
                self._relayout_toolbar()
                self._update_wraplength()
                if getattr(self, "cal", None) is not None:
                    self.cal._do_adapt()  # 立即按新尺寸重画日历
            except Exception:  # noqa: BLE001
                import logging
                logging.getLogger("main_window").exception("立即重排异常")
        finally:
            self._relayout_busy = False

    def refresh(self):
        self._close_row_menu()  # 2.0.9：列表重建前先收起残留的右键菜单
        try:
            self._tip.hide_now()  # 2.1.3：列表重建前先收起悬停气泡
        except Exception:  # noqa: BLE001
            pass
        now = datetime.datetime.now()
        events = self.storage.get_all_events()
        y, m = self.cal.get_year_month()
        highlight = self._compute_highlight(events, y, m)

        day_events = []
        for e in events:
            occs = Recurrence.occurrences_in_month(
                e, self.selected_date.year, self.selected_date.month
            )
            if self.selected_date in occs:
                day_events.append(e)
        day_events.sort(key=lambda e: e.time)

        # snooze（稍后再提醒）队列：event_id -> 到期时间
        snoozed = {}
        try:
            snoozed = self.engine.get_snoozed()
        except Exception:  # noqa: BLE001
            pass

        # 渲染签名：若与上次完全一致，说明视觉无变化（snooze 倒计时分钟数、删除线是否过点、
        # 选中项、日历标记均未变），跳过整块销毁+重建，消除每 60 秒周期刷新的闪屏。
        sig_parts = []
        for e in day_events:
            finished = (e.id not in snoozed) and (
                datetime.datetime.combine(self.selected_date, e.time) < now
            )
            smark = ""
            if e.id in snoozed:
                secs = (snoozed[e.id] - now).total_seconds()
                smark = f"~{max(1, round(secs / 60))}m"
            sig_parts.append((e.id, str(e.time), e.title, e.recurrence,
                              bool(e.enabled), finished, smark,
                              getattr(e, "label_color", "")))
        sig = (tuple(sig_parts),
               self.selected_date.isoformat(), tuple(sorted(highlight)))

        self._day_events = day_events
        # 状态栏计数始终刷新（仅 config 文本，不重建控件，不会闪）
        try:
            ndue = len(self.engine.next_due_map())
            self.status.config(text=f"共 {len(events)} 个事件 | 即将提醒 {ndue} 个")
        except Exception:  # noqa: BLE001
            pass

        # 日历事件高亮：仅对当月按钮做“样式重绘”（b.config，不销毁重建，无闪屏），
        # 必须每次刷新都执行。否则 render() 重建按钮时用了上个月的陈旧高亮集合，
        # 若下方因签名未变提前 return，日历会残留错误高亮/无高亮
        # （点“今天”从其他月份跳回当月后颜色不刷新，即 1.1.19 修复的现象）。
        self.cal.set_highlight(highlight)
        self.date_label.config(text=self.selected_date.strftime("%Y 年 %m 月 %d 日"))

        if sig == getattr(self, "_last_render_sig", None):
            return  # 仅右侧列表等重内容无变化，跳过重建（不重建则无闪屏）
        self._last_render_sig = sig

        # 销毁旧的行与分隔线
        for w in self._row_widgets:
            try:
                w.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._row_widgets = []
        self._row_meta = []

        for i, e in enumerate(day_events):
            rec = RECURRENCE_LABELS.get(e.recurrence, "")
            dis = " (已禁用)" if not e.enabled else ""
            # 稍后再提醒：追加提示并淡黄底色区分
            snooze_mark = ""
            row_bg = self._p["panel"]
            if e.id is not None and e.id in snoozed:
                secs = (snoozed[e.id] - datetime.datetime.now()).total_seconds()
                mins = max(1, round(secs / 60))
                snooze_mark = f"（约{mins}分钟后再次提醒）"
                row_bg = "#FFF4D6"
            # 已结束（时间已过且未 snooze）的事件：删除线 + 灰字；snoozed 事件永不标记删除线
            finished = (e.id not in snoozed) and (datetime.datetime.combine(self.selected_date, e.time) < now)
            lbl_font = self._struck_font if finished else FONT_DETAIL
            lbl_fg = self._p["muted"] if finished else self._p["text"]
            row_bg = row_bg  # 保持：snoozed 黄色优先，否则白底（self._p["panel"] 已在上面赋值）
            text = f"{e.time.strftime('%H:%M')} {e.title}{rec}{dis}{snooze_mark}"

            row = tk.Frame(self.list_frame, bg=row_bg, cursor="hand2")
            row.pack(side="top", fill="x")
            # 1.3.0：事件标签色条（左侧 4px），仅作视觉分组
            bar = None
            if getattr(e, "label_color", ""):
                bar = tk.Frame(row, width=8, bg=e.label_color)  # 2.0.7：4px→8px，更显眼
                bar.pack(side="left", fill="y")
                self._row_widgets.append(bar)
            lbl = tk.Label(
                row, text=text, font=lbl_font, bg=row_bg, fg=lbl_fg,
                anchor="w", justify="left", wraplength=200, padx=4, pady=6,
            )
            lbl.pack(side="left", fill="both", expand=True)
            # 单击选中、双击编辑（行与文字都绑定，避免点到缝隙失效）
            row.bind("<Button-1>", lambda ev, idx=i: self._select(idx))
            lbl.bind("<Button-1>", lambda ev, idx=i: self._select(idx))
            row.bind("<Button-3>", lambda ev, idx=i: self._on_row_menu(ev, idx))
            lbl.bind("<Button-3>", lambda ev, idx=i: self._on_row_menu(ev, idx))
            row.bind("<MouseWheel>", self._on_list_wheel)
            lbl.bind("<MouseWheel>", self._on_list_wheel)
            # 2.1.5：双击编辑前先收起气泡（避免模态编辑框打开时气泡还浮在上面）
            row.bind("<Double-1>", lambda ev, idx=i: (
                self._tip.hide_now(), self._select(idx), self._on_edit()))
            lbl.bind("<Double-1>", lambda ev, idx=i: (
                self._tip.hide_now(), self._select(idx), self._on_edit()))
            # 2.1.3：悬停显示完整内容（标题/日期/重复/提前/状态/完整备注含原通知）；
            # 行、文字、色条共用同一气泡，移入移出用延迟避免闪烁
            tip_targets = [w for w in (row, lbl, bar) if w is not None]
            self._tip.attach(
                tip_targets,
                lambda ev=e, fin=finished, sm=snooze_mark: format_event_tooltip(
                    ev, self.selected_date, finished=fin, snooze_text=sm
                ),
            )
            self._row_widgets.append(row)
            self._row_meta.append({"row": row, "label": lbl, "event": e, "idx": i,
                                   "base_bg": row_bg, "base_fg": lbl_fg, "base_font": lbl_font})

            # 事件之间插入横线分隔（最后一条后不加）
            if i < len(day_events) - 1:
                sep = ttk.Separator(self.list_frame, orient="horizontal")
                sep.pack(side="top", fill="x")
                self._row_widgets.append(sep)

        # 周期刷新/重建后恢复选中高亮（按 event.id 匹配，跨刷新保持）
        for meta in self._row_meta:
            ev = meta["event"]
            if self._selected_id is not None and ev.id == self._selected_id:
                meta["row"].config(bg=self._p["primary"])
                meta["label"].config(bg=self._p["primary"], fg="white",
                                     font=self._struck_font if (ev.id not in snoozed and datetime.datetime.combine(self.selected_date, ev.time) < now) else FONT_DETAIL)

        self._update_wraplength()

    def _periodic_refresh(self):
        """每 60 秒刷新：跨天且正查看『今天』时自动跳回当天并重渲染月历；否则仅刷新右侧列表。

        修复：以前只调 refresh()，而 refresh() 不重渲染月历、也不更新 selected_date，
        导致 1 号开着、2 号从托盘打开仍显示 1 号（需手动点日历才刷新）。
        """
        try:
            today = datetime.date.today()
            if today != self.selected_date and self._viewing_today:
                self._show_today()  # 跨天 + 正看今天 → 跳回今天并重渲染月历
            else:
                self.refresh()
        except Exception:  # noqa: BLE001
            pass
        self.root.after(60000, self._periodic_refresh)

    def _select(self, idx: int):
        self._selected_id = self._day_events[idx].id if 0 <= idx < len(self._day_events) else None
        for meta in self._row_meta:
            if meta["idx"] == idx:
                meta["row"].config(bg=self._p["primary"])
                meta["label"].config(bg=self._p["primary"], fg="white")
            else:
                bg = meta.get("base_bg", self._p["panel"])
                fg = meta.get("base_fg", self._p["text"])
                font = meta.get("base_font", FONT_DETAIL)
                meta["row"].config(bg=bg)
                meta["label"].config(bg=bg, fg=fg, font=font)

    def _selected_event(self) -> Event | None:
        if self._selected_id is None:
            return None
        for meta in self._row_meta:
            if meta["event"].id == self._selected_id:
                return meta["event"]
        return None

    def _on_new(self):
        if getattr(self, "_event_dialog_open", False):
            return  # 已有事件对话框打开（快速双击连点），忽略重入（C8）
        self._event_dialog_open = True
        try:
            dlg = EventDialog(self.root, None, default_date=self.selected_date)
            e = dlg.show()
            if e:
                self.storage.add_event(e)
                self.refresh()
        finally:
            self._event_dialog_open = False

    def _on_edit(self):
        if getattr(self, "_event_dialog_open", False):
            return  # 已有事件对话框打开（快速双击连点），忽略重入（C8）
        e = self._selected_event()
        if e is None:
            messagebox.showinfo("提示", "请先在右侧列表选择要编辑的事件")
            return
        self._event_dialog_open = True
        try:
            dlg = EventDialog(self.root, e)
            updated = dlg.show()
            if updated:
                self.storage.update_event(updated)
                # 编辑后清掉引擎对该事件的旧内存态（snooze/active/last），
                # 避免旧状态残留导致到点误弹或被跳过（B4）
                self.engine.invalidate(updated.id)
                # 2.0.8：强制重绘——否则只改标签色/提前量时渲染签名不变，列表不刷新
                self._last_render_sig = None
                self.refresh()
        finally:
            self._event_dialog_open = False

    def _on_delete(self):
        e = self._selected_event()
        if e is None:
            messagebox.showinfo("提示", "请先在右侧列表选择要删除的事件")
            return
        if messagebox.askyesno("确认", f"确定删除事件「{e.title}」？"):
            self.storage.delete_event(e.id)
            self.engine.invalidate(e.id)
            self.refresh()

    def _start_clipboard_watch(self):
        if self._clip_watcher is None:
            self._clip_watcher = ClipboardWatcher(self.root, self._on_clipboard_hit)
        self._clip_watcher.start()
        log.info("剪贴板监听：已启用（每 %dms 检查一次）",
                 self._clip_watcher.interval_ms)

    def _set_clipboard_watch(self, enabled: bool):
        """设置里勾选/取消「复制通知后自动识别」，即时生效。"""
        if enabled:
            self._start_clipboard_watch()
        elif self._clip_watcher is not None:
            self._clip_watcher.stop()
            log.info("剪贴板监听：已停用")

    def _on_clipboard_hit(self, text: str):
        """剪贴板里识别到日程：已有识别窗打开时不重复弹，避免打断。"""
        dlg = getattr(self, "_import_dialog", None)
        if dlg is not None:
            try:
                if dlg.win is not None and dlg.win.winfo_exists():
                    # 2.0.15：识别窗口开着时继续监听；有内容先询问是否替换，再填入并重新识别
                    dlg.load_text(text, confirm=True)
                    dlg.bring_to_front()
                    return
            except Exception:  # noqa: BLE001
                pass
        log.debug("剪贴板命中后打开识别窗口（len=%d）", len(text or ""))
        self._on_dropped_payload(text)

    def _on_dropped_payload(self, text: str):
        """拖放内容 -> 打开识别对话框并自动识别（复用同一入口）。"""
        old = getattr(self, "_import_dialog", None)
        if old is not None:
            try:
                if old.win is not None and old.win.winfo_exists():
                    # 2.0.15：已有识别窗时复用同一个窗口；有内容先询问是否替换
                    old.load_text(text, confirm=True)
                    old.bring_to_front()
                    return
            except Exception:  # noqa: BLE001
                pass
            try:
                old.win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._import_dialog = None
        dlg = ImportDialog(self.root, self.storage, on_created=self.refresh,
                           initial_text=text)
        self._import_dialog = dlg
        dlg.show()

    def _on_import_schedule(self):
        """V2.0：粘贴会议通知 -> 识别 -> 预览确认 -> 创建。"""
        dlg = getattr(self, "_import_dialog", None)
        if dlg is not None:
            try:
                if dlg.win is not None and dlg.win.winfo_exists():
                    dlg.bring_to_front()
                    return
            except Exception:  # noqa: BLE001
                pass
            self._import_dialog = None
        dlg = ImportDialog(self.root, self.storage, on_created=self.refresh)
        self._import_dialog = dlg
        dlg.show()

    def _on_search(self):
        """全局搜索（1.3.0）：跨事件标题/备注/日期与便签正文。"""
        dlg = getattr(self, "_search_dialog", None)
        if dlg is not None:
            try:
                dlg.win.lift()
                return
            except Exception:  # noqa: BLE001
                self._search_dialog = None
        dlg = SearchDialog(self.root, self.storage, on_pick=self._on_search_pick)
        self._search_dialog = dlg
        dlg.show()

    def _on_search_pick(self, kind: str, obj):
        """搜索结果双击：事件跳到该日期并选中；便签显示并置顶。"""
        if kind == "event":
            d = obj.date
            self.selected_date = d
            self._viewing_today = (d == datetime.date.today())
            self.cal.render(d.year, d.month)
            self._selected_id = obj.id
            self.refresh()
            try:
                self.cal.set_highlight(
                    self._compute_highlight(self.storage.get_all_events(), d.year, d.month)
                )
            except Exception:  # noqa: BLE001
                pass
        elif kind == "note":
            try:
                if getattr(obj, "hidden", False):
                    self.storage.show_note(obj.id)
                    obj.hidden = False
                self._spawn_note_window(obj)
            except Exception:  # noqa: BLE001
                pass

    def _on_settings(self):
        dlg = SettingsDialog(self.root, self.storage)
        # 1.2.18：设置里改轮询间隔后同步给运行中的引擎
        dlg.on_poll_changed = self.engine.set_poll_interval
        dlg.on_watch_changed = self._set_clipboard_watch
        dlg.show()
        self.refresh()

    # ---------- 窗口几何记忆 ----------
    def _restore_geometry(self):
        """按上次记忆恢复主窗口位置/大小；记忆缺失或异常则回退默认最大化。"""
        self.root.minsize(760, 520)
        is_zoomed, normal = decode_geometry(
            self.storage.get_setting(KEY_WIN_GEOMETRY, "")
        )
        self.root.geometry(normal)
        if is_zoomed:
            # 先设正常回退尺寸再最大化：避免从最大化还原时 Tk 无正常尺寸可回退而拉长
            try:
                self.root.state("zoomed")
            except Exception:  # noqa: BLE001
                pass

    def save_window_geometry(self):
        """把当前窗口位置/大小编码落盘，供下次启动恢复。"""
        try:
            st = self.root.state()
        except Exception:  # noqa: BLE001
            st = "normal"
        self.storage.set_setting(KEY_WIN_GEOMETRY, encode_geometry(st, self.root.geometry()))

    def _on_minimize(self):
        self.root.withdraw()

    def _on_about(self):
        show_about(self.root)

    # ---------- 便签 ----------
    def _spawn_note_window(self, note: Note):
        """创建（或聚焦已存在）一个便签窗口并登记到 _note_windows。"""
        if note.id in self._note_windows:
            try:
                self._note_windows[note.id].win.lift()
            except Exception:  # noqa: BLE001
                pass
            return
        win = StickyNoteWindow(
            self.root, self.storage, note,
            on_close=self._on_note_closed,
            on_color=self._on_note_changed,
            on_pin=self._on_note_changed,
        )
        self._note_windows[note.id] = win

    @staticmethod
    def _clamp_note_pos(x: int, y: int, sw: int, sh: int,
                        margin_x: int = 80, margin_y: int = 60) -> tuple[int, int]:
        """便签坐标夹取：保留多屏负坐标（副屏原位合法），仅限制在 ±一个屏幕尺寸内，
        防止断连显示器/窗口完全出屏时便签丢到不可见区域（C1/B12）。"""
        max_x = max(sw - margin_x, 0)
        max_y = max(sh - margin_y, 0)
        return max(-max_x, min(x, max_x)), max(-max_y, min(y, max_y))

    def _on_new_note(self):
        """新建便签：位置按已有数量偏移避免完全重叠（偏移量封顶，防无限出屏）；先入库拿 id 再弹窗。"""
        n = min(len(self._note_windows), 15)  # 偏移封顶：再多便签也不无限外推
        x = NOTE_DEFAULT_X + n * NOTE_NEW_OFFSET
        y = NOTE_DEFAULT_Y + n * NOTE_NEW_OFFSET
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = self._clamp_note_pos(x, y, sw, sh)
        color = self.storage.get_setting(KEY_NOTE_COLOR, DEFAULT_NOTE_COLOR) or DEFAULT_NOTE_COLOR
        note = Note(
            id=None, content="", x=x, y=y, w=NOTE_DEFAULT_W, h=NOTE_DEFAULT_H,
            color=color, pinned=True, hidden=False,
        )
        nid = self.storage.add_note(note)
        note.id = nid
        self._spawn_note_window(note)
        # 打开中的管理面板立即出现新便签；桌面便签编号重排
        self._refresh_manager_safe()
        self._refresh_open_note_numbers()

    def _on_manage_notes(self):
        """便签管理按钮：面板已开则关闭（隐藏），否则打开。避免每次都新弹一个窗口。"""
        if self._manager_dialog is not None:
            try:
                self._manager_dialog.win.destroy()
            except Exception:  # noqa: BLE001
                pass
            return
        cb = {
            "on_new": self._on_new_note,
            "on_show": self._restore_one,
            "on_hide": self._hide_one,
            "on_delete": self._delete_one,
            "on_clear": self._clear_all_notes,
        }
        NoteManagerDialog(self.root, self.storage, cb, owner=self)

    def _restore_notes(self):
        """启动时按设置恢复可见便签；坐标夹取到可见区（保留多屏负坐标，不强制拉回主屏）。"""
        try:
            if self.storage.get_setting(KEY_NOTE_RESTORE, "1") != "1":
                return
        except Exception:  # noqa: BLE001
            return
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        for note in self.storage.get_visible_notes():
            note.x, note.y = self._clamp_note_pos(note.x, note.y, sw, sh)
            self._spawn_note_window(note)
        self._refresh_open_note_numbers()

    def _refresh_manager_safe(self):
        """安全刷新管理面板（先判空 + 吞异常，避免操作已销毁窗口报错）。"""
        mgr = self._manager_dialog
        if mgr is not None:
            try:
                mgr.refresh()
            except Exception:  # noqa: BLE001
                pass

    def _on_note_changed(self, note_id: int = None):
        """便签在桌面发生状态变化（变色 / 钉 / 关闭）时，安全刷新管理面板。

        直接同步刷新即可——tkinter 单线程，在按钮回调里销毁/重建面板子控件是安全的，
        面板自身的 wait_window 循环在回调返回后照常继续。
        """
        self._refresh_manager_safe()

    def _on_note_closed(self, note_id: int):
        """便签窗口自行关闭后，从登记表移除；反向刷新管理面板并重排桌面便签编号。

        同步刷新：点 X 当场把面板对应行的「隐藏」按钮翻成「显示」，立即生效。
        """
        self._note_windows.pop(note_id, None)
        self._refresh_manager_safe()
        self._refresh_open_note_numbers()

    def _refresh_open_note_numbers(self):
        """便签集合变化后，重排所有桌面便签窗口标题条的 #编号（与管理面板一致）。"""
        for win in self._note_windows.values():
            try:
                win.update_number()
            except Exception:  # noqa: BLE001
                pass

    def _restore_one(self, note_id: int):
        """管理面板「显示」：取消隐藏并弹出窗口（坐标同样夹取，防副屏移除后找不到）。"""
        self.storage.show_note(note_id)
        note = self.storage.get_note(note_id)
        if note:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            note.x, note.y = self._clamp_note_pos(note.x, note.y, sw, sh)
            self._spawn_note_window(note)
        self._refresh_open_note_numbers()

    def _hide_one(self, note_id: int):
        """管理面板「隐藏」：关闭对应窗口并标记为隐藏保留。"""
        win = self._note_windows.pop(note_id, None)
        if win:
            try:
                win.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self.storage.hide_note(note_id)
        self._refresh_open_note_numbers()

    def _delete_one(self, note_id: int):
        """管理面板「删除」：关闭窗口并彻底删库。"""
        win = self._note_windows.pop(note_id, None)
        if win:
            try:
                win.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self.storage.delete_note(note_id)
        self._refresh_open_note_numbers()

    def _clear_all_notes(self):
        """管理面板「清空全部」：关闭所有窗口并彻底清库。"""
        for nid, win in list(self._note_windows.items()):
            try:
                win.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._note_windows.clear()
        self.storage.delete_all_notes()
        self._refresh_open_note_numbers()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        # 从托盘恢复时立即刷新：若系统日期已跨天且正查看"今天"，跳回当天重渲染月历
        # （修复：最小化跨天后恢复仍显示旧日期，需手动点日历才刷新）
        try:
            today = datetime.date.today()
            if today != self.selected_date and getattr(self, "_viewing_today", False):
                self._show_today()
            else:
                self.refresh()
        except Exception:  # noqa: BLE001
            pass
        # Windows：withdraw 后恢复需强制置前台窗口（deiconify 已恢复窗口状态，
        # 不再需要冗余的 ShowWindow 调用）
        try:
            import ctypes

            hwnd = int(self.root.winfo_id())
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass

    def hide(self):
        self.root.withdraw()
