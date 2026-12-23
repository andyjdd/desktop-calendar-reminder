"""验证升级后开机自启注册表路径自动刷新（1.1.17）。

回归点：以前 Run 键只在「设置→确定」时写入，用户直接运行新版本而不重进设置，
任务管理器里的自启项仍指向旧版 exe。现在每次启动若已开启自启，
refresh_autostart_to_current() 必须把 Run 键值刷新成本次运行的 exe 路径。
"""
import sys
import unittest
from unittest import mock

import ui.settings_dialog as sd


class AutostartRefreshTest(unittest.TestCase):
    def _fake_reg(self, existing_value="OLD_PATH\\old.exe", enabled=True):
        """构造一个假的 winreg 模块：Run 键存在与否由 enabled/existing_value 决定。"""
        store = {}
        if enabled and existing_value is not None:
            store[sd.APP_NAME] = existing_value

        calls = {"set": []}

        class _Key:
            def __init__(self, path):
                self.path = path

        def open_key(root, path, *a, **k):
            if path == sd.REG_PATH:
                return _Key(path)
            raise OSError("unexpected path")

        def query_value(key, name):
            if name in store:
                return store[name], 1
            raise FileNotFoundError("missing")

        def set_value(key, name, reserved, typ, val):
            store[name] = val
            calls["set"].append((name, val))

        def delete_value(key, name):
            store.pop(name, None)

        class _FakeWinreg:
            HKEY_CURRENT_USER = 0x80000001
            KEY_SET_VALUE = 0x2
            KEY_READ = 0x20019
            REG_SZ = 1
            OpenKey = staticmethod(open_key)
            QueryValueEx = staticmethod(query_value)
            SetValueEx = staticmethod(set_value)
            DeleteValue = staticmethod(delete_value)
            CloseKey = staticmethod(lambda k: None)

        return _FakeWinreg, store, calls

    def test_refresh_updates_path_when_enabled(self):
        fake, store, calls = self._fake_reg(existing_value="C:\\old\\桌面日历闹钟_1.1.15.exe")
        with mock.patch.object(sd, "winreg", fake):
            sd.refresh_autostart_to_current()
        # Run 键被重写为当前进程对应的自启目标（测试环境非 frozen，故为 python main.py 命令）
        self.assertEqual(store[sd.APP_NAME], sd._current_autostart_target())
        self.assertEqual(calls["set"][0][0], sd.APP_NAME)

    def test_no_refresh_when_disabled(self):
        fake, store, calls = self._fake_reg(existing_value=None, enabled=False)
        with mock.patch.object(sd, "winreg", fake):
            sd.refresh_autostart_to_current()
        # 未开启自启：绝不写入，也不新增 Run 项（不会误开启）
        self.assertNotIn(sd.APP_NAME, store)
        self.assertEqual(calls["set"], [])


if __name__ == "__main__":
    unittest.main()
