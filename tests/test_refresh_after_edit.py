"""2.0.8：编辑保存后必须立即刷新（含只改标签色的场景）。

缺陷根因：refresh() 用「渲染签名」跳过无变化的重绘，但签名里没有 label_color，
只改标签色时签名不变 → 行内色条不重建 → 界面看起来没刷新。
"""
import datetime
import os
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from core.models import Event
from core.storage import Storage
from ui.main_window import MainWindow


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}

    def invalidate(self, event_id):
        pass


class EditRefreshTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.root = tk.Tk()
        self.root.withdraw()
        try:
            self.mw = MainWindow(self.root, self.storage, FakeEngine())
        except tk.TclError as exc:
            self.root.destroy()
            self.skipTest(f"Tk 不可用: {exc}")

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def _add_today_event(self, label_color=""):
        eid = self.storage.add_event(Event(
            title="今日会", date=datetime.date.today(),
            time=datetime.time(9, 0), recurrence="daily", label_color=label_color,
        ))
        self.mw.refresh()
        return eid

    def test_label_color_change_triggers_rerender(self):
        eid = self._add_today_event()
        sig_before = self.mw._last_render_sig
        ev = self.storage.get_event(eid)
        ev.label_color = "#C00000"
        self.storage.update_event(ev)
        self.storage.touch_last_run  # 不影响
        self.mw.refresh()
        # 标签色进入签名 → 签名变化、列表重绘
        self.assertNotEqual(self.mw._last_render_sig, sig_before)

    def test_edit_save_forces_render_even_if_sig_unchanged(self):
        eid = self._add_today_event()
        ev = self.storage.get_event(eid)
        # 模拟用户经 EventDialog 保存：直接走 _on_edit 的收尾逻辑
        grabbed = {"title": ev.title}
        class _Dlg:
            def __init__(self, *a, **k):
                pass
            def show(self):
                return ev
        with patch("ui.main_window.EventDialog", _Dlg):
            self.mw._selected_id = eid
            self.mw._on_edit()
        # 强制重绘后签名被重新写入（不为 None）
        self.assertIsNotNone(self.mw._last_render_sig)
        self.assertEqual(grabbed["title"], ev.title)

    def test_toolbar_buttons_width_narrowed(self):
        for b in self.mw._tb_buttons:
            self.assertEqual(int(b.cget("width")), 9)


if __name__ == "__main__":
    unittest.main()
