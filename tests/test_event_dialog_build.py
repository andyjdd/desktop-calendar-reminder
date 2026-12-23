"""EventDialog 构造冒烟测试（1.3.1）。

缺陷背景：`_build()` 里误用了 `show()` 的局部变量 `ev`，构造时抛 NameError，
用户点「新增/编辑」没任何反应。此前没有任何用例真正构造这个对话框，是纯测试盲区。
本文件用 patch 掉 `wait_window` 的方式无阻塞地跑完整构建 + 保存链路。
"""
import datetime
import os
import tempfile
import tkinter as tk
import unittest
from tkinter import messagebox
from unittest.mock import patch

from core.models import Event
from core.storage import Storage
from ui.event_dialog import EventDialog, advance_label, parse_advance_label


class EventDialogBuildTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        for p in (self.path,):
            try:
                os.remove(p)
            except OSError:
                pass

    def _open(self, event=None):
        dlg = EventDialog(self.root, event)
        # wait_window 立即返回：只跑构建与定位，不进入模态等待
        with patch.object(tk.Toplevel, "wait_window", lambda self, w=None: None):
            dlg.show()
        return dlg

    def test_new_dialog_builds(self):
        dlg = self._open()
        self.assertTrue(dlg.win is not None and dlg.win.winfo_exists())
        self.assertEqual(dlg.var_title.get(), "")
        self.assertTrue(dlg.var_time.get())
        self.assertTrue(dlg.cb_label.get())
        dlg.win.destroy()

    def test_edit_dialog_builds_with_label(self):
        e = Event(
            id=1, title="已有", date=datetime.date.today() + datetime.timedelta(days=30),
            time=datetime.time(9, 0), recurrence="daily", label_color="#C00000",
        )
        dlg = self._open(e)
        self.assertEqual(dlg.var_title.get(), "已有")
        self.assertEqual(dlg.cb_label.get(), "红")
        dlg.win.destroy()

    def test_edit_dialog_unknown_label_falls_back(self):
        e = Event(
            id=2, title="怪标签", date=datetime.date.today() + datetime.timedelta(days=30),
            time=datetime.time(9, 0), label_color="#123456",
        )
        dlg = self._open(e)
        self.assertEqual(dlg.cb_label.get(), "无标签")
        dlg.win.destroy()

    def test_save_returns_event_with_label(self):
        dlg = self._open()
        dlg.var_title.set("冒烟")
        dlg.cb_label.set("蓝")
        with patch.object(messagebox, "askyesno", return_value=True):
            dlg._on_save()
        self.assertIsNotNone(dlg.result)
        self.assertEqual(dlg.result.title, "冒烟")
        self.assertEqual(dlg.result.label_color, "#2F5496")

    def test_save_without_title_generates_default(self):
        dlg = self._open()
        with patch.object(messagebox, "askyesno", return_value=True):
            dlg._on_save()
        self.assertIsNotNone(dlg.result)
        self.assertTrue(dlg.result.title.strip())
        self.assertIn("的提醒", dlg.result.title)

    def test_cancel_returns_none(self):
        dlg = self._open()
        dlg._on_cancel()
        self.assertIsNone(dlg.result)

    def test_advance_dropdown_labels_have_minute_unit(self):
        # 2.0.18：提前提醒下拉必须显示「N 分钟」，不再是裸数字
        dlg = self._open()
        values = tuple(dlg.cb_advance.cget("values"))
        self.assertEqual(values, ("0 分钟", "5 分钟", "10 分钟", "15 分钟", "30 分钟", "60 分钟"))
        self.assertEqual(dlg.var_advance.get(), "0 分钟")
        dlg.win.destroy()

    def test_edit_event_shows_advance_with_unit(self):
        e = Event(
            id=3, title="提前", date=datetime.date.today() + datetime.timedelta(days=30),
            time=datetime.time(9, 0), advance_minutes=10,
        )
        dlg = self._open(e)
        self.assertEqual(dlg.var_advance.get(), "10 分钟")
        dlg.win.destroy()

    def test_save_parses_advance_label_to_int(self):
        dlg = self._open()
        dlg.var_title.set("提前闹钟")
        dlg.var_advance.set("15 分钟")
        with patch.object(messagebox, "askyesno", return_value=True):
            dlg._on_save()
        self.assertIsNotNone(dlg.result)
        self.assertEqual(dlg.result.advance_minutes, 15)
        # 解析辅助函数：带单位 / 裸数字 / 非法值
        self.assertEqual(parse_advance_label("60 分钟"), 60)
        self.assertEqual(parse_advance_label("30"), 30)
        self.assertEqual(parse_advance_label("abc", default=5), 5)
        self.assertEqual(advance_label(10), "10 分钟")


if __name__ == "__main__":
    unittest.main()
