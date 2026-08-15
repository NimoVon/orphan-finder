"""路径映射单元测试。"""

import unittest

from orphan_finder.pathmap import (
    PathMapper,
    is_path_within,
    is_same_windows_path,
    normalize,
    norm_compare,
)


class TestNormalize(unittest.TestCase):
    def test_backslash_to_slash(self):
        self.assertEqual(normalize("Z:\\media\\movies"), "Z:/media/movies")

    def test_trailing_and_duplicate(self):
        self.assertEqual(normalize("Z:\\media\\\\movies\\"), "Z:/media/movies")

    def test_linux(self):
        self.assertEqual(normalize("/mnt/nas/media/"), "/mnt/nas/media")


class TestPathMapper(unittest.TestCase):
    def setUp(self):
        self.mapper = PathMapper([
            ("/mnt/nas/media", "Z:/media"),
            ("/mnt/nas", "Y:/nas"),
        ])

    def test_simple(self):
        self.assertEqual(
            self.mapper.map_to_windows("/mnt/nas/media/movies/a.mkv"),
            "Z:/media/movies/a.mkv",
        )

    def test_longest_prefix_wins(self):
        # /mnt/nas/media 比 /mnt/nas 更长，应优先
        self.assertEqual(
            self.mapper.map_to_windows("/mnt/nas/media/x/y.mkv"),
            "Z:/media/x/y.mkv",
        )
        self.assertEqual(
            self.mapper.map_to_windows("/mnt/nas/other/z.mkv"),
            "Y:/nas/other/z.mkv",
        )

    def test_segment_boundary(self):
        # /mnt/nas2 不应被 /mnt/nas 匹配
        m = PathMapper([("/mnt/nas", "Y:/nas")])
        self.assertIsNone(m.map_to_windows("/mnt/nas2/a.mkv"))

    def test_exact_prefix(self):
        self.assertEqual(
            self.mapper.map_to_windows("/mnt/nas/media"),
            "Z:/media",
        )

    def test_unmapped(self):
        self.assertIsNone(self.mapper.map_to_windows("/home/user/a.mkv"))

    def test_backslash_input(self):
        self.assertEqual(
            self.mapper.map_to_windows("Z:\\media\\movies"),
            None,  # Windows 路径不是 Linux 绝对路径，无法映射
        )

    def test_windows_prefix_case_insensitive_compare(self):
        self.assertTrue(is_same_windows_path("Z:/Media/Movies/A.mkv", "z:\\media\\movies\\a.mkv"))

    def test_norm_compare_resolves_dotdot(self):
        # norm_compare 处理 ..（候选 1：统一路径比较语义）
        self.assertEqual(
            norm_compare("Z:/media/movies/../movies/a.mkv"),
            norm_compare("z:/media/movies/a.mkv"),
        )

    def test_is_path_within(self):
        self.assertTrue(is_path_within("Z:/media/movies/a.mkv", "Z:/media"))
        self.assertTrue(is_path_within("Z:/media", "Z:/media"))
        self.assertFalse(is_path_within("Z:/media2/x", "Z:/media"))  # 段边界
        self.assertTrue(is_path_within("z:\\MEDIA\\movies\\a.mkv", "Z:/media"))


if __name__ == "__main__":
    unittest.main()
