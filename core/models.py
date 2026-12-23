"""事件数据模型（dataclass）与重复类型常量。

UI 与逻辑层共用同一个 Event，避免 DTO 互转。
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field

# 重复类型
REC_NONE = "none"
REC_DAILY = "daily"
REC_WEEKLY = "weekly"
REC_MONTHLY = "monthly"

RECURRENCE_LABELS = {
    REC_NONE: "",
    REC_DAILY: "[每日]",
    REC_WEEKLY: "[每周]",
    REC_MONTHLY: "[每月]",
}


@dataclass
class Event:
    """单个日程事件（重复事件只存一条主事件，运行时不落库实例）。"""

    id: int | None = None
    title: str = ""
    date: datetime.date = field(default_factory=datetime.date.today)
    time: datetime.time = field(default_factory=lambda: datetime.time(9, 0))
    note: str = ""
    recurrence: str = REC_NONE          # none | daily | weekly | monthly
    advance_minutes: int = 0            # 提前提醒分钟（0/5/10/15/30/60）
    enabled: bool = True
    last_run: datetime.datetime | None = None  # 上次触发时间（持久化，供重启去重与错过检测）
    monthly_last_day: bool = False      # 每月重复时是否锚定"当月最后一天"（而非固定 date.day）
    label_color: str = ""               # 1.3.0 标签色（hex，空串=无标签），仅视觉分组

    def event_datetime(self) -> datetime.datetime:
        """事件本身的 datetime（本地时区，无 tzinfo）。"""
        return datetime.datetime.combine(self.date, self.time)


@dataclass
class Note:
    """桌面便签（纯文本）：屏幕悬浮小窗，关软件后保留、下次启动按设置恢复。

    hidden=True 表示被用户关闭（隐藏保留，数据不丢），靠管理面板「重新显示」找回。
    """

    id: int | None = None
    content: str = ""                 # 正文纯文本
    x: int = 200                      # 窗口左上角屏幕坐标
    y: int = 200
    w: int = 440                      # 窗口宽（1.1.12 起翻倍，便签整体大一倍）
    h: int = 360                      # 窗口高
    color: str = "#FFF4B8"            # 便签底色（hex）
    pinned: bool = False              # 是否总在最前
    hidden: bool = False              # 关闭=隐藏保留（True 表示已隐藏，不在桌面显示）
    created_at: datetime.datetime | None = None
    updated_at: datetime.datetime | None = None
