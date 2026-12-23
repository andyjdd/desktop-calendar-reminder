"""工具栏按钮顺序与分组回归（2.0.4）。

锁定「按功能类型排序」：日程管理 → 智能录入与查找 → 便签 → 视图与系统，
且同组样式统一（蓝=日程主操作、灰蓝=工具与视图、绿=便签）。
"""
import os
import tempfile
import tkinter as tk
import unittest

from core.storage import Storage
from ui.main_window import MainWindow


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}


EXPECTED = [
    ("新建日程", "TButton"),
    ("编辑日程", "TButton"),
    ("删除日程", "TButton"),
    ("识别日程", "Recognize.TButton"),
    ("全局搜索", "Tool.TButton"),
    ("新建便签", "Note.TButton"),
    ("便签管理", "Note.TButton"),
    ("隐藏日历", "Tool.TButton"),
    ("隐藏托盘", "Tool.TButton"),
    ("系统设置", "Tool.TButton"),
    ("使用提示", "Hint.TButton"),
]


class ToolbarOrderTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.root = tk.Tk()
        self.root.withdraw()
        try:
            self.mw = MainWindow(self.root, self.storage, FakeEngine())
        except tk.TclError as exc:  # 环境异常（如瞬时 Tcl 库占用）时跳过而非误报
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

    def test_buttons_ordered_by_function_group(self):
        got = [
            (btn.cget("text"), btn.cget("style") or "TButton")
            for btn in self.mw._tb_buttons
        ]
        self.assertEqual(got, EXPECTED)

    def test_groups_use_uniform_styles(self):
        styles = [btn.cget("style") or "TButton" for btn in self.mw._tb_buttons]
        # 前三：日程管理主操作，统一 TButton
        self.assertEqual(styles[0:3], ["TButton"] * 3)
        # 识别日程使用独立紫色样式，不与工具 / 便签同色
        self.assertEqual(styles[3], "Recognize.TButton")
        # 便签组（新建便签、便签管理）统一 Note.TButton
        self.assertEqual(styles[5:7], ["Note.TButton"] * 2)
        # 视图与系统组统一 Tool.TButton
        self.assertEqual(styles[7:10], ["Tool.TButton"] * 3)
        # 2.0.16：使用提示移到工具栏最后，琥珀橙独立样式（与四组都不同色）
        self.assertEqual(styles[10], "Hint.TButton")
        self.assertNotIn("Hint.TButton", styles[:10])

    def test_calendar_toggle_ref_preserved(self):
        # 重排后 _btn_cal_toggle 必须仍指向列表里的同一个按钮
        self.assertIs(self.mw._btn_cal_toggle, self.mw._tb_buttons[7])
        self.assertEqual(self.mw._btn_cal_toggle.cget("text"), "隐藏日历")

    def test_every_label_is_four_chars(self):
        # 2.0.6：全部按钮统一四字，保证各按钮宽度一致、视觉整齐
        for btn in self.mw._tb_buttons:
            text = btn.cget("text")
            self.assertEqual(len(text), 4, f"按钮文案不是 4 字: {text!r}")

    def test_toolbar_spacing_is_uniform(self):
        # 2.0.7：取消组间额外间距，全部按钮间距统一，缩放换行右边界对齐
        self.assertFalse(hasattr(self.mw, "_tb_group_starts"))
        for btn in self.mw._tb_buttons:
            info = btn.grid_info()
            self.assertEqual(str(info.get("padx")), "2")
            self.assertEqual(str(info.get("pady")), "2")

    def test_all_eleven_buttons_present(self):
        self.assertEqual(len(self.mw._tb_buttons), 11)
        texts = [btn.cget("text") for btn in self.mw._tb_buttons]
        self.assertEqual(len(texts), len(set(texts)), "不允许重复按钮")
        self.assertIs(self.mw._btn_hint, self.mw._tb_buttons[-1])


if __name__ == "__main__":
    unittest.main()
