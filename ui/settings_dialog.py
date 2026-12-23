"""设置对话框：开机自启（注册表）、最小化到托盘、提示音、备份导入导出。"""
from __future__ import annotations

import json
import os

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import winreg

from config import (
    APP_NAME,
    DEFAULT_SOUND,
    THEME_MODES,
    KEY_CUSTOM_SOUND,
    KEY_MINIMIZE_TO_TRAY,
    KEY_POLL_INTERVAL,
    KEY_REMIND_LATER,
    KEY_SOUND_ENABLED,
    KEY_NOTE_RESTORE,
    KEY_THEME,
    KEY_DEBUG_LOG,
    KEY_BACKUP_ENCRYPT,
    KEY_CLIPBOARD_WATCH,
)
from ui.about_dialog import show_about
from ui.help_dialog import show_help
from ui.sound_player import play_sound, stop_sound
from ui.theme import FONT_SECTION, center_on_parent

REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def set_autostart(enable: bool, target: str) -> bool:
    """写/删注册表 Run 键实现开机自启。返回是否成功。"""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE)
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, target)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:  # noqa: BLE001
        return False


def get_autostart() -> bool:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, APP_NAME)
            return True
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(key)
    except Exception:  # noqa: BLE001
        return False


def _current_autostart_target() -> str:
    """计算当前进程对应的开机自启目标（与 SettingsDialog._autostart_target 一致）。"""
    import sys

    if getattr(sys, "frozen", False):
        return sys.executable
    main_py = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"
    )
    return f'"{sys.executable}" "{main_py}"'


def refresh_autostart_to_current():
    """若已开启开机自启，则用当前进程 exe 路径刷新 Run 键。

    解决升级后注册表仍指向旧版 exe 的问题：以前 Run 键只在「设置→确定」时写入，
    用户直接运行新版本而不重进设置，任务管理器里的自启项就停留在旧版。
    现在每次启动若发现自启已开启，自动把路径更新成本次运行的 exe，无需手动操作。
    """
    if not get_autostart():
        return
    try:
        set_autostart(True, _current_autostart_target())
    except Exception:  # noqa: BLE001
        pass


class SettingsDialog:
    def __init__(self, parent, storage):
        self.parent = parent
        self.storage = storage
        # 「试听」按钮的 toggle 状态：True 表示当前正在试听，再点即停
        self._previewing = False

    def _autostart_target(self) -> str:
        return _current_autostart_target()

    def show(self):
        win = tk.Toplevel(self.parent)
        win.title("设置")
        win.transient(self.parent)
        # 注意：不使用 grab_set()，否则会捕获全局鼠标事件，
        # 导致闹钟提醒弹窗（独立 Toplevel）在设置框打开时无法点击关闭。
        win.resizable(False, False)
        s = self.storage
        var_sound = tk.BooleanVar(value=s.get_setting(KEY_SOUND_ENABLED, "1") == "1")
        var_custom = tk.StringVar(value=s.get_setting(KEY_CUSTOM_SOUND, ""))
        var_remind = tk.StringVar(value=s.get_setting(KEY_REMIND_LATER, "5"))
        var_auto = tk.BooleanVar(value=get_autostart())
        var_minimize = tk.BooleanVar(value=s.get_setting(KEY_MINIMIZE_TO_TRAY, "1") == "1")
        var_note_restore = tk.BooleanVar(value=s.get_setting(KEY_NOTE_RESTORE, "1") == "1")
        var_poll = tk.StringVar(value=s.get_setting(KEY_POLL_INTERVAL, "30"))
        # 1.3.0：主题 / 详细日志 / 备份加密
        var_theme = tk.StringVar(value=s.get_setting(KEY_THEME, "auto"))
        var_debug = tk.BooleanVar(value=s.get_setting(KEY_DEBUG_LOG, "0") == "1")
        var_enc = tk.BooleanVar(value=s.get_setting(KEY_BACKUP_ENCRYPT, "0") == "1")
        var_clip = tk.BooleanVar(value=s.get_setting(KEY_CLIPBOARD_WATCH, "1") == "1")

        f = ttk.Frame(win, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="常规", font=FONT_SECTION).grid(
            row=0, column=0, sticky="w", pady=(0, 4)
        )
        ttk.Checkbutton(f, text="开机自动启动", variable=var_auto).grid(
            row=1, column=0, columnspan=2, sticky="w"
        )
        ttk.Checkbutton(f, text="关闭窗口时最小化到托盘", variable=var_minimize).grid(
            row=2, column=0, columnspan=2, sticky="w"
        )
        ttk.Checkbutton(f, text="启动显示便签", variable=var_note_restore).grid(
            row=3, column=0, columnspan=2, sticky="w"
        )

        ttk.Label(f, text="通知", font=FONT_SECTION).grid(
            row=4, column=0, sticky="w", pady=(8, 4)
        )
        ttk.Checkbutton(f, text="启用提示音", variable=var_sound).grid(
            row=5, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(f, text="自定义提示音:").grid(row=6, column=0, sticky="e", pady=2)
        row5 = ttk.Frame(f)
        row5.grid(row=6, column=1, sticky="w")
        ttk.Entry(row5, textvariable=var_custom, width=22).pack(side="left")
        ttk.Button(row5, text="浏览...", command=self._browse(var_custom)).pack(side="left", padx=4)
        # 试听按钮做成 toggle：先建按钮再挂回调，便于回调内切换自身文案
        btn_preview = ttk.Button(row5, text="试听")
        btn_preview.configure(command=self._preview(var_custom, btn_preview))
        btn_preview.pack(side="left", padx=2)
        ttk.Button(row5, text="恢复默认", command=lambda: var_custom.set("")).pack(side="left", padx=2)

        ttk.Label(f, text="稍后再提醒(分钟):").grid(row=7, column=0, sticky="e", pady=2)
        ttk.Entry(f, textvariable=var_remind, width=8).grid(row=7, column=1, sticky="w", pady=2)

        ttk.Label(f, text="轮询间隔(秒):").grid(row=8, column=0, sticky="e", pady=2)
        ttk.Entry(f, textvariable=var_poll, width=8).grid(row=8, column=1, sticky="w", pady=2)

        ttk.Label(f, text="外观与诊断", font=FONT_SECTION).grid(
            row=9, column=0, sticky="w", pady=(8, 4)
        )
        ttk.Checkbutton(
            f, text="复制通知后自动识别（同内容只提示一次）", variable=var_clip
        ).grid(row=10, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(
            f, text="详细日志（排障用，重启生效）", variable=var_debug
        ).grid(row=11, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(
            f, text="导出备份时加密（仅本机可解；重装/换机不可恢复）", variable=var_enc
        ).grid(row=12, column=0, columnspan=2, sticky="w")

        ttk.Label(f, text="数据", font=FONT_SECTION).grid(
            row=13, column=0, sticky="w", pady=(8, 4)
        )
        row8 = ttk.Frame(f)
        row8.grid(row=13, column=1, sticky="w")
        ttk.Button(row8, text="导出备份", command=self._export).pack(side="left", padx=2)
        ttk.Button(row8, text="导入备份", command=self._import).pack(side="left", padx=2)

        # 2.0.7：关于软件从工具栏移入系统设置；2.0.13 增加「使用说明」新手入口
        help_row = ttk.Frame(f)
        help_row.grid(row=14, column=0, columnspan=2, pady=(4, 0))
        ttk.Button(
            help_row, text="使用说明", command=lambda: show_help(win),
            style="Tool.TButton",
        ).pack(side="left", padx=2)
        ttk.Button(
            help_row, text="关于软件", command=lambda: show_about(win),
            style="Tool.TButton",
        ).pack(side="left", padx=2)
        btns = ttk.Frame(f)
        btns.grid(row=15, column=0, columnspan=2, pady=10)
        ttk.Button(
            btns, text="确定",
            command=lambda: self._save(
                win, var_sound, var_custom, var_auto, var_remind,
                var_minimize, var_note_restore, var_poll,
                var_theme, var_debug, var_enc, var_clip,
            ),
        ).pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=lambda: self._cancel(win)).pack(side="left", padx=6)
        # 点右上角 X 关闭设置窗口时，同样停掉试听声音
        win.protocol("WM_DELETE_WINDOW", lambda: self._cancel(win))
        center_on_parent(win, self.parent)
        win.wait_window(win)

    def _stop_preview(self):
        """停止试听并复位 toggle 状态（关闭设置窗口/确定/取消时调用）。"""
        try:
            stop_sound()
        except Exception:  # noqa: BLE001
            pass
        self._previewing = False

    def _cancel(self, win):
        """取消 / 关闭设置窗口：先静音再销毁。"""
        self._stop_preview()
        win.destroy()

    @staticmethod
    def _browse(var_custom):
        def _cb():
            p = filedialog.askopenfilename(
                filetypes=[
                    ("音频文件", "*.mp3 *.wav"),
                    ("MP3 文件", "*.mp3"),
                    ("WAV 文件", "*.wav"),
                    ("所有文件", "*.*"),
                ]
            )
            if p:
                var_custom.set(p)
        return _cb

    def _preview(self, var_custom, btn=None):
        def _cb():
            # toggle：正在试听时再点一次 = 停止
            if self._previewing:
                self._stop_preview()
                if btn is not None:
                    try:
                        btn.configure(text="试听")
                    except Exception:  # noqa: BLE001
                        pass
                return
            # 试听当前选中的声音：自定义文件存在则播它，否则播默认音
            p = var_custom.get().strip()
            if p and os.path.isfile(p):
                play_sound(p)
            elif os.path.isfile(DEFAULT_SOUND):
                play_sound(DEFAULT_SOUND)
            else:
                play_sound("")
            self._previewing = True
            if btn is not None:
                try:
                    btn.configure(text="停止")
                except Exception:  # noqa: BLE001
                    pass
        return _cb

    def _save(self, win, var_sound, var_custom, var_auto, var_remind,
              var_minimize=None, var_note_restore=None, var_poll=None,
              var_theme=None, var_debug=None, var_enc=None, var_clip=None):
        # 点「确定」关闭设置窗口时，同样停掉试听声音
        self._stop_preview()
        s = self.storage
        s.set_setting(KEY_SOUND_ENABLED, "1" if var_sound.get() else "0")
        if var_minimize is not None:
            s.set_setting(KEY_MINIMIZE_TO_TRAY, "1" if var_minimize.get() else "0")
        if var_note_restore is not None:
            s.set_setting(KEY_NOTE_RESTORE, "1" if var_note_restore.get() else "0")
        custom = var_custom.get().strip()
        if custom and not os.path.isfile(custom):
            custom = ""
            messagebox.showwarning("提示", "自定义提示音文件不存在，已回退默认音")
        s.set_setting(KEY_CUSTOM_SOUND, custom)
        try:
            remind = int(var_remind.get())
        except ValueError:
            remind = 5
        # 夹取 1..120：负值/0 会让 snooze 到期时间落在过去而立即重弹刷屏（B1）
        remind = max(1, min(remind, 120))
        var_remind.set(str(remind))
        s.set_setting(KEY_REMIND_LATER, str(remind))
        if var_poll is not None:
            try:
                poll_val = int(var_poll.get())
                if poll_val < 5:
                    poll_val = 5
                    messagebox.showwarning("提示", "轮询间隔最小 5 秒，已自动调整为 5")
                elif poll_val > 300:
                    poll_val = 300
                    messagebox.showwarning("提示", "轮询间隔最大 300 秒，已自动调整为 300")
            except ValueError:
                poll_val = 30
            s.set_setting(KEY_POLL_INTERVAL, str(poll_val))
            # 1.2.18：同步给运行中的引擎，不必重启软件（_run_loop 每轮重读该字段）
            cb = getattr(self, "on_poll_changed", None)
            if cb is not None:
                try:
                    cb(poll_val)
                except Exception:  # noqa: BLE001
                    pass
        # 1.3.0：主题在启动时应用（手绘控件的配色是构造期快照），变更后提示重启
        if var_theme is not None:
            old_theme = s.get_setting(KEY_THEME, "auto")
            s.set_setting(KEY_THEME, var_theme.get())
            if var_theme.get() != old_theme:
                messagebox.showinfo("提示", "主题将在下次启动时完全生效。")
        if var_debug is not None:
            s.set_setting(KEY_DEBUG_LOG, "1" if var_debug.get() else "0")
        if var_enc is not None:
            s.set_setting(KEY_BACKUP_ENCRYPT, "1" if var_enc.get() else "0")
        if var_clip is not None:
            old_clip = s.get_setting(KEY_CLIPBOARD_WATCH, "1")
            s.set_setting(KEY_CLIPBOARD_WATCH, "1" if var_clip.get() else "0")
            cb = getattr(self, "on_watch_changed", None)
            if cb is not None and ("1" if var_clip.get() else "0") != old_clip:
                try:
                    cb(var_clip.get())
                except Exception:  # noqa: BLE001
                    pass
        set_autostart(var_auto.get(), self._autostart_target())
        win.destroy()

    def _export(self):
        p = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON", "*.json")]
        )
        if p:
            enc = self.storage.get_setting(KEY_BACKUP_ENCRYPT, "0") == "1"
            actual = self.storage.export_json(p, encrypt=enc)
            if enc and not actual:
                messagebox.showwarning(
                    "已导出", f"当前环境不支持加密（DPAPI 不可用），已改为明文导出：{p}"
                )
            elif actual:
                messagebox.showinfo(
                    "成功",
                    f"已导出备份（已加密，仅本机本账户可解；重装/换机前请取消加密再导出）：{p}",
                )
            else:
                messagebox.showinfo(
                    "成功",
                    f"已导出备份（明文，重装/换机后可正常导入恢复）：{p}",
                )

    def _import(self):
        p = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if p:
            try:
                # 导入方式：默认「否」= 合并到现有数据；选「是」= 替换（先清空事件与便签）
                replace = messagebox.askyesno(
                    "导入方式",
                    "导入前是否清空现有数据？\n\n"
                    "选「否」= 合并到现有数据（默认）\n"
                    "选「是」= 先清空现有事件与便签，再导入（恢复现场）",
                    default=messagebox.NO,
                )
                # 1.2.19：merge 遇到「编号相同但内容不同」时，默认仍跳过并保留
                # 本机数据（1.2.18 语义不变），但不再静默——先问是否保留双方，
                # 再把冲突条数与处理结果写进结果提示。
                on_conflict = "skip"
                if not replace:
                    keep_both = messagebox.askyesno(
                        "编号冲突处理",
                        "若备份中有与本机「编号相同但内容不同」的记录，是否保留双方？\n\n"
                        "选「是」= 保留双方（冲突项自动换编号导入，本机数据不变）\n"
                        "选「否」= 跳过冲突项（推荐，保留本机数据）",
                        default=messagebox.NO,
                    )
                    on_conflict = "renumber" if keep_both else "skip"
                stat = self.storage.import_json(
                    p, mode="replace" if replace else "merge", on_conflict=on_conflict
                ) or {}
                lines = [
                    "已导入备份",
                    f"事件：新增 {stat.get('events_added', 0)} 条，"
                    f"跳过 {stat.get('events_skipped', 0)} 条（编号已存在，保留本机数据）",
                    f"便签：新增 {stat.get('notes_added', 0)} 条，"
                    f"跳过 {stat.get('notes_skipped', 0)} 条",
                ]
                ec = stat.get("events_conflict", 0)
                nc = stat.get("notes_conflict", 0)
                if ec or nc:
                    outcome = (
                        "已换编号保留双方" if on_conflict == "renumber"
                        else "已跳过，本机数据未改"
                    )
                    lines.append(
                        f"其中编号冲突但内容不同：事件 {ec} 条、便签 {nc} 条（{outcome}）"
                    )
                # 2.1.0：替换导入前已自动备份原数据，把路径明示给用户以便恢复
                backup = stat.get("backup_path")
                if backup:
                    lines.append(f"替换前已自动备份原数据（可导入恢复）：{backup}")
                messagebox.showinfo("成功", "\n".join(lines))
            except ValueError as exc:
                msg = str(exc)
                if "加密" in msg or "自动备份失败" in msg:
                    messagebox.showerror("导入失败", msg)
                else:
                    messagebox.showerror("导入失败", f"备份文件格式有误：{msg}")
            except (KeyError, json.JSONDecodeError) as exc:
                messagebox.showerror("导入失败", f"备份文件格式有误：{exc}")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("导入失败", f"导入时发生错误：{exc}")
