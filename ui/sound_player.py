"""跨格式提示音播放工具。

播放后端优先级
--------------
1. WAV：标准库 winsound（异步播放，可被 stop_sound 中断）。
2. 其他格式（mp3/m4a/wma/ogg…）：Windows Media Player COM 组件
   （WMPlayer.OCX，走 Media Foundation 解码路径）。
3. WMP 不可用或打开失败：回退 winmm.dll 的 mciSendString（MCI）。
4. 上述均不可用：回退 winsound.Beep 蜂鸣。

为什么 MP3 不再默认走 MCI（重要，勿改回去）
------------------------------------------
MCI 的 `mpegvideo` 设备由 mciqtz32.dll（DirectShow）实现，其 MP3 解码器
对**部分** MP3 文件无法实时解码。QA 实测（同一台机器、同一音频输出设备）：

    文件                 码率      MCI 实时比   WMP 实时比
    default_sound.mp3    96kbps    1.00 正常    1.00 正常
    Psy-Gentleman.mp3    320kbps   0.97 正常    1.00 正常
    谭维维-披光.mp3       320kbps   0.73 卡顿    1.00 正常
    天河的彩桥.mp3        320kbps   0.73 卡顿    —
    集美们.mp3           128kbps   0.80 卡顿    —

「实时比」= 音频推进时长 / 墙钟时长；<1 表示解码跟不上播放，
听感就是持续断续卡顿。硬判据实测：用 MCI 播放 5000ms 音频耗费 6699ms 墙钟，
把文件复制到本地 SSD 后完全一致（6690ms），故与磁盘 I/O 无关；
同一文件改用 WMP 后端则为 1.0000（5.00s 播 5.00s），完全流畅。
注意卡顿与码率无关（同为 320kbps 有正常也有卡顿），取决于文件编码特征，
即**无法通过限制用户选什么文件来规避**，只能换解码后端。

线程模型（关键，勿改回「每次播放起一个新线程」）
------------------------------------------------
MCI 设备与 COM 对象**都具有线程亲和性**：
- MCI：由 A 线程 `open` 的设备，从 B 线程发 `stop/close` 会返回
  263 (MCIERR_INVALID_DEVICE_NAME) 并静默失败。
- COM：WMPlayer.OCX 是 STA 组件，须在完成 CoInitialize 的同一线程上使用。

早期实现在临时后台线程里 open 设备、却从 tkinter 主线程调用 stop_sound()，
导致停止命令根本没生效，声音会一直播完整首。

因此这里是：**单个长期存活的音频工作线程独占所有音频资源**
（MCI 设备 + WMP COM 实例）。play_sound() / stop_sound() 只是把命令投进队列
后立即返回（亚毫秒级），所有 open/play/stop/close 都由该 worker 线程发出，
两种后端的线程亲和性天然满足。命令串行化后也顺带根除了「连点两下」的
open 竞态——无需额外的代次计数。
"""
from __future__ import annotations

import ctypes
import gc
import itertools
import os
import queue
import threading
import time

try:
    import winsound
except ImportError:  # 非 Windows 环境
    winsound = None

try:
    _winmm = ctypes.windll.winmm
    _winmm.mciSendStringW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
        ctypes.c_void_p,
    ]
    _winmm.mciSendStringW.restype = ctypes.c_uint
except Exception:  # noqa: BLE001
    _winmm = None

# WMP COM 后端依赖 pywin32；缺失时自动回退 MCI，不影响功能
try:
    import pythoncom
    import win32com.client

    _COM_IMPORT_OK = True
except Exception:  # noqa: BLE001
    pythoncom = None
    win32com = None
    _COM_IMPORT_OK = False

_WMP_PROGID = "WMPlayer.OCX"
# 等待 WMP 进入播放态的上限；超时按乐观处理（可能只是起播慢）
_WMP_START_TIMEOUT = 1.2
# 起播后多久才允许用 playState 判定「已播完」，避开 Transitioning 过渡态
_WMP_STATE_GRACE = 1.5
# WMP playState 中代表「仍在出声」的取值：3=Playing 6=Buffering 9=Transitioning
_WMP_BUSY_STATES = frozenset({3, 6, 9})

# 测试钩子：置 True 时强制走 MCI 回退路径，绕过 WMP 首选后端。
# 用途——MCI 设备线程亲和性（rc=263 静默失败）根因必须由回归测试持续钉死，
# 不能因为 WMP 成了首选后端就让它失去覆盖。默认 False（生产行为：WMP 优先）。
_WMP_FORCE_MCI = False

# 每次播放分配唯一别名，避免上一段播放的 close 误关当前设备
_alias_counter = itertools.count(1)

# 记录当前正在播放的 alias（MCI 与 WMP 共用同一集合，语义＝活跃音轨数），
# 供外部诊断/测试断言「不得出现多路同时出声」。
# 用锁保护，因为 worker 线程与 UI 主线程会并发读写。
_lock = threading.Lock()
_active_aliases: set[str] = set()

# 命令队列：("play", path) / ("stop", None)
_cmd_q: "queue.Queue[tuple[str, str | None]]" = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()

# 保留最近若干条失败的系统调用（mci rc != 0 / COM 异常），避免错误被静默吞掉。
# 早期 bug 正是因为从不检查 rc，才让「stop 静默失败」一直藏着。
_MAX_ERR = 32
_mci_errors: list[tuple[str, int]] = []
_err_lock = threading.Lock()


def get_mci_errors() -> list[tuple[str, int]]:
    """返回最近失败的系统调用列表 [(命令, 返回码), ...]，用于排障。

    返回码约定：mci 命令为其真实 rc；COM/WMP 异常统一记 -1。
    """
    with _err_lock:
        return list(_mci_errors)


def _record_error(cmd: str, rc: int) -> None:
    with _err_lock:
        _mci_errors.append((cmd, rc))
        if len(_mci_errors) > _MAX_ERR:
            del _mci_errors[: len(_mci_errors) - _MAX_ERR]


# ---------------------------------------------------------------- MCI 后端
def _mci(cmd: str) -> tuple[int, str]:
    """发送一条 mci 命令，返回 (返回码, 输出缓冲区内容)。

    :param cmd: mci 命令字符串。
    :return: rc 为 0 表示成功；非 0 会被记入 _mci_errors。
    """
    if _winmm is None:
        return -1, ""
    buf = ctypes.create_unicode_buffer(512)
    try:
        rc = _winmm.mciSendStringW(cmd, buf, 512, 0)
    except Exception:  # noqa: BLE001
        _record_error(cmd, -1)
        return -1, ""
    value = ""
    try:
        value = buf.value or ""
    except Exception:  # noqa: BLE001
        value = ""
    if rc != 0:
        _record_error(cmd, int(rc))
    return int(rc), value


def _play_via_mci(state: dict, path: str) -> bool:
    """用 MCI 播放（回退后端）。必须在 worker 线程内调用。

    :return: True 表示已开始播放。
    """
    if _winmm is None:
        return False
    alias = f"dc_snd_{next(_alias_counter)}"
    # 打开文件（带 type 先试，失败再不带 type）
    rc, _ = _mci(f'open "{path}" type mpegvideo alias {alias}')
    if rc != 0:
        rc, _ = _mci(f'open "{path}" alias {alias}')
    if rc != 0:
        return False
    _mci(f"set {alias} time format milliseconds")
    _mci(f"play {alias}")
    # 查询时长（毫秒），用于播放自然结束后回收设备
    _, value = _mci(f"status {alias} length")
    try:
        length = int((value or "0").strip() or "0")
    except ValueError:
        length = 3000
    state["alias"] = alias
    state["until"] = time.monotonic() + max(length, 1000) / 1000.0 + 0.8
    with _lock:
        _active_aliases.add(alias)
    return True


def _close_mci(state: dict) -> None:
    """关闭 worker 当前持有的 mci 设备（必须在 worker 线程内调用）。"""
    alias = state.get("alias")
    if not alias:
        return
    # stop/close 与 open 同线程发出，MCI 才会真正执行（否则 rc=263 静默失败）
    _mci(f"stop {alias}")
    _mci(f"close {alias}")
    with _lock:
        _active_aliases.discard(alias)
    state["alias"] = None
    state["until"] = 0.0


# ---------------------------------------------------------------- WMP 后端
def _wmp_backend_available() -> bool:
    """WMP COM 后端是否可用。

    独立成函数，便于测试强制回退到 MCI 路径（MCI 仍是正式回退后端，
    其线程亲和性根因必须持续被回归测试覆盖）。
    """
    if _WMP_FORCE_MCI:
        return False
    return _COM_IMPORT_OK


def _create_wmp():
    """创建并初始化 WMP COM 实例（独立成函数便于测试注入假实现）。"""
    wmp = win32com.client.Dispatch(_WMP_PROGID)
    wmp.settings.volume = 100
    try:
        wmp.settings.setMode("loop", False)
    except Exception as exc:  # noqa: BLE001
        # 非致命：个别 WMP 版本不支持 setMode，不影响单次播放
        _record_error(f"wmp setMode: {exc!r}", -1)
    return wmp


def _pump_com() -> None:
    """泵送 COM 消息（STA 组件必需，否则 WMP 事件/状态无法推进）。"""
    if pythoncom is None:
        return
    try:
        pythoncom.PumpWaitingMessages()
    except Exception as exc:  # noqa: BLE001
        _record_error(f"wmp pump: {exc!r}", -1)


def _wmp_state(wmp) -> int:
    """读取 playState，失败返回 1（Stopped）。"""
    try:
        return int(wmp.playState)
    except Exception as exc:  # noqa: BLE001
        _record_error(f"wmp playState: {exc!r}", -1)
        return 1


def _wmp_error_count(wmp) -> int:
    try:
        return int(wmp.error.errorCount)
    except Exception:  # noqa: BLE001
        # 该属性在部分环境下不可用，视为「无错误信息」，不记错误噪音
        return 0


def _play_via_wmp(state: dict, path: str) -> bool:
    """用 WMP COM 播放（首选后端）。必须在 worker 线程内调用。

    :return: True 表示已开始播放；False 表示应回退到 MCI。
    """
    wmp = state.get("wmp")
    if wmp is None:
        try:
            wmp = _create_wmp()
        except Exception as exc:  # noqa: BLE001
            _record_error(f"wmp create: {exc!r}", -1)
            return False
        state["wmp"] = wmp

    err_before = _wmp_error_count(wmp)
    try:
        wmp.URL = path
        wmp.controls.play()
    except Exception as exc:  # noqa: BLE001
        _record_error(f"wmp play: {exc!r}", -1)
        return False

    # 短等待确认进入播放态：能尽早发现「打不开」并回退 MCI。
    # 队列里一旦有新命令（连点/停止）就提前放行，避免拖慢响应。
    deadline = time.monotonic() + _WMP_START_TIMEOUT
    started = False
    while time.monotonic() < deadline:
        _pump_com()
        ps = _wmp_state(wmp)
        if ps == 3:  # Playing
            started = True
            break
        if _wmp_error_count(wmp) > err_before:
            _record_error(f"wmp open failed: {os.path.basename(path)}", -1)
            try:
                wmp.controls.stop()
            except Exception as exc:  # noqa: BLE001
                _record_error(f"wmp stop after error: {exc!r}", -1)
            return False
        if not _cmd_q.empty():
            break
        time.sleep(0.01)

    # 超时未见 Playing：可能只是起播慢，乐观按成功处理（此时不再回退，
    # 否则会出现 WMP 与 MCI 两路同时出声）。
    alias = f"dc_wmp_{next(_alias_counter)}"
    duration = 0.0
    try:
        duration = float(wmp.currentMedia.duration or 0.0)
    except Exception:  # noqa: BLE001
        duration = 0.0
    now = time.monotonic()
    state["wmp_active"] = alias
    state["wmp_grace"] = now + _WMP_STATE_GRACE
    state["wmp_until"] = now + (duration if duration > 0 else 3.0) + 0.8
    state["wmp_started"] = started
    with _lock:
        _active_aliases.add(alias)
    return True


def _close_wmp(state: dict) -> None:
    """停止 WMP 播放（必须在 worker 线程内调用）。实例保留复用。"""
    alias = state.get("wmp_active")
    if not alias:
        return
    wmp = state.get("wmp")
    if wmp is not None:
        try:
            wmp.controls.stop()
        except Exception as exc:  # noqa: BLE001
            _record_error(f"wmp stop: {exc!r}", -1)
    with _lock:
        _active_aliases.discard(alias)
    state["wmp_active"] = None
    state["wmp_until"] = 0.0
    state["wmp_grace"] = 0.0


# ------------------------------------------------------------- 通用调度
def _close_current(state: dict) -> None:
    """停掉当前所有活跃音轨（必须在 worker 线程内调用）。"""
    _close_mci(state)
    _close_wmp(state)


def _stop_winsound() -> None:
    """停止 winsound 异步播放（进程级全局，跨线程有效）。"""
    if winsound is not None:
        try:
            winsound.PlaySound(None, 0)
        except Exception:  # noqa: BLE001
            pass


def _handle_play(state: dict, path: str) -> None:
    """处理一条 play 命令（必须在 worker 线程内调用）。"""
    # stop-and-play：先彻底停掉上一段，命令串行化 => 无 open 竞态
    _close_current(state)
    _stop_winsound()

    if not path or not os.path.isfile(path):
        _fallback_beep()
        return

    lower = path.lower()
    if lower.endswith(".wav") and winsound is not None:
        try:
            # 异步播放：不阻塞 worker，且可被 PlaySound(None, 0) 停止
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            return
        except Exception:  # noqa: BLE001
            pass

    # mp3 / m4a / wma / ogg 等：优先 WMP（Media Foundation 解码，不卡顿）
    if _wmp_backend_available() and _play_via_wmp(state, path):
        return

    # 回退 MCI（老 DirectShow 解码，个别文件会卡顿，但总比不出声强）
    if _play_via_mci(state, path):
        return

    _fallback_beep()


def _reap_finished(state: dict) -> None:
    """回收已自然播完的音轨（必须在 worker 线程内调用）。"""
    now = time.monotonic()
    if state.get("alias") and now >= state.get("until", 0.0):
        _close_mci(state)
    if state.get("wmp_active"):
        if now >= state.get("wmp_until", 0.0):
            _close_wmp(state)
        elif now >= state.get("wmp_grace", 0.0):
            # 过了过渡期仍不在播放态，说明已播完或被外部停止
            wmp = state.get("wmp")
            if wmp is not None and _wmp_state(wmp) not in _WMP_BUSY_STATES:
                _close_wmp(state)


def _audio_worker() -> None:
    """音频工作线程主循环：独占持有并操作所有音频资源。

    命令串行处理，单条 mci open 实测约 46ms（最坏 73ms），WMP 首次起播约
    300ms、复用实例约 100ms，因此 stop 的生效延迟 ≈ 队列深度 × 单条耗时。
    真人点击频率远低于此，队列不会积压。

    但若日后新增「循环播放」「闹钟连响」等**自动重复投递**的功能，投递速度
    可能持续快于消费（QA 压测：15ms 间隔连投 30 次，qsize 一度积压到 9），
    届时 stop 的响应会被拖慢，需要重新评估（例如投递前做节流，或为 stop
    命令加优先级/代次判定）。
    """
    com_ready = False
    if _COM_IMPORT_OK and pythoncom is not None:
        try:
            pythoncom.CoInitialize()
            com_ready = True
        except Exception as exc:  # noqa: BLE001
            _record_error(f"CoInitialize: {exc!r}", -1)

    state: dict = {
        "alias": None,
        "until": 0.0,
        "wmp": None,
        "wmp_active": None,
        "wmp_until": 0.0,
        "wmp_grace": 0.0,
        "wmp_started": False,
    }
    while True:
        try:
            busy = bool(state["alias"] or state["wmp_active"])
            if busy:
                timeout = 0.1
            elif com_ready and state["wmp"] is not None:
                # 已创建过 COM 实例：低频唤醒泵消息，避免事件堆积。
                # 从未用过 COM 时保持无限阻塞，空闲零开销。
                timeout = 0.5
            else:
                timeout = None
            try:
                cmd, arg = _cmd_q.get(timeout=timeout)
            except queue.Empty:
                if state["wmp"] is not None:
                    _pump_com()
                _reap_finished(state)
                continue

            if cmd == "stop":
                _close_current(state)
                _stop_winsound()
            elif cmd == "play":
                _handle_play(state, arg or "")
            elif cmd == "quit":
                # 显式终止（仅 shutdown_audio 投递），跳出主循环。
                # 不在这里调用 _close_current：进程退出/测试收尾时设备/线程
                # 亲和性已无意义，且能避免退出阶段跨线程触碰 Tcl/com 资源。
                break
        except Exception:  # noqa: BLE001
            # worker 绝不允许因单条命令异常而退出，否则后续播放全失效
            state["alias"] = None
            state["until"] = 0.0
            state["wmp_active"] = None
            state["wmp_until"] = 0.0
            state["wmp_grace"] = 0.0

    # 释放本线程初始化的 COM（STA 必须配 CoUninitialize，否则进程退出时
    # 残余 COM 对象会与主线程的 tkinter/Tcl 最终化竞争，触发
    # "Tcl_AsyncDelete: async handler deleted by the wrong thread" 级崩溃）。
    if com_ready and pythoncom is not None:
        try:
            pythoncom.CoUninitialize()
        except Exception as exc:  # noqa: BLE001
            _record_error(f"CoUninitialize: {exc!r}", -1)


def _ensure_worker() -> None:
    """确保音频工作线程已启动（幂等，线程安全）。"""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            # 启动后台线程前先在主线程收一轮垃圾：进程里可能有其他模块
            # （如多个 tk.Tk() 测试窗口）留下的、等待循环回收的 tkinter 对象。
            # 若不清掉，worker 线程一旦触发 gc，会在「非 Tcl 主线程」里回收
            # 这些对象，触发
            #   Tcl_AsyncDelete: async handler deleted by the wrong thread
            # （全量 unittest discover 必现的进程级 abort）。
            gc.collect()
            _worker = threading.Thread(
                target=_audio_worker, name="dc-audio-worker", daemon=True
            )
            _worker.start()


def stop_sound() -> None:
    """立即停止所有正在播放的提示音（WMP / MCI / winsound）。

    仅向 worker 投递命令后立即返回，不阻塞调用方（通常是 tkinter 主线程）。
    """
    _ensure_worker()
    _cmd_q.put(("stop", None))


def play_sound(path: str) -> None:
    """播放提示音文件。

    仅向 worker 投递命令后立即返回，不会阻塞 UI 主线程。
    worker 在真正播放前会先停掉上一段，根除「连点两下声音重叠」。

    :param path: 音频文件路径；为空或文件不存在时回退蜂鸣。
    """
    _ensure_worker()
    _cmd_q.put(("play", path))


def shutdown_audio() -> None:
    """显式停止音频工作线程并释放 COM（进程退出 / 测试收尾用）。

    **注意**：`stop_sound()` 不会调用本函数——worker 仍按设计长期存活复用；
    只有本函数（或下方的 atexit）会真正终止它。幂等：多次调用安全，
    无 worker 时直接返回。

    这是修复「全量 unittest discover 在进程退出阶段崩溃
    (Tcl_AsyncDelete: async handler deleted by the wrong thread)」的关键：
    若不显式停掉常驻 daemon 线程，它会在解释器退出、tkinter/Tcl 做最终化时
    仍活着并跨线程触碰音频资源，触发断言 abort。
    """
    global _worker
    with _worker_lock:
        w = _worker
        _worker = None
    if w is None:
        return
    try:
        _cmd_q.put(("quit", None))
    except Exception:  # noqa: BLE001
        pass
    w.join(timeout=5.0)


# 进程退出时干净释放音频线程与 COM：避免退出阶段与 tkinter/Tcl 最终化竞争。
# 在真实 GUI 应用里这也是良好卫生习惯（否则 daemon 线程被强杀、COM 不反初始化）。
import atexit as _atexit

_atexit.register(shutdown_audio)


def _fallback_beep() -> None:
    if winsound is not None:
        try:
            winsound.Beep(880, 180)
            winsound.Beep(660, 180)
        except Exception:  # noqa: BLE001
            pass
