"""便签关闭(点 X)后，便签管理面板的显示/隐藏按钮应同步翻成「显示」。

不依赖真实 tkinter GUI：用 FakeRoot.after(0, cb) 立即模拟事件循环执行，
并把 MainWindow._on_note_closed 真实方法绑定到轻量假对象上跑通整条链路。
"""
import os
import tempfile
import types
import unittest

from core.models import Note
from core.storage import Storage


class FakeRoot:
    """模拟 tkinter 根：after(0, cb) 立即执行，等价于下一轮事件循环。"""

    def after(self, _ms, cb):
        cb()


class FakeManager:
    """模拟便签管理面板：refresh() 重读库，记录每个便签应显示的按钮文案。"""

    def __init__(self, storage: Storage):
        self.storage = storage
        self.refresh_count = 0
        self.status = {}  # note_id -> "显示" / "隐藏"

    def refresh(self):
        self.refresh_count += 1
        for n in self.storage.get_all_notes():
            self.status[n.id] = "显示" if n.hidden else "隐藏"


class FakeMain:
    """只实现 _on_note_closed 真正用到的成员，避免构造完整 MainWindow。"""

    def __init__(self, storage: Storage):
        self.storage = storage
        self._note_windows = {1: object(), 2: object()}
        self._manager_dialog = FakeManager(storage)
        self.root = FakeRoot()

    def _refresh_open_note_numbers(self):
        pass


class NoteCloseSyncTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.storage.add_note(Note(id=None, content="A", x=0, y=0, w=1, h=1,
                                   color="#FFFFFF", pinned=0, hidden=False))
        self.storage.add_note(Note(id=None, content="B", x=0, y=0, w=1, h=1,
                                   color="#FFFFFF", pinned=0, hidden=False))
        self.mw = FakeMain(self.storage)
        # 绑定真实方法，确保测试的是线上代码而非副本
        from ui.main_window import MainWindow
        self.mw._on_note_closed = types.MethodType(MainWindow._on_note_closed, self.mw)
        self.mw._refresh_manager_safe = types.MethodType(
            MainWindow._refresh_manager_safe, self.mw
        )

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_close_flips_manager_button_to_show(self):
        # 初始：两个便签都在桌面可见 -> 管理面板显示「隐藏」按钮
        self.mw._manager_dialog.refresh()
        self.assertEqual(self.mw._manager_dialog.status[1], "隐藏")
        self.assertEqual(self.mw._manager_dialog.status[2], "隐藏")

        # 模拟用户点便签 #1 的 X：正文非空 -> 隐藏保留(hidden=1) 落库
        n1 = self.storage.get_note(1)
        n1.hidden = True
        self.storage.update_note(n1)

        # 触发便签关闭回调（真实方法）
        self.mw._on_note_closed(1)

        # 管理面板应已刷新，且 #1 的按钮翻成「显示」
        self.assertGreaterEqual(self.mw._manager_dialog.refresh_count, 1)
        self.assertEqual(self.mw._manager_dialog.status[1], "显示")
        self.assertEqual(self.mw._manager_dialog.status[2], "隐藏")
        # 关闭的便签窗口应从登记表移除
        self.assertNotIn(1, self.mw._note_windows)
        self.assertIn(2, self.mw._note_windows)


if __name__ == "__main__":
    unittest.main()
