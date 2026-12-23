"""2.1.3 悬停气泡测试：内容完整性、半透明/非聚焦、超长截断、刷新时收起。"""
import datetime
import os
import tempfile
import tkinter as tk
import unittest
from types import SimpleNamespace

from core.models import Event
from core.storage import Storage
from ui.main_window import MainWindow
from ui.tooltip import HoverTooltip, format_event_tooltip


class FakeEngine:
    def get_snoozed(self):
        return {}

    def next_due_map(self):
        return {}


class TooltipFormatTest(unittest.TestCase):
    def test_includes_all_fields_and_full_note(self):
        e = Event(
            title="中集二期项目策划会",
            date=datetime.date(2026, 12, 22),
            time=datetime.time(16, 30),
            recurrence="monthly",
            monthly_last_day=True,
            advance_minutes=15,
            enabled=False,
            note="【原通知】\n" + "会议通知正文" * 50,
        )
        t = format_event_tooltip(e, datetime.date(2026, 12, 22), finished=True,
                                 snooze_text="（约5分钟后再次提醒）")
        self.assertIn("【中集二期项目策划会】", t)
        self.assertIn("2026-12-22（周二） 16:30", t)
        self.assertIn("重复：每月（当月最后一天）", t)
        self.assertIn("提前 15 分钟提醒", t)
        self.assertIn("状态：已禁用、已结束、约5分钟后再次提醒", t)
        self.assertIn("【原通知】", t)
        self.assertIn("会议通知正文" * 50, t)

    def test_no_note_omits_blank_section(self):
        e = Event(title="短会", date=datetime.date(2026, 12, 22),
                  time=datetime.time(9, 0))
        t = format_event_tooltip(e, datetime.date(2026, 12, 22))
        self.assertIn("【短会】", t)
        self.assertNotIn("【原通知】", t)
        self.assertFalse(t.endswith("\n"))


class TooltipWindowTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        self.root.withdraw()
        self.tip = HoverTooltip(self.root, wraplength=320)

    def tearDown(self):
        try:
            self.tip.hide_now()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def test_shows_semi_transparent_topmost_toplevel(self):
        text = "【标题】\n2026-12-22（周二） 16:30\n\n【原通知】\n正文全部内容"
        self.tip.show_now(lambda: text, 100, 100)
        self.root.update()
        win = self.tip.win
        self.assertIsNotNone(win)
        self.assertTrue(win.winfo_exists())
        self.assertEqual(win.overrideredirect(), 1)
        self.assertEqual(int(win.attributes("-topmost")), 1)
        alpha = float(win.attributes("-alpha"))
        self.assertGreater(alpha, 0.5)
        self.assertLess(alpha, 1.0)
        self.assertEqual(self.tip.label.cget("text"), text)
        self.tip.hide_now()
        self.assertIsNone(self.tip.win)

    def test_long_text_truncated_to_screen_height(self):
        long_text = "【长通知】\n" + "这是一段很长的会议通知内容。" * 300
        self.tip.show_now(lambda: long_text, 100, 100)
        self.root.update()
        max_h = int(self.tip.win.winfo_screenheight() * self.tip.max_height_ratio)
        self.assertLessEqual(self.tip.win.winfo_reqheight(), max_h + 20)
        self.assertIn("内容过长已截断", self.tip.label.cget("text"))
        self.tip.hide_now()

    def test_empty_provider_shows_nothing(self):
        self.tip.show_now(lambda: "   ", 100, 100)
        self.assertIsNone(self.tip.win)

    def test_moving_to_another_item_updates_visible_bubble(self):
        # 2.1.4：气泡已显示时移到另一条日程，内容必须立即换成新条目的
        self.tip.show_now(lambda: "【第一条】\n备注A", 100, 100)
        self.root.update()
        old_win = self.tip.win
        self.assertIsNotNone(old_win)
        ev = SimpleNamespace(x_root=600, y_root=420)
        self.tip.schedule(lambda: "【第二条】\n备注B", ev)
        self.root.update()
        self.assertIs(self.tip.win, old_win)  # 复用同一窗口，不重新闪现
        self.assertEqual(self.tip.label.cget("text"), "【第二条】\n备注B")
        # 位置跟随新指针（600,420）附近，而不是停在旧位置
        self.assertGreaterEqual(self.tip.win.winfo_x(), 560)
        self.assertGreaterEqual(self.tip.win.winfo_y(), 380)
        self.tip.hide_now()

    def test_click_pins_bubble_and_second_click_unpins(self):
        # 2.1.5：单击固定显示，鼠标移出也不消失；同一条再点取消
        row = tk.Label(self.root, text="row")
        provider = lambda: "【固定】\n完整备注内容"
        self.tip.attach([row], provider)
        self.tip.toggle_pin(provider, 200, 200, group=(row,))
        self.root.update()
        self.assertTrue(self.tip.pinned)
        self.assertEqual(self.tip.label.cget("text"), "【固定】\n完整备注内容")
        self.tip.schedule_hide()  # 模拟鼠标移出
        self.root.update()
        self.assertIsNotNone(self.tip.win)
        self.assertTrue(self.tip.pinned)
        self.tip.toggle_pin(provider, 200, 200, group=(row,))
        self.assertIsNone(self.tip.win)
        self.assertFalse(self.tip.pinned)

    def test_pinned_bubble_still_follows_hover_on_other_items(self):
        # 2.1.6：单击固定后，鼠标移到另一条日程气泡仍要切换内容并跟随；
        # 固定只表示离开日程区不消失，停在空白处保留最后显示的一条
        pa = lambda: "【A】内容A"
        pb = lambda: "【B】内容B"
        self.tip.toggle_pin(pa, 100, 100)
        self.root.update()
        self.assertEqual(self.tip.label.cget("text"), "【A】内容A")
        win = self.tip.win
        self.tip.schedule(pb, SimpleNamespace(x_root=500, y_root=400))
        self.root.update()
        self.assertIs(self.tip.win, win)  # 复用窗口
        self.assertEqual(self.tip.label.cget("text"), "【B】内容B")
        self.assertTrue(self.tip.pinned)
        self.assertGreaterEqual(self.tip.win.winfo_x(), 460)  # 跟随新指针
        # 鼠标移出所有日程（空白处）：固定状态不收起
        self.tip.schedule_hide()
        self.root.update()
        self.assertIsNotNone(self.tip.win)
        # 单击当前显示的 B：因为没有点过 B，先固定 B；再单击 B 才收起
        self.tip.toggle_pin(pb, 500, 400)
        self.root.update()
        self.assertIsNotNone(self.tip.win)
        self.assertTrue(self.tip.pinned)
        self.tip.toggle_pin(pb, 500, 400)
        self.assertIsNone(self.tip.win)
        self.assertFalse(self.tip.pinned)

    def test_outside_click_unpins_and_closes(self):
        # 2.1.5：固定后点空白处（非当前条目）关闭并取消固定
        pa = lambda: "【A】内容A"
        self.tip.toggle_pin(pa, 100, 100)
        self.root.update()
        self.tip._on_root_click(SimpleNamespace(widget=self.root))
        self.assertIsNone(self.tip.win)
        self.assertFalse(self.tip.pinned)

    def test_long_text_bubble_near_pointer_not_origin(self):
        # 2.1.4：长内容先 withdraw 再定位，最终位置在指针旁而非左上角
        long_text = "【长通知】\n" + "这是一段很长的会议通知内容。" * 200
        self.tip.show_now(lambda: long_text, 480, 360)
        self.root.update()
        self.assertIsNotNone(self.tip.win)
        self.assertGreater(self.tip.win.winfo_x(), 0)
        self.assertGreater(self.tip.win.winfo_y(), 0)
        self.tip.hide_now()


class MainWindowTooltipTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.note = "【原通知】\n定于2026年12月22日16:30在三楼会议室召开安全生产例会。"
        self.storage.add_event(Event(
            title="安全生产例会", date=datetime.date.today(),
            time=datetime.time(16, 30), note=self.note,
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
            self.mw._tip.hide_now()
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

    def test_row_widgets_have_hover_binding_and_tooltip_text(self):
        meta = self.mw._row_meta[0]
        self.assertTrue(meta["row"].bind("<Enter>"))
        self.assertTrue(meta["label"].bind("<Enter>"))
        text = format_event_tooltip(meta["event"], self.mw.selected_date)
        self.assertIn(self.note, text)

    def test_tooltip_default_width_is_wider(self):
        # 2.1.4：默认折行宽度放宽到 640px，长备注不再又窄又高
        self.assertEqual(self.mw._tip.wraplength, 640)

    def test_tooltip_shows_full_note_and_hides_on_refresh(self):
        meta = self.mw._row_meta[0]
        provider = lambda: format_event_tooltip(meta["event"], self.mw.selected_date)
        self.mw._tip.show_now(provider, 200, 200)
        self.root.update()
        self.assertIsNotNone(self.mw._tip.win)
        self.assertIn(self.note, self.mw._tip.label.cget("text"))
        self.mw.refresh()
        self.assertIsNone(self.mw._tip.win)


if __name__ == "__main__":
    unittest.main()
