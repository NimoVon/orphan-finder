"""deleter 单元测试：回收/永久删除、路径边界、确认、日志。"""

import json
import os
import tempfile
import unittest

from orphan_finder.deleter import (
    TRASH_DIR_NAME,
    DeleteError,
    delete_items,
    empty_trash,
    find_root,
    restore_trash,
    trash_status,
)


def _mk(d: str, rel: str, content: str = "") -> str:
    p = os.path.join(d, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return p


class TestFindRoot(unittest.TestCase):
    def test_find_root(self):
        roots = ["Z:/media", "Y:/nas"]
        self.assertEqual(find_root("Z:/media/movies/a.mkv", roots), "Z:/media")
        self.assertEqual(find_root("Z:\\media\\movies\\a.mkv", roots), "Z:/media")
        self.assertEqual(find_root("Z:/media", roots), "Z:/media")
        self.assertIsNone(find_root("Z:/other/a.mkv", roots))
        self.assertIsNone(find_root("C:/windows/x", roots))


class TestDeleteItems(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="orphan_del_")
        _mk(self.root, "movies/Dune (2021)/BDMV/index.bdmv", "a")
        _mk(self.root, "movies/Dune (2021)/BDMV/STREAM/00000.m2ts", "b")
        _mk(self.root, "stray.iso", "stray")
        os.makedirs(os.path.join(self.root, "old"), exist_ok=True)
        self.log = os.path.join(self.root, "delete_history.json")

    def _items(self):
        return [
            {"kind": "folder", "path": os.path.join(self.root, "movies", "Dune (2021)")},
            {"kind": "file", "path": os.path.join(self.root, "stray.iso")},
            {"kind": "empty_dir", "path": os.path.join(self.root, "old")},
        ]

    def test_trash_mode(self):
        res = delete_items(self._items(), mode="trash", scan_roots=[self.root],
                           log_path=self.log, confirm=True)
        self.assertEqual(len(res["deleted"]), 3)
        self.assertEqual(res["failed"], [])
        # 原路径消失
        self.assertFalse(os.path.exists(os.path.join(self.root, "movies", "Dune (2021)")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "stray.iso")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "old")))
        # 回收目录下存在
        trash = os.path.join(self.root, TRASH_DIR_NAME)
        self.assertTrue(os.path.isdir(trash))
        self.assertTrue(os.path.exists(os.path.join(trash, os.listdir(trash)[0], "movies", "Dune (2021)")))
        # 日志
        with open(self.log, encoding="utf-8") as f:
            rec = json.loads(f.readline())
        self.assertEqual(rec["mode"], "trash")
        self.assertEqual(len(rec["deleted"]), 3)

    def test_permanent_mode(self):
        res = delete_items(self._items(), mode="permanent", scan_roots=[self.root], confirm=True)
        self.assertEqual(len(res["deleted"]), 3)
        self.assertFalse(os.path.exists(os.path.join(self.root, "stray.iso")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "old")))
        self.assertFalse(os.path.exists(os.path.join(self.root, TRASH_DIR_NAME)))

    def test_confirm_required(self):
        with self.assertRaises(DeleteError):
            delete_items(self._items(), mode="trash", scan_roots=[self.root], confirm=False)

    def test_outside_scan_root(self):
        outside = tempfile.mkdtemp(prefix="orphan_outside_")
        victim = _mk(outside, "secret.txt", "x")
        res = delete_items([{"kind": "file", "path": victim}], mode="permanent",
                           scan_roots=[self.root], confirm=True)
        self.assertEqual(res["deleted"], [])
        self.assertEqual(len(res["failed"]), 1)
        self.assertIn("不在扫描范围", res["failed"][0]["detail"])
        self.assertTrue(os.path.exists(victim))  # 未被删除

    def test_missing_path(self):
        res = delete_items([{"kind": "file", "path": os.path.join(self.root, "nope.iso")}],
                           mode="permanent", scan_roots=[self.root], confirm=True)
        self.assertEqual(len(res["failed"]), 1)
        self.assertIn("不存在", res["failed"][0]["detail"])

    def test_invalid_mode(self):
        with self.assertRaises(DeleteError):
            delete_items(self._items(), mode="explode", scan_roots=[self.root], confirm=True)

    def test_no_scan_roots(self):
        with self.assertRaises(DeleteError):
            delete_items(self._items(), mode="trash", scan_roots=[], confirm=True)


class TestTrashManagement(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="orphan_trash_")
        _mk(self.root, "movies/Dune (2021)/BDMV/index.bdmv", "a")
        _mk(self.root, "movies/Dune (2021)/BDMV/STREAM/00000.m2ts", "b")
        _mk(self.root, "stray.iso", "stray")
        self.log = os.path.join(self.root, "delete_history.json")

    def _trash(self):
        delete_items([
            {"kind": "folder", "path": os.path.join(self.root, "movies", "Dune (2021)")},
            {"kind": "file", "path": os.path.join(self.root, "stray.iso")},
        ], mode="trash", scan_roots=[self.root], log_path=self.log, confirm=True)

    def test_trash_status(self):
        self._trash()
        st = trash_status([self.root])
        self.assertEqual(len(st["batches"]), 1)
        b = st["batches"][0]
        self.assertEqual(b["root"], self.root)
        self.assertEqual(b["count"], 3)
        self.assertGreater(st["total_size"], 0)

    def test_restore_trash(self):
        self._trash()
        b = trash_status([self.root])["batches"][0]
        res = restore_trash([self.root], [{"root": b["root"], "stamp": b["stamp"]}],
                            confirm=True, log_path=self.log)
        self.assertEqual(len(res["restored"]), 3)
        self.assertEqual(res["failed"], [])
        # 文件回到原位置
        self.assertTrue(os.path.exists(os.path.join(self.root, "stray.iso")))
        self.assertTrue(os.path.exists(os.path.join(self.root, "movies", "Dune (2021)", "BDMV", "index.bdmv")))
        # 回收站清空
        self.assertEqual(trash_status([self.root])["batches"], [])

    def test_empty_trash(self):
        self._trash()
        res = empty_trash([self.root], [{"root": self.root}], confirm=True)  # 整根清空
        self.assertEqual(len(res["deleted"]), 1)
        self.assertEqual(trash_status([self.root])["total_size"], 0)
        self.assertFalse(os.path.exists(os.path.join(self.root, TRASH_DIR_NAME)))

    def test_empty_single_batch(self):
        self._trash()
        b = trash_status([self.root])["batches"][0]
        res = empty_trash([self.root], [{"root": b["root"], "stamp": b["stamp"]}], confirm=True)
        self.assertEqual(len(res["deleted"]), 1)
        self.assertEqual(trash_status([self.root])["batches"], [])

    def test_confirm_required(self):
        self._trash()
        with self.assertRaises(DeleteError):
            empty_trash([self.root], [{"root": self.root}], confirm=False)
        with self.assertRaises(DeleteError):
            restore_trash([self.root], [{"root": self.root, "stamp": "x"}], confirm=False)

    def test_restore_outside_root_rejected(self):
        self._trash()
        b = trash_status([self.root])["batches"][0]
        res = restore_trash(["Z:/other"], [{"root": b["root"], "stamp": b["stamp"]}],
                            confirm=True, log_path=self.log)
        self.assertEqual(res["restored"], [])
        self.assertEqual(len(res["failed"]), 1)

    def test_forward_slash_roots(self):
        """用户配置常见写法：扫描根用正斜杠（如 Y:/downloads/media）。"""
        fwd = self.root.replace("\\", "/")
        victim = os.path.join(self.root, "fwd.iso")
        _mk(self.root, "fwd.iso", "x")
        res = delete_items([{"kind": "file", "path": victim}],
                           mode="trash", scan_roots=[fwd], log_path=self.log, confirm=True)
        self.assertEqual(len(res["deleted"]), 1)
        st = trash_status([fwd])
        self.assertEqual(len(st["batches"]), 1)
        self.assertEqual(st["batches"][0]["count"], 1)
        # 还原
        b = st["batches"][0]
        r2 = restore_trash([fwd], [{"root": b["root"], "stamp": b["stamp"]}],
                           confirm=True, log_path=self.log)
        self.assertEqual(len(r2["restored"]), 1)
        self.assertTrue(os.path.exists(victim))


if __name__ == "__main__":
    unittest.main()
