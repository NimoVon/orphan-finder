"""Web UI 后端测试：起真实 HTTP 服务器 + 假下载器 API + 临时目录。"""

import json
import os
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from orphan_finder.webui import MASK, WebUIHandler, WebUIServer, WebUIState
from tests.test_clients import FakeServer


def _mk(d: str, rel: str, content: str = "") -> str:
    p = os.path.join(d, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return p


def _http(url: str, method: str = "GET", data: dict | None = None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8"))
        except Exception:
            payload = {}
        e.close()
        return e.code, payload


class WebUITestBase(unittest.TestCase):
    def setUp(self):
        self._oldcwd = os.getcwd()
        self.tmp = tempfile.mkdtemp(prefix="orphan_webui_")
        os.chdir(self.tmp)  # 隔离 delete_history.json 等运行时产物
        self.state = WebUIState(Path(self.tmp) / "config.json")
        self.server = WebUIServer(("127.0.0.1", 0), WebUIHandler, self.state)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.server.timeout = 0.1
        import threading
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        os.chdir(self._oldcwd)


class TestWebUIConfig(WebUITestBase):
    def test_index_page(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("孤儿文件查找工具", html)

    def test_config_save_and_mask(self):
        status, cfg = _http(self.base + "/api/config", "POST", {
            "qb": {"url": "http://qb:8080", "username": "admin", "password": "secret"},
            "transmission": {"url": "http://tr:9091", "username": "", "password": ""},
            "path_maps": [["/mnt/nas/media", "Z:/media"]],
            "scan": ["Z:/media"],
            "verify_hash": False, "threads": 8, "timeout": 30, "exclude": [],
        })
        self.assertEqual(status, 200)
        # GET 时密码脱敏
        _, pub = _http(self.base + "/api/config")
        self.assertEqual(pub["qb"]["password"], MASK)
        # 保存时 MASK 保留原值
        _http(self.base + "/api/config", "POST", {
            "qb": {"url": "http://qb2:8080", "username": "admin", "password": MASK},
            "transmission": {"url": "", "username": "", "password": ""},
            "path_maps": [["/mnt/nas/media", "Z:/media"]],
            "scan": ["Z:/media"],
            "verify_hash": False, "threads": 8, "timeout": 30, "exclude": [],
        })
        with open(self.state.config_path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["qb"]["password"], "secret")
        self.assertEqual(saved["qb"]["url"], "http://qb2:8080")


class TestWebUIRun(WebUITestBase):
    def _run_and_wait(self, timeout=30):
        status, resp = _http(self.base + "/api/run", "POST")
        self.assertEqual(status, 200)
        deadline = time.time() + timeout
        while time.time() < deadline:
            _, st = _http(self.base + "/api/status")
            if st["status"] in ("done", "failed"):
                return st
            time.sleep(0.2)
        self.fail("任务超时未结束")

    def test_run_success(self):
        root = tempfile.mkdtemp(prefix="orphan_webui_run_")
        media = os.path.join(root, "media")
        _mk(media, "Movie/BDMV/index.bdmv", "x")
        _mk(media, "orphan_file.mkv", "orphan")

        with FakeServer() as srv:
            _http(self.base + "/api/config", "POST", {
                "qb": {"url": f"http://127.0.0.1:{srv.port}", "username": "admin", "password": "secret"},
                "transmission": {"url": "", "username": "", "password": ""},
                "path_maps": [[f"/mnt/nas/media", media]],
                "scan": [media],
                "verify_hash": False, "threads": 2, "timeout": 10, "exclude": [],
            })
            st = self._run_and_wait()
        self.assertEqual(st["status"], "done")
        _, result = _http(self.base + "/api/result")
        self.assertIsNotNone(result["result"])
        self.assertTrue(any(f["path"].endswith("orphan_file.mkv")
                            for f in result["result"]["orphan_files"]))
        self.assertIn("孤儿文件报告", result["text"])

    def test_run_failed_no_torrents(self):
        # 不可达的 qBittorrent + 无 Transmission → 拉不到种子 → failed
        _http(self.base + "/api/config", "POST", {
            "qb": {"url": "http://127.0.0.1:1", "username": "a", "password": "b"},
            "transmission": {"url": "", "username": "", "password": ""},
            "path_maps": [["/mnt/nas/media", "Z:/media"]],
            "scan": ["Z:/media"],
            "verify_hash": False, "threads": 2, "timeout": 2, "exclude": [],
        })
        st = self._run_and_wait()
        self.assertEqual(st["status"], "failed")
        self.assertTrue(any("未从任何下载器" in line for line in st["logs"]))


class TestWebUIDelete(WebUITestBase):
    def test_delete_trash(self):
        root = tempfile.mkdtemp(prefix="orphan_webui_del_")
        victim = _mk(root, "stray.iso", "stray")
        _mk(root, "folder/BDMV/index.bdmv", "x")
        folder = os.path.join(root, "folder")

        _http(self.base + "/api/config", "POST", {
            "qb": {"url": "", "username": "", "password": ""},
            "transmission": {"url": "", "username": "", "password": ""},
            "path_maps": [], "scan": [root],
            "verify_hash": False, "threads": 2, "timeout": 10, "exclude": [],
        })
        status, data = _http(self.base + "/api/delete", "POST", {
            "items": [
                {"kind": "file", "path": victim},
                {"kind": "folder", "path": folder},
            ],
            "mode": "trash", "confirm": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(data["deleted"]), 2)
        self.assertEqual(data["failed"], [])
        self.assertFalse(os.path.exists(victim))
        self.assertFalse(os.path.exists(folder))
        # 回收目录
        trash = os.path.join(root, ".orphan_trash")
        self.assertTrue(os.path.isdir(trash))
        self.assertTrue(os.path.exists(os.path.join(trash, os.listdir(trash)[0], "stray.iso")))

    def test_delete_requires_confirm(self):
        root = tempfile.mkdtemp(prefix="orphan_webui_del_")
        victim = _mk(root, "a.iso", "a")
        _http(self.base + "/api/config", "POST", {
            "qb": {"url": "", "username": "", "password": ""},
            "transmission": {"url": "", "username": "", "password": ""},
            "path_maps": [], "scan": [root],
            "verify_hash": False, "threads": 2, "timeout": 10, "exclude": [],
        })
        status, data = _http(self.base + "/api/delete", "POST", {
            "items": [{"kind": "file", "path": victim}], "mode": "permanent",
        })
        self.assertEqual(status, 400)
        self.assertTrue(os.path.exists(victim))


class TestWebUITrash(WebUITestBase):
    def _setup(self):
        root = tempfile.mkdtemp(prefix="orphan_webui_trash_")
        victim = _mk(root, "a.iso", "a")
        _http(self.base + "/api/config", "POST", {
            "qb": {"url": "", "username": "", "password": ""},
            "transmission": {"url": "", "username": "", "password": ""},
            "path_maps": [], "scan": [root],
            "verify_hash": False, "threads": 2, "timeout": 10, "exclude": [],
        })
        # 删除到回收站
        status, data = _http(self.base + "/api/delete", "POST", {
            "items": [{"kind": "file", "path": victim}],
            "mode": "trash", "confirm": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(data["deleted"]), 1)
        return root, victim

    def test_trash_lifecycle(self):
        root, victim = self._setup()
        _, st = _http(self.base + "/api/trash")
        self.assertEqual(len(st["batches"]), 1)
        self.assertGreater(st["total_size"], 0)
        b = st["batches"][0]

        # 还原
        _, res = _http(self.base + "/api/trash/restore", "POST", {
            "items": [{"root": b["root"], "stamp": b["stamp"]}], "confirm": True,
        })
        self.assertEqual(len(res["restored"]), 1)
        self.assertTrue(os.path.exists(victim))
        _, st2 = _http(self.base + "/api/trash")
        self.assertEqual(st2["batches"], [])

        # 再次删除并清空批次
        _http(self.base + "/api/delete", "POST", {
            "items": [{"kind": "file", "path": victim}], "mode": "trash", "confirm": True,
        })
        _, st3 = _http(self.base + "/api/trash")
        b3 = st3["batches"][0]
        _, res3 = _http(self.base + "/api/trash/empty", "POST", {
            "items": [{"root": b3["root"], "stamp": b3["stamp"]}], "confirm": True,
        })
        self.assertEqual(len(res3["deleted"]), 1)
        _, st4 = _http(self.base + "/api/trash")
        self.assertEqual(st4["batches"], [])

    def test_trash_requires_confirm(self):
        root, victim = self._setup()
        _, st = _http(self.base + "/api/trash")
        b = st["batches"][0]
        status, data = _http(self.base + "/api/trash/empty", "POST", {
            "items": [{"root": b["root"], "stamp": b["stamp"]}],
        })
        self.assertEqual(status, 400)
        self.assertIn("未确认", data.get("error", ""))


if __name__ == "__main__":
    unittest.main()
