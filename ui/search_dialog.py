"""全局搜索面板：输入关键字即时检索事件与便签，双击定位。

只读检索（不改任何数据），匹配逻辑在 core/search.py，本文件只负责展示与回调。
"""
from __future__ import annotations

import tkinter as tk
from ui.text_menu import attach_text_menu
from tkinter import ttk

from core.search import search_events, search_notes, snippet
from ui.theme import center_on_parent, FONT_NORMAL


class SearchDialog:
    def __init__(self, parent, storage, on_pick=None):
        self.parent = parent
        self.storage = storage
        self.on_pick = on_pick
        self.win = None
        self._items: list[tuple[str, object]] = []

    def show(self) -> None:
        self.win = tk.Toplevel(self.parent)
        self.win.title("搜索")
        self.win.transient(self.parent)
        self.win.resizable(False, False)
        self.win.withdraw()  # 构建完成并居中后再显示，避免落角/闪现
        f = ttk.Frame(self.win, padding=10)
        f.pack(fill="both", expand=True)

        row = ttk.Frame(f)
        row.pack(fill="x")
        self.var_kw = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.var_kw, width=34)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _e: self._run())
        attach_text_menu(entry)
        ttk.Button(row, text="搜索", command=self._run).pack(side="left", padx=(6, 0))

        self.var_hint = tk.StringVar(
            value="输入关键字后回车（匹配标题 / 备注 / 日期 / 便签正文）"
        )
        ttk.Label(f, textvariable=self.var_hint, font=FONT_NORMAL).pack(
            anchor="w", pady=(6, 2)
        )

        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(
            box, height=12, activestyle="none", exportselection=False
        )
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.listbox.bind("<Double-1>", lambda _e: self._pick())

        ttk.Button(f, text="关闭", command=self._close).pack(pady=(8, 0))
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        center_on_parent(self.win, self.parent)
        self.win.deiconify()
        entry.focus_set()

    def _run(self) -> None:
        kw = self.var_kw.get().strip()
        if self.win is None:
            return
        self.listbox.delete(0, "end")
        self._items = []
        if not kw:
            self.var_hint.set("请输入关键字")
            return
        events = search_events(self.storage.get_all_events(), kw)
        notes = search_notes(self.storage.get_all_notes(), kw)
        for e in events:
            dis = "（已禁用）" if not e.enabled else ""
            self.listbox.insert(
                "end",
                f"[事件] {e.date.isoformat()} {e.time.strftime('%H:%M')} {e.title}{dis}",
            )
            self._items.append(("event", e))
            if e.note:
                self.listbox.insert("end", f"　　　↳ {snippet(e.note, kw)}")
                self._items.append(("event", e))
        for n in notes:
            self.listbox.insert("end", f"[便签] {snippet(n.content, kw, 50)}")
            self._items.append(("note", n))
        self.var_hint.set(f"共 {len(events)} 个事件、{len(notes)} 条便签；双击打开")

    def _pick(self) -> None:
        pick = self.listbox.curselection()
        if not pick or pick[0] >= len(self._items):
            return
        kind, obj = self._items[pick[0]]
        if self.on_pick is not None:
            try:
                self.on_pick(kind, obj)
            except Exception:  # noqa: BLE001
                pass
        self._close()

    def _close(self) -> None:
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self.win = None
