"""1.3.0 引擎韧性：系统时间回拨清理 + 错过清单补响。"""
import os
import tempfile
import unittest
from datetime import date, datetime, time, timedelta

from core.alarm_engine import AlarmEngine
from core.models import Event
from core.storage import Storage


class FakeNotifier:
    def __init__(self):
        self.fired = []

    def fire(self, event, occ=None):
        self.fired.append(event.id)
        return True


class EngineResilienceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.st = Storage(os.path.join(self.tmp, "t.db"))
        self.st.init_db()
        self.notifier = FakeNotifier()
        self.eng = AlarmEngine(
            self.st, self.notifier, poll_interval=30, remind_getter=lambda: 5
        )

    def tearDown(self):
        self.st.close()

    def test_negative_jump_clears_future_state(self):
        eid = self.st.add_event(
            Event(title="t", date=date(2026, 3, 1), time=time(9, 0), recurrence="daily")
        )
        now = datetime(2026, 3, 10, 9, 0)
        future = now + timedelta(days=3)
        self.eng._last_occurrence[eid] = future
        self.eng._snooze[eid] = future
        self.eng._pending[eid] = future
        self.eng._snooze_occ[eid] = future
        self.eng._fired_at[eid] = future
        self.eng._active.add(eid)
        self.eng._notified_missed.add((eid, future.isoformat(sep=" ")))

        self.eng._reset_future_state(now)

        self.assertNotIn(eid, self.eng._last_occurrence)
        self.assertNotIn(eid, self.eng._snooze)
        self.assertNotIn(eid, self.eng._pending)
        self.assertNotIn(eid, self.eng._snooze_occ)
        self.assertNotIn(eid, self.eng._fired_at)
        self.assertNotIn(eid, self.eng._active)
        self.assertEqual(self.eng._notified_missed, set())
        # 清理后当天发生点仍能在窗口内触发（否则回拨后永久静默）
        due = self.eng._due_now(datetime(2026, 3, 10, 9, 0, 10))
        self.assertTrue(any(x[0].id == eid for x in due))

    def test_reset_keeps_past_state(self):
        now = datetime(2026, 3, 10, 9, 0)
        past = now - timedelta(hours=1)
        self.eng._last_occurrence[1] = past
        self.eng._reset_future_state(now)
        self.assertIn(1, self.eng._last_occurrence)

    def test_remind_missed_clears_dedup_and_queues(self):
        e = Event(
            id=7, title="错过", date=date(2026, 3, 10), time=time(8, 0), recurrence="daily"
        )
        occ = datetime(2026, 3, 10, 8, 0)
        key = (e.id, occ.isoformat(sep=" "))
        self.eng._notified_missed.add(key)

        n = self.eng.remind_missed([(e, occ)])

        self.assertEqual(n, 1)
        self.assertNotIn(key, self.eng._notified_missed)
        self.assertIn(e.id, self.eng._snooze)
        self.assertEqual(self.eng._snooze_occ[e.id], occ)

    def test_remind_missed_ignores_bad_items(self):
        self.assertEqual(self.eng.remind_missed([None, "x", (None, None)]), 0)
        self.assertEqual(self.eng.remind_missed(None), 0)

    def test_snooze_occ_not_used_as_occurrence(self):
        # 回归：1.2.17 语义不得被 1.3.0 改动破坏（snooze 只延后通知）
        eid = self.st.add_event(Event(title="s", date=date(2026, 3, 10), time=time(9, 0)))
        occ = datetime(2026, 3, 10, 9, 0)
        self.eng._pending[eid] = occ
        self.eng._last_occurrence[eid] = occ
        self.eng.snooze(Event(id=eid, title="s", date=date(2026, 3, 10), time=time(9, 0)))
        self.assertEqual(self.eng._snooze_occ[eid], occ)


if __name__ == "__main__":
    unittest.main()
