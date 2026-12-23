"""center_on_parent 尺寸回归：弹窗不写死固定 geometry 时，窗口按内容自然尺寸
展开，保证日历/文字等完整显示（开 DPI 感知后不能被压扁或裁切）。"""
import re
import tkinter as tk
import unittest

from ui.theme import center_on_parent


class CenterOnParentSizeTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def _size(self, win):
        m = re.match(r"^(\d+)x(\d+)", win.geometry())
        self.assertIsNotNone(m, f"geometry 未含尺寸: {win.geometry()!r}")
        return int(m.group(1)), int(m.group(2))

    def test_uses_content_natural_size(self):
        """弹窗不设固定 geometry 时，窗口应按内容自然尺寸展开，完整容纳内容。"""
        child = tk.Toplevel(self.root)
        big = tk.Frame(child, width=520, height=420)
        big.pack()
        child.update_idletasks()
        center_on_parent(child, self.root)
        w, h = self._size(child)
        self.assertGreaterEqual(w, 520)
        self.assertGreaterEqual(h, 420)


if __name__ == "__main__":
    unittest.main()
