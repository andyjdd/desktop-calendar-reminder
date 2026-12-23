"""V2.0 识别日程对话框：粘贴通知 -> 识别 -> 预览勾选 -> 一键创建。

产品红线：识别结果绝不自作主张落库。所有条目先列成草稿，用户确认（默认勾选，
已存在的自动取消勾选）后才写库——误建闹钟的代价远高于多点一次确认。

非模态窗口（不调 wait_window），因此可以被无阻塞冒烟测试直接构造，
避免重演 1.3.1「点了没反应」那类只在真机才暴露的崩溃。
"""
from __future__ import annotations

import logging
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from core.models import Event, REC_NONE
from core.schedule_parser import ParsedSchedule, dedupe, existing_flags, recognize
from ui.drop_support import (
    SUPPORTED_FORMATS_TEXT,
    SUPPORTED_PATTERNS,
    enable_drop,
    read_text_files,
)
from ui.event_dialog import EventDialog
from ui.text_menu import attach_text_menu
from ui.theme import FONT_NORMAL, FONT_SECTION, center_on_parent

log = logging.getLogger(__name__)

_CHECKED = "☑"
_UNCHECKED = "☐"
_ICON_SIZE = 40   # 2.0.8：勾选图标再放大 2 倍（20 -> 40px）
# 2.0.13：支持格式与剪贴板单次识别规则在窗口内明示（新手可见，不用翻文档）
FILE_FORMATS_NOTE = f"支持 {SUPPORTED_FORMATS_TEXT}（不支持 PDF）"
GUIDE_TEXT = (
    "自动识别：复制含「日期+时间」的通知后会自动弹出本窗口（隐藏到托盘也生效）；"
    "同一段内容只提示一次，想再次识别同一段请手动粘贴后点「识别」，或改动一个字再复制；"
    "启动前已在剪贴板里的内容不触发。"
    "也可把文字或文件直接拖进本窗口；本窗口打开时继续复制新通知会先询问是否替换当前内容。"
)
# 2.1.2：识别是规则推断，不是语义理解——界面明示「仅供参考、需人工核对」；
# 原文自动写入事件备注，方便之后在「全局搜索」或编辑窗口里回溯通知原文。
ACCURACY_NOTE = (
    "⚠ 自动识别仅供参考：日期 / 时间 / 标题由文字规则推断，可能有误"
    "（如只写日期会默认 09:00、相对日期按今天推算）。请逐条核对，双击行可修改后再创建。"
)
NOTE_PREFIX = "【原通知】"
NOTE_SOURCE_LIMIT = 4000


def compose_note(manual: str, source: str) -> str:
    """2.1.2：把用户补充备注与原通知文本合成事件备注（原通知带前缀、过长截断）。"""
    manual = (manual or "").strip()
    src = (source or "").strip()
    if not src:
        return manual
    if len(src) > NOTE_SOURCE_LIMIT:
        src = src[:NOTE_SOURCE_LIMIT].rstrip() + "…（原通知过长已截断）"
    block = NOTE_PREFIX + "\n" + src
    return f"{manual}\n\n{block}" if manual else block


def _make_check_icons(size: int = _ICON_SIZE):
    """用 Pillow 生成勾选 / 未勾选图标；Pillow 不可用时返回 (None, None) 回退字符。"""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:  # noqa: BLE001
        return None, None

    def _mk(checked: bool):
        im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        pad = max(1, size // 10)
        box = (pad, pad, size - 1 - pad, size - 1 - pad)
        if checked:
            d.rounded_rectangle(
                box, radius=max(3, size // 6), fill="#2F5496",
                outline="#1F3A6E", width=max(1, size // 20),
            )
            w = max(3, size // 8)
            d.line(
                [(size * 0.24, size * 0.52), (size * 0.43, size * 0.70),
                 (size * 0.76, size * 0.30)],
                fill="#FFFFFF", width=w, joint="curve",
            )
        else:
            d.rounded_rectangle(
                box, radius=max(3, size // 6), fill="#FFFFFF",
                outline="#8A8F98", width=max(1, size // 20),
            )
        return ImageTk.PhotoImage(im)

    return _mk(True), _mk(False)


class ImportDialog:
    def __init__(self, parent, storage, on_created=None, initial_text=""):
        self.parent = parent
        self.storage = storage
        self.on_created = on_created
        # 2.0.2：拖放进来的内容直接预填并立即识别
        self.initial_text = initial_text or ""
        self.win = None
        self.items: list[ParsedSchedule] = []
        self.checked: list[bool] = []
        self.dupe: list[bool] = []

    # ---------- 构建 ----------
    def show(self) -> None:
        self.win = tk.Toplevel(self.parent)
        self.win.title("识别日程")
        # 2.0.12：父窗口已隐藏到托盘/最小化时不能设 transient——Tk 会把 transient
        # 子窗口一并 withdrawn，导致剪贴板命中后识别窗根本不显示（「复制了没弹出」根因）。
        parent_visible = False
        try:
            parent_visible = (
                self.parent.state() not in ("withdrawn", "iconic")
                and bool(self.parent.winfo_viewable())
            )
        except Exception:  # noqa: BLE001
            parent_visible = False
        if parent_visible:
            self.win.transient(self.parent)

        f = ttk.Frame(self.win, padding=10)
        f.pack(fill="both", expand=True)

        ttk.Label(
            f, text="把会议通知 / 微信群消息 / 邮件正文粘到下面，点「识别」：",
            font=FONT_SECTION,
        ).pack(anchor="w")

        self._hint_labels = []
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="识别", command=self._recognize).pack(side="left")
        ttk.Button(
            row, text="选择文件", command=self._load_file, style="Tool.TButton"
        ).pack(side="left", padx=6)
        ttk.Button(
            row, text="清空", command=lambda: self.txt.delete("1.0", "end"),
            style="Tool.TButton",
        ).pack(side="left")
        # 2.0.17：支持格式备注独占一行并允许折行（放在按钮行里会把整行撑宽，
        # 而且长说明标签在窗口首次布局前没有 wraplength 会按整行文本算请求宽度，
        # 实测曾把窗口撑到 1665px——这里先给初始折行上限，窗口就按表格宽度开）
        fmt_lbl = ttk.Label(
            f, text=FILE_FORMATS_NOTE, font=FONT_NORMAL, justify="left",
            wraplength=520,
        )
        fmt_lbl.pack(anchor="w", pady=(2, 0))
        self._hint_labels.append(fmt_lbl)

        # 2.0.13：剪贴板自动识别规则（只提示一次 / 启动前不触发 / 本窗口拖入）写在窗口内
        # 2.1.2：准确性警示放在规则说明之前，琥珀底 + 深褐字，一眼能看到
        warn_lbl = tk.Label(
            f, text=ACCURACY_NOTE, font=FONT_NORMAL, justify="left", anchor="w",
            bg="#FFF4D6", fg="#7A3D00", padx=8, pady=4, wraplength=520,
        )
        warn_lbl.pack(fill="x", pady=(6, 0))
        self._hint_labels.append(warn_lbl)
        self.warn_label = warn_lbl

        guide_lbl = ttk.Label(
            f, text=GUIDE_TEXT, font=FONT_NORMAL, justify="left", wraplength=520
        )
        guide_lbl.pack(anchor="w", pady=(4, 0))
        self._hint_labels.append(guide_lbl)
        self.guide_label = guide_lbl

        # 2.0.14：粘贴框与结果区放进竖直分隔窗，可拖动中间分隔条调整粘贴框高度；
        # 粘贴框自带垂直滚动条（长通知可滚动查看，不再只能看到 7 行）。
        self.paned = ttk.Panedwindow(f, orient="vertical")
        self.paned.pack(fill="both", expand=True, pady=(6, 0))

        self.text_pane = ttk.Frame(self.paned)
        self.txt = tk.Text(
            self.text_pane, height=7, width=60, wrap="word", font=FONT_NORMAL, undo=True
        )
        self.txt_scroll = ttk.Scrollbar(
            self.text_pane, orient="vertical", command=self.txt.yview
        )
        self.txt.configure(yscrollcommand=self.txt_scroll.set)
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt_scroll.pack(side="right", fill="y")
        attach_text_menu(self.txt)
        self.paned.add(self.text_pane, weight=1)

        self.result_pane = ttk.Frame(self.paned)
        self.var_hint = tk.StringVar(
            value="识别结果会列在下面；点最左列勾选/取消，双击行可改标题 / 时间；"
                  "低置信度与 [已存在] 默认不勾，确认后点「创建所选」"
        )
        self.hint_row = ttk.Label(
            self.result_pane, textvariable=self.var_hint, font=FONT_NORMAL,
            justify="left", wraplength=520,
        )
        self.hint_row.pack(anchor="w", pady=(2, 2))
        self._hint_labels.append(self.hint_row)

        def _sync_wrap(event):
            wrap = max(320, event.width - 24)
            for lbl in self._hint_labels:
                try:
                    lbl.configure(wraplength=wrap)
                except Exception:  # noqa: BLE001
                    pass

        f.bind("<Configure>", _sync_wrap, add="+")

        # 列宽 / 行高按当前字体实测：系统界面字体调大或 DPI 缩放时，写死像素必然截断
        fnt = tkfont.Font(font=FONT_NORMAL)
        measure = fnt.measure
        linespace = fnt.metrics("linespace")

        def _w(sample, pad=22):
            return max(40, measure(sample) + pad)

        # 2.0.7：勾选改为 20px 图标，放在 #0 树列（show="tree headings"）
        self._img_on, self._img_off = _make_check_icons(_ICON_SIZE)

        specs = (
            ("date", "日期", "2026-12-15", 76, False, "center"),
            ("time", "时间", "14:30", 52, False, "center"),
            ("dur", "时长", "120分", 52, False, "center"),
            ("title", "标题", "安全生产例会标题示例", 170, True, "w"),
            ("loc", "地点", "三楼会议室示例", 110, True, "w"),
            ("conf", "置信度", "medium", 60, False, "center"),
        )
        cols = tuple(item[0] for item in specs)
        style = ttk.Style(self.win)
        style.configure("Import.Treeview", font=FONT_NORMAL, rowheight=linespace + 12)
        style.configure("Import.Treeview.Heading", font=FONT_NORMAL)
        row_h = max(linespace + 12, _ICON_SIZE + 10)
        style.configure("Import.Treeview", font=FONT_NORMAL, rowheight=row_h)
        self.tree = ttk.Treeview(
            self.result_pane, columns=cols, show="tree headings", height=6,
            selectmode="browse", style="Import.Treeview",
        )
        icon_col_w = max(_ICON_SIZE + 24, _w("选"))
        self.tree.heading("#0", text="选")
        self.tree.column("#0", width=icon_col_w, minwidth=_ICON_SIZE + 10,
                         stretch=False, anchor="center")
        total_w = icon_col_w
        for name, title, sample, minw, stretch, anchor in specs:
            width = _w(sample)
            total_w += width
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, minwidth=minw,
                             stretch=stretch, anchor=anchor)
        self.tree.pack(fill="both", expand=True, pady=(2, 2))
        # 最小宽度按列宽合计给出，字体变大时窗口下限同步变大，不再挤压列
        self.win.minsize(min(total_w + 40, self.win.winfo_screenwidth() - 100), 380)
        # 2.0.17：所有说明标签的初始折行宽度对齐结果表格宽度（此前仅靠 <Configure>
        # 回调才设置 wraplength，首次尺寸计算时按未折行整行文本算 → 窗口过宽）
        init_wrap = max(320, min(total_w - 8, 620))
        for _lbl in self._hint_labels:
            try:
                _lbl.configure(wraplength=init_wrap)
            except Exception:  # noqa: BLE001
                pass
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Double-1>", self._on_double)
        self.paned.add(self.result_pane, weight=1)

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(6, 0))
        self.var_stat = tk.StringVar(value="尚未识别")
        ttk.Label(btns, textvariable=self.var_stat, font=FONT_NORMAL).pack(side="left")
        ttk.Button(
            btns, text="取消", command=self._close, style="Tool.TButton"
        ).pack(side="right", padx=4)
        ttk.Button(btns, text="创建所选", command=self._create).pack(side="right")

        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self.win.resizable(True, True)
        center_on_parent(self.win, self.parent)
        self.txt.focus_set()
        if self.initial_text.strip():
            self.load_text(self.initial_text)
        # 2.0.14：识别窗口自身也注册拖放——弹窗打开时把文字/文件拖到本窗口即可识别
        self._drop_enabled = False
        # 2.0.14：顶层窗口 + 粘贴框 + 结果列表都挂同一处理器，拖到弹窗任何区域都能识别
        for _target in (self.win, self.txt, self.tree):
            try:
                if enable_drop(_target, self._on_drop_payload):
                    self._drop_enabled = True
            except Exception:  # noqa: BLE001
                log.debug("识别窗口注册拖放失败: %s", _target, exc_info=True)
        # 分隔条初始位置：粘贴框约 7 行，用户可上下拖动调整
        try:
            self.win.after(60, self._init_sash)
        except Exception:  # noqa: BLE001
            pass
        # 2.0.12：无论父窗口在前台、后台还是隐藏到托盘，都主动把识别窗顶到最前
        self.bring_to_front()

    # ---------- 内容更新 / 拖放 ----------
    def load_text(self, text: str, confirm: bool = False) -> bool:
        """替换粘贴框文本并重新识别（剪贴板新通知 / 拖入文件共用）。

        2.0.15：confirm=True 且框内已有内容（且与新内容不同）时，先弹窗询问是否替换，
        避免正在编辑/已识别的内容被新通知直接覆盖。返回是否实际替换。
        """
        if self.win is None:
            return False
        new_text = (text or "").strip()
        current = self.txt.get("1.0", "end").strip()
        if confirm and current and current != new_text:
            self.bring_to_front()
            if not messagebox.askyesno(
                "替换当前内容",
                "识别窗口里已有内容（可能正在编辑）。\n"
                "是否用新的通知替换当前文本？\n\n"
                "选「否」保留当前内容（如需识别新通知，可稍后手动粘贴）。",
                parent=self.win,
                default=messagebox.NO,
            ):
                return False
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", new_text)
        self._recognize()
        return True

    def _on_drop_payload(self, text: str) -> None:
        """2.0.14：拖入识别窗口的文字/文件 -> 填入本窗口并重新识别（有内容时先确认）。"""
        if self.win is None:
            return
        self.load_text(text, confirm=True)
        self.bring_to_front()

    def _init_sash(self) -> None:
        try:
            if self.win is None or not self.win.winfo_exists():
                return
            self.win.update_idletasks()
            self.paned.sashpos(0, 150)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 窗口前置 ----------
    def bring_to_front(self) -> None:
        """把识别窗口顶到最前（2.0.12）。

        剪贴板触发的场景里，前台通常是微信/浏览器，本程序在后台或托盘：
        仅 lift() 抢不过前台窗口。先临时 topmost（1.2 秒）确保冒出来，再取消，
        避免长期悬浮遮挡其他程序。
        """
        win = self.win
        if win is None:
            return
        try:
            win.deiconify()
            win.lift()
            win.attributes("-topmost", True)
            win.focus_force()
        except Exception:  # noqa: BLE001
            log.debug("识别窗口前置失败", exc_info=True)
            return
        try:
            win.after(1200, lambda: self._release_topmost(win))
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _release_topmost(win) -> None:
        try:
            if win is not None and win.winfo_exists():
                win.attributes("-topmost", False)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 识别 ----------
    def _recognize(self) -> None:
        if self.win is None:
            return
        text = self.txt.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo(
                "提示",
                "请先粘贴通知文本，或点「选择文件」，也可以把文件拖到主窗口。",
                parent=self.win,
            )
            return
        items = dedupe(recognize(text))
        if not items:
            self.items, self.checked, self.dupe = [], [], []
            self._render()
            self.var_hint.set(
                "没有识别出日期+时间。试试包含「X月X日 上午9点」这类表达。"
            )
            return
        self.items = items
        self.dupe = existing_flags(items, self.storage.get_all_events())
        # 低置信度默认不勾（可能是"只有时间没日期"），已存在的不勾
        self.checked = [
            (not d) and (it.confidence != "low") for it, d in zip(items, self.dupe)
        ]
        self._render()
        self.var_hint.set(
            f"识别 {len(items)} 条（自动识别可能有误，请核对）。"
            "双击任意一行可改标题/时间，改完记得确认勾选。"
        )

    def _render(self) -> None:
        if self.tree is None:
            return
        self.tree.delete(*self.tree.get_children())
        for i, it in enumerate(self.items):
            if getattr(self, "_img_on", None) is not None:
                mark = {"image": self._img_on if self.checked[i] else self._img_off}
            else:
                mark = {"text": _CHECKED if self.checked[i] else _UNCHECKED}
            self.tree.insert(
                "", "end", iid=str(i), **mark, values=(
                    it.date.isoformat(),
                    it.time.strftime("%H:%M"),
                    f"{it.duration_minutes}分" if it.duration_minutes else "",
                    ("[已存在] " if self.dupe[i] else "") + it.title,
                    it.location,
                    it.confidence,
                ),
            )
        pending = sum(1 for c, d in zip(self.checked, self.dupe) if c and not d)
        extra = "（已存在的默认不选）" if any(self.dupe) else ""
        self.var_stat.set(f"识别 {len(self.items)} 条，待创建 {pending} 条{extra}")

    # ---------- 交互 ----------
    def _on_click(self, event):
        if self.tree.identify("region", event.x, event.y) not in ("cell", "tree"):
            return
        # 2.0.7：勾选图标位于 #0 树列
        if self.tree.identify_column(event.x) != "#0":
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        i = int(row)
        self.checked[i] = not self.checked[i]
        self._render()

    def _on_double(self, event):
        row = self.tree.identify_row(event.y)
        if not row or self.tree.identify_column(event.x) == "#0":
            return
        i = int(row)
        it = self.items[i]
        draft = Event(title=it.title, date=it.date, time=it.time, recurrence=REC_NONE)
        draft.note = it.note
        got = EventDialog(self.win, draft).show()
        if got is None:
            return
        it.title = got.title
        it.date = got.date
        it.time = got.time
        it.note = got.note
        self.dupe[i] = existing_flags([it], self.storage.get_all_events())[0]
        if self.dupe[i]:
            self.checked[i] = False
        self._render()

    def _load_file(self) -> None:
        """2.0.13：文件选择扩展到与拖放一致的全部支持格式（txt/md/csv/log/docx/xlsx）。"""
        path = filedialog.askopenfilename(
            parent=self.win,
            filetypes=[
                (f"支持的文件（{SUPPORTED_FORMATS_TEXT}）", SUPPORTED_PATTERNS),
                ("文本文件", "*.txt *.md *.csv *.log"),
                ("Word 文档", "*.docx"),
                ("Excel 表格", "*.xlsx"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        text = read_text_files([path])
        if not text.strip():
            messagebox.showerror(
                "读取失败",
                f"无法从该文件读到文本。\n支持格式：{SUPPORTED_FORMATS_TEXT}\n"
                "不支持 PDF，请先另存为 .txt 或 .docx。",
                parent=self.win,
            )
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", text)
        self._recognize()

    # ---------- 创建 ----------
    def _create(self) -> None:
        if self.win is None:
            return
        picked = [it for it, c, d in zip(self.items, self.checked, self.dupe) if c]
        if not picked:
            messagebox.showinfo("提示", "没有勾选任何日程", parent=self.win)
            return

        # 2.1.2：所选里有中/低置信度（日期/时间可能是推断值）时，创建前再确认一次
        unsure = [it for it in picked if it.confidence != "high"]
        if unsure:
            preview = "\n".join(
                f"{it.date.isoformat()} {it.time.strftime('%H:%M')} {it.title}"
                f"（{it.confidence}）"
                for it in unsure[:5]
            )
            if not messagebox.askyesno(
                "请先核对识别结果",
                f"所选 {len(picked)} 条里有 {len(unsure)} 条不是高置信度，"
                "日期/时间可能是推断值（例如只写日期默认 09:00）：\n"
                f"{preview}\n\n"
                "建议先取消，双击对应行修改核对后再创建。\n仍要按现在的结果创建吗？",
                parent=self.win,
                default=messagebox.NO,
            ):
                return

        existing = self.storage.get_all_events()
        busy = {(e.date.isoformat(), e.time.strftime("%H:%M")) for e in existing}
        clash = [it for it in picked
                 if (it.date.isoformat(), it.time.strftime("%H:%M")) in busy]
        if clash:
            preview = "\n".join(
                f"{it.date.isoformat()} {it.time.strftime('%H:%M')} {it.title}"
                for it in clash[:5]
            )
            if not messagebox.askyesno(
                "时间冲突",
                f"有 {len(clash)} 条与已有事件时间相同（标题不同）：\n{preview}\n\n仍要创建？",
                parent=self.win,
            ):
                return

        # 2.1.2：原通知整段写进事件备注（方便全局搜索回溯；用户补充备注保留在前）
        source = self.txt.get("1.0", "end").strip()
        created = 0
        for it in picked:
            self.storage.add_event(Event(
                title=it.title, date=it.date, time=it.time, recurrence=REC_NONE,
                note=compose_note(it.note, source),
            ))
            created += 1
        if self.on_created is not None:
            try:
                self.on_created()
            except Exception:  # noqa: BLE001
                pass
        messagebox.showinfo("完成", f"已创建 {created} 个提醒", parent=self.win)
        self._close()

    def _close(self) -> None:
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self.win = None
