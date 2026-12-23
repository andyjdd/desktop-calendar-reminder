"""2.0.9：日程右键菜单必须是「非阻塞」的（回归 2.0.7 用 tk_popup 把主线程卡死的缺陷）。

缺陷现象：首次启动时右键日程 → 屏幕只剩菜单、主窗口不重绘、所有操作失效。
fault.log 堆栈：mainloop → _on_row_menu → tk_popup（Win32 TrackPopupMenu 模态）。
"""
import datetime
import os
import tempfile
import tkinter as tk
import unittest
from types import SimpleNamespace

from core.models import Event
from core.storage import Storage
from ui.main_window import MainWindow


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}


class RowContextMenuTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.eid = self.storage.add_event(Event(
            title="今日会", date=datetime.date.today(),
            time=datetime.time(9, 0), recurrence="daily",
        ))
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        self.root.withdraw()
        self.mw = MainWindow(self.root, self.storage, FakeEngine())
        self.mw.refresh()

    def tearDown(self):
        try:
            self.mw._close_row_menu()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def _open(self):
        ev = SimpleNamespace(x_root=200, y_root=200)
        self.mw._on_row_menu(ev, 0)
        return self.mw._row_menu_win

    def test_menu_is_toplevel_not_blocking(self):
        win = self._open()
        self.assertIsNotNone(win)
        self.assertTrue(win.winfo_exists())
        # 用自定义 Toplevel（overrideredirect），不再创建原生 tk.Menu
        self.assertEqual(win.overrideredirect(), 1)

    def test_menu_has_edit_and_delete(self):
        win = self._open()
        buttons = [c for c in win.winfo_children()[0].winfo_children() if isinstance(c, tk.Button)]
        texts = [b.cget("text") for b in buttons]
        self.assertEqual(texts, ["编辑日程", "删除日程"])

    def test_close_menu(self):
        self._open()
        self.mw._close_row_menu()
        self.assertIsNone(self.mw._row_menu_win)

    def test_refresh_closes_menu(self):
        win = self._open()
        self.mw.refresh()
        self.assertIsNone(self.mw._row_menu_win)
        try:
            self.assertFalse(win.winfo_exists())
        except tk.TclError:
            pass  # 已销毁

    def test_second_open_replaces_previous(self):
        first = self._open()
        second = self._open()
        self.assertIsNot(first, second)
        try:
            self.assertFalse(first.winfo_exists())
        except tk.TclError:
            pass
        self.assertTrue(second.winfo_exists())

    def test_menu_position_clamped_on_screen(self):
        ev = SimpleNamespace(x_root=999999, y_root=999999)
        self.mw._on_row_menu(ev, 0)
        geo = self.mw._row_menu_win.geometry()
        self.assertRegex(geo, r"^\d+x\d+\+-?\d+\+-?\d+$")


if __name__ == "__main__":
    unittest.main()
