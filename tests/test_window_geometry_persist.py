"""主窗口位置/大小记忆（1.2.3 新增）：重启后恢复上次窗口几何。

回归点：此前主窗口 geometry 硬编码 1000x680 + 启动时 state("zoomed")，
重启后窗口回到默认位置与最大化，用户调整的窗口位置/尺寸丢失。

逻辑拆为与 Tk 解耦的纯函数 encode_geometry/decode_geometry（可单测），
MainWindow._restore_geometry / save_window_geometry 只做 Tk 薄包装。
测试中对 root.geometry / root.state 打 patch，避免依赖无头 Tk 的真实几何应用。
"""
import os
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from config import KEY_WIN_GEOMETRY
from core.storage import Storage
from ui.main_window import (
    MainWindow,
    encode_geometry,
    decode_geometry,
)


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}


class GeometryCodecTest(unittest.TestCase):
    def test_encode_normal(self):
        self.assertEqual(encode_geometry("normal", "1200x700+50+60"), "normal:1200x700+50+60")

    def test_encode_iconic_treated_as_normal(self):
        # 最小化（iconic）时 geometry 仍是最小化前的正常位置，按 normal 存
        self.assertEqual(encode_geometry("iconic", "1200x700+50+60"), "normal:1200x700+50+60")

    def test_encode_zoomed(self):
        # 最大化只存标记，不存最大化瞬间的全屏尺寸
        self.assertEqual(encode_geometry("zoomed", "1920x1040+0+0"), "zoomed")

    def test_decode_zoomed(self):
        self.assertEqual(decode_geometry("zoomed"), (True, "1000x680"))

    def test_decode_normal(self):
        self.assertEqual(decode_geometry("normal:1200x700+50+60"), (False, "1200x700+50+60"))

    def test_decode_empty_returns_default(self):
        self.assertEqual(decode_geometry(""), (False, "1000x680"))

    def test_decode_malformed_returns_default(self):
        self.assertEqual(decode_geometry("garbage:xyz"), (False, "1000x680"))


class GeometryPersistTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.root = tk.Tk()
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

    def test_save_writes_normal_geometry(self):
        with patch.object(self.mw.root, "geometry", return_value="1200x700+50+60"):
            self.mw.save_window_geometry()
        self.assertEqual(
            self.storage.get_setting(KEY_WIN_GEOMETRY), "normal:1200x700+50+60"
        )

    def test_save_writes_zoomed_when_maximized(self):
        with patch.object(self.mw.root, "state", return_value="zoomed"):
            self.mw.save_window_geometry()
        self.assertEqual(self.storage.get_setting(KEY_WIN_GEOMETRY), "zoomed")

    def test_restore_applies_saved_normal(self):
        self.storage.set_setting(KEY_WIN_GEOMETRY, "normal:1200x700+50+60")
        recorded = []
        with patch.object(self.mw.root, "geometry", side_effect=lambda g=None: recorded.append(g)):
            self.mw._restore_geometry()
        self.assertIn("1200x700+50+60", recorded)

    def test_restore_applies_zoomed_state(self):
        self.storage.set_setting(KEY_WIN_GEOMETRY, "zoomed")
        states = []
        with patch.object(self.mw.root, "state", side_effect=lambda s=None: states.append(s)):
            self.mw._restore_geometry()
        self.assertIn("zoomed", states)


if __name__ == "__main__":
    unittest.main()
