"""API 客户端集成测试：本地起一个假 HTTP 服务器模拟 qBittorrent / Transmission。"""

import base64
import json
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from orphan_finder.model import ClientError
from orphan_finder.qbittorrent import QbittorrentClient
from orphan_finder.transmission import TransmissionClient

QB_TORRENTS = [
    {"hash": "abc123", "name": "Movie", "save_path": "/mnt/nas/media", "state": "uploading"},
]
QB_FILES = [
    {"name": "Movie/BDMV/index.bdmv", "size": 1024, "progress": 1.0},
    {"name": "Movie/BDMV/STREAM/00000.m2ts", "size": 2048, "progress": 1.0},
]
TR_TORRENTS = [
    {
        "id": 1,
        "hashString": "def456",
        "name": "Show",
        "downloadDir": "/mnt/nas/tv",
        "files": [
            {"name": "Show.S01E01.mkv", "length": 4096, "bytesCompleted": 4096},
            {"name": "Show.S01E01.srt", "length": 512, "bytesCompleted": 512},
        ],
    }
]
TR_USER = "truser"
TR_PASS = "trpass"
SESSION_ID = "test-session-id-123"


class FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/v2/torrents/info":
            return self._send_json(QB_TORRENTS)
        if parsed.path == "/api/v2/torrents/files":
            return self._send_json(QB_FILES)
        if parsed.path == "/transmission/rpc":
            # 模拟 session id 握手
            self.send_response(409)
            self.send_header("X-Transmission-Session-Id", SESSION_ID)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""

        if parsed.path == "/api/v2/auth/login":
            form = urllib.parse.parse_qs(raw.decode("utf-8"))
            if form.get("username", [""])[0] == "admin" and form.get("password", [""])[0] == "secret":
                body = b"Ok."
            else:
                body = b"Fails."
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/transmission/rpc":
            if self.headers.get("X-Transmission-Session-Id") != SESSION_ID:
                self.send_response(409)
                self.send_header("X-Transmission-Session-Id", SESSION_ID)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            expected = "Basic " + base64.b64encode(f"{TR_USER}:{TR_PASS}".encode()).decode()
            if self.headers.get("Authorization") != expected:
                self._send_json({"result": "unauthorized"}, 401)
                return
            req = json.loads(raw.decode("utf-8"))
            if req.get("method") == "torrent-get":
                return self._send_json({"result": "success", "arguments": {"torrents": TR_TORRENTS}})
            self._send_json({"result": "no such method"}, 400)
            return
        self._send_json({"error": "not found"}, 404)


class FakeServer:
    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestQbittorrentClient(unittest.TestCase):
    def test_login_and_files(self):
        with FakeServer() as srv:
            c = QbittorrentClient(f"http://127.0.0.1:{srv.port}", "admin", "secret", timeout=10)
            c.login()
            entries = c.list_torrent_files()
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0].linux_path, "/mnt/nas/media/Movie/BDMV/index.bdmv")
            self.assertEqual(entries[0].size, 1024)
            self.assertEqual(entries[0].torrent_name, "Movie")
            self.assertEqual(entries[0].info_hash, "abc123")
            self.assertEqual(entries[0].client, "qBittorrent")

    def test_login_failure(self):
        with FakeServer() as srv:
            c = QbittorrentClient(f"http://127.0.0.1:{srv.port}", "admin", "wrong", timeout=10)
            with self.assertRaises(ClientError):
                c.login()


class TestTransmissionClient(unittest.TestCase):
    def test_session_handshake_and_files(self):
        with FakeServer() as srv:
            c = TransmissionClient(f"http://127.0.0.1:{srv.port}", TR_USER, TR_PASS, timeout=10)
            entries = c.list_torrent_files()
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0].linux_path, "/mnt/nas/tv/Show.S01E01.mkv")
            self.assertEqual(entries[0].size, 4096)
            self.assertEqual(entries[1].linux_path, "/mnt/nas/tv/Show.S01E01.srt")
            self.assertEqual(entries[1].torrent_name, "Show")
            self.assertEqual(entries[1].info_hash, "def456")
            self.assertEqual(entries[1].client, "Transmission")


if __name__ == "__main__":
    unittest.main()
