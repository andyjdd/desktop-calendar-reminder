"""拖放支持：把选中的文字或 .txt / .md 文件拖到软件上，直接进入识别流程。

实测前提（不要想当然）
----------------------
- tkinter 原生**不接收外部拖放**，必须靠 tkinterdnd2（Tcl 扩展 tkdnd 2.10.3）。
- **微信 PC 版不支持把选中文字拖出窗口**——微信群里的通知请用「复制 + 粘贴」，
  或把通知存成 .txt 再拖进来；浏览器 / Word / 记事本 / Excel 的选中文字可以拖。
- `event.data` 有两种形态：拖文字是原文；拖文件是路径列表，含空格的路径会被
  `{}` 包裹（如 `{C:\\a b\\x.txt} C:\\c.txt`），必须按花括号解析，不能直接 split。

降级原则：tkdnd 加载失败时退回普通 Tk，只失去拖放能力，**绝不阻止程序启动**。
"""
from __future__ import annotations

import os
import re

DND_AVAILABLE = False
DND_FILES = None
DND_TEXT = None
try:  # pragma: no cover - 取决于运行环境是否装了 tkinterdnd2
    from tkinterdnd2 import DND_FILES, DND_TEXT  # noqa: F401

    DND_AVAILABLE = True
except Exception:  # noqa: BLE001
    pass

_TEXT_SUFFIXES = (".txt", ".md", ".csv", ".log")
_DOCX_SUFFIXES = (".docx",)
_XLSX_SUFFIXES = (".xlsx",)
# 2.0.13：支持格式的唯一来源，拖放/文件选择/界面提示全部引用这里，避免文案与实现漂移
SUPPORTED_SUFFIXES = _TEXT_SUFFIXES + _DOCX_SUFFIXES + _XLSX_SUFFIXES
SUPPORTED_FORMATS_TEXT = " / ".join(SUPPORTED_SUFFIXES)
SUPPORTED_PATTERNS = " ".join("*" + s for s in SUPPORTED_SUFFIXES)
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def create_root():
    """返回 (root, 是否具备拖放能力)。带拖放失败时退回普通 Tk。"""
    try:
        from tkinterdnd2 import TkinterDnD

        return TkinterDnD.Tk(), True
    except Exception:  # noqa: BLE001
        import tkinter as tk

        return tk.Tk(), False


def _split_tkdnd_list(data: str) -> list:
    """按 tkdnd 规则切分路径列表：`{}` 内保留空格，`{}` 外空格分隔。"""
    items: list[str] = []
    buf: list[str] = []
    in_brace = False
    for ch in data:
        if ch == "{":
            in_brace = True
            buf = []
        elif ch == "}":
            in_brace = False
            items.append("".join(buf))
            buf = []
        elif ch == " " and not in_brace:
            if buf:
                items.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        items.append("".join(buf))
    return [item for item in items if item]


def parse_drop_data(data: str) -> tuple[str, list]:
    """解析 `<<Drop>>` 的 event.data -> (纯文本, 文件路径列表)。"""
    text = (data or "").strip()
    if not text:
        return "", []

    if text.startswith("{"):
        paths = _split_tkdnd_list(text)
    elif re.match(r"^[A-Za-z]:[\\/]", text) and "\n" not in text:
        paths = [text]
    else:
        return text, []  # 普通文本

    files = [p for p in paths if os.path.isfile(p)]
    if files:
        return "", files
    return text, []


def _read_plain(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return ""


def _docx_text(path: str) -> str:
    """从 .docx 抽正文：docx 就是 zip，正文在 word/document.xml 的 <w:t> 里。

    用标准库解析，不引入 python-docx——只为读通知文本，不需要样式与表格模型。
    """
    try:
        import zipfile
        from xml.etree import ElementTree as ET

        with zipfile.ZipFile(path) as zf:
            if "word/document.xml" not in zf.namelist():
                return ""
            root = ET.fromstring(zf.read("word/document.xml"))
        lines = []
        for para in root.iter(_W_NS + "p"):
            text = "".join(node.text or "" for node in para.iter(_W_NS + "t"))
            if text.strip():
                lines.append(text)
        return "\n".join(lines)
    except Exception:  # noqa: BLE001
        return ""


def _xlsx_text(path: str) -> str:
    """从 .xlsx 抽文本单元格（共享字符串表），够用于单元格里写的会议通知。"""
    try:
        import zipfile
        from xml.etree import ElementTree as ET

        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if "xl/sharedStrings.xml" not in names:
                return ""
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        out = []
        for si in root.iter(_S_NS + "si"):
            text = "".join(node.text or "" for node in si.iter(_S_NS + "t"))
            if text.strip():
                out.append(text)
        return "\n".join(out)
    except Exception:  # noqa: BLE001
        return ""


def read_text_files(paths: list) -> str:
    """读取拖入的文件：文本按编码试读，.docx/.xlsx 抽正文，多文件空行分隔。

    PDF 不在支持范围：需额外 20MB+ 依赖（PyMuPDF），对「会议通知」不划算，
    需要时把 PDF 另存为 txt/docx 即可。
    """
    chunks: list[str] = []
    for path in paths:
        low = str(path).lower()
        if low.endswith(_DOCX_SUFFIXES):
            text = _docx_text(path)
        elif low.endswith(_XLSX_SUFFIXES):
            text = _xlsx_text(path)
        elif low.endswith(_TEXT_SUFFIXES):
            text = _read_plain(path)
        else:
            continue
        if text and text.strip():
            chunks.append(text)
    return "\n\n".join(chunks)


def enable_drop(widget, on_payload) -> bool:
    """给 widget 注册「文字 + 文件」拖放，返回是否注册成功。

    on_payload(text) 收到最终文本（文件已读成文本）。失败静默返回 False，
    由调用方决定是否提示——拖放是增强功能，不能影响主流程。
    """
    if not DND_AVAILABLE or not hasattr(widget, "drop_target_register"):
        return False
    try:
        widget.drop_target_register(DND_TEXT, DND_FILES)
        widget.dnd_bind("<<Drop>>", lambda event: _handle_drop(event, on_payload))
        return True
    except Exception:  # noqa: BLE001
        return False


def _handle_drop(event, on_payload):
    try:
        text, files = parse_drop_data(str(getattr(event, "data", "")))
        if files:
            text = read_text_files(files)
        if text and text.strip():
            on_payload(text)
    except Exception:  # noqa: BLE001
        pass
    return "break"
