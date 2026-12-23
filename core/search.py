"""全局搜索（纯逻辑，可 headless 测试）。

只做「关键字匹配 + 摘要截取」，不碰 UI：搜索范围是事件标题/备注/日期/时间
与便签正文。空关键字返回空列表（避免把整库刷到结果里）。
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def search_events(events: Iterable, keyword: str) -> list:
    """按标题 / 备注 / 日期 / 时间匹配事件，结果按日期时间升序。"""
    kw = _norm(keyword)
    if not kw:
        return []
    hits = []
    for e in events:
        hay = " ".join((
            _norm(e.title), _norm(e.note),
            e.date.isoformat(), e.time.strftime("%H:%M"),
        ))
        if kw in hay:
            hits.append(e)
    hits.sort(key=lambda e: (e.date, e.time))
    return hits


def search_notes(notes: Iterable, keyword: str) -> list:
    """按正文匹配便签。"""
    kw = _norm(keyword)
    if not kw:
        return []
    return [n for n in notes if kw in _norm(n.content)]


def snippet(text: str, keyword: str, width: int = 40) -> str:
    """截取包含关键字的摘要片段（前后加省略号），用于结果列表第二行。"""
    flat = " ".join(str(text or "").split())
    if not flat:
        return ""
    kw = _norm(keyword)
    idx = _norm(flat).find(kw) if kw else -1
    if idx < 0:
        return flat[:width] + ("…" if len(flat) > width else "")
    start = max(0, idx - width // 3)
    seg = flat[start:start + width]
    return ("…" if start > 0 else "") + seg + ("…" if start + width < len(flat) else "")
