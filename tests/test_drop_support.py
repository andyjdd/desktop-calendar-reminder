"""拖放支持回归：数据解析、文件读取、降级、预填识别。

覆盖用户实测最容易踩的两处：
1. 含空格的路径被 `{}` 包裹，直接 split 会把路径切碎；
2. tkdnd 不可用时必须安静降级，不能影响程序启动。
"""
import os
import tempfile
import tkinter as tk
import unittest
from tkinter import messagebox
from unittest.mock import patch

from core.storage import Storage
from ui.drop_support import (
    DND_AVAILABLE,
    enable_drop,
    parse_drop_data,
    read_text_files,
)
from ui.import_dialog import ImportDialog

NOTICE = "定于2026年12月15日下午2:30在三楼会议室召开安全生产例会，请准时参加。"


class ParseDropDataTest(unittest.TestCase):
    def test_plain_text(self):
        text, files = parse_drop_data(NOTICE)
        self.assertEqual(text, NOTICE)
        self.assertEqual(files, [])

    def test_empty(self):
        self.assertEqual(parse_drop_data(""), ("", []))
        self.assertEqual(parse_drop_data(None), ("", []))

    def test_single_file_path(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "a.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("x")
        _, files = parse_drop_data(p)
        self.assertEqual(files, [p])

    def test_braced_paths_with_spaces(self):
        tmp = tempfile.mkdtemp()
        p1 = os.path.join(tmp, "a b.txt")
        p2 = os.path.join(tmp, "c d.txt")
        for p in (p1, p2):
            with open(p, "w", encoding="utf-8") as f:
                f.write("y")
        raw = "{" + p1 + "} {" + p2 + "}"
        _, files = parse_drop_data(raw)
        self.assertEqual(sorted(files), sorted([p1, p2]))

    def test_nonexistent_path_treated_as_text(self):
        text, files = parse_drop_data(r"Z:\not\exists\a.txt")
        self.assertEqual(files, [])
        self.assertIn("a.txt", text)


class ReadTextFilesTest(unittest.TestCase):
    def _write(self, content, enc, name="n.txt"):
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        with open(p, "w", encoding=enc) as f:
            f.write(content)
        return p

    def test_utf8_and_gbk(self):
        p1 = self._write("中文UTF8", "utf-8")
        p2 = self._write("中文GBK", "gbk", "g.txt")
        out = read_text_files([p1, p2])
        self.assertIn("中文UTF8", out)
        self.assertIn("中文GBK", out)


    def test_docx_text(self):
        import zipfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "notice.docx")
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>定于12月15日下午2点</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>在三楼会议室开会</w:t></w:r></w:p></w:body></w:document>'
        )
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("word/document.xml", xml)
        out = read_text_files([p])
        self.assertIn("12月15日", out)
        self.assertIn("三楼会议室", out)

    def test_xlsx_text(self):
        import zipfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "notice.xlsx")
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<si><t>12月20日上午9点开标</t></si></sst>'
        )
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("xl/sharedStrings.xml", xml)
        self.assertIn("开标", read_text_files([p]))

    def test_corrupt_docx_returns_empty(self):
        import zipfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "broken.docx")
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("other.txt", "x")
        self.assertEqual(read_text_files([p]), "")

    def test_pdf_not_supported(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.pdf")
        with open(p, "wb") as f:
            f.write(b"%PDF-1.4")
        self.assertEqual(read_text_files([p]), "")

    def test_ignores_binary_suffix(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.exe")
        with open(p, "wb") as f:
            f.write(b"\x00\x01")
        self.assertEqual(read_text_files([p]), "")


class DegradeTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def test_enable_drop_on_plain_tk_returns_false(self):
        # 普通 tk.Tk 没有 drop_target_register：必须静默返回 False，不能抛异常
        widget = tk.Frame(self.root)
        self.assertFalse(enable_drop(widget, lambda t: None))


class InitialTextTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.path = tempfile.mktemp(suffix=".db")
        self.storage = Storage(self.path)
        self.storage.init_db()

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_dropped_text_auto_recognized(self):
        dlg = ImportDialog(self.root, self.storage, initial_text=NOTICE)
        dlg.show()
        self.assertEqual(len(dlg.items), 1)
        self.assertIn("例会", dlg.items[0].title)
        self.assertEqual(len(dlg.tree.get_children()), 1)
        dlg._close()

    def test_empty_initial_text_does_not_recognize(self):
        dlg = ImportDialog(self.root, self.storage, initial_text="   ")
        dlg.show()
        self.assertEqual(dlg.items, [])
        dlg._close()


if __name__ == "__main__":
    unittest.main()
