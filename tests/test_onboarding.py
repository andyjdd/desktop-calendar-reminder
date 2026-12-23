"""2.0.13：新手提示与使用说明的回归测试。

锁住三件事：
1. 主界面常驻提示必须在 refresh() 后仍保留（不能像旧 status 文本那样被事件计数覆盖）；
2. 提示与使用说明必须写明「同内容只提示一次」「启动前剪贴板不触发」、支持格式与 PDF 不支持；
3. 快速上手窗口能真正构建、展示全文。
"""
import os
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from core.storage import Storage
from ui.help_dialog import quick_start_text, show_help
from ui.main_window import MainWindow


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}


class MainWindowHintTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.storage.set_setting("clipboard_watch", "0")
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        self.root.withdraw()
        self.mw = MainWindow(self.root, self.storage, FakeEngine())

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_hint_mentions_clipboard_once_and_formats(self):
        text = self.mw.hint_label.cget("text")
        self.assertIn("只提示一次", text)
        self.assertIn("隐藏到托盘也生效", text)
        self.assertIn("启动前已在剪贴板的内容不触发", text)
        for ext in (".txt", ".md", ".csv", ".log", ".docx", ".xlsx"):
            self.assertIn(ext, text)
        self.assertIn("不支持 PDF", text)
        self.assertIn("使用说明", text)
        self.assertIn("双击月历", text)
        # 2.0.16：去掉「日期 + 时间」里的空格，避免 Tk 在空格处过早换行把短语拆开
        self.assertIn("日期+时间", text)
        self.assertNotIn("日期 + 时间", text)

    def test_hint_starts_collapsed_as_button(self):
        # 2.0.16：提示按钮位于工具栏最后，默认收起不占用额外行
        self.assertIs(self.mw._btn_hint, self.mw._tb_buttons[-1])
        self.assertEqual(self.mw._btn_hint.cget("text"), "使用提示")
        self.assertEqual(self.mw._btn_hint.cget("style"), "Hint.TButton")
        self.assertEqual(self.mw._hint_panel.winfo_manager(), "")
        self.assertIn("共 ", self.mw.status.cget("text"))

    def test_toggle_expands_and_collapses_hint(self):
        self.mw._toggle_hint()
        self.root.update()
        self.assertEqual(self.mw._btn_hint.cget("text"), "收起提示")
        self.assertEqual(self.mw._hint_panel.winfo_manager(), "pack")
        # 4 字切换保持按钮宽度一致
        self.assertEqual(len(self.mw._btn_hint.cget("text")), 4)
        # 展开状态下刷新也不丢提示、不变回状态文字
        before = self.mw.hint_label.cget("text")
        self.mw.refresh()
        self.assertEqual(self.mw._hint_panel.winfo_manager(), "pack")
        self.assertEqual(self.mw.hint_label.cget("text"), before)
        self.mw._toggle_hint()
        self.root.update()
        self.assertEqual(self.mw._btn_hint.cget("text"), "使用提示")
        self.assertEqual(self.mw._hint_panel.winfo_manager(), "")

    def test_clipboard_hit_asks_then_replaces_open_dialog(self):
        notice1 = "定于2026年12月15日下午2:30在三楼会议室召开安全生产例会，请准时参加。"
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.mw._on_dropped_payload(notice1)
        self.root.update()
        dlg = self.mw._import_dialog
        self.assertEqual(len(dlg.items), 1)
        # 2.0.15：识别窗开着且已有内容时，复制新通知先询问是否替换；选「是」才更新
        with patch("ui.import_dialog.messagebox.askyesno", return_value=True) as ask:
            self.mw._on_clipboard_hit(notice2)
            ask.assert_called_once()
            self.assertEqual(ask.call_args.kwargs.get("default"), "no")
        self.root.update()
        self.assertIs(self.mw._import_dialog, dlg)
        self.assertIn("技术交底会", dlg.txt.get("1.0", "end"))
        self.assertEqual(len(dlg.items), 1)
        self.assertEqual(dlg.items[0].date.isoformat(), "2026-12-16")
        dlg._close()

    def test_clipboard_hit_declined_keeps_current_dialog_content(self):
        notice1 = "定于2026年12月15日下午2:30在三楼会议室召开安全生产例会，请准时参加。"
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.mw._on_dropped_payload(notice1)
        self.root.update()
        dlg = self.mw._import_dialog
        with patch("ui.import_dialog.messagebox.askyesno", return_value=False) as ask:
            self.mw._on_clipboard_hit(notice2)
            ask.assert_called_once()
        self.root.update()
        self.assertIs(self.mw._import_dialog, dlg)
        self.assertIn("安全生产例会", dlg.txt.get("1.0", "end"))
        self.assertNotIn("技术交底会", dlg.txt.get("1.0", "end"))
        self.assertEqual(dlg.items[0].date.isoformat(), "2026-12-15")
        dlg._close()


class HelpDialogTest(unittest.TestCase):
    def test_quick_start_covers_newbie_points(self):
        text = quick_start_text()
        for kw in (
            "只提示一次",
            "启动程序之前",
            "不支持 .pdf",
            ".docx",
            ".xlsx",
            "微信",
            "创建所选",
            "提醒我一次",
            "导出备份",
            "系统设置",
        ):
            self.assertIn(kw, text, kw)

    def test_show_help_builds_window(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        root.withdraw()
        try:
            win = show_help(root)
            root.update()
            self.assertTrue(win.winfo_exists())
            self.assertIn("使用说明", win.title())
            texts = []

            def walk(w):
                if isinstance(w, tk.Text):
                    texts.append(w.get("1.0", "end"))
                for c in w.winfo_children():
                    walk(c)

            walk(win)
            self.assertTrue(texts, "未找到说明正文 Text 控件")
            self.assertIn("快速上手", texts[0])
            self.assertIn("只提示一次", texts[0])
        finally:
            try:
                root.destroy()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    unittest.main()
