"""剪贴板监听：复制通知后自动识别，覆盖「微信拖不出文字」的场景。

设计取舍
--------
- **主线程轮询**（`root.after`），不另开线程：Windows 剪贴板访问必须在有消息
  循环的线程。
- **Windows 上用 win32clipboard 直读，不用 Tk 的 `clipboard_get()`**：
  实测 Tk 通道在剪贴板被其他进程占用时会卡住事件循环（整套测试从 22s 拖到
  2min 就是被它拖的）。win32 打不开剪贴板就返回空、直接跳过，绝不阻塞 UI。
- **相同内容只处理一次**（sha1 去重），避免反复复制同一段或程序自身写剪贴板。
- **只认「有日期/时间」且非 low 置信度的文本**，否则「12点吃饭」也会弹窗。
- 已有识别窗口打开时不重复弹，由调用方判断。
"""
from __future__ import annotations

import hashlib
import logging
import os

from core.schedule_parser import recognize

log = logging.getLogger(__name__)
_IS_WIN = os.name == "nt"
_READ_WARNED = False


def read_clipboard(root=None) -> str:
    """读剪贴板文本。Windows 走 win32clipboard（不阻塞），其他平台退回 Tk。"""
    if _IS_WIN:
        try:
            import win32clipboard

            if not win32clipboard.IsClipboardFormatAvailable(
                win32clipboard.CF_UNICODETEXT
            ):
                return ""
            win32clipboard.OpenClipboard()
            try:
                data = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
            return data or ""
        except Exception as exc:  # noqa: BLE001  剪贴板被占用 / 无文本：直接跳过本轮
            # 2.0.12：别再完全静默——win32clipboard 导入失败/被占用时至少留一条日志
            global _READ_WARNED
            if not _READ_WARNED:
                _READ_WARNED = True
                log.warning(
                    "读取剪贴板失败，后续静默重试: %s: %s", type(exc).__name__, exc
                )
            return ""
    try:
        return root.clipboard_get() or ""
    except Exception:  # noqa: BLE001
        return ""


class ClipboardWatcher:
    def __init__(self, root, on_hit, interval_ms: int = 800,
                 recognize_fn=None, reader=None):
        self.root = root
        self.on_hit = on_hit
        self.interval_ms = max(300, int(interval_ms))
        self._recognize = recognize_fn or recognize
        self._reader = reader or read_clipboard
        self._last_digest = None
        self._running = False
        self._after_id = None

    # ---------- 生命周期 ----------
    def start(self) -> None:
        if self._running or self.root is None:
            return
        self._running = True
        # 2.0.12：启动时先把当前剪贴板记为「已见基线」但不触发：
        # ① 避免主窗口还没显示/主循环还没跑就把上次复制的内容当新通知弹出（会被父窗口
        #    withdrawn 连带隐藏，且摘要已消耗 → 之后重复复制同一段永远不触发）；
        # ② 之后复制的新内容仍会正常命中。
        try:
            text = (self._reader(self.root) or "").strip()
            if len(text) >= 6:
                self._last_digest = hashlib.sha1(
                    text.encode("utf-8", "ignore")
                ).hexdigest()
        except Exception:  # noqa: BLE001
            pass
        # 2.0.12：首轮延后到主窗口显示、事件循环就绪之后再跑
        try:
            self._after_id = self.root.after(self.interval_ms, self._tick)
        except Exception:  # noqa: BLE001
            self._running = False

    def stop(self) -> None:
        self._running = False
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:  # noqa: BLE001
                pass
            self._after_id = None

    def _tick(self) -> None:
        if not self._running:
            return
        try:
            self.poll_once()
        finally:
            if self._running:
                try:
                    self._after_id = self.root.after(self.interval_ms, self._tick)
                except Exception:  # noqa: BLE001
                    self._running = False

    # ---------- 单次检查（可直接单测，无需 Tk） ----------
    def poll_once(self) -> str | None:
        """读一次剪贴板；命中日程则回调并返回文本，否则 None。"""
        try:
            text = self._reader(self.root)
        except Exception:  # noqa: BLE001
            return None
        text = (text or "").strip()
        if len(text) < 6:
            return None

        digest = hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()
        if digest == self._last_digest:
            return None
        self._last_digest = digest

        try:
            hits = self._recognize(text)
        except Exception:  # noqa: BLE001
            log.exception("剪贴板文本识别异常（已跳过）")
            return None
        if not any(p.confidence in ("high", "medium") for p in hits):
            log.debug("剪贴板文本未触发（识别 %d 条，无中/高置信度）: len=%d",
                      len(hits), len(text))
            return None

        log.info(
            "剪贴板命中日程：识别 %d 条（置信度 %s），弹出识别预览",
            len(hits), "/".join(sorted({p.confidence for p in hits})),
        )
        try:
            self.on_hit(text)
        except Exception:  # noqa: BLE001
            log.exception("剪贴板命中后的回调异常")
        return text
