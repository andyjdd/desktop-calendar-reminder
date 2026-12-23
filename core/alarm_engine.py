"""闹钟引擎：独立后台线程轮询到期事件，经注入的 notifier 触发通知。

- 仅依赖 Storage 与 notifier，不接触 tkinter/pystray（core 层解耦）。
- 重复事件运行时计算，不落库实例。
- 与 UI 交互由 Notifier 在 UI 层用 root.after 切回主线程。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Callable

from .models import Event
from .storage import Storage
from .recurrence import Recurrence

log = logging.getLogger(__name__)


class AlarmEngine:
    def __init__(
        self,
        storage: Storage,
        notifier,  # notifier 接口：需实现 fire(event)
        poll_interval: int = 30,
        remind_getter: Callable[[], int] = lambda: 5,
    ) -> None:
        self._storage = storage
        self._notifier = notifier
        # 1.2.18：夹取到 1..300。脏设置（导入备份/手工改库）的超大值会令
        # grace=max(poll*2,60) 涨到数十天、_run_loop 的 sleep 循环近乎卡死。
        try:
            self.poll_interval = max(1, min(int(poll_interval), 300))
        except (TypeError, ValueError):
            self.poll_interval = 30
        self._remind_getter = remind_getter
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        # 已处理的"最近一次发生时间"，防止重复触发同一发生
        self._last_occurrence: dict[int, datetime] = {}
        # 已弹出但尚未 dismiss/snooze 的事件，避免重复弹窗
        self._active: set[int] = set()
        # 稍后再提醒队列：event_id -> 到期时间
        self._snooze: dict[int, datetime] = {}
        # 临时记录本次触发对应的发生时间
        self._pending: dict[int, datetime] = {}
        # 1.2.17：「稍后再提醒」期间记住原发生点，重弹时不得把通知时刻当成发生点
        self._snooze_occ: dict[int, datetime] = {}
        # 1.2.17：本次提醒的「实际触发时刻」，与发生点解耦，供 _active 闩锁自动解除使用
        self._fired_at: dict[int, datetime] = {}
        # 已通知过的「错过提醒」键集合，避免重复弹同一发生点
        self._notified_missed: set[tuple[int, str]] = set()
        # 错过提醒回调（由 UI 层注入，内部自行切回主线程）
        self._missed_callback = None
        # 上一轮轮询时刻，用于检测系统休眠/睡眠后的大时间跳变
        self._last_tick: datetime | None = None
        # 1.2.18：删除/编辑事件时关闭该事件残留的提醒弹窗（UI 层注入）
        self._closer = None

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self._running:
            return
        # 载入已持久化的"上次触发时间"，使重启（尤其崩溃/强杀后宽限内）不会
        # 把同一发生点当成"从未响过"而重复弹窗（1.2.4 修复）。
        try:
            now = datetime.now()
            for e in self._storage.get_all_events():
                if e.id is None or e.last_run is None:
                    continue
                # 1.2.17：忽略「未来」的脏 last_run（系统时间回拨、手工改库、
                # 导入旧备份都可能产生）。若载入为去重下界，_due_now 的
                # max(last,anchor) 会一直被这个未来值钉住，重复事件同样静默失效。
                if e.last_run > now:
                    log.warning("忽略未来 last_run：id=%s last_run=%s", e.id, e.last_run)
                    continue
                self._last_occurrence[e.id] = e.last_run
        except Exception:  # noqa: BLE001
            log.exception("载入 last_run 失败")
        # 先收集并上报"今天本应响却因程序未运行而错过"的事件，再启动 worker 线程：
        # 避免与线程的 _due_now 并发处理同一发生点导致"正常弹窗 + 错过清单"双报（B6）。
        # 读库异常（DB 损坏/权限）绝不能崩启动（C2）——错过清单只是补充提示，失败忽略。
        try:
            self._report_missed(self.collect_missed_today())
        except Exception:  # noqa: BLE001
            log.exception("启动时收集错过提醒失败")
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=self.poll_interval + 5)

    # ---------- 轮询 ----------
    def _run_loop(self) -> None:
        while self._running:
            try:
                now = datetime.now()
                # 大时间跳变检测：系统休眠/睡眠恢复后，上一轮到这里间隔远超轮询，
                # 期间错过的"今天"发生点转入错过清单（而非补弹刷屏）。
                if self._last_tick is not None:
                    gap = (now - self._last_tick).total_seconds()
                    if gap > self.poll_interval * 3:
                        self._report_missed(self._missed_in_window(self._last_tick, now))
                    elif gap < -max(self.poll_interval * 3, 180):
                        # 1.3.0：系统时间回拨（含手工改表/时区变更）——只有正向跳变
                        # 才进错过清单，负向跳变此前完全没处理，未来值会钉死 ref。
                        self._reset_future_state(now)
                self._last_tick = now
                for event, occ in self._due_now(now):
                    # 1.2.18：启动/休眠恢复已把该发生点列入「错过清单」上报，
                    # 本轮不再重复弹窗。过滤只发生在消费 due 的这一层，
                    # 完全不触碰 _due_now 的锚点/窗口/自愈逻辑。
                    key = (event.id, occ.isoformat(sep=" "))
                    if key in self._notified_missed:
                        log.debug("已列入错过清单，跳过弹窗: id=%s occ=%s", event.id, occ)
                        continue
                    self._fire_and_persist(event, occ)
            except Exception:  # noqa: BLE001
                log.exception("闹钟轮询异常")
            # 拆分为 1s 粒度 sleep，便于快速停止
            for _ in range(max(1, self.poll_interval)):
                if not self._running:
                    break
                time.sleep(1)

    def _due_now(self, now: datetime) -> list[tuple[Event, datetime]]:
        due: list[tuple[Event, datetime]] = []
        events = [
            e for e in self._storage.get_all_events() if e.enabled and e.id is not None
        ]
        # 宽限：事件刚过不久仍可触发一次（覆盖轮询间隔与"稍后再提醒"后再弹），
        # 但明显过去的事件（now 远超事件发生时刻）绝不补提醒。
        grace = timedelta(seconds=max(self.poll_interval * 2, 60))
        for e in events:
            eid = e.id
            with self._lock:
                # 自动解除"已激活但未确认"的闩锁：若上次触发的发生时刻已越过宽限窗口，
                # 说明该次提醒早已结束（用户未点"知道了"/弹窗被遮挡/离开电脑），
                # 自动放行下一次发生——否则重复事件将永远卡在 _active 不再响铃
                # （用户报"每周/每月重复闹钟不响"的根因）。
                if eid in self._active:
                    # 1.2.17：优先用「实际触发时刻」判定宽限，而非发生点——提前提醒
                    # (advance>0) 时发生点在未来，用发生点会把闩锁多挂一个提前量。
                    # 兼容：老路径/测试未记录 _fired_at 时回退到发生点。
                    fired = self._fired_at.get(eid)
                    if fired is None:
                        fired = self._last_occurrence.get(eid)
                    if fired is not None and now > fired + grace:
                        self._active.discard(eid)
                        # 1.2.17：绝不能 pop _pending——用户可能在闩锁自动解除后才
                        # 点「知道了」，此时 dismiss 仍需拿到原发生点 occ 落盘；
                        # pop 掉会让 dismiss 只能回退写点击时刻，污染 last_run。
                        self._fired_at.pop(eid, None)
                # 稍后再提醒：到期则强制再次触发（不走常规触发窗口判定，
                # 否则一次性/重复事件原发生时间已过期，永远落在窗口外不再响铃）
                if eid in self._snooze:
                    if now >= self._snooze[eid]:
                        self._snooze.pop(eid)
                        # 1.2.17：snooze 只延后「通知」，绝不改变「发生点」。
                        # 历史 bug：把 _snooze[eid]（now+minutes 的通知时刻）当成 occ
                        # 写入 _pending/_last_occurrence 并落盘 last_run，令发生点语义
                        # 被污染（09:00 的事件重弹后 last_run 变成 09:10）。
                        occ = self._snooze_occ.pop(eid, None)
                        if occ is None:
                            occ = self._last_occurrence.get(eid)
                        if occ is None:
                            occ = now  # 极端兜底：无任何记录时用本次轮询时刻
                            log.debug("snooze 无原发生点记录，回退 now: id=%s", eid)
                        self._pending[eid] = occ
                        self._last_occurrence[eid] = occ
                        self._fired_at[eid] = now
                        # 注意：此处**不**再 self._active.add(eid)。_active 由
                        # _fire_and_persist 在 fire 成功后置位；若这里提前置位，
                        # _run_loop 随后调用 _fire_and_persist 会因 eid 已在
                        # _active 而直接 return False、不调用 notifier.fire，
                        # 导致"稍后再提醒"到点后永远不真正弹窗（用户报"不响"）。
                        due.append((e, occ))
                    continue  # snooze 期间（含刚到期这次）不重复走常规判定
                if eid in self._active:
                    continue
                last = self._last_occurrence.get(eid)
                # ref 锚定到"现在 - 宽限"而非事件基准日：基准日往往在过去（重复事件
                # 创建于多日前），若用基准日-1天作参考，next_occurrence 会永远算出
                # 同一个已过期的过去发生点、触发窗口落在过去，导致重复事件重启后永不
                # 响铃。以 now - grace 为参考：①刚过事件时间、仍在宽限内的这次仍被
                # 纳入（不漏响）；②远过去的基准日被跳过，next_occurrence 返回未来
                # 最近一次，正常推进；一次性过期事件返回 None（不补弹），符合预期。
                # 1.2.17 根因：last_run 只作「去重下界」，绝不能单独当计算锚点。
                # 它是多日前的发生点时，next_occurrence 永远返回紧随其后的已过期
                # 发生点，触发窗口恒在过去 → 重启/长期未运行后重复闹钟永久静默失效。
                anchor = now - grace - timedelta(seconds=1)
                ref = max(last, anchor) if last is not None else anchor
            occ = Recurrence.next_occurrence(e, ref)
            if occ is None:
                log.debug("跳过 %s(id=%s)：next_occurrence=None ref=%s", e.title, eid, ref)
                continue
            # 触发窗口：[事件发生时刻 - 提前量, 事件发生时刻 + 宽限]
            # 事件时刻本身已明显过去（now > occ + grace）则不再提醒。
            # 一次性事件若已过期：occ 即过去时刻，自然落在窗口之外，不会补弹。
            # 提前量夹 0..1440 分钟：库中可能存异常大值（导入/手工改），
            # 否则 fire_start 退到极远过去导致窗口判定语义漂移（C9）。
            adv = max(0, min(e.advance_minutes, 1440))
            fire_start = occ - timedelta(minutes=adv)
            fire_end = occ + grace
            if fire_start <= now <= fire_end:
                # 记录本次发生时间（供自动解除闩锁使用），并标记已激活避免重复弹窗
                with self._lock:
                    self._last_occurrence[eid] = occ
                    self._pending[eid] = occ
                    self._fired_at[eid] = now  # 1.2.17：实际触发时刻，闩锁判定用
                # 注意：不再在此持久化 last_run。落盘移到 _run_loop 中 notifier.fire()
                # 成功返回之后（B5），fire 失败时回滚 _active/_last_occurrence 以便重试，
                # 避免"先标记已响、通知却失败"导致提醒静默丢失。
                due.append((e, occ))
            else:
                log.debug(
                    "跳过 %s(id=%s)：occ=%s 窗口=[%s,%s] now=%s ref=%s last=%s",
                    e.title, eid, occ, fire_start, fire_end, now, ref, last,
                )
        return due

    def _fire_and_persist(self, event: Event, occ: datetime) -> bool:
        """触发一次通知，并在成功后持久化 last_run（B5）。

        返回 True=已触发并落库；False=fire 抛异常已回滚（下次轮询重试）。
        顺序必须"先 fire 成功后 touch_last_run"：若先落库再 fire 失败，
        事件会被标记"已响"而静默丢失（既不再弹窗、也不进错过清单）。
        注意：`_due_now` 已把 `_last_occurrence[eid]` 置为 occ，故失败回滚时
        无法恢复"触发前"的旧值，直接移除该键（视为本次从未触发）让下次重试。
        """
        with self._lock:
            if event.id in self._active:
                return False
            self._active.add(event.id)
            self._pending[event.id] = occ
        try:
            self._notifier.fire(event)
        except Exception:  # noqa: BLE001
            log.exception("通知触发失败: %s", event.title)
            # 回滚本次触发标记：解除闩锁、移除 last_occurrence，下次轮询重试
            with self._lock:
                self._active.discard(event.id)
                self._pending.pop(event.id, None)
                self._last_occurrence.pop(event.id, None)
                self._fired_at.pop(event.id, None)
            return False
        try:
            self._storage.touch_last_run(event.id, occ)
        except Exception:  # noqa: BLE001
            log.exception("写入 last_run 失败")
        return True

    # ---------- 用户操作 ----------
    def invalidate(self, event_id: int | None) -> None:
        """事件被编辑/删除后调用：清理该事件的引擎内存态。

        否则编辑后的旧 `_snooze` 到点仍会触发旧事件、`_active` 闩锁不清导致
        下次到点被跳过、内存 `_last_occurrence` 与库中 `last_run=NULL` 不一致。
        """
        if event_id is None:
            return
        with self._lock:
            self._active.discard(event_id)
            self._snooze.pop(event_id, None)
            self._pending.pop(event_id, None)
            self._last_occurrence.pop(event_id, None)
            self._snooze_occ.pop(event_id, None)
            self._fired_at.pop(event_id, None)
        # 1.2.18：删除/编辑后不该留一个点不掉的提醒弹窗
        if self._closer is not None:
            try:
                self._closer(event_id)
            except Exception:  # noqa: BLE001
                log.exception("关闭残留提醒弹窗失败: id=%s", event_id)

    def dismiss(self, event: Event) -> None:
        if event.id is None:
            return
        with self._lock:
            self._active.discard(event.id)
            self._snooze.pop(event.id, None)  # 清除"稍后再提醒"队列，避免 dismiss 后仍到点重弹
            self._snooze_occ.pop(event.id, None)
            self._fired_at.pop(event.id, None)
            occ = self._pending.pop(event.id, None)
            if occ is not None:
                self._last_occurrence[event.id] = occ
        # 持久化"上次发生时刻"必须用发生点 occ 而非 dismiss 的当前时刻：
        # 提前提醒(advance>0)会在事件发生前被"知道了"，若存 now 则早于 occ，
        # 重启后 next_occurrence 又会算出同一发生点，导致同一次提醒重复弹窗；
        # 且 _fire_and_persist 已落盘正确 occ，这里用 now 会把正确值覆盖坏。
        # 1.2.17：_pending 缺失时**不写盘**（闩锁已自动解除、用户延迟点击
        # 「知道了」等场景）。若回退写点击时刻 now，会把与任何发生点都无关的
        # 时刻写进 last_run，污染发生点语义；_fire_and_persist 在 fire 成功时
        # 已落盘正确 occ，这里保留即可。
        if occ is None:
            return
        try:
            self._storage.touch_last_run(event.id, occ)
        except Exception:  # noqa: BLE001
            log.exception("写入 last_run 失败")

    def _reset_future_state(self, now: datetime) -> None:
        """系统时间回拨后清掉所有「未来」的内存触发态。

        回拨后 _last_occurrence / _snooze 里可能残留大于当前时间的值；它们作为
        去重下界会让 _due_now 的 ref 钉在未来，next_occurrence 永远算不出当前
        窗口 → 重复提醒静默失效（与 1.2.17 根因同类，只是入口不同）。
        """
        with self._lock:
            removed = 0
            for d in (self._last_occurrence, self._fired_at,
                      self._snooze, self._snooze_occ, self._pending):
                for k in [k for k, v in d.items() if isinstance(v, datetime) and v > now]:
                    d.pop(k, None)
                    removed += 1
            self._active.clear()
            # 键为 (id, 发生点字符串) 无法比时间：整体清空，回拨后允许重新上报一次
            self._notified_missed.clear()
        log.warning("检测到系统时间回拨，已清理 %s 项未来触发状态", removed)

    def remind_missed(self, items) -> int:
        """把「今日错过」清单立即补响一次（错过面板上的按钮）。

        复用 snooze 队列：到期时间设为当前时刻并记住原发生点，_run_loop 下一轮
        即按正常路径 fire + 落 last_run。必须先从 _notified_missed 移除该键，
        否则 1.2.18 在消费层的去重会跳过这次弹窗。
        """
        now = datetime.now()
        n = 0
        with self._lock:
            for pair in items or []:
                try:
                    e, occ = pair
                except (TypeError, ValueError):
                    continue
                if e is None or e.id is None or occ is None:
                    continue
                self._notified_missed.discard((e.id, occ.isoformat(sep=" ")))
                self._snooze_occ[e.id] = occ
                self._snooze[e.id] = now
                n += 1
        return n

    def snooze(self, event: Event) -> None:
        if event.id is None:
            return
        with self._lock:
            self._active.discard(event.id)
            minutes = self._remind_getter()
            try:
                minutes = int(minutes)
            except (TypeError, ValueError):
                minutes = 5
            # 夹取 1..120：负值/0 会导致 snooze 到期时间落在过去，下一轮轮询立即重弹
            # （设置里可填负数，此前未校验）→ 死循环式刷屏。这里兜底保证永远有效。
            minutes = max(1, min(minutes, 120))
            # 1.2.17：记住原发生点，重弹时仍以 occ 落盘，不把通知时刻当发生点
            occ = self._pending.get(event.id)
            if occ is None:
                occ = self._last_occurrence.get(event.id)
            if occ is not None:
                self._snooze_occ[event.id] = occ
            self._snooze[event.id] = datetime.now() + timedelta(minutes=minutes)

    def next_due_map(self) -> dict[int, datetime]:
        """供 UI 展示每个事件的下一发生时间。"""
        result: dict[int, datetime] = {}
        now = datetime.now()
        for e in self._storage.get_all_events():
            if e.id is None or not e.enabled:
                continue
            occ = Recurrence.next_occurrence(e, now)
            if occ is not None:
                result[e.id] = occ
        return result

    def get_snoozed(self) -> dict[int, datetime]:
        """返回当前『稍后再提醒』队列：event_id -> 到期时间（供 UI 提示）。"""
        with self._lock:
            return dict(self._snooze)

    # ---------- 错过提醒 ----------
    def set_missed_callback(self, cb) -> None:
        """注入错过提醒回调：UI 层收到 [(Event, datetime)] 后自行切回主线程展示。"""
        self._missed_callback = cb

    def set_notification_closer(self, cb) -> None:
        """注入「按 event_id 关闭提醒弹窗」回调（UI 层实现，内部自行切主线程）。"""
        self._closer = cb

    def set_poll_interval(self, value: int) -> None:
        """设置里改轮询间隔后立即生效（_run_loop 每轮重读本字段，无需重启）。"""
        try:
            self.poll_interval = max(1, min(int(value), 300))
        except (TypeError, ValueError):
            pass

    def _report_missed(self, items) -> None:
        if not items:
            return
        for e, occ in items:
            self._notified_missed.add((e.id, occ.isoformat(sep=" ")))
        if self._missed_callback is not None:
            try:
                self._missed_callback(items)
            except Exception:  # noqa: BLE001
                log.exception("错过提醒回调失败")

    def collect_missed_today(self, now: datetime | None = None) -> list:
        """返回今天内、本应响却因程序未运行/休眠而错过的 [(Event, datetime)]。

        已通过 last_run 判定为已响过的不计入；已通知过的去重。
        """
        if now is None:
            now = datetime.now()
        start = datetime(now.year, now.month, now.day, 0, 0, 0)
        return self._missed_in_window(start, now)

    def _missed_in_window(self, win_start: datetime, now: datetime) -> list:
        """窗口 (win_start, now] 内、且发生在「今天」的错过事件。

        仅取今天（occ.date() == now.date()），避免跨天休眠时把"昨日"也归入
        「今日错过提醒」；已响(last_run)与已通知过的则跳过。
        """
        result: list = []
        today = now.date()
        with self._lock:
            last_map = dict(self._last_occurrence)
        for e in self._storage.get_all_events():
            if not e.enabled or e.id is None:
                continue
            for occ_date in Recurrence.occurrences_in_month(e, today.year, today.month):
                occ = datetime.combine(occ_date, e.time)
                if occ <= win_start or occ > now:
                    continue
                if occ.date() != today:
                    continue
                last = last_map.get(e.id)
                if last is not None and occ <= last:
                    continue  # 已响过
                key = (e.id, occ.isoformat(sep=" "))
                if key in self._notified_missed:
                    continue
                result.append((e, occ))
        return result
