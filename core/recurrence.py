"""重复规则计算：运行时求"下一次事件时间"，含月末钳制。

重复事件不落库实例，单条主事件即可覆盖无限未来。

1.3.0：`next_occurrence` 与 `occurrences_in_month` 原先各自实现了一遍
「该月取哪一天 / 月末钳制 / 每月最后一天锚定 / 每周星期几」的取值逻辑。
两处结果当前虽然一致，但改一处漏一处就会让「日历格子高亮」与「真正响铃」
的时间分叉（用户看到有标记却到点不响）。现在统一收敛到
`_first_on_or_after_in_month` 这一处取值实现，两个公开方法都由它派生。
"""
from __future__ import annotations

import calendar
import datetime

from .models import Event, REC_NONE, REC_DAILY, REC_WEEKLY, REC_MONTHLY


class Recurrence:
    """计算事件下一次发生时间与某月内所有发生日期。"""

    @staticmethod
    def _clamp_day(year: int, month: int, day: int) -> datetime.date:
        """把 day 钳制到该月有效日期（月末 29/30/31 遇小月按当月最后一天）。"""
        last = calendar.monthrange(year, month)[1]
        return datetime.date(year, month, min(day, last))

    @staticmethod
    def _next_month(year: int, month: int) -> tuple[int, int]:
        if month == 12:
            return year + 1, 1
        return year, month + 1

    @staticmethod
    def _first_on_or_after_in_month(
        e: Event, year: int, month: int, min_day: int = 1
    ) -> datetime.date | None:
        """该月内「日期 >= min_day」的第一个发生日期；没有则 None。

        唯一的取值实现（改这里即同时影响响铃与日历高亮）：
        - daily：全月每天
        - weekly：按事件起算的星期几，每 7 天
        - monthly：所选日，或锚定「当月最后一天」；小月统一钳制到月末
        - none：仅匹配事件当天
        """
        last = calendar.monthrange(year, month)[1]
        if min_day > last:
            return None
        if e.recurrence == REC_DAILY:
            return datetime.date(year, month, max(1, min_day))
        if e.recurrence == REC_WEEKLY:
            wd = e.date.weekday()
            d = 1 + (wd - datetime.date(year, month, 1).weekday()) % 7
            while d < min_day:
                d += 7
            return datetime.date(year, month, d) if d <= last else None
        if e.recurrence == REC_MONTHLY:
            day = last if e.monthly_last_day else e.date.day
            d = min(day, last)
            return datetime.date(year, month, d) if d >= min_day else None
        if e.recurrence == REC_NONE:
            if e.date.year == year and e.date.month == month and e.date.day >= min_day:
                return e.date
        return None

    @staticmethod
    def next_occurrence(e: Event, after: datetime.datetime) -> datetime.datetime | None:
        """返回 after 之后最早的一次『事件时间』；none 类型且已过期返回 None。"""
        if e.recurrence == REC_NONE:
            o = datetime.datetime.combine(e.date, e.time)
            return o if o > after else None
        y, m = after.year, after.month
        # 最多向后找 14 个月：monthly 最坏只跨 1 个月，14 是防脏 recurrence 死循环的上限
        for _ in range(14):
            last = calendar.monthrange(y, m)[1]
            min_day = after.day if (y == after.year and m == after.month) else 1
            while min_day <= last:
                d = Recurrence._first_on_or_after_in_month(e, y, m, min_day)
                if d is None:
                    break
                cand = datetime.datetime.combine(d, e.time)
                if cand > after:
                    return cand
                min_day = d.day + 1
            y, m = Recurrence._next_month(y, m)
        return None

    @staticmethod
    def occurrences_in_month(e: Event, year: int, month: int) -> list[datetime.date]:
        """返回事件在指定年/月内所有发生日期（用于日历高亮与当日列表）。"""
        if e.recurrence in (REC_NONE, REC_MONTHLY):
            d = Recurrence._first_on_or_after_in_month(e, year, month, 1)
            return [d] if d is not None else []
        last = calendar.monthrange(year, month)[1]
        result: list[datetime.date] = []
        min_day = 1
        while min_day <= last:
            d = Recurrence._first_on_or_after_in_month(e, year, month, min_day)
            if d is None:
                break
            result.append(d)
            min_day = d.day + 1
        return result
