"""便签在桌面变色 / 钉后，便签管理面板的颜色块与钉状态应同步刷新。

不依赖真实 tkinter GUI：用 FakeRoot.after(0, cb) 立即模拟事件循环执行，
把 MainWindow._on_note_changed / _refresh_manager_safe 真实方法绑到轻量假对象上跑通整条链路。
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
    """模拟便签管理面板：refresh() 重读库，记录每个便签的颜色与钉状态。"""

    def __init__(self, storage: Storage):
        self.storage = storage
        self.refresh_count = 0
        self.colors = {}
        self.pins = {}

    def refresh(self):
        self.refresh_count += 1
        for n in self.storage.get_all_notes():
            self.colors[n.id] = n.color
            self.pins[n.id] = bool(n.pinned)


class FakeMain:
    """只实现 _on_note_changed 真正用到的成员，避免构造完整 MainWindow。"""

    def __init__(self, storage: Storage):
        self.storage = storage
        self._note_windows = {1: object()}
        self._manager_dialog = FakeManager(storage)
        self.root = FakeRoot()

    def _refresh_open_note_numbers(self):
        pass


class NoteManagerSyncTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.storage.add_note(Note(id=None, content="A", x=0, y=0, w=1, h=1,
                                   color="#FFF3A0", pinned=0, hidden=False))
        self.mw = FakeMain(self.storage)
        # 绑定真实方法，确保测试的是线上代码而非副本
        from ui.main_window import MainWindow
        self.mw._on_note_changed = types.MethodType(
            MainWindow._on_note_changed, self.mw
        )
        self.mw._refresh_manager_safe = types.MethodType(
            MainWindow._refresh_manager_safe, self.mw
        )
        # 初始刷新，记录基线
        self.mw._manager_dialog.refresh()
        self.assertEqual(self.mw._manager_dialog.colors[1], "#FFF3A0")
        self.assertFalse(self.mw._manager_dialog.pins[1])

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_color_change_syncs_manager(self):
        # 模拟用户点便签「色」按钮：底色改为蓝，已落库
        n = self.storage.get_note(1)
        n.color = "#A0D8FF"
        self.storage.update_note(n)

        # 触发便签变色回调（真实方法）
        self.mw._on_note_changed(1)

        # 管理面板应已刷新，且 #1 的颜色块读到了新底色
        self.assertGreaterEqual(self.mw._manager_dialog.refresh_count, 2)
        self.assertEqual(self.mw._manager_dialog.colors[1], "#A0D8FF")

    def test_pin_change_syncs_manager(self):
        # 模拟用户点便签「钉」按钮：置顶，已落库
        n = self.storage.get_note(1)
        n.pinned = 1
        self.storage.update_note(n)

        # 触发便签钉状态回调（真实方法）
        self.mw._on_note_changed(1)

        # 管理面板应已刷新，且 #1 的钉状态读到了「钉住」
        self.assertGreaterEqual(self.mw._manager_dialog.refresh_count, 2)
        self.assertTrue(self.mw._manager_dialog.pins[1])


if __name__ == "__main__":
    unittest.main()
