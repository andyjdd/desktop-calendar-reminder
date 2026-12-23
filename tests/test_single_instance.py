"""单实例互斥逻辑测试（mock 底层调用 + 一条真实 Win32 回归，2.0.11）。

背景：旧实现 `ctypes.windll.kernel32.GetLastError()` 恒为 0（windll 不保存 last
error），`ERROR_ALREADY_EXISTS(183)` 判不出 → 互斥失效，两个实例可同时存活
（2026-12-21 实测两个 2.0.8 进程同时运行）。现改用 `WinDLL(use_last_error=True)`
+ `ctypes.get_last_error()`；这里既 mock 分支，也用真 API 验证能判出重复。
"""
import os
import unittest
from unittest import mock

import main


class SingleInstanceTest(unittest.TestCase):
    def setUp(self):
        main._MUTEX_HANDLE = None

    def test_first_instance_returns_true(self):
        with mock.patch.object(main, "_create_mutex", return_value=(7, False)):
            self.assertTrue(main._acquire_single_instance())
        self.assertEqual(main._MUTEX_HANDLE, 7)

    def test_second_instance_returns_false(self):
        with mock.patch.object(main, "_create_mutex", return_value=(8, True)), \
             mock.patch.object(main, "_close_handle") as close:
            self.assertFalse(main._acquire_single_instance())
            close.assert_called_once_with(8)

    def test_create_failure_does_not_block(self):
        # 拿不到锁（权限等）不阻塞启动
        with mock.patch.object(main, "_create_mutex", return_value=(None, False)):
            self.assertTrue(main._acquire_single_instance())

    def test_signal_existing_instance_sets_event(self):
        k = mock.MagicMock()
        k.OpenEventW.return_value = 9
        with mock.patch.object(main, "_get_kernel32", return_value=k):
            main._signal_existing_instance()
        k.OpenEventW.assert_called_once_with(
            main._EVENT_MODIFY_STATE, False, main._EVENT_NAME
        )
        k.SetEvent.assert_called_once_with(9)
        k.CloseHandle.assert_called_once_with(9)

    def test_signal_missing_event_is_safe(self):
        k = mock.MagicMock()
        k.OpenEventW.return_value = 0
        with mock.patch.object(main, "_get_kernel32", return_value=k):
            main._signal_existing_instance()  # 不应抛异常
        k.SetEvent.assert_not_called()

    def test_real_mutex_detects_duplicate(self):
        """真机回归：第二次创建同名互斥量必须判为已存在（否则双开）。"""
        if os.name != "nt":
            self.skipTest("仅 Windows")
        old_name = main._MUTEX_NAME
        main._MUTEX_NAME = f"DesktopCalendar_TestMutex_{os.getpid()}"
        try:
            main._MUTEX_HANDLE = None
            self.assertTrue(main._acquire_single_instance(), "首次创建应成功")
            self.assertFalse(
                main._acquire_single_instance(),
                "第二次应检测到 ERROR_ALREADY_EXISTS 并返回 False",
            )
        finally:
            main._MUTEX_NAME = old_name
            main._MUTEX_HANDLE = None


if __name__ == "__main__":
    unittest.main()
