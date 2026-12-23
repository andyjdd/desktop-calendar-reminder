"""本地存储仓储：sqlite3 封装建表 / CRUD / 设置读写 / 备份导入导出。

所有 SQL 集中在此，逻辑层只调用本类方法，禁止 SQL 散落。
"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import threading
from datetime import date, time, datetime

from .models import Event, Note, REC_NONE, REC_DAILY, REC_WEEKLY, REC_MONTHLY
from config import DEFAULT_SETTINGS, sanitize_setting

_VALID_REC = (REC_NONE, REC_DAILY, REC_WEEKLY, REC_MONTHLY)


def _as_bool(value, default=False) -> bool:
    """备份/DB 的布尔字段可能是 bool / 0-1 / 字符串。字符串 "false"/"0"/"no"
    必须判为 False（原 `1 if v else 0` 会把任何非空字符串判成 True，令禁用
    的事件、隐藏的便签被误启用）。bool 直接返回，保证幂等。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() not in ("", "0", "false", "no", "off", "none", "null")


def _as_int(value, default: int) -> int:
    """备份里的数值字段可能是字符串 / None / 结构化脏值，统一降级为整数。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_text(value) -> str | None:
    """可安全绑定的 TEXT 或 None：结构化脏值一律降级为 None。"""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    return str(value)


# 1.3.0 备份加密：Windows DPAPI（绑定当前用户，零新依赖；换机/换账户无法解密）
_ENC_PREFIX = "DPAPI1:"


def _dpapi_protect(data: bytes) -> bytes | None:
    """用 DPAPI 加密字节串；pywin32 缺失或调用失败返回 None（调用方降级明文）。"""
    try:
        import win32crypt
        return win32crypt.CryptProtectData(
            data, "DesktopCalendar backup", None, None, None, 0
        )
    except Exception:  # noqa: BLE001
        return None


def _dpapi_unprotect(blob: bytes) -> bytes | None:
    try:
        import win32crypt
        return win32crypt.CryptUnprotectData(blob, None, None, None, 0)[1]
    except Exception:  # noqa: BLE001
        return None


def _as_id(value) -> int | None:
    """id 只接受整数或纯数字字符串；脏 id 视为「新记录」交给自增分配。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


class Storage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # 持久连接：check_same_thread=False 允许跨线程使用，
        # 线程安全由 self._lock 保证（所有公共方法都在锁内操作连接）。
        self._conn = sqlite3.connect(db_path, check_same_thread=False)

    def close(self) -> None:
        """关闭持久连接（程序退出时调用）。"""
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 初始化 ----------
    def init_db(self) -> None:
        with self._lock:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    date TEXT NOT NULL,
                    time TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    recurrence TEXT NOT NULL DEFAULT 'none',
                    advance_minutes INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_run TEXT
                )"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )"""
            )
            for k, v in DEFAULT_SETTINGS.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v)
                )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL DEFAULT '',
                    x INTEGER NOT NULL DEFAULT 200,
                    y INTEGER NOT NULL DEFAULT 200,
                    w INTEGER NOT NULL DEFAULT 220,
                    h INTEGER NOT NULL DEFAULT 180,
                    color TEXT NOT NULL DEFAULT '#FFF4B8',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    hidden INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT,
                    updated_at TEXT
                )"""
            )
            self._conn.commit()
            # 兼容旧库：缺列时追加（一次性、幂等）
            try:
                self._conn.execute(
                    "ALTER TABLE events ADD COLUMN monthly_last_day INTEGER NOT NULL DEFAULT 0"
                )
                self._conn.commit()
            except Exception:  # noqa: BLE001  # 列已存在则忽略
                pass
            # 1.3.0 标签色：加列迁移（旧库/旧备份缺该字段时按空串=无标签）
            try:
                self._conn.execute(
                    "ALTER TABLE events ADD COLUMN label_color TEXT NOT NULL DEFAULT ''"
                )
                self._conn.commit()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 事件 CRUD ----------
    @staticmethod
    def _row_to_event(row) -> Event:
        monthly_last_day = bool(row[9]) if len(row) > 9 else False
        # 1.2.18：库里可能有非法 recurrence（手工改库/旧版导入），透传会让
        # Recurrence.next_occurrence 返回 None → 事件静默失效且界面无标识。
        rec = row[5] if row[5] in _VALID_REC else REC_NONE
        label_color = row[10] if len(row) > 10 and row[10] else ""
        return Event(
            id=row[0],
            title=row[1],
            date=date.fromisoformat(row[2]),
            time=time.fromisoformat(row[3]),
            note=row[4],
            recurrence=rec,
            advance_minutes=row[6],
            enabled=bool(row[7]),
            last_run=datetime.fromisoformat(row[8]) if row[8] else None,
            monthly_last_day=monthly_last_day,
            label_color=label_color,
        )

    def add_event(self, e: Event) -> int:
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO events
                   (title, date, time, note, recurrence, advance_minutes, enabled,
                    last_run, monthly_last_day, label_color)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    e.title,
                    e.date.isoformat(),
                    e.time.strftime("%H:%M"),
                    e.note,
                    e.recurrence,
                    e.advance_minutes,
                    1 if e.enabled else 0,
                    e.last_run.isoformat(sep=" ") if e.last_run else None,
                    1 if e.monthly_last_day else 0,
                    e.label_color or "",
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_event(self, e: Event) -> None:
        # 编辑时重置 last_run（主理人决策：变更即重算下次到期）
        with self._lock:
            self._conn.execute(
                """UPDATE events SET
                    title=?, date=?, time=?, note=?, recurrence=?,
                    advance_minutes=?, enabled=?, last_run=NULL, monthly_last_day=?,
                    label_color=?
                   WHERE id=?""",
                (
                    e.title,
                    e.date.isoformat(),
                    e.time.strftime("%H:%M"),
                    e.note,
                    e.recurrence,
                    e.advance_minutes,
                    1 if e.enabled else 0,
                    1 if e.monthly_last_day else 0,
                    e.label_color or "",
                    e.id,
                ),
            )
            self._conn.commit()

    def delete_event(self, event_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM events WHERE id=?", (event_id,))
            self._conn.commit()

    def get_event(self, event_id: int) -> Event | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._row_to_event(row) if row else None

    def get_all_events(self) -> list[Event]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events ORDER BY date, time").fetchall()
        return [self._row_to_event(r) for r in rows]

    def touch_last_run(self, event_id: int, dt: datetime) -> None:
        """记录事件上次触发时间（供重启去重与错过检测）。

        1.2.17：单调写入——只允许向前推进，禁止旧值/异常值把 last_run 倒退。
        历史 bug：dismiss 兜底写点击时刻、snooze 写通知时刻都可能写入与发生点
        无关的时刻；一旦旧值回写，重启后以它为锚点会算出已过期发生点，导致
        重复事件静默失效。ISO 格式字典序即时间序（同秒带微秒的值前缀更长、
        字典序更大），直接字符串比较即可。
        """
        value = dt.isoformat(sep=" ")
        with self._lock:
            self._conn.execute(
                """UPDATE events SET last_run=?
                   WHERE id=? AND (last_run IS NULL OR last_run < ?)""",
                (value, event_id, value),
            )
            self._conn.commit()

    # ---------- 便签 CRUD ----------
    @staticmethod
    def _row_to_note(row) -> Note:
        return Note(
            id=row[0],
            content=row[1],
            x=row[2],
            y=row[3],
            w=row[4],
            h=row[5],
            color=row[6],
            pinned=bool(row[7]),
            hidden=bool(row[8]),
            created_at=datetime.fromisoformat(row[9]) if row[9] else None,
            updated_at=datetime.fromisoformat(row[10]) if row[10] else None,
        )

    def get_all_notes(self) -> list[Note]:
        """返回全部便签（含已隐藏），按编号（id）升序——稳定不随显示/隐藏跳变。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM notes ORDER BY id"
            ).fetchall()
        return [self._row_to_note(r) for r in rows]

    def get_visible_notes(self) -> list[Note]:
        """返回未隐藏（桌面可见）的便签，按编号（id）升序。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM notes WHERE hidden=0 ORDER BY id"
            ).fetchall()
        return [self._row_to_note(r) for r in rows]

    def get_note(self, note_id: int) -> Note | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM notes WHERE id=?", (note_id,)
            ).fetchone()
        return self._row_to_note(row) if row else None

    def get_note_position(self, note_id: int) -> int:
        """返回该便签在全部便签（按 id 升序）中的 1-based 位置，用于显示编号。

        用 COUNT(id<=?) 计算，与 get_all_notes 的 ORDER BY id 排序一致；
        即使中间有删除导致 id 不连续，位置也连续（1,2,3...）。
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM notes WHERE id<=?", (note_id,)
            ).fetchone()
        return int(row[0]) if row else 0

    def add_note(self, note: Note) -> int:
        now = datetime.now().isoformat(sep=" ")
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO notes
                   (content, x, y, w, h, color, pinned, hidden, created_at, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    note.content,
                    note.x,
                    note.y,
                    note.w,
                    note.h,
                    note.color,
                    1 if note.pinned else 0,
                    1 if note.hidden else 0,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_note(self, note: Note) -> None:
        now = datetime.now().isoformat(sep=" ")
        with self._lock:
            self._conn.execute(
                """UPDATE notes SET
                    content=?, x=?, y=?, w=?, h=?, color=?, pinned=?, hidden=?,
                    updated_at=?
                   WHERE id=?""",
                (
                    note.content,
                    note.x,
                    note.y,
                    note.w,
                    note.h,
                    note.color,
                    1 if note.pinned else 0,
                    1 if note.hidden else 0,
                    now,
                    note.id,
                ),
            )
            self._conn.commit()

    def hide_note(self, note_id: int) -> None:
        """关闭便签 = 隐藏保留（数据不删）。"""
        now = datetime.now().isoformat(sep=" ")
        with self._lock:
            self._conn.execute(
                "UPDATE notes SET hidden=1, updated_at=? WHERE id=?", (now, note_id)
            )
            self._conn.commit()

    def show_note(self, note_id: int) -> None:
        """管理面板「重新显示」：取消隐藏。"""
        now = datetime.now().isoformat(sep=" ")
        with self._lock:
            self._conn.execute(
                "UPDATE notes SET hidden=0, updated_at=? WHERE id=?", (now, note_id)
            )
            self._conn.commit()

    def delete_note(self, note_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
            self._conn.commit()

    def delete_all_notes(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM notes")
            self._conn.commit()

    # ---------- 设置 ----------
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        # 1.2.19：所有写入路径统一走 config.sanitize_setting，脏值不入库
        value = sanitize_setting(key, value)
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self._conn.commit()

    # ---------- 备份 ----------
    def export_json(self, path: str, encrypt: bool = False) -> bool:
        """导出 JSON 备份；encrypt=True 时用 DPAPI 加密整包。

        返回是否"实际加密"（DPAPI 不可用会降级明文并返回 False，供 UI 如实提示）。
        """
        events = []
        for e in self.get_all_events():
            events.append(
                {
                    "id": e.id,
                    "title": e.title,
                    "date": e.date.isoformat(),
                    "time": e.time.strftime("%H:%M"),
                    "note": e.note,
                    "recurrence": e.recurrence,
                    "advance_minutes": e.advance_minutes,
                    "enabled": e.enabled,
                    "last_run": e.last_run.isoformat(sep=" ") if e.last_run else None,
                    "monthly_last_day": e.monthly_last_day,
                    "label_color": e.label_color or "",
                }
            )
        settings: dict[str, str] = {}
        with self._lock:
            for key, value in self._conn.execute("SELECT key, value FROM settings"):
                settings[key] = value
        notes = []
        for n in self.get_all_notes():
            notes.append(
                {
                    "id": n.id,
                    "content": n.content,
                    "x": n.x,
                    "y": n.y,
                    "w": n.w,
                    "h": n.h,
                    "color": n.color,
                    "pinned": n.pinned,
                    "hidden": n.hidden,
                    "created_at": n.created_at.isoformat(sep=" ") if n.created_at else None,
                    "updated_at": n.updated_at.isoformat(sep=" ") if n.updated_at else None,
                }
            )
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        text = json.dumps(
            {"events": events, "settings": settings, "notes": notes},
            ensure_ascii=False,
            indent=2,
        )
        blob = _dpapi_protect(text.encode("utf-8")) if encrypt else None
        if blob is not None:
            with open(path, "w", encoding="ascii") as f:
                f.write(_ENC_PREFIX + base64.b64encode(blob).decode("ascii"))
            return True
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return False

    def import_json(self, path: str, mode: str = "merge", on_conflict: str = "skip") -> dict:
        """导入备份。mode='merge' 合并到现有数据；mode='replace' 先清空事件/便签再导入。

        1.2.18：merge **不覆盖本机数据**，同 id 记录直接跳过并计入 skipped。
        1.2.19（三条非阻断建议之一）：
        - 同 id 时按「内容指纹」区分两种情况：内容完全相同 = 重复导入（幂等
          skipped）；内容不同 = 编号冲突（跨机备份 id 撞车时可能是不同记录），
          计入 events_conflict / notes_conflict，不再静默跳过。
        - on_conflict="renumber" 时把冲突项换成新 id 插入（本机数据仍不动），
          计入 events_renumbered / notes_renumbered；默认 "skip" 的行为与
          1.2.18 完全一致，保证既有数据安全语义与回归用例不变。
        - settings 统一走 config.sanitize_setting；events / notes 字段先规范化
          成可绑定类型，避免脏备份触发 sqlite3 绑定错误使整包导入失败。
        """
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        if raw.startswith(_ENC_PREFIX):
            plain = _dpapi_unprotect(base64.b64decode(raw[len(_ENC_PREFIX):].strip()))
            if plain is None:
                raise ValueError(
                    "备份已加密，当前 Windows 用户无法解密（换机/换账户后用原机导出明文备份恢复）"
                )
            raw = plain.decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("备份文件根节点应为对象")
        stat = {
            "events_added": 0, "events_skipped": 0,
            "events_conflict": 0, "events_renumbered": 0,
            "notes_added": 0, "notes_skipped": 0,
            "notes_conflict": 0, "notes_renumbered": 0,
        }
        keep_both = (mode == "merge" and on_conflict == "renumber")
        # 2.1.0：替换导入会清空本机事件/便签，先自动导出一份明文快照（可直接用
        # 「导入备份（替换）」恢复）；快照写失败则取消导入，绝不在无保护下清库。
        if mode == "replace":
            try:
                has_existing = bool(self.get_all_events() or self.get_all_notes())
            except Exception:  # noqa: BLE001
                has_existing = True
            if has_existing:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                base_dir = os.path.dirname(os.path.abspath(self.db_path))
                cand = os.path.join(base_dir, f"pre_import_backup_{stamp}.json")
                n = 1
                while os.path.exists(cand):
                    cand = os.path.join(base_dir, f"pre_import_backup_{stamp}_{n}.json")
                    n += 1
                try:
                    self.export_json(cand, encrypt=False)
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(
                        f"替换前自动备份失败，已取消导入以保护现有数据：{exc}"
                    ) from exc
                stat["backup_path"] = cand
        with self._lock:
            try:
                if mode == "replace":
                    self._conn.execute("DELETE FROM events")
                    self._conn.execute("DELETE FROM notes")
                for item in data.get("events", []):
                    if not isinstance(item, dict):
                        continue
                    try:
                        date_s = date.fromisoformat(str(item.get("date", ""))).isoformat()
                        time_s = time.fromisoformat(str(item.get("time", "09:00"))).strftime("%H:%M")
                    except (ValueError, TypeError):
                        continue
                    title = item.get("title", "")
                    if not isinstance(title, str) or not title.strip():
                        title = f"{date_s} {time_s} 的提醒"  # 与 UI 自动标题一致
                    rec = item.get("recurrence", REC_NONE)
                    if rec not in _VALID_REC:
                        rec = REC_NONE
                    adv = _as_int(item.get("advance_minutes", 0), 0)
                    adv = max(0, min(adv, 1440))
                    enabled = 1 if _as_bool(item.get("enabled", True), True) else 0
                    mld = 1 if _as_bool(item.get("monthly_last_day", False), False) else 0
                    note = _as_text(item.get("note", "")) or ""
                    last_run = _as_text(item.get("last_run"))
                    if last_run is not None:
                        try:
                            datetime.fromisoformat(last_run)
                        except (ValueError, TypeError):
                            last_run = None
                    label = _as_text(item.get("label_color", "")) or ""
                    eid = _as_id(item.get("id"))
                    insert_id = eid
                    if mode == "merge" and eid is not None:
                        local = self._conn.execute(
                            "SELECT title,date,time,note,recurrence,advance_minutes,enabled,"
                            "monthly_last_day,label_color FROM events WHERE id=?", (eid,)
                        ).fetchone()
                        if local:
                            # 指纹不含 last_run：它只是运行时触发状态，不决定记录身份
                            incoming = (title, date_s, time_s, note, rec, adv, enabled, mld, label)
                            if tuple(local) == incoming:
                                stat["events_skipped"] += 1
                                continue
                            stat["events_conflict"] += 1
                            if not keep_both:
                                stat["events_skipped"] += 1
                                continue
                            insert_id = None          # 交给 AUTOINCREMENT 分配新编号
                            stat["events_renumbered"] += 1
                    self._conn.execute(
                        """INSERT INTO events
                           (id, title, date, time, note, recurrence, advance_minutes, enabled,
                            last_run, monthly_last_day, label_color)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            insert_id, title, date_s, time_s, note, rec, adv,
                            enabled, last_run, mld, label,
                        ),
                    )
                    stat["events_added"] += 1
                # 1.2.19：所有 settings 共用 schema，未知键也先转成可绑定的字符串
                settings = data.get("settings", {})
                if isinstance(settings, dict):
                    for k, v in settings.items():
                        if not isinstance(k, str):
                            continue
                        self._conn.execute(
                            "INSERT INTO settings(key, value) VALUES(?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (k, sanitize_setting(k, v)),
                        )
                for item in data.get("notes", []):
                    if not isinstance(item, dict):
                        continue
                    content = _as_text(item.get("content", "")) or ""
                    color = _as_text(item.get("color", "#FFF4B8")) or "#FFF4B8"
                    created = _as_text(item.get("created_at"))
                    updated = _as_text(item.get("updated_at"))
                    nid = _as_id(item.get("id"))
                    insert_id = nid
                    if mode == "merge" and nid is not None:
                        local = self._conn.execute(
                            "SELECT content, created_at FROM notes WHERE id=?", (nid,)
                        ).fetchone()
                        if local:
                            # 坐标 / 颜色 / 置顶 / 隐藏都会随使用变化，不参与身份判断
                            if tuple(local) == (content, created):
                                stat["notes_skipped"] += 1
                                continue
                            stat["notes_conflict"] += 1
                            if not keep_both:
                                stat["notes_skipped"] += 1
                                continue
                            insert_id = None
                            stat["notes_renumbered"] += 1
                    self._conn.execute(
                        """INSERT INTO notes
                           (id, content, x, y, w, h, color, pinned, hidden, created_at, updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            insert_id, content,
                            _as_int(item.get("x", 200), 200), _as_int(item.get("y", 200), 200),
                            _as_int(item.get("w", 220), 220), _as_int(item.get("h", 180), 180),
                            color,
                            1 if _as_bool(item.get("pinned", False), False) else 0,
                            1 if _as_bool(item.get("hidden", False), False) else 0,
                            created, updated,
                        ),
                    )
                    stat["notes_added"] += 1
                self._conn.commit()
            except Exception:
                try:
                    self._conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                raise
        return stat
