"""深色主题：配色可读性与样式应用（无截图能力时的替代验证，1.3.0）。"""
import tkinter as tk
import unittest
from tkinter import ttk

from ui.theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    apply_theme,
    contrast_ratio,
    palette,
    resolve_theme_mode,
)


class PaletteContrastTest(unittest.TestCase):
    def test_dark_text_on_bg_readable(self):
        p = DARK_PALETTE
        self.assertGreaterEqual(contrast_ratio(p["text"], p["bg"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(p["text"], p["panel"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(p["muted"], p["panel"]), 3.0)

    def test_dark_buttons_readable(self):
        p = DARK_PALETTE
        self.assertGreaterEqual(contrast_ratio(p["on_primary"], p["primary"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(p["on_primary"], p["note"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(p["on_primary"], p["tool"]), 4.5)

    def test_light_values_unchanged(self):
        # 深色改造不得改动既有浅色色值（大量既有用例/视觉基线依赖它们）
        self.assertEqual(LIGHT_PALETTE["bg"], "#F4F6F9")
        self.assertEqual(LIGHT_PALETTE["primary"], "#2F5496")
        self.assertEqual(LIGHT_PALETTE["panel"], "#FFFFFF")

    def test_palette_keys_match(self):
        self.assertEqual(set(LIGHT_PALETTE), set(DARK_PALETTE))

    def test_hint_button_readable(self):
        # 2.0.16：使用提示琥珀橙按钮的白字对比度达标（浅/深两套均 ≥ 4.5:1）
        for p in (LIGHT_PALETTE, DARK_PALETTE):
            self.assertGreaterEqual(contrast_ratio(p["on_primary"], p["hint"]), 4.5)

    def test_contrast_formula(self):
        self.assertAlmostEqual(contrast_ratio("#FFFFFF", "#000000"), 21.0, places=1)
        self.assertAlmostEqual(contrast_ratio("#000000", "#000000"), 1.0, places=2)

    def test_resolve_mode_always_light(self):
        # 1.3.1：深色观感不佳，任何设置值（含历史残留 dark/auto）都恢复浅色
        for value in ("dark", "auto", "light", "", "garbage", None):
            self.assertEqual(resolve_theme_mode(value), "light")

    def test_default_setting_is_light(self):
        from config import DEFAULT_SETTINGS, KEY_THEME
        self.assertEqual(DEFAULT_SETTINGS[KEY_THEME], "light")


class ApplyThemeTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def test_apply_dark_sets_style_and_returns_mode(self):
        self.assertEqual(apply_theme(self.root, "dark"), "dark")
        style = ttk.Style()
        self.assertEqual(style.lookup("TLabel", "background"), DARK_PALETTE["bg"])
        self.assertEqual(style.lookup("CalDay.TButton", "background"), DARK_PALETTE["panel"])
        self.assertEqual(palette("dark")["panel"], DARK_PALETTE["panel"])
        self.assertEqual(self.root.cget("background"), DARK_PALETTE["bg"])

    def test_apply_unknown_falls_back_to_light(self):
        self.assertEqual(apply_theme(self.root, "neon"), "light")

    def test_apply_light_restores_values(self):
        apply_theme(self.root, "dark")
        apply_theme(self.root, "light")
        style = ttk.Style()
        self.assertEqual(style.lookup("TLabel", "background"), LIGHT_PALETTE["bg"])

    def test_hint_button_style_uses_amber(self):
        apply_theme(self.root, "light")
        style = ttk.Style()
        self.assertEqual(style.lookup("Hint.TButton", "background"), LIGHT_PALETTE["hint"])


if __name__ == "__main__":
    unittest.main()
