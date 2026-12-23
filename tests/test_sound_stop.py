"""提示音「停止 / 防重叠」回归测试。

对应缺陷：
  1. 关闭提醒窗口后声音不停
  2. 试听无法停止 + 连点两下重叠播放
  3. 播放卡顿（重叠混流导致）

根因（QA 实测）：MCI 设备具有**线程亲和性**——由 A 线程 `open` 的设备，
从 B 线程发送 `stop/close` 会返回 263 (MCIERR_INVALID_DEVICE_NAME) 而静默失败。
当前实现在后台线程 open 设备，却从 tkinter 主线程调用 stop_sound()，
因此 stop 实际未生效，声音会一直播完整首。

本测试用假的 _winmm 记录「每条 mci 命令由哪个线程发出」，
从而在**不发声、可重复**的前提下钉死上述根因。

注意：test_stop_is_issued_from_device_owning_thread 与
      test_rapid_double_play_no_overlap 在缺陷修复前会失败（属预期），
      修复后必须全部转绿。
"""
from __future__ import annotations

import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import DEFAULT_SOUND  # noqa: E402
import ui.sound_player as sp  # noqa: E402


class FakeWinmm:
    """模拟 winmm.dll：记录每条命令及其发出线程，open 带真实的耗时。"""

    def __init__(self, open_latency: float = 0.12):
        self.open_latency = open_latency
        self.calls: list[tuple[int, str]] = []
        self._lock = threading.Lock()

    def mciSendStringW(self, cmd, buf, size, cb):  # noqa: ANN001
        if cmd.startswith("open"):
            # 真实 MCI 打开 mp3 需要上百毫秒，正是竞态窗口的来源
            time.sleep(self.open_latency)
        with self._lock:
            self.calls.append((threading.get_ident(), cmd))
        if cmd.startswith("status") and "length" in cmd:
            try:
                buf.value = "1000"
            except Exception:  # noqa: BLE001
                pass
        return 0

    def cmds(self, prefix: str) -> list[tuple[int, str]]:
        with self._lock:
            return [(t, c) for t, c in self.calls if c.startswith(prefix)]


class SoundStopRegressionTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeWinmm()
        # 屏蔽真实发声
        self._patches = [
            mock.patch.object(sp, "_winmm", self.fake),
            mock.patch.object(sp, "winsound", mock.MagicMock()),
        ]
        for p in self._patches:
            p.start()
        # 强制走 MCI 回退路径：本类钉死的是 MCI 设备线程亲和性根因（rc=263 静默失败），
        # 与 WMP 是否可用无关——置位后无论运行环境有无 pywin32 都确定性地走 MCI。
        sp._WMP_FORCE_MCI = True
        with sp._lock:
            sp._active_aliases.clear()

    def tearDown(self):
        try:
            # 等待仍在 open 中的后台线程完成登记，避免它们「迟到」污染下一个用例
            time.sleep(self.fake.open_latency + 0.25)
            sp.stop_sound()
        finally:
            sp._WMP_FORCE_MCI = False
            for p in self._patches:
                p.stop()
            with sp._lock:
                sp._active_aliases.clear()

    @staticmethod
    def _active() -> int:
        with sp._lock:
            return len(sp._active_aliases)

    # ---------- A1 ----------
    def test_play_sound_returns_immediately(self):
        """play_sound 必须立即返回，不阻塞 tkinter 主线程。"""
        t0 = time.perf_counter()
        sp.play_sound(DEFAULT_SOUND)
        cost_ms = (time.perf_counter() - t0) * 1000
        self.assertLess(cost_ms, 500, f"play_sound 阻塞了主线程 {cost_ms:.1f}ms")

    # ---------- 根因 ----------
    def test_stop_is_issued_from_device_owning_thread(self):
        """stop/close 必须由 open 该设备的同一线程发出，否则 MCI 返回 263 静默失败。"""
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.5)  # 等后台线程完成 open 并登记 alias

        opens = self.fake.cmds("open")
        self.assertTrue(opens, "未发出 open 命令")
        owner_tid, open_cmd = opens[-1]
        alias = open_cmd.split("alias ")[-1].strip()

        sp.stop_sound()  # 从主线程调用（等价于点「知道了」/关闭设置窗）
        time.sleep(0.2)

        stops = [t for t, c in self.fake.calls
                 if c.startswith(("stop ", "close ")) and alias in c]
        self.assertTrue(stops, "stop_sound() 未对活跃 alias 发出 stop/close")
        for tid in stops:
            self.assertEqual(
                tid, owner_tid,
                "stop/close 由非持有线程发出，MCI 将返回 263 而静默失败，"
                "声音不会真正停止",
            )

    # ---------- A2 ----------
    def test_rapid_double_play_no_overlap(self):
        """快速连点两次，活跃设备数必须 <=1（否则两路同时出声=混流）。"""
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.01)          # 快于 MCI open 耗时，真实用户手速可达
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.6)           # 等两个线程都完成 open
        self.assertLessEqual(
            self._active(), 1,
            f"检测到 {self._active()} 路设备同时活跃，声音重叠混流未根除",
        )

    def test_multi_click_no_overlap(self):
        """五连点同样不得出现多路活跃。"""
        for _ in range(5):
            sp.play_sound(DEFAULT_SOUND)
            time.sleep(0.02)
        time.sleep(0.8)
        self.assertLessEqual(self._active(), 1)

    # ---------- 架构不变量 ----------
    def test_single_long_lived_worker_no_thread_leak(self):
        """必须始终只有一个音频工作线程。

        这是线程亲和性修复的architectural前提：若有人「优化」回
        「每次播放起一个新线程」，stop 会再次跨线程失效（rc=263），
        本用例负责在 CI 里第一时间拦住这种回退。
        """
        def worker_count() -> int:
            return sum(1 for t in threading.enumerate()
                       if t.name == "dc-audio-worker" and t.is_alive())

        for _ in range(12):
            sp.play_sound(DEFAULT_SOUND)
            time.sleep(0.01)
        time.sleep(0.5)
        self.assertEqual(
            worker_count(), 1,
            "音频工作线程数不为 1，可能已退回「每次播放新起线程」的旧模型",
        )
        sp.stop_sound()
        time.sleep(0.3)
        self.assertEqual(worker_count(), 1, "stop 后工作线程应继续存活复用")

    def test_worker_survives_and_serves_after_errors(self):
        """worker 不得因单条命令异常而退出，否则后续播放全部失效。"""
        sp.play_sound("C:/definitely_not_here.mp3")
        sp.play_sound("")
        time.sleep(0.5)
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.5)
        self.assertEqual(
            self._active(), 1,
            "经历失败命令后 worker 未能继续正常播放，可能已退出",
        )

    # ---------- A3 ----------
    def test_stop_sound_clears_active_aliases(self):
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.4)
        sp.stop_sound()
        time.sleep(0.2)
        self.assertEqual(self._active(), 0)

    # ---------- A4 ----------
    def test_fallback_paths_do_not_raise(self):
        """空路径 / 不存在的文件应回退蜂鸣，且不抛异常（含后台线程）。"""
        errors: list[str] = []
        old_hook = threading.excepthook
        threading.excepthook = lambda a: errors.append(repr(a.exc_value))
        try:
            sp.play_sound("")
            sp.play_sound("C:/definitely_not_here.mp3")
            time.sleep(0.4)
        finally:
            threading.excepthook = old_hook
        self.assertEqual(errors, [], f"后台播放线程抛出异常: {errors}")


def tearDownModule():
    """模块级收尾：显式停掉常驻的 dc-audio-worker 线程。

    本模块每个用例都通过 play_sound 启动了单例音频工作线程，stop_sound()
    按设计不会杀它（长期存活复用）。若不显式 shutdown_audio()，
    该 daemon 线程会一直活到进程退出——此时 tkinter/Tcl 正在做最终化，
    线程跨线程触碰音频资源会触发
    "Tcl_AsyncDelete: async handler deleted by the wrong thread" 崩溃。
    在正常控制流里停掉它即可彻底规避。

    注意：`python -m unittest <模块>` 会调用本函数，但 **unittest discover
    不调用模块级 tearDownModule**（实测标记文件未生成），所以真正兜底的是
    最后一个测试类的 `tearDownClass`（见 WmpBackendTest）——discover 对类级
    fixture 是可靠调用的。这里保留本函数是为了直接跑单模块时的卫生。
    """
    sp.shutdown_audio()


class CloseHookStaticTest(unittest.TestCase):
    """静态挂点：确保三处关闭路径都会先静音再销毁窗口。"""

    def test_notification_close_stops_before_destroy(self):
        import inspect
        from ui.notification_popup import NotificationPopup

        src = inspect.getsource(NotificationPopup._close)
        i_stop, i_destroy = src.find("stop_sound()"), src.find("win.destroy()")
        self.assertNotEqual(i_stop, -1, "_close 未调用 stop_sound()")
        self.assertNotEqual(i_destroy, -1)
        self.assertLess(i_stop, i_destroy, "stop_sound() 必须在 win.destroy() 之前")

    def test_all_close_paths_funnel_into_close(self):
        import inspect
        from ui.notification_popup import NotificationPopup

        self.assertIn("self._close(", inspect.getsource(NotificationPopup._dismiss))
        self.assertIn("self._close(", inspect.getsource(NotificationPopup._snooze))
        show = inspect.getsource(NotificationPopup._show)
        self.assertIn("WM_DELETE_WINDOW", show)
        self.assertIn("self._dismiss(", show)

    def test_settings_dialog_stop_hooks(self):
        import inspect
        from ui.settings_dialog import SettingsDialog

        self.assertFalse(
            isinstance(SettingsDialog.__dict__.get("_preview"), staticmethod),
            "_preview 必须是实例方法才能访问 self._previewing",
        )
        self.assertIn("_cancel", SettingsDialog.__dict__)
        self.assertIn("_stop_preview", SettingsDialog.__dict__)
        self.assertIn("_stop_preview()", inspect.getsource(SettingsDialog._save))
        show = inspect.getsource(SettingsDialog.show)
        cancel_btn = [ln for ln in show.splitlines() if 'text="取消"' in ln]
        proto = [ln for ln in show.splitlines() if "WM_DELETE_WINDOW" in ln]
        self.assertTrue(cancel_btn and "_cancel" in cancel_btn[0])
        self.assertTrue(proto and "_cancel" in proto[0])


class WmpBackendTest(unittest.TestCase):
    """WMP 首选后端的调度与回退逻辑（MP3 卡顿修复的核心）。

    不依赖真实 WMP/COM：通过 mock 强制后端选择，验证
    「优先 WMP、WAV 走 winsound、WMP 不可用或打开失败时回退 MCI、
     绝不双路同时出声」。与 SoundStopRegressionTest 互为补充——
    前者钉死 MCI 线程亲和性根因，本类钉死 WMP 优先调度逻辑。
    """

    @classmethod
    def tearDownClass(cls):
        """类级收尾（discover 可靠调用，区别于模块级 tearDownModule）。

        本类/本模块的用例通过 play_sound 启动了常驻单例音频工作线程，
        它不会因 stop_sound() 退出。若让它活到进程退出，tkinter/Tcl 最终化时
        该 daemon 线程仍跨线程触碰音频资源，触发
        "Tcl_AsyncDelete: async handler deleted by the wrong thread" 崩溃。
        这里显式 shutdown_audio() 在正常控制流里停掉它。
        本类定义在文件末尾，运行顺序上保证最后执行。
        """
        sp.shutdown_audio()

    def setUp(self):
        self.fake = FakeWinmm(open_latency=0.02)
        sp._WMP_FORCE_MCI = False
        # 所有 mock 在整段测试期间持续生效（音频命令由后台 worker 线程异步消费，
        # 若用 with 块包裹，worker 在块结束后才执行时 mock 已撤掉会误报）。
        self._patches = [
            mock.patch.object(sp, "_winmm", self.fake),
            mock.patch.object(sp, "winsound", mock.MagicMock()),
            mock.patch.object(sp, "_play_via_wmp", mock.MagicMock(return_value=True)),
            mock.patch.object(sp, "_play_via_mci", mock.MagicMock(return_value=True)),
            mock.patch.object(sp, "_wmp_backend_available"),
        ]
        for p in self._patches:
            p.start()
        sp._wmp_backend_available.return_value = True  # 默认：WMP 可用（优先）
        with sp._lock:
            sp._active_aliases.clear()

    def tearDown(self):
        try:
            time.sleep(self.fake.open_latency + 0.2)
            sp.stop_sound()
        finally:
            sp._WMP_FORCE_MCI = False
            for p in self._patches:
                p.stop()
            with sp._lock:
                sp._active_aliases.clear()

    def test_mp3_prefers_wmp_over_mci(self):
        """mp3 必须优先走 WMP，不得先/同时尝试 MCI。"""
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.3)
        sp._play_via_wmp.assert_called()
        # 同一播放周期内不应出现 MCI open（否则说明 WMP 优先被绕过）
        self.assertEqual(len(self.fake.cmds("open")), 0,
                         "mp3 不应先走 MCI，WMP 优先被绕过")

    def test_wav_uses_winsound_not_wmp(self):
        """wav 走 winsound 异步播放，不触发 WMP。"""
        sp.play_sound("C:/sample.wav")
        time.sleep(0.3)
        sp.winsound.PlaySound.assert_called()
        sp._play_via_wmp.assert_not_called()

    def test_mci_used_when_wmp_unavailable(self):
        """WMP 不可用（如 pywin32 缺失）时直接走 MCI，不得无声。"""
        sp._wmp_backend_available.return_value = False
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.3)
        sp._play_via_mci.assert_called()
        sp._play_via_wmp.assert_not_called()

    def test_mp3_falls_back_to_mci_when_wmp_fails(self):
        """WMP 打开失败（返回 False）必须回退 MCI，而不是无声。"""
        sp._play_via_wmp.return_value = False  # 模拟 WMP 打不开该文件
        sp.play_sound(DEFAULT_SOUND)
        time.sleep(0.3)
        sp._play_via_wmp.assert_called()       # 先尝试了 WMP
        sp._play_via_mci.assert_called()       # 回退到 MCI


if __name__ == "__main__":
    unittest.main(verbosity=2)
