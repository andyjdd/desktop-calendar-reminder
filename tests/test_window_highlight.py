"""主窗口日历高亮：已禁用事件不计入（1.2.4 修复）。

直接测静态方法 _compute_highlight，无需构建 Tk 窗口。
"""
import unittest
from datetime import date, time

from core.models import Event, REC_NONE, REC_DAILY
from ui.main_window import MainWindow


class TestComputeHighlight(unittest.TestCase):
    def test_disabled_excluded(self):
        ev = [
            Event(id=1, title="a", date=date(2026, 8, 5), time=time(9, 0),
                  recurrence=REC_NONE, enabled=True),
            Event(id=2, title="b", date=date(2026, 8, 10), time=time(9, 0),
                  recurrence=REC_NONE, enabled=False),
        ]
        hl = MainWindow._compute_highlight(ev, 2026, 8)
        self.assertIn(date(2026, 8, 5), hl)
        self.assertNotIn(date(2026, 8, 10), hl)

    def test_enabled_recurring_included(self):
        ev = [Event(id=1, title="a", date=date(2026, 8, 1), time=time(9, 0),
                    recurrence=REC_DAILY, enabled=True)]
        hl = MainWindow._compute_highlight(ev, 2026, 8)
        self.assertEqual(len(hl), 31)  # 每日 → 全月高亮

    # ---------- C1/B12：便签坐标夹取（纯函数，无需 Tk）----------
    def test_clamp_note_pos_preserves_negative(self):
        # 副屏负坐标（如 -1920）应保留为负（不拉回主屏 0），且在 ±一个屏宽内
        x, y = MainWindow._clamp_note_pos(-1920, 0, 1920, 1080)
        self.assertLess(x, 0)                     # 仍在副屏方向
        self.assertGreaterEqual(x, -(1920 - 80))  # 未超过一个屏宽+边距
        self.assertEqual(y, 0)

    def test_clamp_note_pos_limits_off_screen(self):
        # 超过一个屏宽（断连显示器残留坐标）→ 夹回边界
        x, y = MainWindow._clamp_note_pos(-5000, 9000, 1920, 1080)
        self.assertEqual(x, -(1920 - 80))
        self.assertEqual(y, 1080 - 60)

    def test_clamp_note_pos_keeps_normal(self):
        x, y = MainWindow._clamp_note_pos(100, 200, 1920, 1080)
        self.assertEqual((x, y), (100, 200))


if __name__ == "__main__":
    unittest.main()
