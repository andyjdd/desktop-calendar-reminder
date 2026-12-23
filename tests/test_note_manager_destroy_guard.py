"""回归测试：便签管理面板的 <Destroy> 守卫。

历史 bug：面板把 <Destroy> 绑在自己窗口上，但 refresh() 销毁列表行（子控件）时，
Destroy 事件会从子控件冒泡到面板，导致 owner._manager_dialog 被误清空；
清空之后所有便签操作（变色/钉/关闭）都不再能触发面板刷新（"点了 X 不同步"）。

本测试直接验证 _on_destroy 的守卫：子控件销毁忽略，面板自身销毁才清空引用。
"""
import types
import unittest


class FakeEvent:
    def __init__(self, widget):
        self.widget = widget


class TestNoteManagerDestroyGuard(unittest.TestCase):

    def _make_dialog(self, win_path=".dialog"):
        """构造一个最小替身对象，仅含 _on_destroy 所需的属性。"""
        owner = types.SimpleNamespace(_manager_dialog="ALIVE")
        dlg = types.SimpleNamespace(owner=owner, win=win_path)
        dlg._on_destroy = types.MethodType(
            __import__("ui.sticky_note", fromlist=["NoteManagerDialog"])
            .NoteManagerDialog._on_destroy,
            dlg,
        )
        return dlg, owner

    def test_child_destroy_does_not_clear_ref(self):
        """子控件（列表行）销毁冒泡到面板 —— 必须忽略，引用保持。"""
        dlg, owner = self._make_dialog(win_path=".dialog")
        # 模拟列表行的 Destroy 事件（widget 不是面板自身）
        ev = FakeEvent(widget=".dialog.!frame3")
        dlg._on_destroy(ev)
        self.assertEqual(owner._manager_dialog, "ALIVE",
                         "子控件销毁不应清空 _manager_dialog")

    def test_self_destroy_clears_ref(self):
        """面板自身销毁 —— 才清空引用。"""
        dlg, owner = self._make_dialog(win_path=".dialog")
        ev = FakeEvent(widget=".dialog")  # 与面板自身路径一致
        dlg._on_destroy(ev)
        self.assertIsNone(owner._manager_dialog,
                          "面板自身销毁应清空 _manager_dialog")

    def test_no_event_arg_is_safe(self):
        """无事件参数（如直接调用）时，按面板自身处理并清空。"""
        dlg, owner = self._make_dialog(win_path=".dialog")
        dlg._on_destroy(None)
        self.assertIsNone(owner._manager_dialog)


if __name__ == "__main__":
    unittest.main()
