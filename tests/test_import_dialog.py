"""ImportDialog 冒烟测试（V2.0）。

非模态窗口，show() 不阻塞，可直接构造并驱动内部方法；这就是为了把
「点了没反应」这类崩溃拦在测试阶段，而不是等真机发现。
"""
import datetime
import os
import tempfile
import tkinter as tk
import unittest
from tkinter import messagebox
from unittest.mock import patch

from core.models import Event
from core.storage import Storage
from ui.import_dialog import (
    ACCURACY_NOTE, NOTE_PREFIX, ImportDialog, _CHECKED, _UNCHECKED, compose_note,
)

NOTICE = "定于2026年12月15日下午2:30在三楼会议室召开安全生产例会，请准时参加。"


class ImportDialogTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # Tcl 库被瞬时锁定时跳过，不误报
            self.skipTest(f"Tk 不可用: {exc}")
        self.root.withdraw()
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()
        self.created_calls = []
        self.dlg = ImportDialog(
            self.root, self.storage, on_created=lambda: self.created_calls.append(1)
        )
        self.dlg.show()

    def tearDown(self):
        self.dlg._close()
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_build_ok(self):
        self.assertTrue(self.dlg.win is not None and self.dlg.win.winfo_exists())
        self.assertTrue(hasattr(self.dlg, "tree"))
        self.assertEqual(self.dlg.items, [])

    def test_recognize_populates_tree(self):
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        self.assertEqual(len(self.dlg.items), 1)
        self.assertEqual(len(self.dlg.tree.get_children()), 1)
        row = self.dlg.tree.item("0", "values")
        self.assertEqual(row[0], "2026-12-15")
        self.assertEqual(row[1], "14:30")
        self.assertIn("例会", row[3])
        # 2.0.7：勾选图标（20px）在 #0 树列
        if self.dlg._img_on is not None:
            self.assertEqual(self.dlg.tree.item("0", "image")[0], str(self.dlg._img_on))

    def test_blank_text_shows_hint_not_crash(self):
        with patch.object(messagebox, "showinfo"):
            self.dlg._recognize()
        self.assertEqual(self.dlg.items, [])

    def test_unrecognized_text_clears_list(self):
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        self.assertEqual(len(self.dlg.items), 1)
        self.dlg.txt.delete("1.0", "end")
        self.dlg.txt.insert("1.0", "今天天气不错。")
        self.dlg._recognize()
        self.assertEqual(self.dlg.items, [])
        self.assertEqual(len(self.dlg.tree.get_children()), 0)

    def test_toggle_checkbox(self):
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        self.assertTrue(self.dlg.checked[0])
        self.dlg.checked[0] = False
        self.dlg._render()
        if self.dlg._img_off is not None:
            self.assertEqual(self.dlg.tree.item("0", "image")[0], str(self.dlg._img_off))
        else:
            self.assertEqual(self.dlg.tree.item("0", "text"), _UNCHECKED)

    def test_existing_event_marked_duplicate_and_unchecked(self):
        self.storage.add_event(Event(
            title="安全生产例会", date=datetime.date(2026, 12, 15),
            time=datetime.time(14, 30),
        ))
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        self.assertTrue(self.dlg.dupe[0])
        self.assertFalse(self.dlg.checked[0])
        self.assertIn("[已存在]", self.dlg.tree.item("0", "values")[3])

    def test_create_selected_writes_events(self):
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        with patch.object(messagebox, "showinfo"), \
                patch.object(messagebox, "askyesno", return_value=True):
            self.dlg._create()
        events = self.storage.get_all_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].title, "安全生产例会")
        self.assertEqual(events[0].date, datetime.date(2026, 12, 15))
        self.assertEqual(events[0].time, datetime.time(14, 30))
        self.assertEqual(self.created_calls, [1])

    def test_create_with_nothing_checked_does_not_write(self):
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        self.dlg.checked[0] = False
        with patch.object(messagebox, "showinfo") as info:
            self.dlg._create()
        info.assert_called_once()
        self.assertEqual(self.storage.get_all_events(), [])

    def test_time_clash_asks_before_create(self):
        self.storage.add_event(Event(
            title="另一个会", date=datetime.date(2026, 12, 15),
            time=datetime.time(14, 30),
        ))
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        self.assertTrue(self.dlg.checked[0])   # 标题不同 -> 不算重复，默认勾选
        with patch.object(messagebox, "askyesno", return_value=False) as ask, \
                patch.object(messagebox, "showinfo"):
            self.dlg._create()
        ask.assert_called_once()
        self.assertEqual(len(self.storage.get_all_events()), 1)  # 未新增

    def test_multiple_items_created(self):
        self.dlg.txt.insert("1.0", "12月15日上午9点开会，下午2点检查")
        self.dlg._recognize()
        self.assertEqual(len(self.dlg.items), 2)
        with patch.object(messagebox, "showinfo"), \
                patch.object(messagebox, "askyesno", return_value=True):
            self.dlg._create()
        self.assertEqual(len(self.storage.get_all_events()), 2)

    def test_load_text_confirm_yes_replaces(self):
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.dlg.load_text(NOTICE)
        with patch.object(messagebox, "askyesno", return_value=True) as ask:
            ok = self.dlg.load_text(notice2, confirm=True)
            ask.assert_called_once()
        self.assertTrue(ok)
        self.assertIn("技术交底会", self.dlg.txt.get("1.0", "end"))
        self.assertEqual(self.dlg.items[0].date.isoformat(), "2026-12-16")

    def test_load_text_confirm_no_keeps_current_content(self):
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.dlg.load_text(NOTICE)
        with patch.object(messagebox, "askyesno", return_value=False) as ask:
            ok = self.dlg.load_text(notice2, confirm=True)
            ask.assert_called_once()
        self.assertFalse(ok)
        self.assertIn("安全生产例会", self.dlg.txt.get("1.0", "end"))
        self.assertNotIn("技术交底会", self.dlg.txt.get("1.0", "end"))
        self.assertEqual(self.dlg.items[0].date.isoformat(), "2026-12-15")

    def test_load_text_confirm_skips_prompt_when_empty(self):
        with patch.object(messagebox, "askyesno") as ask:
            ok = self.dlg.load_text(NOTICE, confirm=True)
        ask.assert_not_called()
        self.assertTrue(ok)
        self.assertEqual(len(self.dlg.items), 1)

    def test_drop_handler_with_existing_content_asks(self):
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.dlg.load_text(NOTICE)
        with patch.object(messagebox, "askyesno", return_value=False) as ask:
            self.dlg._on_drop_payload(notice2)
            ask.assert_called_once()
        self.assertIn("安全生产例会", self.dlg.txt.get("1.0", "end"))

    def test_drop_handler_updates_text_and_recognizes(self):
        # 2.0.14：拖入识别窗口的文字/文件内容 -> 填入本窗口并重新识别
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.dlg._on_drop_payload(notice2)
        self.assertIn("技术交底会", self.dlg.txt.get("1.0", "end"))
        self.assertEqual(len(self.dlg.items), 1)
        self.assertEqual(self.dlg.items[0].date.isoformat(), "2026-12-16")

    def test_accuracy_warning_visible_and_wrapped(self):
        # 2.1.2：规则识别必须明示「仅供参考、需人工核对」
        self.assertEqual(self.dlg.warn_label.cget("text"), ACCURACY_NOTE)
        self.assertIn("仅供参考", ACCURACY_NOTE)
        self.assertIn("双击", ACCURACY_NOTE)
        self.assertGreater(int(self.dlg.warn_label.cget("wraplength")), 0)

    def test_create_low_confidence_asks_confirmation_default_no(self):
        # 2.1.2：只写日期（默认 09:00，medium）创建前必须确认，且默认「否」
        self.dlg.txt.insert("1.0", "12月22日召开会议")
        self.dlg._recognize()
        self.assertEqual(self.dlg.items[0].confidence, "medium")
        self.assertEqual(self.dlg.items[0].time, datetime.time(9, 0))
        with patch.object(messagebox, "askyesno", return_value=False) as ask, \
                patch.object(messagebox, "showinfo"):
            self.dlg._create()
        ask.assert_called_once()
        self.assertEqual(ask.call_args.kwargs.get("default"), "no")
        self.assertIn("请先核对识别结果", ask.call_args.args[0])
        self.assertEqual(self.storage.get_all_events(), [])
        # 用户确认后仍可创建
        with patch.object(messagebox, "askyesno", return_value=True), \
                patch.object(messagebox, "showinfo"):
            self.dlg._create()
        self.assertEqual(len(self.storage.get_all_events()), 1)

    def test_create_writes_original_notice_to_note(self):
        # 2.1.2：原通知整段写入事件备注，便于全局搜索/编辑时回溯
        self.dlg.txt.insert("1.0", NOTICE)
        self.dlg._recognize()
        with patch.object(messagebox, "showinfo"):
            self.dlg._create()
        note = self.storage.get_all_events()[0].note
        self.assertTrue(note.startswith(NOTE_PREFIX))
        self.assertIn(NOTICE, note)
        # 全局搜索能按备注里的原文命中
        from core.search import search_events
        self.assertEqual(
            len(search_events(self.storage.get_all_events(), "三楼会议室")), 1
        )

    def test_compose_note_manual_and_truncation(self):
        self.assertEqual(compose_note("", ""), "")
        self.assertEqual(compose_note("手动备注", ""), "手动备注")
        both = compose_note("手动备注", "通知原文")
        self.assertTrue(both.startswith("手动备注\n\n" + NOTE_PREFIX))
        long_note = compose_note("", "长" * 5000)
        self.assertIn("已截断", long_note)
        self.assertLess(len(long_note), 4100)

    def test_default_width_not_stretched_by_unwrapped_text(self):
        # 2.0.17：说明标签初始就折行，窗口默认宽度跟随结果表格而不是被长文本撑到 1600+
        self.assertGreater(int(self.dlg.guide_label.cget("wraplength")), 0)
        self.root.update_idletasks()
        tree_w = self.dlg.tree.winfo_reqwidth()
        self.assertLessEqual(self.dlg.guide_label.winfo_reqwidth(), tree_w + 20)
        self.assertLessEqual(self.dlg.win.winfo_reqwidth(), tree_w + 120)

    def test_text_has_scrollbar_and_vertical_paned(self):
        # 2.0.14：粘贴框带垂直滚动条，并与结果区可上下拖动调整高度
        self.assertTrue(self.dlg.txt.cget("yscrollcommand"))
        self.assertTrue(hasattr(self.dlg.txt_scroll, "set"))
        self.assertEqual(str(self.dlg.paned.cget("orient")), "vertical")
        self.assertEqual(len(self.dlg.paned.panes()), 2)
        self.root.update()
        self.dlg._init_sash()
        pos = self.dlg.paned.sashpos(0)
        self.dlg.paned.sashpos(0, pos + 30)
        self.assertEqual(self.dlg.paned.sashpos(0), pos + 30)

    def test_load_text_replaces_content_and_reruns_recognition(self):
        self.dlg.load_text(NOTICE)
        self.assertEqual(len(self.dlg.items), 1)
        notice2 = "关于召开技术交底会的通知\n时间：2026年12月16日上午9:00\n地点：项目部"
        self.dlg.load_text(notice2)
        self.assertEqual(len(self.dlg.items), 1)
        self.assertEqual(self.dlg.items[0].date.isoformat(), "2026-12-16")
        self.assertIn("技术交底会", self.dlg.txt.get("1.0", "end"))

    def test_visible_when_parent_withdrawn(self):
        # 2.0.12：父窗口隐藏到托盘时，识别窗必须真正可见（不能被 transient 连带隐藏）
        self.root.update()
        self.assertEqual(self.dlg.win.state(), "normal")
        self.assertEqual(self.dlg.win.winfo_ismapped(), 1)
        self.assertEqual(str(self.dlg.win.transient() or ""), "")

    def test_bring_to_front_sets_and_releases_topmost(self):
        self.dlg.bring_to_front()
        self.root.update()
        self.assertTrue(int(self.dlg.win.attributes("-topmost")))
        ImportDialog._release_topmost(self.dlg.win)
        self.assertFalse(int(self.dlg.win.attributes("-topmost")))

    def test_bring_to_front_noop_when_closed(self):
        self.dlg._close()
        self.dlg.bring_to_front()  # 已关闭时不得抛异常
        self.assertIsNone(self.dlg.win)

    def _all_texts(self):
        out = []

        def walk(w):
            try:
                t = w.cget("text")
                if t:
                    out.append(str(t))
            except Exception:  # noqa: BLE001
                pass
            for c in w.winfo_children():
                walk(c)

        walk(self.dlg.win)
        return out

    def test_ui_notes_supported_formats_and_single_shot_clipboard(self):
        # 2.0.13：窗口内必须能看到支持格式与「同内容只提示一次」说明
        texts = self._all_texts()
        joined = "\n".join(texts)
        self.assertIn("选择文件", texts)
        self.assertNotIn("选择 txt 文件", texts)
        for ext in (".txt", ".md", ".csv", ".log", ".docx", ".xlsx"):
            self.assertIn(ext, joined)
        self.assertIn("不支持 PDF", joined)
        self.assertIn("只提示一次", joined)
        self.assertIn("拖进本窗口", joined)
        hint = self.dlg.var_hint.get()
        self.assertIn("默认不勾", hint)
        self.assertIn("创建所选", hint)

    def test_load_file_dialog_filters_include_all_formats(self):
        captured = {}

        def fake(**kw):
            captured.update(kw)
            return ""

        with patch("ui.import_dialog.filedialog.askopenfilename", side_effect=fake):
            self.dlg._load_file()
        blob = str(captured.get("filetypes"))
        for ext in (".txt", ".md", ".csv", ".log", ".docx", ".xlsx"):
            self.assertIn(ext, blob)

    def test_load_file_reads_docx(self):
        import zipfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "notice.docx")
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>定于2026年12月15日下午2:30在三楼会议室召开安全生产例会</w:t>'
            '</w:r></w:p></w:body></w:document>'
        )
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("word/document.xml", xml)
        with patch("ui.import_dialog.filedialog.askopenfilename", return_value=p):
            self.dlg._load_file()
        self.assertEqual(len(self.dlg.items), 1)
        self.assertEqual(self.dlg.items[0].date, datetime.date(2026, 12, 15))
        self.assertIn("安全生产例会", self.dlg.txt.get("1.0", "end"))

    def test_load_file_pdf_shows_error(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "notice.pdf")
        with open(p, "wb") as f:
            f.write(b"%PDF-1.4")
        with patch("ui.import_dialog.filedialog.askopenfilename", return_value=p), \
                patch.object(messagebox, "showerror") as err:
            self.dlg._load_file()
        err.assert_called_once()
        self.assertIn("不支持 PDF", str(err.call_args))


if __name__ == "__main__":
    unittest.main()
