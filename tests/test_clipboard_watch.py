"""剪贴板监听回归（2.0.3）：纯逻辑测试，不依赖真实 Tk / 真实剪贴板。

原因：Tk 的 clipboard_get 在剪贴板被占用时会卡住事件循环，把它写进测试会让
整套用例从 20 秒级拖到分钟级，且环境稍有异常就红。这里注入 reader，完全解耦。
"""
import unittest

from ui.clipboard_watch import ClipboardWatcher

NOTICE = "定于2026年12月15日下午2:30在三楼会议室召开安全生产例会，请准时参加。"
NOTICE2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"


class FakeReader:
    def __init__(self, value=""):
        self.value = value
        self.calls = 0

    def __call__(self, root=None):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class FakeRoot:
    """记录 after/after_cancel 调用的假 root（不启动 Tk）。"""

    def __init__(self):
        self.after_calls = []
        self.cancelled = []
        self._n = 0

    def after(self, ms, fn):
        self._n += 1
        self.after_calls.append((ms, fn))
        return f"aid{self._n}"

    def after_cancel(self, aid):
        self.cancelled.append(aid)


def make(text, hits):
    reader = FakeReader(text)
    return ClipboardWatcher(None, hits.append, reader=reader), reader


class ClipboardWatcherTest(unittest.TestCase):
    def setUp(self):
        self.hits = []

    def test_detects_notice(self):
        watcher, _ = make(NOTICE, self.hits)
        self.assertEqual(watcher.poll_once(), NOTICE)
        self.assertEqual(self.hits, [NOTICE])

    def test_same_content_only_once(self):
        watcher, reader = make(NOTICE, self.hits)
        watcher.poll_once()
        reader.value = NOTICE          # 内容未变
        self.assertIsNone(watcher.poll_once())
        self.assertEqual(len(self.hits), 1)

    def test_changed_content_reports_again(self):
        watcher, reader = make(NOTICE, self.hits)
        watcher.poll_once()
        reader.value = NOTICE2
        self.assertIsNotNone(watcher.poll_once())
        self.assertEqual(len(self.hits), 2)

    def test_plain_text_ignored(self):
        watcher, _ = make("今天天气不错，大家辛苦了。", self.hits)
        self.assertIsNone(watcher.poll_once())
        self.assertEqual(self.hits, [])

    def test_low_confidence_ignored(self):
        # 只有时间没有日期 -> 不打扰
        watcher, _ = make("晚上7点项目调度视频会", self.hits)
        self.assertIsNone(watcher.poll_once())
        self.assertEqual(self.hits, [])

    def test_short_text_ignored(self):
        watcher, reader = make("好", self.hits)
        self.assertIsNone(watcher.poll_once())
        self.assertEqual(reader.calls, 1)

    def test_reader_exception_is_swallowed(self):
        watcher, _ = make(RuntimeError("剪贴板被占用"), self.hits)
        self.assertIsNone(watcher.poll_once())
        self.assertEqual(self.hits, [])

    def test_callback_exception_is_swallowed(self):
        def boom(_text):
            raise RuntimeError("UI 异常")

        watcher = ClipboardWatcher(None, boom, reader=FakeReader(NOTICE))
        self.assertEqual(watcher.poll_once(), NOTICE)  # 不抛到主循环

    def test_start_without_root_is_noop(self):
        watcher = ClipboardWatcher(None, self.hits.append, reader=FakeReader(NOTICE))
        watcher.start()   # root 为 None 时不得崩
        watcher.stop()
        self.assertEqual(self.hits, [])

    def test_start_seeds_clipboard_and_defers_first_poll(self):
        # 2.0.12：启动时先记基线不触发、首轮延后（避免启动瞬间消耗摘要）
        root = FakeRoot()
        reader = FakeReader(NOTICE)
        watcher = ClipboardWatcher(root, self.hits.append, reader=reader)
        watcher.start()
        self.assertEqual(self.hits, [])
        self.assertEqual(len(root.after_calls), 1)
        self.assertEqual(root.after_calls[0][0], watcher.interval_ms)
        # 同一内容在启动后轮询也不再命中
        self.assertIsNone(watcher.poll_once())
        # 复制新内容仍正常命中
        reader.value = NOTICE2
        self.assertEqual(watcher.poll_once(), NOTICE2)
        self.assertEqual(self.hits, [NOTICE2])
        watcher.stop()
        self.assertEqual(root.cancelled, ["aid1"])

    def test_hit_is_logged_at_info(self):
        # 2.0.12：命中写入 app.log，避免再次「静默没反应」无法定位
        watcher, _ = make(NOTICE, self.hits)
        with self.assertLogs("ui.clipboard_watch", level="INFO") as cm:
            watcher.poll_once()
        self.assertTrue(any("剪贴板命中" in line for line in cm.output), cm.output)


if __name__ == "__main__":
    unittest.main()
