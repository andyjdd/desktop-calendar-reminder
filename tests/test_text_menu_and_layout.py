"""右键菜单与识别对话框布局回归（用户实测反馈：字体调大后列文字截断）。"""
import os
import tempfile
import tkinter as tk
import unittest
from tkinter import font as tkfont
from tkinter import ttk

from core.storage import Storage
from ui.import_dialog import ImportDialog
from ui.text_menu import attach_text_menu, _select_all
from ui.theme import FONT_NORMAL


class TextMenuTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        self.root.withdraw()

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def test_menu_attached_to_text(self):
        from ui.text_menu import TextMenu
        widget = tk.Text(self.root)
        menu = attach_text_menu(widget)
        self.assertTrue(widget.bind("<Button-3>"))
        self.assertTrue(widget.bind("<Shift-F10>"))
        self.assertIsInstance(menu, TextMenu)
        self.assertIs(widget._context_menu, menu)

    def test_menu_popup_is_nonblocking_toplevel(self):
        # 2.0.10：不再用 tk_popup（模态阻塞），而是自定义 Toplevel 菜单
        widget = tk.Text(self.root)
        widget.pack()
        menu = attach_text_menu(widget)
        menu.popup(100, 100)
        self.assertIsNotNone(menu.win)
        self.assertTrue(menu.win.winfo_exists())
        self.assertEqual(menu.win.overrideredirect(), 1)
        frame = menu.win.winfo_children()[0]
        labels = [c.cget("text") for c in frame.winfo_children()
                  if isinstance(c, tk.Button)]
        self.assertEqual(labels, ["剪切", "复制", "粘贴", "全选"])
        menu.close()
        self.assertIsNone(menu.win)
        self.assertFalse(menu.win is not None)

    def test_menu_attached_to_entry(self):
        widget = ttk.Entry(self.root)
        attach_text_menu(widget)
        self.assertTrue(widget.bind("<Button-3>"))

    def test_select_all_text(self):
        widget = tk.Text(self.root)
        widget.insert("1.0", "abc")
        _select_all(widget)
        self.assertTrue(widget.tag_ranges("sel"))

    def test_select_all_entry(self):
        widget = ttk.Entry(self.root)
        widget.insert(0, "abc")
        _select_all(widget)
        self.assertEqual(widget.selection_get(), "abc")

    def test_paste_notifies_change(self):
        calls = []
        widget = tk.Text(self.root)
        widget.pack()
        menu = attach_text_menu(widget, on_change=lambda: calls.append(1))
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("粘贴内容")
            self.root.update()
        except tk.TclError:
            self.skipTest("剪贴板不可用")
        menu.invoke(2)          # 第 3 项 = 粘贴
        self.root.update()
        self.assertEqual(len(calls), 1, "右键粘贴后必须通知调用方保存")


class ImportDialogLayoutTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        self.root.withdraw()
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.dlg = ImportDialog(self.root, self.storage)
        self.dlg.show()
        self.font = tkfont.Font(font=FONT_NORMAL)

    def tearDown(self):
        self.dlg._close()
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_columns_wide_enough_for_font(self):
        cases = (
            ("date", "2026-12-15"),
            ("time", "14:30"),
            ("dur", "120分"),
            ("conf", "medium"),
        )
        for col, sample in cases:
            width = int(self.dlg.tree.column(col, "width"))
            self.assertGreaterEqual(
                width, self.font.measure(sample),
                f"{col} 列宽 {width} 小于字体宽度 {self.font.measure(sample)}",
            )

    def test_check_column_fits_icon(self):
        from ui.import_dialog import _ICON_SIZE
        width = int(self.dlg.tree.column("#0", "width"))
        self.assertGreaterEqual(width, _ICON_SIZE + 10)

    def test_row_height_fits_icon(self):
        from ui.import_dialog import _ICON_SIZE
        style = ttk.Style(self.dlg.win)
        rowheight = int(style.lookup("Import.Treeview", "rowheight") or 0)
        self.assertGreaterEqual(rowheight, _ICON_SIZE)

    def test_row_height_fits_font(self):
        style = ttk.Style(self.dlg.win)
        rowheight = int(style.lookup("Import.Treeview", "rowheight") or 0)
        self.assertGreaterEqual(rowheight, self.font.metrics("linespace"))

    def test_text_widget_has_context_menu(self):
        self.assertTrue(self.dlg.txt.bind("<Button-3>"))
        self.assertTrue(hasattr(self.dlg.txt, "_context_menu"))


if __name__ == "__main__":
    unittest.main()
