"""端到端 CLI 测试：假下载器 API + 真实临时目录，跑完整流程。"""

import contextlib
import io
import os
import tempfile
import unittest

from orphan_finder.cli import main
from tests.test_clients import FakeServer


def _mk(d: str, rel: str, content: str = "") -> str:
    p = os.path.join(d, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return p


class TestCliEndToEnd(unittest.TestCase):
    def test_full_run(self):
        root = tempfile.mkdtemp(prefix="orphan_e2e_")
        media = os.path.join(root, "media")
        # 种子引用（来自假 qBittorrent 的固定数据：/mnt/nas/media/Movie/...）
        _mk(media, "Movie/BDMV/index.bdmv", "x")
        _mk(media, "Movie/BDMV/STREAM/00000.m2ts", "y")
        # 孤儿：根下散文件 + 孤儿原盘文件夹
        _mk(media, "orphan_file.mkv", "orphan-file")
        _mk(media, "orphan_folder/BDMV/index.bdmv", "z")

        with FakeServer() as srv:
            args = [
                "--qb-url", f"http://127.0.0.1:{srv.port}",
                "--qb-user", "admin",
                "--qb-pass", "secret",
                "--map", f"/mnt/nas/media={media}",
                "--scan", media,
            ]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(args)
            out = buf.getvalue()

        self.assertEqual(rc, 0)
        self.assertIn("孤儿文件报告", out)
        self.assertIn("orphan_file.mkv", out)
        self.assertIn("orphan_folder", out)
        # 被引用的 Movie 目录路径不应出现在任何孤儿列表
        self.assertNotIn("Movie" + os.sep + "BDMV", out)

    def test_init_config(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cfg.json")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["--init-config", path])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(path))
            import json
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.assertIn("path_maps", data)
            self.assertIn("scan", data)

    def test_report_shows_client_errors(self):
        """候选 9：下载器失败在报告中呈现。"""
        from orphan_finder.matcher import OrphanResult
        from orphan_finder.report import build_text_report
        from orphan_finder.scanner import ScanResult

        result = OrphanResult(stats={
            "disk_files": 1, "torrent_files": 2, "mapped_ok": 2, "mapped_fail": 0,
            "disk_referenced": 1, "orphan_files": 0,
        })
        scan = ScanResult()
        text = build_text_report(result, scan, False, ["Z:/media"],
                                 ["qBittorrent: 连接失败 (HTTP 401)"])
        self.assertIn("下载器告警", text)
        self.assertIn("qBittorrent: 连接失败", text)


if __name__ == "__main__":
    unittest.main()
