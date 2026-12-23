"""2.1.0 稳定性加固回归测试。

覆盖四件事：
1. 全局异常钩子（Tk 回调 / 主线程 / 线程）把未捕获异常写入日志而不是静默消失；
2. 「替换」导入前自动导出明文快照（可导入恢复），且快照写出失败时中止导入；
3. 导入过程事务化：中途抛异常回滚，本机原有事件/便签不丢；
4. 备份加密默认改为明文；旧版本占用单实例时能识别版本号并提示。
"""
import datetime
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import tkinter as tk
import unittest

import main as main_mod
from config import DEFAULT_SETTINGS, KEY_BACKUP_ENCRYPT, APP_NAME
from core.models import Event, Note
from core.storage import Storage


class CapLogger:
    def __init__(self):
        self.records = []

    def error(self, fmt, *args, **kwargs):
        try:
            self.records.append(fmt % args if args else fmt)
        except Exception:  # noqa: BLE001
            self.records.append(str(fmt))

    def exception(self, fmt, *args, **kwargs):
        self.error(fmt, *args)

    @property
    def text(self):
        return "\n".join(self.records)


class FakeRoot:
    pass


class ExceptionHooksTest(unittest.TestCase):
    def setUp(self):
        self._sys_hook = sys.excepthook
        self._thr_hook = threading.excepthook

    def tearDown(self):
        sys.excepthook = self._sys_hook
        threading.excepthook = self._thr_hook

    def test_tk_hook_logs_traceback(self):
        root = FakeRoot()
        logger = CapLogger()
        hook = main_mod.install_exception_hooks(root, logger=logger)
        self.assertIs(root.report_callback_exception, hook)
        try:
            raise ValueError("ui boom")
        except ValueError:
            et, ev, tb = sys.exc_info()
        hook(et, ev, tb)
        self.assertIn("Tk 回调异常", logger.text)
        self.assertIn("ValueError: ui boom", logger.text)

    def test_real_tk_callback_exception_goes_to_logger(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk 不可用: {exc}")
        root.withdraw()
        logger = CapLogger()
        main_mod.install_exception_hooks(root, logger=logger)

        def boom():
            raise RuntimeError("button handler broke")

        try:
            root.after_idle(boom)
            root.update()
        finally:
            root.destroy()
        self.assertIn("RuntimeError: button handler broke", logger.text)


class OtherVersionTest(unittest.TestCase):
    def test_finds_different_version_title(self):
        titles = ["其他窗口", f"{APP_NAME} v2.0.18", "记事本"]
        self.assertEqual(
            main_mod.find_running_other_version(titles, current="2.1.0"), "2.0.18"
        )

    def test_same_version_returns_none(self):
        self.assertIsNone(
            main_mod.find_running_other_version([f"{APP_NAME} v2.1.0"], current="2.1.0")
        )

    def test_other_app_titles_ignored(self):
        self.assertIsNone(
            main_mod.find_running_other_version(["别的软件 v1.0"], current="2.1.0")
        )
        self.assertIsNone(main_mod.find_running_other_version([], current="2.1.0"))


class BackupDefaultTest(unittest.TestCase):
    def test_default_backup_is_plaintext(self):
        # 2.1.0：导出备份默认明文，重装/换机后仍可导入恢复
        self.assertEqual(DEFAULT_SETTINGS[KEY_BACKUP_ENCRYPT], "0")


class ImportSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="v210_")
        self.db = os.path.join(self.tmp, "calendar.db")
        self.s = Storage(self.db)
        self.s.init_db()
        self.s.add_event(Event(
            title="本机原事件", date=datetime.date(2026, 3, 1),
            time=datetime.time(9, 0), note="原备注",
        ))
        self.s.add_note(Note(content="原本便签"))
        self.incoming = os.path.join(self.tmp, "incoming.json")
        with open(self.incoming, "w", encoding="utf-8") as f:
            json.dump({
                "events": [{"id": 1, "title": "导入事件", "date": "2026-04-01",
                            "time": "10:00", "enabled": True}],
                "notes": [],
            }, f, ensure_ascii=False)

    def tearDown(self):
        try:
            self.s.close()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_replace_creates_plaintext_backup_that_can_restore(self):
        stat = self.s.import_json(self.incoming, mode="replace")
        bp = stat.get("backup_path")
        self.assertTrue(bp and os.path.isfile(bp), stat)
        self.assertTrue(os.path.basename(bp).startswith("pre_import_backup_"))
        raw = open(bp, encoding="utf-8").read()
        self.assertFalse(raw.startswith("DPAPI1:"))
        self.assertIn("本机原事件", raw)
        self.assertIn("原本便签", raw)
        # 导入后当前数据是备份文件内容
        self.assertEqual([e.title for e in self.s.get_all_events()], ["导入事件"])
        self.assertEqual(self.s.get_all_notes(), [])
        # 用自动快照「替换」恢复，原事件与便签完整回来
        self.s.import_json(bp, mode="replace")
        self.assertEqual([e.title for e in self.s.get_all_events()], ["本机原事件"])
        self.assertEqual([n.content for n in self.s.get_all_notes()], ["原本便签"])

    def test_replace_rolls_back_when_insert_fails(self):
        orig_conn = self.s._conn

        class FlakyConn:
            def execute(self, sql, *a, **k):
                if "INSERT INTO events" in sql:
                    raise sqlite3.OperationalError("simulated failure")
                return orig_conn.execute(sql, *a, **k)

            def commit(self):
                return orig_conn.commit()

            def rollback(self):
                return orig_conn.rollback()

        self.s._conn = FlakyConn()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.s.import_json(self.incoming, mode="replace")
        finally:
            self.s._conn = orig_conn
        # 回滚后：原事件/便签仍在，导入内容没有留下
        titles = [e.title for e in self.s.get_all_events()]
        self.assertIn("本机原事件", titles)
        self.assertNotIn("导入事件", titles)
        self.assertEqual([n.content for n in self.s.get_all_notes()], ["原本便签"])

    def test_replace_aborts_if_auto_backup_fails(self):
        # 快照写不出来时：不得清空本机数据
        orig_export = self.s.export_json

        def fail_export(path, encrypt=False):
            raise OSError("disk full")

        self.s.export_json = fail_export
        try:
            with self.assertRaises(ValueError) as ctx:
                self.s.import_json(self.incoming, mode="replace")
        finally:
            self.s.export_json = orig_export
        self.assertIn("自动备份失败", str(ctx.exception))
        self.assertEqual([e.title for e in self.s.get_all_events()], ["本机原事件"])
        self.assertEqual([n.content for n in self.s.get_all_notes()], ["原本便签"])


if __name__ == "__main__":
    unittest.main()
