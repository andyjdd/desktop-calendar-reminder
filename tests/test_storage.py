"""Storage 仓储测试（使用临时数据库，不涉及 UI）。"""
import os
import tempfile
import unittest
from datetime import date, time

from core.models import Event
from core.storage import Storage


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self.s = Storage(self.db)
        self.s.init_db()

    def test_crud(self):
        e = Event(
            title="会议", date=date(2026, 3, 15), time=time(9, 0),
            note="x", recurrence="weekly", advance_minutes=10, enabled=True,
        )
        eid = self.s.add_event(e)
        self.assertIsNotNone(eid)
        got = self.s.get_event(eid)
        self.assertEqual(got.title, "会议")
        self.assertEqual(got.recurrence, "weekly")
        self.assertTrue(got.enabled)

        got.title = "改"
        self.s.update_event(got)
        self.assertEqual(self.s.get_event(eid).title, "改")
        # 编辑后 last_run 应被重置为 None
        self.assertIsNone(self.s.get_event(eid).last_run)

        self.s.delete_event(eid)
        self.assertIsNone(self.s.get_event(eid))

    def test_settings(self):
        self.s.set_setting("foo", "bar")
        self.assertEqual(self.s.get_setting("foo"), "bar")
        self.assertEqual(self.s.get_setting("missing", "d"), "d")

    def test_export_import(self):
        e = Event(title="a", date=date(2026, 1, 31), time=time(8, 0), recurrence="monthly")
        self.s.add_event(e)
        p = os.path.join(self.tmp, "b.json")
        self.s.export_json(p)
        self.assertTrue(os.path.isfile(p))

        s2 = Storage(os.path.join(self.tmp, "t2.db"))
        s2.init_db()
        s2.import_json(p)
        self.assertEqual(len(s2.get_all_events()), 1)
        self.assertEqual(s2.get_all_events()[0].date.day, 31)

    def test_import_merge_keeps_existing(self):
        # B8：merge 模式不清空现有数据
        self.s.add_event(Event(title="old", date=date(2026, 1, 1), time=time(8, 0)))
        p = os.path.join(self.tmp, "m.json")
        self.s.export_json(p)
        self.s.add_event(Event(title="new", date=date(2026, 2, 1), time=time(9, 0)))
        self.s.import_json(p, mode="merge")
        titles = sorted(e.title for e in self.s.get_all_events())
        self.assertEqual(titles, ["new", "old"])  # 备份的 old 存在 + 现有 new 保留

    def test_import_replace_clears_existing(self):
        # B8：replace 模式先清空事件/便签再导入
        from core.models import Note
        self.s.add_event(Event(title="old", date=date(2026, 1, 1), time=time(8, 0)))
        self.s.add_note(Note(content="n1"))
        self.assertEqual(len(self.s.get_all_notes()), 1)
        p = os.path.join(self.tmp, "r.json")
        self.s.export_json(p)
        self.s.add_event(Event(title="gone", date=date(2026, 3, 1), time=time(8, 0)))
        self.s.add_note(Note(content="gone_note"))
        self.s.import_json(p, mode="replace")
        self.assertEqual(len(self.s.get_all_events()), 1)  # 只剩备份里的 old
        self.assertEqual(self.s.get_all_events()[0].title, "old")
        self.assertEqual(len(self.s.get_all_notes()), 1)   # 只剩备份里的 n1
        self.assertEqual(self.s.get_all_notes()[0].content, "n1")


    def test_touch_last_run_is_monotonic(self):
        # 1.2.17：旧值/异常值不得把 last_run 倒退
        from datetime import datetime
        eid = self.s.add_event(Event(title="m", date=date(2026, 1, 1), time=time(9, 0)))
        self.s.touch_last_run(eid, datetime(2026, 1, 20, 9, 0))
        self.s.touch_last_run(eid, datetime(2020, 1, 1, 9, 0))
        self.assertEqual(self.s.get_event(eid).last_run, datetime(2026, 1, 20, 9, 0))
        self.s.touch_last_run(eid, datetime(2026, 2, 1, 9, 0))
        self.assertEqual(self.s.get_event(eid).last_run, datetime(2026, 2, 1, 9, 0))

    def test_import_sanitizes_dirty_values(self):
        # 1.2.17：导入脏 recurrence / advance / last_run 不得让事件静默失效或崩库
        import json
        p = os.path.join(self.tmp, "dirty.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": 1, "title": "dirty", "date": "2026-01-15", "time": "09:00",
                "note": "", "recurrence": "garbage", "advance_minutes": 999999,
                "enabled": True, "last_run": "not-a-date", "monthly_last_day": False,
            }]}, f)
        self.s.import_json(p, mode="replace")
        evs = self.s.get_all_events()
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].recurrence, "none")
        self.assertEqual(evs[0].advance_minutes, 1440)
        self.assertIsNone(evs[0].last_run)


    def test_merge_never_overwrites_local_events(self):
        # 1.2.18：merge 同 id 不得覆盖本机数据，且返回统计
        import json
        eid = self.s.add_event(Event(title="本机编辑过", date=date(2026, 1, 1), time=time(9, 0)))
        p = os.path.join(self.tmp, "other.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": eid, "title": "别人备份里的旧内容",
                "date": "2020-01-01", "time": "08:00",
                "recurrence": "daily", "enabled": True,
            }]}, f)
        stat = self.s.import_json(p, mode="merge")
        evs = self.s.get_all_events()
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].title, "本机编辑过")
        self.assertEqual(stat["events_skipped"], 1)
        self.assertEqual(stat["events_added"], 0)

    def test_merge_never_overwrites_local_notes(self):
        import json
        from core.models import Note
        nid = self.s.add_note(Note(content="我刚写的便签"))
        p = os.path.join(self.tmp, "other_note.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"notes": [{"id": nid, "content": "旧便签内容"}]}, f)
        stat = self.s.import_json(p, mode="merge")
        self.assertEqual(self.s.get_all_notes()[0].content, "我刚写的便签")
        self.assertEqual(stat["notes_skipped"], 1)

    def test_import_clamps_dirty_settings(self):
        import json
        from config import KEY_POLL_INTERVAL, KEY_REMIND_LATER
        p = os.path.join(self.tmp, "dirty_settings.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"settings": {KEY_POLL_INTERVAL: "999999", KEY_REMIND_LATER: "-3"}}, f)
        self.s.import_json(p)
        self.assertEqual(self.s.get_setting(KEY_POLL_INTERVAL), "300")
        self.assertEqual(self.s.get_setting(KEY_REMIND_LATER), "1")

    def test_import_empty_title_and_false_strings(self):
        # 1.2.18：空标题补默认；字符串 "false" 不得被当成启用
        import json
        p = os.path.join(self.tmp, "blank.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": 77, "title": "", "date": "2026-01-15", "time": "09:00",
                "enabled": "false", "monthly_last_day": "false",
                "recurrence": "garbage", "advance_minutes": 999999,
                "last_run": "not-a-date",
            }], "notes": [{"id": 88, "content": "n", "hidden": "false"}]}, f)
        stat = self.s.import_json(p, mode="replace")
        e = self.s.get_all_events()[0]
        self.assertTrue(e.title.strip())
        self.assertIn("2026-01-15", e.title)
        self.assertFalse(e.enabled)
        self.assertEqual(e.recurrence, "none")
        self.assertEqual(e.advance_minutes, 1440)
        self.assertIsNone(e.last_run)
        self.assertFalse(self.s.get_all_notes()[0].hidden)
        self.assertEqual(stat["events_added"], 1)

    def test_row_to_event_sanitizes_bad_recurrence(self):
        # 1.2.18：库里被手工写坏 recurrence 时，读出来兜底 none 而不是静默失效
        eid = self.s.add_event(Event(title="t", date=date(2026, 1, 1), time=time(9, 0)))
        with self.s._lock:
            self.s._conn.execute("UPDATE events SET recurrence='weekly_typo' WHERE id=?", (eid,))
            self.s._conn.commit()
        self.assertEqual(self.s.get_event(eid).recurrence, "none")

    # ---------------- 1.2.19 ----------------
    def test_sanitize_setting_matrix(self):
        from config import (
            KEY_SOUND_ENABLED, KEY_POLL_INTERVAL, KEY_REMIND_LATER,
            KEY_NOTE_COLOR, KEY_WIN_GEOMETRY, DEFAULT_NOTE_COLOR,
            sanitize_setting,
        )
        self.assertEqual(sanitize_setting(KEY_SOUND_ENABLED, "false"), "0")
        self.assertEqual(sanitize_setting(KEY_SOUND_ENABLED, True), "1")
        self.assertEqual(sanitize_setting(KEY_SOUND_ENABLED, {"a": 1}), "0")
        self.assertEqual(sanitize_setting(KEY_POLL_INTERVAL, "999999"), "300")
        self.assertEqual(sanitize_setting(KEY_POLL_INTERVAL, "abc"), "30")
        self.assertEqual(sanitize_setting(KEY_REMIND_LATER, "-3"), "1")
        self.assertEqual(sanitize_setting(KEY_NOTE_COLOR, "red"), DEFAULT_NOTE_COLOR)
        self.assertEqual(sanitize_setting(KEY_NOTE_COLOR, "#AABBCC"), "#AABBCC")
        self.assertEqual(sanitize_setting(KEY_WIN_GEOMETRY, "zoomed"), "zoomed")
        self.assertEqual(
            sanitize_setting(KEY_WIN_GEOMETRY, "normal:1200x700+50+60"),
            "normal:1200x700+50+60",
        )
        self.assertEqual(sanitize_setting(KEY_WIN_GEOMETRY, "garbage:xyz"), "")
        self.assertEqual(sanitize_setting("unknown_key", "bar"), "bar")

    def test_set_setting_uses_schema(self):
        from config import KEY_SOUND_ENABLED, KEY_POLL_INTERVAL
        self.s.set_setting(KEY_SOUND_ENABLED, "false")
        self.assertEqual(self.s.get_setting(KEY_SOUND_ENABLED), "0")
        self.s.set_setting(KEY_POLL_INTERVAL, 999999)
        self.assertEqual(self.s.get_setting(KEY_POLL_INTERVAL), "300")
        self.s.set_setting(KEY_SOUND_ENABLED, {"bad": "value"})
        self.assertEqual(self.s.get_setting(KEY_SOUND_ENABLED), "0")

    def test_import_settings_non_string_does_not_crash(self):
        # 1.2.19：结构化脏值不得让 sqlite 绑定失败、整包导入中断
        import json
        from config import KEY_SOUND_ENABLED, KEY_POLL_INTERVAL
        p = os.path.join(self.tmp, "dirty_settings2.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"settings": {
                KEY_SOUND_ENABLED: {"a": 1},
                KEY_POLL_INTERVAL: [1, 2, 3],
            }}, f)
        self.s.import_json(p)
        self.assertEqual(self.s.get_setting(KEY_SOUND_ENABLED), "0")
        self.assertEqual(self.s.get_setting(KEY_POLL_INTERVAL), "30")
        # settings 节点本身不是 dict 时也不能崩
        p2 = os.path.join(self.tmp, "dirty_settings3.json")
        with open(p2, "w", encoding="utf-8") as f:
            json.dump({"settings": ["oops"]}, f)
        self.s.import_json(p2)

    def test_import_defaults_are_schema_idempotent(self):
        from config import DEFAULT_SETTINGS, sanitize_setting
        for k, v in DEFAULT_SETTINGS.items():
            self.assertEqual(sanitize_setting(k, v), v, f"默认值 {k} 应通过 schema 幂等")

    def test_merge_identical_id_is_idempotent(self):
        # 同一份备份重复导入：内容相同 = 幂等跳过，不产生冲突计数
        import json
        eid = self.s.add_event(Event(title="same", date=date(2026, 1, 1), time=time(9, 0)))
        p = os.path.join(self.tmp, "same.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": eid, "title": "same", "date": "2026-01-01", "time": "09:00:00",
                "note": "", "recurrence": "none", "advance_minutes": 0,
                "enabled": True, "monthly_last_day": False,
            }]}, f)
        stat = self.s.import_json(p, mode="merge")
        self.assertEqual(stat["events_skipped"], 1)
        self.assertEqual(stat["events_conflict"], 0)
        self.assertEqual(stat["events_added"], 0)
        self.assertEqual(len(self.s.get_all_events()), 1)

    def test_merge_conflict_is_reported_not_silent(self):
        # 默认 skip 行为与 1.2.18 一致，但冲突必须被计数（不再静默）
        import json
        eid = self.s.add_event(Event(title="本机", date=date(2026, 1, 1), time=time(9, 0)))
        p = os.path.join(self.tmp, "collide.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": eid, "title": "别机同编号的另一件事",
                "date": "2026-05-05", "time": "08:00",
            }]}, f)
        stat = self.s.import_json(p, mode="merge")
        self.assertEqual(stat["events_conflict"], 1)
        self.assertEqual(stat["events_skipped"], 1)
        self.assertEqual(stat["events_added"], 0)
        self.assertEqual(self.s.get_event(eid).title, "本机")

    def test_merge_conflict_renumber_keeps_both(self):
        import json
        eid = self.s.add_event(Event(title="本机", date=date(2026, 1, 1), time=time(9, 0)))
        p = os.path.join(self.tmp, "collide2.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": eid, "title": "别机同编号的另一件事",
                "date": "2026-05-05", "time": "08:00",
            }]}, f)
        stat = self.s.import_json(p, mode="merge", on_conflict="renumber")
        evs = self.s.get_all_events()
        self.assertEqual(len(evs), 2)
        self.assertEqual(self.s.get_event(eid).title, "本机")  # 原记录分毫未动
        new_ids = [e.id for e in evs if e.title == "别机同编号的另一件事"]
        self.assertEqual(len(new_ids), 1)
        self.assertNotEqual(new_ids[0], eid)
        self.assertEqual(stat["events_conflict"], 1)
        self.assertEqual(stat["events_renumbered"], 1)
        self.assertEqual(stat["events_added"], 1)
        self.assertEqual(stat["events_skipped"], 0)

    def test_import_normalizes_dirty_field_types(self):
        # 脏 id / note / 时间 / 坐标不得触发 sqlite 绑定错误
        import json
        p = os.path.join(self.tmp, "dirty_fields.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{
                "id": {"oops": 1}, "title": "t", "date": "2026-01-01",
                "time": "09:00:00", "note": {"bad": 1},
                "advance_minutes": "abc", "last_run": {"x": 1},
            }], "notes": [{
                "id": ["bad"], "content": "n", "x": "not-int",
                "color": {"c": 1}, "created_at": {"d": 1},
            }]}, f)
        self.s.import_json(p, mode="replace")
        ev = self.s.get_all_events()[0]
        self.assertEqual(ev.time, time(9, 0))
        self.assertEqual(ev.advance_minutes, 0)
        self.assertIsNone(ev.last_run)
        n = self.s.get_all_notes()[0]
        self.assertEqual(n.x, 200)
        self.assertEqual(n.color, "#FFF4B8")
    # ---------------- 1.3.0 ----------------
    def test_event_label_color_roundtrip(self):
        from config import LABEL_COLORS
        color = LABEL_COLORS[1][0]
        eid = self.s.add_event(
            Event(title="带标签", date=date(2026, 3, 1), time=time(9, 0), label_color=color)
        )
        self.assertEqual(self.s.get_event(eid).label_color, color)
        p = os.path.join(self.tmp, "label.json")
        self.s.export_json(p)
        s2 = Storage(os.path.join(self.tmp, "label2.db"))
        s2.init_db()
        s2.import_json(p)
        self.assertEqual(s2.get_all_events()[0].label_color, color)

    def test_update_clears_label_when_emptied(self):
        eid = self.s.add_event(
            Event(title="t", date=date(2026, 3, 1), time=time(9, 0), label_color="#C00000")
        )
        e = self.s.get_event(eid)
        e.label_color = ""
        self.s.update_event(e)
        self.assertEqual(self.s.get_event(eid).label_color, "")

    def test_old_db_without_label_column_migrates(self):
        import sqlite3
        path = os.path.join(self.tmp, "old.db")
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,"
            " date TEXT NOT NULL, time TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',"
            " recurrence TEXT NOT NULL DEFAULT 'none', advance_minutes INTEGER NOT NULL DEFAULT 0,"
            " enabled INTEGER NOT NULL DEFAULT 1, last_run TEXT)"
        )
        conn.execute("INSERT INTO events (title,date,time) VALUES('老库','2026-01-01','09:00')")
        conn.commit()
        conn.close()
        s = Storage(path)
        s.init_db()
        ev = s.get_all_events()[0]
        self.assertEqual(ev.title, "老库")
        self.assertEqual(ev.label_color, "")

    def test_import_without_label_field_defaults_empty(self):
        import json
        p = os.path.join(self.tmp, "nolabel.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": 5, "title": "旧备份", "date": "2026-02-02",
                                   "time": "10:00"}]}, f)
        self.s.import_json(p, mode="replace")
        self.assertEqual(self.s.get_all_events()[0].label_color, "")

    def test_encrypted_backup_roundtrip(self):
        self.s.add_event(Event(title="加密", date=date(2026, 3, 1), time=time(9, 0)))
        p = os.path.join(self.tmp, "enc.json")
        ok = self.s.export_json(p, encrypt=True)
        raw = open(p, encoding="ascii").read()
        if ok:
            self.assertTrue(raw.startswith("DPAPI1:"))
            s2 = Storage(os.path.join(self.tmp, "enc2.db"))
            s2.init_db()
            s2.import_json(p)
            self.assertEqual(s2.get_all_events()[0].title, "加密")
        else:
            # DPAPI 不可用环境：必须降级明文且仍可导入
            self.assertTrue(raw.lstrip().startswith("{"))
            s2 = Storage(os.path.join(self.tmp, "enc2.db"))
            s2.init_db()
            s2.import_json(p)
            self.assertEqual(s2.get_all_events()[0].title, "加密")

    def test_encrypted_backup_garbage_raises(self):
        p = os.path.join(self.tmp, "bad.json")
        with open(p, "w", encoding="ascii") as f:
            f.write("DPAPI1:not-base64!!")
        with self.assertRaises(Exception):
            self.s.import_json(p)


if __name__ == "__main__":
    unittest.main()
