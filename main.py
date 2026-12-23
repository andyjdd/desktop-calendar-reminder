"""程序入口：装配 Storage / 闹钟引擎 / 通知弹窗 / 托盘 / 主窗口。

用法：
    python main.py

线程模型（1.2.5 起）：所有非主线程回调（闹钟引擎线程 / pystray 托盘线程 / 单实例
唤醒线程）一律经线程安全队列投递，主线程每 100ms 轮询消费，杜绝非主线程直接碰 Tk
（Tcl_AsyncDelete 崩溃类隐患）。
"""
from __future__ import annotations

import ctypes
import faulthandler
import logging
import logging.handlers
import os
import queue
import sys
import threading
import traceback

import tkinter as tk

from config import (
    APP_NAME,
    VERSION,
    DATA_DIR,
    DB_PATH,
    KEY_POLL_INTERVAL,
    KEY_REMIND_LATER,
    KEY_CUSTOM_SOUND,
    KEY_SOUND_ENABLED,
    KEY_MINIMIZE_TO_TRAY,
    KEY_DEBUG_LOG,
    KEY_THEME,
    LOG_PATH,
)
from core.alarm_engine import AlarmEngine
from core.storage import Storage
from tray.tray_icon import TrayIcon
from ui.main_window import MainWindow
from ui.notification_popup import NotificationPopup
from ui.settings_dialog import refresh_autostart_to_current
from ui.theme import apply_theme, resolve_theme_mode


# ---- 单实例互斥（Windows 命名 Mutex/Event）----
_MUTEX_NAME = "DesktopCalendar_SingleInstanceMutex"
_EVENT_NAME = "DesktopCalendar_ShowEvent"
_EVENT_MODIFY_STATE = 0x0002
# 第一实例持有的互斥句柄：进程存活期间不得关闭，否则命名对象被销毁、互斥失效
_MUTEX_HANDLE = None

# 2.0.11：单实例互斥必须用 use_last_error=True 的 WinDLL 才能读 ctypes.get_last_error()。
# 旧代码 ctypes.windll + GetLastError() 恒为 0（windll 不保存 last error），
# 导致 ERROR_ALREADY_EXISTS(183) 永远判不出 → 互斥失效、可双开
# （2026-12-21 实测两个 2.0.8 实例同时存活）。另外默认 restype=c_int 会把
# 64 位 HANDLE 截断，必须显式 c_void_p。
_KERNEL32 = None


def _get_kernel32():
    global _KERNEL32
    if _KERNEL32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = ctypes.c_void_p
        k.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        k.OpenEventW.restype = ctypes.c_void_p
        k.OpenEventW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
        k.CreateEventW.restype = ctypes.c_void_p
        k.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_wchar_p)
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        k.CloseHandle.restype = ctypes.c_int
        k.SetEvent.argtypes = (ctypes.c_void_p,)
        k.SetEvent.restype = ctypes.c_int
        k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        k.WaitForSingleObject.restype = ctypes.c_uint32
        _KERNEL32 = k
    return _KERNEL32


def _create_mutex(name: str):
    """创建命名互斥量，返回 (handle|None, 是否已存在)。抽出来便于单测 mock。"""
    k32 = _get_kernel32()
    h = k32.CreateMutexW(None, False, name)
    already = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    return h, already


def _close_handle(h) -> None:
    try:
        _get_kernel32().CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass


def _acquire_single_instance() -> bool:
    """尝试获取单实例互斥锁。返回 True=本实例可继续；False=已有实例（调用方应退出）。

    第一实例必须一直持有句柄（不能 close），否则命名互斥对象随最后一个句柄关闭
    而被销毁，两个进程先后启动时都会通过检测（双开竞态失效）。
    """
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        h, already = _create_mutex(_MUTEX_NAME)
        if already:
            if h:
                _close_handle(h)
            return False
        if not h:  # 创建失败（权限等）不阻塞启动
            return True
        _MUTEX_HANDLE = h  # 持有到进程退出，互斥持续生效
        return True
    except Exception:  # noqa: BLE001
        return True  # 拿不到锁不阻塞启动


def _signal_existing_instance() -> None:
    """第二实例：向第一实例的命名事件发信号，请求把主窗口唤到前台。"""
    if os.name != "nt":
        return
    try:
        k32 = _get_kernel32()
        ev = k32.OpenEventW(_EVENT_MODIFY_STATE, False, _EVENT_NAME)
        if ev:
            k32.SetEvent(ev)
            k32.CloseHandle(ev)
    except Exception:  # noqa: BLE001
        pass


def _watch_show_signal(on_show) -> None:
    """第一实例：后台线程等待『显示』信号（第二实例触发），收到后经 UI 队列唤醒主窗口。"""
    if os.name != "nt":
        return
    try:
        k32 = _get_kernel32()
        ev = k32.CreateEventW(None, False, False, _EVENT_NAME)
        if not ev:
            return

        def _waiter():
            while True:
                if k32.WaitForSingleObject(ev, 1000) == 0:
                    try:
                        on_show()
                    except Exception:  # noqa: BLE001
                        pass

        threading.Thread(target=_waiter, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass


def setup_logging(debug: bool = False):
    """初始化日志。debug=True 时放宽到 DEBUG——1.2.17 补的静默失效诊断全是
    log.debug(...)，INFO 级别下真机出问题 app.log 里查不到任何原因（1.3.0）。"""
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    # RotatingFileHandler：日志轮转（1MB × 3），防止 app.log 无限膨胀（C5）
    handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG if debug else logging.INFO)
    root_logger.addHandler(handler)


def _enable_fault_dump():
    """卡死诊断：启动 20 秒后把全部线程堆栈 dump 到 fault.log 一次。

    用户偶发"打开就空白/关不上"——日志里无异常、无"应用启动完成"，说明主线程
    卡死在启动阶段（死循环/阻塞），不是崩溃。faulthandler 能在卡死 20 秒后把
    主线程正在执行的代码行抓下来，配合分段日志精确定位。
    """
    try:
        from datetime import datetime as _dt
        f = open(os.path.join(DATA_DIR, "fault.log"), "a", encoding="utf-8")
        f.write("\n===== fault dump %s =====\n" % _dt.now())
        f.flush()
        faulthandler.dump_traceback_later(20, file=f)
    except Exception:  # noqa: BLE001
        pass


def install_exception_hooks(root, logger=None):
    """2.1.0：未捕获异常统一落盘（P0）。

    windowed exe（console=False）里 stderr 不存在：此前按钮回调抛异常时用户
    只看到"点了没反应"，app.log 里一个字都没有（1.3.1 NameError 就是这样漏的）。
    这里接管 Tk 回调异常、sys.excepthook、threading.excepthook，只写日志、不弹窗，
    不干扰正常操作。返回 Tk 钩子便于测试。
    """
    log = logger or logging.getLogger("unhandled")

    def _tk_hook(exc_type, exc, tb):
        try:
            log.error(
                "Tk 回调异常：%s",
                "".join(traceback.format_exception(exc_type, exc, tb)),
            )
        except Exception:  # noqa: BLE001
            pass

    try:
        root.report_callback_exception = _tk_hook
    except Exception:  # noqa: BLE001
        log.exception("安装 Tk 异常钩子失败")

    def _sys_hook(exc_type, exc, tb):
        try:
            if exc_type is SystemExit:
                return
            log.error(
                "未捕获异常：%s",
                "".join(traceback.format_exception(exc_type, exc, tb)),
            )
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = _sys_hook

    def _thread_hook(args):
        try:
            if getattr(args, "exc_type", None) is SystemExit:
                return
            name = getattr(getattr(args, "thread", None), "name", "?")
            log.error(
                "线程 %s 未捕获异常：%s",
                name,
                "".join(
                    traceback.format_exception(
                        args.exc_type, args.exc_value, args.exc_traceback
                    )
                ),
            )
        except Exception:  # noqa: BLE001
            pass

    try:
        threading.excepthook = _thread_hook
    except Exception:  # noqa: BLE001
        log.exception("安装线程异常钩子失败")
    return _tk_hook


def _window_titles() -> list[str]:
    """枚举当前桌面顶层窗口标题（仅在单实例被拦截时用于识别旧版本窗口）。"""
    if os.name != "nt":
        return []
    titles: list[str] = []
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = (
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int
        )
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.EnumWindows.argtypes = (enum_proc, ctypes.c_void_p)
        user32.EnumWindows.restype = ctypes.c_int

        def _cb(hwnd, _lparam):
            try:
                n = user32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if buf.value:
                        titles.append(buf.value)
            except Exception:  # noqa: BLE001
                pass
            return 1

        user32.EnumWindows(enum_proc(_cb), 0)
    except Exception:  # noqa: BLE001
        return []
    return titles


def find_running_other_version(titles, current=VERSION, app_name=APP_NAME):
    """2.1.0：从窗口标题列表里找「不同版本」主窗口，返回版本号或 None。"""
    prefix = f"{app_name} v"
    for title in titles or []:
        if not isinstance(title, str) or not title.startswith(prefix):
            continue
        ver = title[len(prefix):].strip()
        if ver and ver != current:
            return ver
    return None


def _warn_other_version_running(other_version: str) -> None:
    """单实例被拦截时，若旧版正在跑，明确告诉用户为什么新版没打开。"""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MessageBoxW.argtypes = (
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint
        )
        user32.MessageBoxW.restype = ctypes.c_int
        text = (
            f"检测到正在运行的是另一个版本 v{other_version}，而这次打开的是 v{VERSION}。\n\n"
            "已尝试把运行中的窗口唤到前台。\n"
            "请先从托盘图标退出正在运行的版本，再重新打开本程序。"
        )
        user32.MessageBoxW(
            None, text, f"{APP_NAME} 版本提示",
            0x00000000 | 0x00000040 | 0x00040000,  # OK | ICONINFORMATION | TOPMOST
        )
    except Exception:  # noqa: BLE001
        pass


def _enable_dpi_awareness():
    """Windows 高 DPI 屏：声明进程 DPI 感知，消除 maximize/minimize 时 DWM 位图拉伸造成的卡顿与闪屏。

    默认情况下 tkinter 程序是 DPI-unaware，Windows 会用 DWM 对整个窗口做位图拉伸来适配
    系统缩放（如 125%/150%）。窗口尺寸剧烈变化（最大化/最小化/还原）时，逐帧重拉伸整图
    会产生明显的卡顿与“闪一下”。声明为 system-DPI-aware 后 Tk 按原生分辨率绘制，拉伸消失。
    必须在 tk.Tk() 实例化之前调用才生效。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except Exception:  # noqa: BLE001
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def main():
    _enable_dpi_awareness()

    # 单实例互斥：已有实例运行则唤醒它并退出（必须早于 tk.Tk()，避免创建第二个 Tk）
    if not _acquire_single_instance():
        _signal_existing_instance()
        # 升级场景：旧版实例还在跑时双击新版 exe。此时旧版被唤醒、本进程退出，
        # 但开机自启项仍指向旧 exe——提前把 Run 键刷新为本 exe 路径，下次开机即用新版（C3）。
        try:
            refresh_autostart_to_current()
        except Exception:  # noqa: BLE001
            pass
        # 2.1.0：若检测到运行中的是不同版本，弹明确提示（此前静默退出易误判"新版没生效"）
        try:
            other = find_running_other_version(_window_titles())
            if other:
                _warn_other_version_running(other)
        except Exception:  # noqa: BLE001
            pass
        return

    os.makedirs(DATA_DIR, exist_ok=True)
    setup_logging()
    _enable_fault_dump()
    log = logging.getLogger("main")

    log.info("启动：初始化存储")
    storage = Storage(DB_PATH)
    storage.init_db()
    # 1.3.0：设置里开了「详细日志」则放宽到 DEBUG（必须在 storage 就绪后读设置）
    try:
        if storage.get_setting(KEY_DEBUG_LOG, "0") == "1":
            logging.getLogger().setLevel(logging.DEBUG)
            log.info("详细日志已开启（DEBUG）")
    except Exception:  # noqa: BLE001
        pass

    log.info("启动：创建主窗口")
    # 2.0.2：优先创建带拖放能力的根窗口；tkdnd 加载失败时退回普通 Tk
    from ui.drop_support import create_root

    root, dnd_ok = create_root()
    log.info("拖放支持：%s", "已启用" if dnd_ok else "不可用（tkdnd 未加载）")
    root.title(f"{APP_NAME} v{VERSION}")
    # 2.1.0：把 Tk 回调 / 主线程 / 子线程未捕获异常统一写入 app.log
    install_exception_hooks(root)
    # 1.3.0：主题在启动时按设置（auto 跟随 Windows 应用主题）解析并应用
    try:
        apply_theme(root, resolve_theme_mode(storage.get_setting(KEY_THEME, "auto")))
    except Exception:  # noqa: BLE001
        apply_theme(root, "light")

    # ---- 线程安全 UI 队列：所有非主线程回调经此投递，主线程轮询消费 ----
    ui_q: "queue.Queue[tuple]" = queue.Queue()

    def _post_ui(fn, *args):
        """跨线程安全投递：把 (fn, args) 丢进队列，由主线程 _poll_ui_queue 执行。"""
        try:
            ui_q.put((fn, args))
        except Exception:  # noqa: BLE001
            pass

    def _poll_ui_queue():
        # 每轮最多消费 50 条：海量"错过提醒"一次性灌入时避免主线程长时间卡顿，
        # 剩余条目留到下一轮（100ms 后）继续（C4）。
        try:
            for _ in range(50):
                fn, args = ui_q.get_nowait()
                try:
                    fn(*args)
                except Exception:  # noqa: BLE001
                    log.exception("UI 队列回调异常")
        except queue.Empty:
            pass
        root.after(100, _poll_ui_queue)

    root.after(100, _poll_ui_queue)

    def sound_path_getter() -> str:
        return storage.get_setting(KEY_CUSTOM_SOUND, "")

    def sound_enabled_getter() -> bool:
        return storage.get_setting(KEY_SOUND_ENABLED, "1") == "1"

    def remind_getter() -> int:
        try:
            v = int(storage.get_setting(KEY_REMIND_LATER, "5"))
        except ValueError:
            v = 5
        return max(1, min(v, 120))  # 夹取：负值/0 会让 snooze 立即重弹

    notifier = NotificationPopup(root, None, sound_path_getter, remind_getter,
                                 sound_enabled_getter=sound_enabled_getter,
                                 call_after=_post_ui)

    try:
        poll = int(storage.get_setting(KEY_POLL_INTERVAL, "30"))
    except ValueError:
        poll = 30

    engine = AlarmEngine(storage, notifier, poll_interval=poll, remind_getter=remind_getter)
    notifier.engine = engine
    # 1.2.18：删除/编辑事件时，同步关闭该事件仍开着的提醒弹窗
    engine.set_notification_closer(lambda eid: _post_ui(notifier.close_for, eid))

    win = MainWindow(root, storage, engine, tray=None)

    # 真正的退出流程（必须在 tkinter 主线程执行，避免非主线程碰 Tk）
    def _do_exit():
        win.save_window_geometry()
        engine.stop()
        storage.close()
        try:
            root.destroy()
        except Exception:  # noqa: BLE001
            pass

    # 托盘「退出」在 pystray 线程触发 → 经 UI 队列切回主线程
    def on_exit():
        _post_ui(_do_exit)

    def on_show():
        _post_ui(win.show)

    def on_new_note():
        _post_ui(win._on_new_note)

    tray = TrayIcon(on_show=on_show, on_exit=on_exit, on_new_note=on_new_note)
    win.tray = tray

    # snooze 回调接到主窗口刷新：点击"N分钟后提醒"后立即刷新右侧列表标注
    notifier.on_snooze = win.refresh

    # 错过提醒回调：引擎在启动/休眠恢复时发现"今天错过"的事件，经队列切回主线程展示
    engine.set_missed_callback(lambda items: _post_ui(win.show_missed_today, items))

    # 第二实例唤醒：收到『显示』信号时把主窗口唤到前台
    _watch_show_signal(lambda: _post_ui(win.show))

    log.info("启动：启动闹钟引擎")
    engine.start()
    log.info("启动：启动托盘")
    tray.run()

    # 已开启开机自启时，自动把注册表 Run 键刷新为本次运行的 exe 路径，
    # 避免升级后任务管理器里的自启项仍指向旧版 exe（详见 refresh_autostart_to_current）
    refresh_autostart_to_current()

    # 启动后按设置恢复可见便签（关闭软件后保留，下次启动自动弹出）
    log.info("启动：恢复可见便签")
    win._restore_notes()
    log.info("启动：便签恢复完成")

    # 关闭窗口：根据设置最小化到托盘或退出
    def _on_close_window():
        win.save_window_geometry()
        if storage.get_setting(KEY_MINIMIZE_TO_TRAY, "1") == "1":
            root.withdraw()
        else:
            _do_exit()

    root.protocol("WM_DELETE_WINDOW", _on_close_window)
    log.info("应用启动完成")
    root.mainloop()


if __name__ == "__main__":
    main()
