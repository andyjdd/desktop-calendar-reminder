"""系统托盘：pystray 封装，常驻、双击恢复、右键退出。"""
from __future__ import annotations

import logging
import threading

from config import APP_NAME, VERSION

log = logging.getLogger(__name__)

try:
    import pystray
    from PIL import Image, ImageDraw
    _HAVE_PYSTRAY = True
except Exception:  # noqa: BLE001
    _HAVE_PYSTRAY = False


def _make_image():
    """用 PIL 现画一个简单的日历图标（避免依赖外部 ico 文件）。"""
    img = Image.new("RGB", (64, 64), (30, 120, 200))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 56, 56), fill=(255, 255, 255))
    d.line((32, 20, 32, 42), fill=(30, 120, 200), width=4)
    d.line((32, 20, 46, 28), fill=(30, 120, 200), width=4)
    return img


class TrayIcon:
    def __init__(self, on_show, on_exit, on_new_note=None):
        self.on_show = on_show
        self.on_exit = on_exit
        self.on_new_note = on_new_note
        self._icon = None
        self._thread: threading.Thread | None = None

    def run(self):
        if not _HAVE_PYSTRAY:
            log.warning("pystray/PIL 不可用，跳过系统托盘（程序仍正常运行）")
            return
        items = [
            pystray.MenuItem("打开", self._show, default=True),
            pystray.MenuItem("新建便签", self._new_note),
            pystray.MenuItem("退出", self._exit),
        ]
        menu = pystray.Menu(*items)
        tooltip = f"{APP_NAME} v{VERSION}"
        self._icon = pystray.Icon("desktop_calendar", _make_image(), tooltip, menu)
        # 三重兜底确保双击恢复窗口：
        # 1) 菜单首项的 default=True —— 带菜单图标双击走默认项
        # 2) on_double_click 显式绑定
        # 3) on_activate 跨平台兜底（部分平台双击=activate）
        self._icon.on_double_click = self._show
        self._icon.on_activate = self._show
        self._thread = threading.Thread(target=self._icon.run, daemon=True)
        self._thread.start()

    def _show(self, icon=None, item=None):
        if self.on_show:
            self.on_show()

    def _new_note(self, icon=None, item=None):
        if self.on_new_note:
            self.on_new_note()

    def _exit(self, icon=None, item=None):
        try:
            if self._icon:
                self._icon.stop()
        except Exception:  # noqa: BLE001
            pass
        if self.on_exit:
            self.on_exit()
