"""便签存储层 CRUD 与备份导入导出单测。"""
import os
import tempfile
import unittest

from core.models import Note
from core.storage import Storage


class NoteStorageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="notes_test_")
        db = os.path.join(self._tmp, "calendar.db")
        self.storage = Storage(db)
        self.storage.init_db()

    def tearDown(self):
        try:
            self.storage.close()
        except Exception:  # noqa: BLE001
            pass

    def _add(self, content="hello", hidden=False, color="#FFF4B8"):
        n = Note(id=None, content=content, x=10, y=20, w=220, h=180,
                 color=color, pinned=False, hidden=hidden)
        nid = self.storage.add_note(n)
        n.id = nid
        return n

    def test_add_and_get(self):
        n = self._add("购物清单")
        got = self.storage.get_note(n.id)
        self.assertIsNotNone(got)
        self.assertEqual(got.content, "购物清单")
        self.assertEqual(got.x, 10)
        self.assertEqual(got.color, "#FFF4B8")
        self.assertFalse(got.hidden)

    def test_update(self):
        n = self._add("原文")
        n.content = "改后"
        n.color = "#D6E4FB"
        n.x = 99
        self.storage.update_note(n)
        got = self.storage.get_note(n.id)
        self.assertEqual(got.content, "改后")
        self.assertEqual(got.color, "#D6E4FB")
        self.assertEqual(got.x, 99)

    def test_hide_and_show(self):
        n = self._add("临时", hidden=False)
        self.storage.hide_note(n.id)
        self.assertTrue(self.storage.get_note(n.id).hidden)
        # 隐藏后不应出现在可见列表
        self.assertNotIn(n.id, [x.id for x in self.storage.get_visible_notes()])
        self.storage.show_note(n.id)
        self.assertFalse(self.storage.get_note(n.id).hidden)
        self.assertIn(n.id, [x.id for x in self.storage.get_visible_notes()])

    def test_delete(self):
        n = self._add("删我")
        self.storage.delete_note(n.id)
        self.assertIsNone(self.storage.get_note(n.id))

    def test_get_all_and_visible(self):
        a = self._add("A")
        b = self._add("B")
        self._add("C", hidden=True)
        self.assertEqual(len(self.storage.get_all_notes()), 3)
        self.assertEqual(len(self.storage.get_visible_notes()), 2)
        ids = {x.id for x in self.storage.get_visible_notes()}
        self.assertIn(a.id, ids)
        self.assertIn(b.id, ids)

    def test_delete_all(self):
        self._add("A")
        self._add("B")
        self.storage.delete_all_notes()
        self.assertEqual(len(self.storage.get_all_notes()), 0)

    def test_export_import_roundtrip(self):
        self._add("便签一", color="#D7F0DB")
        self._add("便签二", hidden=True)
        path = os.path.join(self._tmp, "backup.json")
        self.storage.export_json(path)

        # 导入到新库
        db2 = os.path.join(self._tmp, "calendar2.db")
        st2 = Storage(db2)
        st2.init_db()
        st2.import_json(path)
        all2 = st2.get_all_notes()
        self.assertEqual(len(all2), 2)
        contents = {x.content for x in all2}
        self.assertIn("便签一", contents)
        self.assertIn("便签二", contents)
        hidden = [x for x in all2 if x.hidden]
        self.assertEqual(len(hidden), 1)
        st2.close()

    def test_import_missing_notes_segment_is_safe(self):
        """旧备份无 notes 段时导入不报错。"""
        path = os.path.join(self._tmp, "legacy.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"events": [], "settings": {}}')
        # 不应抛异常
        self.storage.import_json(path)
        self.assertEqual(len(self.storage.get_all_notes()), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
