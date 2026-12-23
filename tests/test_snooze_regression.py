"""回归测试：snooze / 重复 snooze / dismiss 行为。

仅直接调用 AlarmEngine 的方法，不依赖后台线程与 tkinter UI。

覆盖核心需求：
- 用例1  单次 snooze 将事件放入『稍后再提醒』队列，到期时间约为 now + 5 分钟。
- 用例2  snooze 到点后 _due_now 再次触发（重弹）。
- 用例3  重复 snooze 必须再次生效（再次入队、再次重弹）。
- 用例4  dismiss 必须清除 snooze 队列中的该事件，使其不再因 snooze 重弹。
"""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from core.alarm_engine import AlarmEngine
from core.models import Event


class _FakeDatetime:
    """可控的 datetime 替身，用于固定 core.alarm_engine.datetime.now()。

    snooze / dismiss 内部用 datetime.now() 计算时间，monkeypatch 后由本类返回固定值，
    保证到期时间可断言、结果可复现，避免依赖真实时钟。
    """

    _now = None

    @classmethod
    def now(cls):
        return cls._now


class _MemoryStorage:
    """最小内存 Storage 桩：仅实现引擎所需的两个方法。"""

    def __init__(self, events):
        self._events = events

    def get_all_events(self):
        return self._events

    def touch_last_run(self, event_id, when=None):
        return None


class _NotifierStub:
    """任意含 fire 方法的通知桩（满足 NotifierProtocol）。"""

    def fire(self, event):
        return None


class TestSnoozeRegression(unittest.TestCase):
    def _make_event(self, eid=1, hr=10):
        return Event(
            id=eid,
            title="回归测试事件",
            date=datetime(2026, 1, 15).date(),
            time=datetime(2026, 1, 15, hr, 0).time(),
            advance_minutes=0,
            enabled=True,
        )

    def _make_engine(self, events):
        return AlarmEngine(
            _MemoryStorage(events),
            _NotifierStub(),
            poll_interval=1,
            remind_getter=lambda: 5,
        )

    # 用例1：单次 snooze 入队，到期约为 now + 5 分钟
    def test_single_snooze_enqueues(self):
        e = self._make_event()
        eng = self._make_engine([e])
        snooze_start = datetime(2026, 1, 15, 9, 0, 0)
        expected_expiry = snooze_start + timedelta(minutes=5)
        with mock.patch("core.alarm_engine.datetime", _FakeDatetime):
            _FakeDatetime._now = snooze_start
            eng.snooze(e)
        snoozed = eng.get_snoozed()
        self.assertIn(e.id, snoozed)
        diff = abs((snoozed[e.id] - expected_expiry).total_seconds())
        self.assertLessEqual(diff, 2, msg=f"到期时间偏差 {diff}s，期望约 {expected_expiry}")

    # 用例2：snooze 到点后 _due_now 再次触发（重弹）
    def test_snooze_fires_on_expiry(self):
        e = self._make_event()
        eng = self._make_engine([e])
        snooze_start = datetime(2026, 1, 15, 9, 0, 0)
        with mock.patch("core.alarm_engine.datetime", _FakeDatetime):
            _FakeDatetime._now = snooze_start
            eng.snooze(e)
        expiry = snooze_start + timedelta(minutes=5)
        later = expiry + timedelta(minutes=1)
        due = eng._due_now(later)
        due_ids = [ev.id for ev, occ in due]
        self.assertIn(e.id, due_ids, msg=f"snooze 到点后未重触发，due={due_ids}")

    # 用例3（关键）：重复 snooze 再次生效 —— 再次入队、再次重弹
    def test_repeated_snooze_works_again(self):
        e = self._make_event()
        eng = self._make_engine([e])
        snooze_start = datetime(2026, 1, 15, 9, 0, 0)
        with mock.patch("core.alarm_engine.datetime", _FakeDatetime):
            _FakeDatetime._now = snooze_start
            eng.snooze(e)  # 第一次 snooze
        expiry1 = snooze_start + timedelta(minutes=5)
        later1 = expiry1 + timedelta(minutes=1)
        due = eng._due_now(later1)
        self.assertIn(e.id, [ev.id for ev, occ in due], msg="第一次 snooze 到点未重弹")

        # 第一次重弹后再点 snooze（重复 snooze）
        with mock.patch("core.alarm_engine.datetime", _FakeDatetime):
            _FakeDatetime._now = later1
            eng.snooze(e)
        snoozed = eng.get_snoozed()
        self.assertIn(e.id, snoozed, msg="第二次 snooze 后未重新入队")
        expiry2 = later1 + timedelta(minutes=5)
        later2 = expiry2 + timedelta(minutes=1)
        due2 = eng._due_now(later2)
        self.assertIn(
            e.id,
            [ev.id for ev, occ in due2],
            msg="第二次 snooze 到点后未再次重弹",
        )

    # 用例4：dismiss 清除 snooze —— 不再重新提醒
    def test_dismiss_clears_snooze(self):
        e = self._make_event()
        eng = self._make_engine([e])
        snooze_start = datetime(2026, 1, 15, 9, 0, 0)
        with mock.patch("core.alarm_engine.datetime", _FakeDatetime):
            _FakeDatetime._now = snooze_start
            eng.snooze(e)
        eng.dismiss(e)
        self.assertNotIn(
            e.id,
            eng.get_snoozed(),
            msg="dismiss 后 snooze 队列仍包含该事件",
        )
        expiry = snooze_start + timedelta(minutes=5)
        later = expiry + timedelta(minutes=1)
        due = eng._due_now(later)
        self.assertNotIn(
            e.id,
            [ev.id for ev, occ in due],
            msg="dismiss 后 _due_now 仍因 snooze 返回该事件",
        )


if __name__ == "__main__":
    unittest.main()
