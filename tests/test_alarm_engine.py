"""AlarmEngine 闹钟引擎测试（直接调用 _due_now，避免线程/UI）。"""
import os
import tempfile
import unittest
from datetime import date, time, datetime, timedelta

from core.alarm_engine import AlarmEngine
from core.models import Event
from core.notifier import FakeNotifier
from core.storage import Storage


class TestAlarmEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.s = Storage(os.path.join(self.tmp, "t.db"))
        self.s.init_db()
        self.fake = FakeNotifier()

    def _add(self, day, mon=1, rec="none", adv=0, enabled=True, hr=9):
        e = Event(title="t", date=date(2026, mon, day), time=time(hr, 0),
                  recurrence=rec, advance_minutes=adv, enabled=enabled)
        self.s.add_event(e)
        return e

    def test_single_future_in_window_fires(self):
        # 今天 9:00 事件，提前量 0，刚到发生时刻（窗口内）应触发
        self._add(15)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        now = datetime(2026, 1, 15, 9, 0, 30)
        due = eng._due_now(now)
        self.assertEqual(len(due), 1)
        eng.dismiss(due[0][0])
        self.assertEqual(eng._due_now(now), [])

    def test_single_past_does_not_fire(self):
        # 今天 9:00 事件，已明显过去（下午 / 刚过 5 分钟）都不应补弹 —— 核心诉求
        self._add(15)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        self.assertEqual(eng._due_now(datetime(2026, 1, 15, 15, 0)), [])
        self.assertEqual(eng._due_now(datetime(2026, 1, 15, 9, 5)), [])

    def test_not_yet_due(self):
        # 还没到触发窗口（提前量 0 时窗口起点=事件发生时刻）
        self._add(15)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        self.assertEqual(eng._due_now(datetime(2026, 1, 15, 8, 0)), [])

    def test_advance_window_fires(self):
        # 提前 10 分钟：窗口 [8:50, 9:01]，区间内触发、区间前不触发
        self._add(15, adv=10)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        self.assertEqual(len(eng._due_now(datetime(2026, 1, 15, 8, 55))), 1)
        self.assertEqual(eng._due_now(datetime(2026, 1, 15, 8, 40)), [])

    def test_snooze(self):
        self._add(15, adv=10)  # 窗口 [8:50, 9:01]
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 5)
        now = datetime(2026, 1, 15, 8, 55)
        due = eng._due_now(now)
        e = due[0][0]
        eng.snooze(e)
        self.assertEqual(eng._due_now(now), [])
        # 强制 snooze 已过期（测试用仿真时间，需手动对齐过期基准）
        eng._snooze[e.id] = now
        later = now + timedelta(minutes=5)  # 9:00，仍在窗口 [8:50, 9:01]
        self.assertEqual(len(eng._due_now(later)), 1)

    def test_disabled_not_due(self):
        self._add(15, enabled=False)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        self.assertEqual(eng._due_now(datetime(2026, 1, 15, 9, 0, 30)), [])

    def test_snooze_expiry_fires_notifier(self):
        # 稍后再提醒到点后，真实 _run_loop 路径(_due_now + _fire_and_persist)必须真正
        # 调用 notifier.fire。历史 bug：_due_now 的 snooze 分支提前把事件加入 _active，
        # 导致 _fire_and_persist 看到已在 _active 而 return False、静默丢失重弹。
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 5)
        now = datetime(2026, 1, 15, 9, 0, 30)
        due = eng._due_now(now)
        self.assertEqual(len(due), 1)
        self.assertTrue(eng._fire_and_persist(due[0][0], due[0][1]))
        fired_before = len(self.fake.fired)
        eng.snooze(due[0][0])
        # 对齐仿真时钟：把 snooze 到期时间设到可控的过去时刻
        eng._snooze[due[0][0].id] = datetime(2026, 1, 15, 9, 5, 0)
        later = datetime(2026, 1, 15, 9, 6, 0)
        due2 = eng._due_now(later)
        self.assertEqual(len(due2), 1)
        ok = eng._fire_and_persist(due2[0][0], due2[0][1])
        self.assertTrue(ok, "snooze 到点后 _fire_and_persist 应返回 True")
        self.assertEqual(len(self.fake.fired), fired_before + 1)

    def test_dismiss_persists_occurrence_not_now(self):
        # 提前提醒(advance>0)在事件发生前点"知道了"：dismiss 落盘的 last_run 必须是
        # 发生点 occ 而非 dismiss 的当前时刻，否则重启后 next_occurrence 又算出同一
        # 发生点导致同一次提醒重复弹窗。
        self._add(15, rec="daily", hr=9, adv=60)  # 2026-01-15 09:00，提前 60 分钟
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        now = datetime(2026, 1, 15, 8, 0, 30)
        due = eng._due_now(now)
        self.assertEqual(len(due), 1)
        self.assertTrue(eng._fire_and_persist(due[0][0], due[0][1]))
        eng.dismiss(due[0][0])
        stored = self.s.get_event(due[0][0].id)
        self.assertEqual(stored.last_run, datetime(2026, 1, 15, 9, 0))

    def test_weekly_fires_on_schedule(self):
        # 每周该星期几 9:00；当天发生时刻（窗口内）触发，次日（非该星期几）不弹，下周同日弹
        self._add(15, rec="weekly")
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 5)
        due = eng._due_now(datetime(2026, 1, 15, 9, 0, 30))
        self.assertEqual(len(due), 1)
        eng.dismiss(due[0][0])
        self.assertEqual(eng._due_now(datetime(2026, 1, 16, 9, 0, 30)), [])
        self.assertEqual(len(eng._due_now(datetime(2026, 1, 22, 9, 0, 30))), 1)

    def test_recurring_rearms_after_grace_without_dismiss(self):
        # 复现用户报的"每周/每月不响"：重复事件触发后，若弹窗未被点"知道了"
        # （用户离开 / 弹窗被遮挡，_active 被后台线程置位却迟迟不解除），宽限窗口
        # 过后应自动解除闩锁并 re-arm，下一周期仍能正常响铃，而非永远卡死。
        self._add(15, rec="weekly")  # 2026-01-15 周四 09:00
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 5)
        fire = datetime(2026, 1, 15, 9, 0, 30)
        due = eng._due_now(fire)
        self.assertEqual(len(due), 1)  # 首次触发
        # 模拟后台线程 _run_loop 在触发后置位 _active（用户未确认）
        eng._active.add(due[0][0].id)
        self.assertIn(due[0][0].id, eng._active)
        # 宽限窗口(60s)过后：_active 应被自动解除，而非永远卡住
        after_grace = fire + timedelta(seconds=120)
        eng._due_now(after_grace)  # 触发自动解除
        self.assertNotIn(due[0][0].id, eng._active)
        # 同一周期内（宽限刚过、仍在同一天）不应重复触发
        self.assertEqual(eng._due_now(after_grace), [])
        # 下一周期同日应再次触发
        self.assertEqual(len(eng._due_now(datetime(2026, 1, 22, 9, 0, 30))), 1)


    def test_recurring_restart_uses_future_occurrence(self):
        # 复现"以前设置的重复提醒重启后不响"：事件创建于多日前（基准日早已过去），
        # 模拟 App 重启（全新引擎，_last_occurrence 为空），在"今天/明天"该响的时刻
        # 轮询，引擎必须算出"未来最近一次"发生点并触发，而非被钉死在过期的基准日、
        # 永远落在过去窗口不响。
        # 每天 09:00，基准日 2026-01-01（远在过去）；现在已是 2026-01-15。
        self._add(1, mon=1, rec="daily", hr=9)  # date=2026-01-01 09:00
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 5)
        # 断言：全新引擎（未触发过、_last_occurrence 空）在 2026-01-15 09:00:30 应触发，
        # 且发生点必须是 2026-01-15 当天（未来最近一次），而非 2026-01-01（过期基准日）。
        now = datetime(2026, 1, 15, 9, 0, 30)
        due = eng._due_now(now)
        self.assertEqual(len(due), 1)
        occ = due[0][1]
        self.assertEqual(occ, datetime(2026, 1, 15, 9, 0))

    def test_last_run_persistence_prevents_duplicate(self):
        # 崩溃/强杀后重启：同一发生点（仍在宽限内）不应重复弹窗。
        self._add(1, mon=1, rec="daily", hr=9)  # daily 09:00
        eng1 = AlarmEngine(self.s, self.fake, poll_interval=1)
        now = datetime(2026, 1, 15, 9, 0, 30)
        due = eng1._due_now(now)
        self.assertEqual(len(due), 1)
        # 触发（fire 成功）后已 touch_last_run(occ) 落盘（B5：先 fire 后落库）
        self.assertTrue(eng1._fire_and_persist(due[0][0], due[0][1]))
        stored = self.s.get_event(due[0][0].id)
        self.assertIsNotNone(stored.last_run)
        self.assertEqual(stored.last_run, datetime(2026, 1, 15, 9, 0))
        # 模拟重启：全新引擎，start() 会载入 last_run 到 _last_occurrence
        eng2 = AlarmEngine(self.s, self.fake, poll_interval=1)
        for e in self.s.get_all_events():
            if e.id is not None and e.last_run is not None:
                eng2._last_occurrence[e.id] = e.last_run
        self.assertEqual(eng2._due_now(now), [])

    def test_restart_still_fires_next_day(self):
        # 核心回归：每日重复任务，第一天触发并落盘 → 模拟重启载入 last_run →
        # 第二天到点必须**仍然响**（last_run 只用于"当天去重"，不得吞掉后续发生点）。
        # 这是"重复任务重启后不响"的历史根因链（1.2.2/1.2.4/1.2.5）的最终确认。
        self._add(15, rec="daily", hr=9)  # 每日 09:00
        eng1 = AlarmEngine(self.s, self.fake, poll_interval=1)
        due1 = eng1._due_now(datetime(2026, 1, 15, 9, 0, 30))
        self.assertEqual(len(due1), 1)
        eng1._fire_and_persist(due1[0][0], due1[0][1])  # fire 成功 → last_run 落盘
        # 模拟重启：全新引擎载入 last_run
        eng2 = AlarmEngine(self.s, self.fake, poll_interval=1)
        for e in self.s.get_all_events():
            if e.id is not None and e.last_run is not None:
                eng2._last_occurrence[e.id] = e.last_run
        # 当天同一发生点不重弹（去重正确）
        self.assertEqual(eng2._due_now(datetime(2026, 1, 15, 9, 0, 30)), [])
        # 第二天 09:00 窗口内必须仍触发（不因 last_run 永久吞掉后续发生点）
        due2 = eng2._due_now(datetime(2026, 1, 16, 9, 0, 30))
        self.assertEqual(len(due2), 1)
        self.assertEqual(due2[0][1], datetime(2026, 1, 16, 9, 0))

    # ---------- 1.2.5 新增：B1/B4/B5/B6 ----------
    def test_snooze_clamps_negative_minutes(self):
        # B1：稍后再提醒负数/0 会令到期时间落在过去、下一轮立即重弹刷屏，必须夹到 1..120
        self._add(15, rec="daily")
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: -1)
        due = eng._due_now(datetime(2026, 1, 15, 9, 0, 30))
        e = due[0][0]
        before = datetime.now()
        eng.snooze(e)
        expiry = eng._snooze[e.id]
        self.assertGreaterEqual(expiry, before + timedelta(minutes=1))
        # 超大值夹到 120
        eng2 = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 99999)
        eng2.snooze(e)
        self.assertLessEqual(eng2._snooze[e.id] - datetime.now(), timedelta(minutes=121))

    def test_invalidate_clears_engine_state(self):
        # B4：编辑/删除后 invalidate 清理 _active/_snooze/_pending/_last_occurrence
        self._add(15, rec="daily")
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 5)
        due = eng._due_now(datetime(2026, 1, 15, 9, 0, 30))
        e = due[0][0]
        eng._active.add(e.id)
        eng._pending[e.id] = due[0][1]
        eng._snooze[e.id] = datetime.now() + timedelta(minutes=5)
        eng._last_occurrence[e.id] = due[0][1]
        eng.invalidate(e.id)
        self.assertNotIn(e.id, eng._active)
        self.assertNotIn(e.id, eng._snooze)
        self.assertNotIn(e.id, eng._pending)
        self.assertNotIn(e.id, eng._last_occurrence)
        # invalidate(None) 幂等不崩
        eng.invalidate(None)

    def test_fire_failure_rolls_back_and_retries(self):
        # B5：fire 抛异常时回滚 _active/_pending/_last_occurrence，且不落 last_run，
        # 下次轮询（窗口内）可重试触发
        self._add(15, rec="daily", hr=9)
        class BoomNotifier:
            def fire(self, event):
                raise RuntimeError("boom")
        eng = AlarmEngine(self.s, BoomNotifier(), poll_interval=1, remind_getter=lambda: 5)
        now = datetime(2026, 1, 15, 9, 0, 30)
        due = eng._due_now(now)
        self.assertEqual(len(due), 1)
        e, occ = due[0]
        self.assertFalse(eng._fire_and_persist(e, occ))
        self.assertNotIn(e.id, eng._active)
        self.assertNotIn(e.id, eng._pending)
        self.assertNotIn(e.id, eng._last_occurrence)
        self.assertIsNone(self.s.get_event(e.id).last_run)
        # 窗口内重试可再次触发
        self.assertEqual(len(eng._due_now(now)), 1)

    def test_start_reports_missed_before_thread(self):
        # B6：start() 在启动 worker 线程前先上报错过清单（顺序修复，防启动双报竞态）
        # 用真实"今天"稍早时刻的每日事件，使其在 collect_missed_today 的今天窗口内命中
        now = datetime.now()
        occ = now - timedelta(minutes=5)
        if occ.date() != now.date():  # 刚过午夜：回退到 00:01，仍在今天
            occ = now.replace(hour=0, minute=1, second=0, microsecond=0)
        e = Event(title="t", date=now.date(), time=occ.time(), recurrence="daily")
        self.s.add_event(e)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        reported = []
        eng.set_missed_callback(reported.append)
        eng.start()
        self.assertTrue(reported, "start 应同步上报今天的错过事件")
        eng.stop()
        self.assertFalse(eng._thread.is_alive())

    def test_collect_missed_today_flags_unfired(self):
        # 启动时发现"今天本应响却没响"的事件 → 计入错过清单
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        missed = eng.collect_missed_today(datetime(2026, 1, 15, 10, 0))
        self.assertEqual(len(missed), 1)
        self.assertEqual(missed[0][1], datetime(2026, 1, 15, 9, 0))

    def test_collect_missed_today_excludes_fired(self):
        # 已响过的（last_run 已载入）不再计入错过
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        for e in self.s.get_all_events():
            eng._last_occurrence[e.id] = datetime(2026, 1, 15, 9, 0)
        self.assertEqual(eng.collect_missed_today(datetime(2026, 1, 15, 10, 0)), [])

    # ---------- 1.2.6 新增：C2/C9 ----------
    def test_start_survives_db_read_error(self):
        # C2：start() 收集错过清单时读库抛异常（DB 损坏/权限）不得崩启动
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        calls = {"n": 0}

        def flaky_get_all_events():
            calls["n"] += 1
            if calls["n"] == 2:  # 第二次调用 = collect_missed_today 读库
                raise RuntimeError("db corrupted")
            # 显式绑定真实实现，绕过实例属性 monkeypatch，避免调用到自身导致递归
            return Storage.get_all_events(self.s)

        eng._storage.get_all_events = flaky_get_all_events
        eng.start()  # 不应抛异常
        self.assertTrue(eng._running)
        eng.stop()

    def test_huge_advance_clamped_to_one_day(self):
        # C9：提前量异常大值（999999 分钟）被夹到 1440 分钟，
        # fire_start 不会退到极远过去导致"提前太多也触发"的窗口语义漂移
        self._add(15, adv=999999)  # 2026-01-15 09:00
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        # now 比发生时刻早 2000 分钟（超出夹取后的 1440 上限）→ 不在窗口，不应触发
        self.assertEqual(eng._due_now(datetime(2026, 1, 14, 8, 40)), [])
        # 发生时刻附近（窗口内）应正常触发一次
        due = eng._due_now(datetime(2026, 1, 15, 9, 0, 30))
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0][1], datetime(2026, 1, 15, 9, 0))

    def test_missed_in_window_only_today(self):
        # 休眠跨天：窗口内只有"今天"的发生点计入「今日错过提醒」
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        missed = eng._missed_in_window(
            datetime(2026, 1, 14, 23, 0), datetime(2026, 1, 15, 10, 0)
        )
        self.assertEqual(len(missed), 1)
        self.assertEqual(missed[0][1], datetime(2026, 1, 15, 9, 0))


    # ---------- 1.2.17 新增：重复闹钟「只有当天响」根因回归 ----------
    def _restart_engine(self):
        """模拟 App 重启：全新引擎，按 start() 语义载入库中 last_run（去重下界）。"""
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        for e in self.s.get_all_events():
            if e.id is not None and e.last_run is not None:
                eng._last_occurrence[e.id] = e.last_run
        return eng

    def test_restart_fires_after_multi_day_gap_daily(self):
        # 核心根因：Day1 响过并落盘 → 软件关机/重装数日 → 后续周期必须仍响。
        # 原版 ref=last 被钉死在 Day1 之后的已过期发生点，Day5/Day10 全部静默。
        self._add(1, rec="daily", hr=17)  # 每日 17:00
        eng1 = AlarmEngine(self.s, self.fake, poll_interval=1)
        due1 = eng1._due_now(datetime(2026, 1, 1, 17, 0, 10))
        self.assertEqual(len(due1), 1)
        self.assertTrue(eng1._fire_and_persist(due1[0][0], due1[0][1]))
        self.assertEqual(self._restart_engine()._due_now(datetime(2026, 1, 1, 17, 0, 20)), [])
        for day in (2, 5, 10, 30):
            eng = self._restart_engine()
            due = eng._due_now(datetime(2026, 1, day, 17, 0, 10))
            self.assertEqual(len(due), 1, "重启后 1/%d 17:00 应响" % day)
            self.assertEqual(due[0][1], datetime(2026, 1, day, 17, 0))

    def test_restart_fires_after_multi_week_gap_weekly(self):
        # 每周重复：跨 1/2/3/4 周重启仍应响
        base = date(2026, 1, 1)
        wd = base.weekday()
        self._add(1, rec="weekly", hr=9)
        eng1 = AlarmEngine(self.s, self.fake, poll_interval=1)
        due1 = eng1._due_now(datetime(2026, 1, 1, 9, 0, 10))
        self.assertEqual(len(due1), 1)
        eng1._fire_and_persist(due1[0][0], due1[0][1])
        target_days = [d for d in range(2, 32) if date(2026, 1, d).weekday() == wd]
        self.assertTrue(len(target_days) >= 3)
        for d in target_days[:4]:
            eng = self._restart_engine()
            due = eng._due_now(datetime(2026, 1, d, 9, 0, 10))
            self.assertEqual(len(due), 1, "重启后 1/%d 应响" % d)
            self.assertEqual(due[0][1], datetime(2026, 1, d, 9, 0))

    def test_restart_fires_after_multi_month_gap_monthly(self):
        # 每月重复：跨 1/4/11 个月重启仍应响
        self._add(1, rec="monthly", hr=9)
        eng1 = AlarmEngine(self.s, self.fake, poll_interval=1)
        due1 = eng1._due_now(datetime(2026, 1, 1, 9, 0, 10))
        self.assertEqual(len(due1), 1)
        eng1._fire_and_persist(due1[0][0], due1[0][1])
        self.assertEqual(self._restart_engine()._due_now(datetime(2026, 1, 1, 9, 0, 20)), [])
        for mon in (2, 5, 12):
            eng = self._restart_engine()
            due = eng._due_now(datetime(2026, mon, 1, 9, 0, 10))
            self.assertEqual(len(due), 1, "重启后 2026-%02d-01 应响" % mon)
            self.assertEqual(due[0][1], datetime(2026, mon, 1, 9, 0))

    def test_dismiss_without_pending_does_not_write_now(self):
        # 1.2.17：_pending 丢失时 dismiss 绝不写点击时刻 now，保留已落盘的正确 occ
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        due = eng._due_now(datetime(2026, 1, 15, 9, 0, 10))
        self.assertTrue(eng._fire_and_persist(due[0][0], due[0][1]))
        occ = due[0][1]
        eng._pending.pop(due[0][0].id, None)
        eng.dismiss(due[0][0])
        self.assertEqual(self.s.get_event(due[0][0].id).last_run, occ)

    def test_auto_release_keeps_pending_for_late_dismiss(self):
        # 1.2.17：闩锁自动解除不得 pop _pending，用户延迟点「知道了」仍能落盘 occ
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        now = datetime(2026, 1, 15, 9, 0, 10)
        due = eng._due_now(now)
        self.assertTrue(eng._fire_and_persist(due[0][0], due[0][1]))
        occ = due[0][1]
        eng._due_now(now + timedelta(seconds=120))
        self.assertNotIn(due[0][0].id, eng._active)
        self.assertIn(due[0][0].id, eng._pending, "自动解除不得清掉 _pending")
        eng.dismiss(due[0][0])
        self.assertEqual(self.s.get_event(due[0][0].id).last_run, occ)

    def test_snooze_persists_original_occurrence(self):
        # 1.2.17：09:00 事件延后到 09:10 重弹，last_run 必须仍是 09:00（发生点）
        self._add(15, rec="daily", hr=9)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1, remind_getter=lambda: 10)
        due = eng._due_now(datetime(2026, 1, 15, 9, 0, 10))
        self.assertEqual(due[0][1], datetime(2026, 1, 15, 9, 0))
        self.assertTrue(eng._fire_and_persist(due[0][0], due[0][1]))
        eng.snooze(due[0][0])
        eng._snooze[due[0][0].id] = datetime(2026, 1, 15, 9, 10, 0)
        due2 = eng._due_now(datetime(2026, 1, 15, 9, 10, 10))
        self.assertEqual(len(due2), 1)
        self.assertEqual(due2[0][1], datetime(2026, 1, 15, 9, 0), "重弹 occ 必须是原发生点")
        self.assertTrue(eng._fire_and_persist(due2[0][0], due2[0][1]))
        self.assertEqual(self.s.get_event(due[0][0].id).last_run, datetime(2026, 1, 15, 9, 0))

    def test_advance_auto_release_uses_fired_at(self):
        # 1.2.17：提前 60 分钟（8:00 弹窗 / 发生点 9:00），闩锁应按「实际触发+grace」
        # 解除，而不是被未来的发生点多挂一小时。
        self._add(15, rec="daily", hr=9, adv=60)
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        fire = datetime(2026, 1, 15, 8, 0, 10)
        due = eng._due_now(fire)
        self.assertEqual(len(due), 1)
        eng._active.add(due[0][0].id)
        eng._due_now(fire + timedelta(seconds=70))
        self.assertNotIn(due[0][0].id, eng._active, "提前提醒的闩锁应按时解除")

    def test_start_ignores_future_last_run(self):
        # 1.2.17：系统时间回拨/手工改库产生的未来脏 last_run 不得载入为去重下界
        from unittest import mock
        eid = self.s.add_event(
            Event(title="future", date=date(2026, 1, 1), time=time(9, 0),
                  recurrence="daily", last_run=datetime(2099, 1, 1, 9, 0))
        )
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        with mock.patch.object(eng, "collect_missed_today", return_value=[]):
            eng.start()
        eng.stop()
        self.assertNotIn(eid, eng._last_occurrence)
        self.assertEqual(len(eng._due_now(datetime(2026, 1, 15, 9, 0, 10))), 1)


    def test_poll_interval_is_clamped_on_construct(self):
        # 1.2.18：脏设置超大值不得令 grace 暴涨 / _run_loop 近乎卡死
        self.assertEqual(AlarmEngine(self.s, self.fake, poll_interval=999999).poll_interval, 300)
        self.assertEqual(AlarmEngine(self.s, self.fake, poll_interval=-5).poll_interval, 1)

    def test_set_poll_interval_applies_immediately(self):
        eng = AlarmEngine(self.s, self.fake, poll_interval=30)
        eng.set_poll_interval(5)
        self.assertEqual(eng.poll_interval, 5)
        eng.set_poll_interval(999999)
        self.assertEqual(eng.poll_interval, 300)

    def test_invalidate_closes_residual_popup(self):
        # 1.2.18：删除/编辑事件时关闭该事件残留的提醒弹窗
        eid = self.s.add_event(Event(title="t", date=date(2026, 1, 15),
                                     time=time(9, 0), recurrence="daily"))
        eng = AlarmEngine(self.s, self.fake, poll_interval=1)
        closed = []
        eng.set_notification_closer(closed.append)
        eng.invalidate(eid)
        self.assertEqual(closed, [eid])

    def test_missed_dedup_filter_does_not_break_selfheal(self):
        # 1.2.18 关键回归：错过清单去重只发生在 _run_loop 消费层，
        # 绝不能把 _due_now 的锚点/自愈逻辑改回 1.2.17 之前的静默失效。
        self._add(1, rec="daily", hr=17)
        eng1 = AlarmEngine(self.s, self.fake, poll_interval=1)
        due1 = eng1._due_now(datetime(2026, 1, 1, 17, 0, 10))
        eng1._fire_and_persist(due1[0][0], due1[0][1])
        eng2 = self._restart_engine()
        eng2._notified_missed.add((due1[0][0].id, "2026-01-01 17:00:00"))
        due = eng2._due_now(datetime(2026, 1, 10, 17, 0, 10))
        self.assertEqual(len(due), 1, "错过清单去重不得影响 _due_now 的跨多天自愈")
        self.assertEqual(due[0][1], datetime(2026, 1, 10, 17, 0))

if __name__ == "__main__":
    unittest.main()
