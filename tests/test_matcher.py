"""孤儿判定 / 文件夹折叠 / Hash 校验 单元测试（真实临时目录）。"""

import os
import tempfile
import unittest

from orphan_finder.matcher import FolderCollapser, Matcher
from orphan_finder.model import TorrentFile
from orphan_finder.pathmap import PathMapper, norm_compare
from orphan_finder.scanner import ScanResult


def _mk(d: str, rel: str, content: str = "") -> str:
    """在 d 下创建文件，返回绝对路径。"""
    p = os.path.join(d, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return p


def _scan(files, empty_dirs=()):
    """手工构造 ScanResult（不真正扫描）。"""
    res = ScanResult()
    res.files = files
    res.empty_dirs = list(empty_dirs)
    res.files_scanned = len(files)
    res.total_bytes = sum(s for _, s in files)
    res.dirs_scanned = 0
    return res


class TestMatcherBasic(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="orphan_test_")
        self.movies = os.path.join(self.root, "movies")

        # 被引用的原盘（Spider-Man）
        sp = os.path.join(self.movies, "Spider-Man (2002)")
        _mk(self.root, "movies/Spider-Man (2002)/BDMV/index.bdmv", "sp-index")
        _mk(self.root, "movies/Spider-Man (2002)/BDMV/PLAYLIST/00000.mpls", "sp-play")
        _mk(self.root, "movies/Spider-Man (2002)/CERTIFICATE/id.bdmv", "sp-cert")

        # 未被引用的原盘（Dune）→ 应折叠为孤儿单元
        _mk(self.root, "movies/Dune (2021)/BDMV/index.bdmv", "du-index")
        _mk(self.root, "movies/Dune (2021)/BDMV/STREAM/00000.m2ts", "du-stream")

        # 被引用的单文件
        _mk(self.root, "movies/Oppenheimer.mkv", "opp")
        # 散落文件（放根目录，避免 downloads 目录整体孤儿被折叠）
        _mk(self.root, "movies/poster.jpg", "poster")
        _mk(self.root, "stray.iso", "stray")
        # 空目录（孤儿）
        os.makedirs(os.path.join(self.root, "old"), exist_ok=True)

        self._size = lambda p: os.path.getsize(p)
        self.mapper = PathMapper([("/mnt/nas/media", self.root)])

    def _run(self, verify_hash=False):
        scan = _scan([(p, self._size(p)) for p in (
            os.path.join(self.movies, "Spider-Man (2002)/BDMV/index.bdmv"),
            os.path.join(self.movies, "Spider-Man (2002)/BDMV/PLAYLIST/00000.mpls"),
            os.path.join(self.movies, "Spider-Man (2002)/CERTIFICATE/id.bdmv"),
            os.path.join(self.movies, "Dune (2021)/BDMV/index.bdmv"),
            os.path.join(self.movies, "Dune (2021)/BDMV/STREAM/00000.m2ts"),
            os.path.join(self.movies, "Oppenheimer.mkv"),
            os.path.join(self.movies, "poster.jpg"),
            os.path.join(self.root, "stray.iso"),
        )], empty_dirs=[os.path.join(self.root, "old")])

        torrents = [
            TorrentFile("/mnt/nas/media/movies/Spider-Man (2002)/BDMV/index.bdmv", self._size(os.path.join(self.movies, "Spider-Man (2002)/BDMV/index.bdmv")), "SP", "h1", "qBittorrent"),
            TorrentFile("/mnt/nas/media/movies/Spider-Man (2002)/BDMV/PLAYLIST/00000.mpls", self._size(os.path.join(self.movies, "Spider-Man (2002)/BDMV/PLAYLIST/00000.mpls")), "SP", "h1", "qBittorrent"),
            TorrentFile("/mnt/nas/media/movies/Spider-Man (2002)/CERTIFICATE/id.bdmv", self._size(os.path.join(self.movies, "Spider-Man (2002)/CERTIFICATE/id.bdmv")), "SP", "h1", "qBittorrent"),
            TorrentFile("/mnt/nas/media/movies/Oppenheimer.mkv", self._size(os.path.join(self.movies, "Oppenheimer.mkv")), "OPP", "h2", "Transmission"),
            TorrentFile("/mnt/nas/media/movies/poster.jpg", self._size(os.path.join(self.movies, "poster.jpg")), "OPP", "h2", "Transmission"),
        ]
        return Matcher(self.mapper, verify_hash=verify_hash).run(torrents, scan, [self.root])

    def test_folders_and_files(self):
        result = self._run()
        # Dune 折叠为孤儿单元（BDMV 原盘）
        self.assertEqual(len(result.orphan_folders), 1)
        unit = result.orphan_folders[0]
        self.assertTrue(unit.path.replace("/", "\\").endswith("movies\\Dune (2021)"))
        self.assertTrue(unit.is_bluray)
        self.assertEqual(unit.file_count, 2)
        self.assertEqual(unit.size, self._size(os.path.join(self.movies, "Dune (2021)/BDMV/index.bdmv"))
                         + self._size(os.path.join(self.movies, "Dune (2021)/BDMV/STREAM/00000.m2ts")))
        # stray.iso 为孤儿文件
        self.assertEqual(len(result.orphan_files), 1)
        self.assertTrue(result.orphan_files[0].path.endswith("stray.iso"))
        # 空目录
        self.assertEqual(len(result.empty_dirs), 1)
        self.assertTrue(result.empty_dirs[0].endswith("old"))
        # 被引用文件不出现
        self.assertEqual(result.stats["disk_referenced"], 5)


class TestHashVerify(unittest.TestCase):
    def test_hash_excludes_moved_file(self):
        root = tempfile.mkdtemp(prefix="orphan_hash_")
        # 种子引用文件的真实位置（在磁盘上）
        _mk(root, "media/kept.bin", "ABCD" * 1000)
        # 磁盘上另一个同名内容文件（模拟移动/改名）：路径不同、内容相同 → 应被排除
        _mk(root, "media/other/relocated.bin", "ABCD" * 1000)
        # 内容不同的孤儿 → 保留
        _mk(root, "media/other/real_orphan.bin", "EFGH" * 1000)

        mapper = PathMapper([("/mnt/nas/media", os.path.join(root, "media"))])
        scan = _scan([
            (os.path.join(root, "media/kept.bin"), 4000),
            (os.path.join(root, "media/other/relocated.bin"), 4000),
            (os.path.join(root, "media/other/real_orphan.bin"), 4000),
        ])
        torrents = [
            TorrentFile("/mnt/nas/media/kept.bin", 4000, "KEPT", "h1", "qBittorrent"),
        ]
        result = Matcher(mapper, verify_hash=True).run(torrents, scan, [os.path.join(root, "media")])

        self.assertEqual(len(result.hash_excluded), 1)
        self.assertTrue(result.hash_excluded[0].path.endswith("relocated.bin"))
        # 排除后只剩 real_orphan.bin 一个孤儿文件
        self.assertEqual(len(result.orphan_files), 1)
        self.assertTrue(result.orphan_files[0].path.endswith("real_orphan.bin"))
        # 完全孤儿目录 other 不应折叠（relocated.bin 被排除后 other 只剩 real_orphan → 应折叠？）
        # other 目录两个文件都是孤儿候选，但 relocated 被 hash 排除 → other 内只剩 real_orphan，
        # 该目录仍"完全孤儿"（relocated 不再算孤儿文件而是被排除）→ 会折叠为文件夹单元。
        # 验证折叠结果里没有其他/relocated.bin 单独出现即可。
        all_paths = [u.path for u in result.orphan_folders] + [f.path for f in result.orphan_files]
        self.assertFalse(any(p.endswith("relocated.bin") for p in all_paths))


class TestFolderCollapser(unittest.TestCase):
    """候选 2：折叠算法独立类直接单测（不经过 Matcher.run）。"""

    def _collapser(self, files, empty_dirs=(), orphan_paths=()):
        orphan_norm = {norm_compare(p) for p in orphan_paths}
        return FolderCollapser(files, list(empty_dirs), orphan_norm)

    def test_is_bluray(self):
        root = "Z:\\media"
        dune = root + "\\movies\\Dune (2021)"
        files = [
            (dune + "\\BDMV\\index.bdmv", 10),
            (dune + "\\BDMV\\STREAM\\00000.m2ts", 20),
        ]
        c = self._collapser(files, orphan_paths=[p for p, _ in files])
        self.assertTrue(c.is_bluray(dune))
        self.assertFalse(c.is_bluray(root + "\\movies"))

    def test_collapse_bluray_folder(self):
        root = "Z:\\media"
        dune = root + "\\movies\\Dune (2021)"
        files = [
            (dune + "\\BDMV\\index.bdmv", 10),
            (dune + "\\BDMV\\STREAM\\00000.m2ts", 20),
            (root + "\\movies\\Oppenheimer.mkv", 30),
            (root + "\\movies\\poster.jpg", 5),   # 被引用 → movies 目录不完全孤儿
        ]
        # 孤儿：Dune 的两个文件 + Oppenheimer.mkv
        c = self._collapser(files, orphan_paths=[files[0][0], files[1][0], files[2][0]])
        folders, fs, empties = c.collapse([root])
        self.assertEqual(len(folders), 1)
        u = folders[0]
        self.assertEqual(u.path, dune)
        self.assertTrue(u.is_bluray)
        self.assertEqual(u.file_count, 2)
        self.assertEqual(u.size, 30)
        # Oppenheimer.mkv 单独作为孤儿文件输出
        self.assertEqual(len(fs), 1)
        self.assertTrue(fs[0].path.endswith("Oppenheimer.mkv"))
        self.assertEqual(empties, [])

    def test_fully_orphan_with_referenced(self):
        root = "Z:\\media"
        files = [
            (root + "\\movies\\a.mkv", 10),
            (root + "\\movies\\b.mkv", 20),
        ]
        # a 被引用 → movies 目录不完全孤儿
        c = self._collapser(files, orphan_paths=[root + "\\movies\\b.mkv"])
        self.assertFalse(c.fully_orphan(root + "\\movies"))
        folders, fs, empties = c.collapse([root])
        self.assertEqual(folders, [])
        self.assertEqual(len(fs), 1)
        self.assertTrue(fs[0].path.endswith("b.mkv"))

    def test_empty_dir_and_root_expand(self):
        root = "Z:\\media"
        files = [(root + "\\x.iso", 5)]
        c = self._collapser(files, empty_dirs=[root + "\\old"],
                            orphan_paths=[root + "\\x.iso"])
        folders, fs, empties = c.collapse([root])
        # 根目录整体孤儿也展开其内容 → x.iso 作为文件
        self.assertEqual(folders, [])
        self.assertEqual(len(fs), 1)
        self.assertEqual(empties, [root + "\\old"])


if __name__ == "__main__":
    unittest.main()
