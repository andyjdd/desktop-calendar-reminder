"""测试替身：闹钟引擎依赖注入的 notifier 接口，生产由 ui 层注入具体实现。"""

from __future__ import annotations

from .models import Event


class FakeNotifier:
    """测试用替身：记录被触发的事件，不做任何 UI 动作。"""

    def __init__(self) -> None:
        self.fired: list[Event] = []

    def fire(self, event: Event) -> None:
        self.fired.append(event)
