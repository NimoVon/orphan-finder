"""scanner 测试：回收站目录 .orphan_trash 默认不参与扫描与孤儿判定。"""

import os
import tempfile
import unittest

from orphan_finder.matcher import Matcher
from orphan_finder.model import TorrentFile
from orphan_finder.pathmap import PathMapper
from orphan_finder.scanner import TRASH_DIR_NAME, scan_roots


def _mk(d: str, rel: str, content: str = "") -> str:
    p = os.path.join(d, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return p


class TestScannerSkipTrash(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="orphan_scan_")
        _mk(self.root, "movies/a.mkv", "a")
        # 回收站内容（模拟一次删除操作）
        _mk(self.root, f"{TRASH_DIR_NAME}/20260811_100000/stray.iso", "trash")
        _mk(self.root, f"{TRASH_DIR_NAME}/20260811_100000/movies/b.mkv", "b")
        os.makedirs(os.path.join(self.root, "empty_dir"), exist_ok=True)

    def test_trash_not_scanned(self):
        res = scan_roots([self.root], threads=2)
        paths = [p for p, _ in res.files]
        self.assertIn(os.path.join(self.root, "movies", "a.mkv"), paths)
        # 回收站内文件不进入扫描结果
        self.assertFalse(any(TRASH_DIR_NAME in p for p in paths))
        self.assertEqual(len(res.files), 1)
        # 回收站不作为空目录报告，普通空目录仍报告
        self.assertFalse(any(TRASH_DIR_NAME in d for d in res.empty_dirs))
        self.assertIn(os.path.join(self.root, "empty_dir"), res.empty_dirs)

    def test_trash_not_orphan_via_matcher(self):
        """集成：扫描结果喂给 matcher，回收站不得出现在孤儿列表中。"""
        res = scan_roots([self.root], threads=2)
        mapper = PathMapper([("/mnt/nas/media", self.root)])
        a_size = os.path.getsize(os.path.join(self.root, "movies", "a.mkv"))
        torrents = [TorrentFile("/mnt/nas/media/movies/a.mkv", a_size, "T", "h1", "qBittorrent")]
        result = Matcher(mapper).run(torrents, res, [self.root])
        all_paths = [u.path for u in result.orphan_folders] + [f.path for f in result.orphan_files]
        self.assertFalse(any(TRASH_DIR_NAME in p for p in all_paths))
        self.assertEqual(result.orphan_folders, [])


if __name__ == "__main__":
    unittest.main()
